# Chronological Elo & Leakage-Free ML Match Prediction

Reference documentation for the modeling & ratings layer: shared scoring/calibration metrics (`src/tennis_analytics/metrics.py`), chronological overall & surface Elo (`src/tennis_analytics/elo.py`, `scripts/compute_elo.py`, `notebooks/02_elo_ratings_evaluation.ipynb`), and the leakage-free ML prediction subpackage (`src/tennis_analytics/prediction/`, `scripts/train_model.py`, `scripts/predict_match.py`, `notebooks/03_match_prediction_evaluation.ipynb`).

---

## 1. Overview & Pipeline Commands

```bash
pip install -e ".[dev,eda,ml]"             # install ML and evaluation dependencies
python scripts/compute_elo.py --dry-run    # compute Elo & print baselines without writing DB
python scripts/compute_elo.py              # idempotently populate match_elo (0 updates on re-run)
python scripts/train_model.py --dry-run    # benchmark models without saving artifact
python scripts/train_model.py              # train, tune on val, score test, save artifact
python scripts/predict_match.py "Jannik Sinner" "Carlos Alcaraz" --surface Hard --level 500 --indoor I
python scripts/predict_match.py "Rafael Nadal" "Roger Federer" --surface Clay --level G --best-of 5 --as-of 2008-05-25
python scripts/predict_match.py --replay-match atp:2025-540:127
pytest -v                                  # unit + PostgreSQL integration tests
```

### Package Layout
- `src/tennis_analytics/metrics.py`: shared `binary_log_loss`, `binary_brier_score`, `binary_accuracy`, `expected_calibration_error`, and `calibration_curve_table` (re-exported in `elo.py` and `prediction/modeling.py`).
- `src/tennis_analytics/elo.py`: pure chronological Elo engine, baseline evaluator, and `match_elo` bulk loader.
- `src/tennis_analytics/prediction/state.py`: `FeatureConfig`, `PlayerPreMatchSnapshot`, `PlayerStateTracker`, and `replay_player_state_tracker()` — single source of truth for chronological rolling/H2H/fatigue state.
- `src/tennis_analytics/prediction/features.py`: pairwise antisymmetric feature math (`compute_pair_features`), deterministic `blake2b`-hashed `p1`/`p2` dataset builder, and read-only SQL fetcher (`match_elo.*_before` only).
- `src/tennis_analytics/prediction/modeling.py`: `SplitConfig`, `SymmetricLogisticModel`, `SymmetricLightGBMModel`, time-split benchmark runner, and joblib + `.metadata.json` artifact persistence.
- `src/tennis_analytics/prediction/inference.py`: `load_inference_context()` (single-scan `CROSS JOIN LATERAL` latest Elo + `PlayerStateTracker` replay), `load_player_profiles()`, `score_match_snapshots()`, and `predict_match()`.
- `src/tennis_analytics/prediction/historical.py`: `classify_evaluation_split()`, `predict_match_as_of()` (strict `< as_of_date` time-machine predictor), and `replay_historical_match()` (exact canonical pre-match replay & outcome verification).

---

## 2. Chronological Elo & Surface Elo Ratings (`elo.py`)

Matches are processed per `tour` in canonical chronological order `(tourney_date, tourney_id, round_order, match_num)`:

