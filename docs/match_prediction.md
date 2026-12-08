# Leakage-Free ML Match Predictor

Reference documentation for the match prediction subpackage (`src/tennis_analytics/prediction/`), training & prediction CLIs (`scripts/train_model.py`, `scripts/predict_match.py`), automated tests (`tests/test_features.py`, `tests/test_modeling.py`, `tests/test_inference.py`), and evaluation notebook (`notebooks/03_match_prediction_evaluation.ipynb`).

---

## 1. Overview & Running the Pipeline

The prediction pipeline is strictly **read-only** against PostgreSQL (`matches`, `tournaments`, `players`, `match_elo`) and writes local model artifacts to `models/` (git-ignored):

```bash
pip install -e ".[dev,eda,ml]"             # install scikit-learn, lightgbm, numpy, joblib
python scripts/train_model.py --dry-run    # benchmark all models without writing artifact
python scripts/train_model.py              # train, tune on val, evaluate on test, save artifact
python scripts/predict_match.py "Jannik Sinner" "Carlos Alcaraz" --surface Hard --level G --best-of 5
pytest -v                                  # unit + PostgreSQL integration tests (43 tests)
```

- **v1 ATP rated dataset (`2000–2026`):** `78,845` rated matches (`completed` + `retired`), built in ~8.4s:
  - `train` (`2002–2021`, post-burn-in after 2000–2001 state warmup): `58,911` matches (`p1_win` rate `0.5013`)
  - `val` (`2022–2023`, strictly used for tuning & model selection): `5,863` matches (`p1_win` rate `0.5059`)
  - `test` (`2024–2026`, held out and scored once): `7,412` matches (`p1_win` rate `0.4958`)

---

## 2. Zero-Leakage Architecture & Symmetry Guarantees

### Strictly Pre-Match Feature Construction (`features.py`)
1. **No post-match columns in SQL fetch:** `fetch_matches_for_features()` joins `match_elo` selecting **only `*_before` columns** (never `*_after`) and never selects `matches.score`.
2. **Emit-before-update chronological pass:** Matches are processed per tour in canonical order `(tour, tourney_date, tourney_id, round_order, match_num)`. Each match's pre-match feature vector is emitted **strictly before** `PlayerStateTracker.update_after_match()` advances rolling form, rolling serve/return windows, H2H counts, and fatigue/layoff state.
3. **Consistent exclusion rules:** Walkovers, defaults, and abandoned matches never update rolling form, H2H, or fatigue state. Walkovers and rows with `has_stat_anomaly = TRUE` never enter rolling serve/return windows (matching `sql/views.sql` and `elo.py`).
4. **Deterministic symmetric `p1`/`p2` assignment:** Each match's `(p1, p2)` orientation is chosen by a `blake2b` hash of `(seed, match_uid)` so `p1_win` stays balanced (~50%) and invariant to dataset slicing.
5. **Automated leakage proofs (`tests/test_features.py`):** Future-perturbation invariance tests confirm that mutating match $k$'s stats/duration or any future match leaves feature rows `0..k` bit-for-bit identical.

### Feature Groups (`34` Antisymmetric + `4` Context = `38` Features)

| Group | Features | Notes |
| --- | --- | --- |
| **Pre-match Elo & experience** | `overall_elo_diff`, `surface_elo_diff`, `blended_elo_diff`, `blended_elo_prob_centered`, `log_matches_played_diff`, `log_surface_matches_diff` | Read strictly from `match_elo.*_before`; `blended_elo` uses 50/50 weight with overall fallback on `NULL` surface |
| **Elo × context interactions** | `blended_elo_diff_x_bo5`, `blended_elo_diff_x_slam`, `surface_elo_diff_x_clay`, `surface_elo_diff_x_grass` | Strictly antisymmetric interactions capturing Best-of-5 variance reduction and Clay/Grass surface effects |
| **Rankings & points** | `log_rank_diff` (`log(r2) - log(r1)`), `log_rank_points_diff`, `unranked_diff` | Pre-match ATP snapshot; missing ranks stored as `NaN` |
| **Rolling recent form** | `form_win_rate_10_diff`, `form_win_rate_25_diff`, `surface_form_win_rate_15_diff` | Strictly prior rated matches (`completed` + `retired`) |
| **Rolling serve & return** | `rolling_service_pts_won_diff`, `rolling_return_pts_won_diff`, `rolling_ace_rate_diff`, `rolling_df_rate_diff`, `rolling_first_serve_won_diff`, `rolling_bp_saved_diff`, `rolling_bp_converted_diff` | Weighted ratio-of-sums over last `20` stat-valid matches |
| **Head-to-Head** | `h2h_win_diff`, `h2h_smoothed_rate_diff`, `h2h_surface_win_diff` | Strictly prior rated H2H; smoothed rate uses `(w1 - w2) / (total + 2)` |
| **Player profile** | `age_diff`, `height_diff`, `lefty_diff` | Pre-match age + canonical `players` height/hand |
| **Fatigue, rest & layoff** | `log_days_since_prev_tourney_diff`, `long_layoff_diff` (`>180d`), `tourney_matches_played_diff`, `tourney_minutes_played_diff`, `recent_matches_14d_diff` | Respects `tourney_date` as tournament start week (preserves prior-tournament layoff across rounds of the same event) |
| **Tournament context** *(LightGBM only)* | `is_best_of_5`, `surface_code`, `tourney_level_code`, `draw_size` | Swap-invariant context features enabling conditional tree splits |

