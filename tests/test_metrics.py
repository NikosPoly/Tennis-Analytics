"""Unit tests for `tennis_analytics.metrics` and `tennis_analytics.db` helpers."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from tennis_analytics.db import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    ROUND_ORDER,
    DatabaseConfig,
    round_order_sql_case,
)
from tennis_analytics.metrics import (
    binary_accuracy,
    binary_brier_score,
    binary_log_loss,
    calibration_curve_table,
    expected_calibration_error,
)


def test_binary_scoring_metrics_values_and_clipping() -> None:
    y = [1, 0, 1, 0]
    p = [0.8, 0.2, 0.5, 0.9]

    expected_ll = (
        -math.log(0.8) - math.log(0.8) - math.log(0.5) - math.log(0.1)
    ) / 4.0
    assert binary_log_loss(y, p) == pytest.approx(expected_ll)

    expected_brier = (0.2**2 + 0.2**2 + 0.5**2 + 0.9**2) / 4.0
    assert binary_brier_score(y, p) == pytest.approx(expected_brier)

    # Correct (0.8, 0.2) = 2.0, exact tie (0.5) = 0.5, wrong (0.9 for y=0) = 0.0 -> 2.5 / 4
    assert binary_accuracy(y, p) == pytest.approx(0.625)

    # Extreme 0.0 / 1.0 probabilities are clipped cleanly without raising or returning inf/nan.
    extreme_ll = binary_log_loss([1, 0], [0.0, 1.0])
    assert math.isfinite(extreme_ll) and extreme_ll > 10.0


def test_binary_metrics_input_validation() -> None:
    with pytest.raises(ValueError, match="identical length"):
        binary_log_loss([1, 0], [0.5])
    with pytest.raises(ValueError, match="empty"):
        binary_brier_score([], [])
    with pytest.raises(ValueError, match="0 or 1"):
        binary_accuracy([2], [0.5])
    with pytest.raises(ValueError, match="n_bins"):
        expected_calibration_error([1, 0], [0.6, 0.4], n_bins=0)
    with pytest.raises(ValueError, match="identical length"):
        expected_calibration_error([1, 0], [0.5])
    with pytest.raises(ValueError, match="n_bins"):
        calibration_curve_table([1, 0], [0.6, 0.4], n_bins=0)


def test_calibration_curve_and_ece_consistency() -> None:
    y = np.array([0, 0, 1, 1, 1, 0])
    p = np.array([0.1, 0.2, 0.85, 0.9, 0.95, 0.85])
    curve = calibration_curve_table(y, p, n_bins=5)

    assert int(curve["n_matches"].sum()) == len(y)
    # Weighted sum of |observed - predicted| across non-empty bins equals ECE.
    manual_ece = float(
        ((curve["n_matches"] / len(y)) * (curve["observed_rate"] - curve["mean_predicted"]).abs()).sum()
    )
    assert expected_calibration_error(y, p, n_bins=5) == pytest.approx(manual_ece)


def test_round_order_sql_case_and_validation() -> None:
    expr = round_order_sql_case("m.round")
    assert expr.startswith("CASE m.round\n")
    for code, order in ROUND_ORDER.items():
        assert f"WHEN '{code}' THEN {order}" in expr
    assert "ELSE 10000\nEND" in expr

    custom = round_order_sql_case("round", unknown_value=999)
    assert custom.startswith("CASE round\n")
    assert "ELSE 999\nEND" in custom

    with pytest.raises(ValueError, match="Invalid SQL column"):
        round_order_sql_case("m.round; DROP TABLE matches")


def test_database_config_from_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    for var in (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ValueError, match="Missing required database"):
        DatabaseConfig.from_env(env_path=empty_env)

    monkeypatch.setenv("POSTGRES_DB", "tennis")
    monkeypatch.setenv("POSTGRES_USER", "tester")
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")

    cfg = DatabaseConfig.from_env(env_path=empty_env)
    assert cfg.host == DEFAULT_HOST
    assert cfg.port == DEFAULT_PORT
    assert cfg.dbname == "tennis"
    assert cfg.user == "tester"
    assert "secret" not in repr(cfg)
    assert cfg.connect_kwargs()["password"] == "secret"

    monkeypatch.setenv("POSTGRES_PORT", "not_a_number")
    with pytest.raises(ValueError, match="Invalid POSTGRES_PORT"):
        DatabaseConfig.from_env(env_path=empty_env)
