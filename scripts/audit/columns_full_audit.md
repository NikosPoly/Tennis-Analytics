# Full Remaining Column-Group Audit (`2000–2025`)

Read-only comparison of all remaining shared column groups across **26 overlapping seasons (`2000–2025`)** on the **`77,742`** 1-to-1 aligned matches (`99.861%` of Sackmann), backed by `scripts/audit/columns_full_audit.ipynb`.

---

## 1. Tournament Metadata (`2000–2025`)

### `surface`
- **Agreement:** `77,573 / 77,606` (`99.96%`) identical where both populated.
- **Disagreements:** Only **`33` rows across `9` events** in 26 years — **all `9` are Davis Cup ties** (`2000` ×3, `2002` ×1, `2009` ×2, `2014` ×1, `2025` ×2 where Sackmann was verified `2–0` over TML).
- **Coverage:** Sackmann populates **`86` rows** where TML is `NULL`; TML populates **`0` rows** where Sackmann is `NULL`; `50` rows are missing in both.
- **Verdict:** **Sackmann wins clearly** (higher coverage + verified cleaner on Davis Cup).

### `tourney_level`
- **TML's `250` / `500` split works across all 26 seasons (`2000–2025`):**
  - Splits Sackmann's `42,223` `A` rows cleanly into **`250` (`30,869`)**, **`500` (`10,262`)**, **`A` (`693` — team/special events like Laver Cup, United Cup, ATP Cup, World Team Cup)**, **`O` (`384`)**, and **`F` (`15`)**.
