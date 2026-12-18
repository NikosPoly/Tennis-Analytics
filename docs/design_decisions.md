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
8. **Idempotent bulk loading & package separation:** Keep schema DDL in `sql/schema.sql`, pure cleaning transformations in `src/tennis_analytics/cleaning.py` (covered by `tests/test_cleaning.py`), database connection helpers in `src/tennis_analytics/db.py`, and bulk loading in `src/tennis_analytics/loader.py` invoked by `scripts/load_db.py`. The loader streams rows via PostgreSQL `COPY` into temporary staging tables (`ON COMMIT DROP`) and runs set-based `INSERT ... ON CONFLICT DO UPDATE ... WHERE (...) IS DISTINCT FROM (...)` inside a single atomic transaction so re-runs create zero duplicates and skip unchanged writes. See [data_and_database.md](data_and_database.md) for full table and pipeline details.

---

## 4. SQL Analytics Views & Conventions

Established in `sql/views.sql` (applied via `scripts/apply_views.py`, verified by `tests/test_views.py`, and documented in [data_and_database.md](data_and_database.md)):

- **Deterministic round ordering (`round_order`):** Map `ER (10) < R128 (20) < R64 (30) < R32 (40) < R16 (50) < RR (55) < QF (60) < SF (70) < BR (80) < F (90)` (`NULL` for unknown codes) so chronological sorting by `(tourney_date, tourney_id, round_order, match_num)` handles 2007 ATP RR-experiment early rounds, round-robin group stages before knockouts, and Olympic/NextGen bronze-medal matches consistently.
- **Official ATP walkover & title rules:** Exclude `completion_status = 'walkover'` from official W–L records in `v_player_career_stats` and `v_head_to_head` (while keeping walkovers in `v_match_details` and dedicated walkover columns). Count individual singles titles only on non-abandoned single-final individual events (excluding Davis Cup, multi-rubber team finals like Düsseldorf World Team Cup and ATP Cup, United Cup, Laver Cup, and NextGen Finals).
- **Single-view surface rollups (`GROUPING SETS`):** Expose both career/rivalry totals (`surface = 'All'`) and per-surface splits (`Hard`, `Clay`, `Grass`, `Carpet`, `Unknown`) inside `v_player_career_stats` and `v_head_to_head` rather than duplicating separate overall vs. surface views.
- **Weighted serve/return ratios:** Compute serve and return rates as ratio-of-sums cast to `DOUBLE PRECISION` (excluding walkovers and `has_stat_anomaly = TRUE`) so downstream pandas/Python code gets native floats guaranteed to stay within `[0.0, 1.0]`.

---

## 5. Chronological Elo & Surface Elo Ratings

Established in `src/tennis_analytics/elo.py` (`match_elo` table in `sql/schema.sql`, populated via `scripts/compute_elo.py`, verified in `tests/test_elo.py`, evaluated in `notebooks/02_elo_ratings_evaluation.ipynb`, and documented in [modeling.md](modeling.md)):

- **Shared `COPY` upsert primitive:** Moved generic `upsert_dataframe()` into `src/tennis_analytics/db.py` (re-exported in `loader.py`) so both CSV loading and `match_elo` persistence share one tested idempotent staging-table bulk upsert path.
- **FiveThirtyEight / Tennis Abstract dynamic K-factor:** Initial rating `1500.0` overall and per surface, experience-decayed $K(n) = 250 / (n + 5)^{0.4}$, and a `1.1x` Grand Slam multiplier (`tourney_level = 'G'`).
- **Explicit completion-status policy:** Update ratings on `completed` and `retired` matches (`elo_updated = TRUE`), and skip `walkover`, `abandoned`, and `default` (`elo_updated = FALSE`, `*_after = *_before`, unchanged match counts) while retaining a 1:1 row in `match_elo` for every match.
- **Isolated surface pools & `NULL` surface handling:** Maintain independent per-surface Elo for each non-null surface; keep all 6 surface Elo/count columns `NULL` on the 53 Davis Cup matches with `surface IS NULL`. Pair overall + surface ratings with a 50/50 blended baseline (`blended_elo_50`), which outperforms both pure overall Elo and pure surface Elo across every time split (`2002–2021`, `2022–2023`, `2024–2026`).
- **Un-tuned canonical persistence + layoff feature signal:** Persist `match_elo` using `inactivity_decay_factor = 0.0` (canonical baseline without tuned decay baked into DB storage), while documenting the validation finding (`2022–2023`) that layoff duration beyond 180 days improves log loss and should be engineered explicitly in Milestone 4.

---

