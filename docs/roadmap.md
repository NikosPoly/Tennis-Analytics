# Project Roadmap

A milestone plan for **Tennis Analytics**: building from raw ATP match data in PostgreSQL to SQL analytics, chronological Elo ratings, leakage-free match prediction, and an interactive explorer & matchup app.

---

## Guiding Direction

- **Core v1 scope:** ATP main-tour singles, seasons **2000–2026**.
- **Product shape:** End-to-end data/ML pipeline backed by PostgreSQL, surfaced through clean SQL views, exploratory analysis, calibrated win probabilities, and a lightweight interactive web app for exploring players, rivalries, and matchups.
- **Engineering discipline:** Strictly zero target leakage, reproducible pipelines, idempotent database writes, unit tests for core logic, and focused branches per milestone.

---

## v1 Milestones (`v1.0.0`) ✅

### Milestone 1 — Data Pipeline & PostgreSQL Foundation ✅ *(Complete)*
- Raw ATP 2000–2026 download (`scripts/download_data.py`) and validation scripts (`scripts/validation/`).
- Defensive, multi-tour PostgreSQL schema (`sql/schema.sql`: `players`, `tournaments`, `matches`).
- Pure DataFrame cleaning module (`src/tennis_analytics/cleaning.py`) with unit & integration tests (`tests/test_cleaning.py`).
- Idempotent `COPY` + staging-table bulk loader (`src/tennis_analytics/loader.py`, `scripts/load_db.py`) loading `66,912` players, `3,757` tournaments, and `79,299` matches.

---

### Milestone 2 — SQL Analytics Views & Exploratory Analysis ✅ *(Complete)*
- **Branch:** `feat/sql-analytics`
- **Deliverables:**
  - `sql/views.sql` + `scripts/apply_views.py` — reusable, idempotent multi-tour PostgreSQL views:
    - `v_match_details` (`79,299` rows): joins `matches`, `tournaments`, and winner/loser `players`, adding canonical `round_order` and `is_upset`.
    - `v_player_career_stats` (`8,548` rows): career (`surface = 'All'`) and per-surface W–L records (excluding walkovers), individual titles, and weighted serve/return averages.
    - `v_head_to_head` (`99,760` rows): canonical unordered pairwise rivalry summaries (`player_a_id < player_b_id`) overall and split by surface.
  - `tests/test_views.py` — PostgreSQL integration tests verifying view idempotency, row integrity, `round_order`, stat bounds, and ATP historical benchmarks.
  - `notebooks/01_eda_atp_overview.ipynb` — exploratory notebook verifying the SQL views with charts on surface trends, serve/return profiles, upset rates, career leaders, and notable rivalries.
  - `docs/sql_analytics.md` — reference documenting the views, `round_order`, and walkover/title/stat conventions.

---

### Milestone 3 — Chronological Elo & Surface Elo Ratings ✅ *(Complete)*
- **Branch:** `feat/elo-ratings`
- **Deliverables:**
  - Shared `COPY` staging upsert helper (`upsert_dataframe`) moved to `src/tennis_analytics/db.py` for reuse across ingestion and derived tables.
  - PostgreSQL `match_elo` table in `sql/schema.sql` (`79,299` rows, 1:1 with `matches`) storing strictly pre-match (`*_before`) and post-match (`*_after`) overall and surface Elo ratings plus prior rated match counts.
  - `src/tennis_analytics/elo.py` + `scripts/compute_elo.py` — pure chronological Elo engine (`initial=1500`, `K(n) = 250 / (n + 5)^0.4`, `1.1x` Grand Slam multiplier, updates on `completed` + `retired`, skips `walkover`/`abandoned`/`default`, isolates per-surface pools and `NULL` surfaces), idempotent loader, and time-split baseline evaluation (`blended_elo_50` beats `overall_elo` across `2002–2021`, `2022–2023` val, and `2024–2026` test).
  - `tests/test_elo.py` — 11 pure unit tests + 2 PostgreSQL integration tests verifying ordering, completion-status policy, surface/tour isolation, zero leakage, idempotency, and ATP historical benchmarks.
  - `notebooks/02_elo_ratings_evaluation.ipynb` — peak overall & surface leaderboards, historical trajectories, calibration curves, and validation-only (`2022–2023`) sensitivity analysis.
  - `docs/elo_ratings.md` — full reference documenting the Elo formulation, policies, schema, and baseline benchmarks.

