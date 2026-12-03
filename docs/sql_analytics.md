# SQL Analytics Views & Conventions

Reference documentation for the idempotent PostgreSQL analytics views (`sql/views.sql`), the view-application CLI (`scripts/apply_views.py`), verification tests (`tests/test_views.py`), and the exploratory notebook (`notebooks/01_eda_atp_overview.ipynb`).

---

## 1. Overview

All views are defined with `CREATE OR REPLACE VIEW` so `sql/views.sql` is safe to re-run at any time, and every view includes `tour` so future tours (e.g. `wta`) work without rewrites.

| View | Grain | v1 ATP Row Count | Purpose |
| --- | --- | ---: | --- |
| `v_match_details` | 1 row per `match_uid` | `79,299` | Denormalized match view with tournament context, winner/loser player metadata, `round_order`, and `is_upset` |
| `v_player_career_stats` | 1 row per `(tour, player_id, surface)` | `8,548` | Career (`surface = 'All'`) and per-surface W–L records, individual titles, and weighted serve/return stats |
| `v_head_to_head` | 1 row per `(tour, player_a_id, player_b_id, surface)` | `99,760` | Canonical unordered rivalry records (`player_a_id < player_b_id`), overall (`'All'`) and by surface |

### Applying & Verifying Views

```bash
python scripts/apply_views.py
pytest -v
```

---

## 2. Canonical `round_order` Convention (`v_match_details`)

Because `tournaments.tourney_date` is the tournament start week rather than the exact day of each match, chronological processing (Milestone 3 Elo and Milestone 4 leakage-free features) sorts matches deterministically by:

```sql
ORDER BY tourney_date, tourney_id, round_order, match_num
```

`v_match_details.round_order` maps all 10 `round` codes observed across ATP 2000–2026:

| `round` | `round_order` | Meaning & Ordering Notes |
| --- | ---: | --- |
| `ER` | `10` | Early Round (2007 ATP round-robin experiment at Adelaide, Las Vegas, Delray Beach, Buenos Aires — precedes `RR`) |
| `R128` | `20` | Round of 128 |
| `R64` | `30` | Round of 64 |
| `R32` | `40` | Round of 32 |
| `R16` | `50` | Round of 16 |
| `RR` | `55` | Round Robin (precedes `QF`/`SF`/`F` in ATP Finals, NextGen Finals, ATP Cup, United Cup, 2007 RR events, and Davis Cup) |
| `QF` | `60` | Quarterfinal |
| `SF` | `70` | Semifinal |
| `BR` | `80` | Bronze medal / 3rd-place playoff (Olympics 2000–2024 and 2017–2018 NextGen Finals) |
| `F` | `90` | Final |
| *Other / unknown* | `NULL` | Defensive fallback so unexpected historical/WTA codes surface visibly rather than mis-sorting silently |

`v_match_details` also adds `is_upset` (`BOOLEAN`): `TRUE` when `winner_rank > loser_rank`, `FALSE` when the higher-ranked player won, and `NULL` when either player is unranked.

---

## 3. Match Record, Title & Stat Conventions

### Walkovers (`completion_status = 'walkover'`)
- **Official W–L records (`v_player_career_stats`, `v_head_to_head`):** Walkovers are excluded from `matches_played`, `wins`, `losses`, `win_pct`, `player_a_wins`, and `player_b_wins`, matching official ATP convention.
- **Transparency:** Walkovers remain present in `v_match_details` and are surfaced via `walkovers_won` / `walkovers_lost` in `v_player_career_stats` and `walkovers` in `v_head_to_head`.

