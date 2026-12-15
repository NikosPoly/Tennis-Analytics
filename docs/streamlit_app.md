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
                └── matchup_predictor.py
                        │
                        ├──► tennis_analytics.analytics   (read-only SQL queries, H2H orientation, rules)
                        ├──► tennis_analytics.charts      (pure Plotly figure builders)
                        └──► tennis_analytics.prediction  (load_inference_context, predict_match)
```

### Query Performance & Caching
- **Fast directory startup:** `fetch_player_directory()` splits the `v_player_career_stats` (`surface = 'All'`) scan from a single-pass `CROSS JOIN LATERAL (VALUES ...)` Elo summary over `matches + tournaments + match_elo` and merges in pandas (~`0.66s` vs. `>21s` when joining the `GROUPING SETS` view directly to `DISTINCT ON` CTEs).
- **Indexed player & rivalry lookups:** `fetch_player_elo_history()` and `fetch_head_to_head_matches()` use `UNION ALL` over winner/loser branches to hit `idx_matches_tour_winner` and `idx_matches_tour_loser`.
- **Streamlit caching:**
  - `@st.cache_data(ttl=300)` wraps all PostgreSQL reads using short-lived connections (`with get_connection() as conn:`), avoiding stale connection state across reruns.
  - `@st.cache_resource` loads `TrainedModelArtifact` and `InferenceContext` once per session so every matchup prediction runs in milliseconds.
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

### 3. Matchup Predictor (`app/views/matchup_predictor.py`)
- Two-player selector with **`⇄ Swap`** button, backed by `predict_match()` with exact swap symmetry (`P(A, B) + P(B, A) == 100%`).
- **Modern ATP context sync:**
  - Two-way sync between **Tournament Level** and **Match Format**: `Grand Slam (G)` ↔ `Best-of-5`; `Masters 1000 (M)`, `ATP 500 (500)`, `ATP 250 (250)`, `ATP Finals (F)`, `Olympics (O)`, and `Davis Cup (D)` ↔ `Best-of-3`.
  - **Court Setting (`Outdoor` / `Indoor`):** toggleable setting passed directly to `predict_match()`, auto-defaulting to `Indoor` for `ATP Finals` / `Carpet` and `Outdoor` for `Grand Slam` / `Olympics` / `Grass`.
  - **Court Surface** filters dynamically to valid surfaces for the chosen tournament level (`G`/`O`: Hard, Clay, Grass; `M`: Hard, Clay, Carpet; `F`: Hard, Carpet; `500`/`250`/`D`: Hard, Clay, Grass, Carpet).
- **Transparent notices for hypothetical scenarios:**
  - **Inactive / retired players (`> 365` days since last tour match):** clearly flagged across all 3 tabs (`Final / Latest Elo` in Player Explorer, caption in H2H, and an info banner in Matchup Predictor noting the hypothetical comeback date and layoff/age adjustments).
  - **Historical Carpet surface:** labeled `Carpet (historical / what-if)` with an info banner noting ATP phased out Carpet after 2008 and flagging players with `0` recorded Carpet matches (default `1500` Carpet Elo).
- **Visualizations:** symmetric `Player A – Player B` KPI cards (ML Win Prob, Blended Elo, ML vs. Blended Elo shift in percentage points, H2H), 100% stacked ML vs. Elo probability bar chart, Pre-Match Elo & H2H snapshot table, and a diverging horizontal bar chart of top TreeSHAP/log-odds pre-match drivers (+ expandable exact values table).

---

## 4. Graceful Degradation & Tests

- If PostgreSQL is stopped, views aren't applied, or `match_elo` is empty, the app displays actionable CLI instructions instead of raw tracebacks.
- If `models/<tour>_match_predictor.joblib` is missing or `.[ml]` isn't installed, Player Explorer and Head-to-Head Explorer stay fully functional while Matchup Predictor displays the exact install/training command.
- **Automated tests:**
  - `tests/test_analytics.py` — 5 pure unit tests + 3 PostgreSQL integration tests covering all 39 ML feature labels, surface ordering, duplicate-name disambiguation, inactivity/format/surface/indoor rules, H2H orientation symmetry, and live DB queries.
  - `tests/test_charts.py` — 4 pure unit tests verifying all 5 Plotly chart builders, surface filtering, probability sums, driver ordering, and empty-data placeholders.
