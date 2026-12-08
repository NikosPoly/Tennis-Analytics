"""Unit tests for `tennis_analytics.prediction.modeling`."""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tennis_analytics.prediction.features import (
    ALL_FEATURE_COLUMNS,
    ANTISYMMETRIC_FEATURE_COLUMNS,
    build_feature_dataset,
    negate_antisymmetric_features,
)
from tennis_analytics.prediction.modeling import (
    SplitConfig,
    SymmetricLightGBMModel,
    SymmetricLogisticModel,
    calibration_curve_table,
    expected_calibration_error,
    load_model_artifact,
    save_model_artifact,
    split_dataset_by_season,
    train_and_evaluate_models,
)


def _make_synthetic_dataset(n_per_season: int = 80) -> pd.DataFrame:
    """Create a realistic synthetic multi-season dataset where higher Elo wins more often."""
    rng = np.random.default_rng(123)
    rows: list[dict[str, object]] = []
    surfaces = ("Hard", "Clay", "Grass")
    levels = ("A", "M", "G")

    for season in (2020, 2021, 2022, 2023, 2024):
        base_date = date(season, 1, 10)
        for i in range(n_per_season):
            p_a = int(rng.integers(1, 25))
            p_b = int(rng.integers(1, 25))
            while p_b == p_a:
                p_b = int(rng.integers(1, 25))

            # Latent strength proportional to negative player ID (player 1 strongest).
            strength_a = 1900.0 - 25.0 * p_a
            strength_b = 1900.0 - 25.0 * p_b
            prob_a = 1.0 / (1.0 + math.pow(10.0, (strength_b - strength_a) / 400.0))
            a_won = bool(rng.random() < prob_a)
            w_id, l_id = (p_a, p_b) if a_won else (p_b, p_a)
            w_str, l_str = (strength_a, strength_b) if a_won else (strength_b, strength_a)

            surface = surfaces[i % len(surfaces)]
            level = levels[i % len(levels)]
            best_of = 5 if level == "G" else 3
            t_id = f"{season}-{100 + (i // 10)}"
            rows.append(
                {
                    "match_uid": f"atp:{t_id}:{i + 1}",
                    "tour": "atp",
                    "tourney_id": t_id,
                    "season": season,
                    "tourney_date": base_date + timedelta(days=int((i // 10) * 14)),
                    "match_num": i + 1,
                    "round": "R32",
                    "surface": surface,
                    "tourney_level": level,
                    "best_of": best_of,
                    "draw_size": 32,
                    "completion_status": "completed",
                    "minutes": float(rng.integers(60, 180)),
                    "has_stat_anomaly": False,
                    "winner_id": w_id,
                    "loser_id": l_id,
                    "winner_elo_before": w_str + float(rng.normal(0.0, 20.0)),
                    "loser_elo_before": l_str + float(rng.normal(0.0, 20.0)),
                    "winner_matches_before": 50 + i,
                    "loser_matches_before": 50 + i,
                    "winner_surface_elo_before": w_str + float(rng.normal(0.0, 25.0)),
                    "loser_surface_elo_before": l_str + float(rng.normal(0.0, 25.0)),
                    "winner_surface_matches_before": 20 + (i // 2),
                    "loser_surface_matches_before": 20 + (i // 2),
                    "winner_rank": float(w_id * 3),
                    "loser_rank": float(l_id * 3),
                    "winner_rank_points": float(max(100, 6000 - w_id * 200)),
                    "loser_rank_points": float(max(100, 6000 - l_id * 200)),
                    "winner_age": 24.0 + (w_id % 8),
                    "loser_age": 24.0 + (l_id % 8),
                    "winner_height_cm": 182.0 + (w_id % 12),
                    "loser_height_cm": 182.0 + (l_id % 12),
                    "winner_hand": "L" if w_id % 5 == 0 else "R",
                    "loser_hand": "L" if l_id % 5 == 0 else "R",
                    "w_ace": 8,
                    "w_df": 2,
                    "w_svpt": 75,
                    "w_1st_in": 48,
                    "w_1st_won": 38,
                    "w_2nd_won": 16,
                    "w_bp_saved": 3,
                    "w_bp_faced": 4,
                    "l_ace": 5,
                    "l_df": 4,
                    "l_svpt": 75,
                    "l_1st_in": 44,
                    "l_1st_won": 28,
                    "l_2nd_won": 13,
                    "l_bp_saved": 2,
                    "l_bp_faced": 6,
                }
            )

    return build_feature_dataset(pd.DataFrame(rows), seed=42)


def test_split_config_rejects_temporal_overlap() -> None:
    with pytest.raises(ValueError, match="train_end"):
        SplitConfig(train_start=2002, train_end=2022, val_start=2022, val_end=2023)
    with pytest.raises(ValueError, match="val_end"):
        SplitConfig(val_start=2022, val_end=2024, test_start=2024, test_end=2026)


def test_calibration_metrics_perfect_and_miscalibrated() -> None:
    y = np.array([0, 0, 1, 1])
    p_perfect = np.array([0.0, 0.0, 1.0, 1.0])
    assert expected_calibration_error(y, p_perfect, n_bins=5) == pytest.approx(0.0)

    p_const = np.array([0.8, 0.8, 0.8, 0.8])
    # Mean observed rate is 0.5, mean predicted is 0.8 -> ECE == 0.3.
    assert expected_calibration_error(y, p_const, n_bins=5) == pytest.approx(0.3)

    curve = calibration_curve_table(y, p_const, n_bins=5)
    assert len(curve) == 1
    assert int(curve["n_matches"].iloc[0]) == 4
    assert float(curve["observed_rate"].iloc[0]) == pytest.approx(0.5)


def test_models_enforce_exact_swap_symmetry_and_antisymmetric_contributions() -> None:
    dataset = _make_synthetic_dataset(n_per_season=60)
    splits = split_dataset_by_season(
        dataset,
        SplitConfig(
            train_start=2020,
            train_end=2021,
            val_start=2022,
            val_end=2023,
            test_start=2024,
            test_end=2024,
        ),
    )
    train_df, val_df, test_df = splits["train"], splits["val"], splits["test"]
    test_flipped = negate_antisymmetric_features(test_df)

    # 1. Logistic Regression
    lr = SymmetricLogisticModel(c_value=0.25).fit(train_df, train_df["p1_win"])
    p_lr_fwd = lr.predict_proba_p1(test_df)
    p_lr_rev = lr.predict_proba_p1(test_flipped)
    np.testing.assert_allclose(p_lr_fwd + p_lr_rev, 1.0, atol=1e-12)

    c_lr_fwd = lr.feature_contributions(test_df)
    c_lr_rev = lr.feature_contributions(test_flipped)
    np.testing.assert_allclose(c_lr_fwd.to_numpy(), -c_lr_rev.to_numpy(), atol=1e-12)

    # 2. LightGBM
    lgbm = SymmetricLightGBMModel(
        lgbm_params={
            "num_leaves": 7,
            "max_depth": 3,
            "min_child_samples": 15,
            "learning_rate": 0.05,
        },
        n_estimators=50,
        early_stopping_rounds=15,
        random_state=42,
        n_jobs=1,
    ).fit(train_df, train_df["p1_win"], X_val=val_df, y_val=val_df["p1_win"])

    p_lgb_fwd = lgbm.predict_proba_p1(test_df)
    p_lgb_rev = lgbm.predict_proba_p1(test_flipped)
    np.testing.assert_allclose(p_lgb_fwd + p_lgb_rev, 1.0, atol=1e-12)

    c_lgb_fwd = lgbm.feature_contributions(test_df)
    c_lgb_rev = lgbm.feature_contributions(test_flipped)
    np.testing.assert_allclose(c_lgb_fwd.to_numpy(), -c_lgb_rev.to_numpy(), atol=1e-12)


def test_train_and_evaluate_progression_and_artifact_roundtrip(tmp_path: Path) -> None:
    dataset = _make_synthetic_dataset(n_per_season=70)
    split_cfg = SplitConfig(
        train_start=2020,
        train_end=2021,
        val_start=2022,
        val_end=2023,
        test_start=2024,
        test_end=2024,
    )

    result = train_and_evaluate_models(
        dataset,
        tour="atp",
        split_config=split_cfg,
        seed=42,
        logistic_c_grid=(0.1, 0.5),
        lgbm_candidates=(
            {"num_leaves": 7, "max_depth": 3, "min_child_samples": 15, "learning_rate": 0.05},
        ),
        lgbm_n_estimators=40,
        lgbm_early_stopping_rounds=10,
        n_jobs=1,
    )

    # All 6 progression models evaluated on every split.
    expected_models = {
        "higher_rank",
        "overall_elo",
        "surface_elo",
        "blended_elo_50",
        "logistic_regression",
        "lightgbm",
    }
    for split_name in ("train", "val", "test"):
        models_present = set(
            result.benchmarks.loc[result.benchmarks["split"] == split_name, "model"]
        )
        assert models_present == expected_models

    # Both ML models should beat random guessing (0.693) clearly on synthetic signal.
    val_rows = result.benchmarks.loc[result.benchmarks["split"] == "val"].set_index("model")
    assert float(val_rows.loc["logistic_regression", "log_loss"]) < 0.65
    assert float(val_rows.loc["lightgbm", "log_loss"]) < 0.65

    # Artifact save/load round-trip produces bit-for-bit identical predictions.
    artifact_file = tmp_path / "atp_match_predictor.joblib"
    saved_path, metadata_path = save_model_artifact(result.artifact, path=artifact_file)
    assert saved_path.exists()
    assert metadata_path.exists()

    meta = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert meta["tour"] == "atp"
    assert meta["model_name"] == result.selected_model_name
    assert set(meta["feature_columns"]).issubset(set(ALL_FEATURE_COLUMNS))

    loaded = load_model_artifact(saved_path)
    test_df = split_dataset_by_season(dataset, split_cfg)["test"]
    np.testing.assert_allclose(
        result.artifact.estimator.predict_proba_p1(test_df),
        loaded.estimator.predict_proba_p1(test_df),
        atol=1e-12,
    )
