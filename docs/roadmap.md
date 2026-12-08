# Project Roadmap

A milestone plan for **Tennis Analytics**: building from raw ATP match data in PostgreSQL to SQL analytics, chronological Elo ratings, leakage-free match prediction, and an interactive explorer & matchup app.

---

## Guiding Direction

- **Core v1 scope:** ATP main-tour singles, seasons **2000–2026**.
- **Product shape:** End-to-end data/ML pipeline backed by PostgreSQL, surfaced through clean SQL views, exploratory analysis, calibrated win probabilities, and a lightweight interactive web app for exploring players, rivalries, and matchups.
- **Engineering discipline:** Strictly zero target leakage, reproducible pipelines, idempotent database writes, unit tests for core logic, and focused branches per milestone.

---

## Milestones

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

### Milestone 4 — Leakage-Free ML Match Predictor *(Next)*
- **Branch:** `feat/match-prediction`
- **Deliverables:**
  - Symmetric `p1`/`p2` dataset builder with fixed random seed and binary target `p1_win`.
  - Strictly pre-match feature pipeline: overall & surface Elo differences, ranking & points differences, rolling recent form and serve/return stats, head-to-head record, player physical/profile attributes, tournament context (`surface`, `tourney_level`, `best_of`), and fatigue/rest approximations (days since previous tournament, matches already played in current tournament).
  - Time-based evaluation splits (train: `2000–2021`, validation: `2022–2023`, test: `2024–2026`).
  - Model benchmark progression evaluated on **log loss**, **Brier score**, and calibration plots:
    1. Higher-ranked player baseline
    2. Overall Elo
    3. Surface Elo
    4. Logistic Regression
    5. LightGBM
  - Saved model artifact + clean `predict_match(player_a, player_b, surface, tourney_level, best_of)` inference helper and unit tests verifying zero target leakage.

---

### Milestone 5 — Interactive Explorer & Matchup App
- **Branch:** `feat/streamlit-app`
- **Deliverables:**
  - Lightweight Streamlit app backed directly by PostgreSQL views (`Milestone 2`), `match_elo` (`Milestone 3`), and the trained match predictor (`Milestone 4`):
    - **Player Explorer:** career & per-surface stats, serve/return profile, and historical Elo trajectory chart.
    - **Head-to-Head Explorer:** rivalry match log, surface breakdown, and side-by-side Elo curves.
    - **Matchup Predictor:** select any two players, surface, and tournament format to compare Elo vs. ML win probabilities and inspect the key pre-match drivers behind the prediction.

---

## Future / Stretch Ideas *(Post-v1)*

Kept intentionally out of v1 scope so the core milestones stay focused, while already supported by the schema design:

- **Historical & multi-tour expansion:** load pre-2000 ATP seasons (back to 1968) and WTA main-tour data (`--tour wta`).
- **Graph & network analytics:** player-match network metrics (PageRank, era dominance, upset graphs).
- **Tournament bracket simulator:** Monte Carlo draw simulation using calibrated match probabilities.