- **Formulas (`EloConfig`):** Initial rating `1500.0` overall and per surface; expected win probability $E_A = 1 / (1 + 10^{(R_B - R_A)/400})$; dynamic experience-decayed $K(n) = 250 / (n + 5)^{0.4}$ with a `1.1x` Grand Slam (`tourney_level = 'G'`) multiplier; update $R_W' = R_W + K(n_W)(1 - E_W)$, $R_L' = R_L - K(n_L)(1 - E_W)$.
- **Completion-status policy:** `completed` and `retired` update ratings (`elo_updated = TRUE`; `80,326` ATP matches across curated `2000–2026`). `walkover`, `abandoned`, and `default` keep `elo_updated = FALSE` and `*_after = *_before` (`462` matches) while preserving 1:1 row parity in `match_elo`.
- **Isolated surface pools & `NULL` surfaces:** Each non-null surface maintains an independent rating pool; the `53` Davis Cup matches with `surface IS NULL` update overall Elo and store `NULL` in all 6 surface Elo/count columns. `blended_elo(overall, surface, surface_weight=0.5)` combines overall and surface Elo (falling back to overall when surface is `NULL`).
- **Inactivity decay policy:** `match_elo` persists the un-tuned canonical baseline (`inactivity_decay_factor = 0.0`). Validation sensitivity tests (`2022–2023`, `notebooks/02_elo_ratings_evaluation.ipynb`) showed that mean reversion beyond `180` days off tour reduces blended log loss (`0.6276 → 0.6238`), motivating explicit layoff features in the ML pipeline rather than baking tuned decay into DB storage.

### Peak Overall Elo Leaders (`ATP 2000–2026`)

| Rank | Player | Peak Overall Elo | Peak Season | Peak Tournament |
| ---: | --- | ---: | ---: | --- |
| 1 | Novak Djokovic | `2460.9` | 2016 | Dubai |
| 2 | Jannik Sinner | `2434.0` | 2026 | Roland Garros |
| 3 | Carlos Alcaraz | `2386.6` | 2026 | Indian Wells Masters |
| 4 | Rafael Nadal | `2382.3` | 2013 | Beijing |
| 5 | Roger Federer | `2365.5` | 2007 | Dubai |

### Elo Validation Insights (`2022–2023`)
- Blending surface Elo reduces validation log loss most on **Clay** (`0.6549 → 0.6405`, `-0.0143`), followed by **Grass** (`-0.0062`) and **Hard** (`-0.0033`), with the sweep minimum (`w = 0.4`, `0.6272`) nearly identical to the canonical 50/50 blend (`0.6276`, peak accuracy `0.6491`).
- Best-of-5 matches are substantially more predictable (`0.5457` log loss, `72.0%` accuracy) than Best-of-3 (`0.6453` log loss, `63.4%` accuracy).

---

## 3. Leakage-Free ML Match Prediction (`prediction/`)

### Zero-Leakage & Symmetry Guarantees
1. **Strictly pre-match SQL fetch:** `fetch_matches_for_features()` selects only `match_elo.*_before` columns (never `*_after`) and never selects `matches.score`.
2. **Emit-before-update chronological pass:** Every match's feature row is emitted strictly before `PlayerStateTracker.update_after_match()` advances rolling form, serve/return windows, H2H, and fatigue/layoff state (verified by future-perturbation invariance tests in `tests/test_features.py`).
3. **Consistent exclusions:** Walkovers, defaults, and abandoned matches never mutate rolling/H2H/fatigue state; walkovers and `has_stat_anomaly = TRUE` rows never enter rolling serve/return windows.
4. **Deterministic symmetric targets:** `p1`/`p2` orientation is chosen via a `blake2b` hash of `(seed, match_uid)` so `p1_win` stays balanced (~50%) and slice-invariant.
5. **Exact order symmetry (`P(A, B) + P(B, A) == 1.0` to `1e-12`):**
   - **`SymmetricLogisticModel`:** `34` antisymmetric features, constant `0.0` imputation, `StandardScaler(with_mean=False)`, `LogisticRegression(fit_intercept=False)` (`best C = 2.0` on `val`). Drivers are exact log-odds `coef_j * x_scaled_j`.
   - **`SymmetricLightGBMModel`:** All `39` features, trained on mirrored `(p1, p2)` + `(p2, p1)` pairs with validation early stopping (`num_leaves=15, max_depth=4, min_child_samples=250, reg_lambda=10.0, learning_rate=0.02, best_iteration=1460`), swap-symmetrized probabilities, and swap-symmetrized TreeSHAP drivers (`pred_contrib=True`).

### Feature Groups (`34` Antisymmetric + `5` Context = `39` Features)

