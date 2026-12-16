# Changelog

All notable changes to this project will be documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

---

## [0.3.15] - 2026-12-16

### Added
- **Daily dev refresh from the nightly dump** (#87, #89). `scripts/neo4j_dev_refresh.sh` reloads the dev Neo4j on the backup VM from the newest `neo4j-*.dump` every day at 04:00 (root cron), so anything written to dev is gone the next morning. It refuses a dump older than 24 hours and restarts Neo4j if the load fails. It doesn't load the `system` dump, so dev keeps its own users and a password different from production's. Setup and the restore test for the `system` dump are in `docs/BACKUP.md`.
- `docs/glossary.md` covers name forms (`displayName`, `location` / `dataset_name`, `label`), tray labels, loose material, the UI's names for dataset types, and the release terms (#84). No code change.

### Fixed
- **The REG / WEB work-list picks a relabelled tray's newest dataset** (#90). Newest was judged by the whole path, so a dataset under a tray's old name (`PHerc0176Cr10_…_20260927_…`) could outrank a later one under its new name (`PHerc0176Cr03_…_20261214_…`). The timestamp ending the path is now compared first, as acquisition-workflow's picker does.

---

## [0.3.14] - 2026-11-06

### Added
- **`GET /pherc` rows carry `label`, `label_parts` and `kind`** (#79), from `naming` as on `/artifacts`, so a client can show "Cassetto 78 s.n. C" without parsing names itself.
- **`GET /pipelines` rows carry `label` and `label_parts`** (#80) for the same artifact `dataset_name` names: `"PHerc. 90, Scorze da 90 a 223"` beside `"PHerc90 Cornice Scorze da 90 a 223"`. `null` and `[]` when the pipeline's UUID names no artifact. `search` matches it too, as well as `dataset_name`.

### Changed
- **`GET /pherc` lists papyri only** (#79). It now filters on `naming.is_papyrus`, which also drops the three loose-material PHercs (`folded sheet`, `frammento di papiro ercolanese`, `s.n. frammenti 1-2`; assumption Q-19). Their trays stay on `/artifacts`. Every row's `kind` is `papyrus`.
- **`GET /pipelines?sort=artifact` sorts on `label`** (#80), in natural order, instead of on `dataset_name`. Drawer objects now sort by their own names (`Cassetto …`, `Tavoletta …`) rather than all under `PHerc`.
- **Release settings have their own `[release]` section in `~/.educedb`** (#81): `writers` and `default`, still overridden by `HERCDB_RELEASE_WRITERS` / `HERCDB_RELEASE_DEFAULT`. They are no longer read from the first section as `release_writers` / `release_default`, a placement never used. The Neo4j settings are still read from the first section, whatever its name. A `writers` list is parsed on Python 3.10 too, where configparser reads it as one string.
- **Unread config is reported** (#81). A section of `~/.educedb` that nothing reads is logged as a warning instead of being ignored silently.
- **Release settings are documented** (#81) in `docs/SERVER_SETUP.md` and `docs/AUTHENTICATION.md`: the names they take, that a restart is needed, and how to check a token's writer status without changing anything.

### Fixed
- **An empty `~/.educedb`** no longer crashes the import with `StopIteration`.

---

## [0.3.13] - 2026-10-30

### Fixed
- **A failed query is a 500, not "nothing found"** (#34). `GraphDBConnection._run_query` used to return no rows for a failed query, such as a Cypher error or bad data reaching `datetime()`. Reads then answered 404 or `200 []`, and writes were lost without any error. It now raises `QueryError` (exported from `educelab.hercdb.db`), and the REST server answers 500 with no `Retry-After`. Unavailable-database errors are unchanged and still answer 503.
- **The loader stops on a failed write** (#34). `PhercGraphDatabaseLoader._run_query` used to print the error and return no rows, and the metadata `add_*_and_attach` methods skipped a row when its node lookup failed. A load could therefore finish having written nothing, as alias writes did on a graph without APOC. The loader now raises `DatabaseUnavailableError` or `QueryError`, so a row that used to be skipped stops the load.
- **`scan_loader --replace` keeps release flags if a load stops.** Before wiping the scans it writes their flags to `tmp/scan_release_flags_<timestamp>.json`. If the load then stops, rerunning with `--release-flags <file>` restores the flags from that file instead of from the graph, which no longer has them. A run with `--release-flags` still backs up the graph's current flags first, and checks the file before deleting anything.

### Changed
- **Client callers see broken queries as errors.** Where a failed query used to reach `HercClient` as an empty result (including the two dataset methods that map 404 to empty), it is now a 500, which `HercClient` raises and does not retry. A dispatcher tick whose work-list query breaks now fails instead of idling.

---

## [0.3.12] - 2026-10-27

### Added
- **REG and WEB work-lists on the server** (#66). `GET /datasets/REG/unprocessed` and `GET /datasets/WEB/unprocessed` (`find_unprocessed_datasets('REG' | 'WEB')`, `HercClient.get_unprocessed_datasets`) list the artifacts whose input stages are published and whose own output is not, one row per EduceLabID. Rows have the PGS/SPEC row's fields plus `paths`, one path per input (`pgs`, `spec`, and for WEB `reg`); `path` is the first. The rules are acquisition-workflow's `worklist.candidates()`, moved to the server. That built the list on the client with several requests per artifact, about 6,000 per tick on the dev graph, and the resulting log volume filled the production disk on 2026-10-23. The server answers in three queries; on dev its REG rows matched `candidates()` field by field. `GET /datasets/{REG|WEB}/ambiguous` is always `[]`.

---

## [0.3.11] - 2026-10-27

### Added
- **Either number finds a two-number papyrus** (#45). The 7 papyri named like `1007/1673` get each number as an alias, so `/resolve?name=1673` returns `1007/1673` at score 100. The loader adds them for PHerc names (a pezzo like `465/2` isn't split), and `preprocessing/migrate_two_number_aliases.py --apply` adds them to an existing graph. `displayName` is unchanged.
- **Extra scan links for scans that image more than one tray** (#43). `input_data/extra_scan_links.csv` lists the extra `BELONGS_TO` links, `scan_loader --extra-links` re-applies them after every load, and `python -m educelab.hercdb.loader.extra_scan_links --apply` links an existing graph. First case: the 76 Cr 05 LR spectral scan `ce015560` is listed under Right as well as Left.
- **Artifacts say what they are: `kind`, `method` and `label`** (#23). Every artifact on `GET /artifacts` (by name, by UUID, and each list row and its `artifacts` entries) and every node on `GET /subdivisions` now carries `kind` (`papyrus`, `cornice`, `scorza`, `pezzo`, `cassetto_piece`, `whole_cassetto`, `tavoletta`, `frammenti`), `method` (`Osloense` / `Fackelmann`), and a readable `label` with its `label_parts` lineage (e.g. `"PHerc. 465, Cornice 1 (Fackelmann), Pezzo 465/2"`). They're derived from the node names by the new pure module `educelab.hercdb.naming`, ported from the pipeline UI's `naming.py` with the kind names of `docs/papyrus_tray_model.md`. Nothing is stored and no display name changes. On the dev graph the kinds match the UI's object types one-to-one, except that 28 objects the UI calls "Frammenti" are cassetto pieces and the 5 trays under the `Cassetto` placeholder are whole cassetti. The rules resting on open questions are tagged Q-09, Q-10 and Q-19 (`docs/open_questions.md`). Fields are only added, so existing clients are unaffected; `GET /pherc` is unchanged.
- **Tray view** (#47). Each `GET /artifacts` row gets `tray`: `{kind, method, label, papyri}` for the tray as a whole (`naming.describe_tray`). A shared tray is labelled with its papyri, e.g. `"Cornice 1 (Fackelmann): PHerc. 221, 465, 466, 467, 1081"`. Each `/subdivisions` node gets `shared_with`: the objects of other papyri on the same tray.

### Changed
- **The REST server logs one line per request** (#65), down from three plus one per query: `GET /path?query -> status in N ms, user: U (client IP)`. uvicorn's access log is silenced in code, read handlers and successful queries' Cypher log at DEBUG, and the write handlers keep an INFO line recording the request. On 2026-10-23 these logs filled the production disk (`docs/deploy_log.md`).

### Fixed
- **A Neo4j that had panicked or was still starting read as "no rows"** (#65), so writes were lost and clients didn't retry. On 2026-10-23 a full disk left Neo4j refusing every transaction (`TransactionStartFailed`) until it was restarted. `DatabaseError` and `TransientError` now raise `DatabaseUnavailableError` like a connection failure does, which the REST layer returns as 503 with `Retry-After` and `HercClient` retries. A bad query (`ClientError`) still reads as no rows (#34).
- `label` no longer reads `"PHerc. 4 PHerc. s.n."` for the papyrus `4 PHerc. s.n.`.
- **The metadata loader put PHerc 1063 on tray `d5b9ebc4` instead of 1073** (#59), because of a typo in its hard-coded list. `preprocessing/fix_1063_phantom_cornice.py --apply` removes the resulting phantom cornice from an existing graph.
- **A shared tray's uuid-sheet names were copied onto every papyrus on it** (#61): each got the row's list of papyri (`924-935`, `1157-1191`, …) as an alias and `name`, and 1191's `1 (Osloense)` got 1157's `2 (oslo)`. The loader now keeps them on the EduceLabID as `sheet_pherc` / `sheet_cornice`, and `preprocessing/fix_shared_tray_names.py --apply` cleans an existing graph.
- **72, 1362 and 1363 had their `Cass.` tray's UUID on the papyrus too** (#40), so `/all-datasets` listed their datasets twice. The metadata loader now keeps the UUID on the `Cass.` node only, and `preprocessing/fix_pherc_level_uuids.py --apply` removes the extra edges from an existing graph.

---

## [0.3.10] - 2026-10-21

### Added
- **`el-hercdb-exclude-test-scans` takes test-run raw scans out of artifact coverage** (#32). 83 PGSRaw/SpectralRaw scans in the ground-truth CSVs are calibration or test runs, listed in `input_data/excluded_test_scans.csv`. The loader had attached them like real scans, so the dispatcher could pick one as an artifact's newest complete scan. `report` (read-only) validates the list and writes the storage delete manifest; `detach` removes the scans' `BELONGS_TO` edges and marks them `excluded = true`; `purge`, run after the files are deleted from storage, deletes the manifest's processed datasets and their Processes, then any Pipeline left with none. See `docs/data_review_notes.md` §9.
- `docs/papyrus_tray_model.md`: the agreed papyrus / tray / object vocabulary and model (#41). No code change.
- **Server-side filter, sort and paging on `GET /pipelines`** (#26). Any of `search`, `sort` (`started` / `type` / `version` / `artifact` / `status`), `dir`, `offset` or `limit` returns `{rows, matched, total, sort, dir}`; with none, the response is the plain list as before. The rules are the pipeline UI's `_page()`: folded-word search over artifact name, artifact uuid, pipeline id, stage types, version and status; natural-order artifact and version sorts; ties broken on pipeline id. Backed by `GraphDBConnection.get_pipeline_summaries_page()`; `HercClient.get_pipelines_page()` calls it.
- **`GET /artifacts` with no parameters lists every artifact** (#21), one row per assigned EduceLabID, so a client needs one call instead of one per PHerc. Each row has the identity `/artifacts/{uuid}` returns, `artifacts` (every artifact a shared UUID is assigned to), `datasets` with per-type `count` / `complete` / `failed` / `released` / `newest_complete_version` (pooled across the REPLACES chain), and `catalogue` (author, work, language). Backed by `GraphDBConnection.list_artifacts()`; `HercClient.list_artifacts()` calls it. `/artifacts?pherc=` is unchanged; `cornice` or `pezzo` without `pherc` is still a 422.
- **`GET /pherc` lists every scroll in one call** (#22), one row each with `displayName`, `literary_work`, `unrolling_status`, Author and Language under `metadata` (shaped as on `/artifacts`), and `cornici_count` / `pezzi_count`. Backed by `GraphDBConnection.list_phercs()`; `HercClient.list_phercs()` calls it. The drawer placeholders filed as PHercs (`tavoletta`, `Cassetto`, `frammenti`) are not scrolls and are left out until #23 settles object kinds.
- **Processed datasets carry their pipeline's `version`** beside `pipeline_id` (#27), on `GET /educelabid/{uuid}/datasets`, `GET /all-datasets` / `/pherc/{id}/all-datasets` and the `find_*datasets*` methods behind them. It is `null` for pipelines that recorded none (those written before 0.3.8). Raw scans don't get the key. A client no longer needs a `GET /pipelines/{id}/confirmation` call per pipeline to show it.

### Changed
- `scan_loader.py --exclude` (default `input_data/excluded_test_scans.csv`; `""` to skip) re-applies the test-scan detach after every load, so a `--replace` reload cannot re-attach them (#32).

### Fixed
- **`GET /artifacts/{uuid}` picked an arbitrary artifact for a UUID shared by several** (28 on the graph). It now reports the first by a fixed order (PHercs first, then by name), the same one the artifact list gives.
- **PHerc ids containing a slash** (`1007/1673` and six others) 404'd on `/pherc/{id}/subdivisions` and `/pherc/{id}/all-datasets`, URL-encoded or not, because the server decodes `%2F` before routing (#24). New `GET /subdivisions?pherc=` and `GET /all-datasets?pherc=` take the PHerc as a query parameter, as `GET /artifacts?pherc=` does, with the same responses and options. The path forms remain for existing callers.
- `HercClient.get_subdivisions` and `get_all_datasets_for_pherc` call the new query forms (signatures unchanged), so this client needs a server with them.
- **Dataset reads 404'd on a known id with no datasets**, so a caller couldn't tell "no datasets" from "no such id" (#25). `GET /educelabid/{uuid}/datasets` now returns `200 []` for an EduceLabID with no (matching) datasets, and `GET /all-datasets` / `/pherc/{id}/all-datasets` return `200` with `artifacts: []` for such a PHerc. Both still 404 for an unknown EduceLabID or PHerc. New `educelabid_exists` / `pherc_exists` on `GraphDBConnection` back the check. `HercClient` already treated a 404 here as empty, so its return values don't change.
- **Retried or resubmitted pipeline stages could duplicate or overwrite Process records** (#12):
  - Recording a submission again (`initialize_process`, `POST /pipelines/{id}/processes`, and the bulk loader's `add_image_processing_node` / `add_registration_processing_node`) added a second Process once the first had left `submitted`, because `status` was part of the MERGE key. The Process is now MERGEd on `(stage, start_time, slurm_id)` under its Pipeline and starts at `submitted` only when created. Two pipelines can no longer share one Process node.
  - A processed dataset that several Processes OUTPUT to came back once per Process, with conflicting `status`/`complete`. The dataset reads now return one row per dataset, from its newest Process by `start_time`.
  - `update_process_status` (and the loader's) changed every Process of the stage on the pipeline, so on a pipeline resubmitted under the same id, the retry's outcome overwrote the earlier attempt's. It now updates only the newest one, by `start_time`.

---

## [0.3.9] - 2026-10-08

### Added
- **An `archiving` Process status**: the stage's output is published on the cluster, and its transfer to the archive is not yet confirmed. `PUT /pipelines/{id}/processes/{proc_type}/status` accepts it alongside `completed` and `failed`, and so does the bulk loader's status update.
  - The work-list (`find_unprocessed_datasets`) treats an `archiving` Process like a `completed` one, so the scan isn't queued again while its archive is retried.
  - Nothing else reads it as complete: a processed dataset's `complete` flag and `newest_completed` still require `completed`, so whatever consumes that output waits for the archive.
  - The `GET /pipelines` summary reads `archiving` when no stage is submitted or failed and at least one is still archiving. An archiving stage counts as done beside a failed one (`partially_completed`).
- Datasets carry a **release (publish) flag**: a boolean `released` property on every PGSRaw, SpectralRaw, PGSProcessed, SpectralProcessed, Registered and WebProcessed node, plus `released_by` and `released_at` once someone changes it. Flatbed negatives are not published and get no flag.
- **A server-side default decides what new datasets start as.** `config.release_default()` reads `HERCDB_RELEASE_DEFAULT` or `release_default` in `~/.educedb`, and is `true` when unset, for the first pass over the data. Set it false to make every new dataset wait for review. Pipelines and loaders need no change to pick it up.
  - `initialize_process(..., released=None)`, `POST /pipelines/{id}/processes` (optional `released`) and `HercClient.initialize_process(..., released=None)` let a caller override it for one output.
  - `add_pgs_raw_node` / `add_spectral_raw_node` take `released=None` the same way.
- `PUT /datasets/{dataset_uuid}/released` with `{released, released_by?}` releases or withdraws one dataset, by its own UUID. Backed by `set_dataset_released`; `HercClient.set_dataset_released`. Returns the dataset's `type`, `uuid`, `path`, `released`, `released_by` (the caller's `released_by`, else the token's user) and `released_at`. **403** unless the token's user is listed in `release_writers` (`HERCDB_RELEASE_WRITERS`, comma-separated, or a `release_writers` list in `~/.educedb`); **404** for no such dataset; **409**, with nothing written, when two datasets share the UUID.
- **Processed datasets get their own `uuid`** (#20), as raw scans already have. `initialize_process(..., output_dataset_uuid=None)`, `POST /pipelines/{id}/processes` (optional `output_dataset_uuid`, validated as a UUID and stored in canonical form) and `HercClient.initialize_process(..., output_dataset_uuid=None)` record the UUID the pipeline minted for its output; the bulk loader's `add_image_processing_node` / `add_registration_processing_node` take it too. An output that already has one keeps it. The dataset reads return it.
- `preprocessing/migrate_dataset_uuids.py --data-root <dir>` backfills processed datasets from `<data_root>/<path>/metadata.json` (top-level `uuid`, from pipeline metadata only, never one another dataset already has). With `--apply --mint-missing` it mints one where no file gives it. `--apply` also creates a `uuid` index on each dataset label.
- `proc_types` on each `GET /pipelines` row: the pipeline's stage types in start order (#17).
- `released_only` on `GET /educelabid/{uuid}/datasets` and `GET /pherc/{id}/all-datasets` (and their DB methods and client calls) keeps only released datasets. It filters before the newest-per-type reduction, so with `newest_completed` it gives the newest *released* dataset.
- `preprocessing/migrate_release_flag.py` backfills existing datasets: analyze by default, `--apply` sets `released = true` (or `--value false`) where no flag exists yet.

### Changed
- `scan_loader.py --replace` saves every scan's release flag before wiping PGSRaw/SpectralRaw and restores it after the load (`get_scan_release_states` / `restore_scan_release_states`), so a reload doesn't undo reviewers' decisions. It stops rather than reload if the flags can't be read.

### Fixed
- `PUT /pipelines/{id}/processes/{proc_type}/status` folds `status` to lowercase and requires `end_datetime` to parse as ISO-8601, storing it in canonical `isoformat()` form and rejecting anything else with a **422** (#18). An unparseable `end_time` made Cypher's `datetime()` throw in the `newest_completed` dataset queries, so a UUID's datasets (raw scans included) came back as a 404 (#11).
- `find_all_datasets_for_pherc` picks the newest dataset per type by comparing parsed, timezone-aware datetimes rather than strings, so ISO spellings that sort differently as text order chronologically; unparseable values sort oldest instead of raising (#13).

### Backward compatibility
- Every new field is optional. A pipeline that sends no `released` gets the server default, and one that sends no `output_dataset_uuid` records its output as before (without a UUID until the backfill runs). A client that omits `released_only` sees every dataset, as before.
- Existing datasets are **not flagged until the migration runs**. Until then they have no `released` property and are excluded by `released_only=true`. Run `migrate_release_flag.py --apply` when deploying.
- Existing processed datasets **have no `uuid` until `migrate_dataset_uuids.py` runs**, and can't be released or withdrawn until they do.
- An existing dataset keeps its flag when its node is written again (`coalesce(d.released, $released)`), so only new datasets take the default.
- Nobody can change flags until `release_writers` is configured.

---

## [0.3.8] - 2026-09-18

### Added
- Pipelines record the **semantic version of the pipeline code** that submitted them, as a `version` property on the Pipeline node. All stages of one submission come from the same code, so the version belongs to the Pipeline, not to each Process.
  - `initialize_pipeline(pipeline_id, artifact_uuid, datetime, version=None)` writes it; `POST /pipelines` accepts an optional `version` field; `HercClient.initialize_pipeline(..., version=None)` sends it.
  - Validated at the REST boundary against the official SemVer 2.0.0 grammar: a malformed `version` (`"2.0"`, `"v2.1.0"`, `"latest"`) is rejected with **422** rather than stored. Pre-release and build metadata are accepted (`1.0.0-rc.1+build.5`). The DB layer stores whatever string it is handed — the check lives only in the request model.
  - Read back from `find_pipelines`, `get_all_pipeline_summaries` (so `GET /pipelines`) and `get_pipeline_confirmation` (so `GET /pipelines/{id}/confirmation`).

### Backward compatibility
- `version` is **optional** everywhere. A caller that omits it submits exactly the request it did before, and the property is simply not written — the client leaves the key out of the payload entirely, so a pre-0.3.8 server sees an unchanged body.
- Re-submitting an existing `pipeline_id` without a version leaves any recorded version in place rather than clearing it (`SET p.version = coalesce($version, p.version)`).
- Existing Pipeline nodes are **not migrated**. They were all produced by pipeline `2.0.0`, but they carry no `version` property and read back as `null` — absence means "unrecorded", not "unversioned".
- The value is stored verbatim below the REST layer; only `POST /pipelines` enforces the format.

---

## [0.3.7] - 2026-09-17

### Changed
- `get_all_pipeline_summaries` issues **three queries regardless of database size**, instead of `2N+2`. It called `get_pipeline_status` once per pipeline *and* `find_artifact_name_by_uuid` once per pipeline — about 7,290 round trips for 3,644 pipelines, and the entire cost of `GET /pipelines`. Measured end to end against production: **1208.31s → 1.92s, a 630x speedup** (from a laptop over a VPN, where per-query latency dominates; the win is smaller but real on a host beside Neo4j, where the endpoint took ~11s).
- Verified by replaying the old per-pipeline algorithm against the new one over all 3,644 pipelines: same rows, same order, same values.
- New `_all_pipeline_processes` collects every pipeline's stages in one query. It uses a pattern comprehension rather than `OPTIONAL MATCH`, so a Pipeline with no Process yields `[]` instead of a row of nulls — `_compute_pipeline_status` reads an empty list as `unknown(error)`, which is what the old path produced when `get_pipeline_status` returned `None`.

### Added
- `find_artifact_names_by_uuids(uuids)` — bulk form of `find_artifact_name_by_uuid`, one query for many uuids. A uuid that resolves to nothing is absent from the returned mapping, the dict analogue of the single-uuid method returning `None`.

### Fixed
- An EduceLabID `ASSIGNED_TO` more than one node no longer loses the more specific half of its name. 28 EduceLabIDs are in that state — `a7bee49b-cca5-53dc-b7cd-82c44c49ca2a` is assigned to both Cornice `Cass.7` and the PHerc `72` above it — so the name query returns several rows and something has to choose between them. `find_artifact_name_by_uuid` returned `records[0]`, which is well defined only while a uuid yields exactly one row: Cypher guarantees no order without an `ORDER BY`, so for those 28 the name depended on the query planner. Both lookups now keep the most specific name (pezzo over cornice over pherc, with the formatted name breaking ties), so the answer no longer varies with the plan. Three pipelines are affected in production, all of them `Cass.`-numbered cornici: `PHerc72 Cornice Cass.7`, `PHerc1363 Cornice Cass.75`, `PHerc1362 Cornice Cass.75`.
- `find_artifact_name_by_uuid` delegates to the bulk method rather than keeping its own copy of the query, so the two cannot drift apart.

### Backward compatibility
- No schema, API surface or result-shape changes. `/pipelines` returns the same rows in the same order, faster.
- The three pipeline rows above gain their cornice back. Anything that pinned those exact `dataset_name` strings should expect the longer form.

---

## [0.3.6] - 2026-09-17

### Fixed
- `find_pipelines` follows each Pipeline's own `[:FOR]` edge to its EduceLabID instead of reconstructing the link by walking to a **raw** input. The old query required `(p:Pipeline)<-[:STAGE_OF]-(:Process)<-[:INPUT]-(input)` where `input` carried a `PGSRaw` or `SpectralRaw` label, which no registration or webify pipeline can satisfy — REG consumes PGSProcessed + SpectralProcessed, WEB consumes Registered. Those pipelines matched nothing, so `get_all_pipeline_summaries` reported them with an empty `artifact_uuid`; and because the name lookup is gated on that uuid (`if artifact_uuid:`), `dataset_name` came back empty too. One missing row, both columns blank. The first three real REG submissions surfaced this — every one of them showed up in the pipeline list with no artifact name and no UUID.
- The data was never wrong. `initialize_pipeline` has always written `MERGE (p)-[:FOR]->(e)`, and `_dataset_sources_cypher` already traverses that edge to reach processed datasets — so the same REG outputs were simultaneously visible through `/educelabid/{uuid}/datasets` and invisible in `/pipelines`. This was purely the pipeline-list read path reconstructing a link that was already recorded.
- Measured against production before the change: of 3642 Pipeline nodes, 3640 carry a `FOR` edge and 3637 were resolvable by the old raw-input query. Three had `FOR` but no raw input — exactly the REG submissions. **Zero** were resolvable by the old query but lacked a `FOR` edge, so nothing that previously resolved stops resolving. The only two pipelines without a `FOR` edge are synthetic `TEST-*` rows that were already blank.
- Side effect worth knowing: one pipeline's two links disagreed, and following `FOR` corrects it. `uber-59c60910`'s SpectralRaw input hangs off an EduceLabID that was never `ASSIGNED_TO` any artifact — an orphan created by a truncated name at ingest (the scan path ends mid-word: `Dailies/Spectral/MVDaily_20230314/PHerc1784Cr01 (Facke`). The old query resolved the pipeline to that nameless orphan, which is why it showed a UUID with no name; its `FOR` edge points at the real artifact, Cornice `1 (Fackelmann)`. The orphan EduceLabID is still in the graph and wants cleaning up separately.
- `find_pipelines` no longer requires a Pipeline to have a Process. A Pipeline node created by `initialize_pipeline` but not yet given a stage now reports its artifact rather than nothing. `get_all_pipeline_summaries` already enumerated such pipelines separately, so they appeared in the list either way — they just had no artifact on them.

### Added
- `tests/integration/test_pipeline_artifact_link.py` — builds a real registration-only submission (one pipeline producing PGSProcessed/SpectralProcessed from raw scans, a second running REG over those outputs) and asserts it resolves to the right artifact, with regression guards that PGS/SPEC pipelines still resolve and that two raw inputs do not yield two rows. Self-cleaning; runs in ~5s, and fails on three of its five assertions against the old query. `find_pipelines` previously had no test coverage at all.
- The end-to-end assertion through `get_all_pipeline_summaries` is skipped unless `HERCDB_SLOW_TESTS=1` is set. That function issues one `get_pipeline_status` query per pipeline, so checking a single row costs 3600+ round trips — seconds on a host beside Neo4j, minutes over a VPN. The default path asserts the same composition (`find_pipelines` for the uuid, `find_artifact_name_by_uuid` for the name it gates) in under a second.

### Backward compatibility
- No schema, API surface or result-shape changes. `/pipelines` returns the same fields; more of them are populated.
- Consumers that treated a blank `artifact_uuid` as "this is a REG/WEB pipeline" will need to stop — that was never the intent, only the symptom.

---

## [0.3.5] - 2026-09-14

### Fixed
- `initialize_process` records REG and WEB stages whose inputs were produced by a **different** pipeline. Both branches previously required the input to already hang off a Process in the *same* pipeline (`MATCH (ppline)<-[:STAGE_OF]-(:Process)--(pg_proc:PGSProcessed {path: ...})`). A registration- or webify-only submission mints a fresh `uber_job_id` whose only stage is REG (or WEB), while its `PGSProcessed`/`SpectralProcessed`/`Registered` inputs came from an earlier pipeline — so the MATCH found nothing, `initialize_process` returned `None`, and the caller was left with a Pipeline node holding zero Processes. The jobs ran fine; hercdb simply never learned what they were.
- Inputs are now matched **across pipelines but within the pipeline's artifact**. A processed dataset reaches its EduceLabID through its own Process and Pipeline, so REG/WEB scope the input on that EduceLabID rather than on the consuming pipeline — cross-pipeline inputs resolve while cross-artifact ones do not. This is the same shape as the 0.2.2 change that made PGS/SPEC match their raw scan across the EduceLabID's `REPLACES` chain: the input's identity does not depend on which pipeline is consuming it, only on which artifact it belongs to. Emitted by one helper, `_upstream_input_cypher`, shared by REG's two inputs and WEB's one. The input `MATCH` is still required, so a genuinely missing input continues to return `None` rather than recording a Process with nothing feeding it. (0.2.2 recorded that REG/WEB "match this pipeline's own output nodes and were unaffected" — that held only because no registration-only submission had been made yet.)
- Matching on `path` alone was not enough: `path` is the key those nodes are MERGEd on, but it carries no uniqueness constraint anywhere in the repo, so a mistyped or copy-pasted path resolving under a different EduceLabID would have been wired in silently — and `get_pipeline_status` and `_dataset_sources_cypher` would then report another artifact's data as this artifact's provenance, with no error raised anywhere. The artifact scoping above closes that. Note the asymmetry it introduces: PGS/SPEC walk `REPLACES` **directed** (`(e)-[:REPLACES*0..]->`), while `_upstream_input_cypher` walks it **undirected**, so a UUID replacement on either side of the chain still matches.
- `PhercGraphDatabaseLoader.add_image_processing_node` now creates the `(:Pipeline)-[:FOR]->(:EduceLabID)` edge it was missing. It MERGEd a Pipeline without linking it to the artifact, so that write path could mint a processed dataset unreachable from any artifact — invisible both to `_dataset_sources_cypher` and to the new input scoping. No production data was in that state, but nothing enforced it.

### Changed
- The REST app's advertised `version` is read from installed package metadata (`educelab.hercdb.__version__`) instead of a hand-copied literal. It had been pinned at `"0.3.2"` since 0.3.2 — the bump was missed on both 0.3.3 and 0.3.4, so `/docs` and `/openapi.json` had been misreporting the server version for two releases. `__version__` is now exported from the package, so clients can read it too; it falls back to `"0.0.0+unknown"` when running from a source tree with no install.

### Fixed (tests)
- `test_find_datasets_for_educelabid` asserted the returned `type` was one of the three raw labels. 0.3.4 made processed outputs surface through that query, so a real `SpectralProcessed` in the database tripped an assertion that had simply not been updated. It now accepts the full `DatasetType` range.


### Backward compatibility
- No schema, API surface or result shape changes. A REG/WEB submission whose inputs *were* produced by the same pipeline — the only case that worked before — still records exactly the same nodes and relationships.
- Downstream effect worth knowing: acquisition-workflow's headless path compares recorded stages against submitted ones, so every unattended registration batch previously exited `EXIT_PARTIAL` (1), telling the caller to reconcile a batch that had actually queued cleanly. Those batches now tally correctly.

---

## [0.3.4] - 2026-09-14

### Added
- `DatasetType.PGSProcessed`, `DatasetType.SpectralProcessed`, `DatasetType.Registered` and `DatasetType.WebProcessed` — every pipeline output label — accepted everywhere a `dataset_type` filter is (the `/pherc/{id}/all-datasets` and `/educelabid/{uuid}/datasets` query param, `HercClient.get_all_datasets_for_pherc` / `get_datasets_for_educelabid`, and the three `GraphDBConnection.find_*datasets*` methods). The node labels already existed — `initialize_process` has always written them — but nothing could read them back out.
- Processed datasets now appear in the dataset results by default, alongside raw scans. Each carries `pipeline_id` and `status` from the Process that produced it, a `date_end` taken from that Process's `end_time`, and a `complete` flag — the same `"True"`/`"False"` string `normalize_complete` writes on raw scans, derived from whether the Process finished. Downstream consumers (acquisition-workflow's `common.dataset_status`) gate every dataset on `complete`; without it processed rows read as incomplete and vanish from pickers silently.
- Raw scans keep their own `complete` straight from the CSV. It is **not** backfilled from the stricter flag-plus-file-counts predicate, which would change raw semantics.

### Changed
- The three dataset queries now union two traversals instead of one. A raw scan hangs off an EduceLabID directly (`BELONGS_TO`); a processed dataset does not — it is a Process output, reached via `EduceLabID <-[:FOR]- Pipeline <-[:STAGE_OF]- Process -[:OUTPUT]-> d`. `_dataset_sources_cypher(anchor)` emits both branches with one projection (`d`, `date_end`, `is_complete`, `pipeline_id`, `proc_status`), so the filtering and grouping downstream are unchanged.
- **Requires Neo4j 5.23 or newer** (production runs 5.26.30). `_dataset_sources_cypher` uses the scoped `CALL (anchor) { ... }` variable-scope clause; the older importing-`WITH` spelling still parses but logs a deprecation notification on every dataset query.
- `newest_completed` means "the Process finished" for a processed dataset — it has no `complete` flag or file counts of its own. For raw scans the rule is untouched (`_FULLY_COMPLETE_PREDICATE`, still the twin of `scan_completeness._is_fully_complete`).

### Fixed
- `_serialize_dataset` identifies a processed row by its **label** (`ds_type in _PROCESSED_DATASET_LABELS`) rather than by the presence of a Process property. Gating on `pipeline_id` (or `proc_status`) keys off a field that merely happens to be populated — `initialize_pipeline` MERGEs on `pipeline_id`, so it is always set today, but a row without one would silently lose its status, timing and completeness, and a processed dataset with no `complete` disappears downstream. The label *is* the branch: the two halves of `_dataset_sources_cypher` are partitioned by label.
- The newest-per-type grouping in `find_all_datasets_for_pherc` compares `(ds.get('date_end') or '')`. A processed row can carry an explicit `date_end` of `None` (an unfinished Process), which raw rows never produced; `None > str` raises rather than sorting.

### Backward compatibility
- Raw-scan results are unchanged in shape and content. Callers that pass an explicit raw `dataset_type` (the scan-completeness report does, for both modalities) see nothing new.
- Callers that pass **no** `dataset_type` and assume every row is a raw scan will now also see processed rows; filter on `type` or pass `dataset_type` explicitly.
- `Registered` and `WebProcessed` are exposed but match nothing in the current database: a survey of 161 pipelines (all 41 non-completed plus 120 sampled completed) found every pipeline carries exactly one stage, only ever `PGS` or `SPEC`. They are wired for when REG/WEB stages start running.

---

## [0.3.3] - 2026-08-27

### Added
- `GET /datasets/{proc_type}/unprocessed` and `GET /datasets/{proc_type}/ambiguous`, plus `HercClient.get_unprocessed_datasets(proc_type)` / `get_ambiguous_datasets(proc_type)` and `GraphDBConnection.find_unprocessed_datasets(proc_type)` / `find_ambiguous_datasets(proc_type)` — the 0.3.2 spectral work-list, parameterized by proc_type so PGS (and later REG/WEB) share one query family rather than gaining a hard-coded sibling apiece. `proc_type` is `SPEC` or `PGS`; the path segment is case-insensitive, and anything without a work-list returns 400.

### Changed
- Nothing in the returned rows. The work-list row is byte-identical to 0.3.2's, so nothing to migrate.
- Internally, `_spectral_candidate_rows` → `_raw_candidate_rows(proc_type)`, `_spectral_rows_by_scan` → `_candidate_rows_by_scan`, `_public_spectral_row` → `_public_candidate_row`. Neo4j cannot parameterize a node label, so the query interpolates one looked up from `_CANDIDATE_LABELS` rather than taken from the caller — injection is structurally impossible, not merely unlikely.

### Backward compatibility
- `GET /datasets/spectral/unprocessed` and `/datasets/spectral/ambiguous` are unchanged and still declared *before* the parameterized routes, so FastAPI keeps matching them first and 0.3.2 clients are unaffected.
- `find_unprocessed_spectral_datasets()` / `find_ambiguous_spectral_datasets()` and the two matching `HercClient` methods remain. The client aliases deliberately still call the *literal* spectral routes, so a 0.3.3 client also works against a server that has not been upgraded yet.

---

## [0.3.2] - 2026-08-12

### Added
- `GET /datasets/spectral/unprocessed` + `HercClient.get_unprocessed_spectral_datasets()` — the work-list for the unattended spectral dispatcher: one row per artifact, its newest complete scan, carrying the dataset path plus the `pherc`/`cornice`/`pezzo` fields an output directory is named from, and `attempts`/`last_status`/`last_notes` for a retry cap. Three selection rules whose **order matters**: skip multi-object trays, take newest-per-artifact, *then* drop anything already carrying a `completed` SPEC Process. Dropping processed scans first would make the next-newest become "newest of the unprocessed", and the list would never empty.
- `GET /datasets/spectral/ambiguous` + `HercClient.get_ambiguous_spectral_datasets()` — complete scans the dispatcher skips, and why. Currently scans whose EduceLabID is assigned to more than one P.Herc.: their output has no single object directory to belong to, so a human decides where it lands. Reporting them is what stops them being silently dropped from a campaign.
- `notes` on the process-status update (`PUT /pipelines/{id}/processes/{proc_type}/status`, `update_process_status()`, `HercClient.update_process_status()`) — free text recording *where* a stage failed, for a stage split across several jobs where only the job that died knows which one it was. Optional throughout, and written only when given, so a later update without notes cannot blank a note another job just wrote.
- `GET /pipelines/{id}/stages` now returns `notes` on each stage.

### Changed
- Raw dataset paths are normalized to data-root-relative at ingest (`Dailies/` for PGS, `Dailies/Spectral/` for spectral) in `graph_loader`, rather than stored as the scan CSVs happen to record them. Idempotent, so re-running a load or loading a corrected CSV cannot double the prefix. Without this, `scan_loader --replace` (the default) would revert already-normalized paths on the next load.

---

## [0.3.0] - 2026-07-17

### Added
- `HercClient` automatically retries transient failures (connection errors, read timeouts, and `502`/`503`/`504`) with exponential backoff, and applies a per-request timeout. New constructor params `timeout`, `retries`, `backoff_factor`, `backoff_max` (defaults span ~108s, riding over the nightly Neo4j backup window). Retries cover all HTTP verbs because hercdb writes are idempotent (`MERGE`); `404`/`422` are never retried. Implemented with a single `requests.Session` + `HTTPAdapter(urllib3.Retry)` — no new dependency.
- Nightly Neo4j offline-backup tooling: `scripts/neo4j_backup.sh` (dumps both the `neo4j` and `system` databases while stopped, ships timestamped dumps to a cold-spare VM over SSH, prunes by retention, always restarts Neo4j via an EXIT trap, optional heartbeat) and the `docs/BACKUP.md` runbook (setup, cron schedule, monitoring, restore/DR, testing).
- `GET /pipelines/{id}/stages` now returns `input_dataset_paths` (list[str]) and `output_dataset_path` (str | None) on each stage. `get_pipeline_status()` traverses the existing `(input)-[:INPUT]->(proc)-[:OUTPUT]->(output)` relationships; a REG stage carries both its PGS and SPEC inputs. The stages endpoint and client are passthroughs, so no server/client change was needed.

### Changed
- REST API now returns **HTTP 503** with a `Retry-After: 60` header (instead of a misleading `404`) when Neo4j is unreachable — e.g. during the nightly offline backup or a restart. `GraphDBConnection._run_query` re-raises `ServiceUnavailable`/`SessionExpired` as the new `DatabaseUnavailableError` (exported from `educelab.hercdb.db`); an app-wide handler maps it to 503. The `None`→`404` path is preserved for genuinely empty query results.

### Infrastructure
- Migrated CI from GitLab to GitHub Actions: a build/import smoke test across Python 3.10–3.12 (`uv`) plus sdist/wheel build and `twine check`, and a PyPI publish workflow (trusted publishing via OIDC) triggered on `v*` tags and manual dispatch. Declared `pydantic` explicitly in the server extra (previously only transitive via FastAPI); pointed the Repository URL at GitHub.

---

## [0.2.2] - 2026-06-29

### Added
- `el-hercdb-pipeline-cleanup` CLI (`cli/cleanup_pipelines.py`): DB-admin tool to delete pipeline records by id (talks straight to Neo4j, no REST server). `--list` shows every pipeline + its artifact; passing one or more pipeline ids deletes each (Pipeline + Process + output dataset nodes; raw/input datasets untouched). Companion to the acquisition-workflow pipeline-recording write path.

### Fixed
- `initialize_process()` PGS/SPEC stages now match the raw input dataset across the pipeline EduceLabID's `[:REPLACES*0..]` chain, mirroring `find_datasets_for_educelabid_with_predecessors()`. A pre-replacement scan that still `BELONGS_TO` a predecessor UUID is now recorded correctly instead of being skipped. REG/WEB match this pipeline's own output nodes and were unaffected.

---

## [0.2.1] - 2026-06-22

### Added
- `parent` field on each Cornice/Pezzo in `GET /subdivisions` response (`{type, displayName}`, or `null` for the PHerc itself), so a nested Pezzo can be rendered under its Cornice without a second lookup.

---

## [0.2.0] - 2026-06-22

### Added
- `displayName` + `aliases` name model on PHerc/Cornice/Pezzo: one canonical display name, plus a deduplicated `aliases` array covering all known forms (legacy `name`, Casetta synonyms, spelling variants). Full-text index `artifact_names` covers both fields.
- Casetta synonyms auto-generated in `aliases` (`Cass.N`, `Casetta N`, `Casetto N`) so all spelling variants resolve to the canonical node at score 100.
- `:Casetta` label applied to PHerc nodes that are organised as cassette.
- Disegni (historical drawings) support in the graph loader.
- `fuzzy_find_node()` — standalone ranked-candidate primitive scoring against `displayName` + all `aliases`; exact match short-circuits to score 100.
- `GET /resolve` endpoint: fuzzy-resolves a noisy name to ranked candidates (the only fuzzy entry point in the REST API).
- `GET /artifacts?pherc=&cornice=&pezzo=` — full artifact detail by exact name (own props, metadata, assigned `educelabids`, child counts). Replaces the removed per-node endpoints.
- `GET /artifacts/{uuid}` — lightweight UUID → artifact bridge (`{type, displayName, pherc, cornice, pezzo, parent, location}`).
- `el-hercdb-scan-report` CLI (`scan_completeness.py`): generates `scan_completeness_full.csv` and `scan_completeness_issues.csv`; `--scans-from-csv` mode reads coverage directly from scan CSVs without loading them into the DB.
- 2026 scan CSV columns parsed onto PGSRaw/SpectralRaw nodes: `file_count`, `missing_files`, `zero_byte_files`, `short_files`, `bad_format_files`.
- `normalize_complete()` in `scan_loader.py` collapses `complete` CSV variants to canonical `"True"` / `"False"` / `"unknown"`.
- `--replace` / `--no-replace` flag in scan loader; default wipes and reloads PGSRaw/SpectralRaw before each run (FlatbedScanDataset untouched). MERGE on scan `uuid` makes reloads idempotent.
- `mark_educelabid_retired()` in `metadata_loader.py`: sentinel `Replacement UUID` values (e.g. `"discarded"`, `"."`) set `retired = true` on the original EduceLabID instead of creating a bogus successor node.
- `GET /subdivisions` now returns `aliases` and `educelabids` per node.

### Changed
- Package restructured into `db/`, `rest/`, `client/`, `loader/`, `cli/` submodules; old flat import paths kept as backward-compatible aliases.
- `find_datasets_for_educelabid_with_predecessors()` and `find_all_datasets_for_pherc()` pool datasets across the full `[:REPLACES*0..]` chain; each dataset carries `belongs_to_uuid`.

### Removed
- `POST /search` endpoint and associated `find_pherc_by_*` query methods (superseded by `GET /resolve`).
- Per-node REST endpoints: `GET /pherc/{id}`, `.../cornice/{id}`, `.../pezzo/{id}`, `.../datasets/{type}`, `.../educelabids` (superseded by `/artifacts`, `/all-datasets`, `/subdivisions`).
- `get_directly_attached_nodes()` / `records_to_label_json()` / `find_datasets()` / `find_educelabids_for_pherc()` from `GraphDBConnection`.

---

## [0.1.1] - 2025-02-24

### Fixed
- Submodule dependencies not included in package distribution.
- Record type key retrieval bug in query results.
- Driver initialisation check to prevent use before connection is established.

---

## [0.1.0] - 2024-07-23

### Added
- Initial pip-installable release of `educelab-hercdb`.
- `GraphDBConnection` class with Neo4j query methods for PHerc, Cornice, Pezzo, EduceLabID, and Dataset nodes.
- FastAPI REST API with token-based authentication (`~/.tokens`).
- Data loading utilities: `graph_loader.py` (PHerc hierarchy), `metadata_loader.py` (author, language, custodial institution, UUID assignment), `scan_loader.py` (flatbed, PGS, spectral datasets).
- Pipeline CRUD: create, update, delete pipelines and process stages; query status and summaries.
- `HercClient` Python client wrapping all REST endpoints.
- Configuration via environment variables (`EDUCEDB_URI` / `EDUCEDB_USER` / `EDUCEDB_PASSWORD`), `~/.educedb` TOML file, or interactive prompt.
