# Tennis Analytics

An end-to-end data project on professional tennis matches: load the data into
PostgreSQL, analyse it and predict match winners.

**Status:** v1 complete (Milestones 1–5) + v2 complete (Milestones 6–9; Milestone 9 layoff/staleness ablation evaluated & kept lean 39-feature model): curated ATP `2000–2026` dataset (`66,887` players, `3,823` tournaments, `80,803` matches, `0` stat anomalies — reconciled `2000–2025` Jeff Sackmann + TennisMyLife & curated `2026` live TML through `2026-12-13` with `atp_id`, `country_history`, `indoor`, and `250`/`500` levels), PostgreSQL schema & idempotent bulk loader, SQL analytics views (`v_match_details`, `v_player_career_stats`, `v_head_to_head`), chronological overall & surface Elo ratings (`match_elo`), leakage-free ML match prediction (`39` features; Symmetric Logistic Regression & LightGBM + live, historical time-machine, and real match replay inference), interactive Streamlit explorer & matchup app (`app/streamlit_app.py`), automated tests (`95` tests), and exploratory/evaluation/ablation notebooks.

## Requirements

- Docker with Docker Compose
- Python 3.12

## Quickstart

### 1. Start PostgreSQL

```bash
git clone https://github.com/NikosPoly/Tennis-Analytics.git
cd Tennis-Analytics
cp .env.example .env
docker compose up -d --wait
```

The database is then available on `localhost:5433`, with the login details in `.env`.

### 2. Set up Python environment & download raw data

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,eda,ml,app]"   # use ".[dev,ml,app]" if you do not need notebook/plotting libraries
python scripts/download_data.py
```

*(Optional) Run the raw CSV validation scripts:*

```bash
python scripts/validation/validate_matches.py data/raw/atp/atp_matches_*.csv
python scripts/validation/validate_players.py data/raw/atp/atp_matches_*.csv
```

### 3. Reconcile & load into PostgreSQL

Place the untouched [TennisMyLife](https://stats.tennismylife.org/tennis-match-database) season CSVs (`2000.csv`–`2026.csv`) under `data/raw/tml/`, then run `scripts/reconcile_data.py` to generate the curated 50-column dataset under git-ignored `data/curated/atp/` (combining the best of Sackmann and TML across `2000–2025` plus curated `2026+` live TML) and load it atomically with `scripts/load_db.py`:

```bash
python scripts/reconcile_data.py --export-conflicts  # build data/curated/atp/ from untouched data/raw/
python scripts/load_db.py --dry-run                  # clean & validate curated load without writing to DB
python scripts/load_db.py                            # apply schema and load curated ATP 2000-2026
python scripts/load_db.py --replace-tour             # full-refresh an existing DB (prunes stale IDs/duplicates)
```

*(If you only downloaded Sackmann data without TML, load directly from raw CSVs instead: `python scripts/load_db.py --raw-dir data/raw`.)*

### 4. Apply SQL analytics views & explore

`scripts/apply_views.py` idempotently applies `sql/views.sql` (`v_match_details`, `v_player_career_stats`, `v_head_to_head`):

```bash
python scripts/apply_views.py
jupyter lab notebooks/01_eda_atp_overview.ipynb
```

### 5. Compute chronological Elo & surface Elo ratings

`scripts/compute_elo.py` computes overall and surface-specific Elo ratings chronologically, bulk-upserts `match_elo` idempotently, and prints time-split baseline metrics:

```bash
python scripts/compute_elo.py --dry-run   # compute & evaluate without writing to DB
python scripts/compute_elo.py             # populate match_elo (0 rows updated on re-run)
jupyter lab notebooks/02_elo_ratings_evaluation.ipynb
```

### 6. Train the ML match predictor & predict matchups

`scripts/train_model.py` builds strictly pre-match features (`match_elo.*_before`, rolling form/serve/return stats, H2H, profile, and layoff/fatigue), benchmarks baselines against Symmetric Logistic Regression and LightGBM on time splits (`2002–2021` / `2022–2023` / `2024–2026`), and saves the selected model under `models/`:

```bash
python scripts/train_model.py --dry-run   # benchmark without saving model artifact
python scripts/train_model.py             # train, evaluate, and save models/atp_match_predictor.joblib
python scripts/predict_match.py "Jannik Sinner" "Carlos Alcaraz" --surface Hard --level 500 --indoor I
python scripts/predict_match.py "Rafael Nadal" "Roger Federer" --surface Clay --level G --best-of 5 --as-of 2008-05-25
python scripts/predict_match.py --replay-match atp:2025-540:127
jupyter lab notebooks/03_match_prediction_evaluation.ipynb
jupyter lab notebooks/04_layoff_and_staleness_ablation.ipynb
```

### 7. Launch the interactive Streamlit app

`app/streamlit_app.py` opens an interactive browser app (`http://localhost:8501`) backed directly by PostgreSQL and the saved ML predictor, with **Player Explorer**, **Head-to-Head Explorer**, and **Matchup Predictor** (unified live / historical time-machine **Match Date** predictor + live-filtered **Real Match Replay**) tabs:

```bash
streamlit run app/streamlit_app.py
```

### 8. Run tests

Runs cleaning, reconciliation, loader, metrics, Elo, feature-leakage, modeling, live/historical inference & replay, analytics, and chart unit tests plus PostgreSQL integration tests when the database is up:

```bash
pytest -v
```

## Documentation

- [Project Roadmap](docs/roadmap.md)
- [Data Validation, PostgreSQL Schema & SQL Analytics](docs/data_and_database.md)
- [Dataset Update Workflow](docs/dataset_update_workflow.md)
- [TML vs. Sackmann Dataset Audit Report](docs/tml_vs_sackmann_audit.md)
- [Milestone 7.5 Reconciliation Plan](docs/milestone_7_5_reconciliation_plan.md)
- [Verified Conflict Resolution Log](docs/conflict_resolution_log.md)
- [Chronological Elo & Leakage-Free ML Match Prediction](docs/modeling.md)
- [Interactive Explorer & Matchup App (Streamlit)](docs/streamlit_app.md)
- [Design Decisions](docs/design_decisions.md)

## Data & License

This repository is strictly for **personal, educational, and non-commercial research use**. Raw and curated CSV files plus trained model artifacts are git-ignored (`data/`, `models/`) and are never committed or redistributed.

- **ATP `2000–2025` & Player Metadata:** Downloaded at runtime from [tennis-sackmann-archive](https://github.com/Aneeshers/tennis-sackmann-archive), an archive of **Jeff Sackmann's** (Tennis Abstract) datasets — licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (non-commercial, share-alike).
- **TennisMyLife (`2000–2026+` Match Archive & Live Refresh):** Sourced from the [TennisMyLife (TML) Tennis Match Database](https://stats.tennismylife.org/tennis-match-database) — subject to the [TennisMyLife Data Usage Terms](https://stats.tennismylife.org/tennis-match-database#usage-terms) (personal, educational, and non-commercial research use only; no commercial use or raw CSV redistribution).