| Group | Features | Notes |
| --- | --- | --- |
| **Pre-match Elo & experience** | `overall_elo_diff`, `surface_elo_diff`, `blended_elo_diff`, `blended_elo_prob_centered`, `log_matches_played_diff`, `log_surface_matches_diff` | Strictly from `match_elo.*_before`; 50/50 blend with overall fallback on `NULL` surface |
| **Elo × context interactions** | `blended_elo_diff_x_bo5`, `blended_elo_diff_x_slam`, `surface_elo_diff_x_clay`, `surface_elo_diff_x_grass` | Antisymmetric interactions capturing Bo5 variance reduction and surface effects |
| **Rankings & points** | `log_rank_diff` (`log(r2) - log(r1)`), `log_rank_points_diff`, `unranked_diff` | Pre-match ATP snapshot (`NaN` when unranked) |
| **Rolling recent form** | `form_win_rate_10_diff`, `form_win_rate_25_diff`, `surface_form_win_rate_15_diff` | Prior rated matches (`completed` + `retired`) |
| **Rolling serve & return** | `rolling_service_pts_won_diff`, `rolling_return_pts_won_diff`, `rolling_ace_rate_diff`, `rolling_df_rate_diff`, `rolling_first_serve_won_diff`, `rolling_bp_saved_diff`, `rolling_bp_converted_diff` | Weighted ratio-of-sums over last `20` stat-valid matches |
| **Head-to-Head** | `h2h_win_diff`, `h2h_smoothed_rate_diff`, `h2h_surface_win_diff` | Prior rated H2H; smoothed rate `(w1 - w2) / (total + 2)` |
| **Player profile** | `age_diff`, `height_diff`, `lefty_diff` | Pre-match age + canonical `players` height/hand |
| **Fatigue, rest & layoff** | `log_days_since_prev_tourney_diff`, `long_layoff_diff` (`>180d`), `tourney_matches_played_diff`, `tourney_minutes_played_diff`, `recent_matches_14d_diff` | Preserves prior-tournament layoff across rounds of the same `tourney_id` |
| **Tournament context** *(LightGBM only)* | `is_best_of_5`, `surface_code`, `indoor_code`, `tourney_level_code`, `draw_size` | Swap-invariant context features (`500`/`250` distinct levels, `'O'`/`'I'` court setting) for conditional splits |

---

## 4. Time-Split Benchmark Results (`seed = 42`, Curated `2000–2026`)

Chronological state warms up from `2000–2001`; models are fit on `train` (`2002–2021`, `59,005` rated matches), tuned and selected strictly on `val` (`2022–2023`, `5,873` matches), and scored once on the full 3-year held-out `test` (`2024–2026`, `8,784` matches):

| Split | Seasons | Model | Matches | Log Loss | Brier Score | ECE | Accuracy |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `train` | `2002–2021` | `higher_rank` | 57,687 | — | — | — | 0.6604 |
| `train` | `2002–2021` | `overall_elo` | 59,005 | 0.6098 | 0.2108 | 0.0322 | 0.6672 |
| `train` | `2002–2021` | `surface_elo` | 59,005 | 0.6141 | 0.2125 | 0.0378 | 0.6640 |
| `train` | `2002–2021` | `blended_elo_50` | 59,005 | 0.6016 | 0.2076 | 0.0217 | 0.6731 |
| `train` | `2002–2021` | `logistic_regression` | 59,005 | 0.5781 | 0.1979 | 0.0029 | 0.6906 |
| `train` | `2002–2021` | `lightgbm` *(selected)* | 59,005 | 0.5580 | 0.1899 | 0.0129 | 0.7045 |
| `val` | `2022–2023` | `higher_rank` | 5,809 | — | — | — | 0.6416 |
| `val` | `2022–2023` | `overall_elo` | 5,873 | 0.6340 | 0.2206 | 0.0554 | 0.6454 |
| `val` | `2022–2023` | `surface_elo` | 5,873 | 0.6435 | 0.2243 | 0.0636 | 0.6395 |
| `val` | `2022–2023` | `blended_elo_50` | 5,873 | 0.6273 | 0.2183 | 0.0468 | 0.6490 |
| `val` | `2022–2023` | `logistic_regression` | 5,873 | 0.6019 | 0.2083 | 0.0248 | 0.6610 |
| `val` | `2022–2023` | **`lightgbm` *(selected)*** | **5,873** | **0.5987** | **0.2070** | **0.0202** | **0.6712** |
| `test` *(held out)* | `2024–2026` | `higher_rank` | 8,669 | — | — | — | 0.6416 |
| `test` *(held out)* | `2024–2026` | `overall_elo` | 8,784 | 0.6372 | 0.2222 | 0.0521 | 0.6441 |
| `test` *(held out)* | `2024–2026` | `surface_elo` | 8,784 | 0.6482 | 0.2268 | 0.0614 | 0.6372 |
| `test` *(held out)* | `2024–2026` | `blended_elo_50` | 8,784 | 0.6331 | 0.2209 | 0.0522 | 0.6395 |
| `test` *(held out)* | `2024–2026` | `logistic_regression` | 8,784 | 0.6073 | 0.2106 | **0.0258** | 0.6596 |
| `test` *(held out)* | `2024–2026` | **`lightgbm` *(selected)*** | **8,784** | **0.6061** | **0.2102** | 0.0268 | **0.6598** |

