# Chronological Elo & Surface Elo Ratings

Reference documentation for the chronological Elo rating engine (`src/tennis_analytics/elo.py`), the `match_elo` PostgreSQL table (`sql/schema.sql`), the CLI loader (`scripts/compute_elo.py`), automated tests (`tests/test_elo.py`), and the visual evaluation notebook (`notebooks/02_elo_ratings_evaluation.ipynb`).

---

## 1. Overview & Running the Pipeline

`scripts/compute_elo.py` fetches matches for a tour from PostgreSQL in canonical chronological order, computes strictly pre-match (`*_before`) and post-match (`*_after`) overall and surface-specific Elo ratings, bulk-upserts `match_elo` idempotently, and prints peak Elo checks plus time-split baseline metrics:

```bash
python scripts/compute_elo.py --dry-run   # compute & print baselines without writing to DB
python scripts/compute_elo.py             # idempotently populate match_elo (0 rows updated on re-run)
pytest -v                                 # runs unit tests + PostgreSQL integration tests
```

- **v1 ATP coverage (`2000–2026`):** `79,299` rows in `match_elo` (exact 1:1 parity with `matches`):
  - `78,845` rated matches (`76,481` completed + `2,364` retired)
  - `454` skipped matches (`423` walkover + `20` default + `11` abandoned)
  - `53` matches with `surface IS NULL` (Davis Cup ties; overall Elo updated, surface Elo stored as `NULL`)

---

## 2. Methodology & Design Choices

### Chronological Ordering & Multi-Tour Isolation
Ratings are maintained strictly per `tour` (`atp`, future `wta`) so player IDs never collide across tours. Within each tour, matches are processed deterministically in the canonical order established by `v_match_details`:

```sql
ORDER BY tourney_date, tourney_id, round_order NULLS LAST, match_num
```

### Rating Formulas (`EloConfig`)
Default parameters follow the FiveThirtyEight / Tennis Abstract tennis Elo formulation:

- **Initial rating:** `1500.0` for overall Elo and independently for each surface (`Hard`, `Clay`, `Grass`, `Carpet`, plus any future surface code).
- **Expected win probability:**
  $$E_A = \frac{1}{1 + 10^{(R_B - R_A)/400}}$$
- **Dynamic experience-decayed K-factor:**
  $$K(n) = \frac{250}{(n + 5)^{0.4}}$$
  where $n$ is the player's prior rated match count (`overall` $n$ for overall Elo; `surface`-specific $n_s$ for surface Elo). New players converge quickly ($K(0) \approx 131.3$), while established veterans stabilize ($K(200) \approx 29.8$, $K(500) \approx 20.8$).
- **Grand Slam boost:** `grand_slam_k_multiplier = 1.1` when `tourney_level = 'G'`, reflecting higher signal and lower variance in Best-of-5 majors.
- **Update equations** (for rated matches):
  $$R_W' = R_W + K(n_W)(1 - E_W), \qquad R_L' = R_L - K(n_L)(1 - E_W)$$

### Completion-Status Policy
- **`completed` & `retired` (`elo_updated = TRUE`):** Update overall and surface ratings and increment prior match counts. Actual tennis was played and both count toward official ATP W–L records.
- **`walkover`, `abandoned`, & `default` (`elo_updated = FALSE`):** Do not update ratings (`*_after = *_before`) and do not increment match counts. Every match still receives a row in `match_elo` with its pre-match ratings so downstream joins never drop rows. Excluding `default` (20 matches) avoids penalizing playing strength for non-performance disqualifications.

