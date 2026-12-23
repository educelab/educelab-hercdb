# Data review notes

**2026-06-02 (Task complete)** 

Running list of CSV anomalies and modelling questions that warrant papyrologist review. The current loaders preserve these patterns faithfully; this document is for tracking what to confirm with domain experts before any data or schema change.

CSV files referenced (current versions): `input_data/metadata_processed_20260428.csv`, `input_data/uuid_file_20260427.csv`.

---

## Section 1 — UUIDs that appear on multiple metadata rows

The same UUID appears in the `UUID` column for several `PapyrusNum` rows in `metadata_processed_*.csv`. The metadata loader creates one Cornice node per `(PapyrusNum, CorniceNum)` pair and links all of them to the same `EduceLabID`. Working assumption (per papyrologist input, 2026-05): each `(PHerc, Cornice)` pair represents a **distinct physical entity** even when they share an EduceLabID — the shared EduceLabID reflects shared imaging/dataset provenance, not a single physical object. Confirm.

### B1 — Aggregator + member rows

Same UUID appears on N member-PHerc rows and one aggregator-PHerc row. The aggregator names its members in `PreviouslyKnownAs`; each member references the aggregator in `CurrentlyKnownAs`.

**Question for papyrologists:** Is the aggregator (e.g. `4 PHerc. s.n.`) considered a separate entity from its members, or is it just a label for the bundle? Current decision: keep as separate entity, do not assume aggregator-contains-members in the graph.

#### `d4e782a9-6ff6-548e-b6fe-e63ea7058f48`

| PapyrusNum | CorniceNum | Role |
|---|---|---|
| `1832` | `1 (Osloense)` | member (`CurrentlyKnownAs` = `4 PHerc. s. n.`) |
| `1833` | `1 (Osloense)` | member |
| `1834` | `1 (Osloense)` | member |
| `1835` | `1 (Osloense)` | member |
| `4 PHerc. s.n.` | `1 (Osloense)` | aggregator (`PreviouslyKnownAs` = `PHerc. 1832, 1833, 1834, 1835`) |

#### `bd7d2420-05f8-5666-be61-9741c7e81f9a`

| PapyrusNum | CorniceNum | Role |
|---|---|---|
| `1829` | `1 (Osloense)` | member (`CurrentlyKnownAs` = `PHerc. s.n. I-III Cass. CXIV`) |
| `1830` | `1 (Osloense)` | member |
| `1831` | `1 (Osloense)` | member |
| `PHerc. s.n. I-III Cass CXIV` | `1 (Osloense)` | aggregator (`PreviouslyKnownAs` = `PHerc. 1829, 1839, 1831`) — note `1839` likely a typo for `1839`, since members are 1829/1830/1831 |

#### `a0eaa0ad-2ba6-5522-ba7d-3df26260078e`

| PapyrusNum | CorniceNum | Role |
|---|---|---|
| `1828` | `1 (Osloense)` | member (`CurrentlyKnownAs` = `PHerc. s.n. IV Cass. XCIV`) |
| `PHerc. s.n. IV Cass XCIV` | `1 (Osloense)` | aggregator (`PreviouslyKnownAs` = `PHerc. 1828`) |

#### `c5dbe037-6a66-5b8e-8494-9fb82bdb015f`

| PapyrusNum | CorniceNum | Role |
|---|---|---|
| `1827` | `1 (Osloense)` | member (`CurrentlyKnownAs` = `PHerc. s.n. Cass. LVIII`) |
| `PHerc. s.n. Cass. LVIII` | `1 (Osloense)` | aggregator (`PreviouslyKnownAs` = `PHerc. 1827`) |

### B2 — Co-located members, no aggregator

Same UUID + same Cornice number on multiple PapyrusNum rows. No aggregating row.

