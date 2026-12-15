import logging
import re
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
from enum import Enum

from neo4j import GraphDatabase
from neo4j.exceptions import DatabaseError, ServiceUnavailable, SessionExpired, TransientError
from rapidfuzz import fuzz

from educelab.hercdb import naming

# Errors that mean Neo4j could not serve the query, as opposed to a query that
# ran and matched nothing:
# - ServiceUnavailable / SessionExpired: couldn't reach it (e.g. down for its
#   nightly backup).
# - TransientError: reachable but not ready, e.g. DatabaseUnavailable while it
#   starts or recovers.
# - DatabaseError: the server failed, e.g. TransactionStartFailed once the
#   database has panicked on a full disk (2026-10-23); it refuses everything
#   until restarted.
# execute_query already retries the first three internally for up to
# max_transaction_retry_time (~30s) before giving up and raising. Anything else
# (a bad query, bad data) is a QueryError (#34).
_UNAVAILABLE_ERRORS = (ServiceUnavailable, SessionExpired, TransientError, DatabaseError)


class DatabaseUnavailableError(Exception):
    """The Neo4j server could not serve the query.

    Raised by :meth:`GraphDBConnection._run_query` when the driver reports the
    database is unavailable (down, restarting, connection lost) or failed
    server-side (e.g. panicked after a full disk). Callers should
    treat this as a transient/retryable infrastructure failure — distinct from a
    query that executed successfully and returned no rows. The REST layer maps it
    to HTTP 503 so clients can retry rather than misread it as a 404.
    """


class QueryError(Exception):
    """A query that Neo4j could serve failed anyway (#34).

    Raised by :meth:`GraphDBConnection._run_query` for everything that is not a
    :class:`DatabaseUnavailableError`: a Cypher error, or bad data such as an
    unparseable date reaching ``datetime()``. Retrying will not help. The REST
    layer maps it to HTTP 500, so a broken query is never read as "no rows".
    """


class DatasetType(Enum):
    FlatbedScan = 'FlatbedScanDataset'
    PGSRaw = 'PGSRaw'
    SpectralRaw = 'SpectralRaw'
    PGSProcessed = 'PGSProcessed'
    SpectralProcessed = 'SpectralProcessed'
    Registered = 'Registered'
    WebProcessed = 'WebProcessed'

    def __str__(self):
        return f'{self.value}'


# Raw datasets hang off an EduceLabID directly (BELONGS_TO). Processed datasets
# do not -- they are Process outputs, reached through the Pipeline that runs FOR
# the EduceLabID. Both are "datasets" to callers, so the dataset queries below
# union the two paths.
_RAW_DATASET_LABELS = ['FlatbedScanDataset', 'PGSRaw', 'SpectralRaw']
_PROCESSED_DATASET_LABELS = ['PGSProcessed', 'SpectralProcessed',
                             'Registered', 'WebProcessed']
_DATASET_LABELS = _RAW_DATASET_LABELS + _PROCESSED_DATASET_LABELS
# Datasets that carry a `released` flag: everything but flatbed negatives, which
# are not published and have no `path` to address a release by.
_RELEASABLE_DATASET_LABELS = [l for l in _DATASET_LABELS if l != 'FlatbedScanDataset']


# Cypher predicate for "a dataset is fully complete": the `complete` flag is
# "True" AND it has no missing / zero-byte / short / bad-format files. This is
# the Cypher twin of cli/scan_completeness.py `_is_fully_complete` — keep the two
# in sync. `coalesce(..., 0)` preserves the flag-only behaviour for legacy nodes
# loaded before the count columns existed (their missing counts read as 0, i.e.
# clean), exactly as the Python rule defaults those counts to 0. Assumes the
# dataset is bound to `d`.
_FULLY_COMPLETE_PREDICATE = (
    'd.complete = "True" '
    'AND coalesce(d.missing_files, 0) = 0 '
    'AND coalesce(d.zero_byte_files, 0) = 0 '
    'AND coalesce(d.short_files, 0) = 0 '
    'AND coalesce(d.bad_format_files, 0) = 0'
)
_FULLY_COMPLETE_CYPHER = f'AND {_FULLY_COMPLETE_PREDICATE}'


def _any_label(labels: list[str]) -> str:
    """`d:A OR d:B OR ...` -- a label test built from one of the lists above."""
    return ' OR '.join(f'd:{label}' for label in labels)


def _upstream_input_cypher(var: str, label: str, path_param: str) -> str:
    """Bind a processed dataset used as a Process input, scoped to `e`'s artifact.

    REG/WEB inputs come from an earlier pipeline, so they cannot be scoped to
    the current one -- but a bare path lookup is global, and a mistyped path
    would silently wire in another artifact's data. Every processed dataset
    reaches its EduceLabID through its own Process and Pipeline, so scope on
    that instead; the undirected REPLACES walk keeps a UUID replacement on
    either side of the chain matching.
    """
    return f"""
            MATCH ({var}:{label} {{path: ${path_param}}})
                  <-[:OUTPUT]-(:Process)-[:STAGE_OF]->(:Pipeline)-[:FOR]->({var}_e:EduceLabID)
            WHERE ({var}_e)-[:REPLACES*0..]-(e)"""


# Identity of the artifact `n` that EduceLabID `e` is ASSIGNED_TO: its own
# labels and name, the PHerc / Cornice / Pezzo names in its hierarchy, its
# immediate HAS-parent, and the PHerc node (as `pherc`) for scroll-level fields.
# Rows come out per UUID with PHercs first, then by name, so a UUID assigned to
# several artifacts always reports the same one first. Read with
# `GraphDBConnection._artifact_identity`.
_ARTIFACT_IDENTITY_CYPHER = """
    OPTIONAL MATCH (n)<-[:HAS]-(parent1)
    OPTIONAL MATCH (parent1)<-[:HAS]-(parent2)
    WITH e, n, parent1,
         CASE
             WHEN 'PHerc' IN labels(n) THEN n
             WHEN 'PHerc' IN labels(parent1) THEN parent1
             WHEN 'PHerc' IN labels(parent2) THEN parent2
         END AS pherc,
         CASE
             WHEN 'Cornice' IN labels(n) THEN n
             WHEN 'Cornice' IN labels(parent1) THEN parent1
         END AS cornice,
         CASE
             WHEN 'Pezzo' IN labels(n) THEN n
         END AS pezzo
    RETURN e.uuid AS uuid,
           labels(n) AS node_labels,
           n.displayName AS display_name,
           pherc.displayName AS pherc_name,
           cornice.displayName AS cornice_name,
           pezzo.displayName AS pezzo_name,
           labels(parent1) AS parent_labels,
           parent1.displayName AS parent_name,
           pherc
    ORDER BY uuid,
             CASE WHEN n:PHerc THEN 0 WHEN n:Cornice THEN 1 ELSE 2 END,
             pherc_name, cornice_name, pezzo_name
"""


def _dataset_sources_cypher(anchor: str) -> str:
    """Cypher binding every dataset reachable from `anchor`, an EduceLabID.

    Raw and processed datasets sit on different edges, so this unions the two
    and projects a uniform shape: `d`, `date_end`, `is_complete`, `pipeline_id`,
    `pipeline_version` and `proc_status`. A processed node carries no completeness flag or timing
    of its own, so both are read off the Process that produced it -- "complete"
    there means the stage finished, the analogue of a raw scan's file checks.

    A processed dataset yields one row, from its newest Process (by
    ``start_time``), even if several Processes OUTPUT to it -- otherwise the
    rows differ in status and the UNION can't fold them, so one path comes
    back twice with conflicting ``complete`` (#12). Raw scans are one node per
    scan ``uuid`` and need no such step.

    Uses the scoped `CALL (anchor) {{ ... }}` variable-scope clause, which needs
    Neo4j 5.23 or newer (production runs 5.26). The older importing-`WITH` form
    still parses there but logs a deprecation notification on every call.
    """
    return f"""
        CALL ({anchor}) {{
            MATCH ({anchor})<-[:BELONGS_TO]-(d)
            WHERE {_any_label(_RAW_DATASET_LABELS)}
            RETURN d,
                   d.date_end AS date_end,
                   ({_FULLY_COMPLETE_PREDICATE}) AS is_complete,
                   null AS pipeline_id,
                   null AS pipeline_version,
                   null AS proc_status
        UNION
            MATCH ({anchor})<-[:FOR]-(ppline:Pipeline)<-[:STAGE_OF]-(proc:Process)-[:OUTPUT]->(d)
            WHERE {_any_label(_PROCESSED_DATASET_LABELS)}
            WITH d, ppline, proc ORDER BY proc.start_time DESC
            WITH d, collect({{ppline: ppline, proc: proc}})[0] AS newest
            RETURN d,
                   newest.proc.end_time AS date_end,
                   (newest.proc.status = "completed") AS is_complete,
                   newest.ppline.pipeline_id AS pipeline_id,
                   newest.ppline.version AS pipeline_version,
                   newest.proc.status AS proc_status
        }}
    """


# The raw dataset label each proc_type's work-list scans. Neo4j cannot
# parameterize a label, so the query interpolates one -- looked up here rather
# than accepted from the caller, which makes injection structurally impossible.
_CANDIDATE_LABELS = {'SPEC': 'SpectralRaw', 'PGS': 'PGSRaw'}

# The work-lists whose inputs are earlier stages' published outputs, not raw
# scans (#66). Inputs are in the order the submitter takes them, under the keys
# acquisition-workflow's InputSpecs use; the output is what marks an artifact
# done. Labels are looked up here, never taken from the caller.
_PROCESSED_WORKLISTS = {
    'REG': {'inputs': (('pgs', 'PGSProcessed'), ('spec', 'SpectralProcessed')),
            'output': 'Registered'},
    'WEB': {'inputs': (('pgs', 'PGSProcessed'), ('spec', 'SpectralProcessed'),
                       ('reg', 'Registered')),
            'output': 'WebProcessed'},
}
_WORKLIST_PROC_TYPES = sorted([*_CANDIDATE_LABELS, *_PROCESSED_WORKLISTS])


# The `_YYYYMMDD_HHMMSS` that ends every processed dataset's directory name.
_DATASET_TIMESTAMP = re.compile(r'_(\d{8}_\d{6})$')


def _path_order_key(path: str | None) -> tuple[str, list]:
    """Orders output paths oldest to newest: by timestamp, then by path.

    The timestamp comes first because a relabelled tray has datasets under both
    its old and new names. Paths without one sort oldest. Same order as
    acquisition-workflow's `common.newest_first()`, reversed.

    The path compares in natsort's default order, digit runs as numbers:
    `re.split` with a group always yields text at even indices and digits at odd
    ones, so lists compare like with like.
    """
    path = path or ''
    m = _DATASET_TIMESTAMP.search(path)
    natural = [int(c) if i % 2 else c for i, c in enumerate(re.split(r'(\d+)', path))]
    return (m.group(1) if m else '', natural)


def _newer(a, b) -> bool:
    """Whether `a` is a later timestamp than `b`, tolerating missing values.

    Neo4j hands back DateTime objects, which compare directly; a null sorts
    oldest so a scan with no date_end never displaces one that has it.
    """
    if a is None:
        return False
    if b is None:
        return True
    return a > b


def _as_datetime(value) -> datetime | None:
    """A dataset's `date_end` as a timezone-aware datetime, for comparing.

    Raw scans carry a Neo4j DateTime; processed datasets carry the Process's
    `end_time`, a client-written ISO string. A missing or unparseable value is
    None, so it sorts oldest via `_newer` rather than raising. A naive value is
    taken as UTC, as Cypher's `datetime()` does.
    """
    if hasattr(value, 'to_native'):
        value = value.to_native()
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(('Z', 'z')):
            text = text[:-1] + '+00:00'
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# Search and sort for get_pipeline_summaries_page, the pipeline UI's rules so
# moving its paging to the server changes no result. A search folds to
# lowercase words, split on punctuation and between letters and digits, so
# "PHerc6", "pherc 6" and "PHerc. 6" all read "pherc 6".
_SEARCH_WORDS = re.compile(r"[^\W\d_]+|\d+")


def _fold(text: str) -> str:
    return " ".join(_SEARCH_WORDS.findall(text.lower()))


def _natural_key(text: str | None) -> list[tuple]:
    """Sort key under which PHerc2 < PHerc10 and 2.2.0 < 2.10.0."""
    return [
        (1, int(chunk), "") if chunk.isdigit() else (0, 0, chunk.lower())
        for chunk in re.split(r"(\d+)", text or "")
        if chunk
    ]


# `label` is the name the UI shows (#80); `dataset_name` stays so searches
# written against the old "PHerc90 Cornice 1" form still match.
_PIPELINE_SEARCH_FIELDS = ('label', 'dataset_name', 'artifact_uuid', 'pipeline_id',
                           'proc_types', 'version', 'status')
# sort name -> (default direction, key). Ties break on pipeline_id.
PIPELINE_SORTS = {
    'started': ('desc', lambda p: p['start_time'] or ''),
    'type': ('asc', lambda p: ' '.join(p['proc_types'])),
    # Unversioned pipelines sort below every versioned one when newest-first.
    'version': ('desc', lambda p: (bool(p['version']), _natural_key(p['version']))),
    'artifact': ('asc', lambda p: _natural_key(p['label'])),
    'status': ('asc', lambda p: p['status'] or ''),
}