---

### Milestone 4 — Leakage-Free ML Match Predictor ✅ *(Complete)*
- **Branch:** `feat/match-prediction`
- **Deliverables:**
  - `src/tennis_analytics/prediction/features.py` — strictly pre-match single-pass chronological feature pipeline (`34` antisymmetric differential/interaction features + `4` tournament context features) reading only `match_elo.*_before` columns, deterministic `blake2b`-hashed `p1`/`p2` symmetric dataset builder (`p1_win`), rolling form & weighted serve/return ratios, H2H, player profile, and layoff/in-tournament fatigue features.
  - `src/tennis_analytics/prediction/modeling.py` + `scripts/train_model.py` — strict time-split benchmark progression (`train`: `2002–2021` post-burn-in, `val`: `2022–2023`, held-out `test`: `2024–2026`) comparing Higher Rank, Overall Elo, Surface Elo, Blended Elo (50/50), Symmetric Logistic Regression, and Symmetric LightGBM on log loss, Brier score, ECE, and accuracy; LightGBM selected on validation (`0.5992` val / `0.6084` test log loss, `0.2111` test Brier, `0.0268` test ECE — beating `blended_elo_50` by `-0.0260` test log loss across every surface and format).
  - `src/tennis_analytics/prediction/inference.py` + `scripts/predict_match.py` — `predict_match(player_a, player_b, surface, tourney_level, best_of)` helper and cacheable `load_inference_context()` backed by PostgreSQL + saved joblib artifact (`models/`, git-ignored) with exact order symmetry (`P(A, B) + P(B, A) == 1.0`), Elo comparison, and TreeSHAP/log-odds drivers.
  - `tests/test_features.py`, `tests/test_modeling.py`, `tests/test_inference.py` — unit and PostgreSQL integration tests verifying zero target leakage (future-perturbation invariance), exact swap symmetry, calibration metrics, artifact round-tripping, and live ATP matchup sanity.
  - `notebooks/03_match_prediction_evaluation.ipynb` & `docs/match_prediction.md` — benchmark charts, reliability diagrams, surface/format breakdowns, feature importances, and full documentation.

---

### Milestone 5 — Interactive Explorer & Matchup App ✅ *(Complete)*
- **Branch:** `feat/streamlit-app`
- **Deliverables:**
  - Optional `app` dependency extra in `pyproject.toml` (`streamlit`, `plotly`).
  - `src/tennis_analytics/analytics.py` + `tests/test_analytics.py` — UI-free PostgreSQL query & formatting layer over `v_player_career_stats`, `v_head_to_head`, `v_match_details`, and `match_elo` (fast split directory query, indexed Elo/match histories, caller-oriented H2H summaries, inactive-player detection, modern ATP format/surface rules, and human-readable labels for all 38 ML features).
  - `src/tennis_analytics/charts.py` + `tests/test_charts.py` — 5 pure Plotly figure builders for player Elo trajectories, serve/return profiles, side-by-side H2H Elo curves with meeting markers, 100% stacked ML vs. Elo probability comparisons, and diverging TreeSHAP/log-odds driver charts.
  - `app/` (`streamlit_app.py`, `data.py`, `views/player_explorer.py`, `views/head_to_head.py`, `views/matchup_predictor.py`) — cached interactive Streamlit app backed directly by PostgreSQL and the trained match predictor:
    - **Player Explorer:** career & per-surface stats, serve/return profile, historical Elo trajectory with surface overlays, inactive-player Elo labeling, and filterable match log.
    - **Head-to-Head Explorer:** two-player selector with quick swap, rivalry KPIs, surface breakdown, side-by-side Elo curves with meeting markers, and full rivalry match log.
    - **Matchup Predictor:** two-way synced tournament level ↔ match format (`G` ↔ Bo5), valid surface filtering with historical Carpet what-if & inactive-player comeback notices, symmetric `A – B` KPIs, ML vs. Elo probability chart, and top pre-match driver explanations.
  - `docs/streamlit_app.md` — full reference documenting app architecture, caching, domain guardrails, and launch workflow.

