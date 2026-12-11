"""Shared probabilistic scoring and calibration metrics for Elo and ML evaluation."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd

_PROB_EPS = 1e-15


def _validate_binary_inputs(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
    *,
    metric_name: str,
) -> tuple[list[int], list[float]]:
    """Validate equal-length non-empty binary targets and probability predictions."""
    targets = list(y_true)
    probs = list(y_prob)
    if len(targets) != len(probs):
        raise ValueError("y_true and y_prob must have identical length.")
    if not targets:
        raise ValueError(f"Cannot compute {metric_name} on an empty sequence.")

    validated_targets: list[int] = []
    validated_probs: list[float] = []
    for y, p in zip(targets, probs, strict=True):
        if y not in (0, 1):
            raise ValueError(f"y_true values must be 0 or 1, got {y!r}.")
        validated_targets.append(int(y))
        validated_probs.append(float(p))
    return validated_targets, validated_probs


def binary_log_loss(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
    *,
    eps: float = _PROB_EPS,
) -> float:
    """Compute mean binary cross-entropy (log loss) with safe probability clipping."""
    targets, probs = _validate_binary_inputs(y_true, y_prob, metric_name="log loss")
    total = 0.0
    for y, p in zip(targets, probs, strict=True):
        p_clipped = min(max(p, eps), 1.0 - eps)
        total += -math.log(p_clipped) if y == 1 else -math.log(1.0 - p_clipped)
    return total / len(targets)


def binary_brier_score(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
) -> float:
    """Compute mean Brier score `mean((y_prob - y_true) ** 2)`."""
    targets, probs = _validate_binary_inputs(y_true, y_prob, metric_name="Brier score")
    total = 0.0
    for y, p in zip(targets, probs, strict=True):
        diff = p - float(y)
        total += diff * diff
    return total / len(targets)


def binary_accuracy(
    y_true: Sequence[int] | np.ndarray | pd.Series,
    y_prob: Sequence[float] | np.ndarray | pd.Series,
) -> float:
    """Compute symmetric accuracy, crediting exact 0.5 ties as 0.5."""
    targets, probs = _validate_binary_inputs(y_true, y_prob, metric_name="accuracy")
    correct = 0.0
    for y, p in zip(targets, probs, strict=True):
        if p == 0.5:
            correct += 0.5
        elif (p > 0.5 and y == 1) or (p < 0.5 and y == 0):
            correct += 1.0
    return correct / len(targets)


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
