# Interactive Explorer & Matchup App (Streamlit)

Reference documentation for the interactive Streamlit web application (`app/`), reusable PostgreSQL query layer (`src/tennis_analytics/analytics.py`), Plotly chart builders (`src/tennis_analytics/charts.py`), and automated tests (`tests/test_analytics.py`, `tests/test_charts.py`).

---

## 1. Overview & Running the App

The Streamlit app connects directly to the local PostgreSQL database (`v_match_details`, `v_player_career_stats`, `v_head_to_head`, `match_elo`) and the trained ML artifact (`models/atp_match_predictor.joblib`) in read-only mode.

```bash
pip install -e ".[dev,eda,ml,app]"      # or ".[ml,app]" without notebook/dev libraries
docker compose up -d --wait             # ensure PostgreSQL is running on 127.0.0.1:5433
streamlit run app/streamlit_app.py      # opens http://localhost:8501 (use --server.port to customize)
```

---

## 2. Package & App Architecture

All reusable SQL queries, formatting helpers, and Plotly chart builders live inside the installed `tennis_analytics` package (`src/` layout) so they are unit-testable with `pytest` and import cleanly from Streamlit, notebooks, and scripts without `sys.path` workarounds:

```
app/streamlit_app.py                  (wide layout, sidebar tour/dataset overview, tabs, DB checks)
        │
        ├──► app/data.py              (@st.cache_data DB loaders & @st.cache_resource ML loader)
        ├──► app/components.py        (shared formatters, two-player Swap selector, inactive notices)
        └──► app/views/
                ├── player_explorer.py
                ├── head_to_head.py
                ├── matchup_predictor.py  (mode switcher + unified Live / Time-Machine predictor)
                └── match_replay.py       (live-filtered Real Match Replay & outcome verification)
                        │
                        ├──► tennis_analytics.analytics   (read-only SQL queries, match catalog/facets, rules)
                        ├──► tennis_analytics.charts      (pure Plotly figure builders)
                        └──► tennis_analytics.prediction  (predict_match_as_of, replay_historical_match)
```

### Query Performance & Caching
- **Fast directory startup:** `fetch_player_directory()` splits the `v_player_career_stats` (`surface = 'All'`) scan from a single-pass `CROSS JOIN LATERAL (VALUES ...)` Elo summary over `matches + tournaments + match_elo` and merges in pandas (~`0.66s` vs. `>21s` when joining the `GROUPING SETS` view directly to `DISTINCT ON` CTEs).
- **Indexed player & rivalry lookups:** `fetch_player_elo_history()` and `fetch_head_to_head_matches()` use `UNION ALL` over winner/loser branches to hit `idx_matches_tour_winner` and `idx_matches_tour_loser`.
- **Streamlit caching:**
  - `@st.cache_data(ttl=300)` wraps all PostgreSQL reads (including faceted match catalog queries, pair-scoped historical predictions, and real match replays) using short-lived connections (`with get_connection() as conn:`), avoiding stale connection state across reruns.
  - `@st.cache_resource` caches the lightweight `TrainedModelArtifact` and static player-profile lookup once per session so Matchup Predictor starts in milliseconds without replaying all ~80,800 matches up front, and each live/historical prediction or match replay runs via indexed pair-scoped SQL.
  - The sidebar **Refresh DB & Model Cache** button clears both caches immediately after reloading data or retraining a model.

---

## 3. Explorer Views & Domain Guardrails

### 1. Player Explorer (`app/views/player_explorer.py`)
- Searchable player selector ordered by peak overall Elo, with automatic `(IOC, #id)` disambiguation only for duplicate names.
- Bio summary (including verified `country_history` for nationality switchers) and 5 KPI cards: Career Record (official W–L excluding walkovers), Singles Titles & Finals, Current / Final Elo, Peak Overall Elo (with peak season & tournament), and Walkovers (W–L) + stat coverage.
- Interactive **Historical Elo Trajectory** chart (Overall Elo + peak diamond marker + toggleable Hard/Clay/Grass/Carpet overlays).
- **Career & Surface Breakdown** table (`All`, `Hard`, `Clay`, `Grass`, `Carpet`, `Unknown`), interactive **Serve & Return Profile** bar chart filtered by surface, and a filterable reverse-chronological **Match Log** (with `Indoor`/`Outdoor` court setting).

### 2. Head-to-Head Explorer (`app/views/head_to_head.py`)
- Two-player selector with one-click **`⇄ Swap`** button; `fetch_head_to_head_summary()` automatically re-orients canonical `v_head_to_head` rows (`player_a_id < player_b_id`) to match the selected `(Player A, Player B)` order.
- Rivalry KPIs (H2H record, Finals record, Latest Overall Elo & gap, Rivalry span & walkovers), surface breakdown table, side-by-side Elo trajectory chart (Overall or per-surface) with H2H meeting dots colored by winner, and full rivalry match log.
- Works seamlessly for pairs who have never played each other, displaying a clear message while still comparing their career Elo curves.

