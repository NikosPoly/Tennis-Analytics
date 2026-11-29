# Tennis Analytics

An end-to-end data project on professional tennis matches: load the data into
PostgreSQL, analyse it and predict match winners.

**Status:** early development. The database setup is ready.

## Requirements

- Docker with Docker Compose

## Run it

```bash
git clone https://github.com/NikosPoly/Tennis-Analytics.git
cd Tennis-Analytics
cp .env.example .env
docker compose up -d --wait
```

The database is then available on `localhost:5433`, with the login details in `.env`.
