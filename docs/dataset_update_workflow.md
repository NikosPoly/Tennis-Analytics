# Dataset Update Workflow

Operational runbook for safely refreshing the local ATP curated dataset (`data/curated/atp/`), PostgreSQL tables, chronological Elo ratings (`match_elo`), and ML model metadata when new tournaments are published in an active season or when a new season begins.

---

## 1. Inspect Before Overwriting Raw TML Files

TennisMyLife (`stats.tennismylife.org`) periodically runs batch re-exports across all season CSVs, updating file timestamps for historical years and occasionally introducing scraper regressions into earlier months of the active season (for example, shifted stat columns, mislabeled `tourney_id` values causing key collisions, corrupt IOC codes, swapped player bios/stats, or truncated `SvGms`).

Follow these rules before touching `data/raw/`:

- **Keep historical seasons (`2000–2025`) untouched** unless you have explicitly audited and verified a specific upstream correction. Your reconciled `2000–2025` dataset is already cross-checked against Jeff Sackmann's archive with `0` stat anomalies and `0` unresolved conflicts.
- **For an active season (`data/raw/tml/<year>.csv`):** compare the newly downloaded CSV against your existing local file before replacing it. Append only verified new matches (and verified missing-value fills) so clean earlier tournaments are never regressed.
- **For a brand-new season (`data/raw/tml/2027.csv`, etc.):** place the new file under `data/raw/tml/`; `scripts/reconcile_data.py` discovers any new `YYYY.csv` automatically.
- **Never commit `data/` or `models/`:** raw CSVs, curated CSVs, and model artifacts remain git-ignored.

---

## 2. Step-by-Step Refresh Pipeline

Run all commands from the repository root with `.venv` activated (`source .venv/bin/activate`).

### Step 1 — Dry-run reconciliation
Verify that the updated raw files reconcile cleanly in memory without writing any files:

```bash
python scripts/reconcile_data.py --dry-run
```

Check the summary output for:
- `Unresolved player conflicts : 0 (none)`
- Live TML `Tier-1 conflicts : 0 (none)`
- Expected match count delta in `Live TML Matches (2026+)`
- Any new `Synthetic debutants (2026+)` (players not yet in `atp_players.csv` receive deterministic `blake2b` IDs in `[900_000_000, 999_999_999]`; players already present match automatically)

### Step 2 — Regenerate curated CSVs (`data/curated/atp/`)
Once the dry run is clean, write the refreshed 50-column curated CSVs and conflict reports:

```bash
python scripts/reconcile_data.py --export-conflicts
```

### Step 3 — Load into PostgreSQL
Ensure Docker PostgreSQL (`localhost:5433`) is running (`docker compose up -d --wait` if stopped), then load the curated files:

```bash
python scripts/load_db.py
```

- Use plain `python scripts/load_db.py` for additive updates (new tournaments/matches or filled missing cells); it upserts idempotently via `COPY` staging tables and `IS DISTINCT FROM` checks.
- Use `python scripts/load_db.py --replace-tour` if any previously loaded matches or tournaments were deleted or had their `tourney_id` changed, so stale rows are pruned atomically.
- Verify the summary prints the expected `inserted/updated` counts and `stat anomalies : 0`.
- **SQL views:** `v_match_details`, `v_player_career_stats`, and `v_head_to_head` are standard (non-materialized) PostgreSQL views, so they reflect the new rows immediately — you do **not** need to re-run `scripts/apply_views.py` for data-only updates.

### Step 4 — Refresh chronological Elo (`match_elo`)
Recompute ratings chronologically and upsert any new or affected `match_elo` rows:

```bash
python scripts/compute_elo.py
```

Verify:
- `matches processed` equals the updated `matches` row count
- `match_elo upserted` matches the number of new/affected matches
- Updated held-out `test` split match count and baseline metrics look consistent

### Step 5 — Verify with `pytest`
Run the full unit and live PostgreSQL integration test suite:

```bash
pytest -v
```

This verifies cleaning, reconciliation, loader idempotency, Elo invariants, feature-leakage guards, and live SQL view rules (including excluding `Next Gen ATP Finals` and team events from official ATP singles titles).

---

## 3. When to Re-Run vs. Skip ML Training (`scripts/train_model.py`)

| Scenario | Re-run `scripts/train_model.py`? | Why |
| --- | --- | --- |
| **Incremental matches in `2024–2026+` (for live/app predictions only)** | **Optional (can skip)** | Models are trained on `2002–2021` and tuned on `2022–2023`, so fitted weights are unchanged. `scripts/predict_match.py` and the Streamlit app query fresh Elo, form, serve/return stats, and H2H directly from PostgreSQL at inference time. |
| **Keeping saved metadata & docs in sync after a `2024–2026` refresh** | **Yes** | Refreshes held-out `test` (`2024–2026`) counts and evaluation metrics in `models/atp_match_predictor.metadata.json` so artifacts and documentation match the database exactly. |
| **Any data fix in `2000–2023` or advancing `SplitConfig` (e.g. `2027` season)** | **Yes (required)** | Training or validation rows changed, so model weights and hyperparameter selection must be refit. |

Command when retraining:

```bash
python scripts/train_model.py
```

---

## 4. Reference Example: 2026 Next Gen ATP Finals Refresh

On `2026-12-31`, TennisMyLife's `2026-12-30` export was audited against the existing local `data/raw/tml/2026.csv`:
- **Kept:** `15` clean Next Gen ATP Finals matches (`2026-7696`, `2026-12-09`–`2026-12-13`, Martin Landaluce def. Darwin Blanch) and `1` filled match duration (`minutes=91` on `2026-M-DC-2026-FLS-M-AUT-ESP-01` match `2`).
- **Rejected:** Upstream regressions in the bulk Dec 30 re-export affecting earlier 2026 rows (shifted stat columns in `KOR vs ARG` m2, Munich m1 mislabeled `2026-416` colliding with Rome Masters, `2H` in `loser_ioc`, swapped Kym/Echargui bios, corrupted Davis Cup rankings, and truncated Feb Davis Cup `SvGms`).

| Stage | Command | Observed Result |
| --- | --- | --- |
| Reconcile dry-run | `python scripts/reconcile_data.py --dry-run` | `66,887` players (`0` unresolved), `2,845` live 2026 matches (`+15`), `0` Tier-1 conflicts |
| Write curated CSVs | `python scripts/reconcile_data.py --export-conflicts` | `31` files written to `data/curated/atp/` |
| Load PostgreSQL | `python scripts/load_db.py` | `players`: `66,887` (`2` bio updates), `tournaments`: `3,823` (`+1`), `matches`: `80,803` (`16` inserted/updated), `0` stat anomalies |
| Refresh Elo | `python scripts/compute_elo.py` | `80,803` processed (`80,341` rated, `462` skipped), `match_elo upserted: 15` |
| Verify tests | `pytest -v` | `95 / 95` passed |
| Refresh ML metadata | `python scripts/train_model.py` | Refreshes `models/atp_match_predictor.metadata.json` on `8,799` held-out `2024–2026` test matches |
