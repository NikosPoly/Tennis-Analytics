# TML vs. Sackmann Dataset Audit Report (`2000–2026`)

> **Scope:** Strictly read-only, evidence-first comparison of **Jeff Sackmann's ATP archive** (`data/raw/atp/atp_matches_YYYY.csv`, `atp_players.csv`) against **TennisMyLife / TML** (`data/raw/tml/YYYY.csv`) across **27 seasons (`2000–2026`)** — `26` overlapping seasons (`2000–2025`) plus `2026` (where Sackmann mirrors freeze around May 2026 while TML continues live updates).
>
> **Backing reproducible audit notebooks (`scripts/audit/`):**
> - [scripts/audit/indoor_inspection.ipynb](../scripts/audit/indoor_inspection.ipynb) — `indoor` column (`2000–2026`)
> - [scripts/audit/player_audit.ipynb](../scripts/audit/player_audit.ipynb) — players & biographical profiles (`2000–2026`)
> - [scripts/audit/match_overlap_audit.ipynb](../scripts/audit/match_overlap_audit.ipynb) — 1-to-1 match alignment (`2000–2025`)
> - [scripts/audit/columns_full_audit.ipynb](../scripts/audit/columns_full_audit.ipynb) — all remaining column groups (`2000–2025`)
> - [scripts/audit/column_decisions.ipynb](../scripts/audit/column_decisions.ipynb) — complete 49-shared-column comparison, real-diff patterns & `SvGms` ground-truth baseline (`2000–2025`)

---

## 1. Executive Summary

1. **The two archives are almost identical in match coverage and outcomes:** Across **26 seasons (`2000–2025`)**, **`77,847 / 77,850` (`99.996%`)** of Sackmann's rows align 1-to-1 with TML. There are **zero winner disagreements on any played match** and only **`1` reversed walkover** (`2024 Paris Olympics`, where TML is right).
2. **TML is a `99.999%` superset of Sackmann's completed matches (`2000–2025`):** Only **`1` genuine completed match** in Sackmann is missing from TML across 26 years (`2005 Davis Cup G2 PO: GHA vs GEO`), while TML adds **`106` real matches** missing from Sackmann (mostly `2016–2018` Davis Cup ties + `2023 Laver Cup` + `5` tour/United Cup matches).
3. **`100.00%` of `2000–2025` TML players exist in Sackmann's `atp_players.csv`:** All `2,812 / 2,812` players across `2000–2025` match to `atp_players.csv` (the only `4` truly new players across `2000–2026` are `2026` debutants). Unmasking match pairs also revealed **~30 duplicate numeric player IDs inside Sackmann's `atp_players.csv`**, whereas TML's official 4-char ATP IDs assign one unified ID per player.
4. **Each source clearly beats the other on specific column groups — combining them produces a strictly cleaner dataset than either alone:**
   - **TML wins decisively on:** `tourney_level` (`250`/`500` clean back to `2000`, all `7` Olympics labeled `O`, `F` strictly ATP Finals `15/yr`), `tourney_id` (zero leading zeros, zero `2016–2020` `M0xx`/`O16` breaks), `indoor` (`100%` regular-tour coverage after `2` rows in `2026-429`), official 4-char ATP player IDs (`2026+` continuity + zero duplicate IDs), `height` (`+111` players, `0` corrupt values), `minutes` coverage (`+1,837` fills, `0` invalid `<=0`), and serve-math cleanliness (`5` vs. `13` impossible box scores).
   - **Sackmann wins decisively on:** `surface` (`+86` more populated rows, `0` TML-only fills, verified `2–0` on `2025` DC diffs), `w_SvGms`/`l_SvGms` (`522` vs. `75` against match score — TML wrote `0` on `553` completed matches), `tourney_date` strictness (`0` vs. `7` multi-date `tourney_id`s), `hand` (`+255` known hands), exact `dob` + `wikidata_id`, `seed`/`entry` fill rates, and `+481` additional full serve box scores (`2000–2019`).

---

