# Player Cross-Walk & Profile Attributes Audit (`2000–2026`)

Paired notebook: `scripts/audit/player_audit.ipynb`  
Scope: All **27 TML seasons (`2000–2026`, `80,783` matches, `2,816` distinct TML player IDs)** audited against Sackmann's `atp_players.csv` (`66,912` rows, `2,735` active in `2000–2025` matches).

---

## 1. Do All TML Players Exist in Sackmann's `atp_players.csv`?

**Yes — `2,810 / 2,816` (`99.79%`) across `2000–2026` (`2,810 / 2,812` = `99.93%` across `2000–2025`):**

| Category | Distinct TML Players | Notes |
| --- | ---: | --- |
| Auto-matched by name crosswalk | `2,763` | `2,728` `compact_name`, `29` `subset_name_ioc_dob`, `5` `override`, `1` `token_name` (`99.8%` of match appearances) |
| Confirmed via `(year, opponent, score)` match lookup | `47` | Spelling/nickname variants present in `atp_players.csv` (e.g. `Fred Gil` → `104523 Frederico Gil`, `Wayne Wong` → `108593 Wing Luen Wong`, `Omar Alawadhi` → `103914 Omar Awadhy`, `Dimitris Azoidis` → `206782 Demetris Azoides`, `Sanhui Shin` → `200321 San Hui Sin`) |
| **Total confirmed in `atp_players.csv`** | **`2,810`** | **`99.79%` of all `2000–2026` TML players** |
| Not matched (`2000–2025`, `1` match each) | `2` | `T234` `Jorge-Minodo Tejada` (`GUA`, `2000`), `KH43` `Georgios Kallis` (`CYP`, `2008`) |
| Not matched (`2026`-only debutants, `1` match each) | `4` | `Tariq Simons` (`BER`), `Matiej Reiter` (`LUX`), `Abubakar Yusuf` (`NGR`), `Rafalentino Ali Da Costa` (`INA`) |

---

## 2. Profile Attributes Comparison (`2,763` Auto-Matched Players)

| Attribute | Exact Match | Mismatch | Only in Sackmann | Only in TML | Both Missing | Takeaway |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `hand` (excl. `U`) | `2,085` | `1`* | `255` | `79` | `343` | **Zero true `R`/`L` conflicts** once Martin Damm Sr./Jr. is separated; combining fills `+334` gaps |
| `height` (`140–230 cm`) | `1,463` | `177` | `26` | `111` | `986` | `160/177` diffs are `≤ 3 cm` inch-rounding; **TML fills `+111` missing Sackmann heights** |
| `ioc` | `2,707` | `51` | `4` | `1` | `0` | Mostly `LIB` → `LBN` code update and real nationality switches (Gabashvili, Ouahab, Klein, etc.) |
| `birth_year` | `2,629` | `11` | `104` | `8` | `11` | `99.58%` exact match; all `11` diffs explained below |

- **`age` decimal precision (`2025` raw CSVs):** Confirmed — Sackmann stores **1 decimal** (`2,941 / 2,941`), while TML stores up to **3 decimals** (`2,576` with 3, `334` with 2, `24` with 1, `7` with 0).
- **Internal TML consistency (`2000–2026`):** `0` players with `>1` non-null `hand`, `1` with `>1` `ioc`, `6` with `>1` `name`, `9` with `>1` `ht`.

---

## 3. Cross-Walk Collisions & DOB Anomalies (`11` Players)

Checking `|tml_est_dob - sack_dob| > 1 year` caught every single generation/same-name trap across all 27 years:

1. **2 father–son pairs that both exist in `atp_players.csv` (need explicit ID overrides):**
   - `D214` (`Martin Damm`, `2000–2002`, CZE, `R`, `188 cm`) → Sackmann **`210013` (`Martin Damm Sr`)** (`42/42` match hits), distinct from `D0DT` (`2024–2026`, USA, `L`, `203 cm`) → `102093` (`Martin Damm`). *Fixes the only `R` vs. `L` hand conflict in the entire dataset.*
   - `MF36` (`Miloslav Mecir`, `2013–2014`, SVK) → Sackmann **`105080` (`Miloslav Mecir Jr`)** (`4/4` match hits), distinct from `101036` (`Miloslav Mecir` Sr.).
2. **2 Sackmann `atp_players.csv` DOB overwrites by a younger namesake:**
   - `T133` (`Miguel Tobon`, `2001`, COL, `101495`): Sackmann `dob = 2006-06-19` vs. TML `1968-06-22`.
   - `Y039` (`Yu Zhang`, `2000–2001`, CHN, `102772`): Sackmann `dob = 2002-08-22` vs. TML `1976-04-12`.
3. **1 TML split ID on `Ricardo Rodriguez` (`VEN`, `106175`):** `RB00` (`31` matches, `2012–2025`, born `1993`) and `RG88` (`2` matches, `2017`, TML est. DOB `1983`) both map to Sackmann `106175`.
4. **6 minor `1–8`-year DOB typos** on small `4–10`-match Davis Cup players (`Martin Vilarrubi`, `Roman Recarte`, `Jesus Francisco Felix`, `Nodar Itonishvili`, `Shahzad Khan`, `Rolandas Murashka`).

---

## 4. Architectural Takeaway (Players)

- **Best-of-both-worlds player table:** Keep Sackmann's `atp_players.csv` as the historical base (exact `birth_date`, `wikidata_id`, `+255` known hands), add an `atp_id` column storing TML's official 4-char ATP ID (for exact `2026+` joins and zero future player splits), backfill missing `height_cm` (`+111`) and `hand` (`+79`) from TML, and apply the verified spelling + father–son overrides (`47` spelling + `2` father–son = `49` exact overrides).
- **Early match-overlap preview (`2000–2025`):** `77,850` Sackmann vs. `77,953` TML rows (`+103` net, `83` in `2016–2018`); `76,231` (`97.9%`) already align purely on compact `(year, winner_name, loser_name)` before applying this verified ID bridge.