- **Olympics (`O`):** TML cleanly labels **all 7 Olympic Games (`2000, 2004, 2008, 2012, 2016, 2021, 2024` = `447` rows)** as `O`, whereas Sackmann only labeled `2024` (`63` rows) as `O` and lumped the prior 6 Olympics (`384` rows) into `A`.
- **ATP Finals (`F`):** TML has **exactly `15` rows per season for all 26 years (`390` total)** — keeping `F` strictly for ATP Finals (moving `92` Next Gen ATP Finals rows to `A`, and moving `15` ATP Finals rows out of Sackmann's `A` into `F`).
- **Grand Slams (`G`, `13,080`), Masters (`M`, `14,773`), Davis Cup (`D`, `7,136`):** `100%` identical between sources.
- **Verdict:** **TML wins by a landslide.**

### `draw_size`
- **Agreement:** `73,793` (`94.92%`) exact; `3,935` diffs (`14` Sackmann-only populated, `0` TML-only, `0` missing in both).
- **Why they differ:** Structural convention — TML records **actual player count** (`28`, `56`, `96`, `48`, `8`) while Sackmann rounds up to **power-of-2 bracket slots** (`32`, `64`, `128`, `16`). On Davis Cup (`131` rows) and team cups (`35` rows), TML records `2` (teams) vs. Sackmann `4`/`8`/`12` (players).

### `tourney_date`
- **Gap `|tml - sack|`:** `75,926` (`97.66%`) exact (`0d`), `1,689` (`2.17%`) `1–2d`, `127` (`0.16%`) `3–6d`, **`0`** `>= 7d`.
- **Intra-tournament consistency (`tourney_ids` with `> 1` distinct date across `2000–2025`):** Sackmann = **`0`**, TML = **`7`**. Both use tournament-level dates (not per-match dates), with Sackmann strictly 1-date-per-tournament.

---

## 2. Match Context (`2000–2025`)

| Column | Exact Agreement | Diffs | Missing (Sack / TML) | Notes |
| --- | ---: | ---: | :---: | --- |
| `round` | `77,614` (`99.84%`) | `128` | `0 / 0` | Diffs are `RR` vs. `R128` (`72`), `ER` vs. `RR` (`32`), team-cup knockout rounds (`19`), `BR` vs. `3rd/4th` (`2`). |
| `best_of` | `77,591` (`99.81%`) | `151` | `0 / 0` | `92` Davis Cup (`3` vs. `5`), `47` `F` (`3` vs. `5`, Next Gen Bo5 sets), `6` Grand Slam (`3` in Sackmann vs. `5` in TML — TML right), `6` other. |
| `minutes` (`> 0`) | `68,641 / 69,035` (`99.43%`) | `394` (`150` `1–5m`, `244` `>5m`) | `8,474` NULL + `59` `<=0` / `6,871` NULL + `0` `<=0` | **TML fills `+1,836` missing/invalid Sackmann durations** (`+174` reverse). However, TML hardcoded constant durations (`90` / `104`) for all matches in `2001–2002 Dusseldorf`, where Sackmann has true durations (`58–159` min). Extreme `>450m`: Sackmann `3`, TML `1`. |

---

## 3. Serve & Break-Point Stats (All 18 `w_*`/`l_*` Columns, `2000–2025`)

### Coverage & Cross-Source Backfill
- **Full 18 stats in BOTH:** `70,579` (`90.79%`)
- **Full 18 ONLY in Sackmann:** **`+481`** (`406` in `A`, `56` in `F`, `9` in `M`, `8` in `G`, `2` in `D` — mostly `2000–2019`)
- **Full 18 ONLY in TML:** **`+122`** (`96` in `D` Davis Cup, `23` in `A`, `2` in `F`, `1` in `G` — mostly `2020–2025`: `81`)
- **Missing in BOTH:** `6,560` (`5,700` are Davis Cup; only `46` Grand Slams and `160` Masters across 26 years)
- **Partial rows (some but not all 18):** Sackmann `2`, TML `1`.
- **Takeaway:** Combining both recovers **`+603` complete box scores** (`481` from Sackmann + `122` from TML).

### Impossible Box-Score Math Checks (`9` Rules)

| Math Invariant | Sackmann Bad | TML Bad | Bad in Both | Only Sackmann Bad | Only TML Bad |
| --- | ---: | ---: | ---: | ---: | ---: |
| `1stIn > svpt` | `0` | `0` | `0` | `0` | `0` |
| `1stWon > 1stIn` | `0` | `0` | `0` | `0` | `0` |
| `2ndWon > (svpt - 1stIn)` | `1` | `0` | `0` | `1` | `0` |
| `df > (svpt - 1stIn)` | `0` | `0` | `0` | `0` | `0` |
| `2ndWon + df > (svpt - 1stIn)` | `4` | `0` | `0` | `4` | `0` |
| `bpSaved > bpFaced` | `0` | `0` | `0` | `0` | `0` |
| `ace > (1stWon + 2ndWon)` | `0` | `0` | `0` | `0` | `0` |
| Any negative (`< 0`) | `0` | `0` | `0` | `0` | `0` |
| `svpt == 0` (non-walkover) | `9` | `5` | `4` | `5` | `1` |
| **Union (any anomaly)** | **`13`** | **`5`** | **`4`** | **`9`** | **`1`** |

- **Empirical surprise:** Both datasets are extraordinarily clean on serve math, and **TML actually has fewer impossible box scores than Sackmann** (`5` vs. `13` total; **`0` vs. `4`** on the `2ndWon + df > svpt - 1stIn` invariant)!

### Exact Value Agreement (`70,579` Matches with All 18 Stats in Both)
- **`69,618 / 70,579` (`98.64%`) have all 18 columns 100% identical.**
- Only **`961` matches (`1.36%`)** differ in `>= 1` column:
  - Dominated by `w_SvGms` (`674`, `0.955%`) and `l_SvGms` (`662`, `0.938%`), heavily concentrated in `2017` (`382`), `2019` (`182`), `2018` (`169`), and `2025` (`133`).
  - All other 16 serve/BP columns (`ace`, `df`, `svpt`, `1stIn`, `1stWon`, `2ndWon`, `bpSaved`, `bpFaced`) agree on **`99.77%–99.91%`** of matches.

---

## 4. Match-Time Player Snapshots (`2000–2025`)

| Column | Tolerance | Both Populated | Only Sackmann | Only TML | Both NULL | Exact / Within Tol | Diffs |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `winner_rank` | `0` | `77,113` | `96` | `53` | `480` | `76,611` (`99.35%`) | `502` |
| `loser_rank` | `0` | `76,165` | `134` | `109` | `1,334` | `75,566` (`99.21%`) | `599` |
| `winner_rank_points` | `0` | `77,113` | `96` | `53` | `480` | `76,771` (`99.56%`) | `342` |
| `loser_rank_points` | `0` | `76,165` | `134` | `109` | `1,334` | `75,871` (`99.61%`) | `294` |
| `winner_age` | `0.1` yr | `77,683` | `57` | `2` | `0` | `76,402` (`98.35%`) | `1,281` |
| `loser_age` | `0.1` yr | `77,541` | `196` | `5` | `0` | `76,323` (`98.43%`) | `1,218` |
| `winner_seed` | exact | `32,232` | `114` | `16` | `45,380` | `32,231` (`99.997%`) | `1` |
| `loser_seed` | exact | `17,875` | `93` | `15` | `59,759` | `17,874` (`99.994%`) | `1` |
| `winner_entry` | exact | `9,687` | `299` | `25` | `67,731` | `9,666` (`99.78%`) | `21` |
| `loser_entry` | exact | `15,639` | `483` | `31` | `61,589` | `15,617` (`99.86%`) | `22` |

- **Rank diffs (`502` on winner):** Almost half (`243 / 502`) occur in **`2021`** (COVID ranking/calendar shifts); `243` coincide with a `tourney_date` shift (`>= 1d`) and `259` occur on the same date.
- **Seed:** Virtually `100%` identical (`1` diff each in 26 years); Sackmann has slightly higher coverage (`+114` / `+93`).
- **Entry:** Virtually identical once normalized to uppercase (`Alt` in Sackmann → `ALT` in TML); Sackmann has noticeably higher fill (`+299` winner / `+483` loser, mostly `Q` and `WC`).