## 2. Schema & Row Coverage (`2000–2026`)

- **Schema:** TML has **`50` columns**; Sackmann has **`49` columns**. The only extra column in TML is **`indoor`** (`'O'` / `'I'`). The other `49` column names are **100% identical** (only column order differs: TML groups `*_rank` and `*_rank_points` with each player block).
- **Row counts (`2000–2025`, 26 overlapping seasons):**
  - Sackmann: **`77,850`** matches
  - TML: **`77,953`** matches (`+103` net rows; `15 / 26` seasons have identical row counts, and `+83` of the `+103` net excess is concentrated in `2016–2018`).
- **`2026` season:** TML (`data/raw/tml/2026.csv`) is live and actively maintained (`2,830` matches at audit time, bringing TML `2000–2026` to **`80,783`** rows); Sackmann mirrors are frozen around May 2026.

---

## 3. Match-to-Match Overlap & Outcomes (`2000–2025`)

| Category (`2000–2025`) | Rows | Key Finding |
| --- | ---: | --- |
| Pass 1 — exact `(year, w_pid, l_pid, norm_score)` (`<=14d`) | `77,481` | `99.526%` of Sackmann |
| Pass 2 — same `(year, w_pid, l_pid)`, score-string diff (`<=14d`) | `261` | `17` formatting-only + `244` genuine score diffs |
| Mirror pairs unmasked (same match, hidden player-ID mismatch) | `104` | `103` exact-score mirrors + `1` (`2022 BIH vs MEX`) with ID + score diff |
| Pass 3 — reversed winner (`A <-> B`, `<=14d`) | `1` | `2024 Paris Olympics` (`Struff` vs. `Moutet` `W/O`) — **TML right** |
| **Total 1-to-1 shared matches** | **`77,847`** | **`99.996%` of Sackmann (`77,847 / 77,850`)** |
| **True Sackmann-only rows** | **`3`** | **`1` real completed match** (`2005 DC GHA vs GEO`), `1` duplicate bug (`2025 ESA vs ROU`), `1` abandoned dead rubber (`2025 ESA vs ROU`) |
| **True TML-only rows** | **`106`** | `95` Davis Cup (`83` in `2016–2018`), `6` `2023 Laver Cup`, `5` tour / United Cup (`2015 Bastad`, `2021 Stuttgart`, `2021 Rome`, `2022 Gijon`, `2025 United Cup`) |

---

## 4. Player Identities & Biographical Profiles (`2000–2026`)

- **Cross-walk coverage (`2,816` distinct TML player IDs across `2000–2026`):**
  - **`2,812 / 2,812` (`100.00%`)** of all `2000–2025` TML players exist in Sackmann's `atp_players.csv` (`2,763` auto-matched + `47` Commit 3 spelling variants + `2` Commit 4 match-verified historical players `T234` and `KH43`).
  - Only **`4`** TML players are absent from `atp_players.csv` — all `4` are brand-new **`2026` debutants** (`1` match each).
- **Father–son disambiguations verified:**
  - `D214` (`Martin Damm`, CZE) → `210013` (`Martin Damm Sr`, `42/42` shared matches) vs. `D0DT` (`Martin Damm`, USA) → `102093`.
  - `MF36` (`Miloslav Mecir`, SVK) → `105080` (`Miloslav Mecir Jr`, `4/4` shared matches) vs. `101036`.
  - Fixing these two eliminates **all** `R` vs. `L` handedness conflicts (`0` across `2,085+` players).
- **Duplicate numeric IDs in Sackmann:** Unmasking the `103` mirror matches exposed ~30 players stored under **two different Sackmann numeric IDs** (e.g., `Martin Landaluce 212021/211776`, `Coleman Wong 209409/208597`, `Daniel Vallejo 209226/118808`, `Catalin Gard 103806/103805`, `Gunawan Trismuwantara 211326/209870`, `Luis Carlos Alvarez 210545/211468`, `Jhonathan Medina-Alvarez 104092/108628`). TML keeps a single official 4-char ATP ID per player.
- **Profile fill complementarity:**
  - **Sackmann adds:** `+255` known `hand` values, exact `dob` (`YYYYMMDD`), `wikidata_id`.
  - **TML adds:** `+111` `height` values, `+79` known `hand` values, 3-decimal `age`, and official 4-char ATP `player_id`s.
  - Heights agree within `<= 1` cm for `97.9%` of overlapping players (only `6` diffs `>= 5` cm; zero corrupt heights outside `140–230` cm in TML).

