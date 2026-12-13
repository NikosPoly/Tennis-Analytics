# Tournament Columns Comparison (`2025` Snapshot)

Paired notebook: `scripts/audit/tournament_columns_comparison.ipynb`  
Scope: `2025` season (`2,944` Sackmann vs. `2,943` TML rows, `141` tournaments), comparing the 6 shared tournament metadata columns (`tourney_id`, `tourney_name`, `surface`, `draw_size`, `tourney_level`, `tourney_date`).

---

## 1. Column-by-Column Findings & Differences

- **`tourney_id` (`141` Sackmann vs. `197` TML, `0` missing):**
  - All `141` events in `2025` are the exact same tournaments once 4 labeling differences are accounted for:
    1. Stripped leading zeros on 3-digit codes (`2025-0301` in Sackmann vs. `2025-301` in TML).
    2. Swapped Davis Cup country order (`AUS-SWE` vs. `SWE-AUS`).
    3. Davis Cup `WG1`/`WG2` Round 1 stage tag (`-M-` in Sackmann vs. `-R1-` in TML).
    4. TML splitting Davis Cup `WG2` (`WG2-PO` and `WG2-R1`) rubbers into separate `tourney_id`s (`-01`..`-05`, 1 row each — `+56` extra IDs).
  - **Preference:** Sackmann's **1 `tourney_id` per Davis Cup tie** is cleaner and easier to work with than per-rubber IDs.

- **`tourney_name` (`141` vs. `141`, `121` exact, `0` missing):**
  - All `141` events match — purely cosmetic tie:
    - `5` non-Davis-Cup formatting/title diffs: `s Hertogenbosch` vs. `'s-Hertogenbosch`, `Tour Finals` vs. `ATP Finals`, `Next Gen Finals` vs. `Next Gen ATP Finals`, `Shanghai Masters` vs. `Shanghai`, `Us Open` vs. `US Open`.
    - `14` Davis Cup country-order swaps (`AUS vs SWE` ↔ `SWE vs AUS`) and `1` country-code diff (`BAR` IOC vs. `BRB` ISO for Barbados).
  - *Implementation note:* If migrating to TML, add `'next gen atp finals'` to the `sql/views.sql` title-exclusion list.

- **`surface` (`3` vs. `3`, `0` missing):**
  - Same values (`Clay`, `Grass`, `Hard`) with row counts fully reconciled (`Clay`: `820` vs. `814`; `Hard`: `1,827` vs. `1,832`; `Grass`: `297` vs. `297`).
  - **2 real disagreements** (`AUT vs FIN` and `CYP vs THA`, `3` matches each): Sackmann says `Clay`, TML says `Hard` — **official Davis Cup site confirms both were `Clay` (Sackmann `2–0` over TML)**.
  - Remaining Hard shift (`+1` United Cup, `−2` `ESA vs ROU`) accounts for the exact `−1` total row diff.

- **`draw_size` (`11` vs. `10`):**
  - **100% identical** on all regular tour brackets (`8`, `28`, `32`, `48`, `56`, `96`, `128`).
  - Only `6` events differ: `Laver Cup` (`12` players in Sackmann vs. `2` teams in TML — convention diff) and `5` Davis Cup `WG2-PO` ties (`16` rows: `4` in Sackmann vs. `<MISSING>` in TML).

