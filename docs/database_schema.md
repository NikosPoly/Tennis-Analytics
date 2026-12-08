# Database Schema & Loading Architecture

Reference documentation for the PostgreSQL schema (`sql/schema.sql`), data cleaning pipeline (`src/tennis_analytics/cleaning.py`), idempotent bulk loader (`src/tennis_analytics/loader.py`, `scripts/load_db.py`), and chronological Elo table (`src/tennis_analytics/elo.py`, `scripts/compute_elo.py`).

---

## 1. Overview & Entity Relationships

The database normalizes Jeff Sackmann's raw match and player CSVs into three core multi-tour tables plus a 1:1 derived `match_elo` table:

```
players (tour, player_id)  ◄── winner_id ──┐
                           ◄── loser_id  ──┼── matches (match_uid) ◄── 1:1 ── match_elo (match_uid)
tournaments (tour, tourney_id) ◄───────────┘
```

- **Multi-tour keys:** Every natural key includes lowercase `tour` (e.g. `'atp'`, future `'wta'`) so numeric player IDs and tournament IDs from different tours never collide.
- **No rigid SQL `ENUM`s:** Categorical columns (`surface`, `tourney_level`, `round`, `hand`, `entry`, `completion_status`) use `TEXT` so older seasons (1968–1999) or WTA codes load without schema migrations.
- **v1 loaded row counts (ATP 2000–2026):**
  - `players`: **66,912** rows
  - `tournaments`: **3,757** rows
  - `matches`: **79,299** rows (`76,481` completed, `2,364` retired, `423` walkover, `20` default, `11` abandoned; `4` flagged with `has_stat_anomaly = TRUE`)
  - `match_elo`: **79,299** rows (`78,845` rated with `elo_updated = TRUE`, `454` skipped with `elo_updated = FALSE`, `53` with `surface IS NULL`)

---

## 2. Table Definitions

### `players`

Canonical static/latest player metadata sourced from `<tour>_players.csv`. Time-dependent player attributes (`age`, `rank`, `rank_points`, `seed`, `entry`) are stored on `matches` instead.

| Column | Type | Nullable | Notes |
| --- | --- | --- | --- |
| `tour` | `TEXT` | No | Lowercase tour code (`'atp'`, etc.) |
| `player_id` | `INTEGER` | No | Sackmann numeric player ID |
| `name_first` | `TEXT` | Yes | Trimmed first name |
| `name_last` | `TEXT` | Yes | Trimmed last name |
| `hand` | `TEXT` | Yes | `'R'`, `'L'`, `'U'`, `'A'` (ambidextrous), or `NULL` |
| `birth_date` | `DATE` | Yes | Full `YYYYMMDD` date; `NULL` for partial dates (e.g. `18890000`) |
| `birth_year` | `SMALLINT` | Yes | Preserves year even when `birth_date` is `NULL` (`1800..2100`) |
| `ioc` | `TEXT` | Yes | IOC 3-letter country code |
| `height_cm` | `SMALLINT` | Yes | Validated to `140..230` cm; corrupt values stored as `NULL` |
| `wikidata_id` | `TEXT` | Yes | Wikidata entity ID (e.g. `'Q54544'`) |

- **Primary key:** `(tour, player_id)`
- **Constraints:** lowercase non-empty `tour`, `birth_year BETWEEN 1800 AND 2100`, `birth_date IS NULL OR birth_year = EXTRACT(YEAR FROM birth_date)::SMALLINT`, `height_cm BETWEEN 140 AND 230`.
- **Indexes:** `idx_players_tour_name_last (tour, name_last)`.

---

### `tournaments`

One row per `(tour, tourney_id)`, extracted and deduplicated from the match CSVs after verifying attribute consistency across all matches in each tournament.

| Column | Type | Nullable | Notes |
| --- | --- | --- | --- |
| `tour` | `TEXT` | No | Lowercase tour code |
| `tourney_id` | `TEXT` | No | Sackmann tournament ID (e.g. `'2025-9900'`) |
| `season` | `SMALLINT` | No | Leading 4 digits of `tourney_id` (not `tourney_date`) |
| `tourney_name` | `TEXT` | No | Trimmed tournament name |
| `surface` | `TEXT` | Yes | `'Hard'`, `'Clay'`, `'Grass'`, `'Carpet'`, or `NULL` |
| `tourney_level` | `TEXT` | Yes | `'G'`, `'M'`, `'A'`, `'D'`, `'F'`, `'O'`, etc. |
| `draw_size` | `SMALLINT` | Yes | Positive draw size (`> 0`) |
| `tourney_date` | `DATE` | No | Tournament start week (not exact match day) |

