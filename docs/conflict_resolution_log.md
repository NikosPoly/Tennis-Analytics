# Milestone 7.5a — Verified Conflict Resolution Log (`2000–2026`)

> **Purpose:** Records every ground-truth verification and source-accuracy tally from reviewing the exported conflicts (`player_conflicts.csv` and `match_conflicts_tier1.csv`). Every decision logged here maps directly to declarative entries in `src/tennis_analytics/reconcile_overrides.py`.

---

## Group 1: Player Profile Conflicts (`atp_players.csv`)

### Ground-Truth Scorecard (Group 1 — Players)

| Category | Verified Count | TML Right | Sackmann Right | Both Off | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| **Hand (`R` / `L` / `A`)** | `1` | `1` | `0` | `0` | Official ATP Tour listing (`A`) |
| **Date of Birth (`> 1 yr` diff)** | `8` | `4` | `3` | `1` | `Y039` Yu Zhang: Sackmann wrong person (`2002`), TML ~5m off |
| **Height (`>= 5 cm` diff)** | `16` | `15` | `1` | `0` | Only `AD23` Oliver Anderson (`175 cm`) was Sackmann; `1–3 cm` rounding (`161` players) trusts TML |
| **IOC (single-country errors)** | `7` | `5` | `2` | `0` | Excludes `19` real switches, `4` dual tour/DC players, and `1` ISO alias (`SVN → SLO`) |
| **Group 1 Total (clear single-winner checks)** | **`32`** | **`25`** | **`6`** | **`1`** | **TML `78.1%` vs. Sackmann `18.8%` (`3.1%` both off)** |

---

### 1A. Hand (`1` player) & Date of Birth (`8` players)

| `atp_id` | `player_id` | Player | Field | Sackmann | TML (est.) | Verified Value | Winner | Note |
| --- | ---: | --- | :---: | :---: | :---: | :---: | :---: | --- |
| `J344` | `104856` | Min-Hyeok Cho | `hand` | `R` | `A` | **`A`** | **TML / ATP** | Official ATP Tour lists ambidextrous (`A`) |
| `T133` | `101495` | Miguel Tobon (Sr) | `dob` | `2006-06-19` | `1968-06-22` | **`19680622`** | **TML** | Sackmann overwrote father's row (`Q3313008`, played 2001) with son's DOB (`2006`) |
| `Y039` | `102772` | Yu Zhang | `dob` | `2002-08-22` | `1976-04-12` | **`19760926`** | **Both off** | Sackmann overwrote with unrelated 2002 namesake; TML off ~5 months from Sep 26, 1976 |
| `K741` | `108896` | Shahzad Khan | `dob` | `1986-12-04` | `1978-11-01` | **`19861204`** | **Sackmann** | — |
| `I189` | `108699` | Nodar Itonishvili | `dob` | `1984-11-14` | `1987-11-14` | **`19871114`** | **TML** | — |
| `R808` | `104942` | Roman Recarte | `dob` | `1987-06-07` | `1985-04-01` | **`19870607`** | **Sackmann** | — |
| `F640` | `108956` | Jesus Francisco Felix | `dob` | `1980-04-09` | `1982-04-09` | **`19820409`** | **TML** | — |
| `M579` | `102549` | Rolandas Murashka | `dob` | `1975-03-02` | `1973-03-13` | **`19730313`** | **TML** | — |
| `104421` | `104421` | Martin Vilarrubi | `dob` | `1984-09-02` | `1983-05-30` | **`19840902`** | **Sackmann** | — |

---

### 1B. Height (`16` large disagreements `>= 5 cm` + policy for `1–3 cm`)

- **Policy for `1–3 cm` diffs (`161` players):** Trust **TML** across the board (`69/71` of `1 cm` diffs are `190` vs `191` imperial rounding of `6'3"`, and TML won `15–1` on large `>= 5 cm` discrepancies).