### Surface Elo, `NULL` Surfaces & Blending
- Each non-null `surface` maintains an independent rating pool (a Clay match does not alter a player's Hard or Grass Elo).
- Matches with `surface IS NULL` still update overall Elo while storing `NULL` in all 6 surface columns so unknown surfaces never pollute a fake surface pool.
- Pure surface Elo suffers from cold-start noise on smaller surfaces (e.g., Grass) and early careers. `blended_elo(overall, surface, surface_weight=0.5)` combines overall and surface Elo (falling back to overall Elo when `surface IS NULL`), matching Tennis Abstract's 50/50 blend convention.

### Inactivity / Layoff Decay Policy
`EloConfig` supports configurable mean reversion toward `1500.0` when a player returns after more than `inactivity_days_threshold` days (default `180`) off tour overall (tracked on overall tour activity so normal 11-month gaps between Grass swings never trigger false decay):

$$R_{\text{decayed}} = R_0 + (R - R_0)(1 - d)^{\frac{\text{days} - 180}{365.25}}$$

The persisted `match_elo` table uses the clean canonical baseline (`inactivity_decay_factor = 0.0`). Validation sensitivity tests (`2022–2023`, below) show that layoff mean reversion reduces log loss, motivating explicit days-since-last-match features in Milestone 4 ML models rather than baking a tuned decay constant into the persisted rating table.

---

## 3. Zero-Leakage Persistence (`match_elo`)

`match_elo` is keyed 1:1 to `matches` via `match_uid` (`ON DELETE CASCADE`) and stores strictly separated pre-match (`*_before`) and post-match (`*_after`) columns alongside prior rated match counts (`winner_matches_before`, `loser_matches_before`, `winner_surface_matches_before`, `loser_surface_matches_before`).

- **Downstream ML rule:** Feature builders in Milestone 4 must read **only `*_before` columns** (never `*_after`).
- **Database invariants:** `CHECK` constraints guarantee `*_after = *_before` when `NOT elo_updated`, all-`NULL` vs. all-non-`NULL` consistency for surface columns, and non-negative prior match counts. See [database_schema.md](database_schema.md) for the full column table.

---

## 4. ATP Historical Sanity Checks & Baseline Benchmarks

### Peak Overall Elo Leaders (`2000–2026`)

| Rank | Player | Peak Overall Elo | Peak Season | Peak Tournament |
| ---: | --- | ---: | ---: | --- |
| 1 | Novak Djokovic | `2460.8` | 2016 | Dubai |
| 2 | Jannik Sinner | `2433.5` | 2026 | Roland Garros |
| 3 | Carlos Alcaraz | `2385.8` | 2026 | Indian Wells Masters |
| 4 | Rafael Nadal | `2382.2` | 2013 | Beijing |
| 5 | Roger Federer | `2365.4` | 2007 | Dubai |

### Time-Split Baseline Evaluation (Strictly Pre-Match)

Evaluated on rated matches (`completed` + `retired`). Because log loss, Brier score, and tie-symmetric accuracy are invariant to swapping player 1 and player 2 (`p → 1 - p`, `y → 1 - y`), scoring pre-match winner probabilities equals symmetric random `p1`/`p2` evaluation identically.

| Split | Seasons | Model | Matches | Coverage | Log Loss | Brier Score | Accuracy |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `train_post_burnin` | `2002–2021` | `higher_rank` | 57,508 | 97.6% | — | — | 0.6602 |
| `train_post_burnin` | `2002–2021` | `overall_elo` | 58,911 | 100.0% | 0.6098 | 0.2108 | 0.6671 |
| `train_post_burnin` | `2002–2021` | `surface_elo` | 58,911 | 100.0% | 0.6142 | 0.2126 | 0.6637 |
| `train_post_burnin` | `2002–2021` | **`blended_elo_50`** | **58,911** | **100.0%** | **0.6016** | **0.2076** | **0.6731** |
| `val` | `2022–2023` | `higher_rank` | 5,794 | 98.8% | — | — | 0.6414 |
| `val` | `2022–2023` | `overall_elo` | 5,863 | 100.0% | 0.6345 | 0.2208 | 0.6448 |
| `val` | `2022–2023` | `surface_elo` | 5,863 | 100.0% | 0.6438 | 0.2244 | 0.6399 |
| `val` | `2022–2023` | **`blended_elo_50`** | **5,863** | **100.0%** | **0.6276** | **0.2184** | **0.6491** |
| `test` *(held out)* | `2024–2026` | `higher_rank` | 7,269 | 98.1% | — | — | 0.6403 |
| `test` *(held out)* | `2024–2026` | `overall_elo` | 7,412 | 100.0% | 0.6384 | 0.2227 | 0.6417 |
| `test` *(held out)* | `2024–2026` | `surface_elo` | 7,412 | 100.0% | 0.6496 | 0.2274 | 0.6367 |
| `test` *(held out)* | `2024–2026` | **`blended_elo_50`** | **7,412** | **100.0%** | **0.6344** | **0.2215** | **0.6382** |

### Key Validation Findings (`2022–2023`, `notebooks/02_elo_ratings_evaluation.ipynb`)

- **Surface blend sweet spot:** Sweeping `surface_weight` from `0.0` to `1.0` reaches its minimum log loss at `w = 0.4` (`0.6272` log loss, `0.2182` Brier), nearly identical to the canonical 50/50 blend (`0.6276` log loss, `0.2184` Brier, peak accuracy `0.6491`).
- **Largest gains on Clay and Grass:** Blending surface Elo cuts validation log loss most on **Clay** (`0.6549 → 0.6405`, `-0.0143`), followed by **Grass** (`0.6216 → 0.6154`, `-0.0062`) and **Hard** (`0.6258 → 0.6224`, `-0.0033`).
- **Format predictability gap:** On `2022–2023` validation, `blended_elo_50` achieves `0.5457` log loss (`72.00%` accuracy, `n = 1,041`) on Best-of-5 matches versus `0.6453` log loss (`63.38%` accuracy, `n = 4,822`) on Best-of-3 matches.
- **Inactivity layoff signal:** Applying annual layoff decay (`> 180` days) reduces validation blended log loss from `0.6276` (`0.00`) to `0.6238` (`0.30`), confirming that rest/layoff duration should be included as an explicit feature in Milestone 4.