- **Primary key:** `(tour, tourney_id)`
- **Constraints:** lowercase non-empty `tour`, non-empty `tourney_id` and `tourney_name`, `season BETWEEN 1850 AND 2100`, `draw_size > 0`.
- **Indexes:**
  - `idx_tournaments_tour_date (tour, tourney_date, tourney_id)` — chronological Elo/split ordering
  - `idx_tournaments_tour_season (tour, season)` — seasonal analytics
  - `idx_tournaments_tour_surface (tour, surface)` — surface filtering

---

### `matches`

One row per match with match-time player snapshots, normalized completion status, and serve/break-point statistics.

| Column group | Columns | Notes |
| --- | --- | --- |
| Keys | `match_uid` (`TEXT` PK), `tour`, `tourney_id`, `match_num` (`INTEGER`) | `match_uid = '<tour>:<tourney_id>:<match_num>'`; also enforces `UNIQUE (tour, tourney_id, match_num)` |
| Match context | `round` (`TEXT`), `best_of` (`SMALLINT > 0`), `score` (`TEXT`), `completion_status` (`TEXT NOT NULL`), `minutes` (`SMALLINT > 0`), `has_stat_anomaly` (`BOOLEAN NOT NULL DEFAULT FALSE`) | `completion_status` is `'completed'`, `'retired'`, `'walkover'`, `'default'`, or `'abandoned'` |
| Winner snapshot | `winner_id` (`INTEGER NOT NULL`), `winner_seed`, `winner_entry`, `winner_age` (`DOUBLE PRECISION > 0`), `winner_rank`, `winner_rank_points` | Match-time values only; static metadata lives in `players` |
| Loser snapshot | `loser_id` (`INTEGER NOT NULL`), `loser_seed`, `loser_entry`, `loser_age` (`DOUBLE PRECISION > 0`), `loser_rank`, `loser_rank_points` | Same structure as winner snapshot |
| Serve / BP stats (18 cols) | `w_ace`, `w_df`, `w_svpt`, `w_1st_in`, `w_1st_won`, `w_2nd_won`, `w_sv_gms`, `w_bp_saved`, `w_bp_faced` (and matching `l_*` columns) | Lowercase `snake_case` `SMALLINT >= 0`; `NULL` when missing or walkover |

- **Primary key:** `match_uid`
- **Unique constraint:** `uq_matches_natural_key (tour, tourney_id, match_num)` (its leading `(tour, tourney_id)` columns also serve tournament joins)
- **Foreign keys:**
  - `(tour, tourney_id)` → `tournaments (tour, tourney_id)`
  - `(tour, winner_id)` → `players (tour, player_id)`
  - `(tour, loser_id)` → `players (tour, player_id)`
- **Universal checks:** `match_uid` format matches `(tour, tourney_id, match_num)`, `winner_id <> loser_id`, `match_num >= 0`, `best_of > 0`, `minutes > 0`, positive seeds/ages/ranks, non-negative rank points and stat counts.
- **Indexes:**
  - `idx_matches_tour_winner (tour, winner_id)`
  - `idx_matches_tour_loser (tour, loser_id)`
  - `idx_matches_tour_completion_status (tour, completion_status)`

---

### `match_elo`

One row per match (1:1 with `matches`) storing strictly pre-match (`*_before`) and post-match (`*_after`) overall and surface Elo ratings plus prior rated match counts. Downstream ML pipelines read only `*_before` columns to guarantee zero target leakage. See [elo_ratings.md](elo_ratings.md) for methodology and benchmarks.

| Column group | Columns | Notes |
| --- | --- | --- |
| Keys & flags | `match_uid` (`TEXT` PK), `tour` (`TEXT NOT NULL`), `surface` (`TEXT`), `elo_updated` (`BOOLEAN NOT NULL`) | FK `match_uid` → `matches(match_uid) ON DELETE CASCADE`; `surface` is `NULL` iff `tournaments.surface` is `NULL` |
| Overall Elo | `winner_elo_before`, `winner_elo_after`, `loser_elo_before`, `loser_elo_after` (`DOUBLE PRECISION NOT NULL`), `winner_matches_before`, `loser_matches_before` (`INTEGER NOT NULL`) | Initial rating `1500.0`; non-negative prior match counts |
| Surface Elo | `winner_surface_elo_before`, `winner_surface_elo_after`, `loser_surface_elo_before`, `loser_surface_elo_after` (`DOUBLE PRECISION`), `winner_surface_matches_before`, `loser_surface_matches_before` (`INTEGER`) | All 6 columns are `NULL` iff `surface IS NULL` |