---

## v2 Milestones (`v2.0.0`) ✅

Small tactical Streamlit UI/visual tweaks are tracked as GitHub Issues; larger v2 engineering, data, and modeling work is organized into the milestones below:

### Milestone 6 — Codebase Audit, Refactor & Packaging Cleanup ✅ *(Complete)*
- **Branch:** `refactor/codebase-tidy`
- **Deliverables:**
  - **Packaging & hygiene:** Removed redundant `requirements.txt`, synced `tennis_analytics.__version__` (`1.0.0`) with `pyproject.toml`, moved `numpy` into core `dependencies`, and added `.ipynb_checkpoints/` to `.gitignore`.
  - **Shared DB & evaluation primitives:** Centralized `query_dataframe()`, `ROUND_ORDER`, and `round_order_sql_case()` in `src/tennis_analytics/db.py`; switched `prediction/inference.py` latest-Elo queries to single-scan `CROSS JOIN LATERAL (VALUES ...)`; and extracted all scoring/calibration metrics into `src/tennis_analytics/metrics.py` (re-exported for backwards compatibility).
  - **Modular prediction state:** Split chronological `PlayerStateTracker`, `PlayerPreMatchSnapshot`, `FeatureConfig`, and unified `replay_player_state_tracker()` out of `prediction/features.py` into `src/tennis_analytics/prediction/state.py`, eliminating the duplicated 35-column match-replay loop and all private cross-module imports.
  - **DRY Streamlit components, test fixtures & CLI consistency:** Extracted shared formatters, two-player `⇄ Swap` selector, and inactive-player notices into `app/components.py` (zero visual/behavioral UI change); consolidated PostgreSQL fixtures into `tests/conftest.py`; added unit tests for `metrics.py`, `db.py`, and `loader.py` (`tests/test_metrics.py`, `tests/test_loader.py`); and aligned CLI conventions in `scripts/download_data.py` and `scripts/train_model.py`.
  - **Consolidated documentation:** Merged overlapping v1 references from 8 files down to 5 layer-focused docs under `docs/` (`roadmap.md`, `design_decisions.md`, `data_and_database.md`, `modeling.md`, `streamlit_app.md`).

---

### Milestone 7 — Full 2026 Season Data Refresh ✅ *(Complete)*
- **Branch:** `feat/full-2026-data`
- **Deliverables:**
  - **TML validation & normalization (`src/tennis_analytics/tml.py`, `scripts/validation/validate_tml.py`, `tests/test_tml.py`):** Verified TennisMyLife (`stats.tennismylife.org`) `2026.csv` (`2,830` matches from `2026-01-02` through `2026-11-29` ATP Finals & Davis Cup Finals, `98.1%` serve stats including `124/127` Roland Garros and `162/197` Davis Cup) with `100%` winner and ranking agreement against overlapping Sackmann `2025–2026` matches; added pure TML-to-Sackmann normalization (`250`/`500` → `A`, per-tournament `MIN(tourney_date)`, Davis Cup blank `round` → `'RR'`) and a deterministic 5-layer ATP-ID → Sackmann integer `player_id` cross-walk (`403/407` matched to Sackmann + `4` deterministic synthetic debutants, `0` collisions, `0` missing FKs).
  - **Idempotent loader overrides & season replacement (`src/tennis_analytics/loader.py`, `scripts/load_db.py`, `tests/test_loader.py`):** Added `--tml-dir` / `--tml-years` season overrides and atomic `--replace-seasons` stale-match/orphaned-tournament pruning (`0` rows affected/pruned on re-run), refreshing PostgreSQL to `66,916` players, `3,815` tournaments, `80,680` matches, and `80,680` `match_elo` rows (`80,217` rated).
  - **Refreshed ML artifact & full `2024–2026` test evaluation:** Retrained `models/atp_match_predictor.joblib` with `train` (`2002–2021`) and `val` (`2022–2023`) unchanged and held-out `test` (`2024–2026`) expanded from `7,412` → `8,784` matches (`lightgbm` `0.6067` log loss, `0.2105` Brier, `0.0254` ECE — beating `blended_elo_50` by `-0.0263`), moving live CLI & Streamlit inference to `2026-11-29` with all `69` tests green.

