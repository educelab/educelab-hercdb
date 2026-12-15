# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is **educelab-hercdb**, a Python package providing a graph database API and REST API for managing Herculaneum papyrus scroll data. The database uses Neo4j to model relationships between papyrus fragments (PHerc), their physical subdivisions (Cornice, Pezzo), metadata, imaging datasets, and processing pipelines.

## Development Commands

### Environment Setup
```bash
# This project uses uv for dependency management
# Install dependencies and create virtual environment
uv sync

# Activate the virtual environment
source .venv/bin/activate  # On macOS/Linux
```

### Testing
```bash
# Run all tests
uv run python -m unittest discover tests

# Run integration tests (requires Neo4j connection)
uv run python -m unittest discover tests/integration

# Run a specific test file
uv run python -m unittest tests/integration/test_db_queries.py

# Run a specific test class or method
uv run python -m unittest tests.integration.test_db_queries.TestPhercDbQueries
uv run python -m unittest tests.integration.test_db_queries.TestPhercDbQueries.test_find_artifact_name_by_uuid

# Run test scripts directly
uv run tests/integration/test_pipeline_loader.py
```

### Running the REST API Server
```bash
# Start the FastAPI server (development, with auto-reload)
uv run uvicorn educelab.hercdb.rest.server:app --reload
```

### Admin CLI tools

After `uv sync --extra server`, the package exposes shell entry points (see `[project.scripts]` in `pyproject.toml`):

- `el-hercdb-scan-report` — scan-completeness CSV report (`cli/scan_completeness.py`); writes a full report and an issues-only report, walking the PHerc hierarchy plus any `REPLACES` chains. Run via `uv run el-hercdb-scan-report --out-dir ./tmp`. By default coverage comes from loaded PGSRaw/SpectralRaw **nodes**. With `--scans-from-csv` (plus `--pgs-csv`/`--spectral-csv`, ground-truth defaults) coverage is read **directly from the scan CSVs** — **read-only on the DB, no scan-load required** — and a third `scan_completeness_review.csv` of wrong/missing/inconsistent entries is written (suppress with `--no-review`). Each row carries the **museum** (`Institution`) column.
- `el-hercdb-sample-uuid-check` — cross-checks each scan's `sample uuid` against the artifact named in its `path` (`cli/sample_uuid_check.py`); read-only, writes a categorized text report. The same module exposes `load_scan_rows`/`cross_check`, reused by the `--scans-from-csv` report.
- `el-hercdb-pipeline-cleanup` — DB-admin tool to delete pipeline records by id (`cli/cleanup_pipelines.py`); talks straight to Neo4j (no REST server). `--list` shows every pipeline + its artifact; passing one or more `uber_job_id`s deletes each via `db.delete_pipeline` (Pipeline + Process + output dataset nodes; raw/input datasets untouched). Companion to the acquisition-workflow `submit_uber_pipeline.py` pipeline-recording write path, which records every (dry-run or real) submission keyed by `uber_job_id`.
- `el-hercdb-exclude-test-scans` — DB-admin tool that takes test-run raw scans (`input_data/excluded_test_scans.csv`) out of artifact coverage (`cli/exclude_test_scans.py`). `report` (read-only) validates the list and writes the storage **delete manifest**, built by walking `(raw)-[:INPUT|OUTPUT*]->` downstream, plus side reports. `detach` removes the scans' `BELONGS_TO` edges and marks them `excluded = true`. `purge` (run after the files are deleted from storage) deletes the manifest's processed datasets and their Processes in one transaction, then any Pipeline left with no Process. It refuses if the recomputed set differs from the manifest. Deletion is per stage, not per pipeline. Queries go to the driver directly so a failed query raises instead of reading as no rows. See `docs/data_review_notes.md` §9.

### Deploying the REST API Server (Production)