| # | `atp_id` | `player_id` | Player | Sackmann (cm) | TML (cm) | Verified (cm) | Winner | Note |
| ---: | --- | ---: | --- | :---: | :---: | :---: | :---: | --- |
| 1 | `HA28` | `106110` | Filip Horansky | `175` | `191` | **`191`** | **TML** | `16 cm` diff |
| 2 | `B0NO` | `210464` | Darwin Blanch | `185` | `193` | **`193`** | **TML** | `8 cm` diff |
| 3 | `S681` | `102642` | Cyril Saulnier | `190` | `183` | **`183`** | **TML** | `7 cm` diff |
| 4 | `MF36` | `105080` | Miloslav Mecir (Jr) | `190` | `196` | **`196`** | **TML** | Sackmann copied father's (`M052`, `101036`) `190 cm` onto son |
| 5 | `AD23` | `117352` | Oliver Anderson | `175` | `169` | **`175`** | **Sackmann** | Only large height where Sackmann was right |
| 6 | `B837` | `104571` | Marcos Baghdatis | `183` | `178` | **`178`** | **TML** | — |
| 7 | `A202` | `101885` | Wayne Arthurs | `190` | `185` | **`185`** | **TML** | — |
| 8 | `B0CD` | `202385` | Jenson Brooksby | `188` | `193` | **`193`** | **TML** | — |
| 9 | `C813` | `104251` | Ti Chen | `183` | `178` | **`178`** | **TML** | — |
| 10 | `M776` | `103455` | Michal Mertinak | `180` | `185` | **`185`** | **TML** | — |
| 11 | `K964` | `105454` | Brydan Klein | `183` | `188` | **`188`** | **TML** | — |
| 12 | `E152` | `102968` | Jonathan Erlich | `180` | `175` | **`175`** | **TML** | — |
| 13 | `LE01` | `117353` | Duckhee Lee | `175` | `170` | **`170`** | **TML** | — |
| 14 | `GB42` | `105826` | Alejandro Gomez | `188` | `183` | **`183`** | **TML** | — |
| 15 | `M538` | `102554` | Diego Moyano | `175` | `180` | **`180`** | **TML** | — |
| 16 | `D0JI` | `211768` | Manas Dhamne | `188` | `183` | **`183`** | **TML** | — |

---

### 1C. Nationality (`ioc`) & `country_history` (`31` players)

- **General pattern:** Sackmann typically retains a player's **earliest** nation while TML updates to their **latest/current** nation — though both sources had single-country mistakes (`5` Sackmann, `2` TML) and `5` switches where Sackmann actually held the final country (`A006`, `C995`, `M690`, `ME73`, `N246`). Storing both `ioc` (verified final) and `country_history` preserves full career nationality without data loss.
- **Cosmetic ISO-3 alias added to `IOC_CODE_ALIASES`:** `S1AJ` Ziga Sesko (`SVN → SLO`, Slovenia).