---

## 5. TML `indoor` Column (`2000–2026`, `80,783` Matches)

- **Clean domain:** Strictly `'O'` (`61,082`, `75.61%`), `'I'` (`12,820`, `15.87%`), and `NULL` (`6,881`, `8.52%`).
- **Regular ATP tour (`G`, `M`, `500`, `250`, `F`, `O`, team cups):** Only **`2` missing rows in 27 years** (`2026-429` Stockholm, where `25` other rows in the same `tourney_id` are `'I'`). Effectively **`100%` complete** after intra-`tourney_id` fill.
- **Davis Cup (`D`):** All remaining `6,879` missing rows belong to `1,909` distinct Davis Cup ties (natural to leave `NULL`, same as unknown DC surfaces).
- **Intra-tournament consistency:** Only `4` mixed `tourney_id`s in 27 years (`2026-429`, `2002-D084`, `2003-D039`, and a 1-row typo in `2003-481` Copenhagen `30` `'I'` vs. `1` `'O'`). Cleanly belongs on `tournaments`.

---

## 6. Per-Column-Group Empirical Scorecard (`2000–2025`, `77,742` Aligned Matches)

| Column Group | Exact / Near Agreement | Missingness & Cross-Fill | Key Structural Difference / Quirks | Stronger Source |
| --- | --- | --- | --- | :---: |
| **`indoor`** | N/A (TML only) | `2` missing non-DC rows in 27 yrs; `6,879` DC `NULL`s | `4` mixed `tourney_id`s in 27 yrs (easily normalized) | **TML** |
| **`tourney_level`** | `100%` on `G`, `M`, `D` | `0` missing in either | TML splits `A` into **`250`** (`30,869`) & **`500`** (`10,262`) all the way back to `2000`, labels all `7` Olympics **`O`** (`447`), and keeps **`F`** strictly ATP Finals (`15/yr` = `390`) | **TML** |
| **`surface`** | `99.96%` (`33` diffs / `9` DC ties) | Sackmann fills `+86`; TML fills `0`; `50` both `NULL` | All `9` disagreements are Davis Cup; Sackmann verified `2–0` in `2025` (`AUT vs FIN`, `CYP vs THA`) | **Sackmann** |
| **`tourney_id`** | Same base IDs (`2021–2025`) | `0` missing in either | Sackmann breaks `2,631` rows in `2016–2020` (`M0xx`/`O16`) + `362` leading-zero IDs; TML consistent `2000–2026` except `52` rows of `2025` DC WG2 split (`-02`..`-04`) | **TML** (collapse `2025` DC split) |
| **`tourney_name`** | Cosmetic only | `0` missing in either | Minor naming/punctuation diffs (`ATP Finals` vs. `Tour Finals`, `Next Gen ATP Finals` vs. `Next Gen Finals`, `Shanghai` vs. `Shanghai Masters`, `BAR` vs. `BRB`) | **Tie** |
| **`draw_size`** | `94.92%` (`3,935` diffs) | Sackmann fills `+14`; TML fills `0` | TML uses real player counts (`28`/`48`/`56`/`96`/`8`) & `2` teams for DC/Laver Cup; Sackmann uses power-of-2 bracket slots (`32`/`64`/`128`/`16`) & player counts (`4`/`12`) | **Tie** (convention) |
| **`tourney_date`** | `97.66%` exact; `100%` within `<=6d` | `0` missing in either | `0` multi-date `tourney_id`s in Sackmann vs. `7` in TML (`2025` Next Gen Finals `+5d` off in TML) | **Sackmann** (slight) |
| **`winner_id` / `loser_id`** | `100%` bridgeable (`2000–2025`) | `0` missing in either | TML uses official 4-char ATP IDs (`2026+` ready, zero split IDs); Sackmann has ~30 duplicate numeric IDs | **TML** |
| **Player profile (`hand`, `ht`, `dob`, `ioc`)** | `0` true `R`/`L` conflicts; `97.9%` `ht` `<=1cm` | Sackmann: `+255` `hand`, exact `dob`, `wikidata_id`; TML: `+111` `ht`, `+79` `hand`, 3-dec `age` | Best when merged across both sources | **Both (merge)** |
| **`score`** | `99.66%` exact (`261` diffs: `17` fmt, `244` real) | `0` / `1` missing | TML has occasional old tiebreak typos (`3-6(4)`, `7-5(0)`); older Sackmann occasionally drops `RET` suffix | **Sackmann** (slight) |
| **`round`** | `99.84%` (`128` diffs) | `0` missing in either | Minor team-cup / RR coding diffs (`RR` vs. `R128`, `ER` vs. `RR`, `BR` vs. `3rd/4th`) | **Sackmann** (slight) |
| **`best_of`** | `99.81%` (`151` diffs) | `0` missing in either | `92` DC (`3` vs. `5`), `47` Next Gen (`3` vs. `5`), `6` Grand Slam (`3` in Sackmann vs. `5` in TML — TML right) | **Tie** (TML right on GS) |
| **`minutes`** | `99.43%` exact when both `>0` | TML fills **`+1,836`** (`0` `<=0`); Sackmann fills `+174` (`59` `<=0`) | TML hardcoded constant `90`/`104` in `2001–2002 Dusseldorf` where Sackmann has true durations | **Sackmann + TML backfill** |
| **`w_SvGms`, `l_SvGms` (`2` cols)** | `99.05%` exact (`701` diffs) | Sackmann `+482`; TML `+122` | Score ground-truth proves **Sackmann `522` vs. TML `75`** — TML wrote `0` on `553` completed matches (`2017` RG, `2018`, `2019`, `2025`) | **Sackmann** |
| **Other `16` Serve / BP stats (`w_*`–`l_*`)** | **`99.77–99.91%`** exact per col | Sackmann fills **`+481`** (`2000–2019`); TML fills **`+122`** (`2020–2025` DC) | **TML cleaner on math invariants:** `3`/`2` bad rows vs. Sackmann `9`/`7` (`0` vs. `4` on `2ndWon + df > svpt - 1stIn`) | **Both (merge + math guard)** |
| **`rank` & `rank_points`** | `99.2–99.6%` exact | Sackmann fills `+96`/`+134`; TML fills `+53`/`+109` | Nearly half of rank diffs (`243/502`) are in `2021` (COVID ranking shifts) | **Tie (cross-backfill)** |
| **`seed` & `entry`** | `seed` `99.995%` (`1` diff each); `entry` `99.8%` | Sackmann higher fill (`+114/+93` `seed`, `+299/+483` `entry`) | Uppercase `entry` (`Alt` → `ALT`) | **Sackmann** |

