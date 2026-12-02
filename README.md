# Tennis Analytics

An end-to-end data project on professional tennis matches: load the data into
PostgreSQL, analyse it and predict match winners.

**Status:** early development. Database setup, raw data download, and 2000–2026 validation are complete.

## Requirements

- Docker with Docker Compose
- Python 3.12

## Run it

```bash
git clone https://github.com/NikosPoly/Tennis-Analytics.git
cd Tennis-Analytics
cp .env.example .env
docker compose up -d --wait
```

The database is then available on `localhost:5433`, with the login details in `.env`.

### Download and validate data

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/download_data.py
python scripts/validation/validate_matches.py data/raw/atp/atp_matches_*.csv
python scripts/validation/validate_players.py data/raw/atp/atp_matches_*.csv
```

## Data & License

Match and player data are downloaded at runtime from the
[tennis-sackmann-archive](https://github.com/Aneeshers/tennis-sackmann-archive),
an archive of Jeff Sackmann's tennis datasets.

- **Credit:** Jeff Sackmann (Tennis Abstract)
- **License:** [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (non-commercial, share-alike). Raw CSV files are not committed to this repository.
