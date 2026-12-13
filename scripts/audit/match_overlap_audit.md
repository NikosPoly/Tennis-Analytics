# Match-to-Match Overlap & Outcome Agreement Audit (`2000–2025`)

Read-only 1-to-1 match alignment across all **26 overlapping seasons (`2000–2025`)**, backed by `scripts/audit/match_overlap_audit.ipynb`.

---

## 1. Bottom-Line Alignment Summary

| Metric (`2000–2025`) | Count | Share / Notes |
| --- | ---: | --- |
| Sackmann total rows | `77,850` | `atp_matches_2000.csv`–`atp_matches_2025.csv` |
| TML total rows | `77,953` | `2000.csv`–`2025.csv` (`+103` net rows) |
| Pass 1: exact `(year, w_pid, l_pid, norm_score)` (`<=14d`) | `77,481` | `99.526%` of Sackmann |
| Pass 2: same `(year, w_pid, l_pid)`, score-string diff (`<=14d`) | `261` | `17` formatting-only + `244` genuine score diffs |
| Pass 3: reversed winner (`A <-> B`, `<=14d`) | `1` | `2024 Paris Olympics` walkover (`Struff` vs. `Moutet`) |
| Mirror pairs unmasked (same match, hidden player-ID mismatch) | `104` | `103` exact-score mirrors + `1` (`2022 BIH vs MEX`) with ID + score diff |
| **Total 1-to-1 shared matches** | **`77,847`** | **`99.996%` of Sackmann (`77,847 / 77,850`)** |
| **True Sackmann-only rows** | **`3`** | **`1` real completed match** + `1` duplicate bug + `1` abandoned dead rubber |
| **True TML-only rows** | **`106`** | `95` Davis Cup + `6` `2023 Laver Cup` + `5` regular tour / United Cup |

**Headline conclusion:** Across **26 full seasons (`77,850` matches)**, **TML is a 99.999% superset of Sackmann's completed matches** (missing only **1** real completed match: `2005 Davis Cup G2 PO: GHA vs GEO`), and there are **zero winner disagreements on any played match**!

---

## 2. The Only Winner Reversal in 26 Years (`1` Row)

| Season | Tournament | Date | Sackmann | TML | Ground Truth |
| :---: | --- | :---: | --- | --- | --- |
| `2024` | `Paris Olympics` | `20240729` | `Jan Lennard Struff` def. `Corentin Moutet` (`W/O`) | `Corentin Moutet` def. `Jan-Lennard Struff` (`W/O`) | **TML is right** — Struff withdrew injured before R2 and Moutet advanced by walkover. |

---

## 3. Both `2025` Mysteries Solved

1. **`2025 United Cup` (`24` Sackmann vs. `25` TML):**
   - TML contains the real round-robin match `20241229 | RR | Aleksandr Shevchenko def. Daniel Masur 6-7(5) 6-2 6-2`, which Sackmann missed.
2. **`2025 Davis Cup WG2 R1: ESA vs ROU` (`5` Sackmann vs. `3` TML):**
   - Sackmann **duplicated** `Gabriel Ghetu def. Cesar Cruz 6-1 2-6 6-2` (`match_num=2` and `match_num=3`) and also included the unfinished abandoned dead rubber (`Gabriel Ghetu vs. Juan Carlos Fuentes Vasquez 6-4 3-0 ABD`, `match_num=6`).
   - TML cleanly includes only the **3 completed singles rubbers** (matching the official Davis Cup tie sheet).

---

## 4. True Source-Only Matches (`2000–2025`)

### True Sackmann-Only (`3` rows — only `1` genuine missing match in TML)

| Season | Event | Match | Score | Verdict |
| :---: | --- | --- | --- | --- |
| `2005` | `Davis Cup G2 PO: GHA vs GEO` | `Irakli Labadze` def. `Henry Adjei Darko` | `6-4 6-3 6-1` | **Only genuine completed match missing from TML in 26 years.** |
| `2025` | `Davis Cup WG2 R1: ESA vs ROU` | `Gabriel Ghetu` def. `Cesar Cruz` (`match_num=3`) | `6-1 2-6 6-2` | Duplicate row bug in Sackmann (repeats `match_num=2`). |
| `2025` | `Davis Cup WG2 R1: ESA vs ROU` | `Gabriel Ghetu` def. `Juan Carlos Fuentes Vasquez` | `6-4 3-0 ABD` | Unfinished dead rubber (excluded by TML). |

*(The fourth row in the raw Section 4 printout — `2022 Davis Cup WG1 R1: BIH vs MEX`, `Luis Carlos Alvarez Valdes def. Andrej Nedic 6-2 5-7 [0-1]` — is actually in both sources, failing exact-score mirror matching because it had both a duplicate Sackmann player ID and a score formatting diff.)*