- `02160e53-71b8-52ba-bcd3-faf6c6917c66` — Cornice `1 (Fackelmann)` shared by `221`, `465`, `466`, `467`, `1081`
- `6c88ad2a-7a6a-5055-b832-babd9f859f37` — Cornice `1 (Fackelmann)` shared by `244`, `456`, `461`, `1603`
- `0c47b5ee-01cc-58b5-a18d-531778d34924` — Cornice `1 (Osloense)` shared by `603`, `610`, `636`
- `42e22e0e-719d-599e-b5a4-a285fe63e3eb` — Cornice `1 (Osloense)` shared by `1330`, `1401`, `1426`
- `d5b9ebc4-31a9-5368-90ac-eeb2893998db` — Cornice `1 (Fackelmann)` shared by `228`, `444`, `1073`
- `e5784861-d751-5d43-9a95-6d5d0806e053` — Cornice `1 (Osloense)` shared by `216`, `219`, `225`
- `05d85261-59a7-539d-ab38-286b7e9d0e51` — Cornice `1 (Osloense)` shared by `924`, `935`
- `0a9ffb4a-86bb-5433-adce-3f933c663736` — Cornice `1 (Osloense)` shared by `787`, `788`
- `25898393-91a1-5869-b7f9-067f56997c24` — Cornice `1 (Osloense)` shared by `1669`, `1701`
- `33b8e371-7556-5c13-95b6-704200520fbc` — Cornice `1 (Osloense)` shared by `907`, `909`
- `7c7c731b-1e4a-52aa-875a-3cc5a5dfcee8` — Cornice `1 (Osloense)` shared by `1751`, `1778`
- `7e1fbc2b-103a-5364-badf-e835000c6734` — Cornice `1 (Osloense)` shared by `1249`, `1320`
- `b433862d-22cc-5aff-8bf3-c88002bdabb4` — Cornice `1 (Osloense)` shared by `1493`, `1521`
- `ba8373a4-6e5b-51e4-b876-e594cdc18d17` — Cornice `1 (Osloense)` shared by `791`, `794`
- `bf4d41b8-c1cd-59f2-b717-6c4742cfab6a` — Cornice `1 (Osloense)` shared by `919`, `920`
- `d223f287-1103-5160-a89f-210e268a0554` — Cornice `2 (Osloense)` shared by `919`, `920`
- `d6a815e9-c543-56a8-8c68-8eae3ce58e0b` — Cornice `1 (Osloense)` shared by `747`, `757`
- `dc96f32e-933d-5b9b-a15e-ce379092e85b` — Cornice `1 (Osloense)` shared by `33`, `34`
- `f7b0d16b-e948-5a47-a51c-138c5a748826` — Cornice `1 (Osloense)` shared by `940`, `947`

### B3 — Same UUID, different Cornice numbers per PHerc

These are the most ambiguous: the same UUID is associated with **different Cornice numbers** depending on the PHerc.

- `4456f59f-24da-5e47-b451-0c460223efa4`:
    - PHerc `1157` → Cornice `2 (Osloense)`
    - PHerc `1191` → Cornice `1 (Osloense)`
    - UUID sheet has PHerc = `1157-1191`, Pezzo/Cr = `2 (oslo)`
- `85e4072e-b976-553a-b56f-fbb605d6ecf8`:
    - PHerc `1208` → Cornice `1 (Oslo)` (note: spelled `Oslo`, not `Osloense`)
    - PHerc `1691` → Cornice `1 (Osloense)`

**Question for papyrologists:** intentional, or a data-entry inconsistency?

---

## Section 2 — Hard-coded edge cases in the loader

These UUIDs are hard-coded in `src/educelab/hercdb/loader/metadata_loader.py` (around lines 316–338) and bypass the normal UUID-sheet processing. Each one attaches a single UUID across multiple PHercs because the UUID sheet alone could not express that.