- **Primary key:** `match_uid`
- **Constraints:** `tour` format & `match_uid` prefix match, non-negative match counts, all-null vs. all-non-null surface column consistency, and `*_after = *_before` whenever `NOT elo_updated`.
- **Indexes:** `idx_match_elo_tour_surface (tour, surface)`.

---

## 3. Data Cleaning Rules (`cleaning.py`)

All transformations are pure DataFrame functions (`DataFrame` in → `DataFrame` out, no DB side effects), verified by `tests/test_cleaning.py`:

1. **Text normalization:** Strip leading/trailing spaces, collapse repeated internal whitespace, and turn empty strings into `NULL`.
2. **Player DOB splitting:** Parse valid `YYYYMMDD` strings into `birth_date` + `birth_year`; keep `birth_year` and set `birth_date = NULL` for partial historical dates (e.g. `18890000`).
3. **Corrupt height filtering:** Set heights outside `140–230` cm to `NULL`.
4. **Season derivation:** Extract `season` from the leading 4 digits of `tourney_id` (so e.g. `2025-9900` United Cup starting `2024-12-27` belongs to season `2025`).
5. **Tournament consistency validation:** Fail loudly if two matches with the same `tourney_id` disagree on `tourney_name`, `surface`, `tourney_level`, `draw_size`, or `tourney_date`.
6. **Completion status classification:** Case-insensitive score parsing into `walkover` (`W/O`, `Walkover`), `abandoned` (`ABD`, `abandoned`, `unfinished`), `default` (`DEF`, `Default`), `retired` (`RET`, `Retired`), or `completed`.
7. **Missing values stored as `NULL`, never `0`:**
   - Convert `minutes <= 0` to `NULL`.
   - Null all 18 serve/BP stat columns for walkovers and any row where both `w_svpt == 0` and `l_svpt == 0` (preserving valid early retirements where only one player never served).
8. **Stat anomaly flagging:** Flag rows failing serve/BP arithmetic checks (e.g. `2nd_won + df > svpt - 1st_in` on 4 Roland Garros 2024–2025 matches) via `has_stat_anomaly = TRUE` and log a warning rather than dropping matches.

---

## 4. Package & Bulk Loading Architecture

```
scripts/load_db.py          (CLI flags, summary printing)
        │
        ├──► tennis_analytics.db        (.env config, psycopg connection, apply_schema, COPY upsert_dataframe)
        └──► tennis_analytics.loader    (CSV discovery, atomic multi-table load)
                    │
                    └──► tennis_analytics.cleaning  (pure DataFrame cleaners)

scripts/compute_elo.py      (CLI flags, peak Elo check & time-split baseline table)
        │
        └──► tennis_analytics.elo       (pure chronological Elo engine + DB fetch/upsert via db.upsert_dataframe)
```

### How Idempotent Bulk Upserts Work
For each table (`players` → `tournaments` → `matches`, in foreign-key order) inside a single PostgreSQL transaction:

1. Apply `sql/schema.sql` idempotently (`CREATE TABLE/INDEX IF NOT EXISTS`) unless `--skip-schema` is passed.
2. Create an unindexed temporary staging table (`CREATE TEMP TABLE _stage_<table> (LIKE <table> INCLUDING DEFAULTS) ON COMMIT DROP`).
3. Stream cleaned Python-typed rows (with `None` for all `pd.NA`/`NaN` values) into the staging table using PostgreSQL `COPY ... FROM STDIN`.
4. Execute a single set-based upsert:
   ```sql
   INSERT INTO <table> (...)
   SELECT ... FROM _stage_<table>
   ON CONFLICT (<key>) DO UPDATE
   SET ...
   WHERE (<table>.<non_key_cols>) IS DISTINCT FROM (EXCLUDED.<non_key_cols>);
   ```
5. Commit atomically (temp staging tables drop automatically on commit; any FK/CHECK failure rolls back the entire run).

Using `IS DISTINCT FROM` skips rewriting unchanged rows on re-runs, keeping MVCC overhead minimal and making idempotency immediately visible (`0 inserted/updated` on an unchanged second run).

### Running the Loader

```bash
# Clean and validate without writing to PostgreSQL
python scripts/load_db.py --dry-run

# Full idempotent load of all downloaded ATP seasons
python scripts/load_db.py

# Load a specific season range or future tour
python scripts/load_db.py --tour atp --start-year 2024 --end-year 2026
```