### Held-Out Test (`2024–2026`) by Surface & Format

| Segment | Matches | Blended Elo Log Loss | Logistic Log Loss | LightGBM Log Loss | LightGBM Δ Log Loss | LightGBM Brier | LightGBM Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Hard** | 5,240 | 0.6296 | 0.6049 | **0.6036** | `-0.0260` | 0.2092 | 0.6627 |
| **Clay** | 2,628 | 0.6428 | **0.6128** | 0.6138 | `-0.0290` | 0.2132 | 0.6537 |
| **Grass** | 916 | 0.6245 | 0.6059 | **0.6045** | `-0.0200` | 0.2099 | 0.6616 |
| **Best-of-3** | 7,244 | 0.6472 | 0.6204 | **0.6198** | `-0.0274` | 0.2162 | 0.6457 |
| **Best-of-5** | 1,540 | 0.5663 | 0.5460 | **0.5450** | `-0.0214` | 0.1834 | 0.7266 |

---

## 5. Live Inference & Artifact Persistence (`inference.py`)

- **Zero train–serve skew:** `load_inference_context(conn, tour="atp")` loads canonical player metadata (`players`), latest post-match overall & surface Elo (`match_elo`), and replays `PlayerStateTracker` via `replay_player_state_tracker()` so `predict_match(...)` calls the exact same `compute_pair_features()` used in training.
- **Caching:** Pass preloaded `context` and `artifact` into `predict_match(...)` for millisecond predictions (used by the Streamlit app).
- **Local artifacts:** `models/atp_match_predictor.joblib` and `models/atp_match_predictor.metadata.json` are generated by `scripts/train_model.py` and excluded from Git via `.gitignore`.
- **Python usage:**
  ```python
  from tennis_analytics.prediction import predict_match

  pred = predict_match(
      "Jannik Sinner",
      "Carlos Alcaraz",
      surface="Hard",
      tourney_level="500",
      best_of=3,
      indoor="I",
  )
  print(pred.p_player_a_win, pred.blended_elo_prob_a, pred.top_drivers[:5])
  ```

---

## 6. Historical "Time-Machine" Prediction & Real Match Replay (`historical.py`)

Both historical modes reuse the exact same `PlayerStateTracker`, `compute_pair_features()`, and `score_match_snapshots()` pipeline as training and live inference while querying only matches involving `(player_a, player_b)` via a disjoint two-branch indexed `UNION ALL` (zero duplicate H2H rows; bit-for-bit identical to full-tour replay because `PlayerStateTracker` has no cross-player dependencies and `match_elo` is precomputed in PostgreSQL):

