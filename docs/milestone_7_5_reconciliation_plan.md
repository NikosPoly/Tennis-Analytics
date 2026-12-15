# Milestone 7.5 — Reconciled Dataset Column Plan (`2000–2026+`)

> **Purpose:** Actionable 50-column reconciliation blueprint for Milestone 7.5 — specifies which source (**Sackmann** vs. **TML**) owns each column, cross-backfill rules, player/nationality history handling, and explicit conflict logging. Backed by [tml_vs_sackmann_audit.md](tml_vs_sackmann_audit.md), the verified ground-truth resolutions in [conflict_resolution_log.md](conflict_resolution_log.md), and the 4 audit notebooks under `scripts/audit/`.

---

## 1. Core Rules

1. **Two-era pipeline (raw files stay untouched in `data/raw/`):**
   - **`2000–2025`:** Reconciled union of real matches (`77,847` shared + `106` TML-only + `1` Sackmann-only `2005` DC match; drop Sackmann's duplicate `2025 ESA vs ROU` row; fix `2024 Paris Olympics` walkover, `2023 RG` `Emilio Nava`, `2022 DC` `Seong Chan Hong`).
   - **`2026+`:** Live TML ingestion into the exact same normalized schema.
2. **Universal cross-backfill:** Whenever the primary source is `NULL` or invalid, fill from the secondary source if valid (never overwrite a valid primary value).
3. **Log every real disagreement (no silent guessing):** Whenever Sackmann and TML both have valid values that genuinely disagree (beyond cosmetic naming/formatting), export them to a **conflicts report** for ground-truth verification and patch overrides — do not assume which source is right in advance.

---

## 2. Players Table (`players`)

- **Base:** Sackmann's `atp_players.csv` (keeps exact `dob`, `wikidata_id`, and `+255` known `hand` values).
- **TML enrichment:** Attach TML's official 4-char ATP ID (`atp_id`), backfill missing `height`/`hand`, append `2026+` debutants, and collapse Sackmann's ~30 duplicate numeric IDs (plus father–son fixes `D214`/`MF36`) to one canonical player identity.
- **Nationality & country switches:**
  - `ioc` = player's **current** official IOC/ATP 3-letter code.
  - `country_history` = preserves nationality switches when applicable, e.g. `"GER (2000–2013), POL (2014–2025)"` (or just `"GER"` for players who never switched). *(Verify during build whether switch years exist per match in raw CSVs or need a small curated map for the ~15–20 switchers.)*

---

## 3. All 50 Match Columns — Planned Source & Rules

### Source-Exclusive (`1` column)

| Column | Planned Primary | Backfill / Rule |
| --- | :---: | --- |
| `indoor` | **TML** | Fill `2` missing rows in `2026-429` (`'I'`), fix `2003-481` `1`-row typo (`'I'`); leave unknown Davis Cup ties `NULL`. |

### 1. Clearly Better in TML (`6` columns)

| Column(s) | Planned Primary | Backfill / Conflict Rule |
| --- | :---: | --- |
| `tourney_level` | **TML** | Clean `250`/`500` back to `2000`, all `7` Olympics `O`, `F` strictly ATP Finals (`15/yr`). |
| `tourney_id` | **TML** | Zero leading zeros, no `2016–2020` `M0xx`/`O16` breaks. **Exception:** collapse TML's per-rubber split Davis Cup IDs (`2025` WG2 `-02`..`-05`) into `1` tie ID (`-01`, Sackmann style). |
| `winner_id`, `loser_id` | **TML** | Official 4-char ATP IDs (`2026+` ready, zero split player IDs). |
| `minutes` | **TML** | `0` invalid `<=0` rows, `+1,837` fills; backfill from Sackmann (`>0`) & **log real diffs** (catches `2001–2002` Dusseldorf `90`/`104` placeholders). |
| `best_of` | **TML** | Fixes `6` Grand Slam `best_of=3` rows in Sackmann; **log real diffs** (Davis Cup / Next Gen). |

### 2. Clearly Better in Sackmann (`10` columns)

| Column(s) | Planned Primary | Backfill / Conflict Rule |
| --- | :---: | --- |
| `surface` | **Sackmann** | `+86` more populated rows; TML backfill if missing; **log all `33` real DC disagreements** for verification. |
| `w_SvGms`, `l_SvGms` | **Sackmann** | Verified `522` vs. `75` against match scores (TML wrote `0` on `553` completed matches); backfill from TML only when `>0` and consistent with score. |
| `tourney_date` | **Sackmann** | `0` multi-date `tourney_id`s vs. `7` in TML; TML backfill on TML-only/`2026+`; **log real diffs**. |
| `score` | **Sackmann** | Fewer impossible tiebreak typos (`1` vs. `5`); TML backfill; **log real diffs** (`242` non-formatting diffs, incl. missing `RET` tags). |
| `round` | **Sackmann** | Cleaner on team-cup knockout rounds (`QF`/`SF`/`F`); TML backfill; **log real diffs** (`128`). |
| `winner_seed`, `loser_seed` | **Sackmann** | Keep (`NULL` = unseeded, zero-leakage pre-match context); `99.995%` exact; TML backfill; log `1`/`1` diff. |
| `winner_entry`, `loser_entry` | **Sackmann** | Keep (`NULL` = Direct Acceptance); uppercase (`Alt` → `ALT`); TML backfill; log `1`/`4` diffs. |

### 3. Complementary — Merged / Cross-Backfilled (`26` columns)

| Column(s) | Planned Primary | Backfill / Conflict Rule |
| --- | :---: | --- |
| `winner_hand`, `loser_hand` (`2`) | **Sackmann** | Treat `'U'` as `NULL`; **cross-backfill** with TML (`+82`/`+148`); **log real conflicts** (`2`/`4` match rows). |
| `winner_ht`, `loser_ht` (`2`) | **TML** | Zero corrupt values outside `140–230` cm; format as clean integer `cm` (Sackmann style); **backfill from Sackmann** (`140–230` cm validated); **log real diffs**. |
| `winner_age`, `loser_age` (`2`) | **Sackmann** (`1` dec) | Prefer 1-decimal format (e.g., `22.5`), backfill from TML (1 dec). **Tolerance rule:** accept `floor_1dec(tml)` or `ceil_1dec(tml)` (e.g., `22.568` → `22.5` or `22.6` OK; `22.7` flagged & logged). |
| `winner_rank`, `loser_rank`, `winner_rank_points`, `loser_rank_points` (`4`) | **TML** *(when equal)* | **Cross-backfill** both ways (`+96`/`+134` from Sackmann, `+53`/`+109` from TML); **log real disagreements** (`502`/`599` rank diffs, half in `2021`) for ground-truth check. |
| Other `16` Serve / BP stats (`w_ace`–`w_bpFaced`, `l_ace`–`l_bpFaced`) | **TML** | `99.77–99.91%` exact; cleaner serve math (`0` `2ndWon+df` violations); **backfill `+481` older box scores from Sackmann** (guarded by serve-math checks); **log real disagreements**. |

### 4. True Ties / Convention-Only (`7` columns)

| Column(s) | Planned Rule |
| --- | --- |
| `tourney_name` (`1`) | Prefer whichever is **closer to the official ATP tournament name** (generally TML: `ATP Finals`, `Next Gen ATP Finals`, `'s-Hertogenbosch`; normalize casing like `Us Open` → `US Open`). |
| `draw_size` (`1`) | **TML** (actual player count `28`/`48`/`56`/`96`) + **Sackmann backfill** (`+14` missing rows). |
| `winner_name`, `loser_name` (`2`) | Prefer whichever is **closer to the official ATP tour player name** (generally TML). |
| `winner_ioc`, `loser_ioc` (`2`) | Use **official modern IOC/ATP 3-letter codes** (`LBN`, `ROU`, `SRB`, etc.) + `country_history` in `players` for nationality switchers. |
| `match_num` (`1`) | Internal index per `tourney_id` (only used for deterministic `match_uid`). |

---

## 4. Milestone 7.5a Implementation & Verified Curated Outputs *(Complete)*

All three initial open checks are resolved and implemented on `feat/reconcile-atp-dataset` (raw files in `data/raw/` remain untouched):

1. **`2026` TML Davis Cup split IDs:** Confirmed `0` split IDs in `2026.csv` (`64` collapsed across `2000–2025` via regex covering `2025+` automatically).
2. **Nationality switchers & `country_history`:** Automated chronological switch-year detection from match-level IOCs plus `23` verified switches / dual tour-DC histories locked in `COUNTRY_SWITCH_HISTORY` (`src/tennis_analytics/reconcile_overrides.py`).
3. **Ground-truth conflict review:** All `217` player conflicts and all high-impact Tier-1 match categories (`surface`, `seed`, `entry`, `hand`, `tourney_date >= 4d`, `minutes >= 30m`, `best_of`, `round`, `age >= 0.5y`, `score`) verified and logged in [conflict_resolution_log.md](conflict_resolution_log.md).

### Reproducing the Curated Dataset (`data/curated/atp/`, git-ignored)

```bash
# Preview reconciliation counts without writing files
python scripts/reconcile_data.py --dry-run

# Generate curated CSVs + transparent conflict audit CSVs (idempotent, ~30s)
python scripts/reconcile_data.py --export-conflicts
```

| Output Path | Contents | Verified Final Count |
| --- | --- | --- |
| `data/curated/atp/atp_players.csv` | Curated player registry (`player_id`, `atp_id`, `country_history`, verified bio overrides) | **`66,887`** rows (`2,810/2,814` matched, `4` 2026 debutants, `29` Sackmann dups merged) |
| `data/curated/atp/atp_matches_2000.csv` – `2025.csv` | Reconciled 50-column union (`26` seasons) | **`77,958`** matches (`77,842` aligned 1-to-1, `111` TML-only, `5` Sackmann-only, `0` reversals) |
| `data/curated/atp/atp_matches_2026.csv` | Normalized 50-column live TML (`1` season) | **`2,830`** matches (`2` `indoor` propagated in `2026-429`, `0` Tier-1 conflicts) |
| `data/curated/atp/conflicts/*.csv` | Auto-generated audit CSVs (`player_conflicts`, `match_conflicts_tier1`, `match_conflicts_tier2`) | **`0`** unresolved player conflicts; **`410`** verified-primary Tier-1 residuals; `8,205` Tier-2 |

**Total curated ATP singles dataset (`2000–2026`):** **`66,887` players** and **`80,788` matches** across `27` seasons.

*Next step (**Milestone 7.5b**): migrate PostgreSQL (`sql/schema.sql`, `sql/views.sql`, `loader.py`), recompute `match_elo`, retrain the match predictor, and update Streamlit + `README.md` to run natively on `data/curated/atp/`.*