### True TML-Only (`106` rows)

- **Davis Cup (`95` rows):** Heavily concentrated in **`2016–2018` (`83` rows)** — complete Group 1 and Group 2 ties absent from Sackmann (`29` in `2016`, `25` in `2017`, `29` in `2018`), plus `2001 USA vs IND` (`4`), `2020` (`4`), `2023 GRE vs ECU` (`3`), and `2015 SLO vs LTU` (`1`).
- **`2023 Laver Cup` (`6` rows):** Present in TML, missing from Sackmann.
- **Regular Tour & United Cup (`5` rows):** `2015 Bastad` (`1`), `2021 Stuttgart` (`1`), `2021 Rome Masters` (`1`), `2022 Gijon` (`1`), and `2025 United Cup` (`1`, `Shevchenko def. Masur`).

---

## 5. Hidden Player-ID Mismatches & Duplicate IDs in Sackmann (`39` Entries)

Unmasking the `103` exact-score mirror pairs revealed **zero** date-gap failures (`>14d`) and **39** player-ID mismatches falling into three categories:

1. **100.00% `2000–2025` player coverage in `atp_players.csv`:** Both remaining historical "unmatched" TML players from Commit 3 were confirmed inside `atp_players.csv` via shared matches (`T234 Jorge-Minodo Tejada → 108799 Jorge Tejada` in `2000`; `KH43 Georgios Kallis → 108702 George Kallis` in `2008`). All `2,812 / 2,812` `2000–2025` TML players exist in Sackmann's master player file (the only `4` truly new players are `2026` debutants).
2. **Duplicate player IDs inside Sackmann's `atp_players.csv`:** Multiple real-world players have **two different Sackmann numeric IDs** (the crosswalk matched one while the match CSV used the other), e.g.:
   - `L0IL Martin Landaluce`: `212021` vs. `211776` (`2022 Gijon`)
   - `W0BH Coleman Wong`: `209409` vs. `208597` (`2024 Hong Kong`)
   - `V0DP Adolfo Daniel Vallejo`: `209226` vs. `118808` (`PAR` vs. `MEX` typo in Sackmann)
   - `T0EN Gunawan Trismuwantara`: `211326` vs. `209870`
   - `A0IY Luis Carlos Alvarez`: `210545` vs. `211468`
   - `G493 Catalin-Ionut Gard`: `103806` vs. `103805` (`2007 Bucharest`)
   - `MA71 Jhonathan Medina-Alvarez`: `104092` vs. `108628` (`19` matches), plus ~20 older Davis Cup players (`M886`, `R392`, `SC51`, `A492`, `Q020`, `T292`, etc.).
   - **Architectural takeaway:** TML's official 4-char ATP `player_id` assigns one clean, non-split identity per player (unlike Sackmann's occasional duplicate numeric IDs).
3. **Rare genuine player-attribution errors (caught in both sources):**
   - `2022 Davis Cup Finals RR` (`3` matches): TML mislabeled `Seong Chan Hong (KOR)` as `W857 Tung-Lin Wu (TPE)` → **Sackmann is right**.
   - `2023 Roland Garros` (`1` match): Sackmann mislabeled `Emilio Nava` (`N0AM`) as his brother `Eduardo Nava` (`124013`) → **TML is right**.
   - Early Davis Cup attribution diffs: `2000 LIB vs CHN` (`Jicham Zaatini` vs. `Ali Hamadeh`) and `2002/2003 ZIM` (`Gwinyai Tongoona` vs. `Gwinyai Chingoka`).

---

## 6. Pass-2 Score-String Differences (`261` Rows)

- **`17` formatting-only diffs** (e.g., `W/O` vs. `Walkover`, `RET` vs. `ret.`).
- **`244` genuine score diffs** across `77,742` aligned matches (`0.31%`), mostly:
  - Older ATP-feed tiebreak glitches in TML (impossible annotations like `3-6(4)` in `2000 Copenhagen`, `7-5(0)` in `2001 US Open` and `2002 Australian Open`, `4-6(5)` in `2006 Barcelona`).
  - Missing `RET` suffix on a few older Sackmann retirement rows (e.g., `2003 Palermo 6-2 3-1` vs. TML `6-2 3-1 RET`; `2004 Cincinnati 4-6 7-6(3) 4-1` vs. TML `4-6 7-6(3) 4-1 RET`; `2007 Adelaide`).
  - Unfinished Davis Cup wording: Sackmann `Played and unfinished` / `Played and abandoned` vs. TML `WEA` / `RET`.
- **Modelling impact:** `score` is never a model feature (zero leakage); it is only parsed for `completion_status` (`completed`, `retired`, `walkover`, `default`, `unfinished`), where spotting missing `RET` tags in older Sackmann rows is actually useful when reconciling both sources.
