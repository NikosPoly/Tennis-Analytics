# Data Validation Findings

Notes from validating the raw ATP CSV files before designing the PostgreSQL schema and cleaning pipeline.

**Scripts:**
- `scripts/validation/validate_matches.py`
- `scripts/validation/validate_players.py`

---

## Full v1 check: ATP 2000–2026 (`atp_matches_2000.csv`–`2026.csv` + `atp_players.csv`)

### 1. Matches (27 files — 79,299 rows, 49 columns)

- **Primary key candidate `(tourney_id, match_num)`:** 0 nulls, 0 duplicates across all 27 seasons. Safe as a composite match key (alongside `tour` for future WTA support).
- **Tournament consistency:** All 3,757 distinct `tourney_id` values have a single consistent `tourney_name`, `surface`, `tourney_level`, `draw_size`, and `tourney_date`. Normalizing tournament attributes into a `tournaments` table holds cleanly across all 27 years.
- **Categorical values:**
  - `surface`: `Hard` (43,461), `Clay` (25,746), `Grass` (8,000), `Carpet` (2,039), **`NaN` (53)**
  - `tourney_level`: `A` (42,858), `M` (15,208), `G` (13,335), `D` (7,367), `F` (467), **`O` (64 — Olympics)**
  - `round`: `R32` (24,708), `R16` (13,432), `R64` (11,973), `R128` (8,672), `RR` (8,505), `QF` (6,755), `SF` (3,458), `F` (1,755), **`ER` (32)**, **`BR` (9 — Olympic bronze medal)**
  - `best_of`: `3` (61,696), `5` (17,603); 0 nulls
- **Missing values:** 16/49 columns are 100% populated; 33 have nulls:
  - `winner_entry` (87.1%), `loser_entry` (79.3%), `loser_seed` (76.9%), `winner_seed` (58.4%)
  - `minutes` (11.0%, 8,711 rows)
  - All 18 serve/break-point stat columns: 7,037 rows each (8.9%), mostly Davis Cup (`D`: 6,021 rows) plus walkovers and older missing-stat matches. **2 rows** have partially missing stats.
  - `loser_ht` (3.9%), `winner_ht` (1.9%), `loser_rank`/`loser_rank_points` (2.0%), `winner_rank`/`winner_rank_points` (0.8%), `surface` (0.1% / 53), `loser_age` (14), `winner_age` (12), `loser_hand` (4).
- **Impossible / suspicious statistics:**
  - 0 self-matches (`winner_id == loser_id`), 0 negative values.
  - **29 rows with `w_svpt == 0` or `l_svpt == 0`:** includes 20 walkovers stored as `0` instead of blank.
  - **59 rows with `minutes == 0`** (missing durations stored as `0`), and **3 rows with `minutes > 400`** (long Grand Slam matches such as Isner–Mahut, worth verifying for outliers).
  - **4 matches violating `2ndWon + df <= svpt - 1stIn`** (all 4 at Roland Garros in 2024–2025: 4 winner violations, 3 loser violations — upstream Slam stat-feed quirk).
- **Special score outcomes (2,818 / 79,299 matches):**
  - Retirements: `RET` (2,364)
  - Walkovers: `W/O` (417: 397 with `NaN` stats, 20 with `0` stats) and **`Walkover` (6)**
  - Defaults: `DEF` (14), `Def` (4), `Default` (2)
  - Abandoned / unfinished: `Played and abandoned` (7), `Played and unfinished` (2), `ABD` (2)

---

### 2. Players (`atp_players.csv` — 66,912 rows, 8 columns)

- **Primary key candidate `player_id`:** 0 nulls, 0 duplicates.
- **Missing values:** `height` (93.8%), `wikidata_id` (92.7%), `dob` (27.9%), `name_first` (1.4% / 921), `ioc` (1.0% / 671), `name_last` (0.1% / 48), `hand` (0.0% / 16).
- **`hand` values:** `'U'` (48,620), `'R'` (16,678), `'L'` (1,585), `NaN` (16), and **`'A'` (13, ambidextrous)**.
- **`dob` format:** 48,273 non-null values, of which **102 are invalid `YYYYMMDD` dates** (partial year-only dates like `18890000`, `18960000`, `19010000`).
- **`height` sanity:** 4,161 non-null values (`min=3`, `max=211`, 0 `<= 0`). **8 values fall outside 140–230 cm** (`3`, `13`, `15`, `71`, `132`) and are clearly corrupt/wrong-unit entries.

---

### 3. Cross-check: Matches vs Players (2000–2026)

- **Foreign key integrity:** All **2,793 distinct players** appearing in 2000–2026 matches exist in `atp_players.csv` (0 missing IDs).
- **Intra-match changes over 27 years:**
  - `name` (1 player): punctuation update (`Edouard Roger Vasselin` vs `Edouard Roger-Vasselin`).
  - `hand` (11 players): updated from `'U'` to `'R'`/`'A'`.
  - `height` (51 players): minor official height revisions (typically 1–3 cm).
  - `ioc` (1 player): nationality switch (`GER` ↔ `JAM`).
- **Agreement with `atp_players.csv`:** `only in matches: 0` for all four attributes — `atp_players.csv` is strictly at least as complete as the match snapshots and holds the cleaner/latest values (`name`: 5 mismatches from whitespace/hyphen; `hand`: 12 `'U'` vs `'R'`/`'A'`; `height`: 57 minor revisions + 4 present only in `atp_players.csv`; `ioc`: 3 nationality/code changes including `AHO → NED`).

---

## Cleaning & Schema Decisions Driven by These Findings

1. **Use `atp_players.csv` as the canonical source for `players`:** Keep static/latest player attributes (`name_first`, `name_last`, `hand`, `birth_date`/`birth_year`, `ioc`, `height_cm`, `wikidata_id`) in `players`, and keep match-time snapshots (`age`, `rank`, `rank_points`, `seed`, `entry`) in `matches`.
2. **Use `TEXT` rather than rigid SQL `ENUM`s** for `surface`, `tourney_level`, `round`, `hand`, and `entry`, so future expansion (pre-2000 ATP or WTA) never breaks on new codes.
3. **Allow `NULL` for `tournaments.surface`**, `players.name_first`, `players.name_last`, `players.hand`, `matches.minutes`, and all 18 match stats.
4. **Never store missing values as `0`:**
   - Set all 18 match stat columns to `NULL` for walkovers (`W/O` or `Walkover`) and any row where `w_svpt == 0` and `l_svpt == 0`.
   - Set `minutes = NULL` when `minutes == 0`.
5. **Handle partial `dob` values cleanly:** Parse valid `YYYYMMDD` dates into `birth_date DATE` (`NULL` when month/day is `00`) and store `birth_year SMALLINT` so historical birth years are preserved.
6. **Filter corrupt heights:** Set heights outside 140–230 cm to `NULL` during cleaning.
7. **Normalize whitespace** (`.strip()` and collapse repeated spaces) on text columns.
8. **Derive a normalized match outcome (`completion_status`)** from `score` using case-insensitive patterns: `walkover` (`W/O`, `Walkover`), `retired` (`RET`), `default` (`DEF`, `Def`, `Default`), `abandoned` (`ABD`, `Played and abandoned`, `Played and unfinished`), or `completed`.
9. **Do not reject matches on rare upstream serve-math quirks** (4/79,299 matches at Roland Garros 2024–2025); log warnings during loading or flag with a boolean column.
