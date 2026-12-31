# Data Validation, PostgreSQL Schema & SQL Analytics

Reference documentation for the data layer: raw CSV validation findings (`scripts/validation/`), curated reconciliation pipeline (`src/tennis_analytics/reconcile_*.py`, `scripts/reconcile_data.py`), TML hybrid adapter (`src/tennis_analytics/tml.py`), pure DataFrame cleaning (`src/tennis_analytics/cleaning.py`), idempotent bulk loading (`src/tennis_analytics/db.py`, `src/tennis_analytics/loader.py`, `scripts/load_db.py`), PostgreSQL schema (`sql/schema.sql`), and SQL analytics views (`sql/views.sql`, `scripts/apply_views.py`, `notebooks/01_eda_atp_overview.ipynb`).

---

## 1. Raw Data Validation Findings (`ATP 2000–2026`)

Validated with `scripts/validation/validate_matches.py` and `scripts/validation/validate_players.py` prior to schema design (and kept for re-validating future season refreshes):

### Matches (`27` files — `79,299` rows, `49` columns)
- **Primary key `(tourney_id, match_num)`:** `0` nulls, `0` duplicates across all 27 seasons.
- **Tournament consistency:** All `3,757` distinct `tourney_id` values have one consistent `tourney_name`, `surface`, `tourney_level`, `draw_size`, and `tourney_date`.
- **Categorical distributions:**
  - `surface`: `Hard` (43,461), `Clay` (25,746), `Grass` (8,000), `Carpet` (2,039), `NULL` (53 — Davis Cup ties).
  - `tourney_level`: `A` (42,858), `M` (15,208), `G` (13,335), `D` (7,367), `F` (467), `O` (64 — Olympics).
  - `round`: `R32` (24,708), `R16` (13,432), `R64` (11,973), `R128` (8,672), `RR` (8,505), `QF` (6,755), `SF` (3,458), `F` (1,755), `ER` (32), `BR` (9 — Olympic/NextGen bronze medal).
  - `best_of`: `3` (61,696), `5` (17,603); `0` nulls.
- **Missing & anomalous values:**
  - All 18 serve/break-point stat columns are missing on `7,037` rows (`8.9%`), mostly Davis Cup (`6,021`) plus walkovers; `2` rows have partially missing stats.
  - `29` rows have `w_svpt == 0` or `l_svpt == 0` (including `20` walkovers stored as `0` instead of blank); `59` rows have `minutes == 0`.
  - `4` matches (all Roland Garros 2024–2025) violate `2ndWon + df <= svpt - 1stIn` — preserved and flagged via `has_stat_anomaly = TRUE`.
- **Special score outcomes (`2,818 / 79,299`):** `2,364` retirements (`RET`), `423` walkovers (`417` `W/O` + `6` `Walkover`), `20` defaults (`DEF`/`Def`/`Default`), and `11` abandoned/unfinished (`ABD`/`Played and abandoned`/`Played and unfinished`).

### Players (`atp_players.csv` — `66,912` rows, `8` columns) & Cross-Check
- **Keys & integrity:** `0` null/duplicate `player_id`s; all `2,793` distinct players appearing in 2000–2026 matches exist in `atp_players.csv` (`0` missing foreign keys).
- **Quirks:** `hand` includes `'U'` (48,620), `'R'` (16,678), `'L'` (1,585), `'A'` (13 ambidextrous), and `NULL` (16); `102` `dob` strings are partial year-only dates (e.g. `18890000`); `8` heights fall outside `140–230` cm (corrupt/wrong-unit entries).
- **Canonical source:** `atp_players.csv` is strictly at least as complete as match-row snapshots and holds the latest official `name`, `hand`, `height`, and `ioc`.