| UUID | What the loader does | Notes |
|---|---|---|
| `02160e53-71b8-52ba-bcd3-faf6c6917c66` | Sets PHerc-name on `221`, `1081` and creates Cornice `1 (Fackelmann)`; also attaches Pezzo `465-II` to `465`, Pezzo `467-1` to `467`, Cornice `1 (Fackelmann)` to `466` | Mostly redundant with B2 metadata, plus extra Pezzo wiring |
| `d5b9ebc4-31a9-5368-90ac-eeb2893998db` | Creates Cornice `1 (Fackelmann)` under PHercs `228`, `444`, `1063` | **Resolved 2026-10-22 (#59):** `1063` was a typo for `1073`, which both the uuid sheet and metadata.csv give. The list now says `1073`, and the phantom Cornice under PHerc `1063` was removed. |
| `6c88ad2a-7a6a-5055-b832-babd9f859f37` | Creates Cornice `1 (Fackelmann)` under PHercs `244`, `456`, `461`, `1603` | Redundant with B2 metadata. Could potentially be removed. |
| `4ca2ccaa-181d-5046-bb65-b18280595e79` | Pezzo `Scorza` under PHerc `465` | |
| `67105cd9-9755-5bd0-9194-2444874fd54a` | Pezzo `Scorza` under PHerc `467` | |
| `e94d8207-3802-57e9-a5bd-b8030a1935b9` | Pezzo `Scorza` under PHerc `467` | |

**Question for papyrologists:** Now that the UUID-phase fix (`set_alias_on_assigned_node`) handles multi-PHerc cornice cases more cleanly, are these hard-codings still needed? Especially `02160e53`, `d5b9ebc4`, `6c88ad2a` which largely overlap with the B2 data.

---

## Section 3 — Naming inconsistencies between the UUID sheet and metadata

The UUID sheet (`uuid_file_*.csv`) often uses short labels like `1 (Oslo)` while metadata uses the full name `1 (Osloense)`. The loader now records the UUID-sheet form as `name` on the existing node (the `displayName` is set from the metadata form). Examples below — these all resolve correctly today; listed here only as a record of the duality.

On a **shared tray** the uuid-sheet row names the tray, not each papyrus on it (`1157-1191` / `2 (oslo)`: 1157's Cornice 2 and 1191's Cornice 1 are one tray). Until 2026-10-22 the loader copied those names onto every node, giving 1191's `1 (Osloense)` the alias `2 (oslo)` and every papyrus on a shared tray the row's list of papyri. They now live on the EduceLabID as `sheet_pherc` / `sheet_cornice` (#61).

- `(Oslo)` ↔ `(Osloense)` — pervasive; affects most B1/B2 entries above
- `Cass.78 s.n. C/D/E/F` (UUID sheet) ↔ `Cass. 78 s.n. C/D/E/F` (metadata)
- `cd2d27bf`: UUID sheet `1083 = s.n. A cass. 92` ↔ metadata PHerc `1083`

---

## Section 4 — UUID-sheet rows whose PHerc isn't recorded as such in metadata

Cases where the UUID sheet's PHerc value doesn't directly match a metadata `PapyrusNum`:

- `caa97a09-ba6d-5ea1-ae3d-ad4a08d9a31e` — UUID sheet PHerc `1362`, Cornice `Cass.75`; metadata PHerc `1362` row has no Cornice. Loader creates Cornice `Cass.75` under PHerc `1362` from the UUID sheet. Confirm Cornice belongs to PHerc 1362.
- `614efdb7-4095-56f1-b234-35b4a3bcac1a` — Same pattern, PHerc `1363` + Cornice `Cass.75`.
- `a7bee49b-cca5-53dc-b7cd-82c44c49ca2a` — UUID sheet PHerc `72 frammento`, Cornice `Cass.7`. Metadata PHerc `72` exists but UUID sheet uses the longer label `72 frammento` as the alternate name. Confirm intended.

**Resolved 2026-10-22 (#40):** the metadata CSV also put these three UUIDs on the papyrus row (the only 3 of 1871 papyrus rows with one), so each was assigned to both the PHerc and its `Cass.` node. These are cassetto pieces imaged alone, so each UUID stays on the `Cass.` node only. The loader now drops the papyrus-level edge (`unassign_pherc_if_child_assigned`), and `preprocessing/fix_pherc_level_uuids.py` removes it from an existing graph (see `deploy_log.md`). The metadata rows are still wrong at the source.

---

## Section 5 — 2026 scan-CSV reload (PGS / Spectral)

The 2026 scan datasets (`input_data/pgs_datasets_20260601(in).csv`,
`input_data/spectral_datasets_20260601 1(in).csv`) were reconciled against the 2023 CSVs
(`photogrammetry-scans-20231107.csv`, `spectral-scans-20231108.csv`) and reloaded. The 2026
spectral file shipped with many blank `sample uuid` values and dropped the `sample uuid 2`
column. The reconciliation (`preprocessing/reconcile_spectral_2026.py`) wrote
`input_data/spectral_datasets_20260601_reconciled.csv`, which was then hand-corrected into the
current ground-truth file `input_data/spectral_datasets_20260609_final.csv` (8 sample-uuid
corrections + 1 completeness fix; see the retirement note below). The loader and
`sample_uuid_check` default to the `_final` file. Items below were passed through faithfully and
warrant confirmation.

- **78 spectral `sample uuid` values backfilled from 2023** — present in the 2023 CSV for the same
  scan `uuid` but blank in the 2026 file. Restored. Confirm the 2023 associations are still correct.
- **19 spectral scans have no `sample uuid` in either 2023 or 2026** — genuinely unknown; loaded as
  unlinked SpectralRaw nodes (no `BELONGS_TO`).
- **147 brand-new 2026 spectral scans have no `sample uuid`** — loaded as unlinked nodes. Breakdown:
  95 `FocusCheck*`, 17 `*test/TEST*`, 5 `exp/Exposures`, and 30 "other" that are almost all
  `SETUP*` / `COLOR*` / `FLATS*` / `ColorCheck*` calibration captures. **Only two look like real
  artifacts and should be checked**: `MVDaily_20220930/PHerc1670Cn01` and
  `MVDaily_20230209/PHerc1506Cr28` — confirm whether these should be linked to an EduceLabID.
  (The full breakdown is reproducible by re-running `preprocessing/reconcile_spectral_2026.py`.)
- **1 dropped secondary `sample uuid 2` link** — 2023 spectral scan `ce015560-122b-46dc-a5cd-915191a3261d`
  had a second sample `c5ca1b3a-5853-54cf-9ced-43b86fccd0b0` in addition to its primary
  `10517d86-92b4-52de-b9e3-caae671ebec0`. The 2026 schema removed `sample uuid 2`, so only the primary
  `BELONGS_TO` link was recreated. **Resolved 2026-10-22 (#43):** the scan shows both trays, so the
  link to Right is kept in `input_data/extra_scan_links.csv`, which `scan_loader` re-applies after
  every load.

**2023 CSVs retired (2026-08-03).** The two 2023 scan CSVs (`photogrammetry-scans-20231107.csv`,
`spectral-scans-20231108.csv`) were verified fully subsumed by the current 2026 files
(`pgs_datasets_20260601(in).csv`, `spectral_datasets_20260609_final.csv`): every 2023 scan `uuid`
is present in its 2026 counterpart, with no `sample uuid` linkage lost. The only 2023-only datum is
the single dropped `sample uuid 2` recorded above. Both files were moved out of `input_data/` to
`tmp/obsolete/` (gitignored, recoverable) and should be deleted in a future cleanup. The earlier
`spectral_datasets_20260601 1(in).csv` intermediate — superseded by the `20260609_final` file via 8
sample-uuid corrections and 1 completeness fix — was retired to the same place.

## Section 6 — Name model migration (canonical displayName + aliases) and sample-UUID cross-check

The PHerc/Cornice/Pezzo name model was changed to a single canonical `displayName` (always
populated) plus an `aliases` match-surface (see `.claude/plans/name_displayname_alias_model.md`
and CLAUDE.md). The live DB was migrated once via `preprocessing/migrate_name_aliases.py` (`--apply`,
then `--merge-dupes`); a pre-migration backup of all node names was captured (since discarded
after the migration was verified).

**Migration outcomes:**
- **203 null-`displayName` nodes backfilled** (`displayName = coalesce(displayName, name)`): 30 PHerc
  + 173 Cornice. Most are Casetta cornici (legitimate `Cass. N` names) now carrying `Cass.N` /
  `Casetta N` / `Casetto N` synonyms; a handful are genuinely informal names (`tavoletta`, `frammenti`,
  `folded sheet`, `TH A 74`, …) that **may want a curated canonical name from the metadata sheet**.
- **8 duplicate PHerc groups merged** (16 → 8 nodes): seven were a real metadata-rich `PHerc NNN`
  (532, 571, 601, 691, 695, 957, 1512) paired with a phantom null-`displayName` twin holding one
  orphaned Cornice — the old uuid-sheet fallback created these; the cornice was reattached. The
  eighth was the `tavoletta` / `tavoletta ` (trailing space) whitespace pair. Metadata properties on
  the surviving node were preserved.

**Sample-UUID vs path cross-check (now the committed `cli/sample_uuid_check.py` / `el-hercdb-sample-uuid-check`).**
Each scan path encodes the artifact it depicts; the `sample uuid` should resolve to that artifact.
Genuine issues still needing a human decision:
- **10 wrong sample UUIDs (`PHERC_MISMATCH`)** — the path names one scroll but the UUID resolves to a
  different PHerc (e.g. path `PHerc1413` → UUID's artifact is `PHerc 1014`; also 45↔50, 1436↔1431,
  509↔506, 121↔99, 208↔207, 360↔1232, 1515↔1508, 1045↔118a). Likely fat-finger / adjacent-row entry
  errors in the scan CSVs. **Correct in source.**
- **3 wrong subdivision (`SUBDIV_MISMATCH`)** — right PHerc, wrong cornice (786 Cr3→Cornice1,
  899 Cr2→Cornice1, 207 Cr9→Cornice5). **Correct in source.**
- **16 sample UUIDs present in `uuid_file_20260427.csv` but linked to no artifact (`UUID_NOT_IN_DB`,
  45 scan rows)** — 13 have **blank `PHerc`/`Pezzo` columns** in the uuid file so no `ASSIGNED_TO`
  edge was ever made (scans of PHerc 339 Cr1–6, 1413 Cr1–4, 197 Cr2, 1416 Cr5, + 1 genuine 2025 test
  scan). **Fill in the PHerc/Pezzo for those uuid-file rows and re-run `metadata_loader.py`.** The
  other 3 (`bda57bd5`→PHerc 494, `02154ec8`→PHerc 21 Pz1, `9ba9ad06`→PHerc 1784) were *replaced*; their
  successor UUID is correctly assigned, so they resolve via the `REPLACES` chain — no action.
- **2 `CASETTA_MISMATCH`** — both benign path-string truncations pointing at the right artifact
  (`Cassetto 2 s.n.` missing the trailing ` A`; `Cass.38 (remove` truncated from
  `Cass. 38 (removed fragments)`). No action unless the path strings should be corrected.
- **36 `NONNUMERIC_PHERC`** — paths with no checkable artifact id (`PHercNULL`, `PHerctest`,
  `PHerc_Pezzo01`, etc.); calibration/test, not artifact scans.

## Section 7 — CSV-sourced scan-completeness report + curated review (pre-load)

To answer "which physical objects still need a PGS/Spectral scan, and which museum holds them"
ahead of a scanning trip — **without** loading the new scans into Neo4j — `el-hercdb-scan-report
--scans-from-csv` reads coverage directly from the scan CSVs (PGS = `pgs_datasets_20260601(in).csv`,
Spectral = `spectral_datasets_20260609_final.csv`, which recovers 78 sample uuids vs the raw `(in)`
file plus later hand corrections) and joins against the already-loaded artifact hierarchy + institution.
Read-only on the DB. Produces `scan_completeness_full.csv`, `_issues.csv`, and a curated
`scan_completeness_review.csv`.

**Review counts (run 2026-06-04, live DB):** 4,811 full rows; 1,385 issues rows; 58 review rows —
13 `WRONG_SAMPLE_UUID` (10 PHerc + 3 subdivision; same as Section 6, **correct in source**) and
45 `ORPHAN_SAMPLE_UUID` (the Section-6 `UUID_NOT_IN_DB` scans; fill in the 13 blank-`PHerc` uuid-file
rows + re-run `metadata_loader.py`). The review report flags **sample-uuid data errors only**.

It **deliberately excludes** two things that aren't sample-uuid errors:
- `INCOMPLETE_FILES` — 13 (artifact, modality) pairs scanned but with no fully-complete scan (e.g.
  PHerc 182's PGS scans have zero-byte files; 1476/1827 Spectral have missing files). Each is missing
  a good scan in **one** modality (none in both). These already appear in the **issues CSV** with an
  `incomplete` status, so they're not duplicated here. (Separately, 39 more (artifact, modality) pairs
  have a bad scan *plus* a good one — not flagged anywhere, since a usable scan exists.)
- `UNLINKED_UUID` — 130 rows in `uuid_file_20260427.csv` carry an EduceLab ID + UUID but blank
  `PHerc`/`Pezzo/Cr`, so `metadata_loader.py` creates the `EduceLabID` node with no `ASSIGNED_TO`
  edge. Minted/reserved UUIDs with no physical object — data hygiene, not "needs scanning"
  (`db.find_unassigned_educelabids()` lists them if needed).

**Known limitation:** the cross-check matches PHerc number **sets**, so it cannot catch an
`118a`↔`118b` swap (scan paths omit the alpha suffix). The coverage report itself is unaffected —
it attributes every scan by `sample uuid` to the exact Neo4j node, so `118a` and `118b` are always
distinct rows.

## Section 8 — Non-numeric `PHerc Number` values in the metadata CSV

A catalog of every non-numeric value in the `PHerc Number` column of
`metadata_file_20260427.csv` — 39 unique values (vs. 23 in the October 2025 file). The
loaders pass these through faithfully; they are catalogued here for papyrologist review.
Each entry lists the PHerc Number and the Cornice column values that follow it before the
next PHerc row.

### Casettas

Storage cases, not scrolls. Cornice column contains the group casetta label rather than a number.

| PHerc Number | Cornice rows |
|---|---|
| `Cass. 78 s.n. C` | `Cass.78 s.n. da A a F` |
| `Cass. 78 s.n. D` | `Cass.78 s.n. da A a F` |
| `Cass. 78 s.n. E` | `Cass.78 s.n. da A a F` |
| `Cass. 78 s.n. F` | `Cass.78 s.n. da A a F` |

### Foreign / Non-PHerc collections

| PHerc Number | Cornice rows | Notes |
|---|---|---|
| `Haun.1` | *(none)* | Copenhagen (Denmark) |
| `Paris.1` | *(none)* | Paris (Bibliothèque de l'Institut de France) |
| `Paris.2` | *(none)* | Paris |
| `Joannowsky Papyrus` | `I` `II` `III` `IV` `V` `VI` `VII` `VIII` | Naples; Roman numeral Cornici |

### Sine-numero Oslo fragments (`PHerc. s.n.`)

All cornice values carry the `(Osloense)` label. Unnumbered fragments held in Oslo.

| PHerc Number | Cornice rows |
|---|---|
| `4 PHerc. s.n.` | `1 (Osloense)` |
| `PHerc. s.n. A Cass II` | `1 (Osloense)` `2 (Osloense)` `3 (Osloense)` `4 (Osloense)` |
| `PHerc. s.n. B+C+D Cass I` | `1 (Osloense)` |
| `PHerc. s.n. C Cass II- s.n. A Cass XXXII` | `1 (Osloense)` |
| `PHerc. s.n. Cass LI` | `1 (Osloense)` `2 (Osloense)` |
| `PHerc. s.n. Cass XLII` | `1 (Osloense)` |
| `PHerc. s.n. Cass. LVIII` | `1 (Osloense)` |
| `PHerc. s.n. I-III Cass CXIV` | `1 (Osloense)` |
| `PHerc. s.n. IV Cass XCIV` | `1 (Osloense)` |
| `PHerc. s.n. 1-3 Cass CVI - s.n. Cass CXII` | `1 (Osloense)` |
| `PHerc. s.n.A+B Cass I` | `1 (Osloense)` |

### Likely PHerc — non-standard identifiers

**Slash-combined IDs** (two historical catalog numbers for the same physical scroll):

| PHerc Number | Cornice rows |
|---|---|
| `152/157` | `1`–`23` |
| `336/1150` | `1`–`9` |
| `908/1390` | `1`–`5` |
| `1007/1673` | `1`–`17` |
| `1078/1080` | `1` |
| `1479/1417` | `1`–`12` |
| `1577/1579` | `Scorze 1572-1579` |

**"bis" suffix:**

| PHerc Number | Cornice rows | Notes |
|---|---|---|
| `927bis` | `1` `2` | Two standard Cornici |
| `0927 bis` | *(none)* | Likely a duplicate/alternate record for `927bis`; no cornice rows |
| `1083bis` | `Scorze 1820-1821-1083bis-Cass.92 s.n. A` | Casetta-style label instead of a number |

**Letter-suffix PHerc:**

| PHerc Number | Cornice rows | Notes |
|---|---|---|
| `118a` | *(none in Cornice col)* | 12 Pezzo sub-rows (col 3) instead — different structure, Oxford |
| `118b` | *(none)* | Only top-level row |
| `0101b` | *(none)* | Two rows but no Cornice entry |
| `0137a` | *(none)* | Only top-level row |
| `0137b` | *(none)* | Only top-level row |

### Data-entry errors (cell overflow)

Not real PHerc entries — note or citation text from column 0 overflowed into the PHerc Number
column (col 1), creating spurious non-numeric values.

| PHerc Number (col 1 content) | Reconstructed context | Cornice rows |
|---|---|---|
| `in realtà` | *"4 degli 8 disegni napoletani a in realtà al PHerc. 1818."* — note near PHerc 1113 | `al PHerc. 1818."` `Scorze da 1112 a 1114` |
| `R. è ipotizzata sulla base dell'esame degli stessi disegni e dei documenti."` | *"La data di redazione dei disegni R. è ipotizzata…"* — note near PHerc 1177 | *(none)* |
| `Relazione sui Papiri Ercolanesi letta alla R. Accademia dei Lincei` | Comparetti bibliography citation split across cells, near PHerc 1119 | `in D. Comparetti-G. De Petra` |
| `PHerc. 1116` | Same Comparetti citation continuing on next row; col 2 contains `PHerc. 1117` | `PHerc. 1117` `Scorze 1115-1572` |
| `PHerc 199-Cornice 2-02990-1000nmS40{OGU}.jpg` | Note about PHerc 199 with a filename in col 1; cornice rows beneath likely belong to PHerc 199 | `1` `2` `3` `1`–`7 (Osloense)` |

### Change vs. the October 2025 file

- **New group:** 11 `PHerc. s.n.` Oslo sine-numero fragments (not in old file).
- **New group:** 5 data-entry cell-overflow errors (not in old file).
- **Count change:** `1007/1673` now has 17 cornice rows (old file showed 6).
- **Retained:** all 23 non-numeric entries from the old file are still present.

## Section 9 — Test-run raw scans excluded from artifact coverage (2026-10)

83 PGSRaw/SpectralRaw rows in the ground-truth scan CSVs are calibration or test runs, not scans of the object their `sample uuid` names: resolution tests (`*_ResTest_*`), focus checks, set-up flats/colour, colour checks, `PHerctest*`/`TestTest`, and blank/`NULL` names. The loader attached them like any other scan, so the unattended dispatcher picked several as an artifact's newest complete scan, processed them, and then treated the artifact as done.

- **List:** `input_data/excluded_test_scans.csv` (`category, label, ds_uuid, path, complete, eid, atype, aname`). The ground-truth CSVs are left as they are.
- **Graph state:** these scans are kept as floating nodes, with no `BELONGS_TO`, marked `excluded = true`, `excluded_reason` (the category), `detached_from_eid` (the EduceLabID(s) they used to belong to) and `detached_at`. That makes the detach reversible, and stops a floating node from being mistaken for a loader bug.
- **Durability:** `scan_loader.py --exclude` (on by default, reading that file) detaches them again after every load. Without it, a `--replace` reload would re-attach them.
- **Derived data:** `el-hercdb-exclude-test-scans` (`report` → `detach` → `purge`) lists every processed dataset downstream of these scans, for deletion from storage, then removes those nodes and their Processes. A REG with one test-scan input is deleted even though its other input is clean. `report` writes `needs_reprocessing.csv` with the clean outputs that lose their registration this way, and they must be re-registered by hand. On the dev copy of 2026-10-02: 17 processed datasets (11 SPEC, 1 PGS, 3 REG, 2 WEB) and 3 PGS outputs needing re-registration.
- **Question:** is the list complete? It was built from path patterns, so a test run with a normal-looking path would not be on it.

## Section 10 — Failed processed outputs with no `uuid` (2026-10)

When the 0.3.9 `migrate_dataset_uuids.py` ran on 2026-10-21 (see `docs/deploy_log.md`), 433 processed dataset nodes got no `uuid`: PGSProcessed 194, Registered 167, WebProcessed 69, SpectralProcessed 3. All of them are outputs whose newest Process `failed`. Their output was never archived, so no `metadata.json` exists to read the UUID from.

- **Effect:** these nodes can't be released or withdrawn through `PUT /datasets/{uuid}/released`. Dataset reads still return them, marked not complete, so nothing downstream treats them as data.
- **Question:** delete these nodes (and their failed Processes), or mint UUIDs for them with `--mint-missing`? Minting gives a UUID to a dataset that doesn't exist in storage.

## Section 11 — Corrections made in the graph, not in the source sheets

**Read this before reloading from the source sheets.** The CSVs in `input_data/` are snapshots and aren't expected to be loaded again. So some corrections were made in the graph only, and the sheets still hold the old, wrong values. A reload from them undoes every row below. After any reload, re-apply each row's fix (each script refuses to write unless it finds the exact state it expects).

Corrections that a reload keeps on its own aren't listed here, because they live in the loader or in a file it re-reads: #40, #45, #59, #61 (loader code), #43 (`extra_scan_links.csv`), §9 (`excluded_test_scans.csv`).

| Date | Issue | What the sheets say | What the graph says | Sheet rows still wrong | Re-apply with |
|---|---|---|---|---|---|
| 2026-11-02 | #49 | PHerc 176: `d52ae541` (scanned 2022-12-22) on Cornice 3, `9a333479` (scanned 2022-12-23) on Cornice 10 | Swapped: `d52ae541` on Cornice 10, `9a333479` on Cornice 3. The papyrologists report the trays were labelled the wrong way round at imaging; a UUID names the physical tray, so only the `ASSIGNED_TO` edges moved and the datasets follow their UUID. | `uuid_file_20260427.csv` (`mellon-herc.01229`, `.01236`); `metadata_file_20260427.csv` and `metadata_processed_20260428.csv` (176 rows `3`, `10`); `negatives.csv` (`PHercNegatives_0016`, `_0022`; not checked whether the negatives share the mix-up, Q-17 dropped) | `preprocessing/fix_176_cr3_cr10_swap.py --apply` |

Raw and processed paths for these trays still say `PHerc0176Cr03` / `Cr10` the old way round. Renaming them is the path-rename job in acquisition-workflow (GitLab work item 5).

## Section 12 — PGS scans added in December 2026

`input_data/new_datasets_20261222.csv` holds 165 new PGS scans, kept separate from the ground-truth PGS CSV. Production got 154 of them on 2026-12-23 (`new_datasets_20261222_load.csv`); 11 are held (`new_datasets_20261222_held.csv`).

- **A full reload drops these scans.** `scan_loader --replace` (the default until #96) deletes every scan and reloads only the CSVs it is given. After one, load `new_datasets_20261222_load.csv` again with `--no-replace`. `el-hercdb-scan-report --scans-from-csv` doesn't see these scans either; the default mode does.
- **Held: 10 scans of five `TH` items** (#94, Q-21). Side A and side B are separate scans under one UUID.
- **Held: 1 scan of `PHerc. s.n. A Cass II` Cornice 4** (`28e34a3a`; #95, Q-22). The spectral scan already on that tray has `Cr01` in its path.
- **UUID sheet typo:** `uuid_file_20260427.csv` lists `e557809b` (`mellon-herc.03640`) as PHerc 1234 `2 (Oslo)`, the same as the row before it. The graph and the new scan's path both say Cornice 3, so the scan was loaded there.
- **Rescans:** eight trays of PHerc 182 and 183 had 2022 scans with zero-byte files. Both scans are kept, and the work-list uses the new one.

## Maintenance

Every open question here also has an entry in [open_questions.md](open_questions.md), which records the assumption we work under until it's answered. Add new questions there too.

Add a new entry whenever a CSV anomaly is found that the loaders pass through faithfully but that a domain expert should verify. When a question is resolved, replace the “Question” line with the resolution and date so the file remains a record of decisions.
