# Design Decisions

A living record of key scope, data, database, and modelling decisions made during development so the reasoning stays clear as the project evolves.

---

## 1. Version 1 Scope (ATP 2000–2026)

- **Decision:** Start with ATP main-tour singles matches for seasons **2000–2026** (2026 partial) plus `atp_players.csv`. Defer WTA, pre-2000 seasons, Challenger/qualifying matches, rankings history, and point-by-point files.
- **Why:**
  - ~79,300 matches across 27 seasons is more than enough data for SQL analytics, Elo ratings, ML models, and graph analysis.
  - Pre-1991 matches have no serve/break-point stats, pre-1990 have no rank points, and pre-August 1973 have no ATP rankings.
  - WTA has different `tourney_level` codes and a separate Elo player pool.
- **Reversibility:** `scripts/download_data.py` is parameterized by `--tour`, `--start-year`, and `--end-year`, and the database schema is designed defensively (below) so adding 1968–1999 or WTA later requires no breaking schema rewrite.

---

## 2. Local Data Layout

- **Decision:** Keep untouched source CSVs under `data/raw/<tour>/` (ignored by Git). Reserve `data/processed/` (if needed later) for derived local outputs.
- **Why:** Never mutating raw downloads makes every cleaning and loading step reproducible from scratch. Keeping raw CSVs out of Git respects the upstream CC BY-NC-SA 4.0 license and keeps the repository lightweight.

---

## 3. Defensive PostgreSQL Schema Design

Designed so expanding to older ATP seasons (back to 1968) or WTA later does not break existing tables or loaders:

1. **Include `tour` in primary keys:** Key tables by `(tour, player_id)`, `(tour, tourney_id)`, and a deterministic single-column `match_uid` (`<tour>:<tourney_id>:<match_num>`) enforced alongside `UNIQUE (tour, tourney_id, match_num)` on `matches`. This prevents ATP/WTA ID collisions while giving downstream Elo and ML feature tables a clean single-column foreign key to `matches`.
2. **Avoid rigid PostgreSQL `ENUM` types:** Store categorical codes (`surface`, `tourney_level`, `round`, `hand`, `entry`, `completion_status`) as `TEXT` rather than fixed `ENUM`s. New codes discovered in older eras or WTA (e.g. `Carpet`, `O`, `BR`, `ER`, `'A'` hand, WTA levels `P`/`PM`/`I`) will load without schema migrations.
3. **Keep non-essential columns nullable:** Allow `NULL` for `tournaments.surface`, `players.name_first`, `players.name_last`, `players.hand`, `players.birth_date`, `players.height_cm`, `matches.minutes`, match stats, rankings, seeds, entries, and ages.
4. **Use only truly universal `CHECK` constraints:** Prefer safe bounds (e.g. `best_of > 0`, `minutes > 0`, `winner_id <> loser_id`, non-negative counts where applicable) over modern-era assumptions (e.g. avoid hardcoding `best_of IN (3, 5)` since older eras had edge cases). Preserve rare upstream serve-math quirks (such as the 4 Roland Garros 2024–2025 matches) and flag them with `matches.has_stat_anomaly BOOLEAN DEFAULT FALSE` instead of rejecting rows.
5. **Store missing values as `NULL`, never `0`:**
   - Null out all 18 serve/BP stats for walkovers (`W/O`, `Walkover`) and rows where both `w_svpt == 0` and `l_svpt == 0`.
   - Convert `minutes == 0` to `NULL`.
   - Convert corrupt player heights (outside 140–230 cm) to `NULL`.
6. **Handle dates carefully:**
   - Derive `season` from the leading 4-digit year of `tourney_id` (not `tourney_date`, because e.g. 2025 United Cup starts on `2024-12-27`).
   - Treat `tourney_date` as the tournament start week, not the exact match day.
   - Parse valid `YYYYMMDD` player DOBs into `birth_date DATE` (`NULL` for partial dates like `18890000`) and retain `birth_year SMALLINT`.
7. **Canonical `players` table + match-time snapshots:** Use `atp_players.csv` as the single source of truth for static/latest player metadata (`players`), while keeping time-dependent match snapshots (`age`, `rank`, `rank_points`, `seed`, `entry`) on `matches`.
8. **Idempotent bulk loading & package separation:** Keep schema DDL in `sql/schema.sql`, pure cleaning transformations in `src/tennis_analytics/cleaning.py` (covered by `tests/test_cleaning.py`), database connection helpers in `src/tennis_analytics/db.py`, and bulk loading in `src/tennis_analytics/loader.py` invoked by `scripts/load_db.py`. The loader streams rows via PostgreSQL `COPY` into temporary staging tables (`ON COMMIT DROP`) and runs set-based `INSERT ... ON CONFLICT DO UPDATE ... WHERE (...) IS DISTINCT FROM (...)` inside a single atomic transaction so re-runs create zero duplicates and skip unchanged writes. See `docs/database_schema.md` for full table and pipeline details.

---

## 4. SQL Analytics Views & Conventions

Established in `sql/views.sql` (applied via `scripts/apply_views.py`, verified by `tests/test_views.py`, and documented in `docs/sql_analytics.md`):

- **Deterministic round ordering (`round_order`):** Map `ER (10) < R128 (20) < R64 (30) < R32 (40) < R16 (50) < RR (55) < QF (60) < SF (70) < BR (80) < F (90)` (`NULL` for unknown codes) so chronological sorting by `(tourney_date, tourney_id, round_order, match_num)` handles 2007 ATP RR-experiment early rounds, round-robin group stages before knockouts, and Olympic/NextGen bronze-medal matches consistently.
- **Official ATP walkover & title rules:** Exclude `completion_status = 'walkover'` from official W–L records in `v_player_career_stats` and `v_head_to_head` (while keeping walkovers in `v_match_details` and dedicated walkover columns). Count individual singles titles only on non-abandoned single-final individual events (excluding Davis Cup, multi-rubber team finals like Düsseldorf World Team Cup and ATP Cup, United Cup, Laver Cup, and NextGen Finals).
- **Single-view surface rollups (`GROUPING SETS`):** Expose both career/rivalry totals (`surface = 'All'`) and per-surface splits (`Hard`, `Clay`, `Grass`, `Carpet`, `Unknown`) inside `v_player_career_stats` and `v_head_to_head` rather than duplicating separate overall vs. surface views.
- **Weighted serve/return ratios:** Compute serve and return rates as ratio-of-sums cast to `DOUBLE PRECISION` (excluding walkovers and `has_stat_anomaly = TRUE`) so downstream pandas/Python code gets native floats guaranteed to stay within `[0.0, 1.0]`.

---

## 5. Modelling Guardrails (Planned)

Documented up front so feature engineering and tables stay aligned with them:

- **Zero target leakage:** A match's `score`, `minutes`, serve/BP stats, or winner/loser column orientation must never be used as features to predict that match — only information strictly prior to the match.
- **Symmetric player assignment:** Randomly assign `p1` and `p2` with a fixed seed; target is `p1_win`.
- **Chronological Elo updates:** Order by `tourney_date`, `tourney_id`, and tournament `round` (handling round-robin `RR` carefully). Exclude walkovers from Elo updates; explicitly decide and document how retirements (`RET`) and defaults (`DEF`) are treated.
- **Fatigue / recency features:** Since exact match dates are unavailable, approximate rest/load via days since previous tournament and matches already played in the current tournament.
- **Time-based evaluation:** Split chronologically into train, validation, and test sets; evaluate baselines (higher rank, Elo, surface Elo, logistic regression, LightGBM) using **log loss** and **Brier score**.