## 6. Leakage-Free ML Match Prediction

Established in `src/tennis_analytics/prediction/` (`state.py`, `features.py`, `modeling.py`, `inference.py`), trained via `scripts/train_model.py`, invoked via `scripts/predict_match.py`, verified in `tests/test_features.py`, `tests/test_modeling.py`, and `tests/test_inference.py`, evaluated in `notebooks/03_match_prediction_evaluation.ipynb`, and documented in [modeling.md](modeling.md):

- **Dedicated `prediction/` subpackage & zero train–serve skew:** Split ML responsibilities into `state.py` (chronological `PlayerStateTracker` & replay), `features.py` (pairwise feature math & symmetric dataset), `modeling.py` (benchmarks, tuning, calibration, artifact I/O), and `inference.py` (`load_inference_context` + `predict_match`). Both training and live inference call the same `compute_pair_features()` helper and `PlayerStateTracker`.
- **Structural zero target leakage:** `fetch_matches_for_features()` selects only `match_elo.*_before` columns (never `*_after` or `score`), emits every match's feature row strictly before updating rolling/H2H/fatigue state, and is guarded by future-perturbation invariance tests.
- **Deterministic symmetry & exact order invariance:** Assign `p1`/`p2` via a `blake2b` hash of `(seed, match_uid)` so `p1_win` stays ~50% balanced and slice-invariant. Enforce exact swap symmetry (`P(A, B) + P(B, A) == 1.0`) in both models: zero-intercept Logistic Regression with constant `0.0` imputation and `StandardScaler(with_mean=False)` on 34 antisymmetric features, and LightGBM trained on mirrored pairs with swap-symmetrized inference and TreeSHAP drivers on all 38 features.
- **Fatigue / layoff approximations:** Preserve each player's `days_since_prev_tourney` across rounds within the same `tourney_id` (since `tourney_date` is the tournament start week), paired with `>180`-day layoff indicators, in-tournament cumulative matches/minutes played, and 14-day recent match load.
- **Time-split discipline & artifact hygiene:** Compute chronological state from `2000`, fit on post-burn-in `2002–2021` (`58,911` matches), tune hyperparameters and select the final model (`lightgbm`) strictly on `2022–2023` validation (`5,863` matches), and score `2024–2026` held-out test (`7,412` matches) once (`0.6084` log loss vs. `0.6344` `blended_elo_50`). Keep `ml` dependencies optional (`pip install -e ".[dev,eda,ml]"`) and git-ignore generated local artifacts under `models/`.

---

## 7. Interactive Explorer & Matchup App

Established in `src/tennis_analytics/analytics.py`, `src/tennis_analytics/charts.py`, and `app/` (`streamlit_app.py`, `data.py`, `views/`), verified by `tests/test_analytics.py` and `tests/test_charts.py`, and documented in `docs/streamlit_app.md`:

- **Core logic in `src/`, thin UI in `app/`:** Keep all read-only SQL queries, formatting/domain helpers, and pure Plotly chart builders inside the installed `tennis_analytics` package so `pytest`, Streamlit, and notebooks import them cleanly without `sys.path` hacks, while `app/` stays strictly Streamlit UI code. Keep `streamlit` and `plotly` in an optional `app` extra (`pip install -e ".[dev,eda,ml,app]"`).
- **Avoid cross-view planner traps in directory queries:** Split `fetch_player_directory()` into a standalone `v_player_career_stats` (`surface = 'All'`) read plus a single-pass `CROSS JOIN LATERAL (VALUES ...)` Elo summary merged in pandas (`0.66s` vs. `>21s` when joining the `GROUPING SETS` view directly to `DISTINCT ON` CTEs), and use `UNION ALL` winner/loser queries for indexed per-player and H2H match lookups.
- **Short-lived cached DB connections & cached ML context:** Cache PostgreSQL query results via `@st.cache_data(ttl=300)` opening fresh `with get_connection()` contexts inside each cached call, and cache `TrainedModelArtifact` + `InferenceContext` via `@st.cache_resource` so live matchup predictions run in milliseconds.
- **Transparent domain guardrails in UI:** Flag inactive/retired players (`> 365` days since last tour match) consistently across all 3 views rather than labeling historical final Elo as current; two-way sync Tournament Level ↔ Match Format (`Grand Slam` ↔ `Best-of-5`, all other levels ↔ `Best-of-3`); filter valid surfaces per tournament level while retaining historical `Carpet` where it existed with an explicit what-if notice; and display Matchup Predictor headline KPIs symmetrically (`Player A – Player B`) alongside left-to-right chart legends.