### Full 2026 Season Refresh via TennisMyLife (`data/raw/tml/2026.csv`)
Because `tennis-sackmann-archive` froze after Roland Garros (`2026-05-25`, `1,449` rows, `0/127` Roland Garros serve stats), Milestone 7 integrated the complete 2026 season (`2026-01-02` United Cup through `2026-11-29` Davis Cup Finals) from TennisMyLife (`stats.tennismylife.org`, validated via `scripts/validation/validate_tml.py`):
- **Coverage & quality (`2,830` matches, `126` tournaments):** `98.1%` serve stats (`2,775/2,830`, including `124/127` Roland Garros and `162/197` Davis Cup), `0` missing surfaces, `0` duplicate keys, `1` missing Davis Cup `round` filled as `'RR'`, and `1` serve-math anomaly (`atp:2026-M-DC-2026-FLS-M-GBR-GER-01:2`, flagged via `has_stat_anomaly = TRUE`).
- **Overlap verification vs. Sackmann (`2025` & Jan–May `2026`):** `100%` winner agreement (`1,144/1,144` in `2025`, `516/516` in `2026`) and `100%` `2026` agreement on `surface`, normalized `tourney_level`, `best_of`, and ATP rankings.
- **Normalization & player ID cross-walk (`src/tennis_analytics/tml.py`):** Maps TML `tourney_level` `250`/`500` → `A`, collapses exact per-match `tourney_date` to per-tournament `MIN(tourney_date)` (`92` tournaments), and deterministically maps all `407` TML 2026 players to Sackmann integer `player_id`s (`390` compact-name, `1` token-order, `7` guarded IOC+DOB subset-name, `5` IOC-checked spelling overrides, `11` Sackmann duplicate IDs disambiguated via historical match count/DOB, and `4` deterministic `blake2b` synthetic debutant IDs in `[900_000_000, 999_999_999]` with `0` collisions and `0` missing FKs).

---

## 2. PostgreSQL Schema (`sql/schema.sql`)

```
players (tour, player_id)  ◄── winner_id ──┐
                           ◄── loser_id  ──┼── matches (match_uid) ◄── 1:1 ── match_elo (match_uid)
tournaments (tour, tourney_id) ◄───────────┘
```

- **Multi-tour & defensive:** Every natural key includes lowercase `tour` (`'atp'`, future `'wta'`). Categorical columns (`surface`, `tourney_level`, `round`, `hand`, `entry`, `completion_status`) use `TEXT` instead of rigid SQL `ENUM`s, and non-essential columns remain nullable with universal `CHECK` constraints so pre-2000 ATP or WTA loads without schema migrations.
- **Current loaded row counts (curated `ATP 2000–2026` from `data/curated/atp/` through `2026-12-13` Next Gen ATP Finals):** `players`: **66,887** (`66,912 - 29` collapsed Sackmann duplicates `+ 4` synthetic 2026 debutants) · `tournaments`: **3,823** (`indoor` populated on regular tour + verified Davis Cup ties; clean `250`/`500`/`O`/`F` levels) · `matches`: **80,803** (`77,926` completed, `2,415` retired, `431` walkover, `21` default, `10` abandoned; **`0`** `has_stat_anomaly`) · `match_elo`: **80,803** (`80,341` rated, `462` skipped).

### `players` — PK `(tour, player_id)`
Canonical static/latest metadata from `<tour>_players.csv` (`atp_id`, `name_first`, `name_last`, `hand`, `birth_date`, `birth_year`, `ioc`, `country_history`, `height_cm`, `wikidata_id`). Constraints enforce lowercase non-empty `tour`, non-empty `atp_id` with partial unique index `uq_players_tour_atp_id` (`WHERE atp_id IS NOT NULL`), `birth_year BETWEEN 1800 AND 2100`, `birth_date`–`birth_year` agreement, and `height_cm BETWEEN 140 AND 230`. Indexed on `(tour, name_last)`.

### `tournaments` — PK `(tour, tourney_id)`
One row per tournament (`season`, `tourney_name`, `surface`, `tourney_level`, `indoor`, `draw_size`, `tourney_date`). `season` is derived from the leading 4 digits of `tourney_id` (not `tourney_date`, since e.g. `2025-9900` United Cup starts `2024-12-27`); `tourney_date` is the tournament start week; `indoor` is `'I'`, `'O'`, or `NULL`. Indexed on `(tour, tourney_date, tourney_id)`, `(tour, season)`, and `(tour, surface)`.