| # | `atp_id` | `player_id` | Player | Sackmann | TML | Final `ioc` | `country_history` | Category / Note |
| ---: | --- | ---: | --- | :---: | :---: | :---: | --- | --- |
| 1 | `G681` | `104559` | Teymuraz Gabashvili | `RUS` | `GEO` | **`RUS`** | `RUS` | **Sackmann right** — born in GEO, played entire career for RUS (`316` matches) |
| 2 | `O207` | `104467` | Lamine Ouahab | `ALG` | `MAR` | **`MAR`** | `ALG (2002-2013), MAR (2014-2022)` | Real switch |
| 3 | `A006` | `101086` | Ronald Agenor | `USA` | `HAI` | **`USA`** | `HAI (1983-2002), USA (2006-2012)` | Real switch (Sackmann has final `USA`) |
| 4 | `R628` | `104397` | Laurent Recouderc | `FRA` | `AND` | **`AND`** | `FRA (2003-2014), AND (2015+)` | Real switch |
| 5 | `K964` | `105454` | Brydan Klein | `AUS` | `GBR` | **`GBR`** | `AUS (2005-2013), GBR (2013-2022)` | Real switch |
| 6 | `R704` | `104816` | Karan Rastogi | `IND` | `HKG` | **`HKG`** | `IND, HKG` | Real switch (`IND → HKG`) |
| 7 | `W272` | `103339` | Wesley Whitehouse | `RSA` | `NZL` | **`NZL`** | `RSA, NZL` | Real switch (`RSA → NZL`) |
| 8 | `GB61` | `105634` | Viktor Galovic | `ITA` | `CRO` | **`CRO`** | `ITA, CRO` | Real switch (`ITA → CRO`) |
| 9 | `SF48` | `104863` | Olivier Sajous | `HAI` | `USA` | **`USA`** | `HAI, USA` | Real switch (`HAI → USA`) |
| 10 | `B0D6` | `207220` | Taha Baadi | `CAN` | `MAR` | **`MAR`** | `CAN, MAR` | Real switch (`CAN → MAR`) |
| 11 | `TC00` | `105372` | Issam Haitham Taweel | `SYR` | `EGY` | **`EGY`** | `SYR, EGY` | Real switch (`SYR → EGY`) |
| 12 | `C995` | `108735` | Rares Cuzdriorean | `CYP` | `ROU` | **`CYP`** | `ROU, CYP` | Real switch (`ROU → CYP`; Sackmann has final `CYP`) |
| 13 | `K479` | `118053` | Ognian Kolev | `BUL` | `HKG` | **`HKG`** | `BUL, HKG` | Real switch (`BUL → HKG`) |
| 14 | `T310` | `104067` | Goran Tosic | `MNE` | `SRB` | **`SRB`** | `YUG, SCG, MNE, SRB` | Federation / geopolitical progression |
| 15 | `BD45` | `108764` | Chris Brandi | `PUR` | `USA` | **`USA`** | `PUR, USA` | Dual / switched (`USA` / `PUR`) |
| 16 | `M690` | `103439` | Dimitri Mazur | `UKR` | `UZB` | **`UKR`** | `UZB, UKR` | Real switch (`UZB → UKR`; Sackmann has final `UKR`) |
| 17 | `ME73` | `108785` | Anthony Marshall | `BAR` | `GBR` | **`BAR`** | `GBR, BAR` | Real switch (`GBR → BAR`; Sackmann has final `BAR`) |
| 18 | `AB25` | `108767` | Gonzales Austin | `HAI` | `USA` | **`USA`** | `USA` | **TML right** (Sackmann wrong `HAI`) |
| 19 | `BP48` | `134114` | Jad Ballout | `TPE` | `LBN` | **`LBN`** | `LBN` | **TML right** (Sackmann wrong `TPE`) |
| 20 | `N777` | `108797` | Diego Nunez | `CRC` | `MEX` | **`MEX`** | `MEX` | **TML right** (Sackmann wrong `CRC`) |
| 21 | `W536` | `108986` | Gilbert Wong | `HKG` | `CHN` | **`HKG`** | `HKG, CHN` | Played ITF/DC for `HKG`; also indexed under `CHN` |
| 22 | `AG30` | `205831` | Ammar Alhogbani | `USA` | `KSA` | **`KSA`** | `USA (tour), KSA (DC)` | Dual representation (`USA` tour / `KSA` Davis Cup) |
| 23 | `B0PD` | `210683` | Peter Buldorini | `ITA` | `IRL` | **`IRL`** | `ITA, IRL` | Real switch (`ITA → IRL`) |
| 24 | `CG35` | `126502` | Luis Diego Chavez Villalpando | `ESP` | `BOL` | **`BOL`** | `BOL` | **TML right** (Sackmann wrong `ESP`) |
| 25 | `E225` | `108694` | Jason Engelhardt | `AHO` | `ANT` | **`AHO`** | `AHO` | **Sackmann right** (TML wrong `ANT`) |
| 26 | `G0J7` | `210563` | Eugenio Gonzalez Fitzmaurice | `USA` | `MEX` | **`MEX`** | `MEX` | **TML right** (Sackmann wrong `USA`) |
| 27 | `M0FV` | `207976` | Lluis Miralles | `ESP` | `ESA` | **`ESA`** | `ESP, ESA` | Real switch (`ESP → ESA`) |
| 28 | `N246` | `108649` | Chris Numbers | `HKG` | `USA` | **`HKG`** | `USA, HKG` | Real switch (`USA → HKG`; Sackmann has final `HKG`) |
| 29 | `P592` | `104286` | Vishal Punna | `IND` | `USA` | **`USA`** | `IND, USA` | Real switch (`IND → USA`) |
| 30 | `R673` | `108771` | Romain Radwan | `SYR` | `FRA` | **`SYR`** | `FRA (tour), SYR (DC)` | Dual representation (`FRA` tour / `SYR` Davis Cup) |

---

## Group 2: Match Tier-1 Conflicts (`match_conflicts_tier1.csv`)

### 2A. Surface (`9` Davis Cup ties = `34` match rows)

- **Surface Scorecard (`9` ties):** **Sackmann `5`** | **TML `4`** *(ITF banned Carpet in 2009, confirming `2009-D009`, `2009-D061`, and `2014-D069` were indoor `Hard`; `2000-D039` uses official ATP `Grass`)*.