---

## 8. Codebase Refactor & Packaging Hygiene (Milestone 6)

Established on `refactor/codebase-tidy` ahead of v2 feature work without changing runtime outputs or Streamlit UI behavior:

- **Single packaging source of truth:** Removed the leftover `requirements.txt`, synced `tennis_analytics.__version__` (`1.0.0`) with `pyproject.toml`, moved `numpy` into core `dependencies` (directly imported by `cleaning.py`), and ignored `.ipynb_checkpoints/`.
- **Shared DB & scoring primitives:** Centralized `query_dataframe()`, `ROUND_ORDER`, and `round_order_sql_case()` in `db.py`; converted `inference.py` latest-Elo queries from double-scan `UNION ALL` to single-scan `CROSS JOIN LATERAL (VALUES ...)`; and consolidated all probabilistic scoring and calibration functions into `src/tennis_analytics/metrics.py` (re-exported in `elo.py` and `prediction/modeling.py` for backwards compatibility).
- **Decoupled chronological state tracker:** Extracted `FeatureConfig`, `PlayerPreMatchSnapshot`, `PlayerStateTracker`, and `replay_player_state_tracker()` into `src/tennis_analytics/prediction/state.py` with a single `iter_parsed_match_states()` loop shared by training and inference (eliminating private `_` cross-module imports and preparing a clean seam for Milestone 8 historical date-cutoff replay while keeping existing `.joblib` artifacts loadable).
- **DRY UI components, shared test fixtures & consolidated docs:** Extracted shared Streamlit formatters and the two-player `⇄ Swap` selector into `app/components.py`; centralized PostgreSQL integration fixtures in `tests/conftest.py` (plus unit tests for `metrics.py`, `db.py`, and `loader.py`); and consolidated 8 overlapping Markdown docs under `docs/` into 5 layer-focused references (`roadmap.md`, `design_decisions.md`, `data_and_database.md`, `modeling.md`, `streamlit_app.md`).

---

## 9. Full 2026 Season Refresh via TennisMyLife Adapter (Milestone 7)

Established on `feat/full-2026-data` (`src/tennis_analytics/tml.py`, `scripts/validation/validate_tml.py`, and TML/season-replacement support in `loader.py` & `scripts/load_db.py`):

- **Why hybrid (`2000–2025` Sackmann + full `2026` TML) right now:** `tennis-sackmann-archive` froze after Roland Garros (`2026-05-25`, missing all 127 Roland Garros serve stats and the entire Jun–Nov 2026 season). Replacing all of `2026` cleanly with TennisMyLife's `2026.csv` (`2,830` matches through `2026-11-29` Davis Cup Finals, `98.1%` serve stats) avoids mid-season seam bugs and restores Roland Garros & Davis Cup serve stats while leaving `2000–2025` historical benchmarks and the `INTEGER player_id` schema untouched.
- **Keep raw downloads separated and untouched:** Store raw TML CSVs under git-ignored `data/raw/tml/` alongside Sackmann CSVs in `data/raw/atp/`, respecting both TennisMyLife's non-commercial/no-redistribution usage terms and Jeff Sackmann's CC BY-NC-SA 4.0 license.
- **Normalize TML conventions to match `2000–2025` (zero feature shift):** Map TML's `tourney_level` `'250'`/`'500'` → `'A'`, collapse TML's exact per-match `tourney_date` to per-tournament `MIN(tourney_date)`, and default missing Davis Cup `round` (`tourney_level == 'D'`) to `'RR'`.
- **Deterministic 5-layer ATP-ID → Sackmann-ID cross-walk:** Resolve official 4-char ATP IDs (`S0AG`, `A0E2`, …) via IOC-guarded spelling overrides → compact ASCII name → sorted token order → strictly guarded subset-name (`>=2` tokens + exact IOC + `±1`-year DOB) → deterministic `blake2b` synthetic integer IDs in `[900_000_000, 999_999_999]` for brand-new debutants (`4` in 2026). Disambiguate Sackmann's own duplicate `atp_players.csv` records using IOC, DOB, and historical match counts across non-overridden Sackmann seasons.
- **Atomic, zero-write idempotent season replacement:** Because Sackmann zero-pads 3-digit `tourney_id`s (`2026-0339`) and numbers `match_num` differently from TML (`2026-339`), `load_prepared_data(..., replace_seasons=(2026,))` prunes stale `matches` not in the prepared batch (cascading to `match_elo`) and removes orphaned `tournaments` inside the same transaction — preventing duplicate Jan–May 2026 rows while writing `0` rows on unchanged re-runs.
- **Future full-TML option (under review):** Head-to-head validation on `2024–2025` showed TML is cleaner and richer than Sackmann (`0` stat anomalies vs. `4`, fuller Davis Cup stats, `250` vs. `500` distinction, `indoor` flag, and exact per-match dates). A future review milestone (`Milestone 7.5`) will evaluate switching historical `2000–2025` matches to TML while retaining Sackmann-only player metadata (such as `wikidata_id`).