### 3. Matchup Predictor (`app/views/matchup_predictor.py` & `app/views/match_replay.py`)
A 2-mode switch at the top of the tab selects between **🎯 Matchup Predictor (Live / Time-Machine)** and **📼 Real Match Replay**:

- **Mode 1 — Matchup Predictor (Live / Time-Machine):**
  - Two-player selector with **`⇄ Swap`** button, backed by `predict_match_as_of()` with exact swap symmetry (`P(A, B) + P(B, A) == 100%`).
  - **Unified Match Date picker:** defaults to **today** (`date.today()`). Today/future dates use the full latest DB data (showing the latest DB week in the caption and flagging if the date is `> 180` days past the DB); picking any past date (`<= latest_tourney_date`) automatically engages **Time-Machine Mode** — rewinding Elo, rankings, age, rolling form/stats, H2H, and layoff strictly before that date, displaying a split banner with a **`↩ Reset to Today`** button.
  - **Context sync:**
    - In Live/Upcoming mode, **Tournament Level** ↔ **Match Format** stay two-way synced to modern ATP rules (`Grand Slam` ↔ `Best-of-5`; all other levels ↔ `Best-of-3`). In Time-Machine mode, `Best-of-3` and `Best-of-5` can be selected freely to support historical Bo5 Masters finals, ATP Finals, and Davis Cup ties.
    - **Court Setting (`Outdoor` / `Indoor`)** auto-defaults to `Indoor` for `ATP Finals` / `Carpet` and `Outdoor` for `Grand Slam` / `Olympics` / `Grass`.
    - **Court Surface** filters dynamically to valid surfaces per tournament level (`Carpet` labeled `historical / what-if` from 2009 onward).
  - **Transparent notices:** accurately flags pre-debut players (`0` prior matches before the selected date → initial `1500.0` Elo), players inactive `> 365` days *as of the selected date* (so active 2017 Federer is never falsely flagged as retired), and `0` prior Carpet matches.
  - **Visualizations:** symmetric `Player A – Player B` KPI cards, 100% stacked ML vs. Elo probability bar chart, enhanced **Pre-Match Snapshot** table (Overall/Surface/Blended Elo, ATP Ranking, Age, Prior Rated Matches, H2H), and top TreeSHAP/log-odds pre-match drivers.

- **Mode 2 — Real Match Replay (`app/views/match_replay.py`):**
  - **Live cascading filter browser:** all filters (`Season`, `Tournament`, `Level`, `Surface`, `Round`, `Player`, `Opponent`) start at `All` / `Any player` with zero hidden auto-resets. Dropdown options narrow live to valid combinations (`fetch_match_filter_options`), and the exact total matching count (`1 match found`, `4 matches found`, `127 matches found`, or a clear `0 matches found` warning) is shown right above the match selector (`CATALOG_LIMIT = 500`).
  - **Perspective & symmetry check:** defaults `Player A` to the filtered player (or the match winner) with a **`⇄ Swap View`** button to verify `P(A, B) + P(B, A) == 100%` live on any played match.
  - **Evaluation split transparency & outcome verification:** displays a color-coded split banner (`Unseen Held-Out Test (2024–2026)`, `Validation (2022–2023)`, `In-Sample Train (2002–2021)`, or `Pre-Train Warm-Up (< 2002)`), flags unrated matches (`walkover`/`abandoned`/`default`), prints the real winner/score/duration, compares ML vs. Blended Elo on winner hit/miss, Log Loss, and Brier Score, and renders the full pre-match probability chart, snapshot table (including **In-Tournament Load** from earlier rounds in the same event), and pre-match drivers.

---

## 4. Graceful Degradation & Tests

- If PostgreSQL is stopped, views aren't applied, or `match_elo` is empty, the app displays actionable CLI instructions instead of raw tracebacks.
- If `models/<tour>_match_predictor.joblib` is missing or `.[ml]` isn't installed, Player Explorer and Head-to-Head Explorer stay fully functional while Matchup Predictor displays the exact install/training command.
- **Automated tests:**
  - `tests/test_analytics.py` — 6 pure unit tests + 4 PostgreSQL integration tests covering all 39 ML feature labels, surface ordering, duplicate-name disambiguation, inactivity/format/surface/indoor rules, H2H orientation symmetry, split badges, match catalog queries, cascading facet options, and live DB queries.
  - `tests/test_historical_prediction.py` — 4 pure unit tests + 2 PostgreSQL integration tests proving zero future leakage, pair-subset equivalence, exact `build_feature_dataset()` parity on multi-round tournaments, swap symmetry, and real ATP historical/replay sanity.
  - `tests/test_charts.py` — 4 pure unit tests verifying all 5 Plotly chart builders, surface filtering, probability sums, driver ordering, and empty-data placeholders.