| # | `tourney_id` | Tie | Sackmann | TML | Verified `surface` | Verified `indoor` | Winner |
| ---: | --- | --- | :---: | :---: | :---: | :---: | :---: |
| 1 | `2000-D039` | Davis Cup G2 QF: IRL vs CRO | `Carpet` | `Grass` | **`Grass`** *(ATP)* | `O` | **TML** *(Wikipedia lists Carpet)* |
| 2 | `2000-D061` | Davis Cup WG R1: SVK vs AUT | `Hard` | `Carpet` | **`Hard`** | `I` | **Sackmann** |
| 3 | `2000-D073` | Davis Cup WG R1: GER vs NED | `Carpet` | `Clay` | **`Carpet`** | `I` | **Sackmann** *(ATP legacy tag had Clay)* |
| 4 | `2002-D065` | Davis Cup WG PO: FIN vs NED | `Carpet` | `Hard` | **`Carpet`** | `I` | **Sackmann** |
| 5 | `2009-D009` | Davis Cup WG QF: CZE vs ARG | `Carpet` | `Hard` | **`Hard`** | `I` | **TML** |
| 6 | `2009-D061` | Davis Cup G2 R3: FIN vs CYP | `Carpet` | `Hard` | **`Hard`** | `I` | **TML** *(ATP H2H confirmed indoor Hard)* |
| 7 | `2014-D069` | Davis Cup G2 R1: DEN vs CYP | `Clay` | `Hard` | **`Hard`** | `I` | **TML** |
| 8 | `2025-M-DC-2025-QLS-M-AUT-FIN-01` | Davis Cup QLS R1: AUT vs FIN | `Clay` | `Hard` | **`Clay`** | — | **Sackmann** |
| 9 | `2025-M-DC-2025-WG2-PO-CYP-THA-01` | Davis Cup WG2 PO: CYP vs THA | `Clay` | `Hard` | **`Clay`** | — | **Sackmann** |

### 2B. Seed, Entry & Tourney Date (`>= 4` days)

