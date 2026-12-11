# Tennis Analytics

An end-to-end data project on professional tennis matches: load the data into
PostgreSQL, analyse it and predict match winners.

**Status:** v1 complete (Milestones 1–5) + v2 Milestones 6–7 complete: ATP `2000–2026` full-season dataset (`2000–2025` Jeff Sackmann + full `2026` TennisMyLife through `2026-11-29`), PostgreSQL schema & idempotent bulk loader, SQL analytics views (`v_match_details`, `v_player_career_stats`, `v_head_to_head`), chronological overall & surface Elo ratings (`match_elo`), leakage-free ML match prediction (Symmetric Logistic Regression & LightGBM + `predict_match` inference), interactive Streamlit explorer & matchup app (`app/streamlit_app.py`), automated tests (`69` tests), and exploratory/evaluation notebooks.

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

### 3. Clean and load into PostgreSQL

`scripts/load_db.py` applies `sql/schema.sql` (`players`, `tournaments`, `matches`), cleans the raw CSVs, and bulk-upserts them idempotently (safe to re-run without duplicates):

```bash
python scripts/load_db.py --dry-run   # clean & validate without writing to DB
python scripts/load_db.py             # apply schema and load all downloaded ATP seasons
```

*(Optional — Full 2026 Season Refresh via TennisMyLife):* Because the Sackmann archive stops after May 2026, you can download the complete `2026.csv` from [TennisMyLife Match Database](https://stats.tennismylife.org/tennis-match-database) into `data/raw/tml/2026.csv`, audit the normalization & player cross-walk, and atomically replace `2026`:

```bash
python scripts/validation/validate_tml.py data/raw/tml/2026.csv
python scripts/load_db.py --tml-years 2026 --replace-seasons 2026
```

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
python scripts/predict_match.py "Jannik Sinner" "Carlos Alcaraz" --surface Hard --level G --best-of 5
jupyter lab notebooks/03_match_prediction_evaluation.ipynb
```

### 7. Launch the interactive Streamlit app

`app/streamlit_app.py` opens an interactive browser app (`http://localhost:8501`) backed directly by PostgreSQL and the saved ML predictor, with **Player Explorer**, **Head-to-Head Explorer**, and **Matchup Predictor** tabs:

```bash
streamlit run app/streamlit_app.py
```

### 8. Run tests

Runs cleaning, loader, metrics, Elo, feature-leakage, modeling, inference, analytics, and chart unit tests plus PostgreSQL integration tests when the database is up:

```bash
pytest -v
```

## Documentation

- [Project Roadmap](docs/roadmap.md)
- [Data Validation, PostgreSQL Schema & SQL Analytics](docs/data_and_database.md)
- [Chronological Elo & Leakage-Free ML Match Prediction](docs/modeling.md)
- [Interactive Explorer & Matchup App (Streamlit)](docs/streamlit_app.md)
- [Design Decisions](docs/design_decisions.md)

## Data & License

This repository is strictly for **personal, educational, and non-commercial research use**. Raw CSV files and trained model artifacts are git-ignored (`data/`, `models/`) and are never committed or redistributed.

- **ATP `2000–2025` & Player Metadata:** Downloaded at runtime from [tennis-sackmann-archive](https://github.com/Aneeshers/tennis-sackmann-archive), an archive of **Jeff Sackmann's** (Tennis Abstract) datasets — licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (non-commercial, share-alike).
- **Full `2026` Season Refresh (Optional):** Sourced from the [TennisMyLife (TML) Tennis Match Database](https://stats.tennismylife.org/tennis-match-database) — subject to the [TennisMyLife Data Usage Terms](https://stats.tennismylife.org/tennis-match-database#usage-terms) (personal, educational, and non-commercial research use only; no commercial use or raw CSV redistribution).