def _page_pipeline_summaries(rows: list[dict], search: str | None, sort: str,
                             direction: str | None, offset: int, limit: int | None) -> dict:
    """Filter, sort and slice pipeline summaries; see get_pipeline_summaries_page."""
    if sort not in PIPELINE_SORTS:
        raise ValueError(f"Unknown sort {sort!r}; expected one of {list(PIPELINE_SORTS)}")
    if direction not in (None, 'asc', 'desc'):
        raise ValueError(f"Unknown direction {direction!r}; expected 'asc' or 'desc'")
    total = len(rows)

    # A search of only punctuation folds to nothing and matches everything. One
    # ending in a space or punctuation must end on a word, so "PHerc. 6," skips
    # PHerc. 60.
    needle = _fold(search or '')
    if needle:
        if not search[-1].isalnum():
            needle += ' '

        def text(row, field):
            value = row.get(field)
            return ' '.join(value) if isinstance(value, list) else (value or '')
        rows = [row for row in rows
                if any(needle in _fold(text(row, f)) + ' ' for f in _PIPELINE_SEARCH_FIELDS)]

    default_direction, key = PIPELINE_SORTS[sort]
    direction = direction or default_direction
    rows = sorted(rows, key=lambda row: (key(row), row['pipeline_id']),
                  reverse=direction == 'desc')
    end = None if limit is None else offset + limit
    return {'rows': rows[offset:end], 'matched': len(rows), 'total': total,
            'sort': sort, 'dir': direction}