### 6.1 Complete 49-Shared-Column Verdict Breakdown (`2000–2025`, Excluding `indoor` & `atp_players.csv`)

Backed by [scripts/audit/column_decisions.ipynb](../scripts/audit/column_decisions.ipynb) across all `77,742` aligned matches (after stripping cosmetic naming/formatting noise):

#### 1. Clearly Better in TML (`6` columns)
- **`tourney_level`:** Clean `250` (`30,869`) / `500` (`10,262`) all the way back to `2000`, all `7` Olympics labeled `O` (`447`), and `F` strictly ATP Finals (`15/yr`).
- **`tourney_id`:** Zero leading zeros and zero broken `2016–2020` `M0xx`/`O16` codes (Sackmann breaks `2,631` rows). *Only caveat:* `52` rows of `2025` Davis Cup WG2 per-rubber splits (`-02`..`-04` → easily collapsed to `-01`).
- **`winner_id`, `loser_id`:** Official 4-char ATP IDs (`2026+` compatible, zero duplicate IDs vs. ~30 split players in Sackmann).
- **`minutes`:** `0` invalid `<= 0` rows (vs. Sackmann `61`) and `+1,837` more valid durations (`+173` reverse). *Only caveat:* `2001–2002` Dusseldorf constant `90`/`104` placeholders.
- **`best_of` (slight):** `99.81%` identical; TML fixes `6` Grand Slam rows Sackmann marked `3`.