- **`tourney_level` (`5` vs. `7`, `0` missing):**
  - **100% agreement** on Grand Slams (`4` `G`), Masters (`9` `M`), Davis Cup (`78` `D`), and ATP Finals (`1` `F`).
  - TML splits Sackmann's `48` `'A'` events cleanly into **`30` ATP 250s**, **`16` ATP 500s**, and **`2` `'A'` events** (`United Cup`, `Laver Cup`).
  - Only `1` other difference across all `141` events: **`Next Gen Finals`** (`F` in Sackmann vs. `A` in TML, so TML's `A = 49` rows = United Cup `25` + Next Gen `15` + Laver Cup `9`, keeping `'F'` strictly for ATP Finals).

- **`tourney_date` (`52` vs. `47`, `0` missing):**
  - Both datasets store `1` date per tournament in `2025` (`0` multi-date tournaments in either; unlike TML `2026` which used per-match dates).
  - **`111 / 141` (`78.7%`) match on the exact same date.**
  - `29 / 30` diffs are `±1–2` days (Sackmann mostly uses actual start day — Wed Masters, Sun starts, Thu/Sat Davis Cup; TML snaps most events to calendar Mon/Fri, except US Open Sun `2025-08-24`).
  - Only `1` outlier `>2` days: `Next Gen Finals` (`2025-12-17` actual Wed start in Sackmann vs. `2025-12-22` Mon after the final in TML, `+5` days).

---

## 2. Anomalies & Discrepancies Found (`2025`)

| # | Event | Source Affected | Anomaly / Discrepancy | Status / Follow-up |
| --- | --- | --- | --- | --- |
| 1 | `Davis Cup QLS R1: AUT vs FIN` (`3` rows) | **TML** | Listed as `Hard` instead of `Clay` | Verified wrong on official Davis Cup site (Sackmann right) |
| 2 | `Davis Cup WG2 PO: CYP vs THA` (`3` rows) | **TML** | Listed as `Hard` instead of `Clay` | Verified wrong on official Davis Cup site (Sackmann right) |
| 3 | `Davis Cup WG2 R1: ESA vs ROU` (`5` vs. `3` rows) | **Sackmann** | Has `5` rows for a tie with only `3` completed singles (`+1` doubles, `+1` unfinished singles) | Inspect exact rows at match level |
| 4 | `United Cup` (`24` vs. `25` rows) | **Sackmann / TML** | `1`-match count mismatch (`24` Sackmann vs. `25` TML) | Inspect exact missing/extra match at match level |
| 5 | `5` Davis Cup `WG2-PO` ties (`16` rows: `MNE-CHN`, `CYP-THA`, `EST-VEN`, `KSA-IRL`, `ZIM-MAR`) | **TML** | `draw_size` is `<MISSING>` (Sackmann has `4`) | Minor; easy to fill or ignore |
| 6 | `Davis Cup WG2` (`25` ties → `81` IDs) | **TML** | Splits each rubber into its own `tourney_id` (`-01`..`-05`; `WG2-PO` uses `01`–`04`, `WG2-R1` uses `01`/`02`/`04` skipping doubles `03`) | Normalize back to 1 ID per tie if using TML |
| 7 | `Next Gen Finals` (`2025-7696`) | **TML** | `tourney_date` is `2025-12-22` (`+5` days after actual `2025-12-17` start) | Negligible impact on chronological ordering |

---

## 3. Provisional Scorecard (`2025` Only)

*Provisional — based on `2025` only (except `indoor` which was audited across `2000–2026`). Subject to revision after checking `2000–2024` and the player/match/stat columns.*

| Column | Provisional Lean | Reason & Open Checks |
| --- | --- | --- |
| `indoor` | **TML** *(only source)* | `~100%` complete on regular tour (`2000–2026`); `2` missing in `Stockholm 2026`, `1` typo in `Copenhagen 2003`, `6,879` missing Davis Cup (`NULL`) |
| `tourney_id` | **Sackmann** | Clean `1` ID per Davis Cup tie; check `United Cup` (`24` vs. `25`) and `ESA vs ROU` (`5` vs. `3`) |
| `tourney_name` | **Sackmann** *(tie / minor)* | Cosmetic tie; Sackmann matches existing `sql/views.sql` conventions |
| `surface` | **Sackmann** | `2–0` on verified `2025` DC diffs; check `2000–2024` too (including Sackmann's `53` `NULL` DC surfaces) |
| `draw_size` | **Sackmann** *(minor)* | `0` missing vs. `16` missing in TML; `Laver Cup` `12` vs. `2` |
| `tourney_level` | **TML** *(clear win)* | Clean `250`/`500` split + `'F'` reserved for ATP Finals; verify consistency back through `2000–2024` |
| `tourney_date` | **Sackmann** *(slight edge)* | Better actual start dates (`Next Gen Finals`, Wed Masters, Sun starts, DC Thu/Sat); check which TML years have per-match dates |