---

## 10. Historical "Time-Machine" Predictor & Real Match Replay (Milestone 8)

Established on `feat/historical-match-predictor` (`src/tennis_analytics/prediction/historical.py`, refactored shared scoring in `inference.py`, upgraded `scripts/predict_match.py`, faceted match catalog helpers in `analytics.py`, and unified Streamlit modes in `app/views/matchup_predictor.py` & `app/views/match_replay.py`):

- **Fast pair-scoped chronological replay (zero train–serve skew):** Because every feature tracked by `PlayerStateTracker` (rolling form, serve/return windows, H2H, fatigue/layoff, latest rank/age) depends solely on matches involving the two target players and `match_elo` is already persisted in PostgreSQL, both historical modes query only matches involving `(player_a, player_b)` via a disjoint two-branch indexed `UNION ALL` (avoiding duplicate H2H rows and running in ~25ms instead of replaying all ~80,800 tour matches). Unit and DB integration tests verify bit-for-bit equivalence (`1e-12`) with full-tour replay and `build_feature_dataset()`.
- **Exact temporal cutoff semantics:**
  - **Hypothetical past matchups (`predict_match_as_of`):** strictly require `t.tourney_date < as_of_date` so same-week tournament outcomes never leak.
  - **Real match replay (`replay_historical_match`):** strictly require `(t.tourney_date, m.tourney_id, round_order, m.match_num) < target_key` so earlier rounds played inside the *same* tournament (e.g., cumulative matches and minutes played before a Grand Slam Final) are accurately reflected while `match_elo.*_before` is read directly without ever selecting `*_after`.
- **Unified Match Date UX (`date.today()` default in CLI & Streamlit):** Defaulting user-facing predictions in `scripts/predict_match.py` and the Streamlit **Matchup Predictor** to `date.today()` reflects real-world rest/age today and lets a single **Match Date** control seamlessly cover live/upcoming predictions and historical time-machine rewinds (while keeping Python `predict_match(..., match_date=None)` anchored to `ctx.latest_tourney_date` for deterministic unit tests).
- **Faceted live-filter browser & split transparency:** Rather than training 24+ separate expanding-window walk-forward artifacts, keep one validated model (`train: 2002–2021`, `val: 2022–2023`, `test: 2024–2026`), guarantee 100% leakage-free pre-match features on every match, and badge every match dynamically by evaluation split (`[TEST]`, `[VAL]`, `[TRAIN]`, `[WARM-UP]`). Pair this with faceted cascading filters (`fetch_match_filter_options`) starting at `All` with live match counts so users never hit silent filter resets or impossible combinations.

---

## 11. Absence, Retirement & Elo-Staleness Experiment — Kept Lean 39-Feature Model (Milestone 9)

Evaluated on `feat/injury-layoff-features` and preserved reproducibly in `notebooks/04_layoff_and_staleness_ablation.ipynb`:

- **Why noisy injury-reason proxies were rejected:** Match history cannot observe off-court/training injuries, and short-break retirements are noisy. In `2022–2023` validation ablations, adding prior retirement/walkover/Protected Ranking (`PR`) flags degraded validation log loss compared to keeping purely factual layoff, activity-volume, comeback-rust, and Elo-staleness features (`F5`).
- **Why `F5` was ultimately not shipped to `src/`:** Although the `6`-feature `F5` subset improved `2022–2023` validation (`-0.0012` LightGBM / `-0.0014` Logistic Regression log loss), the single held-out `2024–2026` test evaluation (`8,784` matches) was flat-to-slightly worse across all metrics (`lightgbm`: `0.6061 → 0.6064` LL, `0.2102 → 0.2103` Brier; `logistic_regression`: `0.6073 → 0.6084` LL) — reflecting `2022–2023`'s unusually heavy post-COVID comeback era and the fact that the existing `39`-feature model already combines layoff duration with 52-week decaying ATP ranking points.
- **Engineering discipline:** Rather than adding `6` features and extra `PlayerStateTracker`/`FeatureConfig` complexity without clear held-out gains, we kept the simpler `39`-feature production model and committed the executed ablation notebook as transparent evidence of the experiment.