---

### Milestone 7.5 — Curated ATP Dataset Reconciliation & PostgreSQL Migration (`2000–2026+`)
- **7.5a — Curated Reconciliation Pipeline (`2000–2026+`) ✅ *(Complete — `feat/reconcile-atp-dataset`)*:**
  - Read-only cross-archive audit (`docs/tml_vs_sackmann_audit.md`, `docs/milestone_7_5_reconciliation_plan.md`, `scripts/audit/*.ipynb`) comparing Jeff Sackmann (`2000–2025`) vs. TennisMyLife (`2000–2026`) across all 50 columns.
  - Pure reconciliation modules (`src/tennis_analytics/reconcile_overrides.py`, `reconcile_players.py`, `reconcile_matches.py`), idempotent CLI (`scripts/reconcile_data.py`), and `17` unit/CLI tests (`tests/test_reconcile_*.py`, `tests/test_tml.py`).
  - Ground-truth conflict audit (`docs/conflict_resolution_log.md`) locking in verified player profiles (`hand`, `dob`, `height >= 5 cm`, `ioc`), `23` nationality switch histories (`country_history`), Davis Cup surfaces/indoor flags, durations, entry/date/age/score rules — generating git-ignored `data/curated/atp/` (`66,887` players, `77,958` reconciled `2000–2025` matches + `2,830` curated `2026` matches = `80,788` total matches; `0` unresolved player conflicts; `data/raw/` untouched).
- **7.5b — PostgreSQL Migration & Downstream Refresh ✅ *(Complete — `feat/migrate-curated-dataset`)*:**
  - Extended `sql/schema.sql` (`atp_id` unique per tour, `country_history` on `players`; `indoor` on `tournaments`) and `cleaning.py` idempotently while keeping raw Sackmann/WTA compatibility.
  - Updated `loader.py` & `scripts/load_db.py` to ingest `data/curated/atp/` by default (resolving 4-char `atp_id`s → canonical integer `player_id`s) with atomic `--replace-tour` pruning, migrating PostgreSQL to `66,887` players (`29` duplicate IDs pruned), `3,822` tournaments, `80,788` matches (`0` stat anomalies), and `80,788` `match_elo` rows (`80,326` rated) with strict 0-write re-run idempotency.
  - Updated `sql/views.sql` (`indoor`, `atp_id`, `country_history`, and `'next gen atp finals'` title exclusion), added `500`/`250` levels and `indoor_code` (`39` features) to the ML pipeline (improving LightGBM `val` log loss `0.5992 → 0.5987` and held-out `test` log loss `0.6067 → 0.6061`, Brier `0.2105 → 0.2102`), surfaced `ATP 500`/`ATP 250`, Indoor/Outdoor, and `country_history` in Streamlit, and verified all `87` tests green.

---