#### 2. Clearly Better in Sackmann (`10` columns)
- **`surface`:** `+86` more populated rows (`0` TML-only fills); all `33` disagreements are Davis Cup (`9` ties), where Sackmann was verified `2–0` in `2025`.
- **`w_SvGms`, `l_SvGms`:** Ground-truth check against match scores proves **Sackmann `522` vs. TML `75`** — TML wrote `0` for `w_SvGms`/`l_SvGms` on `553` completed matches (including `2017 Roland Garros`, `2018`, `2019`, `2025`) where Sackmann has the exact real counts.
- **`tourney_date` (slight):** `97.66%` exact, `100%` within `<= 5` days; Sackmann has `0` multi-date `tourney_id`s vs. `7` in TML.
- **`winner_seed`, `loser_seed` (slight):** `99.995%` exact (`1` diff each in 26 yrs); Sackmann fills `+114` / `+93` more.
- **`winner_entry`, `loser_entry` (slight):** Once uppercased (`Alt` → `ALT`), only `1` / `4` real diffs in 26 yrs; Sackmann fills `+299` / `+483` more.
- **`score` (slight):** `99.69%` exact; fewer impossible tiebreak typos (`1` vs. `5` in TML).
- **`round` (slight):** `99.84%` exact; slightly cleaner on team-cup knockout rounds (`QF`/`SF`/`F` vs. `RR`).

#### 3. Complementary — Best When Merged / Backfilled (`26` columns)
- **`winner_hand`, `loser_hand` (`2` cols):** Only `2` / `4` real conflicts in 26 yrs; Sackmann has `+439` / `+842` more rows, TML backfills `+82` / `+148` (and uses `NULL` instead of `'U'`).
- **`winner_ht`, `loser_ht` (`2` cols):** Complementary coverage (Sackmann `+153`/`+202`, TML `+98`/`+183`); Sackmann has `6` corrupt values outside `140–230` cm vs. TML `0`; `~6.5%` of rows differ by `~3` cm median (imperial/cm rounding on prolific players).
- **`winner_age`, `loser_age` (`2` cols):** TML has `3`-decimal precision vs. Sackmann's `1`, while Sackmann fills `+57` / `+196` missing rows (or compute cleanly from `tourney_date - dob`).
- **`winner_rank`, `loser_rank`, `winner_rank_points`, `loser_rank_points` (`4` cols):** `99.2–99.6%` exact (median rank diff `1`, half in `2021` COVID shifts); Sackmann fills `+96`/`+134` and TML fills `+53`/`+109`.
- **Remaining `16` Serve / BP stats (`w_ace`, `w_df`, `w_svpt`, `w_1stIn`, `w_1stWon`, `w_2ndWon`, `w_bpSaved`, `w_bpFaced`, and `l_*`):** `99.77%–99.91%` exact match across all 16 columns. TML is cleaner on serve math (`3`/`2` bad rows vs. Sackmann `9`/`7`, `0` `2ndWon + df` violations), while Sackmann fills `+481` older (`2000–2019`) box scores and TML fills `+122` (`2020–2025` Davis Cup).

