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
python scripts/predict_match.py "Jannik Sinner" "Carlos Alcaraz" --surface Hard --level G --best-of 5
pytest -v                                  # unit + PostgreSQL integration tests
```

### Package Layout
- `src/tennis_analytics/metrics.py`: shared `binary_log_loss`, `binary_brier_score`, `binary_accuracy`, `expected_calibration_error`, and `calibration_curve_table` (re-exported in `elo.py` and `prediction/modeling.py`).
- `src/tennis_analytics/elo.py`: pure chronological Elo engine, baseline evaluator, and `match_elo` bulk loader.
- `src/tennis_analytics/prediction/state.py`: `FeatureConfig`, `PlayerPreMatchSnapshot`, `PlayerStateTracker`, and `replay_player_state_tracker()` — single source of truth for chronological rolling/H2H/fatigue state.
- `src/tennis_analytics/prediction/features.py`: pairwise antisymmetric feature math (`compute_pair_features`), deterministic `blake2b`-hashed `p1`/`p2` dataset builder, and read-only SQL fetcher (`match_elo.*_before` only).
- `src/tennis_analytics/prediction/modeling.py`: `SplitConfig`, `SymmetricLogisticModel`, `SymmetricLightGBMModel`, time-split benchmark runner, and joblib + `.metadata.json` artifact persistence.
- `src/tennis_analytics/prediction/inference.py`: `load_inference_context()` (single-scan `CROSS JOIN LATERAL` latest Elo + `PlayerStateTracker` replay) and `predict_match()`.

---

## 2. Chronological Elo & Surface Elo Ratings (`elo.py`)

Matches are processed per `tour` in canonical chronological order `(tourney_date, tourney_id, round_order, match_num)`:

- **Formulas (`EloConfig`):** Initial rating `1500.0` overall and per surface; expected win probability $E_A = 1 / (1 + 10^{(R_B - R_A)/400})$; dynamic experience-decayed $K(n) = 250 / (n + 5)^{0.4}$ with a `1.1x` Grand Slam (`tourney_level = 'G'`) multiplier; update $R_W' = R_W + K(n_W)(1 - E_W)$, $R_L' = R_L - K(n_L)(1 - E_W)$.
- **Completion-status policy:** `completed` and `retired` update ratings (`elo_updated = TRUE`; `80,217` ATP matches across full `2000–2026`). `walkover`, `abandoned`, and `default` keep `elo_updated = FALSE` and `*_after = *_before` (`463` matches) while preserving 1:1 row parity in `match_elo`.
- **Isolated surface pools & `NULL` surfaces:** Each non-null surface maintains an independent rating pool; the `53` Davis Cup matches with `surface IS NULL` update overall Elo and store `NULL` in all 6 surface Elo/count columns. `blended_elo(overall, surface, surface_weight=0.5)` combines overall and surface Elo (falling back to overall when surface is `NULL`).
- **Inactivity decay policy:** `match_elo` persists the un-tuned canonical baseline (`inactivity_decay_factor = 0.0`). Validation sensitivity tests (`2022–2023`, `notebooks/02_elo_ratings_evaluation.ipynb`) showed that mean reversion beyond `180` days off tour reduces blended log loss (`0.6276 → 0.6238`), motivating explicit layoff features in the ML pipeline rather than baking tuned decay into DB storage.

### Peak Overall Elo Leaders (`ATP 2000–2026`)

| Rank | Player | Peak Overall Elo | Peak Season | Peak Tournament |
| ---: | --- | ---: | ---: | --- |
| 1 | Novak Djokovic | `2460.8` | 2016 | Dubai |
| 2 | Jannik Sinner | `2433.5` | 2026 | Roland Garros |
| 3 | Carlos Alcaraz | `2385.8` | 2026 | Indian Wells Masters |
| 4 | Rafael Nadal | `2382.2` | 2013 | Beijing |
| 5 | Roger Federer | `2365.4` | 2007 | Dubai |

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
   - **`SymmetricLightGBMModel`:** All `38` features, trained on mirrored `(p1, p2)` + `(p2, p1)` pairs with validation early stopping (`num_leaves=15, max_depth=4, min_child_samples=150, reg_lambda=10.0, learning_rate=0.02, best_iteration=1484`), swap-symmetrized probabilities, and swap-symmetrized TreeSHAP drivers (`pred_contrib=True`).

### Feature Groups (`34` Antisymmetric + `4` Context = `38` Features)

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
| **Tournament context** *(LightGBM only)* | `is_best_of_5`, `surface_code`, `tourney_level_code`, `draw_size` | Swap-invariant context features for conditional splits |

---

## 4. Time-Split Benchmark Results (`seed = 42`)

Chronological state warms up from `2000–2001`; models are fit on `train` (`2002–2021`, `58,911` rated matches), tuned and selected strictly on `val` (`2022–2023`, `5,863` matches), and scored once on the full 3-year held-out `test` (`2024–2026`, `8,784` matches):

| Split | Seasons | Model | Matches | Log Loss | Brier Score | ECE | Accuracy |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `train` | `2002–2021` | `higher_rank` | 57,508 | — | — | — | 0.6602 |
| `train` | `2002–2021` | `overall_elo` | 58,911 | 0.6098 | 0.2108 | 0.0323 | 0.6671 |
| `train` | `2002–2021` | `surface_elo` | 58,911 | 0.6142 | 0.2126 | 0.0379 | 0.6637 |
| `train` | `2002–2021` | `blended_elo_50` | 58,911 | 0.6016 | 0.2076 | 0.0218 | 0.6731 |
| `train` | `2002–2021` | `logistic_regression` | 58,911 | 0.5785 | 0.1981 | 0.0047 | 0.6907 |
| `train` | `2002–2021` | `lightgbm` *(selected)* | 58,911 | 0.5598 | 0.1908 | 0.0127 | 0.7030 |
| `val` | `2022–2023` | `higher_rank` | 5,794 | — | — | — | 0.6414 |
| `val` | `2022–2023` | `overall_elo` | 5,863 | 0.6345 | 0.2208 | 0.0557 | 0.6448 |
| `val` | `2022–2023` | `surface_elo` | 5,863 | 0.6438 | 0.2244 | 0.0630 | 0.6399 |
| `val` | `2022–2023` | `blended_elo_50` | 5,863 | 0.6276 | 0.2184 | 0.0465 | 0.6491 |
| `val` | `2022–2023` | `logistic_regression` | 5,863 | 0.6024 | 0.2085 | 0.0241 | 0.6621 |
| `val` | `2022–2023` | **`lightgbm` *(selected)*** | **5,863** | **0.5992** | **0.2073** | **0.0173** | **0.6718** |
| `test` *(held out)* | `2024–2026` | `higher_rank` | 8,660 | — | — | — | 0.6415 |
| `test` *(held out)* | `2024–2026` | `overall_elo` | 8,784 | 0.6372 | 0.2222 | 0.0517 | 0.6441 |
| `test` *(held out)* | `2024–2026` | `surface_elo` | 8,784 | 0.6481 | 0.2267 | 0.0606 | 0.6378 |
| `test` *(held out)* | `2024–2026` | `blended_elo_50` | 8,784 | 0.6330 | 0.2208 | 0.0514 | 0.6398 |
| `test` *(held out)* | `2024–2026` | `logistic_regression` | 8,784 | 0.6074 | 0.2106 | **0.0227** | **0.6619** |
| `test` *(held out)* | `2024–2026` | **`lightgbm` *(selected)*** | **8,784** | **0.6067** | **0.2105** | 0.0254 | 0.6599 |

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
      tourney_level="G",
      best_of=5,
  )
  print(pred.p_player_a_win, pred.blended_elo_prob_a, pred.top_drivers[:5])
  ```
