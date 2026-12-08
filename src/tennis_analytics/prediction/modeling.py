"""Time-split model training, benchmark progression, calibration, and artifact I/O.

Evaluates a leakage-free progression of models on identical chronological splits:
  1. Higher-ranked player baseline
  2. Overall Elo
  3. Surface Elo
  4. Blended Elo (50/50)
  5. Logistic Regression (strictly antisymmetric, zero-intercept, validation-tuned)
  6. LightGBM (mirrored training + swap-symmetrized inference, validation-tuned)

All hyperparameter and model selection decisions use only the validation split
(`2022-2023` by default); the held-out test split (`2024-2026`) is scored once
for final unbiased reporting.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from tennis_analytics.db import PROJECT_ROOT
from tennis_analytics.elo import (
    binary_accuracy,
    binary_brier_score,
    binary_log_loss,
    expected_win_probability,
)
from tennis_analytics.prediction.features import (
    ALL_FEATURE_COLUMNS,
    ANTISYMMETRIC_FEATURE_COLUMNS,
    DEFAULT_FEATURE_CONFIG,
    FeatureConfig,
    negate_antisymmetric_features,
)

DEFAULT_MODELS_DIR = PROJECT_ROOT / "models"

DEFAULT_LOGISTIC_C_GRID: tuple[float, ...] = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0)

DEFAULT_LGBM_CANDIDATES: tuple[dict[str, Any], ...] = (
    {
        "num_leaves": 7,
        "max_depth": 3,
        "min_child_samples": 150,
        "subsample": 0.8,
        "colsample_bytree": 0.7,
        "reg_lambda": 10.0,
        "reg_alpha": 1.0,
        "learning_rate": 0.02,
    },
    {
        "num_leaves": 15,
        "max_depth": 4,
        "min_child_samples": 150,
        "subsample": 0.8,
        "colsample_bytree": 0.7,
        "reg_lambda": 10.0,
        "reg_alpha": 1.0,
        "learning_rate": 0.02,
    },
    {
        "num_leaves": 15,
        "max_depth": 5,
        "min_child_samples": 250,
        "subsample": 0.8,
        "colsample_bytree": 0.65,
        "reg_lambda": 20.0,
        "reg_alpha": 2.0,
        "learning_rate": 0.02,
    },
    {
        "num_leaves": 31,
        "max_depth": 6,
        "min_child_samples": 250,
        "subsample": 0.8,
        "colsample_bytree": 0.65,
        "reg_lambda": 25.0,
        "reg_alpha": 2.0,
        "learning_rate": 0.02,
    },
)


@dataclass(frozen=True, slots=True)
class SplitConfig:
    """Chronological season boundaries for train, validation, and held-out test."""

    train_start: int = 2002
    train_end: int = 2021
    val_start: int = 2022
    val_end: int = 2023
    test_start: int = 2024
    test_end: int = 2026

    def __post_init__(self) -> None:
        if self.train_start > self.train_end:
            raise ValueError("train_start must be <= train_end.")
        if self.train_end >= self.val_start:
            raise ValueError("train_end must be strictly < val_start (zero temporal overlap).")
        if self.val_start > self.val_end:
            raise ValueError("val_start must be <= val_end.")
        if self.val_end >= self.test_start:
            raise ValueError("val_end must be strictly < test_start (zero temporal overlap).")
        if self.test_start > self.test_end:
            raise ValueError("test_start must be <= test_end.")

    def as_tuples(self) -> tuple[tuple[str, int, int], ...]:
        """Return `(split_name, start_season, end_season)` triples."""
        return (
            ("train", self.train_start, self.train_end),
            ("val", self.val_start, self.val_end),
            ("test", self.test_start, self.test_end),
        )


DEFAULT_SPLIT_CONFIG = SplitConfig()


def split_dataset_by_season(
    dataset: pd.DataFrame,
    config: SplitConfig = DEFAULT_SPLIT_CONFIG,
) -> dict[str, pd.DataFrame]:
    """Partition `dataset` into chronological `train`, `val`, and `test` DataFrames."""
    if "season" not in dataset.columns:
        raise ValueError("Dataset must contain a 'season' column for time splitting.")
    return {
        name: dataset.loc[dataset["season"].between(start, end)].reset_index(drop=True)
        for name, start, end in config.as_tuples()
    }


def expected_calibration_error(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
    *,
    n_bins: int = 10,
) -> float:
    """Compute weighted Expected Calibration Error (ECE) over equal-width bins."""
    if n_bins <= 0:
        raise ValueError("n_bins must be positive.")
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    if len(y) != len(p) or len(y) == 0:
        raise ValueError("y_true and y_prob must be non-empty and have identical length.")

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n_total = len(y)
    for idx in range(n_bins):
        lo, hi = edges[idx], edges[idx + 1]
        if idx == n_bins - 1:
            mask = (p >= lo) & (p <= hi)
        else:
            mask = (p >= lo) & (p < hi)
        count = int(mask.sum())
        if count > 0:
            ece += (count / n_total) * abs(float(y[mask].mean()) - float(p[mask].mean()))
    return float(ece)


def calibration_curve_table(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
    *,
    n_bins: int = 10,
) -> pd.DataFrame:
    """Return reliability bin summary (predicted mean, observed win rate, count)."""
    if n_bins <= 0:
        raise ValueError("n_bins must be positive.")
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    rows: list[dict[str, float | int]] = []
    for idx in range(n_bins):
        lo, hi = float(edges[idx]), float(edges[idx + 1])
        mask = (p >= lo) & (p <= hi) if idx == n_bins - 1 else (p >= lo) & (p < hi)
        count = int(mask.sum())
        if count > 0:
            rows.append(
                {
                    "bin_lower": lo,
                    "bin_upper": hi,
                    "n_matches": count,
                    "mean_predicted": float(p[mask].mean()),
                    "observed_rate": float(y[mask].mean()),
                }
            )
    return pd.DataFrame(rows)


class SymmetricLogisticModel:
    """Zero-intercept antisymmetric logistic regression with exact swap symmetry.

    Uses constant `0.0` imputation (the true neutral value for `p1 - p2` diffs),
    mean-preserving `StandardScaler(with_mean=False)`, and `fit_intercept=False`
    so `P(p1 beats p2) + P(p2 beats p1) == 1.0` holds to machine precision.
    """

    model_name: str = "logistic_regression"

    def __init__(
        self,
        *,
        feature_columns: Sequence[str] = ANTISYMMETRIC_FEATURE_COLUMNS,
        c_value: float = 0.25,
        max_iter: int = 1000,
    ) -> None:
        self.feature_columns: tuple[str, ...] = tuple(feature_columns)
        self.c_value = float(c_value)
        self.max_iter = int(max_iter)
        self.pipeline = Pipeline(
            steps=[
                ("imputer", SimpleImputer(strategy="constant", fill_value=0.0)),
                ("scaler", StandardScaler(with_mean=False)),
                (
                    "clf",
                    LogisticRegression(
                        C=self.c_value,
                        fit_intercept=False,
                        max_iter=self.max_iter,
                        solver="lbfgs",
                    ),
                ),
            ]
        )

    def fit(self, X: pd.DataFrame, y: pd.Series | np.ndarray) -> SymmetricLogisticModel:
        """Fit pipeline on antisymmetric differential features."""
        self.pipeline.fit(X[list(self.feature_columns)], np.asarray(y, dtype=np.int64))
        return self

    def predict_proba_p1(self, X: pd.DataFrame) -> np.ndarray:
        """Predict `P(p1_win = 1)`."""
        probs = self.pipeline.predict_proba(X[list(self.feature_columns)])[:, 1]
        return np.asarray(probs, dtype=np.float64)

    def feature_contributions(self, X: pd.DataFrame) -> pd.DataFrame:
        """Return exact per-feature log-odds contributions `coef_j * x_scaled_j`."""
        imputer: SimpleImputer = self.pipeline.named_steps["imputer"]
        scaler: StandardScaler = self.pipeline.named_steps["scaler"]
        clf: LogisticRegression = self.pipeline.named_steps["clf"]
        x_imputed = imputer.transform(X[list(self.feature_columns)])
        x_scaled = scaler.transform(x_imputed)
        contrib = x_scaled * clf.coef_[0]
        return pd.DataFrame(contrib, columns=list(self.feature_columns), index=X.index)

    def get_params_summary(self) -> dict[str, object]:
        return {
            "model_type": self.model_name,
            "C": self.c_value,
            "n_features": len(self.feature_columns),
        }


class SymmetricLightGBMModel:
    """LightGBM classifier trained with mirrored pairs and exact swap-symmetrized inference."""

    model_name: str = "lightgbm"

    def __init__(
        self,
        *,
        feature_columns: Sequence[str] = ALL_FEATURE_COLUMNS,
        lgbm_params: dict[str, Any] | None = None,
        n_estimators: int = 1500,
        early_stopping_rounds: int = 75,
        random_state: int = 42,
        n_jobs: int = -1,
    ) -> None:
        self.feature_columns: tuple[str, ...] = tuple(feature_columns)
        self.lgbm_params: dict[str, Any] = dict(lgbm_params or DEFAULT_LGBM_CANDIDATES[1])
        self.n_estimators = int(n_estimators)
        self.early_stopping_rounds = int(early_stopping_rounds)
        self.random_state = int(random_state)
        self.n_jobs = int(n_jobs)
        self.model_: lgb.LGBMClassifier | None = None
        self.best_iteration_: int | None = None

    @staticmethod
    def _augment_mirrored(
        X: pd.DataFrame, y: np.ndarray
    ) -> tuple[pd.DataFrame, np.ndarray]:
        """Concatenate original `(X, y)` with swapped `(-X_antisym, 1 - y)`."""
        X_flip = negate_antisymmetric_features(X)
        X_aug = pd.concat([X, X_flip], ignore_index=True)
        y_aug = np.concatenate([y, 1 - y])
        return X_aug, y_aug

    def fit(
        self,
        X_train: pd.DataFrame,
        y_train: pd.Series | np.ndarray,
        *,
        X_val: pd.DataFrame | None = None,
        y_val: pd.Series | np.ndarray | None = None,
    ) -> SymmetricLightGBMModel:
        """Fit LightGBM on mirrored training pairs with optional validation early stopping."""
        cols = list(self.feature_columns)
        X_tr_aug, y_tr_aug = self._augment_mirrored(
            X_train[cols], np.asarray(y_train, dtype=np.int64)
        )

        clf = lgb.LGBMClassifier(
            objective="binary",
            n_estimators=self.n_estimators,
            random_state=self.random_state,
            n_jobs=self.n_jobs,
            verbose=-1,
            **self.lgbm_params,
        )

        if X_val is not None and y_val is not None and not X_val.empty:
            X_va_aug, y_va_aug = self._augment_mirrored(
                X_val[cols], np.asarray(y_val, dtype=np.int64)
            )
            clf.fit(
                X_tr_aug,
                y_tr_aug,
                eval_X=X_va_aug,
                eval_y=y_va_aug,
                eval_metric="binary_logloss",
                callbacks=[
                    lgb.early_stopping(
                        stopping_rounds=self.early_stopping_rounds,
                        verbose=False,
                    )
                ],
            )
            best_iter = getattr(clf, "best_iteration_", None)
            self.best_iteration_ = int(best_iter) if best_iter else self.n_estimators
        else:
            clf.fit(X_tr_aug, y_tr_aug)
            self.best_iteration_ = self.n_estimators

        self.model_ = clf
        return self

    def _require_fitted(self) -> lgb.LGBMClassifier:
        if self.model_ is None:
            raise RuntimeError("SymmetricLightGBMModel must be fitted before prediction.")
        return self.model_

    def predict_proba_p1(self, X: pd.DataFrame) -> np.ndarray:
        """Return swap-symmetrized `P(p1_win = 1)` guaranteeing `P(A,B) + P(B,A) == 1.0`."""
        clf = self._require_fitted()
        cols = list(self.feature_columns)
        X_fwd = X[cols]
        X_rev = negate_antisymmetric_features(X_fwd)
        p_fwd = np.asarray(clf.predict_proba(X_fwd)[:, 1], dtype=np.float64)
        p_rev = np.asarray(clf.predict_proba(X_rev)[:, 1], dtype=np.float64)
        return 0.5 * (p_fwd + (1.0 - p_rev))

    def feature_contributions(self, X: pd.DataFrame) -> pd.DataFrame:
        """Return swap-symmetrized TreeSHAP log-odds contributions per feature."""
        clf = self._require_fitted()
        cols = list(self.feature_columns)
        X_fwd = X[cols]
        X_rev = negate_antisymmetric_features(X_fwd)
        c_fwd = np.asarray(
            clf.booster_.predict(
                X_fwd, pred_contrib=True, num_iteration=self.best_iteration_
            ),
            dtype=np.float64,
        )[:, :-1]
        c_rev = np.asarray(
            clf.booster_.predict(
                X_rev, pred_contrib=True, num_iteration=self.best_iteration_
            ),
            dtype=np.float64,
        )[:, :-1]
        c_sym = 0.5 * (c_fwd - c_rev)
        return pd.DataFrame(c_sym, columns=cols, index=X.index)

    def get_params_summary(self) -> dict[str, object]:
        return {
            "model_type": self.model_name,
            "best_iteration": self.best_iteration_,
            "n_features": len(self.feature_columns),
            **self.lgbm_params,
        }


def _evaluate_predictions(
    split_name: str,
    start_season: int,
    end_season: int,
    model_name: str,
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    total_matches: int,
    include_prob_metrics: bool = True,
) -> dict[str, object]:
    n_scored = len(y_true)
    return {
        "split": split_name,
        "start_season": start_season,
        "end_season": end_season,
        "model": model_name,
        "n_matches": n_scored,
        "coverage": n_scored / total_matches if total_matches > 0 else 0.0,
        "log_loss": binary_log_loss(y_true, y_prob) if include_prob_metrics else float("nan"),
        "brier_score": binary_brier_score(y_true, y_prob) if include_prob_metrics else float("nan"),
        "ece": expected_calibration_error(y_true, y_prob) if include_prob_metrics else float("nan"),
        "accuracy": binary_accuracy(y_true, y_prob),
    }


def _score_baselines_on_split(
    split_df: pd.DataFrame,
    split_name: str,
    start_season: int,
    end_season: int,
    *,
    elo_scale: float = 400.0,
) -> list[dict[str, object]]:
    """Score higher_rank, overall_elo, surface_elo, and blended_elo_50 on a split."""
    if split_df.empty:
        return []

    records: list[dict[str, object]] = []
    n_total = len(split_df)
    y_all = split_df["p1_win"].to_numpy(dtype=np.int64)

    # 1. Higher-ranked player baseline (evaluated on matches where both players are ranked)
    ranked_mask = split_df["p1_rank"].notna() & split_df["p2_rank"].notna()
    if ranked_mask.any():
        r1 = split_df.loc[ranked_mask, "p1_rank"].to_numpy(dtype=np.float64)
        r2 = split_df.loc[ranked_mask, "p2_rank"].to_numpy(dtype=np.float64)
        rank_probs = np.where(r1 < r2, 1.0, np.where(r1 > r2, 0.0, 0.5))
        records.append(
            _evaluate_predictions(
                split_name,
                start_season,
                end_season,
                "higher_rank",
                y_all[ranked_mask.to_numpy()],
                rank_probs,
                total_matches=n_total,
                include_prob_metrics=False,
            )
        )

    # 2-4. Elo baselines (overall, surface with overall fallback, blended)
    p1_o = split_df["p1_elo_before"].to_numpy(dtype=np.float64)
    p2_o = split_df["p2_elo_before"].to_numpy(dtype=np.float64)
    p1_s = split_df["p1_surface_elo_before"].to_numpy(dtype=np.float64)
    p2_s = split_df["p2_surface_elo_before"].to_numpy(dtype=np.float64)
    p1_b = split_df["p1_blended_elo_before"].to_numpy(dtype=np.float64)
    p2_b = split_df["p2_blended_elo_before"].to_numpy(dtype=np.float64)

    overall_probs = np.array(
        [expected_win_probability(a, b, scale=elo_scale) for a, b in zip(p1_o, p2_o, strict=True)],
        dtype=np.float64,
    )
    surface_probs = np.array(
        [
            overall_probs[i]
            if (math.isnan(a) or math.isnan(b))
            else expected_win_probability(a, b, scale=elo_scale)
            for i, (a, b) in enumerate(zip(p1_s, p2_s, strict=True))
        ],
        dtype=np.float64,
    )
    blended_probs = np.array(
        [expected_win_probability(a, b, scale=elo_scale) for a, b in zip(p1_b, p2_b, strict=True)],
        dtype=np.float64,
    )

    for model_name, probs in (
        ("overall_elo", overall_probs),
        ("surface_elo", surface_probs),
        ("blended_elo_50", blended_probs),
    ):
        records.append(
            _evaluate_predictions(
                split_name,
                start_season,
                end_season,
                model_name,
                y_all,
                probs,
                total_matches=n_total,
                include_prob_metrics=True,
            )
        )

    return records


def tune_logistic_regression(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    *,
    c_grid: Sequence[float] = DEFAULT_LOGISTIC_C_GRID,
    feature_columns: Sequence[str] = ANTISYMMETRIC_FEATURE_COLUMNS,
) -> tuple[SymmetricLogisticModel, list[dict[str, float]]]:
    """Select Logistic Regression regularization `C` strictly by validation log loss."""
    y_train = train_df["p1_win"].to_numpy(dtype=np.int64)
    y_val = val_df["p1_win"].to_numpy(dtype=np.int64)

    best_model: SymmetricLogisticModel | None = None
    best_loss = float("inf")
    trials: list[dict[str, float]] = []

    for c_val in c_grid:
        model = SymmetricLogisticModel(
            feature_columns=feature_columns,
            c_value=float(c_val),
        ).fit(train_df, y_train)
        val_probs = model.predict_proba_p1(val_df)
        val_loss = binary_log_loss(y_val, val_probs)
        val_brier = binary_brier_score(y_val, val_probs)
        trials.append({"C": float(c_val), "val_log_loss": val_loss, "val_brier": val_brier})
        if val_loss < best_loss:
            best_loss = val_loss
            best_model = model

    assert best_model is not None
    return best_model, trials


def tune_lightgbm(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    *,
    candidates: Sequence[dict[str, Any]] = DEFAULT_LGBM_CANDIDATES,
    feature_columns: Sequence[str] = ALL_FEATURE_COLUMNS,
    n_estimators: int = 1500,
    early_stopping_rounds: int = 75,
    random_state: int = 42,
    n_jobs: int = -1,
) -> tuple[SymmetricLightGBMModel, list[dict[str, object]]]:
    """Select LightGBM hyperparameters strictly by validation log loss."""
    y_train = train_df["p1_win"].to_numpy(dtype=np.int64)
    y_val = val_df["p1_win"].to_numpy(dtype=np.int64)

    best_model: SymmetricLightGBMModel | None = None
    best_loss = float("inf")
    trials: list[dict[str, object]] = []

    for idx, params in enumerate(candidates):
        model = SymmetricLightGBMModel(
            feature_columns=feature_columns,
            lgbm_params=params,
            n_estimators=n_estimators,
            early_stopping_rounds=early_stopping_rounds,
            random_state=random_state,
            n_jobs=n_jobs,
        ).fit(train_df, y_train, X_val=val_df, y_val=y_val)
        val_probs = model.predict_proba_p1(val_df)
        val_loss = binary_log_loss(y_val, val_probs)
        val_brier = binary_brier_score(y_val, val_probs)
        trials.append(
            {
                "candidate": idx,
                "num_leaves": params.get("num_leaves"),
                "min_child_samples": params.get("min_child_samples"),
                "reg_lambda": params.get("reg_lambda"),
                "best_iteration": model.best_iteration_,
                "val_log_loss": val_loss,
                "val_brier": val_brier,
            }
        )
        if val_loss < best_loss:
            best_loss = val_loss
            best_model = model

    assert best_model is not None
    return best_model, trials


@dataclass(frozen=True, slots=True)
class TrainedModelArtifact:
    """Self-contained persisted match prediction artifact."""

    tour: str
    model_name: str
    estimator: SymmetricLogisticModel | SymmetricLightGBMModel
    feature_columns: tuple[str, ...]
    feature_config: FeatureConfig
    split_config: SplitConfig
    seed: int
    trained_at_utc: str
    model_params: dict[str, object]
    benchmarks: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class TrainingRunResult:
    """Full output of `train_and_evaluate_models`, including both fitted models."""

    benchmarks: pd.DataFrame
    logistic_model: SymmetricLogisticModel
    lightgbm_model: SymmetricLightGBMModel
    selected_model_name: str
    artifact: TrainedModelArtifact
    logistic_trials: list[dict[str, float]]
    lightgbm_trials: list[dict[str, object]]
    elapsed_seconds: float


def train_and_evaluate_models(
    dataset: pd.DataFrame,
    *,
    tour: str = "atp",
    split_config: SplitConfig = DEFAULT_SPLIT_CONFIG,
    feature_config: FeatureConfig = DEFAULT_FEATURE_CONFIG,
    seed: int = 42,
    select_model: str = "auto",
    logistic_c_grid: Sequence[float] = DEFAULT_LOGISTIC_C_GRID,
    lgbm_candidates: Sequence[dict[str, Any]] = DEFAULT_LGBM_CANDIDATES,
    lgbm_n_estimators: int = 1500,
    lgbm_early_stopping_rounds: int = 75,
    n_jobs: int = -1,
) -> TrainingRunResult:
    """Run the full benchmark progression, select best model on `val`, and build artifact."""
    if select_model not in ("auto", "logistic_regression", "lightgbm"):
        raise ValueError(
            "select_model must be one of 'auto', 'logistic_regression', or 'lightgbm'."
        )

    t0 = time.perf_counter()
    splits = split_dataset_by_season(dataset, config=split_config)
    train_df = splits["train"]
    val_df = splits["val"]
    test_df = splits["test"]

    if train_df.empty or val_df.empty:
        raise ValueError(
            f"Train ({len(train_df)}) and validation ({len(val_df)}) splits must be non-empty."
        )

    # Tune ML models strictly using `train` + `val` (never touching `test`).
    logistic_model, logistic_trials = tune_logistic_regression(
        train_df,
        val_df,
        c_grid=logistic_c_grid,
    )
    lightgbm_model, lightgbm_trials = tune_lightgbm(
        train_df,
        val_df,
        candidates=lgbm_candidates,
        n_estimators=lgbm_n_estimators,
        early_stopping_rounds=lgbm_early_stopping_rounds,
        random_state=seed,
        n_jobs=n_jobs,
    )

    # Evaluate all 6 progression models across train, val, and held-out test.
    benchmark_rows: list[dict[str, object]] = []
    for split_name, start_season, end_season in split_config.as_tuples():
        split_df = splits[split_name]
        if split_df.empty:
            continue
        benchmark_rows.extend(
            _score_baselines_on_split(
                split_df,
                split_name,
                start_season,
                end_season,
                elo_scale=feature_config.elo_scale,
            )
        )
        y_split = split_df["p1_win"].to_numpy(dtype=np.int64)
        for ml_model in (logistic_model, lightgbm_model):
            probs = ml_model.predict_proba_p1(split_df)
            benchmark_rows.append(
                _evaluate_predictions(
                    split_name,
                    start_season,
                    end_season,
                    ml_model.model_name,
                    y_split,
                    probs,
                    total_matches=len(split_df),
                    include_prob_metrics=True,
                )
            )

    benchmarks_df = pd.DataFrame(benchmark_rows)

    # Select final model strictly on validation log loss (unless explicitly overridden).
    if select_model == "auto":
        val_ml = benchmarks_df.loc[
            (benchmarks_df["split"] == "val")
            & (benchmarks_df["model"].isin(["logistic_regression", "lightgbm"]))
        ]
        selected_name = str(val_ml.sort_values("log_loss", ascending=True)["model"].iloc[0])
    else:
        selected_name = select_model

    chosen_estimator: SymmetricLogisticModel | SymmetricLightGBMModel = (
        logistic_model if selected_name == "logistic_regression" else lightgbm_model
    )

    def _clean_record(rec: dict[str, object]) -> dict[str, object]:
        return {
            k: (None if isinstance(v, float) and math.isnan(v) else v)
            for k, v in rec.items()
        }

    artifact = TrainedModelArtifact(
        tour=tour.strip().lower(),
        model_name=selected_name,
        estimator=chosen_estimator,
        feature_columns=chosen_estimator.feature_columns,
        feature_config=feature_config,
        split_config=split_config,
        seed=seed,
        trained_at_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        model_params=chosen_estimator.get_params_summary(),
        benchmarks=[_clean_record(r) for r in benchmark_rows],
    )

    return TrainingRunResult(
        benchmarks=benchmarks_df,
        logistic_model=logistic_model,
        lightgbm_model=lightgbm_model,
        selected_model_name=selected_name,
        artifact=artifact,
        logistic_trials=logistic_trials,
        lightgbm_trials=lightgbm_trials,
        elapsed_seconds=time.perf_counter() - t0,
    )


def default_artifact_path(tour: str = "atp") -> Path:
    """Return canonical joblib artifact path for `tour`."""
    return DEFAULT_MODELS_DIR / f"{tour.strip().lower()}_match_predictor.joblib"


def save_model_artifact(
    artifact: TrainedModelArtifact,
    path: Path | None = None,
) -> tuple[Path, Path]:
    """Persist `artifact` via joblib alongside a human-readable `.metadata.json` sidecar."""
    artifact_path = path if path is not None else default_artifact_path(artifact.tour)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, artifact_path, compress=3)

    metadata_path = artifact_path.with_suffix(".metadata.json")
    metadata = {
        "tour": artifact.tour,
        "model_name": artifact.model_name,
        "feature_columns": list(artifact.feature_columns),
        "feature_config": asdict(artifact.feature_config),
        "split_config": asdict(artifact.split_config),
        "seed": artifact.seed,
        "trained_at_utc": artifact.trained_at_utc,
        "model_params": artifact.model_params,
        "benchmarks": artifact.benchmarks,
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return artifact_path, metadata_path


def load_model_artifact(path: Path | None = None, *, tour: str = "atp") -> TrainedModelArtifact:
    """Load and validate a persisted `TrainedModelArtifact`."""
    artifact_path = path if path is not None else default_artifact_path(tour)
    if not artifact_path.exists():
        raise FileNotFoundError(
            f"Model artifact not found at {artifact_path}. Run `python scripts/train_model.py` first."
        )
    loaded = joblib.load(artifact_path)
    if not isinstance(loaded, TrainedModelArtifact):
        raise TypeError(f"Expected TrainedModelArtifact in {artifact_path}, got {type(loaded)!r}.")
    return loaded