### Individual Singles Titles (`titles`, `finals_reached`)
A match counts as an individual singles final when:
1. `round = 'F'` and `completion_status <> 'abandoned'` (so `completed`, `retired`, `walkover`, and `default` finals award titles, matching official ATP records).
2. `tourney_level IS DISTINCT FROM 'D'` (excludes Davis Cup).
3. The tournament edition has **exactly one** `round = 'F'` match (automatically excludes multi-rubber team finals such as the 2000–2012 Düsseldorf World Team Cup and ATP Cup while retaining the 2013–2014 Düsseldorf ATP 250).
4. `LOWER(tourney_name)` is not `'united cup'`, `'atp cup'`, `'laver cup'`, `'nextgen finals'`, or `'next gen finals'` (excludes mixed/team finals with a single men's singles rubber and non-ATP-title 21-and-under finals, while retaining Olympic singles gold medals).

Verified against official ATP career totals in `tests/test_views.py` (e.g. Federer `103` titles, Nadal `92` titles / `1,080–228`, Murray `46` titles / `739–262`, Nadal–Djokovic `29–31`, Federer–Nadal `16–24` with `1` walkover).

### Surface Splits (`GROUPING SETS`)
Both `v_player_career_stats` and `v_head_to_head` use `GROUPING SETS` over `COALESCE(surface, 'Unknown')` so:
- `surface = 'All'` holds career/rivalry totals across every match.
- Per-surface rows (`Hard`, `Clay`, `Grass`, `Carpet`, and `Unknown` for the 53 Davis Cup matches with `surface IS NULL`) always sum cleanly back to `'All'`.

### Serve & Return Averages (`v_player_career_stats`)
All 11 serve/return metrics are computed as **weighted ratios of sums** (`DOUBLE PRECISION` in `[0.0, 1.0]`, never naive averages of per-match percentages), excluding walkovers and the 4 rows flagged with `has_stat_anomaly = TRUE`. Each player's return metrics are derived directly from their opponent's serve statistics in the same match:

| Metric | Formula (weighted sums) |
| --- | --- |
| `ace_rate` | `SUM(ace) / SUM(svpt)` |
| `df_rate` | `SUM(df) / SUM(svpt)` |
| `first_serve_in_pct` | `SUM(1st_in) / SUM(svpt)` |
| `first_serve_won_pct` | `SUM(1st_won) / SUM(1st_in)` |
| `second_serve_won_pct` | `SUM(2nd_won) / SUM(svpt - 1st_in)` |
| `service_pts_won_pct` | `SUM(1st_won + 2nd_won) / SUM(svpt)` |
| `bp_saved_pct` | `SUM(bp_saved) / SUM(bp_faced)` |
| `return_pts_won_pct` | `SUM(opp_svpt - opp_1st_won - opp_2nd_won) / SUM(opp_svpt)` |
| `return_1st_won_pct` | `SUM(opp_1st_in - opp_1st_won) / SUM(opp_1st_in)` |
| `return_2nd_won_pct` | `SUM((opp_svpt - opp_1st_in) - opp_2nd_won) / SUM(opp_svpt - opp_1st_in)` |
| `bp_converted_pct` | `SUM(opp_bp_faced - opp_bp_saved) / SUM(opp_bp_faced)` |

---

## 4. Exploratory Analysis Summary (`notebooks/01_eda_atp_overview.ipynb`)

Key empirical findings verified via the views:
- **Surface balance:** Hard accounts for ~55% of 2000–2026 ATP matches, Clay ~32%, Grass ~10%, and Carpet ~2.6% (phased out after 2008).
- **Strong surface effects:** Serve dominance peaks on Grass/Carpet and drops sharply on Clay; even elite players exhibit large surface win-rate spreads (e.g. Nadal `90.5%` Clay vs. `77.4%` Hard; Medvedev `73.4%` Hard vs. `56.2%` Clay), motivating surface-specific Elo in Milestone 3.
- **Format & upset structure:** Best-of-5 Grand Slam matches produce substantially lower upset rates than Best-of-3 Masters 1000 and ATP 250/500 matches, and upset rates decline smoothly as ATP ranking gap increases — validating `best_of`, `tourney_level`, and pre-match strength differentials for Milestone 4.