#### 4. True Ties / Convention-Only (`7` columns)
- **`tourney_name` (`1`):** `99.24%` identical; remaining `594` rows are city/alias names (`Dusseldorf` vs. `World Team Cup`, `Estoril` vs. `Oeiras`, `Santiago` vs. `Vina del Mar`).
- **`draw_size` (`1`):** Pure convention (`28`/`48`/`56`/`96` actual players in TML vs. `32`/`64`/`128` bracket slots in Sackmann; `+14` Sackmann fill).
- **`match_num` (`1`):** Internal row index only; different numbering schemes.
- **`winner_name`, `loser_name` (`2`):** `98.6–98.9%` exact after punctuation/accent stripping; rest are nicknames/middle-name spelling variants.
- **`winner_ioc`, `loser_ioc` (`2`):** `99.6–99.75%` exact after IOC aliases (`LIB`/`LBN`); remaining `193`/`333` rows are nationality switches (`Gabashvili` `RUS`/`GEO`, `Ouahab` `ALG`/`MAR`, `Rojer` `AHO`/`NED`).

#### Two Implementation Paths Supported by This Baseline
- **Path A — Simplicity (Single-Source TML `2000–2026+` + `atp_players.csv` bio enrichment):** One unified match source across all years + `indoor` + `+106` extra matches; guard against TML's `553` `SvGms == 0` rows (set to `NULL` when `svpt > 0`, or backfill from Sackmann) plus the 3 tiny patches (`2025` DC `-02`/`-04` IDs, `2025` DC `surface` ×2, `2022` `Seong Chan Hong` ×3).
- **Path B — Maximum Completeness (TML structural backbone + targeted Sackmann backfill for `2000–2025`):** Keep TML's match universe (`77,953` + `2026+`), `tourney_id`, `tourney_level`, `indoor`, `atp_id`, `minutes`, and `best_of`, and selectively backfill from Sackmann on the exact columns where Sackmann is stronger (`surface`, `w_SvGms`/`l_SvGms`, `+481` older serve box scores, `hand`/`seed`/`entry`/`dob`, `tourney_date`/`score` where needed, plus the `1` `2005` DC match).

---

## 7. Catalog of Confirmed Source-Specific Bugs Caught in This Audit

| Source | Bug / Anomaly Discovered | Scope / Impact |
| --- | --- | --- |
| **Sackmann** | Inverted walkover winner at `2024 Paris Olympics` (`Struff` def. `Moutet` instead of `Moutet` def. `Struff`) | `1` row (`2024`) |
| **Sackmann** | Duplicate match row (`match_num=2` & `3`: `Gabriel Ghetu def. Cesar Cruz`) + unfinished dead rubber (`6-4 3-0 ABD`) in `2025 Davis Cup ESA vs ROU` | `2` rows (`2025`) |
| **Sackmann** | Wrong brother attributed in `2023 Roland Garros` (`Eduardo Nava` instead of `Emilio Nava`) | `1` row (`2023`) |
| **Sackmann** | ~30 real-world players split across **two** numeric IDs in `atp_players.csv` (e.g., `Martin Landaluce`, `Coleman Wong`, `Daniel Vallejo`) | ~`100` historical rows |
| **Sackmann** | `13` impossible serve box scores (`4` `2ndWon + df > svpt - 1stIn`, `9` `svpt == 0` non-W/O) + `59` `minutes <= 0` + `6` Grand Slam rows with `best_of = 3` | `78` rows (`2000–2025`) |
| **Sackmann** | Missing `106` real matches (`83` `2016–2018` Davis Cup ties, `6` `2023 Laver Cup`, `2025 United Cup` `Shevchenko def. Masur`, etc.) | `106` rows (`2000–2025`) |
| **Sackmann** | Lumps `2000–2021` Olympics (`384` rows) into `A`, mixes `250`/`500` into `A`, and breaks `2016–2020` `tourney_id`s with `M0xx`/`O16` codes (`2,631` rows) + `362` leading-zero IDs | `42,000+` rows |
| **TML** | Wrote `0` for `w_SvGms` and `l_SvGms` on `553` completed matches (e.g., `2017 Roland Garros`, `2018`, `2019`, `2025`) where Sackmann has the exact real counts (`522` vs. `75` vs. match score) | `553` rows |
| **TML** | Wrong player attributed in `2022 Davis Cup Finals RR` (`W857 Tung-Lin Wu (TPE)` instead of `Seong Chan Hong (KOR)`) | `3` rows (`2022`) |
| **TML** | Mislabeled `surface = Hard` instead of `Clay` on `2025` DC ties (`AUT vs FIN`, `CYP vs THA`) and `86` missing DC surfaces present in Sackmann | `9` DC ties / `86` NULLs |
| **TML** | Splits `2025` Davis Cup WG2 ties into separate `tourney_id`s per rubber (`-01`..`-05`) and leaves `16` WG2-PO `draw_size` rows NULL | `2025` DC WG2 |
| **TML** | Constant placeholder `minutes` (`90` / `104`) on `2001–2002 Dusseldorf` | `~50` rows (`2001–2002`) |
| **TML** | Impossible tiebreak annotations in older `score` strings (`3-6(4)`, `7-5(0)`, `4-6(5)`) and `1` missing `2005` DC match (`GHA vs GEO`) | Small set of pre-2010 rows |
| **TML** | `2025` Next Gen ATP Finals `tourney_date` shifted `+5d` (`20251222` vs. `20251217`), plus `7` multi-date `tourney_id`s over 26 years | Minor date shifts |