### `matches` — PK `match_uid`, `UNIQUE (tour, tourney_id, match_num)`
- **Keys & context:** `match_uid = '<tour>:<tourney_id>:<match_num>'`, `round`, `best_of > 0`, `score`, `completion_status`, `minutes > 0`, `has_stat_anomaly`.
- **Match-time snapshots:** `winner_id`/`loser_id` (`winner_id <> loser_id`), `*_seed`, `*_entry`, `*_age`, `*_rank`, `*_rank_points`.
- **Serve/BP stats (18 cols):** `w_ace`, `w_df`, `w_svpt`, `w_1st_in`, `w_1st_won`, `w_2nd_won`, `w_sv_gms`, `w_bp_saved`, `w_bp_faced` and matching `l_*` (`SMALLINT >= 0`, `NULL` when missing or walkover).
- **Indexes:** `(tour, winner_id)`, `(tour, loser_id)`, `(tour, completion_status)` (plus leading `(tour, tourney_id)` from the unique key).

### `match_elo` — PK `match_uid` (`FK → matches ON DELETE CASCADE`)
Stores 1:1 strictly separated pre-match (`*_before`) and post-match (`*_after`) overall and surface Elo ratings plus prior rated match counts (`winner_matches_before`, `loser_matches_before`, `winner_surface_matches_before`, `loser_surface_matches_before`), `surface`, and `elo_updated`. Constraints enforce all-`NULL` vs. all-non-`NULL` surface column consistency and `*_after = *_before` whenever `NOT elo_updated`. Indexed on `(tour, surface)`. See [modeling.md](modeling.md) for methodology.

---

## 3. Cleaning Rules & Idempotent Bulk Loading

All transformations in `src/tennis_analytics/cleaning.py` are pure DataFrame functions (covered by `tests/test_cleaning.py`):
1. Trim and collapse repeated whitespace on text columns; convert empty strings to `NULL`.
2. Split `dob` into `birth_date` (`DATE`, `NULL` for partial dates like `18890000`) and `birth_year` (`SMALLINT`).
3. Null out corrupt heights outside `140–230` cm.
4. Derive `season` from `tourney_id` and validate tournament metadata consistency across matches.
5. Classify `completion_status` case-insensitively into `walkover`, `abandoned`, `default`, `retired`, or `completed`.
6. Never store missing values as `0`: null `minutes <= 0` and null all 18 serve/BP stats for walkovers and rows where both `w_svpt == 0` and `l_svpt == 0` (preserving valid early retirements where only one player never served).
7. Flag serve/BP arithmetic inconsistencies via `has_stat_anomaly = TRUE` without dropping rows.

### Shared DB Helpers (`db.py`), Curated Ingestion & Atomic Tour Refresh
`src/tennis_analytics/db.py` centralizes `.env` config (`DatabaseConfig`), `get_connection()`, `apply_schema()`, `apply_views()`, `query_dataframe()`, canonical `ROUND_ORDER` / `round_order_sql_case()`, and `upsert_dataframe()`. Both CSV ingestion (`loader.py`) and Elo persistence (`elo.py`) stream native Python tuples via PostgreSQL `COPY` into `CREATE TEMP TABLE _stage_<table> ... ON COMMIT DROP` and run a set-based `INSERT ... ON CONFLICT DO UPDATE ... WHERE (...) IS DISTINCT FROM (...)` inside one atomic transaction (`0` rows modified on unchanged re-runs).

By default, `scripts/load_db.py` loads the curated dataset from `data/curated/<tour>/` (generated by `scripts/reconcile_data.py`, resolving 4-char `atp_id`s in match CSVs to canonical integer `player_id`s via `atp_players.csv`; `--raw-dir data/raw` remains supported for raw Sackmann/WTA ingestion). Passing `--replace-tour` atomically prunes stale matches (cascading to `match_elo`), orphaned tournaments, and collapsed duplicate players in one transaction — remaining strictly `0`-write, `0`-delete idempotent on re-runs.

```bash
python scripts/reconcile_data.py --export-conflicts  # build curated 2000-2026+ CSVs from untouched data/raw/
python scripts/load_db.py --replace-tour --dry-run   # preview curated load without DB writes
python scripts/load_db.py --replace-tour             # load curated ATP 2000-2026 atomically (idempotent)
python scripts/apply_views.py                        # apply idempotent SQL analytics views
```

