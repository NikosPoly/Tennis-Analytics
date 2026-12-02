# Data Validation Findings

Notes from validating the raw ATP CSV files before designing the PostgreSQL schema and cleaning pipeline.

**Scripts:**
- `scripts/validation/validate_matches.py`
- `scripts/validation/validate_players.py`

---

## Baseline check: `atp_matches_2025.csv` + `atp_players.csv`

### 1. Matches (`atp_matches_2025.csv` — 2,944 rows, 49 columns)

- **Primary key candidate `(tourney_id, match_num)`:** 0 nulls, 0 duplicates. Safe as a composite match key (alongside `tour` for future WTA support).
- **Tournament consistency:** All 141 distinct `tourney_id` values have a single consistent `tourney_name`, `surface`, `tourney_level`, `draw_size`, and `tourney_date`. Normalizing these into a `tournaments` table is clean for 2025.
- **Categorical values (0 nulls in all four):**
  - `surface`: `Hard` (1,827), `Clay` (820), `Grass` (297) *(expect `Carpet` in pre-2009 seasons)*
  - `tourney_level`: `A` (1,379), `M` (775), `G` (508), `D` (252), `F` (30)
  - `round`: `R32` (832), `R128` (480), `R16` (472), `R64` (432), `RR` (303), `QF` (239), `SF` (124), `F` (62)
  - `best_of`: `3` (2,427), `5` (517)
- **Missing values:** 18/49 columns are 100% populated; 31 have nulls:
  - `winner_entry` (83.7%), `loser_entry` (76.1%), `loser_seed` (75.2%), `winner_seed` (58.3%)
  - `minutes` (13.5%, 398 rows)
  - All 18 serve/break-point stat columns: 259 rows each (8.8%), strictly all-or-nothing (0 partially missing rows). Includes all 252 Davis Cup (`D`) matches plus 7 special-score matches.
  - `loser_ht` (3.2%), `winner_ht` (1.9%), `loser_rank`/`loser_rank_points` (1.9%), `winner_rank`/`winner_rank_points` (0.4%), `loser_age` (0.2%), `winner_age` (0.1%).
- **Impossible / suspicious statistics:**
  - 0 self-matches (`winner_id == loser_id`), 0 negative values, 0 `minutes == 0` or `> 400`.
  - **15 rows with `w_svpt == 0` / `l_svpt == 0`:** all 15 are walkovers (`W/O`) stored as `0` instead of blank.
  - **1 serve-math violation (`2ndWon + df > svpt - 1stIn`):** Roland Garros (`2025-520`), *Alexander Bublik d. Henrique Rocha* (`7-5 6-1 6-2`), off by 2 for both players (upstream Slam feed quirk).
- **Special score outcomes (132 / 2,944 matches):**
  - `RET`: 109
  - `W/O`: 22 (7 with `NaN` stats, 15 with `0` stats, 0 with `> 0` stats)
  - `ABD`: 1 (Davis Cup `2025-M-DC-2025-WG2-M-ESA-ROU-01`, `6-4 3-0 ABD`)

---

### 2. Players (`atp_players.csv` — 66,912 rows, 8 columns)

- **Primary key candidate `player_id`:** 0 nulls, 0 duplicates.
- **Missing values:** `height` (93.8%), `wikidata_id` (92.7%), `dob` (27.9%), `name_first` (1.4% / 921), `ioc` (1.0% / 671), `name_last` (0.1% / 48), `hand` (0.0% / 16).
- **`hand` values:** `'U'` (48,620), `'R'` (16,678), `'L'` (1,585), `NaN` (16), and **`'A'` (13, ambidextrous)**.
- **`dob` format:** 48,273 non-null values, of which **102 are invalid `YYYYMMDD` dates** (partial year-only dates like `18890000`, `18960000`, `19010000`).
- **`height` sanity:** 4,161 non-null values (`min=3`, `max=211`, 0 `<= 0`). **8 values fall outside 140–230 cm** (`3`, `13`, `15`, `71`, `132`) and are clearly corrupt/wrong-unit entries.

---

### 3. Cross-check: Matches vs Players (2025)

- **Foreign key integrity:** All 457 distinct players in `atp_matches_2025.csv` exist in `atp_players.csv` (0 missing IDs).
- **Intra-match consistency:** 0 players have conflicting `name`, `hand`, `height`, or `ioc` across 2025 matches.
- **Agreement with `atp_players.csv`:**
  - `hand`, `height`, `ioc`: 0 mismatches and 0 one-sided nulls.
  - `name`: 2 mismatches, both pure whitespace differences (trailing/double spaces in the match file).

---

## Cleaning & Schema Decisions Driven by These Findings

1. **Null out walkover stats:** Whenever a match is a walkover (`W/O`) or has `w_svpt == 0` and `l_svpt == 0`, store all 18 match stats as `NULL`, never `0`.
2. **Allow `'A'` and `NULL` in `players.hand`:** Do not restrict `hand` to only `('R', 'L', 'U')`.
3. **Handle partial `dob` values cleanly:** Parse valid `YYYYMMDD` dates into `birth_date DATE` (`NULL` when month/day is `00`) and optionally keep `birth_year SMALLINT` so historical birth years are not lost.
4. **Filter corrupt heights:** Set player heights outside a realistic range (e.g. `< 140` or `> 230` cm) to `NULL`.
5. **Allow `NULL` for `name_first` and `name_last`** in `players`, and normalize whitespace (`.strip()` and collapse repeated spaces) on text columns.
6. **Do not crash ingestion on rare upstream serve-math quirks:** Log or flag serve-stat rule violations rather than rejecting the whole match row (revisit after checking 2000–2026).
7. **Derive a match completion status** (`completed`, `retired`, `walkover`, `abandoned`, `default`, etc.) from `score` to make Elo filtering and analysis clean.

---

## Next Validation Pass

- [ ] Download `atp_matches_2000.csv` through `atp_matches_2026.csv` and re-run both validation scripts across all 27 seasons to update this document before finalizing `CREATE TABLE` SQL.