| Column | Event / Match | Sackmann | TML | Verified Value | Winner | Note |
| --- | --- | :---: | :---: | :---: | :---: | --- |
| `seed` (`2` cols) | `2020-520` RG Final: Nadal def. Djokovic | `1` / `2` | `2` / `1` | **`2` / `1`** | **TML** | Sackmann flipped seeds only on the Final row (Djokovic was #1, Nadal #2) |
| `entry` (`1` real) | `2019-520` RG: Moutet def. Alexey Vatutin | `Q` | `WC` | **`Q`** | **Sackmann** | Moutet was `WC`; Vatutin was `Q` (Qualifier) |
| `entry` (`4` typos) | `2015` Atlanta (`S`), `2024` Belgrade/Hangzhou (`W`), `2025` Eastbourne (`L`) | `S` / `W` / `L` | `SE` / `WC` / `LL` | **`SE` / `WC` / `LL`** | **TML** | Auto-normalize 1-letter Sackmann entry typos (`S→SE`, `W→WC`, `L→LL`) |
| `tourney_date` (`27` rows) | `2021-9512` Belgrade Open | `20210524` | `20210520` | **`20210524`** | **Sackmann** | Main draw began Sun May 23; Mon May 24 is ATP tournament week; TML May 20 predated even qualifying |
| `tourney_date` (`15` rows) | `2025-7696` Next Gen ATP Finals | `20251217` | `20251222` | **`20251217`** | **Sackmann** | Event ran Dec 17–21; TML Dec 22 was the day after the final |

### 2C. Match Duration (`minutes`, `>= 30 min` diff = `141` rows)

- **Bulk bug (`130 / 141` rows):** TML hardcoded one constant placeholder value per edition across all 12 years of **World Team Cup / Dusseldorf (`2001-615`–`2012-615`)**, whereas Sackmann has true per-match durations (**Sackmann `12–0` editions**; resolved via `MINUTES_PREFER_SACKMANN_TOURNEYS`).
- **Single-match scorecard (`11` matches):** **Sackmann `6`** | **TML `5`** — Sackmann's 5 errors came from rain-delay wall-clock timestamps (`#1, #2, #7, #8`) and a trailing-digit typo (`987` for `98`, `#4`), while TML's 6 errors came from truncated/misparsed tour & 2025 US Open feeds (`#3, #5, #6, #9–#11`).

| # | `tourney_id` | Match | Sackmann | TML | Verified `minutes` | Winner |
| ---: | --- | --- | :---: | :---: | :---: | :---: |
| 1 | `2007-352` | Santoro def. Djokovic (`6-3 6-2`) | `175` | `69` | **`69`** | **TML** |
| 2 | `2008-329` | Schuettler def. Youzhny (`6-3 6-7(12) 6-4`) | `282` | `183` | **`183`** | **TML** |
| 3 | `2016-315` | Karlovic def. Muller (`6-7(2) 7-6(5) 7-6(12)`) | `176` | `74` | **`176`** | **Sackmann** |
| 4 | `2017-308` | Chung def. Klizan (`6-4 3-6 6-2`) | `987` | `98` | **`98`** | **TML** |
| 5 | `2018-338` | Medvedev def. de Minaur (`1-6 6-4 7-5`) | `133` | `56` | **`133`** | **Sackmann** |
| 6 | `2018-451` | Monfils def. Rublev (`6-2 6-3`) | `60` | `123` | **`60`** | **Sackmann** |
| 7 | `2018-6967` | Shapovalov def. Ivashka (`7-5 7-6`) | `289` | `124` | **`124`** | **TML** |
| 8 | `2019-403` | Tiafoe def. Goffin (`7-5 7-6(6)`) | `244` | `130` | **`130`** | **TML** |
| 9 | `2025-560` | Auger-Aliassime def. Zverev (`4-6 7-6(7) 6-4 6-4`) | `228` | `196` | **`228`** | **Sackmann** |
| 10 | `2025-560` | Cobolli def. Brooksby (`5-7 6-3 6-4 2-6 7-6(10-3)`) | `272` | `192` | **`272`** | **Sackmann** |
| 11 | `2025-560` | Davidovich Fokina def. Shevchenko (`6-1 6-1 6-2`) | `86` | `129` | **`86`** | **Sackmann** |

### 2D. Match Format (`best_of`, `151` rows) & Round (`round`, `128` rows)

- **`best_of` Scorecard (`151 / 151` = `100%` TML):**
  - `2025` Roland Garros (`6` rows, main draw `RET`/`W/O`): **TML `5`**
  - `2017–2019` Next Gen ATP Finals (`47` rows, Fast4 best-of-5): **TML `5`**
  - `2012–2018` Davis Cup (`92` rows, pre-2019 best-of-5 era): **TML `5`**
  - All `6` single tour matches: `2000` Kitzbuhel F (`5`), `2001` Hong Kong R32 (`3`), `2003` Barcelona F (`5`), `2004` Miami F (`5`), `2007` Costa do Sauipe R32 (`3`), `2012` Kitzbuhel R32 (`3`) — **TML `6–0`**.
  - *Pipeline rule:* TML primary already produces `100%` verified values; raw source disagreements remain logged in `match_conflicts_tier1.csv` for audit transparency.
- **`round` Scorecard (`92 / 92` real errors = `100%` Sackmann):**
  - Sackmann primary fixes TML's `2021–2022` ATP Cup `R128 → RR` (`71` rows), `2020` ATP Cup / `2025` United Cup `RR → QF/SF/F` (`19` rows), `2015` Bastad Final `R32 → F` (`1`), and `2024` ATP Finals Final `RR → F` (`1`). Remaining rows are pure naming convention (`ER` vs `RR` on 2007 trial events, `BR` vs `3rd/4th` on Next Gen).
  - *Pipeline rule:* Sackmann primary already produces `100%` verified values.

### 2E. Player Age (`age`, `>= 0.5 yr` diff) & Match Score (`score`)

- **Age (`133` initial rows → `32` verified Sackmann-primary residuals):**
  - `2007-8996` Vina del Mar (`62` rows): Sackmann was off by `+1.0 yr` across the entire draw → **TML preferred** (`AGE_PREFER_TML_TOURNEYS`).
  - `V0DP` Adolfo Daniel Vallejo (`6` rows): Sackmann's duplicate ID leaked a wrong birth year onto Davis Cup match rows → **TML preferred** (`AGE_PREFER_TML_PLAYERS`).
  - `2023-520` Roland Garros (`1` row): Sackmann's brother misattribution leaked Eduardo Nava's age (`26.2`) onto Emilio Nava → **TML `21.5`** (`MATCH_FIELD_OVERRIDES`).
  - Group 1A verified DOB overrides (`~26` rows across `T133`, `Y039`, `K741`, `I189`, `R808`, `F640`, `M579`, `104421`): match-day ages are **recomputed directly from the verified `YYYYMMDD` DOB** (`round((tourney_date - dob) / 365.25, 1)`).
  - Remaining `32` rows (`loser_age=20`, `winner_age=12`, e.g. `2022` DC `HC21`, `2017` DC `RB00`): Sackmann primary verified and kept.
- **Score (`243` initial rows → `99` verified Sackmann-primary residuals):**
  - **Cosmetic `0-0 RET` ≡ `RET` (`~116` rows):** Normalized inside `_normalize_score_key()`, promoting them to Pass-1 exact alignment and removing cosmetic Tier-1 noise while keeping Sackmann's string.
  - **Sackmann missing `RET` on strictly incomplete scores (`~15` rows, `2003–2015`):** Auto-prefer TML's `... RET` when Sackmann's untagged score is mathematically incomplete (e.g. `6-2 3-1` vs `6-2 3-1 RET`), while strictly protecting completed Next Gen Fast4 scores (`4-3(2) 4-3(5) 4-2`) from TML's false `RET` tag.
  - **Davis Cup super-tiebreaks (`~10` rows):** Auto-prefer TML's winner-first `[10-X]` when preceding sets match and Sackmann stored inverted `[X-10]` or dummy `[0-1]`/`[1-0]`.
  - **Remaining `99` rows (Sackmann primary verified):** `2024` Vienna (`13`), `2024` Next Gen false `RET` (`12`), verified `7-0` tiebreaks where Sackmann wrote standard loser-points `6-7(0)` vs TML `6-7(7)` (`7`), verified `2020` ATP Cup chronological set order where TML reversed sets (`7`), impossible TML tiebreaks (`5`), and DC `ABD` tags (`12`).

---

## 3. Consolidated Ground-Truth Takeaways & Post-Override Pipeline Impact

### Source Accuracy Pattern
- **TML is clearly stronger on player bios & match format:** `25–6` (`78.1%`) on verified Group 1 player conflicts (`15–1` on large heights, `100%` on `151/151` `best_of` diffs), plus `1-letter` entry fixes (`S/W/L → SE/WC/LL`) and cleaner Davis Cup super-tiebreaks.
- **Sackmann is clearly stronger on tournament metadata, rounds, scores & World Team Cup durations:** `5–4` on Davis Cup surfaces, `2–0` on `>= 4d` `tourney_date` diffs, `12–0` editions on World Team Cup `minutes` (`6–5` on single-match `minutes`), `92–0` (`100%`) on real `round` errors, and cleaner on `2024` Vienna/Next Gen/tiebreak scores.
- **Tier-2 bulk conflicts (`8,205` rows):** Left on audited primary/backfill rules (`rank`/`rank_points`, small `< 0.5 yr` age diffs, `1–3 d` tournament date offsets, `< 30 min` duration diffs, serve-stat minor diffs) without manual row-by-row lookup, as none affect modeling integrity or primary accuracy.

### Before vs. After Commit 4 (`python scripts/reconcile_data.py --export-conflicts`)

| Metric | Commit 3 Baseline | Post-Commit 4 Final | Change |
| --- | ---: | ---: | --- |
| Curated players (`atp_players.csv`) | `66,887` | `66,887` | `2,810/2,814` matched + `4` 2026 debutants + `29` dups merged |
| **Unresolved player conflicts** | **`217`** | **`0`** | **`-217` (`100%` resolved)** |
| Curated `2000–2025` matches | `77,958` | `77,958` | `77,842` aligned 1-to-1 (`+1` rescued rematch!), `111` TML-only, `5` Sack-only |
| Pass-1 exact alignments | `77,596` | `77,712` | **`+116`** (`0-0 RET ≡ RET` + rescued rematch) |
| Sackmann duplicates dropped | `3` | `2` | `-1` (round-aware dedup preserved genuine RR + knockout rematch) |
| `indoor` rows propagated (`2000–2025`) | `3` | `31` | `+28` (from 7 verified historical Davis Cup ties) |
| **Match Tier-1 conflicts (`2000–2025`)** | **`884`** | **`410`** | **`-474`** (`surface`, `seed`, `entry`, `hand`, `tourney_date`, `minutes` all **`0`**!) |
| Match Tier-2 conflicts (`2000–2025`) | `8,318` | `8,205` | `-113` |
| Curated `2026` live TML matches | `2,830` | `2,830` | `0` Tier-1 conflicts (`2` `indoor` propagated in `2026-429`) |
