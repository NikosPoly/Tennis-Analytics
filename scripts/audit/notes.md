# TML vs. Sackmann Dataset Audit Notes

## 1. Schema / Columns (Match CSVs)

- **Column counts:** TML match CSVs have **50 columns**; Sackmann match CSVs have **49 columns**.
- **Extra column in TML:** `indoor` (e.g., `O` / `I`), which Sackmann does not include.
- **Shared columns:** Other than `indoor`, both datasets have the **exact same 49 column names** (only column order differs slightly: TML places `*_rank` and `*_rank_points` next to each player block, while Sackmann places all four at the end).

## 2. Initial Row-Count Check (`2020–2025`)

Verified directly against the raw CSVs (match rows = total lines minus 1 header row; all `2020–2026` TML files share the exact same 50-column header):

| Season | Sackmann matches | TML matches | Diff (TML − Sackmann) |
| --- | ---: | ---: | ---: |
| `2020` | `1,462` *(1,463 lines)* | `1,466` *(1,467 lines)* | `+4` |
| `2021` | `2,733` *(2,734 lines)* | `2,735` *(2,736 lines)* | `+2` |
| `2022` | `2,917` *(2,918 lines)* | `2,918` *(2,919 lines)* | `+1` |
| `2023` | `2,986` *(2,987 lines)* | `2,995` *(2,996 lines)* | `+9` |
| `2024` | `3,076` *(3,077 lines)* | `3,076` *(3,077 lines)* | `0` |
| `2025` | `2,944` *(2,945 lines)* | `2,943` *(2,944 lines)* | `-1` |
| **Total (`2020–2025`)** | **`16,118`** | **`16,133`** | **`+15`** |

- Counts are very close across all six seasons (`2020–2025`), with TML slightly ahead overall (`+15` net rows).
- *To verify programmatically next:* exact match-set overlap (confirming whether close totals mean identical matches or offsetting event/match differences) and extending the check back through `2000–2019`.

## 3. TML `indoor` Column (`2000–2026`, all 27 seasons, `80,783` matches)

Tracked in `scripts/audit/indoor_inspection.ipynb`:

- **Distinct non-null values (2):** `'O'` (Outdoor) and `'I'` (Indoor) — completely clean codes, no stray casing or whitespace.
- **Overall distribution (`80,783` matches):**
  - `'O'` (Outdoor): `61,082` (`75.61%`)
  - `'I'` (Indoor): `12,820` (`15.87%`)
  - `<MISSING>`: `6,881` (`8.52%`)
- **Missing breakdown by `tourney_level`:**
  - **Non-Davis-Cup events (`G`, `M`, `500`, `250`, `F`, `O`, team cups):** only **`2` missing rows in 27 years** (`2026-429` `Stockholm`), where the other `25` matches in the same `tourney_id` are already `'I'` → effectively **100% complete** on the regular ATP tour.
  - **Davis Cup (`D`):** `6,879` missing rows across `1,909` distinct ties (drops sharply in `2013` to `75` and in `2026` to `4` Davis Cup rows).
- **Tournament-level consistency (`>1` value within same `tourney_id`, only `4` cases in 27 years):**
  - `2026-429` (`Stockholm`, Hard): `25` `'I'` / `2` `<MISSING>` → deterministic `'I'` fill.
  - `2002-D084` (`Davis Cup WG F: FRA vs RUS`, Clay): `2` `'I'` / `2` `<MISSING>` → deterministic `'I'` fill.
  - `2003-D039` (`Davis Cup WG F: AUS vs ESP`, Grass): `2` `'O'` / `1` `<MISSING>` → deterministic `'O'` fill.
  - `2003-481` (`Copenhagen`, Hard): `30` `'I'` / `1` `'O'` → 1-match typo/outlier in an indoor event (`'I'`).
- **Conclusion:**
  - Strong point in TML's favor — `indoor` is clean and virtually 100% populated across all regular ATP tournaments (`2000–2026`), and cleanly belongs at the `tournaments` level once those 4 single-event quirks are normalized.
  - No manual lookup is needed for regular tournaments (just simple intra-`tourney_id` propagation/majority cleanup). Leaving the `1,909` unknown Davis Cup ties as `NULL` is the right call (consistent with how unknown Davis Cup `surface` is handled).

## 4. Tournament Columns Comparison (`2025` Snapshot)

Detailed findings, verified anomalies, and provisional column scorecard moved to [tournament_columns_2025.md](tournament_columns_2025.md) (paired with `tournament_columns_comparison.ipynb`):

- **High-level takeaway (`2025` only, provisional):** All `141` events match once labeling conventions are aligned. **Sackmann** is slightly cleaner on most shared columns (`tourney_id`, `surface` `2–0` on DC diffs, `draw_size`, `tourney_date`), while **TML** adds the two biggest extra signals (`indoor` and `250`/`500` in `tourney_level`).
- **Key anomalies flagged for follow-up:** TML mislabeled `AUT vs FIN` and `CYP vs THA` as `Hard` instead of `Clay`, left `16` WG2-PO `draw_size` rows missing, and split WG2 rubbers into separate `tourney_id`s; Sackmann has `5` rows on `ESA vs ROU` (vs. `3` completed singles) and `24` vs. `25` on `United Cup`. Subject to revision once `2000–2024` and match/player/stat columns are audited.

## 5. Player Cross-Walk & Profile Attributes Audit (`2000–2026`)

Detailed findings, overrides, and profile comparison moved to [player_audit.md](player_audit.md) (paired with `player_audit.ipynb`):

- **Coverage (`2,816` distinct TML players):** **`2,810 / 2,816` (`99.79%`)** confirmed in Sackmann's `atp_players.csv` (`2,763` auto-matched + `47` spelling variants verified via shared `2000–2025` matches). Only **`6`** (`1` match each) were not matched: `4` brand-new `2026` debutants + `2` historical (`2000`, `2008`).
- **Profile complementarity:** Zero true `R`/`L` hand conflicts once `Martin Damm Sr` (`D214 → 210013`) and `Miloslav Mecir Jr` (`MF36 → 105080`) are separated; Sackmann adds **`+255`** known hands + exact `dob`/`wikidata_id`, while TML adds **`+111`** heights, **`+79`** known hands, 3-decimal `age`, and official 4-char ATP IDs for `2026+` compatibility.
- **Early match-overlap preview (`2000–2025`):** `77,850` Sackmann vs. `77,953` TML rows (`+103` net, `83` in `2016–2018`); `76,231` (`97.9%`) already align on compact `(year, winner_name, loser_name)` before applying the verified player bridge.