### Milestone 8 — Historical "Time-Machine" Predictor & Match Replay ✅ *(Complete)*
- **Branch:** `feat/historical-match-predictor`
- **Deliverables:**
  - **Shared scoring refactor (`src/tennis_analytics/prediction/inference.py`):** extracted `score_match_snapshots()`, `load_player_profiles()`, `resolve_player_from_lookup()`, and `resolve_player_age()` so live, time-machine, and replay modes share one exact scoring and log-odds driver pipeline.
  - **Leakage-free historical & replay engine (`src/tennis_analytics/prediction/historical.py`, `tests/test_historical_prediction.py`):**
    - `predict_match_as_of()` — pair-scoped indexed replay strictly before `as_of_date` (`t.tourney_date < as_of_date`), reconstructing historical Elo, rankings, age, rolling form/stats, H2H, pre-debut cold starts, and historical inactivity with exact swap symmetry (`1e-12`).
    - `replay_historical_match()` — replays any played match strictly before `(tourney_date, tourney_id, round_order, match_num)` (including earlier rounds in the same tournament) with bit-for-bit parity (`1e-12`) against `build_feature_dataset()`, returning ML vs. Blended Elo probabilities, actual outcome/score verification (log loss, Brier score, hit/miss), unrated flags, and dynamic evaluation split classification (`classify_evaluation_split`).
    - `6` new unit & PostgreSQL integration tests proving future-perturbation invariance, pair-subset equivalence, exact `build_feature_dataset()` parity, swap symmetry, and live ATP sanity.
  - **Upgraded CLI (`scripts/predict_match.py`):** defaults matchup predictions to `date.today()`, adds `--as-of YYYY-MM-DD` (retaining `--date` alias), and adds `--replay-match <match_uid>` (with optional `--perspective`).
  - **Faceted match catalog & Streamlit UI (`src/tennis_analytics/analytics.py`, `app/data.py`, `app/views/matchup_predictor.py`, `app/views/match_replay.py`):** added `fetch_match_catalog()`, `fetch_match_filter_options()`, `format_split_badge()`, and `build_match_catalog_labels()`; upgraded **Matchup Predictor** into a unified **Match Date** Live/Time-Machine mode (defaulting to today) alongside a live cascading-filter **Real Match Replay** mode (`95` total tests green).

---

### Milestone 9 — Absence, Retirement & Comeback-Rust Features ✅ *(Evaluated & Closed — Kept Lean 39-Feature Model)*
- **Branch:** `feat/injury-layoff-features`
- **Deliverables & Decision:**
  - `notebooks/04_layoff_and_staleness_ablation.ipynb` — reproducible empirical audit (`2002–2023`, `129,756` player appearances) and validation-only ablation (`2022–2023`, `5,873` matches) testing `18` pre-match candidates across injury-exit proxies (`retired`/`walkover`/`PR`), layoff tiers, comeback rust, `90d`/`180d` activity volume, and Elo staleness.
  - Confirmed empirically that un-decayed Elo overrates high-Elo players returning from `>90d` absences (up to `-19.1%` at `>=2000` Elo) while noisy medical-reason proxies hurt validation relative to a purely factual `6`-feature staleness/rust/activity subset (`F5`, `-0.0012` LightGBM / `-0.0014` LR val log loss).
  - End-to-end evaluation on the unseen held-out `2024–2026` test split (`8,784` matches) showed no aggregate gain (`lightgbm`: `0.6061 → 0.6064` LL, `0.2102 → 0.2103` Brier; `logistic_regression`: `0.6073 → 0.6084` LL), so we intentionally kept the leaner `39`-feature production model unchanged and documented the findings in `docs/modeling.md` and `docs/design_decisions.md`.

---

## Future / Stretch Ideas *(Post-v2)*

Kept intentionally out of v2 scope so each milestone stays focused, while already supported by the schema design:

- **Historical & multi-tour expansion:** load pre-2000 ATP seasons (back to 1968) and WTA main-tour data (`--tour wta`).
- **Graph & network analytics:** player-match network metrics (PageRank, era dominance, upset graphs).
- **Tournament bracket simulator:** Monte Carlo draw simulation using calibrated match probabilities.