---

## 8. Milestone 7.5 Strategy Notes (In Progress)

### 8.1 Players (`atp_players.csv` + TML Enrichment)
- **Biographical base:** Keep Sackmann's `atp_players.csv` as the master biographical baseline (preserves exact `dob`, `wikidata_id`, and `+255` known `hand` values).
- **Enrich from TML:**
  - Attach TML's official 4-char ATP ID (`atp_id`, e.g., `D643`, `S0AG`) to each matched player so `2026+` TML matches join seamlessly with `2000–2025` history.
  - Backfill missing Sackmann profile fields from TML (`+111` `height`, `+79` `hand`) without overwriting valid Sackmann values.
  - Append any new players appearing in TML that are not in `atp_players.csv` (`4` debutants so far in `2026`, plus future `2026+` newcomers).
- **Identity cleanup:** Apply the verified Commit 3–4 cross-walk overrides (including the `2` father–son fixes `D214`/`MF36`) and collapse Sackmann's ~30 duplicate numeric player IDs (e.g., `Martin Landaluce`, `Coleman Wong`, `Daniel Vallejo`) to a single canonical player identity.

### 8.2 Reconciled `2000–2025` Dataset + `2026+` TML Pipeline
- **Two-era design:**
  - **`2000–2025` (reconciled historical dataset):** Build a single clean, reproducible dataset derived from **both** Sackmann and TML (never modifying `data/raw/`), checking and validating **every column group step by step** before locking each rule in:
    1. **Match universe:** Start from the deduplicated union of real completed/recorded matches (`77,847` shared + `106` TML-only + `1` Sackmann-only `2005` DC match; drop Sackmann's `2025 ESA vs ROU` duplicate row and patch the `2024 Paris Olympics` inverted walkover + the `2` single-source player misattributions).
    2. **Column-by-column selection & backfill:** Apply the empirical winners from Section 6 one column group at a time (e.g., TML `tourney_level` + `indoor`; Sackmann `surface` + Davis Cup `tourney_id` style + `tourney_date`; Sackmann `minutes` with TML `>0` backfill; merged `18` serve stats with math-invariant guard; cross-backfilled `rank`/`rank_points`/`seed`/`entry`).
  - **`2026+` (live TML feed):** Ingest directly from TML (`data/raw/tml/2026.csv` onward) into the exact same normalized schema (`indoor`, `250`/`500`/`O` levels, normalized Davis Cup `tourney_id`s, and the shared player identity table from Section 8.1).

---

## Attribution

- **Jeff Sackmann (`tennis_atp`):** Match and player data used under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
- **TennisMyLife (`stats.tennismylife.org`):** ATP match archives used for non-commercial personal research and analytics.