class GraphDBConnection:
    logger = logging.getLogger('educelab.hercdb')
    uri: str = None
    user: str = None
    driver = None

    def __init__(self, uri, user, password) -> None:
        """Create a new connection to the graph database."""
        self.uri = uri
        self.user = user
        self.driver = GraphDatabase.driver(uri, auth=(user, password))
        self.logger.info("Initialized GraphDBConnection to %s as user %s", uri, user)

    def __del__(self) -> None:
        """Ensure the driver is closed on deletion of the instance."""
        self.close()

    def close(self) -> None:
        """Close the driver connection."""
        if self.driver is not None:
            self.driver.close()

    def verify_connection(self) -> bool:
        """Verify the connection to the database."""
        try:
            self.driver.verify_connectivity()
            return True
        except Exception as e:
            self.logger.debug('failed to connect', exc_info=e)
            return False
    
    def _run_query(self, query, **params) -> tuple:
        try:
            records, summary, keys = self.driver.execute_query(
                query,
                **params,
                database_="neo4j",
            )
            self.logger.debug("Query executed successfully: %s", query.strip().replace('\n', ' '))
            return records, summary, keys
        except _UNAVAILABLE_ERRORS as e:
            # Neo4j couldn't serve the query (down for backup, starting, panicked).
            # Propagate as a distinct error so the REST layer returns 503, not a
            # misleading 404 that a swallowed None would produce.
            self.logger.error("Neo4j unavailable for query: %s",
                              query.strip().replace('\n', ' '), exc_info=e)
            raise DatabaseUnavailableError(str(e)) from e
        except Exception as e:
            # Raise rather than return no rows: a caller can't tell a failed
            # query from an empty result, and writes would vanish silently (#34).
            self.logger.error("Query failed: %s", query.strip().replace('\n', ' '), exc_info=e)
            raise QueryError(str(e)) from e

    def _delete_all(self) -> None:
        """Delete all nodes and relationships in the database. Use with caution!"""
        records, summary, keys = self.driver.execute_query(
            """
            MATCH (n)
            DETACH DELETE n
            """,
            database_="neo4j",
        )

    def _return_all(self) -> None:
        """Return all nodes in the database. Use for debugging only."""
        records, summary, keys = self.driver.execute_query(
            """
            MATCH (n)
            RETURN  n
            """,
            database_="neo4j",
        )
        self.logger.debug(records)
        self.logger.debug(summary)
        self.logger.debug(keys)

    def _node_count(self) -> int:
        record, keys, summary = self.driver.execute_query(
            """
            MATCH (n)
            RETURN count(n)
            """,
            database_="neo4j",
        )
        count = record[0]['count(n)']
        assert isinstance(count, int)
        return count

    @staticmethod
    def _serialize_dataset(record) -> dict:
        """Convert a Neo4j dataset record to a JSON-safe dict.

        A processed dataset node holds only its `path`, so the `date_end`,
        `status` and `complete` it is reported with, plus the `pipeline_id` and
        `version` of the pipeline that produced it, come from the Process and
        Pipeline rather than the node itself (`version` is None where the
        Pipeline recorded none, as before 0.3.8). It gets
        `complete` as the same "True"/"False" string `normalize_complete` writes
        on raw scans, so a consumer can gate on one field across both kinds
        without knowing which branch a row came from.

        What marks a row as processed is its label, not the presence of any
        Process property: the two branches of `_dataset_sources_cypher` are
        partitioned by label, so `ds_type` *is* the branch. Gating on a property
        that merely happens to be populated (`pipeline_id`, `proc_status`) would
        silently drop status, timing and completeness for any row where that
        property were ever absent -- and a processed dataset with no `complete`
        reads as incomplete downstream, i.e. it disappears.
        """
        ds = dict(record['d'])
        ds['type'] = record['ds_type']
        if record['ds_type'] in _PROCESSED_DATASET_LABELS:
            ds['pipeline_id'] = record['pipeline_id']
            ds['version'] = record['pipeline_version']
            ds['status'] = record['proc_status']
            ds['date_end'] = record['date_end']
            ds['complete'] = str(record['proc_status'] == 'completed')
        for key, value in ds.items():
            if not isinstance(value, (str, int, float, bool, type(None), list, dict)):
                ds[key] = str(value)
        return ds

    def _get_node_id(self, node_type, pherc_display_name, cornice_display_name=None, pezzo_display_name=None, disegni_name=None) -> str | None:
        """
        Returns the Neo4j node id for PHerc, Cornice, or Pezzo node.
        
        Args:
            node_type (str): Type of the node ("PHerc", "Cornice", "Pezzo", or "Disegni").
            pherc_display_name (str): Display name of the PHerc.
            cornice_display_name (str, optional): Display name of the Cornice (required if node_type is "Cornice" or "Pezzo" under Cornice).
            pezzo_display_name (str, optional): Display name of the Pezzo (required if node_type is "Pezzo").
            disegni_name (str, optional): Name of the Disegni (required if node_type is "Disegni").    
        """
        if node_type == "PHerc":
            query = "MATCH (n:PHerc {displayName: $pherc_display_name}) RETURN elementId(n) AS node_id"
            params = {"pherc_display_name": pherc_display_name}
        elif node_type == "Cornice":
            query = """
                MATCH (p:PHerc {displayName: $pherc_display_name})-[:HAS]->(n:Cornice {displayName: $cornice_display_name})
                RETURN elementId(n) AS node_id
            """
            params = {"pherc_display_name": pherc_display_name, "cornice_display_name": cornice_display_name}
        elif node_type == "Pezzo":
            if cornice_display_name:
                query = """
                    MATCH (p:PHerc {displayName: $pherc_display_name})-[:HAS]->(c:Cornice {displayName: $cornice_display_name})-[:HAS]->(n:Pezzo {displayName: $pezzo_display_name})
                    RETURN elementId(n) AS node_id
                """
                params = {"pherc_display_name": pherc_display_name, "cornice_display_name": cornice_display_name, "pezzo_display_name": pezzo_display_name}
            else:
                query = """
                    MATCH (p:PHerc {displayName: $pherc_display_name})-[:HAS]->(n:Pezzo {displayName: $pezzo_display_name})
                    RETURN elementId(n) AS node_id
                """
                params = {"pherc_display_name": pherc_display_name, "pezzo_display_name": pezzo_display_name}     
        elif node_type == "Disegni":
            query = """
                MATCH (p:PHerc {displayName: $pherc_display_name})<-[:DEPICTS]-(n:Disegni {name: $disegni_name})
                RETURN elementId(n) AS node_id
            """
            params = {"pherc_display_name": pherc_display_name, "disegni_name": disegni_name}
        else:
            print("Unsupported node type")
            return None

        records, _, _ = self._run_query(query, **params)
        if records and len(records) == 1:
            return records[0]['node_id']
        elif records and len(records) > 1:
            print("Error: Multiple nodes found.")
            return None
        else:
            print("Error: Node not found")
            return None

    # Structural / dataset labels that are NOT "metadata" about an artifact.
    # Anything attached to a PHerc/Cornice/Pezzo whose label is outside this set
    # (Author, Language, Unroller, CustodialInstitution, Disegni, ...) is treated
    # as metadata by get_artifact_info.
    _STRUCTURAL_LABELS = [
        'PHerc', 'Casetta', 'Cornice', 'Pezzo', 'EduceLabID',
        'FlatbedScanDataset', 'PGSRaw', 'SpectralRaw',
    ]

    @staticmethod
    def _primary_label(labels, prefer=('PHerc', 'Casetta', 'Cornice', 'Pezzo')) -> str | None:
        """Pick the most relevant label from a node's label set.

        PHerc nodes may also carry :Casetta; ``prefer`` decides which wins.
        Defaults to reporting such a node as 'PHerc'; pass a Casetta-first
        order when a Casetta parent should surface as 'Casetta'.
        """
        if not labels:
            return None
        for p in prefer:
            if p in labels:
                return p
        return labels[0]

    def get_artifact_info(self, pherc, cornice=None, pezzo=None) -> dict | None:
        """Full detail for a single artifact (PHerc / Cornice / Pezzo) resolved
        by exact displayName. Backs ``GET /artifacts?pherc=...``.

        Returns the node's own properties (displayName, aliases, backing, ...)
        plus its attached metadata nodes, the EduceLabID uuid(s) assigned to it,
        and child counts. Datasets are intentionally excluded (they hang off the
        EduceLabID; use the dataset endpoints). Children are summarized as counts,
        not expanded (use ``/subdivisions`` or a child lookup for detail).

        Returns ``None`` when no such node exists.
        """
        if pezzo:
            node_type = "Pezzo"
        elif cornice:
            node_type = "Cornice"
        else:
            node_type = "PHerc"

        node_id = self._get_node_id(node_type, pherc, cornice, pezzo)
        if node_id is None:
            return None

        records, _, _ = self._run_query("""
            MATCH (n) WHERE elementId(n) = $node_id
            OPTIONAL MATCH (n)<-[:ASSIGNED_TO]-(eid:EduceLabID)
            OPTIONAL MATCH (n)-[:HAS]->(child)
            WHERE child:Cornice OR child:Pezzo
            OPTIONAL MATCH (n)--(meta)
            WHERE NONE(l IN labels(meta) WHERE l IN $structural)
            WITH n,
                 collect(DISTINCT eid.uuid) AS educelabids,
                 collect(DISTINCT child) AS children,
                 collect(DISTINCT meta) AS metas
            RETURN n, educelabids,
                   size([c IN children WHERE 'Cornice' IN labels(c)]) AS cornici_count,
                   size([c IN children WHERE 'Pezzo' IN labels(c)]) AS pezzi_count,
                   metas
            """, node_id=node_id, structural=self._STRUCTURAL_LABELS)

        if not records:
            return None

        record = records[0]
        result = self._jsonify_props(dict(record['n']))
        result['type'] = node_type
        result.update(naming.describe(pherc, cornice, pezzo))
        result['educelabids'] = [u for u in record['educelabids'] if u]

        result['metadata'] = self._group_metadata(record['metas'])

        if node_type == "PHerc":
            result['cornici_count'] = record['cornici_count']
            result['pezzi_count'] = record['pezzi_count']
        elif node_type == "Cornice":
            result['pezzi_count'] = record['pezzi_count']

        return result

    @classmethod
    def _group_metadata(cls, metas) -> dict:
        """Metadata nodes keyed by label: one node's properties as a dict, or a
        list of them when several nodes share the label."""
        metadata = {}
        for meta in metas:
            if meta is None:
                continue
            label = next(iter(meta.labels))
            props = cls._jsonify_props(dict(meta))
            if label in metadata:
                if isinstance(metadata[label], list):
                    metadata[label].append(props)
                else:
                    metadata[label] = [metadata[label], props]
            else:
                metadata[label] = props
        return metadata

    @staticmethod
    def _jsonify_props(props: dict) -> dict:
        """Convert any non-JSON-safe values (e.g. Neo4j DateTime) to strings."""
        for key, value in list(props.items()):
            if not isinstance(value, (str, int, float, bool, type(None), list, dict)):
                props[key] = str(value)
        return props


    def find_node_type_connected_to_object_node(self, obj_node_type, display_name, connected_node_type: str) -> tuple:
        """Find nodes of a specific type connected to an object node by its display name."""
        query = f"""
            MATCH (n:{obj_node_type} {{displayName:$display_name}})--(c:{connected_node_type})
            RETURN c
        """
        records, summary, keys = self._run_query(
            query,
            display_name=display_name
        )
        return records, summary, keys
    
    def find_artifact_name_by_uuid(self, uuid) -> dict | None:
        """
        Looks up the PHerc, Cornice, and Pezzo display names for a given UUID.

        Args:
            uuid (str): The UUID to look up.

        Returns:
            dict: A dictionary with keys 'pherc', 'cornice', and 'pezzo'.
                  Values are the display names or None if not applicable.
                  Returns None if the UUID is not found.

        Delegates to ``find_artifact_names_by_uuids`` so the two cannot drift.
        It previously ran its own copy of the query and returned ``records[0]``,
        which is only well defined while a uuid yields exactly one row -- 28
        EduceLabIDs yield several, and Cypher guarantees no order without an
        ORDER BY, so for those the answer depended on the planner. The shared
        implementation picks the most specific name instead.
        """
        return self.find_artifact_names_by_uuids([uuid]).get(uuid)

    def find_artifact_names_by_uuids(self, uuids: list[str]) -> dict[str, dict]:
        """Bulk form of ``find_artifact_name_by_uuid``: many uuids, one query.

        Returns ``{uuid: {'pherc', 'cornice', 'pezzo'}}`` for the uuids that
        resolve. A uuid that is not assigned to any artifact is simply absent
        from the mapping, which is the dict analogue of the single-uuid method
        returning ``None`` -- so a caller can keep using ``.get(uuid)`` and
        treat a miss the same way.

        Exists because ``get_all_pipeline_summaries`` needs a name for every
        pipeline in the database; asking one uuid at a time made that endpoint
        cost a round trip per pipeline.
        """
        if not uuids:
            return {}

        records, _, _ = self._run_query("""
            MATCH (e:EduceLabID)-[:ASSIGNED_TO]->(n)
            WHERE e.uuid IN $uuids
            OPTIONAL MATCH (n)<-[:HAS]-(parent1)
            OPTIONAL MATCH (parent1)<-[:HAS]-(parent2)
            WITH e, n, parent1, parent2,
                 CASE
                     WHEN 'PHerc' IN labels(n) THEN n
                     WHEN 'PHerc' IN labels(parent1) THEN parent1
                     WHEN 'PHerc' IN labels(parent2) THEN parent2
                 END AS pherc,
                 CASE
                     WHEN 'Cornice' IN labels(n) THEN n
                     WHEN 'Cornice' IN labels(parent1) THEN parent1
                 END AS cornice,
                 CASE
                     WHEN 'Pezzo' IN labels(n) THEN n
                 END AS pezzo
            RETURN e.uuid AS uuid,
                   pherc.displayName AS pherc_name,
                   cornice.displayName AS cornice_name,
                   pezzo.displayName AS pezzo_name
            """, uuids=list(uuids))

        # One uuid can yield several rows: 28 EduceLabIDs in production are
        # ASSIGNED_TO more than one node (a Cornice *and* the PHerc above it,
        # say), and the two OPTIONAL MATCHes can multiply rows further -- five,
        # at worst. Keep the most specific name, so "PHerc72 Cornice Cass.7"
        # wins over the bare "PHerc72" that the same uuid also produces.
        # Neo4j gives no row order without an ORDER BY, so picking by position
        # would make the answer depend on the planner.
        best: dict[str, dict] = {}
        for r in (records or []):
            candidate = {
                'pherc': r['pherc_name'],
                'cornice': r['cornice_name'],
                'pezzo': r['pezzo_name'],
            }
            uuid = r['uuid']
            if uuid not in best or self._name_rank(candidate) > self._name_rank(best[uuid]):
                best[uuid] = candidate

        return best

    def _name_rank(self, parts: dict) -> tuple:
        """Sort key picking the most specific of several names for one uuid.

        More parts beats fewer; the formatted name breaks ties so the result
        never depends on the order Neo4j happened to return rows in.
        """
        return (
            parts.get('pezzo') is not None,
            parts.get('cornice') is not None,
            parts.get('pherc') is not None,
            self._format_dataset_name(parts),
        )

    def educelabid_exists(self, uuid: str) -> bool:
        """Whether an EduceLabID node with this ``uuid`` exists, assigned or not.

        Lets the dataset endpoints tell "no datasets" (200 ``[]``) from "no such
        EduceLabID" (404).
        """
        records, _, _ = self._run_query(
            "MATCH (e:EduceLabID {uuid: $uuid}) RETURN count(e) > 0 AS found",
            uuid=uuid,
        )
        return bool(records) and records[0]["found"]

    def pherc_exists(self, display_name: str) -> bool:
        """Whether a PHerc node with this exact ``displayName`` exists."""
        records, _, _ = self._run_query(
            "MATCH (ph:PHerc {displayName: $name}) RETURN count(ph) > 0 AS found",
            name=display_name,
        )
        return bool(records) and records[0]["found"]

    def find_artifact_location_by_uuid(self, uuid: str) -> dict | None:
        """Lightweight UUID -> artifact bridge. Backs ``GET /artifacts/{uuid}``.

        Returns the type and displayName of the node the UUID is assigned to,
        the PHerc/Cornice/Pezzo names in its hierarchy, and its immediate
        ``HAS``-parent (with a Casetta parent surfaced as such). Deliberately
        lighter than ``get_artifact_info`` (no metadata/counts); a caller who
        needs full detail re-queries by name. Returns ``None`` if the UUID is
        not assigned to any artifact.

        A UUID assigned to several artifacts (28 on the graph, by design)
        reports the first in `_ARTIFACT_IDENTITY_CYPHER`'s order, the same one
        `list_artifacts` reports it as.
        """
        records, _, _ = self._run_query(f"""
            MATCH (e:EduceLabID {{uuid: $uuid}})-[:ASSIGNED_TO]->(n)
            {_ARTIFACT_IDENTITY_CYPHER}
            LIMIT 1
            """, uuid=uuid)

        if not records:
            return None
        return self._artifact_identity(records[0])

    def _artifact_identity(self, r) -> dict:
        """The identity dict from one `_ARTIFACT_IDENTITY_CYPHER` row."""
        parent = None
        if r['parent_name'] is not None:
            parent = {
                'type': self._primary_label(
                    r['parent_labels'],
                    prefer=('Casetta', 'PHerc', 'Cornice', 'Pezzo'),
                ),
                'displayName': r['parent_name'],
            }
        return {
            'type': self._primary_label(r['node_labels']),
            'displayName': r['display_name'],
            'pherc': r['pherc_name'],
            'cornice': r['cornice_name'],
            'pezzo': r['pezzo_name'],
            'parent': parent,
            **naming.describe(r['pherc_name'], r['cornice_name'], r['pezzo_name']),
        }

    def list_artifacts(self) -> list[dict]:
        """Every artifact that has an EduceLabID, with dataset counts per type.
        Backs ``GET /artifacts`` with no parameters.

        One row per assigned UUID, ordered by PHerc / Cornice / Pezzo name:
        ``uuid``, the identity ``find_artifact_location_by_uuid`` gives (``type``,
        ``displayName``, ``pherc``, ``cornice``, ``pezzo``, ``parent``) plus its
        composed ``location``; ``artifacts``, every artifact the UUID is
        assigned to (one, except for the 28 shared UUIDs, whose identity is the
        first of these); ``tray``, the tray's own ``{kind, method, label,
        papyri}`` from ``naming.describe_tray`` (#47); ``datasets``; and
        ``catalogue``.

        ``datasets`` maps each dataset type the UUID has to ``{count, complete,
        failed, released, newest_complete_version}``, pooled across the
        REPLACES chain as the dataset reads are, one per dataset. ``complete``
        follows ``newest_completed``: the strict file-count rule for a raw scan,
        a finished Process for a processed dataset. ``failed`` counts processed
        datasets whose Process failed. ``released`` counts datasets both
        released and complete -- what a viewer can see. The version is the
        pipeline's on the complete processed dataset with the latest end time,
        and None for raw types or when that pipeline recorded none.

        ``catalogue`` is ``{author, work, language}`` from the artifact's PHerc
        (names joined with "; " if there are several). Artifacts without an
        EduceLabID can hold no datasets and are not listed; ``/pherc`` and
        ``/subdivisions`` cover them.
        """
        identity_rows, _, _ = self._run_query(f"""
            MATCH (e:EduceLabID)-[:ASSIGNED_TO]->(n)
            {_ARTIFACT_IDENTITY_CYPHER}
            """)
        if not identity_rows:
            return []

        catalogue_rows, _, _ = self._run_query("""
            MATCH (p:PHerc)
            RETURN elementId(p) AS id,
                   p.literary_work AS work,
                   [(p)-[:AUTHORED_BY]->(a:Author) | a.name] AS authors,
                   [(p)-[:HAS_LANGUAGE]->(l:Language) | l.name] AS languages
            """)
        catalogues = {
            r['id']: {
                'author': '; '.join(sorted(r['authors'])) or None,
                'work': r['work'],
                'language': '; '.join(sorted(r['languages'])) or None,
            }
            for r in catalogue_rows or []
        }

        count_rows, _, _ = self._run_query(f"""
            MATCH (e:EduceLabID) WHERE (e)-[:ASSIGNED_TO]->()
            MATCH (e)-[:REPLACES*0..]->(pred:EduceLabID)
            {_dataset_sources_cypher('pred')}
            WITH DISTINCT e, d, date_end, is_complete, pipeline_version, proc_status
            WITH e.uuid AS uuid, d, date_end, is_complete, pipeline_version, proc_status,
                 [l IN labels(d) WHERE l IN $dataset_labels][0] AS ds_type
            RETURN uuid, ds_type,
                   count(d) AS count,
                   sum(CASE WHEN is_complete THEN 1 ELSE 0 END) AS complete,
                   sum(CASE WHEN proc_status = 'failed' THEN 1 ELSE 0 END) AS failed,
                   sum(CASE WHEN is_complete AND d.released = true THEN 1 ELSE 0 END) AS released,
                   collect(CASE WHEN is_complete AND ds_type IN $processed
                                THEN {{date_end: date_end, version: pipeline_version}} END) AS finished
            """, dataset_labels=_DATASET_LABELS, processed=_PROCESSED_DATASET_LABELS)
        datasets = defaultdict(dict)
        for r in count_rows or []:
            # Compared in Python, not Cypher: processed end times are
            # client-written strings, and `datetime()` raises on a bad one.
            newest = None
            for run in r['finished']:
                ended = _as_datetime(run['date_end'])
                if newest is None or _newer(ended, newest[0]):
                    newest = (ended, run['version'])
            datasets[r['uuid']][r['ds_type']] = {
                'count': r['count'],
                'complete': r['complete'],
                'failed': r['failed'],
                'released': r['released'],
                'newest_complete_version': newest[1] if newest else None,
            }

        rows = OrderedDict()
        for r in identity_rows:
            identity = self._artifact_identity(r)
            identity['location'] = self._format_dataset_name(identity)
            row = rows.get(r['uuid'])
            if row is None:
                pherc = r['pherc']
                rows[r['uuid']] = row = {
                    'uuid': r['uuid'],
                    **identity,
                    'artifacts': [],
                    'datasets': datasets.get(r['uuid'], {}),
                    'catalogue': (catalogues.get(pherc.element_id) if pherc is not None else None)
                                 or {'author': None, 'work': None, 'language': None},
                }
            row['artifacts'].append(identity)
        for row in rows.values():
            row['tray'] = naming.describe_tray(row['artifacts'])

        def name_key(row):
            return tuple(row[k] or '' for k in ('pherc', 'cornice', 'pezzo', 'uuid'))
        return sorted(rows.values(), key=name_key)

    def list_all_pherc_display_names(self) -> list[dict]:
        """List every PHerc node, flagging which are also labeled :Casetta.

        Returns:
            List of dicts with keys 'display_name' (str) and 'is_casetta' (bool),
            ordered by displayName.

        Falls back to `name` / first alias when `displayName` is null so the
        scan-completeness walk never emits a nameless PHerc row (post-migration
        every node has a displayName; this guards any residual/un-migrated data).
        """
        records, _, _ = self._run_query("""
            MATCH (ph:PHerc)
            WITH ph, coalesce(ph.displayName, ph.name, head(coalesce(ph.aliases, []))) AS display_name
            RETURN display_name,
                   'Casetta' IN labels(ph) AS is_casetta
            ORDER BY display_name
            """)
        if not records:
            return []
        return [
            {'display_name': r['display_name'], 'is_casetta': r['is_casetta']}
            for r in records
        ]

    def list_phercs(self) -> list[dict]:
        """Every papyrus, one summary row each. Backs ``GET /pherc``.

        Each row is ``{displayName, label, label_parts, kind, literary_work,
        unrolling_status, metadata, cornici_count, pezzi_count}``. ``label``,
        ``label_parts`` and ``kind`` are ``naming``'s, as on ``/artifacts``
        (#79). ``metadata`` holds the Author and Language in the shape
        ``get_artifact_info`` gives them (a label is absent when the scroll has
        none), and the counts are its direct Cornice / Pezzo children, as
        ``/artifacts`` counts them. Both counts come from the graph, not the
        CSV-loaded ``cornici_count`` / ``pezzi_count`` properties on the node.

        PHerc nodes that aren't papyri (``naming.is_papyrus``) are left out: the
        drawer placeholders and the loose material. Their trays stay listed on
        ``/artifacts``. The scan-completeness walk uses
        ``list_all_pherc_display_names`` instead, because it must cover every
        node. Ordered by displayName (as text).
        """
        records, _, _ = self._run_query("""
            MATCH (p:PHerc)
            RETURN p.displayName AS displayName,
                   p.literary_work AS literary_work,
                   p.unrolling_status AS unrolling_status,
                   [(p)-[:AUTHORED_BY]->(a:Author) | a]
                     + [(p)-[:HAS_LANGUAGE]->(l:Language) | l] AS metas,
                   COUNT { (p)-[:HAS]->(:Cornice) } AS cornici_count,
                   COUNT { (p)-[:HAS]->(:Pezzo) } AS pezzi_count
            ORDER BY displayName
            """)
        return [
            {
                'displayName': r['displayName'],
                'label': naming.label(r['displayName']),
                'label_parts': naming.label_parts(r['displayName']),
                'kind': naming.object_kind(r['displayName']),
                'literary_work': r['literary_work'],
                'unrolling_status': r['unrolling_status'],
                'metadata': self._group_metadata(r['metas']),
                'cornici_count': r['cornici_count'],
                'pezzi_count': r['pezzi_count'],
            }
            for r in records or []
            # Assumption Q-19: "folded sheet", "frammento di papiro ercolanese"
            # and "s.n. frammenti 1-2" are loose material, so not listed here.
            if naming.is_papyrus(r['displayName'])
        ]

    def list_cornici_and_pezzi_for_pherc(self, pherc_display_name) -> dict | None:
        """Full Cornici + Pezzi listing for a PHerc. Backs ``GET /subdivisions``.

        Each node (the PHerc itself, every Cornice, every Pezzo) is reported as
        ``{displayName, aliases, educelabids, parent, kind, method, label,
        label_parts, shared_with}`` — the resolution surface, the UUID bridge,
        the node's immediate parent (so a nested Pezzo can be shown under its
        Cornice), what the object is (``naming.describe``), and the objects of
        *other* papyri on the same tray (#47): ``[{uuid, pherc, cornice, pezzo,
        label}]``, empty when the tray is not shared. ``parent`` is ``{type, displayName}`` (e.g. a
        Pezzo nested under a Cornice carries ``{'type': 'Cornice', ...}``, a Pezzo
        directly under the PHerc carries ``{'type': 'PHerc', ...}``) or ``None`` for
        the PHerc itself. No other physical characteristics are included (those live
        on the ``/artifacts`` detail view). Returns ``None`` if the PHerc doesn't exist.
        """
        records, _, _ = self._run_query("""
            MATCH (ph:PHerc {displayName:$pherc_display_name})
            OPTIONAL MATCH (ph)<-[:ASSIGNED_TO]-(pe:EduceLabID)
            WITH ph, collect(DISTINCT pe.uuid) AS ph_uuids
            OPTIONAL MATCH (ph)-[:HAS*1..2]->(node)
            WHERE node:Cornice OR node:Pezzo
            OPTIONAL MATCH (parent)-[:HAS]->(node)
            OPTIONAL MATCH (node)<-[:ASSIGNED_TO]-(eid:EduceLabID)
            RETURN ph.displayName AS ph_display,
                   ph.aliases AS ph_aliases,
                   ph_uuids,
                   node.displayName AS node_display,
                   node.aliases AS node_aliases,
                   labels(node) AS node_labels,
                   parent.displayName AS parent_display,
                   labels(parent) AS parent_labels,
                   collect(DISTINCT eid.uuid) AS educelabids
            ORDER BY node_display
            """, pherc_display_name=pherc_display_name)

        if not records:
            return None

        first = records[0]
        pherc = first['ph_display']
        on_tray = self._artifacts_on_trays(pherc)

        def shared_with(uuids):
            return [
                {'uuid': uuid, **{k: a[k] for k in ('pherc', 'cornice', 'pezzo', 'label')}}
                for uuid in uuids for a in on_tray.get(uuid, []) if a['pherc'] != pherc
            ]

        ph_uuids = [u for u in (first['ph_uuids'] or []) if u]
        result = {
            'pherc': {
                'displayName': pherc,
                'aliases': first['ph_aliases'] or [],
                'educelabids': ph_uuids,
                'parent': None,
                **naming.describe(pherc),
                'shared_with': shared_with(ph_uuids),
            },
            'cornici': [],
            'pezzi': [],
        }
        for r in records:
            if r['node_display'] is None:
                continue  # PHerc exists but this row carried no child
            parent = None
            if r['parent_display'] is not None:
                parent = {
                    'type': self._primary_label(r['parent_labels']),
                    'displayName': r['parent_display'],
                }
            entry = {
                'displayName': r['node_display'],
                'aliases': r['node_aliases'] or [],
                'educelabids': [u for u in r['educelabids'] if u],
                'parent': parent,
            }
            if 'Cornice' in r['node_labels']:
                entry.update(naming.describe(pherc, r['node_display']))
                result['cornici'].append(entry)
            elif 'Pezzo' in r['node_labels']:
                in_cornice = parent is not None and parent['type'] == 'Cornice'
                entry.update(naming.describe(
                    pherc, r['parent_display'] if in_cornice else None, r['node_display']))
                result['pezzi'].append(entry)
            entry['shared_with'] = shared_with(entry['educelabids'])
        return result

    def _artifacts_on_trays(self, pherc_display_name) -> dict[str, list[dict]]:
        """uuid -> every artifact identity (with ``naming.describe`` fields) its
        EduceLabID is assigned to, for each EduceLabID on the PHerc or below."""
        records, _, _ = self._run_query(f"""
            MATCH (:PHerc {{displayName: $pherc}})-[:HAS*0..2]->()<-[:ASSIGNED_TO]-(e:EduceLabID)
            WITH DISTINCT e
            MATCH (e)-[:ASSIGNED_TO]->(n)
            {_ARTIFACT_IDENTITY_CYPHER}
            """, pherc=pherc_display_name)
        on_tray = defaultdict(list)
        for r in records or []:
            on_tray[r['uuid']].append(self._artifact_identity(r))
        return on_tray

    def fuzzy_find_node(
        self,
        name: str,
        label: str = "PHerc",
        parent_pherc: str | None = None,
        parent_cornice: str | None = None,
        threshold: int = 75,
        limit: int = 10,
    ) -> list[dict]:
        """Fuzzy lookup of PHerc / Cornice / Pezzo nodes by displayName.

        A standalone primitive: callers use the returned candidates to pick
        a node, then read its UUID / EduceLabID and use the existing
        ``find_*`` methods for everything else. Do not bake fuzzy matching
        into other endpoints; compose with this method instead.

        Args:
            name: The (potentially noisy) displayName to look up.
            label: One of ``"PHerc"``, ``"Cornice"``, ``"Pezzo"``.
            parent_pherc: Optional (fuzzy) PHerc displayName scoping
                ``Cornice`` / ``Pezzo`` lookups.
            parent_cornice: Optional (fuzzy) Cornice displayName scoping
                ``Pezzo`` lookups (forces the via-Cornice path; direct-
                under-PHerc Pezzi are excluded when this is set).
            threshold: 0-100 minimum similarity score (``rapidfuzz.fuzz.ratio``
                on whitespace-stripped lowercased displayNames) for a
                candidate to survive filtering.
            limit: Maximum number of ranked candidates to return.

        Returns:
            List of dicts ordered by ``score`` desc:
            ``{"node", "displayName", "score",
            "parent_pherc": {"displayName", "score"} | None,
            "parent_cornice": {"displayName", "score"} | None}``.
            Exact (after-normalize) matches short-circuit to score 100
            (all candidates sharing that normalized name are returned).
            When a parent name was not supplied, ``parent_*.score`` is
            ``None`` (the parent is contextual, not matched).
        """
        valid_labels = {"PHerc", "Cornice", "Pezzo"}
        if label not in valid_labels:
            raise ValueError(
                f"label must be one of {sorted(valid_labels)}, got {label!r}"
            )

        def _norm(s):
            return "".join((s or "").split()).lower()

        def _forms(node, dn):
            """All raw name forms to match a candidate against: its displayName
            plus every alias. Display still uses displayName; aliases only widen
            the match surface (uuid-sheet names, Casetta synonyms, variants)."""
            forms = [dn] if dn else []
            forms += [a for a in (node.get("aliases") or []) if a]
            return forms or [dn]

        query_norm = _norm(name)
        if not query_norm:
            return []

        # parent_*_matches: {displayName: score} for parents the caller
        # asked us to fuzzy-resolve. Stays None when the caller didn't
        # supply that parent name (parent info is then contextual only).
        parent_pherc_matches: dict | None = None
        parent_cornice_matches: dict | None = None

        # candidates: list of (node, displayName, parent_pherc_dn, parent_cornice_dn)
        candidates: list = []

        if label == "PHerc":
            records, _, _ = self._run_query(
                "MATCH (ph:PHerc) RETURN ph, ph.displayName AS dn"
            )
            candidates = [
                (r["ph"], r["dn"], None, None) for r in (records or [])
            ]

        elif label == "Cornice":
            if parent_pherc is not None:
                parent_hits = self.fuzzy_find_node(
                    parent_pherc, label="PHerc",
                    threshold=threshold, limit=limit,
                )
                if not parent_hits:
                    return []
                parent_pherc_matches = {
                    p["displayName"]: p["score"] for p in parent_hits
                }
                records, _, _ = self._run_query(
                    """
                    MATCH (ph:PHerc)-[:HAS]->(c:Cornice)
                    WHERE ph.displayName IN $parent_names
                    RETURN c, c.displayName AS dn, ph.displayName AS ph_dn
                    """,
                    parent_names=list(parent_pherc_matches.keys()),
                )
            else:
                records, _, _ = self._run_query(
                    """
                    MATCH (ph:PHerc)-[:HAS]->(c:Cornice)
                    RETURN c, c.displayName AS dn, ph.displayName AS ph_dn
                    """
                )
            candidates = [
                (r["c"], r["dn"], r["ph_dn"], None) for r in (records or [])
            ]

        else:  # Pezzo
            ph_names: list | None = None
            if parent_pherc is not None:
                parent_hits = self.fuzzy_find_node(
                    parent_pherc, label="PHerc",
                    threshold=threshold, limit=limit,
                )
                if not parent_hits:
                    return []
                parent_pherc_matches = {
                    p["displayName"]: p["score"] for p in parent_hits
                }
                ph_names = list(parent_pherc_matches.keys())

            if parent_cornice is not None:
                cor_hits = self.fuzzy_find_node(
                    parent_cornice, label="Cornice",
                    parent_pherc=parent_pherc,
                    threshold=threshold, limit=limit,
                )
                if not cor_hits:
                    return []
                # (pherc_dn, cornice_dn) pairs — same cornice name can
                # exist under different PHercs, so we filter by pair.
                parent_cornice_matches = {
                    c["displayName"]: c["score"] for c in cor_hits
                }
                pairs = [
                    [c["parent_pherc"]["displayName"], c["displayName"]]
                    for c in cor_hits
                ]
                records, _, _ = self._run_query(
                    """
                    MATCH (ph:PHerc)-[:HAS]->(c:Cornice)-[:HAS]->(p:Pezzo)
                    WHERE [ph.displayName, c.displayName] IN $pairs
                    RETURN p, p.displayName AS dn,
                           ph.displayName AS ph_dn,
                           c.displayName  AS c_dn
                    """,
                    pairs=pairs,
                )
                candidates = [
                    (r["p"], r["dn"], r["ph_dn"], r["c_dn"])
                    for r in (records or [])
                ]
            else:
                # both direct-under-PHerc and via-Cornice Pezzi
                params: dict = {}
                where = ""
                if ph_names is not None:
                    where = " WHERE ph.displayName IN $ph_names"
                    params["ph_names"] = ph_names
                direct_recs, _, _ = self._run_query(
                    "MATCH (ph:PHerc)-[:HAS]->(p:Pezzo)" + where +
                    " RETURN p, p.displayName AS dn, ph.displayName AS ph_dn",
                    **params,
                )
                nested_recs, _, _ = self._run_query(
                    "MATCH (ph:PHerc)-[:HAS]->(c:Cornice)-[:HAS]->(p:Pezzo)" + where +
                    " RETURN p, p.displayName AS dn,"
                    " ph.displayName AS ph_dn, c.displayName AS c_dn",
                    **params,
                )
                candidates = [
                    (r["p"], r["dn"], r["ph_dn"], None)
                    for r in (direct_recs or [])
                ] + [
                    (r["p"], r["dn"], r["ph_dn"], r["c_dn"])
                    for r in (nested_recs or [])
                ]

        if not candidates:
            return []

        def _parent_info(dn, matches):
            if dn is None:
                return None
            return {
                "displayName": dn,
                "score": matches[dn] if matches is not None else None,
            }

        # Exact-match short-circuit: same normalized name can map to
        # multiple Cornici/Pezzi under different parents — return all of
        # them at score 100. Matches against displayName OR any alias.
        exact = [
            (node, dn, ph_dn, c_dn)
            for node, dn, ph_dn, c_dn in candidates
            if any(_norm(s) == query_norm for s in _forms(node, dn))
        ]
        if exact:
            return [
                {
                    "node": node,
                    "displayName": dn,
                    "score": 100,
                    "parent_pherc": _parent_info(ph_dn, parent_pherc_matches),
                    "parent_cornice": _parent_info(c_dn, parent_cornice_matches),
                }
                for node, dn, ph_dn, c_dn in exact
            ][:limit]

        scored = []
        for node, dn, ph_dn, c_dn in candidates:
            # Score against the best-matching form (displayName or any alias).
            score = max(
                (int(round(fuzz.ratio(query_norm, _norm(s)))) for s in _forms(node, dn)),
                default=0,
            )
            if score < threshold:
                continue
            scored.append({
                "node": node,
                "displayName": dn,
                "score": score,
                "parent_pherc": _parent_info(ph_dn, parent_pherc_matches),
                "parent_cornice": _parent_info(c_dn, parent_cornice_matches),
            })

        # Primary: score desc. Secondary: substring matches first (query
        # appears verbatim in any form), so e.g. "118a"/"1180" rank above
        # "1168" when searching "118", and "Cass."/"Cassetta" rank above
        # unrelated names when searching "cass". Tertiary: alphabetical.
        scored.sort(key=lambda r: (
            -r["score"],
            not any(query_norm in _norm(s) for s in _forms(r["node"], r["displayName"])),
            r["displayName"] or "",
        ))
        return scored[:limit]

    def find_pipelines(self) -> list[dict]:
        """Find all pipelines and return their pipeline_id, artifact_uuid and version.

        `version` is the semantic version of the pipeline code recorded at
        submission; it is None for pipelines written before 0.3.8.

        Follows the Pipeline's own `[:FOR]` edge to the EduceLabID. That edge is
        what `initialize_pipeline` writes and what `_dataset_sources_cypher`
        traverses, so it *is* the artifact link -- and it is there whatever the
        pipeline's stages happen to be.

        This used to reconstruct the link by walking to a **raw** input instead
        (`(PGSRaw|SpectralRaw)-[:BELONGS_TO]->(EduceLabID)`), which silently
        dropped every pipeline that consumes processed data: REG takes
        PGSProcessed + SpectralProcessed and WEB takes Registered, so neither
        matched the label filter. `get_all_pipeline_summaries` then reported
        those pipelines with an empty `artifact_uuid`, and an empty
        `dataset_name` too, since the name lookup is gated on the uuid.

        Following `FOR` also sidesteps a raw scan whose EduceLabID was never
        ASSIGNED_TO an artifact: such a scan resolves to a nameless orphan uuid,
        while the pipeline's own FOR edge points at the real artifact.
        """
        records, _, _ = self._run_query("""
            MATCH (p:Pipeline)-[:FOR]->(e:EduceLabID)
            RETURN DISTINCT p.pipeline_id AS pipeline_id, e.uuid AS artifact_uuid,
                   p.version AS version
            ORDER BY p.pipeline_id
            """)

        if not records:
            return []
        return [{"pipeline_id": r["pipeline_id"], "artifact_uuid": r["artifact_uuid"],
                 "version": r["version"]} for r in records]
    
    def get_pipeline_status(self, pipeline_id) -> list[dict] | None:
        """Return the status of all processes in a pipeline, or None if not found."""
        records, _, _ = self._run_query("""
            MATCH (p:Pipeline {pipeline_id: $pipeline_id})<-[:STAGE_OF]-(proc:Process)
            OPTIONAL MATCH (input)-[:INPUT]->(proc)
            OPTIONAL MATCH (proc)-[:OUTPUT]->(output)
            RETURN proc,
                   collect(DISTINCT input.path)  AS input_dataset_paths,
                   collect(DISTINCT output.path) AS output_dataset_paths
            ORDER BY proc.start_time
            """, pipeline_id=pipeline_id)

        if not records:
            return None

        processes = []
        for record in records:
            proc = record['proc']
            end_time = proc.get('end_time')
            output_paths = record['output_dataset_paths']
            processes.append({
                'start_time': str(proc.get('start_time', '')),
                'stage': proc.get('stage', ''),
                'status': proc.get('status', ''),
                'slurm_id': str(proc.get('slurm_id', '')),
                'end_time': str(end_time) if end_time else None,
                'input_dataset_paths': record['input_dataset_paths'],           # list[str]
                'output_dataset_path': output_paths[0] if output_paths else None,  # str | None
                # Where a multi-job stage failed. None on any process written
                # before 0.3.2, and on every one that simply succeeded.
                'notes': proc.get('notes'),
            })

        return processes

    @staticmethod
    def _compute_pipeline_status(processes: list[dict]) -> str:
        """
        Compute overall pipeline status from process list.

        Args:
            processes: List of process dicts with 'stage' and 'status' keys.

        Returns:
            str: One of 'completed', 'partially_completed', 'running', 'archiving',
                'failed', 'unknown(error)'
                - completed: All stages in the pipeline finished successfully.
                - partially_completed: At least one stage completed but one or more failed.
                - running: At least one stage is still submitted and none have failed.
                - archiving: No stage is submitted or failed, and at least one
                  is still waiting on its archive.
                - failed: No stage completed successfully (first stage likely failed).
                - unknown(error): No processes found or unrecognizable state.

            An 'archiving' stage counts as completed for 'partially_completed'.
        """
        if not processes:
            return 'unknown(error)'

        # Extract statuses by stage
        stage_statuses = {}
        for proc in processes:
            stage = proc.get('stage', '')
            status = proc.get('status', '')
            if stage:
                stage_statuses[stage] = status

        if not stage_statuses:
            return 'unknown(error)'

        statuses = list(stage_statuses.values())

        # All stages completed successfully
        if all(s == 'completed' for s in statuses):
            return 'completed'

        # At least one completed but one or more failed
        has_completed = any(s in ('completed', 'archiving') for s in statuses)
        has_failed = any(s == 'failed' for s in statuses)
        if has_completed and has_failed:
            return 'partially_completed'

        # No stage completed, all failed
        if all(s == 'failed' for s in statuses):
            return 'failed'

        # At least one stage is still submitted (running)
        has_submitted = any(s == 'submitted' for s in statuses)
        if has_submitted:
            return 'running'

        if any(s == 'archiving' for s in statuses):
            return 'archiving'

        return 'unknown(error)'

    def _format_dataset_name(self, artifact_info: dict) -> str:
        """
        Format artifact info dict as single string.

        Args:
            artifact_info: Dict with 'pherc', 'cornice', 'pezzo' keys.

        Returns:
            str: Formatted dataset name.

        Examples:
            - {'pherc': '421', 'cornice': 'A', 'pezzo': '1'} -> "PHerc421 Cornice A Pezzo 1"
            - {'pherc': '421', 'cornice': 'A', 'pezzo': None} -> "PHerc421 Cornice A"
            - {'pherc': '421', 'cornice': None, 'pezzo': None} -> "PHerc421"
        """
        if not artifact_info:
            return ''

        parts = []
        pherc = artifact_info.get('pherc')
        cornice = artifact_info.get('cornice')
        pezzo = artifact_info.get('pezzo')

        if pherc:
            parts.append(f'PHerc{pherc}')
        if cornice:
            parts.append(f'Cornice {cornice}')
        if pezzo:
            parts.append(f'Pezzo {pezzo}')

        return ' '.join(parts)

    def get_all_pipeline_summaries(self) -> list[dict]:
        """
        Returns list of all pipelines with their status summaries.

        Returns:
            list: List of dicts with keys:
                - start_time: Most recent process start_time timestamp
                - dataset_name: The artifact's composed location, "PHerc90
                  Cornice Scorze da 90 a 223"
                - label, label_parts: The same artifact's readable name from
                  ``naming``, "PHerc. 90, Scorze da 90 a 223" (#80); None and
                  [] for a pipeline whose uuid names no artifact
                - artifact_uuid: UUID of the associated EduceLabID
                - pipeline_id: Pipeline identifier
                - status: Computed status (completed/partially_completed/running/failed/unknown(error))
                - version: Semantic version of the pipeline code, or None if unrecorded
                - proc_types: The pipeline's stage types (PGS, SPEC, REG, WEB) in
                  start order, one per stage; empty for a pipeline with no Process
        """
        # Three queries, whatever the size of the database. Every per-pipeline
        # lookup here used to be its own round trip -- one get_pipeline_status
        # and one find_artifact_name_by_uuid apiece, so 2N+2 in total. At 3.6k
        # pipelines that was the whole cost of the endpoint.
        pipelines = {p['pipeline_id']: p for p in self.find_pipelines()}
        pipeline_artifacts = {pid: p['artifact_uuid'] for pid, p in pipelines.items()}

        # Keyed by pipeline_id and ordered, covering pipelines with no Process too.
        pipeline_processes = self._all_pipeline_processes()
        if not pipeline_processes:
            return []

        names = self.find_artifact_names_by_uuids(
            list({uuid for uuid in pipeline_artifacts.values() if uuid}))
        # Once per artifact, not per pipeline: ~11k pipelines share ~3.5k uuids.
        label_parts = {uuid: naming.label_parts(n['pherc'], n['cornice'], n['pezzo'])
                       for uuid, n in names.items()}

        summaries = []
        for pipeline_id, processes in pipeline_processes.items():
            artifact_uuid = pipeline_artifacts.get(pipeline_id)

            dataset_name = ''
            if artifact_uuid:
                dataset_name = self._format_dataset_name(names.get(artifact_uuid))
            parts = list(label_parts.get(artifact_uuid, []))

            # Find most recent start_time
            most_recent_datetime = ''
            for proc in processes:
                dt = proc.get('start_time', '')
                if dt and (not most_recent_datetime or dt > most_recent_datetime):
                    most_recent_datetime = dt

            summaries.append({
                'start_time': most_recent_datetime,
                'dataset_name': dataset_name,
                'label': ", ".join(parts) or None,
                'label_parts': parts,
                'artifact_uuid': artifact_uuid or '',
                'pipeline_id': pipeline_id,
                'status': self._compute_pipeline_status(processes),
                'version': (pipelines.get(pipeline_id) or {}).get('version'),
                'proc_types': self._ordered_proc_types(processes),
            })

        return summaries

    def get_pipeline_summaries_page(self, search: str | None = None, sort: str = 'started',
                                    direction: str | None = None, offset: int = 0,
                                    limit: int | None = None) -> dict:
        """One page of `get_all_pipeline_summaries`, filtered and sorted.

        Backs ``GET /pipelines`` when it is given any paging parameter.

        Args:
            search: Keep pipelines where any of label, dataset_name,
                artifact_uuid, pipeline_id, proc_types, version or status
                contains it, compared as folded words (case, punctuation and
                "PHerc6" vs "PHerc 6" are ignored). A search ending in a space
                or punctuation must end on a word boundary.
            sort: A key of `PIPELINE_SORTS`: 'started' (latest stage start),
                'type' (stage types in order), 'version', 'artifact'
                (label, in natural order) or 'status'.
            direction: 'asc' or 'desc'; None takes the sort's default (newest
                first for 'started' and 'version', ascending otherwise).
            offset, limit: the slice of the sorted matches; limit None is all.

        Returns:
            ``{rows, matched, total, sort, dir}``: the page, the number of
            pipelines that matched, the number there are, and the sort and
            direction applied. Ties break on pipeline_id, so pages don't repeat
            or skip rows.

        Raises:
            ValueError: on an unknown sort or direction.
        """
        return _page_pipeline_summaries(self.get_all_pipeline_summaries(),
                                        search, sort, direction, offset, limit)

    @staticmethod
    def _ordered_proc_types(processes: list[dict]) -> list[str]:
        """Each stage's type, in the order the stages started."""
        ordered = sorted(processes, key=lambda proc: proc.get('start_time') or '')
        return [proc['stage'] for proc in ordered if proc.get('stage')]

    def _all_pipeline_processes(self) -> dict[str, list[dict]]:
        """Every pipeline's processes in one query, keyed by pipeline_id.

        A pattern comprehension rather than an OPTIONAL MATCH, so a Pipeline
        with no Process yields an empty list instead of a row of nulls -- such
        pipelines must still appear, and `_compute_pipeline_status` reads an
        empty list as 'unknown(error)', which is what the per-pipeline path
        produced when `get_pipeline_status` returned None.

        Only the three properties the summary needs are projected. Values are
        stringified here, matching `get_pipeline_status`, so the caller's
        `start_time` comparison stays a string comparison on ISO-8601.
        Insertion order is the query's ORDER BY, so callers iterating the dict
        get pipelines in pipeline_id order.
        """
        records, _, _ = self._run_query("""
            MATCH (p:Pipeline)
            RETURN p.pipeline_id AS pipeline_id,
                   [(p)<-[:STAGE_OF]-(proc:Process) |
                       {stage: proc.stage, status: proc.status,
                        start_time: proc.start_time}] AS processes
            ORDER BY p.pipeline_id
            """)

        def text(value) -> str:
            return str(value) if value is not None else ''

        return {
            r['pipeline_id']: [
                {
                    'stage': text(proc['stage']),
                    'status': text(proc['status']),
                    'start_time': text(proc['start_time']),
                }
                for proc in r['processes']
            ]
            for r in (records or [])
        }

    def find_predecessor_uuid_map(self) -> dict:
        """Map every EduceLabID uuid to its full REPLACES chain (itself plus
        all predecessors reachable via [:REPLACES*0..]).

        Lets a caller pool scans across the chain: a scan whose `sample uuid`
        is a retired predecessor still counts toward the active artifact's
        UUID. Read-only. Returns {uuid: set(chain_uuids)}.
        """
        records, _, _ = self._run_query("""
            MATCH (e:EduceLabID)-[:REPLACES*0..]->(p:EduceLabID)
            RETURN e.uuid AS uuid, collect(DISTINCT p.uuid) AS chain
        """)
        return {r["uuid"]: set(r["chain"]) for r in (records or []) if r["uuid"]}

    def find_unassigned_educelabids(self) -> list[dict]:
        """EduceLabIDs that exist (loaded from the uuid file) but are linked to
        no artifact, and are neither deliberately retired nor superseded by a
        successor. These are source gaps: a UUID with no artifact name.

        Read-only. Returns [{'uuid': str}, ...].
        """
        records, _, _ = self._run_query("""
            MATCH (e:EduceLabID)
            WHERE NOT (e)-[:ASSIGNED_TO]->()
              AND NOT (e)<-[:REPLACES]-(:EduceLabID)
              AND coalesce(e.retired, false) = false
            RETURN e.uuid AS uuid
            ORDER BY uuid
        """)
        return [{"uuid": r["uuid"]} for r in (records or [])]

    def find_all_artifacts_and_educelabids_for_pherc(self, pherc_display_name: str) -> list[dict]:
        """For one PHerc, return one record per (artifact, UUID) pair, plus a
        sentinel record for any artifact in the hierarchy that has no UUID.

        Uses OPTIONAL MATCH on the EduceLabID, so Cornici/Pezzi (and the
        PHerc itself) without an assigned UUID still surface. Suppresses the
        PHerc-itself row when
        the PHerc has Cornici/Pezzi children but no UUID directly assigned —
        in that case the children rows carry the scan information and a
        PHerc-level "unscanned" row would be misleading.

        Each record has keys: 'uuid' (str | None), 'pherc' (str),
        'cornice' (str | None), 'pezzo' (str | None).
        """
        records, _, _ = self._run_query("""
            MATCH (ph:PHerc {displayName: $pherc_display_name})
            OPTIONAL MATCH (ph)-[:HAS]->(child)
            WHERE child:Cornice OR child:Pezzo
            WITH ph, count(DISTINCT child) AS num_children
            MATCH (ph)-[:HAS*0..2]->(artifact)
            WHERE artifact:PHerc OR artifact:Cornice OR artifact:Pezzo
            OPTIONAL MATCH (eid:EduceLabID)-[:ASSIGNED_TO]->(artifact)
            OPTIONAL MATCH (artifact)<-[:HAS]-(parent1)
            OPTIONAL MATCH (parent1)<-[:HAS]-(parent2)
            WITH num_children, eid, artifact, parent1, parent2,
                 CASE
                     WHEN 'PHerc' IN labels(artifact) THEN artifact
                     WHEN 'PHerc' IN labels(parent1) THEN parent1
                     WHEN 'PHerc' IN labels(parent2) THEN parent2
                 END AS pherc_node,
                 CASE
                     WHEN 'Cornice' IN labels(artifact) THEN artifact
                     WHEN 'Cornice' IN labels(parent1) THEN parent1
                 END AS cornice_node,
                 CASE
                     WHEN 'Pezzo' IN labels(artifact) THEN artifact
                 END AS pezzo_node
            WHERE NOT (
                'PHerc' IN labels(artifact)
                AND eid IS NULL
                AND num_children > 0
            )
            RETURN DISTINCT eid.uuid AS uuid,
                   pherc_node.displayName AS pherc_name,
                   cornice_node.displayName AS cornice_name,
                   pezzo_node.displayName AS pezzo_name
            ORDER BY pherc_name, cornice_name, pezzo_name
            """, pherc_display_name=pherc_display_name)

        return [
            {
                'uuid': r['uuid'],
                'pherc': r['pherc_name'],
                'cornice': r['cornice_name'],
                'pezzo': r['pezzo_name'],
            }
            for r in records
        ]

    @staticmethod
    def _dataset_filter_cypher(ds_type: DatasetType | None, newest_completed: bool,
                               released_only: bool = False) -> str:
        """WHERE clause over the projection from `_dataset_sources_cypher`.

        Applied before the newest-per-type reduction, so `released_only` with
        `newest_completed` gives the newest *released* dataset of each type.
        """
        conditions = []
        if newest_completed:
            conditions.append("is_complete")
        if released_only:
            conditions.append("d.released = true")
        if ds_type:
            conditions.append("$data_t IN labels(d)")
        return f"WHERE {' AND '.join(conditions)}" if conditions else ""

    def find_datasets_for_educelabid(self, uuid: str, ds_type: DatasetType = None, newest_completed: bool = False,
                                     released_only: bool = False) -> list[dict]:
        """Find all datasets for a specific EduceLabID, raw and processed."""
        where_clause = self._dataset_filter_cypher(ds_type, newest_completed, released_only)

        grouping = """
            WITH d, ds_type, pipeline_id, pipeline_version, proc_status, date_end
            ORDER BY datetime(date_end) DESC
            WITH ds_type, collect({d: d, pipeline_id: pipeline_id, pipeline_version: pipeline_version,
                                   proc_status: proc_status, date_end: date_end})[0] AS top
            RETURN top.d AS d, ds_type, top.pipeline_id AS pipeline_id,
                   top.pipeline_version AS pipeline_version,
                   top.proc_status AS proc_status, top.date_end AS date_end
        """ if newest_completed else "RETURN d, ds_type, pipeline_id, pipeline_version, proc_status, date_end"

        query = f"""
            MATCH (e:EduceLabID {{uuid: $uuid}})
            {_dataset_sources_cypher('e')}
            WITH d, date_end, is_complete, pipeline_id, pipeline_version, proc_status,
                 [l IN labels(d) WHERE l IN $dataset_labels][0] AS ds_type
            {where_clause}
            {grouping}
        """

        params = {"uuid": uuid, "dataset_labels": _DATASET_LABELS}
        if ds_type:
            params["data_t"] = str(ds_type)

        records, _, _ = self._run_query(query, **params)

        if not records:
            return []

        return [self._serialize_dataset(record) for record in records]

    def find_datasets_for_educelabid_with_predecessors(self, uuid: str, ds_type: DatasetType = None, newest_completed: bool = False,
                                                      released_only: bool = False) -> list[dict]:
        """Like find_datasets_for_educelabid, but also returns datasets
        BELONGING_TO any predecessor UUID reached by walking [:REPLACES*0..]
        from the given UUID.

        Pools scans across a UUID-replacement chain: an artifact whose UUID was
        replaced still surfaces its pre-replacement scans (which still BELONG_TO
        the original EduceLabID and were never reattached). Each returned dataset
        carries ``belongs_to_uuid`` — the EduceLabID it actually belongs to — so
        scans sitting on a retired predecessor UUID are obvious. Backs both
        ``GET /educelabid/{uuid}/datasets`` and the scan-completeness report.

        Processed datasets (PGSProcessed, SpectralProcessed, Registered,
        WebProcessed) are included too, reached through the Pipeline that ran
        FOR the UUID; each carries the
        ``pipeline_id``, ``version`` and ``status`` of the Process that produced it.
        """
        where_clause = self._dataset_filter_cypher(ds_type, newest_completed, released_only)

        grouping = """
            WITH d, ds_type, belongs_to_uuid, pipeline_id, pipeline_version, proc_status, date_end
            ORDER BY datetime(date_end) DESC
            WITH ds_type, collect({d: d, belongs_to_uuid: belongs_to_uuid, pipeline_id: pipeline_id,
                                   pipeline_version: pipeline_version,
                                   proc_status: proc_status, date_end: date_end})[0] AS top
            RETURN top.d AS d, ds_type, top.belongs_to_uuid AS belongs_to_uuid,
                   top.pipeline_id AS pipeline_id, top.pipeline_version AS pipeline_version,
                   top.proc_status AS proc_status, top.date_end AS date_end
        """ if newest_completed else """
            RETURN d, ds_type, belongs_to_uuid, pipeline_id, pipeline_version, proc_status, date_end
        """

        query = f"""
            MATCH (e:EduceLabID {{uuid: $uuid}})-[:REPLACES*0..]->(predecessor:EduceLabID)
            {_dataset_sources_cypher('predecessor')}
            WITH DISTINCT d, date_end, is_complete, pipeline_id, pipeline_version, proc_status,
                 predecessor.uuid AS belongs_to_uuid,
                 [l IN labels(d) WHERE l IN $dataset_labels][0] AS ds_type
            {where_clause}
            {grouping}
        """

        params = {"uuid": uuid, "dataset_labels": _DATASET_LABELS}
        if ds_type:
            params["data_t"] = str(ds_type)

        records, _, _ = self._run_query(query, **params)

        if not records:
            return []

        results = []
        for record in records:
            ds = self._serialize_dataset(record)
            ds['belongs_to_uuid'] = record['belongs_to_uuid']
            results.append(ds)
        return results

    def find_all_datasets_for_pherc(self, pherc_display_name: str, ds_type: DatasetType = None, newest_completed: bool = False,
                                    released_only: bool = False) -> list[dict]:
        """
        Find all datasets under a PHerc umbrella, grouped by EduceLabID.

        Traverses the full PHerc hierarchy (PHerc, Cornici, Pezzi) and returns
        all datasets -- raw scans and pipeline-processed outputs alike -- nested
        by the physical artifact they belong to.

        Args:
            pherc_display_name: Display name of the PHerc.
            ds_type: Optional DatasetType filter.
            newest_completed: If True, return only the newest completed dataset
                per type per artifact. For a processed dataset "completed"
                means its Process finished, not a file-count check.

        Returns:
            list: List of artifact dicts, each with keys: uuid, artifact_name,
                pherc, cornice, pezzo, datasets. Datasets are pooled across each
                artifact's UUID-replacement (REPLACES) chain and each carries
                ``belongs_to_uuid`` (the EduceLabID it actually belongs to);
                grouping is by the active/assigned UUID.
        """
        where_clause = self._dataset_filter_cypher(ds_type, newest_completed, released_only)

        query = f"""
            MATCH (ph:PHerc {{displayName: $pherc_display_name}})
            MATCH (ph)-[:HAS*0..2]->(artifact)
            WHERE artifact:PHerc OR artifact:Cornice OR artifact:Pezzo
            MATCH (eid:EduceLabID)-[:ASSIGNED_TO]->(artifact)
            MATCH (eid)-[:REPLACES*0..]->(pred:EduceLabID)
            {_dataset_sources_cypher('pred')}
            WITH eid, pred, d, artifact, date_end, is_complete, pipeline_id, pipeline_version, proc_status
            {where_clause}
            OPTIONAL MATCH (artifact)<-[:HAS]-(parent1)
            OPTIONAL MATCH (parent1)<-[:HAS]-(parent2)
            WITH eid, pred, d, artifact, parent1, parent2, date_end, pipeline_id, pipeline_version, proc_status,
                 [l IN labels(d) WHERE l IN $dataset_labels][0] AS ds_type,
                 CASE
                     WHEN 'PHerc' IN labels(artifact) THEN artifact
                     WHEN 'PHerc' IN labels(parent1) THEN parent1
                     WHEN 'PHerc' IN labels(parent2) THEN parent2
                 END AS pherc_node,
                 CASE
                     WHEN 'Cornice' IN labels(artifact) THEN artifact
                     WHEN 'Cornice' IN labels(parent1) THEN parent1
                 END AS cornice_node,
                 CASE
                     WHEN 'Pezzo' IN labels(artifact) THEN artifact
                 END AS pezzo_node
            RETURN DISTINCT eid.uuid AS uuid,
                   pherc_node.displayName AS pherc_name,
                   cornice_node.displayName AS cornice_name,
                   pezzo_node.displayName AS pezzo_name,
                   d AS dataset,
                   ds_type AS dataset_type,
                   pred.uuid AS belongs_to_uuid,
                   date_end AS date_end,
                   pipeline_id AS pipeline_id,
                   pipeline_version AS pipeline_version,
                   proc_status AS proc_status
            ORDER BY pherc_name, cornice_name, pezzo_name
        """

        params = {
            "pherc_display_name": pherc_display_name,
            "dataset_labels": _DATASET_LABELS,
        }
        if ds_type:
            params["data_t"] = str(ds_type)

        records, _, _ = self._run_query(query, **params)

        if not records:
            return []

        # Group by EduceLabID UUID
        grouped = OrderedDict()
        # (end time, dataset) per UUID, for the newest_completed reduction. The
        # end time is parsed here, before serialization turns it into a string.
        dated = defaultdict(list)
        for record in records:
            uuid = record['uuid']
            if uuid not in grouped:
                info = {
                    'pherc': record['pherc_name'],
                    'cornice': record['cornice_name'],
                    'pezzo': record['pezzo_name'],
                }
                grouped[uuid] = {
                    'uuid': uuid,
                    'artifact_name': self._format_dataset_name(info),
                    'pherc': record['pherc_name'],
                    'cornice': record['cornice_name'],
                    'pezzo': record['pezzo_name'],
                    'datasets': [],
                }

            ds = self._serialize_dataset({
                'd': record['dataset'],
                'ds_type': record['dataset_type'],
                'pipeline_id': record['pipeline_id'],
                'pipeline_version': record['pipeline_version'],
                'proc_status': record['proc_status'],
                'date_end': record['date_end'],
            })
            ds['belongs_to_uuid'] = record['belongs_to_uuid']
            grouped[uuid]['datasets'].append(ds)
            dated[uuid].append((_as_datetime(record['date_end']), ds))

        results = list(grouped.values())

        # If newest_completed, keep only the newest dataset per type per artifact.
        # Compared as datetimes, not strings: processed end times are written by
        # clients, and two ISO spellings of one instant need not sort as text does.
        if newest_completed:
            for artifact in results:
                newest_by_type = {}
                for ended, ds in dated[artifact['uuid']]:
                    current = newest_by_type.get(ds.get('type', ''))
                    if current is None or _newer(ended, current[0]):
                        newest_by_type[ds.get('type', '')] = (ended, ds)
                artifact['datasets'] = [ds for _, ds in newest_by_type.values()]

        return results

    def set_dataset_released(self, dataset_uuid: str, released: bool, released_by: str) -> dict:
        """Set the release flag on the dataset with this UUID, recording who and when.

        Raw scans carry the scan's own uuid; processed datasets the one their
        pipeline minted (see ``initialize_process``). EduceLabIDs share the
        property name, so only releasable dataset labels are searched.

        Returns ``{"matched": n, "datasets": [...]}``. Nothing is written unless
        exactly one dataset matches: two with one uuid is a data error to fix,
        not something to guess between.
        """
        branches = "\n            UNION\n".join(
            f"            MATCH (d:{label} {{uuid: $uuid}}) RETURN d"
            for label in _RELEASABLE_DATASET_LABELS
        )
        query = f"""
            CALL () {{
{branches}
            }}
            WITH collect(d) AS ds
            FOREACH (x IN CASE WHEN size(ds) = 1 THEN ds ELSE [] END |
                SET x.released = $released,
                    x.released_by = $released_by,
                    x.released_at = $released_at)
            RETURN size(ds) AS matched,
                   [x IN ds | {{
                       type: [l IN labels(x) WHERE l IN $labels][0],
                       uuid: x.uuid, path: x.path, released: x.released,
                       released_by: x.released_by, released_at: x.released_at
                   }}] AS datasets
        """
        records, _, _ = self._run_query(
            query,
            uuid=dataset_uuid,
            labels=_RELEASABLE_DATASET_LABELS,
            released=released,
            released_by=released_by,
            released_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        )
        if not records:
            return {"matched": 0, "datasets": []}
        return {"matched": records[0]["matched"], "datasets": list(records[0]["datasets"])}

    def _raw_candidate_rows(self, proc_type: str) -> list[dict]:
        """One row per (complete raw dataset, artifact it resolves to).

        The raw material for the two work-list queries below. Deliberately does
        no grouping: a scan can resolve to several artifacts (a tray holding
        fragments of more than one P.Herc.), and which of those rows to keep is
        policy, expressed in Python where it can be read.

        `attempts` / `last_status` / `last_notes` describe Processes of
        `proc_type` recorded against the *dataset*, so they are the same on every
        row of a given scan.
        """
        try:
            label = _CANDIDATE_LABELS[proc_type]
        except KeyError:
            raise ValueError(
                f"no work-list for proc_type {proc_type!r}; expected one of "
                f"{', '.join(_WORKLIST_PROC_TYPES)}") from None

        records, _, _ = self._run_query(f"""
            MATCH (d:{label})-[:BELONGS_TO]->(e:EduceLabID)
            WHERE d.path IS NOT NULL AND d.path <> ''
              {_FULLY_COMPLETE_CYPHER}
            // The EduceLabID a Pipeline attaches to is the one bearing the
            // artifact, which may be a successor of the one the scan belongs to
            // -- the same REPLACES walk the dataset read path does.
            MATCH (active:EduceLabID)-[:REPLACES*0..]->(e)
            MATCH (active)-[:ASSIGNED_TO]->(artifact)
            WHERE artifact:PHerc OR artifact:Cornice OR artifact:Pezzo
            OPTIONAL MATCH (artifact)<-[:HAS]-(parent1)
            OPTIONAL MATCH (parent1)<-[:HAS]-(parent2)
            OPTIONAL MATCH (d)-[:INPUT]->(proc:Process {{stage: "{proc_type}"}})
            WITH d, active, artifact, parent1, parent2, proc
            ORDER BY proc.start_time DESC
            WITH d, active, artifact,
                 CASE
                     WHEN 'PHerc' IN labels(artifact) THEN artifact
                     WHEN 'PHerc' IN labels(parent1) THEN parent1
                     WHEN 'PHerc' IN labels(parent2) THEN parent2
                 END AS pherc_node,
                 CASE
                     WHEN 'Cornice' IN labels(artifact) THEN artifact
                     WHEN 'Cornice' IN labels(parent1) THEN parent1
                 END AS cornice_node,
                 CASE
                     WHEN 'Pezzo' IN labels(artifact) THEN artifact
                 END AS pezzo_node,
                 collect(proc) AS procs
            RETURN d.path AS path,
                   d.date_end AS date_end,
                   active.uuid AS uuid,
                   elementId(artifact) AS artifact_id,
                   pherc_node.displayName AS pherc,
                   cornice_node.displayName AS cornice,
                   pezzo_node.displayName AS pezzo,
                   size(procs) AS attempts,
                   head(procs).status AS last_status,
                   head(procs).notes AS last_notes,
                   // An "archiving" Process has already produced its output,
                   // so its scan is not queued again while the archive retries.
                   any(p IN procs WHERE p.status IN ["completed", "archiving"])
                       AS processed
            """)

        return [
            {
                'uuid': r['uuid'],
                'pherc': r['pherc'],
                'cornice': r['cornice'],
                'pezzo': r['pezzo'],
                'path': r['path'],
                'date_end': r['date_end'],
                'artifact_id': r['artifact_id'],
                'attempts': r['attempts'],
                'last_status': r['last_status'],
                'last_notes': r['last_notes'],
                'processed': bool(r['processed']),
            }
            for r in (records or [])
        ]

    def _processed_unprocessed_rows(self, proc_type: str) -> list[dict]:
        """The REG / WEB work-list: artifacts whose inputs are published and
        whose output is not (#66).

        Moves acquisition-workflow's `worklist.candidates()` to the server, rule
        for rule, so the dispatcher queues what it queued before at three
        queries a tick instead of several requests per artifact:

        - A candidate is an EduceLabID that some Pipeline runs FOR and that is
          assigned to an artifact with a P.Herc.; a shared UUID reports its
          first artifact, as ``find_artifact_location_by_uuid`` does.
        - Its datasets are the processed outputs pooled across its REPLACES
          chain, each read off its newest Process. One is usable when it has a
          path and that Process is ``completed``; the newest is the last in
          `_path_order_key` order.
        - It is ready when every input type has a usable dataset and the output
          type has none. Judging "done" by the output, not by a completed
          Process, keeps a stage that finished but published nothing on the list.
        - ``attempts`` counts Processes of `proc_type` on pipelines FOR this
          exact UUID, whatever their status (the retry cap wants hand-run and
          in-flight ones too); ``last_status`` / ``last_notes`` are the newest's.
        """
        spec = _PROCESSED_WORKLISTS[proc_type]
        labels = sorted({label for _, label in spec['inputs']} | {spec['output']})

        identity_records, _, _ = self._run_query(f"""
            MATCH (e:EduceLabID)-[:ASSIGNED_TO]->(n)
            WHERE EXISTS {{ (e)<-[:FOR]-(:Pipeline) }}
            {_ARTIFACT_IDENTITY_CYPHER}
            """)
        identities = {}
        for r in identity_records or []:
            identities.setdefault(r['uuid'], r)      # first in the fixed order

        dataset_records, _, _ = self._run_query("""
            MATCH (e:EduceLabID)
            WHERE EXISTS { (e)<-[:FOR]-(:Pipeline) } AND EXISTS { (e)-[:ASSIGNED_TO]->() }
            MATCH (e)-[:REPLACES*0..]->(:EduceLabID)<-[:FOR]-(:Pipeline)
                  <-[:STAGE_OF]-(proc:Process)-[:OUTPUT]->(d)
            WHERE any(l IN labels(d) WHERE l IN $labels)
            WITH e, d, proc ORDER BY proc.start_time DESC
            WITH e, d, collect(proc)[0] AS newest
            RETURN e.uuid AS uuid,
                   [l IN labels(d) WHERE l IN $labels][0] AS ds_type,
                   d.path AS path,
                   newest.status = "completed" AS complete,
                   newest.end_time AS date_end
            """, labels=labels)
        newest_usable = {}                           # (uuid, ds_type) -> record
        for r in dataset_records or []:
            if not (r['path'] and r['complete']):
                continue
            key = (r['uuid'], r['ds_type'])
            current = newest_usable.get(key)
            if current is None or _path_order_key(r['path']) > _path_order_key(current['path']):
                newest_usable[key] = r

        attempt_records, _, _ = self._run_query("""
            MATCH (e:EduceLabID)<-[:FOR]-(:Pipeline)<-[:STAGE_OF]-(proc:Process {stage: $stage})
            WITH e, proc ORDER BY proc.start_time DESC
            WITH e, collect(proc) AS procs
            RETURN e.uuid AS uuid, size(procs) AS attempts,
                   head(procs).status AS last_status, head(procs).notes AS last_notes
            """, stage=proc_type)
        attempts = {r['uuid']: r for r in attempt_records or []}

        rows = []
        for uuid, identity in identities.items():
            if not identity['pherc_name'] or (uuid, spec['output']) in newest_usable:
                continue
            inputs = [(key, newest_usable.get((uuid, label))) for key, label in spec['inputs']]
            if any(ds is None for _, ds in inputs):
                continue
            dates = [str(ds['date_end']) for _, ds in inputs if ds['date_end']]
            tried = attempts.get(uuid, {})
            rows.append({
                'uuid': uuid,
                'pherc': identity['pherc_name'],
                'cornice': identity['cornice_name'],
                'pezzo': identity['pezzo_name'],
                # The first input's path is the row's identity: what the
                # dispatcher's retry cap and ledger key on, and what
                # `--retry <path>` takes.
                'path': inputs[0][1]['path'],
                'paths': {key: ds['path'] for key, ds in inputs},
                'date_end': max(dates) if dates else None,
                'attempts': tried.get('attempts', 0),
                'last_status': tried.get('last_status'),
                'last_notes': tried.get('last_notes'),
            })
        return sorted(rows, key=lambda r: (r['pherc'] or '', r['cornice'] or '', r['pezzo'] or ''))

    @staticmethod
    def _artifact_specificity(row) -> int:
        """Pezzo beats Cornice beats bare PHerc, for picking among an ID's artifacts."""
        if row['pezzo']:
            return 2
        if row['cornice']:
            return 1
        return 0

    @staticmethod
    def _candidate_rows_by_scan(rows) -> dict:
        """Group candidate rows by dataset path (one scan, one or more artifacts)."""
        by_path = defaultdict(list)
        for row in rows:
            by_path[row['path']].append(row)
        return by_path

    def find_unprocessed_datasets(self, proc_type: str) -> list[dict]:
        """Datasets awaiting `proc_type`: one row per artifact.

        Backs an unattended dispatcher, which needs a work-list it can act on
        without a human: each row carries both the dataset to process and the
        artifact fields the caller names its output directory from.

        REG and WEB take earlier stages' outputs, not raw scans, and follow the
        rules in `_processed_unprocessed_rows`; their rows add ``paths``, one
        path per input (``pgs``, ``spec``, and for WEB ``reg``), with ``path``
        the first of them. The rest of this docstring is the PGS / SPEC list.

        Three selection rules, and **the order they are applied in matters**:

        1. *Skip multi-object trays.* A scan whose EduceLabID is assigned to more
           than one P.Herc. covers fragments of several objects, and its output
           could only be published under one of them. There is no non-arbitrary
           way to choose, so it is left for a human;
           `find_ambiguous_datasets` lists them.
        2. *One row per artifact, newest scan.* An artifact scanned repeatedly is
           processed once, from its newest scan by ``date_end`` -- the same
           choice the interactive submitter makes. Where one EduceLabID is
           assigned to both an artifact and its parent, the more specific
           artifact wins.
        3. *Then* drop anything already carrying a ``completed`` Process of this
           `proc_type`.

        Doing 3 before 2 looks equivalent and is not: once an artifact's newest
        scan is processed, the next-newest would become "newest of the
        unprocessed" and be queued, then the one after that, and the work-list
        would never empty.

        Scans whose EduceLabID resolves to no artifact are absent by
        construction -- the ``ASSIGNED_TO`` match is required, not optional --
        because they carry no P.Herc. number to name an output directory with.

        Args:
            proc_type: 'SPEC', 'PGS', 'REG' or 'WEB'. Raises ValueError on
                anything else.

        Returns:
            List of dicts with keys 'uuid' (the *assigned* EduceLabID, which is
            what a Pipeline links to), 'pherc', 'cornice', 'pezzo', 'path'
            (exactly as recorded), 'date_end', 'attempts' (Processes of this
            proc_type so far, for a retry cap), 'last_status' and 'last_notes'.
        """
        if proc_type in _PROCESSED_WORKLISTS:
            return self._processed_unprocessed_rows(proc_type)

        by_path = self._candidate_rows_by_scan(
            self._raw_candidate_rows(proc_type))

        newest_per_artifact = {}
        for group in by_path.values():
            if len({r['pherc'] for r in group}) > 1:
                continue                                    # rule 1
            row = max(group, key=self._artifact_specificity)
            current = newest_per_artifact.get(row['artifact_id'])
            if current is None or _newer(row['date_end'], current['date_end']):
                newest_per_artifact[row['artifact_id']] = row  # rule 2

        return sorted(
            (self._public_candidate_row(r)
             for r in newest_per_artifact.values() if not r['processed']),  # rule 3
            key=lambda r: (r['pherc'] or '', r['cornice'] or '', r['pezzo'] or ''),
        )

    def find_ambiguous_datasets(self, proc_type: str) -> list[dict]:
        """Complete raw scans the `proc_type` dispatcher skips, and why.

        Currently one reason: the scan's EduceLabID is assigned to more than one
        P.Herc., so its output has no single object directory to belong to. These
        need a human to say where the result should land, and this is what stops
        them being silently dropped from the campaign.

        Returns one row per skipped *scan* (not per artifact), each with the
        artifacts it spans under 'artifacts'.

        Always empty for REG and WEB: their work-list skips nothing for this
        reason (a shared UUID is listed under its first artifact, as
        acquisition-workflow's `candidates()` listed it).
        """
        if proc_type in _PROCESSED_WORKLISTS:
            return []

        by_path = self._candidate_rows_by_scan(
            self._raw_candidate_rows(proc_type))

        skipped = []
        for path, group in by_path.items():
            if len({r['pherc'] for r in group}) <= 1:
                continue
            first = group[0]
            skipped.append({
                'path': path,
                'uuid': first['uuid'],
                'date_end': str(first['date_end']) if first['date_end'] else None,
                'reason': 'assigned to more than one P.Herc.',
                'processed': first['processed'],
                'artifacts': sorted(
                    ({'pherc': r['pherc'], 'cornice': r['cornice'],
                      'pezzo': r['pezzo']} for r in group),
                    key=lambda a: (a['pherc'] or '', a['cornice'] or '',
                                   a['pezzo'] or ''),
                ),
            })
        return sorted(skipped, key=lambda r: r['path'])

    def find_unprocessed_spectral_datasets(self) -> list[dict]:
        """`find_unprocessed_datasets('SPEC')`. Kept for 0.3.2 callers."""
        return self.find_unprocessed_datasets('SPEC')

    def find_ambiguous_spectral_datasets(self) -> list[dict]:
        """`find_ambiguous_datasets('SPEC')`. Kept for 0.3.2 callers."""
        return self.find_ambiguous_datasets('SPEC')

    @staticmethod
    def _public_candidate_row(row) -> dict:
        """Drop the internal grouping keys and make the row JSON-safe."""
        return {
            'uuid': row['uuid'],
            'pherc': row['pherc'],
            'cornice': row['cornice'],
            'pezzo': row['pezzo'],
            'path': row['path'],
            'date_end': str(row['date_end']) if row['date_end'] else None,
            'attempts': row['attempts'],
            'last_status': row['last_status'],
            'last_notes': row['last_notes'],
        }

    def initialize_pipeline(self, pipeline_id: str, artifact_uuid: str, datetime: str,
                            version: str | None = None) -> dict | None:
        """Create a Pipeline node and link it to an EduceLabID.

        `version` is the semantic version of the pipeline code that made the
        submission, stored verbatim on the node. It is optional so a caller
        predating 0.3.8 still works; `coalesce` then leaves any version already
        on the node alone rather than clearing it. Pipelines written before
        0.3.8 carry no version property at all and read back as None -- they
        were all 2.0.0, but nothing backfilled them.
        """
        records, _, _ = self._run_query("""
            MATCH (e:EduceLabID {uuid: $artifact_uuid})
            MERGE (p:Pipeline {pipeline_id: $pipeline_id})
            SET p.datetime = $datetime,
                p.version = coalesce($version, p.version)
            MERGE (p)-[:FOR]->(e)
            RETURN p, e.uuid AS artifact_uuid
            """, pipeline_id=pipeline_id, artifact_uuid=artifact_uuid, datetime=datetime,
            version=version)

        if not records:
            return None
        record = records[0]
        pipeline = dict(record['p'])
        return {
            'pipeline_id': pipeline.get('pipeline_id'),
            'artifact_uuid': record['artifact_uuid'],
            'datetime': pipeline.get('datetime'),
            'version': pipeline.get('version'),
        }

    def initialize_process(self, pipeline_id: str, proc_type: str, input_dataset_paths: list[str],
                           output_dataset_path: str, slurm_id: str, start_datetime: str,
                           released: bool | None = None,
                           output_dataset_uuid: str | None = None) -> dict | None:
        """Create a Process node linked to input/output datasets and a Pipeline.

        For PGS/SPEC the raw input dataset is matched across the pipeline
        EduceLabID's REPLACES chain (``[:REPLACES*0..]``), mirroring the read
        path (``find_datasets_for_educelabid_with_predecessors``): a pre-
        replacement scan still BELONGS_TO a predecessor UUID, so the raw node
        need not hang off the active UUID directly. REG/WEB match their upstream
        output nodes (PGSProcessed/SpectralProcessed/Registered) across
        pipelines but *not* across artifacts: a registration- or webify-only
        submission mints a fresh pipeline_id whose inputs were produced by an
        earlier pipeline, so scoping the input to this pipeline's own Processes
        would match nothing -- scoping it to the pipeline's EduceLabID chain
        instead still finds them, while keeping a mistyped path from wiring in
        another artifact's data (see ``_upstream_input_cypher``).

        Recording the same submission again is a no-op: the Process is MERGEd on
        ``(stage, start_time, slurm_id)`` *under this Pipeline*, and only a new
        Process starts at ``submitted``. Status is deliberately not part of the
        key, or re-recording after a status update would add a second Process
        (#12).

        Args:
            pipeline_id: Pipeline to attach the process to.
            proc_type: One of PGS, SPEC, REG, WEB.
            input_dataset_paths: List of input dataset paths.
            output_dataset_path: Path for the output dataset node.
            slurm_id: Slurm job ID.
            start_datetime: ISO datetime string for start time.
            released: Whether the output dataset starts out released. None takes
                ``config.release_default()``. An output that already exists
                keeps the flag it has.
            output_dataset_uuid: The output dataset's own UUID, minted by the
                pipeline. Stored on the dataset node; an output that already
                has one keeps it.

        Returns:
            Dict with process info, or None on failure.
        """
        if released is None:
            from educelab.hercdb import config
            released = config.release_default()
        base_params = {
            "pipeline_id": pipeline_id,
            "slurm_id": slurm_id,
            "start_datetime": start_datetime,
            "output_path": output_dataset_path,
            "released": released,
            "output_uuid": output_dataset_uuid,
        }

        if proc_type == "PGS":
            query = """
            MATCH (ppline:Pipeline {pipeline_id: $pipeline_id})-[:FOR]->(e:EduceLabID)
            MATCH (e)-[:REPLACES*0..]->(:EduceLabID)<-[:BELONGS_TO]-(input:PGSRaw {path: $input_path})
            MERGE (proc:Process {stage: "PGS", start_time: $start_datetime, slurm_id: $slurm_id})-[:STAGE_OF]->(ppline)
            ON CREATE SET proc.status = "submitted"
            MERGE (output:PGSProcessed {path: $output_path})
            SET output.released = coalesce(output.released, $released),
                output.uuid = coalesce(output.uuid, $output_uuid)
            MERGE (input)-[:INPUT]->(proc)-[:OUTPUT]->(output)
            RETURN proc
            """
            base_params["input_path"] = input_dataset_paths[0]

        elif proc_type == "SPEC":
            query = """
            MATCH (ppline:Pipeline {pipeline_id: $pipeline_id})-[:FOR]->(e:EduceLabID)
            MATCH (e)-[:REPLACES*0..]->(:EduceLabID)<-[:BELONGS_TO]-(input:SpectralRaw {path: $input_path})
            MERGE (proc:Process {stage: "SPEC", start_time: $start_datetime, slurm_id: $slurm_id})-[:STAGE_OF]->(ppline)
            ON CREATE SET proc.status = "submitted"
            MERGE (output:SpectralProcessed {path: $output_path})
            SET output.released = coalesce(output.released, $released),
                output.uuid = coalesce(output.uuid, $output_uuid)
            MERGE (input)-[:INPUT]->(proc)-[:OUTPUT]->(output)
            RETURN proc
            """
            base_params["input_path"] = input_dataset_paths[0]

        elif proc_type == "REG":
            query = f"""
            MATCH (ppline:Pipeline {{pipeline_id: $pipeline_id}})-[:FOR]->(e:EduceLabID)
            {_upstream_input_cypher("pg_proc", "PGSProcessed", "input_pgs_path")}
            {_upstream_input_cypher("spec_proc", "SpectralProcessed", "input_spec_path")}
            MERGE (proc:Process {{stage: "REG", start_time: $start_datetime, slurm_id: $slurm_id}})-[:STAGE_OF]->(ppline)
            ON CREATE SET proc.status = "submitted"
            MERGE (reg:Registered {{path: $output_path}})
            SET reg.released = coalesce(reg.released, $released),
                reg.uuid = coalesce(reg.uuid, $output_uuid)
            MERGE (pg_proc)-[:INPUT]->(proc)<-[:INPUT]-(spec_proc)
            MERGE (proc)-[:OUTPUT]->(reg)
            RETURN proc
            """
            base_params["input_pgs_path"] = input_dataset_paths[0]
            base_params["input_spec_path"] = input_dataset_paths[1]

        elif proc_type == "WEB":
            query = f"""
            MATCH (ppline:Pipeline {{pipeline_id: $pipeline_id}})-[:FOR]->(e:EduceLabID)
            {_upstream_input_cypher("reg_in", "Registered", "input_path")}
            MERGE (proc:Process {{stage: "WEB", start_time: $start_datetime, slurm_id: $slurm_id}})-[:STAGE_OF]->(ppline)
            ON CREATE SET proc.status = "submitted"
            MERGE (web:WebProcessed {{path: $output_path}})
            SET web.released = coalesce(web.released, $released),
                web.uuid = coalesce(web.uuid, $output_uuid)
            MERGE (reg_in)-[:INPUT]->(proc)-[:OUTPUT]->(web)
            RETURN proc
            """
            base_params["input_path"] = input_dataset_paths[0]

        else:
            self.logger.error("Unsupported proc_type: %s", proc_type)
            return None

        records, _, _ = self._run_query(query, **base_params)

        if not records:
            return None
        proc = dict(records[0]['proc'])
        return {
            'stage': proc.get('stage', ''),
            'slurm_id': str(proc.get('slurm_id', '')),
            'start_time': str(proc.get('start_time', '')),
            'status': proc.get('status', ''),
        }

    def update_process_status(self, pipeline_id: str, stage: str, status: str,
                              end_datetime: str, notes: str = None) -> dict | None:
        """Update the status, end_time and optionally the notes of a process.

        Only the pipeline's *newest* Process of that stage (by ``start_time``)
        is updated. A pipeline resubmitted under the same ``pipeline_id`` holds
        one Process per attempt, and the job reporting is the latest one --
        updating them all overwrote earlier attempts' outcomes (#12).

        Args:
            pipeline_id: The pipeline ID.
            stage: The process stage (PGS, SPEC, REG, WEB).
            status: New status (completed or failed).
            end_datetime: ISO datetime string for end time.
            notes: Free text saying *where* a stage failed, for a pipeline whose
                stage is split across several jobs and where only the job that
                died knows which one it was. Written only when given, so a caller
                that passes nothing cannot blank a note another job just wrote.

        Returns:
            Dict with updated process info, or None on failure.
        """
        set_clause = 'SET proc.status = $status, proc.end_time = $end_datetime'
        if notes is not None:
            set_clause += ', proc.notes = $notes'

        records, _, _ = self._run_query(f"""
            MATCH (ppline:Pipeline {{pipeline_id: $pipeline_id}})<-[:STAGE_OF]-(proc:Process {{stage: $stage}})
            WITH proc ORDER BY proc.start_time DESC LIMIT 1
            {set_clause}
            RETURN proc
            """, pipeline_id=pipeline_id, stage=stage, status=status,
            end_datetime=end_datetime, notes=notes)

        if not records:
            return None
        proc = dict(records[0]['proc'])
        return {
            'stage': proc.get('stage', ''),
            'slurm_id': str(proc.get('slurm_id', '')),
            'start_time': str(proc.get('start_time', '')),
            'end_time': str(proc.get('end_time', '')) if proc.get('end_time') else None,
            'status': proc.get('status', ''),
            'notes': proc.get('notes'),
        }

    def delete_pipeline(self, pipeline_id: str) -> dict | None:
        """Delete a Pipeline and all its Process nodes and output dataset nodes.

        Removes the Pipeline node, every Process linked via STAGE_OF, and every
        output dataset node (PGSProcessed, SpectralProcessed, Registered,
        WebProcessed) produced by those processes.  Input datasets (PGSRaw,
        SpectralRaw, etc.) are NOT deleted.

        Returns:
            Dict with pipeline_id and counts of deleted nodes, or None if the
            pipeline was not found.
        """
        records, _, _ = self._run_query("""
            MATCH (ppline:Pipeline {pipeline_id: $pipeline_id})
            OPTIONAL MATCH (ppline)<-[:STAGE_OF]-(proc:Process)
            OPTIONAL MATCH (proc)-[:OUTPUT]->(out)
            WITH ppline, collect(DISTINCT proc) AS procs, collect(DISTINCT out) AS outs
            WITH ppline, procs, outs,
                 size(procs) AS proc_count, size(outs) AS out_count
            FOREACH (o IN outs | DETACH DELETE o)
            FOREACH (p IN procs | DETACH DELETE p)
            DETACH DELETE ppline
            RETURN $pipeline_id AS pipeline_id, proc_count, out_count
            """, pipeline_id=pipeline_id)

        if not records:
            return None
        record = records[0]
        return {
            'pipeline_id': record['pipeline_id'],
            'processes_deleted': record['proc_count'],
            'output_datasets_deleted': record['out_count'],
        }

    def get_pipeline_confirmation(self, pipeline_id: str) -> dict | None:
        """Return full pipeline summary with all stages.

        Args:
            pipeline_id: The pipeline ID.

        Returns:
            Dict with pipeline_id, artifact_uuid, date, version, status, and
            stages list. `version` is None for pipelines written before 0.3.8.
            Returns None if the pipeline is not found.
        """
        records, _, _ = self._run_query("""
            MATCH (ppline:Pipeline {pipeline_id: $pipeline_id})
            OPTIONAL MATCH (ppline)-[:FOR]->(e:EduceLabID)
            OPTIONAL MATCH (ppline)<-[:STAGE_OF]-(proc:Process)
            RETURN ppline, e.uuid AS artifact_uuid, collect(proc) AS processes
            """, pipeline_id=pipeline_id)

        if not records:
            return None

        record = records[0]
        pipeline = dict(record['ppline'])

        if not pipeline:
            return None

        processes = []
        for proc_node in record['processes']:
            proc = dict(proc_node)
            end_time = proc.get('end_time')
            processes.append({
                'proc_type': proc.get('stage', ''),
                'slurm_id': str(proc.get('slurm_id', '')),
                'start_time': str(proc.get('start_time', '')),
                'end_time': str(end_time) if end_time else None,
                'status': proc.get('status', ''),
            })

        # Sort by start_time
        processes.sort(key=lambda p: p['start_time'])

        # Compute overall status using existing helper (needs stage key)
        status_input = [{'stage': p['proc_type'], 'status': p['status']} for p in processes]
        overall_status = self._compute_pipeline_status(status_input)

        return {
            'pipeline_id': pipeline.get('pipeline_id'),
            'artifact_uuid': record['artifact_uuid'] or '',
            'datetime': pipeline.get('datetime', ''),
            'version': pipeline.get('version'),
            'status': overall_status,
            'stages': processes,
        }


def connect(uri=None, user=None, password=None) -> GraphDBConnection:
    # use system config values if not provided
    from educelab.hercdb import config
    if uri is None:
        uri = config.uri
    if user is None:
        user = config.username
    if password is None:
        password = config.password

    # open new connection
    db = GraphDBConnection(uri, user, password)
    return db