For incremental season updates and TML safety checks, see [dataset_update_workflow.md](dataset_update_workflow.md).

---

## 4. SQL Analytics Views & Conventions (`sql/views.sql`)

All views are applied idempotently inside one transaction, include `tour`, and are verified by `tests/test_views.py`:

| View | Grain | ATP Rows (`2000–2026`) | Purpose |
| --- | --- | ---: | --- |
| `v_match_details` | 1 row per `match_uid` | `80,803` | Denormalized matches + tournaments (incl. `indoor`) + winner/loser metadata, `round_order`, and `is_upset` |
| `v_player_career_stats` | 1 row per `(tour, player_id, surface)` | `8,652` | Career (`surface = 'All'`) and per-surface W–L records, `atp_id`, `country_history`, individual titles, and weighted serve/return stats |
| `v_head_to_head` | 1 row per `(tour, player_a_id, player_b_id, surface)` | `101,626` | Canonical unordered rivalries (`player_a_id < player_b_id`), overall (`'All'`) and per surface |

### Canonical `round_order`
Chronological ordering across SQL views, Elo, and ML pipelines sorts deterministically by `(tourney_date, tourney_id, round_order, match_num)`:

| `round` | `ER` | `R128` | `R64` | `R32` | `R16` | `RR` | `QF` | `SF` | `BR` | `F` | Other |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `round_order` | `10` | `20` | `30` | `40` | `50` | `55` | `60` | `70` | `80` | `90` | `NULL` / `10000` |

### Official ATP Record, Title & Stat Rules
- **Walkovers:** Excluded from official W–L totals (`matches_played`, `wins`, `losses`, `win_pct`) in `v_player_career_stats` and `v_head_to_head`, while preserved in `v_match_details` and dedicated walkover count columns.
- **Individual singles titles (`titles`, `finals_reached`):** Counts non-abandoned `round = 'F'` matches where `tourney_level IS DISTINCT FROM 'D'`, the tournament edition has exactly one final match (excluding multi-rubber team finals like World Team Cup), and `LOWER(tourney_name)` is not `'united cup'`, `'atp cup'`, `'laver cup'`, `'nextgen finals'`, `'next gen finals'`, or `'next gen atp finals'` (retaining Olympic singles gold). Verified in `tests/test_views.py` (Federer `103` titles, Nadal `1,080–228` / `92` titles, Murray `739–262` / `46` titles, Nadal–Djokovic `29–31`, Federer–Nadal `16–24` + `1` W/O, Hyeon Chung `0` ATP titles).
- **Surface rollups (`GROUPING SETS`):** `surface = 'All'` plus per-surface splits (`Hard`, `Clay`, `Grass`, `Carpet`, and `Unknown` for `NULL` surfaces), always summing cleanly back to `'All'`.
- **Weighted serve & return rates:** All 11 metrics (`ace_rate`, `df_rate`, `first_serve_in_pct`, `first_serve_won_pct`, `second_serve_won_pct`, `service_pts_won_pct`, `bp_saved_pct`, `return_pts_won_pct`, `return_1st_won_pct`, `return_2nd_won_pct`, `bp_converted_pct`) are computed as weighted ratio-of-sums (`DOUBLE PRECISION` in `[0.0, 1.0]`), excluding walkovers and `has_stat_anomaly = TRUE`, with return metrics derived from opponent serve stats.

### EDA Highlights (`notebooks/01_eda_atp_overview.ipynb`)
- Hard accounts for ~55% of 2000–2026 ATP matches, Clay ~32%, Grass ~10%, and Carpet ~2.6% (phased out after 2008).
- Serve dominance peaks on Grass/Carpet and drops on Clay; elite players show large surface splits (e.g. Nadal `90.5%` Clay vs. `77.4%` Hard; Medvedev `73.4%` Hard vs. `56.2%` Clay), motivating surface-specific Elo.
- Best-of-5 Grand Slams exhibit markedly lower upset rates than Best-of-3 events, and upset rates decline smoothly with ranking gap.