For full server setup (Neo4j credentials, API tokens, systemd service), see `docs/SERVER_SETUP.md`. The production server runs one exact PyPI release from its own venv (`~/hercdb-server`), not a git checkout. `scripts/deploy_server.sh X.Y.Z` installs that version, restarts `hercdb.service` and checks that `/openapi.json` reports it, and the same command with the previous version rolls back. Deploy the server the same day a tag publishes: acquisition-workflow installs the client from PyPI with a range (`>=0.3.9,<0.4`), so a new client reaches the cluster at once (#52). `docs/deploy_log.md` records, with dates, what was run against which database (migrations, data fixes) and the server deploys. Add an entry whenever you write to production. For a visual overview, see `docs/hercdb_setup_quickstart.svg`. For the nightly Neo4j backup (offline dump → cold-spare VM, restore/DR, cron schedule), see `docs/BACKUP.md` and `scripts/neo4j_backup.sh`. Dev (.43) is reloaded from the newest `neo4j` dump every day at 04:00 by `scripts/neo4j_dev_refresh.sh` (root cron on .43), so anything written to dev is gone the next morning. It does not load the `system` dump, so dev keeps its own users and a password different from prod's.

### Database Configuration

The package reads Neo4j connection settings from:
1. Environment variables (highest priority): `EDUCEDB_URI`, `EDUCEDB_USER`, `EDUCEDB_PASSWORD`
2. Config file at `~/.educedb` (TOML format): the **first section, whatever its name** (`[database]` in the docs, `[hercdb]` on the dev machines), or top-level keys. Don't change that to a lookup by name; it would break the `[hercdb]` files.
3. Interactive prompt via `hercdb.config.request_required()`

The release settings (#81) live in their own `[release]` section: `writers` (token users allowed to release datasets) and `default` (whether new datasets start released), overridden by `HERCDB_RELEASE_WRITERS` / `HERCDB_RELEASE_DEFAULT`. `config._load_sections()` reads the file once per process, so the server needs a restart after a change. Any other section is logged as a warning and not read. On Python 3.10 (configparser, no tomllib) every value is a string, so `config._names` also parses `'["a", "b"]'`.

## Architecture

### Project Structure

```
educelab-hercdb/
├── src/educelab/hercdb/
│   ├── __init__.py           # Package exports (backward-compatible)
│   ├── config.py             # Configuration management
│   ├── naming.py             # Object kind / method / label from node names (#23)
│   │
│   ├── db/                   # Database layer
│   │   ├── __init__.py       # Exports GraphDBConnection, connect(), DatasetType
│   │   └── connection.py     # GraphDBConnection class and queries
│   │
│   ├── rest/                 # REST API layer
│   │   ├── __init__.py
│   │   ├── server.py         # FastAPI app and routes
│   │   ├── hercdb.service    # systemd service file for production deployment
│   │   └── README.md
│   │
│   ├── client/               # REST API Python client
│   │   ├── __init__.py       # Exports HercClient
│   │   ├── herc_client.py    # HercClient class
│   │   └── README.md
│   │
│   ├── loader/               # Data loading utilities
│   │   ├── __init__.py       # Exports PhercGraphDatabaseLoader
│   │   ├── graph_loader.py   # PhercGraphDatabaseLoader class
│   │   ├── metadata_loader.py
│   │   └── scan_loader.py
│   │
│   └── cli/                  # Command-line tools
│       ├── __init__.py
│       ├── scan_completeness.py
│       ├── sample_uuid_check.py
│       ├── cleanup_pipelines.py
│       └── exclude_test_scans.py
│
├── preprocessing/            # Data preparation (notebooks, etc.)
├── tests/
│   ├── integration/          # Tests requiring Neo4j
│   ├── api/                  # REST API tests
│   └── client/               # REST API client tests
└── input_data/
```

### Core Components

**src/educelab/hercdb/db/connection.py**: Main database interface
- `GraphDBConnection`: Primary class for Neo4j interactions
- `connect()`: Factory function that uses config to create connections
- Contains all query methods for finding and filtering PHerc nodes
- `fuzzy_find_node(name, label, parent_pherc, parent_cornice, threshold, limit)`: standalone reusable primitive for fuzzy-resolving noisy PHerc/Cornice/Pezzo displayNames to ranked candidates; see "Fuzzy name lookup" under API Query Patterns
- `get_artifact_info(pherc, cornice, pezzo)`: full artifact detail by exact name (own props + metadata + assigned `educelabids` + child counts), backs `GET /artifacts?...`. `find_artifact_location_by_uuid(uuid)`: the UUID → artifact bridge, backs `GET /artifacts/{uuid}`. Both added in the API consolidation that removed `get_directly_attached_nodes`/`records_to_label_json`/`find_datasets`/`find_educelabids_for_pherc`.
- Key enums: `DatasetType` (FlatbedScan, PGSRaw, SpectralRaw, PGSProcessed, SpectralProcessed, Registered, WebProcessed)
- `_run_query` never reports a failure as "no rows". Where Neo4j couldn't serve the query it raises `DatabaseUnavailableError` (HTTP 503): unreachable (`ServiceUnavailable`/`SessionExpired`, e.g. the nightly backup), not ready (`TransientError`, e.g. starting), or failed server-side (`DatabaseError`, e.g. `TransactionStartFailed` after the 2026-10-23 full-disk panic). Any other failure (a bad query, bad data reaching `datetime()`) raises `QueryError` (HTTP 500, #34). Both are exported from `educelab.hercdb.db`. Successful queries log their Cypher at DEBUG only. The loader's own `PhercGraphDatabaseLoader._run_query` raises the same two errors, so a failed write stops a load instead of being skipped.

**src/educelab/hercdb/naming.py**: What an artifact is, worked out from its names (#23)
- Pure functions, no DB access: `object_kind(pherc, cornice, pezzo)` → `papyrus` / `cornice` / `scorza` / `pezzo` / `cassetto_piece` / `whole_cassetto` / `tavoletta` / `frammenti` (`None` for a placeholder PHerc node itself); `method(cornice)` → `Osloense` / `Fackelmann`; `label_parts` / `label` (readable lineage); `is_papyrus(pherc)`; `describe(...)` returns all four fields the REST artifact views add (`kind`, `method`, `label`, `label_parts`); `describe_tray(artifacts)` gives a whole tray's `{kind, method, label, papyri}` (most specific object wins: cornice over pezzo, any object over the bare papyrus). Also holds `PLACEHOLDERS`, the one source for the drawer-placeholder PHerc names.
- Ported from the pipeline UI's `app/services/naming.py` (`ui-redesign`), with the model doc's kind names. Derived, never stored; display names are never changed to suit it. Rules that rest on open questions carry `# Assumption Q-NN` comments (Q-09, Q-10, Q-19).
- Wired into `get_artifact_info`, `_artifact_identity` (so `find_artifact_location_by_uuid` and `list_artifacts`) and `list_cornici_and_pezzi_for_pherc`. A nested Pezzo is described with its parent Cornice's name, so it inherits the cornice's method and label.

**src/educelab/hercdb/config.py**: Configuration management
- Loads settings from environment variables, `~/.educedb` file, or prompts
- Uses `tomllib` (Python 3.11+) or `configparser` (Python 3.10)

**src/educelab/hercdb/rest/server.py**: FastAPI REST API
- Token-based authentication using `~/.tokens` file
- Logs **one INFO line per request** (`log_requests` middleware: method, path + query string, status, ms, user, client IP). uvicorn's access logger is silenced in code (not in the unit file, which is hand-kept on .41), read handlers log at DEBUG, and the write handlers keep an INFO line recording the request body. Three lines a request filled the .41 disk on 2026-10-23 (`docs/deploy_log.md`).
- App-wide exception handler maps `DatabaseUnavailableError` (Neo4j can't serve the query) to **HTTP 503** with a `Retry-After: 60` header, so clients can retry over a brief DB outage (e.g. the nightly offline backup) rather than misreading it as a 404. Writes are idempotent (`MERGE`), so retries are safe. `QueryError` (a failed query) maps to **HTTP 500** with no `Retry-After`; `HercClient` doesn't retry 500s.
- One `/artifacts` resource for PHerc/Cornice/Pezzo artifacts — by name (`?pherc=&cornice=&pezzo=`, full detail), by UUID (`/{uuid}`, location bridge), or all at once (no params, per-type dataset counts); plus `/subdivisions`, `/all-datasets`, `/educelabid/{uuid}/datasets`, `/resolve`
- `/resolve` endpoint fuzzy-resolves a noisy displayName to ranked candidates (the only fuzzy entry point; fetch endpoints match `displayName` exactly)

**src/educelab/hercdb/loader/graph_loader.py**: Database loading utilities
- `PhercGraphDatabaseLoader`: Class for bulk data loading operations
- `mark_educelabid_retired(uuid, reason)` sets `retired = true` and stores a reason string on an EduceLabID; called by `metadata_loader.py` when a Replacement UUID is a sentinel like `"discarded"` or `"."` rather than a real UUID

**src/educelab/hercdb/loader/scan_loader.py**: Scan-data loader
- Loads the 2026 scan schema: PGS and Spectral CSVs both carry `file count, missing files, zero-byte files, short files, bad format files` (parsed as ints onto the nodes as `file_count, missing_files, zero_byte_files, short_files, bad_format_files`). The Spectral `sample uuid 2` column was dropped in 2026; the loader no longer reads it.
- `normalize_complete(raw)` collapses CSV `complete` variants (`"TRUE"` / `"True"` / `"true"` / etc.) to the canonical strings `"True"`, `"False"`, or `"unknown"` so PGS and Spectral nodes share the same `complete` semantics. The canonical strings always satisfy the loader's `if complete:` guard, so re-runs overwrite stale values in either direction.
- `--replace` (default on; `--no-replace` to disable) calls `loader.delete_all_scan_nodes()` to DETACH DELETE all PGSRaw/SpectralRaw nodes before reloading (FlatbedScanDataset untouched). `add_pgs_raw_node` / `add_spectral_raw_node` MERGE on the scan `uuid` alone (a unique key) and SET `path`/`date_start`/counts, so a changed path updates the node in place rather than duplicating it — the load is idempotent.
- `--exclude` (default `input_data/excluded_test_scans.csv`; `""` to skip) runs `exclude_test_scans.DETACH_QUERY` after loading, so the listed test-run scans end up as floating, `excluded = true` nodes, and a `--replace` reload cannot re-attach them.
- `--extra-links` (default `input_data/extra_scan_links.csv`; `""` to skip) re-applies a hand-kept list of extra `BELONGS_TO` links for scans that image more than one tray, since a CSV row carries one `sample uuid` (#43; first case: `ce015560`, 76 Cr 05 LR, linked to Right as well as Left). Done by `loader/extra_scan_links.py`, which also runs on its own (`python -m educelab.hercdb.loader.extra_scan_links [--apply]`). It never re-links an excluded scan, and fails loudly on a missing scan or tray. That CSV is the one file in `input_data/` that is tracked in git (a `.gitignore` exception); everything else there stays local.
- The 2023 → 2026 reconciliation (78 backfilled sample uuids, 147 unlinked calibration/test scans, 1 dropped `sample uuid 2`) and the current spectral ground-truth file (`input_data/spectral_datasets_20260609_final.csv`, which supersedes the earlier `_reconciled.csv` with hand-corrected sample-uuid links) are recorded in `docs/data_review_notes.md` §5.

**src/educelab/hercdb/cli/scan_completeness.py**: Scan-completeness report CLI
- Generates `scan_completeness_full.csv` and `scan_completeness_issues.csv` (and, in `--scans-from-csv` mode, `scan_completeness_review.csv`)
- Wired up as the `el-hercdb-scan-report` shell command via `[project.scripts]`
- Walks `REPLACES` so pre-replacement scans on retired predecessor UUIDs still count toward an artifact's coverage
- A dataset counts as **complete** only when `complete == "True"` AND `missing_files == 0 AND zero_byte_files == 0 AND short_files == 0 AND bad_format_files == 0` (see `_is_fully_complete`). This is stricter than the raw `complete` flag. The DB layer applies the **same** rule on its `newest_completed` path via the shared `_FULLY_COMPLETE_PREDICATE` in `db/connection.py` (reached through `_dataset_sources_cypher`, so `find_datasets_for_educelabid` / `find_datasets_for_educelabid_with_predecessors` / `find_all_datasets_for_pherc` all get it; the work-list queries use the `AND`-prefixed `_FULLY_COMPLETE_CYPHER` form of the same string), so the report and the REST `newest_completed` results agree. Note the rule applies to **raw** datasets only — a processed dataset has no file counts, and counts as complete when its Process finished. The two are twins — one Python (`_is_fully_complete`), one Cypher (`_FULLY_COMPLETE_PREDICATE`) — and must stay in sync; `coalesce(...,0)` keeps legacy nodes without count columns behaving as the old flag-only filter.
- **Two coverage sources.** Default: loaded PGSRaw/SpectralRaw nodes via `classify()`. `--scans-from-csv`: coverage read directly from the scan CSVs (`load_scan_rows` + `build_coverage` + `classify_from_csv`), pooling scans across each UUID's `REPLACES` chain via `db.find_predecessor_uuid_map()`. The CSV path is **read-only on the DB and needs no scan-load** — used to answer "what still needs scanning + which museum" before the new scans are loaded. Both apply the same strict `_is_fully_complete` / `sample_uuid_check.is_row_complete` rule. **Artifact attribution is always by `sample uuid` → exact Neo4j node**, so `118a`/`118b` (distinct PHerc nodes, distinct UUIDs) are never conflated; the path is used only for the cross-check.
- **Review report** (`--scans-from-csv` only): flags **sample-uuid data errors only** — `WRONG_SAMPLE_UUID` and `ORPHAN_SAMPLE_UUID` (both high, scan-side from `sample_uuid_check.cross_check`). Deliberately **excluded**: `INCOMPLETE_FILES` (scanned-but-not-good artifacts — they already appear in the issues CSV with an `incomplete` status, so not duplicated here) and `UNLINKED_UUID` (minted UUIDs with no artifact — out of scope for "what needs scanning"; `db.find_unassigned_educelabids()` still exists for that lookup but is no longer called). Note: the cross-check compares PHerc number **sets**, so it cannot detect an `118a`↔`118b` swap (paths omit the alpha suffix); documented in `cli/sample_uuid_check.py`.

**src/educelab/hercdb/client/herc_client.py**: REST API client
- `HercClient`: Lightweight Python client wrapping all REST endpoints
- Constructor takes `host`, `token`, and optional `port`, `scheme`, plus resilience knobs `timeout`, `retries`, `backoff_factor`, `backoff_max`
- Uses one `requests.Session` with an `HTTPAdapter(Retry(...))`: **automatically retries** connection errors / read timeouts / 502-503-504 on **all** verbs (safe — writes are idempotent `MERGE`s) and applies a per-request `timeout`. Defaults span ~108s (`0,4,8,16,20,20,20,20`), riding over the nightly backup 503 window. All calls funnel through `_request` (which takes `tolerate_404` for the two dataset methods that return empty on 404 instead of raising).
- Methods mirror REST endpoints (`get_artifact_by_name`, `get_artifact`, `get_subdivisions`, `resolve`, `get_pipelines`, etc.). `initialize_pipeline(..., version=None)` omits the key from the payload when `None`, so an unversioned call is byte-for-byte the pre-0.3.8 request.

### Import Patterns

```python
# Recommended new imports
from educelab.hercdb.db import connect, GraphDBConnection, DatasetType
from educelab.hercdb.loader import PhercGraphDatabaseLoader
from educelab.hercdb.client import HercClient

# Backward-compatible imports (still work)
from educelab.hercdb import connect, GraphDBConnection
from educelab.hercdb.api import DatasetType  # via alias
```

### Graph Database Schema

The Neo4j database models Herculaneum scroll data with these primary node types:

- **PHerc**: Individual papyrus scrolls (identified by `displayName`). PHercs that are organized as Casette also carry the additional `:Casetta` label.
- **Cornice**: Physical subdivisions of PHerc (some scrolls)
- **Pezzo**: Smaller fragments (can be under PHerc or Cornice)
- **Name model (PHerc/Cornice/Pezzo)**: each carries a single canonical `displayName` (always populated, the only name shown to users) plus an `aliases` string-array — the de-duplicated set of every known form (displayName + uuid-sheet `name` + Casetta synonyms + spelling variants). `aliases` is the match surface; resolution goes through `fuzzy_find_node` (which scores against displayName + aliases) and a full-text index `artifact_names` on `[displayName, aliases]`. See "Display Names vs Internal Names" and the name-model plan in `.claude/plans/name_displayname_alias_model.md`.
- **Disegni**: Historical drawings depicting scrolls
- **EduceLabID**: Links physical objects to UUIDs and datasets. May carry a `retired = true` flag with a `retired_reason` string when the UUID was retired without a successor (sentinel `Replacement UUID` value in the UUID file). A tray assigned to several nodes (a shared tray) carries its uuid-sheet row's names as `sheet_pherc` / `sheet_cornice` (e.g. `"1157-1191"`, `"2 (oslo)"`): they name the tray, so the loader adds them to a node's `aliases` only where they name that node (`graph_loader.names_papyrus` / `same_number`, #61).
- **Dataset nodes**: FlatbedScanDataset, PGSRaw, SpectralRaw (imaging data); PGSProcessed, SpectralProcessed, Registered, WebProcessed (pipeline outputs, attached to a Process rather than to an EduceLabID). PGSRaw/SpectralRaw carry `uuid` (the scan's own id, the MERGE key), `path`, `date_start`/`date_end`, `complete`, and the 2026 integer counts `file_count`, `missing_files`, `zero_byte_files`, `short_files`, `bad_format_files`. Every dataset but FlatbedScanDataset carries a boolean `released` (0.3.9, the publish flag), plus `released_by`/`released_at` once someone changes it: new nodes take `config.release_default()` (`HERCDB_RELEASE_DEFAULT`, default true), an existing node keeps its flag when rewritten (`coalesce`), and `scan_loader --replace` saves and restores scan flags around its wipe, and also writes them to `tmp/scan_release_flags_<timestamp>.json`, so a load that stops after the wipe can be rerun with `--release-flags <file>`. Pre-0.3.9 nodes have none until `preprocessing/migrate_release_flag.py --apply` runs. Processed datasets also carry their own `uuid` (0.3.9), the one the pipeline minted and passed as `output_dataset_uuid`; older ones get it from `preprocessing/migrate_dataset_uuids.py`, which reads each output's `metadata.json`.
- **Pipeline**: Processing pipelines with `pipeline_id` and an optional `version` (the semantic version of the pipeline code that submitted them, recorded at submission time; every stage of one submission shares it). Nodes written before 0.3.8 have no `version` and read back as `None` — they were all `2.0.0`, but nothing backfilled them.
- **Process**: Pipeline stages with `stage`, `status`, `datetime`, `slurm_id`
- **Metadata nodes**: Author, Language, Unroller, CustodialInstitution, etc.

Key relationships:
- `PHerc -[:HAS]-> Cornice -[:HAS]-> Pezzo`
- `PHerc -[:HAS]-> Pezzo` (direct)
- `EduceLabID -[:ASSIGNED_TO]-> (PHerc|Cornice|Pezzo)`
- `Dataset -[:BELONGS_TO]-> EduceLabID`
- `(new:EduceLabID) -[:REPLACES]-> (orig:EduceLabID)` — UUID replacement chain. Only the new UUID gets `ASSIGNED_TO` an artifact; pre-replacement scans may still `BELONG_TO` the original. Walk `[:REPLACES*0..]` from the active UUID to gather scans across the chain.
- `Process -[:STAGE_OF]-> Pipeline`, `Pipeline -[:FOR]-> EduceLabID`, `Process -[:OUTPUT]-> (PGSProcessed|SpectralProcessed|Registered|WebProcessed)`
- `PHerc -[:AUTHORED_BY]-> Author`, `PHerc -[:HAS_LANGUAGE]-> Language`, etc.

### API Query Patterns

The `GraphDBConnection` class provides two patterns for queries:

1. **Name resolution** (resolve a noisy/approximate displayName to nodes):
   - `fuzzy_find_node(name, label, parent_pherc, parent_cornice, threshold, limit)` — ranked candidates against displayName + aliases (see "Fuzzy name lookup" below). The old per-property `find_pherc_by_*` lookups (display_name, author, language, property_value, numeric_property, unrolled_year, etc.) were removed along with the `POST /search` endpoint.

2. **Dataset queries** (both REST dataset endpoints pool the `[:REPLACES*0..]` chain and tag each dataset with `belongs_to_uuid`):
   - **Two dataset sources, one result.** Raw scans hang off an EduceLabID via `BELONGS_TO`; processed datasets do not — they are Process outputs, reached via `EduceLabID <-[:FOR]- Pipeline <-[:STAGE_OF]- Process -[:OUTPUT]-> d`. `_dataset_sources_cypher(anchor)` emits both branches as one scoped `CALL (anchor) { ... UNION ... }` (needs **Neo4j 5.23+**; production runs 5.26.30) with a uniform projection (`d`, `date_end`, `is_complete`, `pipeline_id`, `pipeline_version`, `proc_status`), so all three methods below filter and group identically. A processed dataset is serialized with `pipeline_id` + `status` from its Process, the Pipeline's `version` (`None` when unrecorded; #27 — raw scans get no `version` key), a `date_end` taken from that Process's `end_time`, and a `complete` string (`"True"`/`"False"`, matching `normalize_complete`'s form on raw scans) derived from whether the Process finished — downstream consumers gate on `complete`, so omitting it makes processed rows read as incomplete and disappear. A processed dataset yields **one row**, from its newest Process by `start_time`, even when several Processes OUTPUT to it (#12) — consumers assume one row per path. Raw `complete` is passed through from the CSV, never backfilled from the stricter predicate. **A row is identified as processed by its label** (`ds_type in _PROCESSED_DATASET_LABELS`), not by the presence of a Process property — the two Cypher branches are partitioned by label, so the label is the branch; gating on `pipeline_id`/`proc_status` would key off a merely-incidental field. `newest_completed` therefore means "the Process finished" for processed data and the strict file-count rule for raw scans. All four pipeline outputs are exposed (`PGSProcessed`, `SpectralProcessed`, `Registered`, `WebProcessed`), though as of 0.3.4 only PGS/SPEC stages have ever run in production, so the latter two match nothing yet.
   - `find_datasets_for_educelabid_with_predecessors(uuid, ds_type=None, newest_completed=False)` - datasets for a UUID, pooled across its REPLACES chain; each dataset carries `belongs_to_uuid` (the EduceLabID it actually belongs to). Backs `GET /educelabid/{uuid}/datasets` **and** the scan-completeness report.
   - `find_datasets_for_educelabid(uuid, ds_type=None, newest_completed=False)` - single-UUID view (no chain pooling). Retained as a primitive; not wired to a REST endpoint.
   - `find_all_datasets_for_pherc(pherc_display_name, ds_type=None, newest_completed=False)` - all datasets grouped by the active/assigned EduceLabID, chain-pooled, each dataset carrying `belongs_to_uuid`.
   - `find_all_artifacts_and_educelabids_for_pherc(pherc_display_name)` - one record per (artifact, UUID) pair, plus a sentinel record for any artifact with no UUID. Suppresses the PHerc-itself row when the PHerc has Cornici/Pezzi children but no direct UUID. Used by the scan-completeness report.
   - (Removed: `find_datasets` and `find_educelabids_for_pherc` — along with the `/datasets/{type}` and `/educelabids` endpoints they backed.)

3. **Artifact detail & traversal**:
   - `get_artifact_info(pherc, cornice=None, pezzo=None)` - full detail for one artifact by exact displayName: own props, attached metadata grouped by label, assigned `educelabids`, and child counts (`cornici_count`/`pezzi_count`). No datasets. Backs `GET /artifacts?pherc=...`. Returns `None` if not found.
   - `list_phercs()` - every papyrus, one row each: `{displayName, label, label_parts, kind, literary_work, unrolling_status, metadata, cornici_count, pezzi_count}` (`label`/`label_parts`/`kind` from `naming`, #79; Author/Language in `get_artifact_info`'s `metadata` shape, which both now build with `_group_metadata`; counts from the graph, direct children). Lists only nodes `naming.is_papyrus` accepts, so it leaves out the drawer placeholders (`naming.PLACEHOLDERS`: `tavoletta`, `Cassetto`, `frammenti`) and the three loose-material PHercs (`folded sheet`, `frammento di papiro ercolanese`, `s.n. frammenti 1-2`, Assumption Q-19); every row's `kind` is `papyrus`. Backs `GET /pherc`. Not the same as `list_all_pherc_display_names`, which the scan-completeness walk uses and which keeps every node.
   - `list_cornici_and_pezzi_for_pherc(pherc_display_name)` - full hierarchy of Cornici and Pezzi; returns `{pherc, cornici, pezzi}` where each node is `{displayName, aliases, educelabids, parent}` plus `naming.describe`'s `kind`/`method`/`label`/`label_parts`. `parent` is `{type, displayName}` — a nested Pezzo's parent Cornice, or the PHerc for a directly-attached node (and `None` for the PHerc itself) — so consumers can render a Pezzo under its Cornice. Backs `GET /subdivisions`. Returns `None` if the PHerc doesn't exist.
   - (Removed: `get_directly_attached_nodes` / `records_to_label_json` / `list_cornici_pezzi`, which backed the old per-node endpoints.)

4. **UUID lookups**:
   - `find_artifact_name_by_uuid(uuid)` - returns dict with `pherc`, `cornice`, `pezzo` display names for a UUID (used internally by pipeline summaries).
   - `find_artifact_location_by_uuid(uuid)` - the UUID → artifact bridge: `{type, displayName, pherc, cornice, pezzo, parent}`. Backs `GET /artifacts/{uuid}` (the handler adds `uuid` + a composed `location`). Built from the shared `_ARTIFACT_IDENTITY_CYPHER` fragment + `_artifact_identity`, whose order (PHerc first, then by name) decides which artifact a shared UUID reports.
   - `list_artifacts()` - every assigned EduceLabID, one row per UUID: the identity above + `location`, `artifacts` (every artifact the UUID is assigned to — more than one for the 28 shared UUIDs), `datasets` (per type `{count, complete, failed, released, newest_complete_version}`, chain-pooled through `_dataset_sources_cypher`; `complete` is the `newest_completed` rule, `released` means released **and** complete, the version is picked in Python with `_as_datetime` because `datetime()` raises on a bad client-written end time), and `catalogue` (`{author, work, language}` from the PHerc). Three queries, ~2 s / 3.5 MB on dev. Backs `GET /artifacts` with no params (#21).

5. **Pipeline queries**:
   - `find_pipelines()` - returns list of all pipelines with their `pipeline_id`, `artifact_uuid` and `version`
   - `get_pipeline_status(pipeline_id)` - returns list of process stages with `start_time`, `end_time`, `stage`, `status`, `slurm_id`, plus `input_dataset_paths` (list[str], gathered from `-[:INPUT]->` dataset nodes — REG carries both its PGS + SPEC inputs) and `output_dataset_path` (str | None, from the single `-[:OUTPUT]->` node)
   - `get_all_pipeline_summaries()` - returns all pipelines with aggregated status info, including `version`, and the artifact named twice: `dataset_name` (`_format_dataset_name`, "PHerc90 Cornice …") and `label`/`label_parts` from `naming` for the same artifact (#80; `None`/`[]` when the uuid names none)
   - `get_pipeline_summaries_page(search, sort, direction, offset, limit)` - one page of those, `{rows, matched, total, sort, dir}`, via the pure module function `_page_pipeline_summaries`. Search folding (`_fold`), natural sort (`_natural_key`) and the sorts in `PIPELINE_SORTS` copy the pipeline UI's `_page()` rules, so moving paging server-side changed no result; the REST `sort` `Literal` must list the same keys (a unit test checks). Search covers `label` and `dataset_name` both; `sort=artifact` is natural order on `label` (#80), as the UI sorts the name it shows. Filtering runs in Python after the full summary build (~1.2 s for 7353 pipelines on dev), since `status` is itself computed in Python.

6. **Work-list queries** (one family for every proc_type — do not add per-stage siblings):
   - `find_unprocessed_datasets(proc_type)` / `find_ambiguous_datasets(proc_type)` — `proc_type` is `SPEC`, `PGS`, `REG` or `WEB`; `ValueError` on anything else, which the REST layer maps to 400. Selection rules and *why their order matters* are in the `find_unprocessed_datasets` docstring.
   - PGS/SPEC list raw scans (`_raw_candidate_rows`). REG/WEB (#66) take earlier stages' outputs, so `_processed_unprocessed_rows` follows acquisition-workflow's `worklist.candidates()` rule for rule: an EduceLabID with a Pipeline FOR it, assigned to an artifact with a P.Herc. (first identity for a shared UUID), is ready when every input type in `_PROCESSED_WORKLISTS` has a usable dataset (path set, newest Process `completed`, newest by the timestamp ending its path, then natural path order, via `_path_order_key`) and the output type has none. Rows add `paths` (`pgs`/`spec`/`reg`). That's three bulk queries per tick, replacing the client's several requests per artifact, which filled the .41 disk on 2026-10-23. `find_ambiguous_datasets` is always `[]` for them.
   - Neo4j cannot parameterize a node label, so `_raw_candidate_rows` interpolates one looked up from `_CANDIDATE_LABELS` rather than taken from the caller; the REG/WEB queries pass their labels as a parameter. Add a proc_type by adding a dict entry, never by interpolating an argument.
   - `find_unprocessed_spectral_datasets()` / `find_ambiguous_spectral_datasets()` are 0.3.2 aliases for `('SPEC')`.

7. **Pipeline CRUD**:
   - `initialize_pipeline(pipeline_id, artifact_uuid, datetime, version=None)` - create a Pipeline node linked to an EduceLabID. `version` is the pipeline code's semantic version, stored verbatim (format is enforced at the REST boundary, not here) and **optional**: it is written with `coalesce($version, p.version)`, so re-submitting an existing `pipeline_id` without one leaves the recorded version alone instead of clearing it.
   - `initialize_process(pipeline_id, proc_type, input_dataset_paths, output_dataset_path, slurm_id, start_datetime, released=None, output_dataset_uuid=None)` - create a Process node (PGS, SPEC, REG, WEB) with input/output dataset links. Inputs are matched **without scoping to this pipeline, but always within the pipeline's artifact** — all four branches open with `MATCH (ppline:Pipeline {pipeline_id})-[:FOR]->(e:EduceLabID)`, so a Pipeline with no `FOR` edge records nothing. PGS/SPEC match the raw scan across `e`'s `REPLACES` chain. REG/WEB match their upstream `PGSProcessed`/`SpectralProcessed`/`Registered` input by `path`, scoped to the EduceLabID that input reaches through its *own* Process and Pipeline (`_upstream_input_cypher`), so cross-pipeline inputs resolve while cross-artifact ones do not — `path` has no uniqueness constraint, so an unscoped lookup would silently wire another artifact's data in as this one's provenance. The Process itself is MERGEd on `(stage, start_time, slurm_id)` **under its Pipeline**, with `status = "submitted"` set only `ON CREATE` — never put `status` back in the key, or re-recording after a status update duplicates the Process (#12). The bulk loader's `add_*_processing_node` follow the same rule. A registration- or webify-only submission mints a fresh `uber_job_id` whose inputs came from an earlier pipeline, so same-pipeline scoping recorded zero Processes and made every unattended REG batch exit `EXIT_PARTIAL`. Note the asymmetry: PGS/SPEC walk `REPLACES` **directed**, `_upstream_input_cypher` walks it **undirected**.
   - `update_process_status(pipeline_id, stage, status, end_datetime)` - update process status to archiving, completed or failed (`archiving` = output published, archive unconfirmed; off the work-list but not `complete`). Updates only the pipeline's **newest** Process of that stage (by `start_time`): a pipeline resubmitted under the same `uber_job_id` (as `resubmit_uber_pipeline.py` does) holds one Process per attempt (#12).
   - `delete_pipeline(pipeline_id)` - delete a Pipeline, all its Process nodes, and output dataset nodes (leaves input datasets untouched)
   - `get_pipeline_confirmation(pipeline_id)` - full pipeline summary with all stages, plus `version`

8. **Fuzzy name lookup** (`src/educelab/hercdb/db/connection.py`):
   - `fuzzy_find_node(name, label="PHerc", parent_pherc=None, parent_cornice=None, threshold=75, limit=10)` — standalone reusable primitive that returns ranked candidates: `[{"node", "displayName", "score", "parent_pherc", "parent_cornice"}, ...]` ordered by score desc. Use this when callers have a noisy name (typos, extra spaces, alternate spellings) and need to identify the right PHerc/Cornice/Pezzo before reaching for UUIDs/EduceLabIDs and the other `find_*` methods. **Do not** add per-endpoint fuzzy variants — compose with this method.
   - Implementation notes: normalizes by stripping **all** whitespace + lowercasing both query and candidate before scoring; scores against the **max** over a node's displayName + every `aliases` member (so any alternate form matches); exact match after normalization short-circuits to score 100 (all candidates sharing the normalized form are returned). Uses `rapidfuzz.fuzz.ratio` (not `WRatio`) — `ratio` penalizes length mismatch, which works correctly for the mostly-short identifier-style displayNames in this dataset; `WRatio`'s partial-ratio component over-scored short substrings of the query. Among equal-score candidates, substring matches (query appears verbatim in any form) sort before non-substring matches — e.g. "118a"/"1180" rank above "1168" for query "118", and "Cass."/"Cassetta" rank above unrelated names for query "cass". Alphanumeric suffix names like "118a" still require `limit ≥ 13` to appear when there are many numeric substring matches ("1118", "1180"–"1189") sorting before them alphabetically.
   - Parent semantics: for `Cornice`/`Pezzo`, the resolver recursively fuzzy-resolves any supplied parent name and scopes the child candidate fetch to those parents. Parent scores are reported separately on each result (not fused with the child score). When a parent name was *not* supplied, `parent_pherc.displayName` / `parent_cornice.displayName` is still populated as context, but `score` is `null`.
   - Casetta resolution (resolved): the loader now stores Casetta synonyms in `aliases` — for any numbered casetta it generates `Cass.N`, `Casetta N`, **and** `Casetto N` (the loader recognizes all of `Cass.`/`Casetta`/`Casetto`/`Cassetta`/`Cassetto` followed by a number; the bare word "Cassetto" with no number is left alone). So `"Casetta 20"`, `"Casetto 20"`, and `"Cass.20"` all resolve to the `Cass. 20` node at score 100, and a double-s `"Cassetto 20"` query still matches via fuzzy (~95). Synonym generation lives in `PhercGraphDatabaseLoader._casetta_synonyms` / `_expand_aliases`; the one-time migration that backfilled existing data is `preprocessing/migrate_name_aliases.py`.

### REST API Endpoints

Protected by Bearer token authentication (tokens in `~/.tokens`):

A **PHerc / Cornice / Pezzo is an "artifact"**, addressed on one `/artifacts` resource two ways: **by name** (query params, full detail) or **by UUID** (path, lightweight location bridge). The two personas the API bridges via UUID: papyrologists arrive by name, computer scientists by UUID. By-name fetch endpoints match `displayName` **exactly** — resolve noisy input with `/resolve` first (fuzzy matching lives only there).

- `GET /check-token` - Verify token validity
- `GET /home` - Welcome message
- `GET /artifacts` (no params) - Every artifact with an EduceLabID, one row per UUID, with per-type dataset counts and catalogue fields. Backed by `list_artifacts`.
- `GET /artifacts?pherc=&cornice=&pezzo=` - Full detail for one artifact by exact name (own props, metadata, assigned `educelabids`, child counts; no datasets). `cornice`/`pezzo` without `pherc` → 422, not found → 404. Backed by `get_artifact_info`.
- `GET /artifacts/{uuid}` - Resolve a UUID to its artifact: `{uuid, type, displayName, pherc, cornice, pezzo, parent, kind, method, label, label_parts, location}`. Backed by `find_artifact_location_by_uuid`.
- Every artifact view (`/artifacts` by name, by UUID, the list and its `artifacts` entries, and `/subdivisions` nodes) carries the derived `kind` / `method` / `label` / `label_parts` from `naming.describe` (#23). `GET /artifacts` list rows also carry `tray` (`{kind, method, label, papyri}` from `naming.describe_tray`; a shared tray is labelled "Cornice 1 (Osloense): PHerc. 216, 219, 225"), and `/subdivisions` nodes carry `shared_with` (objects of other papyri on the same tray, via `_artifacts_on_trays`) (#47).
- `GET /pherc` - List every papyrus, one summary row each with `label`/`label_parts`/`kind` (see `list_phercs`); drawer placeholders and loose material are left out. `200 []` if none.
- `GET /subdivisions?pherc=` - List all Cornici and Pezzi (full hierarchy); each node is `{displayName, aliases, educelabids, parent, kind, method, label, label_parts}` (`parent` = `{type, displayName}`, or `None` for the PHerc — a nested Pezzo carries its parent Cornice).
- `GET /all-datasets?pherc=` - All datasets grouped by active/assigned EduceLabID, pooled across REPLACES chains; each dataset carries `belongs_to_uuid`. Optional `dataset_type` (`FlatbedScan` | `PGSRaw` | `SpectralRaw` | `PGSProcessed` | `SpectralProcessed` | `Registered` | `WebProcessed`) / `newest_completed`.
- `GET /pherc/{pherc_id}/subdivisions`, `GET /pherc/{pherc_id}/all-datasets` - Path forms of the two above, kept for existing callers (same handlers via `_subdivisions` / `_all_datasets`). They 404 on PHerc ids containing a slash (`1007/1673`, 7 on the graph), even URL-encoded, because the server decodes `%2F` before routing — which is why new routes taking a PHerc id use a query parameter (#24). `HercClient` calls the query forms.
- `GET /educelabid/{uuid}/datasets` - Datasets for a UUID, pooled across its REPLACES chain; each carries `belongs_to_uuid`. Processed outputs are included and carry `pipeline_id` + `status` + the pipeline's `version` (`null` when unrecorded; also on `/all-datasets`). Optional `dataset_type` / `newest_completed` / `released_only` (the last two also on `/all-datasets`; `released_only` filters before the newest-per-type reduction).
- Both dataset reads return an empty result (`200 []`, or `artifacts: []` on `/all-datasets`) for an EduceLabID/PHerc that exists but has no matching datasets, and 404 only for an unknown id (#25). The existence check (`db.educelabid_exists` / `db.pherc_exists`) runs only when the result is empty. `HercClient` still maps a 404 to empty, so its callers see no change.
- `PUT /datasets/{dataset_uuid}/released` - Release or withdraw one dataset by its own `uuid`, body `{released, released_by?}`. 403 unless the token's user is in `config.release_writers()` (`HERCDB_RELEASE_WRITERS`); 404 on no match; 409, writing nothing, when two datasets share the uuid. Backed by `set_dataset_released`, which searches only the releasable dataset labels (EduceLabIDs have a `uuid` too).
- `GET /datasets/{proc_type}/unprocessed` - Work-list for an unattended dispatcher, one row per artifact: complete raw scans awaiting `SPEC` or `PGS` (from the newest scan), or artifacts ready for `REG` / `WEB` (inputs published, output not; rows add `paths`, #66). Case-insensitive. Empty list returns `200 []`, never 404; an unsupported proc_type returns 400. Backed by `find_unprocessed_datasets`.
- `GET /datasets/{proc_type}/ambiguous` - Complete scans that dispatcher skips, and why (currently: assigned to more than one P.Herc., so the output has no single object directory). Backed by `find_ambiguous_datasets`.
- `GET /datasets/spectral/unprocessed`, `GET /datasets/spectral/ambiguous` - The 0.3.2 spectral-only pair. Unchanged, and declared **before** the parameterized routes so FastAPI keeps matching them first. Do not reorder.
- `GET /resolve` - Fuzzy-resolve a noisy PHerc/Cornice/Pezzo displayName to ranked candidates. Query params: `name` (required), `label` (`PHerc` | `Cornice` | `Pezzo`, default `PHerc`), `parent_pherc`, `parent_cornice`, `threshold` (default 75), `limit` (default 10). Returns a JSON list with `displayName`, `name`, `score`, `nodeID` (Neo4j element ID), `parent_pherc`, `parent_cornice`. Empty result returns `200 []` (discovery endpoint, not "fetch this thing"); invalid `label` returns 400.
- (Removed in the API consolidation: `GET /pherc/{pherc_id}`, `.../cornice/{cornice_id}`, `.../pezzo/{pezzo_id}`, `.../cornice/{cornice_id}/pezzo/{pezzo_id}`, `.../datasets/{dataset_type}`, `.../educelabids` — superseded by `/artifacts`, `/all-datasets`, and the enriched `/subdivisions`.)
- `GET /pipelines` - Get all pipelines with status summaries; each row carries `version` (`null` when unrecorded) and the artifact's `label`/`label_parts` beside `dataset_name`. Any of `search` / `sort` / `dir` / `offset` / `limit` returns one page, `{rows, matched, total, sort, dir}`, instead (#26); with none, the bare list, which acquisition-workflow's `get_pipelines()` callers rely on.
- `GET /pipelines/{pipeline_id}/stages` - Get all process stages for a pipeline; each stage carries `input_dataset_paths` (list) and `output_dataset_path` (scalar, or null) alongside `proc_type`/`status`/`slurm_id`/`start_time`/`end_time`
- `POST /pipelines` - Create a new pipeline linked to an EduceLabID. Body takes an optional `version` (pipeline code's semver); omitting it is a valid pre-0.3.8 request and writes no version. When present it is validated against the official SemVer 2.0.0 grammar by `_SEMVER_RE` on `CreatePipelineRequest` — `"2.0"`, `"v2.1.0"` and `"latest"` all 422; pre-release/build metadata (`1.0.0-rc.1+build.5`) is accepted. **This is the only place the format is checked**, so nothing below the REST layer may assume a well-formed version.
- `POST /pipelines/{pipeline_id}/processes` - Create a new process (stage) within a pipeline. Optional `released` sets the output's flag; omitted, the server's `release_default` applies, so pipelines need not send it
- `PUT /pipelines/{pipeline_id}/processes/{proc_type}/status` - Update process status
- `DELETE /pipelines/{pipeline_id}` - Delete a pipeline and all its processes and output datasets
- `GET /pipelines/{pipeline_id}/confirmation` - Get full pipeline summary with all stages, plus the pipeline's `version`

**Note:** The REST API renames the `stage` field to `proc_type` in pipeline stage responses to avoid ambiguity with pipeline stage ordering.

## Important Notes

### Display Names vs Internal Names
- **`displayName`** is the single canonical, user-facing name on every PHerc/Cornice/Pezzo (e.g. "421", "118a", "Cass. 20") and is **always populated**. It is the only name to display.
- **`aliases`** (string array) is the match surface: the de-duplicated set of all known forms (displayName + the legacy uuid-sheet `name` + Casetta synonyms + spelling variants, and, for a two-number papyrus like `1007/1673`, each number on its own, so "1673" resolves to it at 100; PHerc names only, via `PhercGraphDatabaseLoader._pherc_aliases`, #45). Never display from `aliases`; use it only to *resolve* a possibly-noisy input to a node. Loaders append to `aliases` (they don't overwrite); `fuzzy_find_node` scores against it (matching displayName **or** any alias, with exact matches short-circuiting to score 100); a full-text index `artifact_names` covers `[displayName, aliases]`.
- Older `name` property is deprecated (kept as one of the alias sources during transition); `human_name` is no longer set by current loaders.
- Methods marked "Soon to be deprecated" should be avoided in new code.
- The canonical-displayName + aliases model, the one-time migration (`preprocessing/migrate_name_aliases.py`), and the duplicate-node merge are described in `.claude/plans/name_displayname_alias_model.md`.

### Naming Inconsistency: `stage` (Neo4j) vs `proc_type` (Python/REST)
- The Python API and REST layer use `proc_type` as the parameter/field name for process types (PGS, SPEC, REG, WEB).
- However, the Neo4j `Process` nodes still store this value under the property name `stage` in Cypher queries (e.g., `{stage: "PGS"}`).
- This mismatch should be reviewed and potentially reconciled in a future update.

### Query Methods
- Most find methods perform case-insensitive partial matching using Cypher regex: `(?i).*{value}.*`
- Results are typically ordered by `ph.displayName`

### Python Version Support
- Minimum: Python 3.10
- Config loading differs between 3.10 (configparser) and 3.11+ (tomllib)

### Data Loading
- `educelab.hercdb.loader` module contains utilities for bulk operations
- `preprocessing/` has Jupyter notebooks for data preparation from Google Sheets
- `scan_loader.py` normalizes the `complete` CSV column case-insensitively to `"True"` / `"False"` / `"unknown"`. With `--replace` (default) it wipes and reloads PGSRaw/SpectralRaw, MERGE-ing on the scan `uuid`, so all nodes carry the canonical `complete` and the 2026 integer count columns after a reload
- `metadata_loader.py` detects sentinel `Replacement UUID` values (anything that isn't a real UUID, e.g. `"discarded"` or `"."`) and flags the original EduceLabID as `retired = true` instead of creating a bogus successor node
- **Before reloading from the source sheets, read `docs/data_review_notes.md` §11.** Some corrections live only in the graph (the sheets are snapshots and weren't edited), so a reload puts the old values back; §11 lists each one and the script that re-applies it (first case: #49, the PHerc 176 Cornice 3/10 UUID swap)

### CSV Anomalies and Data Review
- `docs/data_review_notes.md` tracks CSV anomalies and modelling questions awaiting papyrologist confirmation (multi-row UUIDs, hard-coded loader edge cases, name-form inconsistencies). Add new entries there when you encounter data that the loaders pass through faithfully but that a domain expert should verify; update or remove entries once resolved.
- `docs/graph_data_audit.md` is the same thing seen from the **live graph** rather than the CSVs going in: open questions with current counts, parked as of 2026-09-17. Read it before acting on anything that looks like malformed artifact data — most of it is already explained in `data_review_notes.md`, and one large group that reads as corruption (28 EduceLabIDs assigned to several artifacts) is correct by design. **Do not "fix" artifact display names to tidy these up.** Display names are the join key between the uuid sheet, the metadata CSV, the scan CSVs and the graph, so renaming to satisfy one source makes the others miss. The live outstanding item is 46 scans stranded on 16 unassigned EduceLabIDs, unreachable from any artifact page; the dominant cause is a Cornice written `Cn` instead of `Cr`.
- `docs/open_questions.md` is the one index of questions waiting on an answer (mostly from the papyrologists), each with the **assumption** we work under meanwhile and what depends on it. Questions never block work: pick an assumption, add a `Q-NN` entry, and mark code that relies on it with a `# Assumption Q-NN: ...` comment so the answer can be applied with a grep. When an answer arrives, record it there and correct anything it contradicts. Detailed evidence stays in `data_review_notes.md` / `graph_data_audit.md`.
- `docs/glossary.md` defines the collection, graph and pipeline terms (papyrus, tray, cornice, scorza, cassetto, tavoletta, kind, method, …). Add new terms there as they come up.
- `docs/papyrus_tray_model.md` is the agreed vocabulary and model, from 2026-10-19: **papyrus** (the top-level catalogue entry), **tray** (the imaging unit; an EduceLabID names a tray, so a shared UUID means a shared tray, never the same object), **object** (one Cornice/Pezzo node), and the stored-with / known-as / same-scroll relations. Kind, method and tray label are derived in the API from node names, not stored. Read it before working on #21/#23 or anything that lists artifacts.

## Claude Code Instructions

### Planning Mode
When in planning mode, write the proposed plan to an `.md` file under `./.claude/` (NOT just to `~/.claude`) for review before implementation. The `.claude/` directory is gitignored and used for Claude-generated plans and drafts.