- **Hypothetical Past Matchups (`predict_match_as_of`):**
  - Strictly filters `t.tourney_date < as_of_date` so same-week and future results never leak.
  - Reconstructs historical overall/surface Elo (`*_elo_after`), match counts, rankings, age at `as_of_date`, rolling form/serve/return stats, H2H, and layoff/inactivity state; players with `0` prior matches fall back cleanly to initial `1500.0` Elo.
  - In `scripts/predict_match.py` and the Streamlit app, matchup predictions default to `date.today()` (using all DB matches when today is past the latest DB week, or automatically rewinding when `--as-of` / Match Date is in the past).
- **Real Match Replay & Verification (`replay_historical_match`):**
  - Reads the target match's exact `match_elo.*_before` ratings (never `*_after`), pre-match rank/age, and tournament context, and replays all prior pair matches satisfying the strict canonical tuple inequality `(t.tourney_date, m.tourney_id, round_order, m.match_num) < target_key`.
  - Captures earlier rounds inside the **same tournament** (exact `tourney_matches_played` and `tourney_minutes_played`) and guarantees bit-for-bit parity (`1e-12`) with `build_feature_dataset()`.
  - Compares pre-match ML vs. Blended Elo against the actual winner and score using exact per-match log loss, Brier score, and winner hit/miss, flags unrated matches (`walkover`, `abandoned`, `default`), and classifies every match dynamically against `artifact.split_config` (`burn_in` / `train` / `val` / `test` / `post_test`).
- **Python usage:**
  ```python
  from datetime import date
  from tennis_analytics.prediction import predict_match_as_of, replay_historical_match

  hist = predict_match_as_of(
      "Rafael Nadal",
      "Roger Federer",
      date(2008, 5, 25),
      surface="Clay",
      tourney_level="G",
      best_of=5,
      indoor="O",
  )
  replay = replay_historical_match("atp:2025-540:127")
  print(replay.evaluation_split, replay.ml_prob_actual_winner, replay.ml_log_loss)
  ```

---

## 7. Milestone 9 Feature-Engineering Experiment (Evaluated & Closed)

`notebooks/04_layoff_and_staleness_ablation.ipynb` documents a full empirical audit (`2002–2023`, `129,756` player appearances) and validation-only ablation (`train: 2002–2021` → `val: 2022–2023`) testing `18` strictly pre-match candidate features across four families: prior retirement/walkover/`PR` injury proxies, finer layoff tiers (`60d/90d/120d` + `>45d` excess), comeback-rust decay & `90d/180d` activity counts, and Elo-staleness interactions.

- **Empirical finding:** Un-decayed Blended Elo systematically overrates high-Elo players returning from `>90d` absences (`-6.8%` at `1600–1800`, `-10.9%` at `1800–2000`, `-19.1%` at `>=2000`), while `<1600` players show no bias (`+0.4%`).
- **Validation pruning:** Noisy medical-reason proxies (retirement losses, walkover withdrawals, `PR` entry) hurt validation relative to a purely factual `6`-feature staleness/rust/activity subset (`F5`: `excess_layoff_45d_diff`, `comeback_rust_diff`, `log_matches_90d_diff`, `log_matches_180d_diff`, `stale_elo_pos_layoff_diff`, `stale_elo_low_act_diff`), which improved `2022–2023` validation on both full-tuned LightGBM (`0.5987 → 0.5975`, Brier `0.2070 → 0.2065`) and Logistic Regression (`0.6019 → 0.6005`, Brier `0.2083 → 0.2078`).
- **Held-out test check & decision:** When prototyped end-to-end and evaluated once on unseen `2024–2026` test (`8,784` matches), `F5` did not generalize in aggregate (`lightgbm`: `0.6061 → 0.6064` log loss, `0.2102 → 0.2103` Brier; `logistic_regression`: `0.6073 → 0.6084` log loss). Because the existing `39`-feature model already captures layoff duration (`log_days_since_prev_tourney_diff`, `long_layoff_diff`) alongside naturally decaying 52-week ranking points (`log_rank_points_diff`), we intentionally **did not ship** the `6` extra features and kept the leaner `39`-feature production model unchanged.