---

## 3. Models & Exact Order Symmetry (`modeling.py`)

Both ML models guarantee exact order invariance (`P(A beats B) + P(B beats A) == 1.0` to `1e-12`) and antisymmetric feature explanations:

- **`SymmetricLogisticModel`:** Uses the `34` strictly antisymmetric features with constant `0.0` imputation (the true neutral value for `p1 - p2` diffs), `StandardScaler(with_mean=False)`, and `LogisticRegression(fit_intercept=False)`. Regularization `C` is tuned on `val` log loss (`best C = 2.0`). Per-feature drivers are exact log-odds contributions `coef_j * x_scaled_j`.
- **`SymmetricLightGBMModel`:** Uses all `38` features, trained on mirrored `(p1, p2)` + `(p2, p1)` pairs with regularized shallow trees and early stopping on `val` log loss (`best candidate: num_leaves=15, max_depth=4, min_child_samples=150, reg_lambda=10.0, learning_rate=0.02, best_iteration=1484`). Predictions are swap-symmetrized (`0.5 * (p(A, B) + 1 - p(B, A))`), and per-feature drivers use swap-symmetrized TreeSHAP (`pred_contrib=True`).

---

## 4. Time-Split Benchmark Results (`seed = 42`)

All probabilistic models are evaluated on the exact same rated match sets (`58,911` train, `5,863` val, `7,412` test). Baselines match Milestone 3 ([elo_ratings.md](elo_ratings.md)) identically.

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
| `test` *(held out)* | `2024–2026` | `higher_rank` | 7,269 | — | — | — | 0.6403 |
| `test` *(held out)* | `2024–2026` | `overall_elo` | 7,412 | 0.6384 | 0.2227 | 0.0543 | 0.6417 |
| `test` *(held out)* | `2024–2026` | `surface_elo` | 7,412 | 0.6496 | 0.2274 | 0.0628 | 0.6367 |
| `test` *(held out)* | `2024–2026` | `blended_elo_50` | 7,412 | 0.6344 | 0.2215 | 0.0535 | 0.6382 |
| `test` *(held out)* | `2024–2026` | `logistic_regression` | 7,412 | 0.6096 | 0.2114 | **0.0254** | **0.6601** |
| `test` *(held out)* | `2024–2026` | **`lightgbm` *(selected)*** | **7,412** | **0.6084** | **0.2111** | 0.0268 | 0.6589 |

### Held-Out Test (`2024–2026`) Breakdown by Surface & Match Format

LightGBM beats `blended_elo_50` consistently on every court surface and in both match formats (`notebooks/03_match_prediction_evaluation.ipynb`):

| Segment | Matches | Blended Elo Log Loss | Logistic Log Loss | LightGBM Log Loss | LightGBM Δ Log Loss | LightGBM Brier | LightGBM Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Hard** | 4,328 | 0.6310 | 0.6055 | **0.6052** | `-0.0258` | 0.2099 | 0.6608 |
| **Clay** | 2,462 | 0.6438 | 0.6166 | **0.6158** | `-0.0280` | 0.2141 | 0.6527 |
| **Grass** | 622 | 0.6205 | 0.6099 | **0.6014** | `-0.0192` | 0.2078 | 0.6704 |
| **Best-of-3** | 6,126 | 0.6491 | 0.6237 | **0.6225** | `-0.0266` | 0.2173 | 0.6438 |
| **Best-of-5** | 1,286 | 0.5644 | 0.5421 | **0.5412** | `-0.0232` | 0.1815 | 0.7309 |

---

## 5. Inference Helper & Artifact Persistence (`inference.py`)

- **Zero train–serve skew:** `load_inference_context(conn, tour="atp")` loads latest post-match Elo ratings from `match_elo`, canonical player metadata from `players`, and replays `PlayerStateTracker` over `matches` so `predict_match(...)` calls the exact same `compute_pair_features()` function used in training.
- **Caching for interactive apps (Milestone 5):** Pass a preloaded `context=ctx` and `artifact=art` into `predict_match(...)` for millisecond predictions without re-querying PostgreSQL.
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
- **Artifacts:** `models/atp_match_predictor.joblib` and `models/atp_match_predictor.metadata.json` are generated locally by `scripts/train_model.py` and excluded from Git via `.gitignore`.
