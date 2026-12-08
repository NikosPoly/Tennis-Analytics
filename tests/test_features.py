"""Unit tests for `tennis_analytics.prediction.features` (leakage, symmetry, state)."""

from __future__ import annotations

import math
from collections.abc import Iterator
from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from tennis_analytics.db import get_connection
from tennis_analytics.prediction.features import (
    ALL_FEATURE_COLUMNS,
    ANTISYMMETRIC_FEATURE_COLUMNS,
    CONTEXT_FEATURE_COLUMNS,
    FORBIDDEN_LEAKAGE_COLUMNS,
    FeatureConfig,
    PlayerPreMatchSnapshot,
    build_feature_dataset,
    compute_pair_features,
    fetch_matches_for_features,
    negate_antisymmetric_features,
)


def _make_match_row(
    *,
    tour: str = "atp",
    tourney_id: str = "2022-001",
    season: int = 2022,
    tourney_date: date = date(2022, 1, 10),
    match_num: int = 1,
    round: str = "R32",
    surface: str | None = "Hard",
    tourney_level: str | None = "A",
    best_of: int | None = 3,
    draw_size: int | None = 32,
    completion_status: str = "completed",
    minutes: float | None = 90.0,
    has_stat_anomaly: bool = False,
    winner_id: int = 1,
    loser_id: int = 2,
    winner_elo_before: float = 1600.0,
    loser_elo_before: float = 1500.0,
    winner_matches_before: int = 10,
    loser_matches_before: int = 5,
    winner_surface_elo_before: float | None = 1620.0,
    loser_surface_elo_before: float | None = 1480.0,
    winner_surface_matches_before: int | None = 6,
    loser_surface_matches_before: int | None = 3,
    winner_rank: float | None = 10.0,
    loser_rank: float | None = 40.0,
    winner_rank_points: float | None = 3000.0,
    loser_rank_points: float | None = 1200.0,
    winner_age: float | None = 25.0,
    loser_age: float | None = 27.0,
    winner_height_cm: float | None = 188.0,
    loser_height_cm: float | None = 183.0,
    winner_hand: str | None = "L",
    loser_hand: str | None = "R",
    w_stats: tuple[int | None, ...] = (10, 2, 80, 50, 40, 18, 3, 4),
    l_stats: tuple[int | None, ...] = (4, 5, 70, 40, 24, 12, 2, 6),
) -> dict[str, object]:
    uid = f"{tour}:{tourney_id}:{match_num}"
    if surface is None:
        winner_surface_elo_before = None
        loser_surface_elo_before = None
        winner_surface_matches_before = None
        loser_surface_matches_before = None

    return {
        "match_uid": uid,
        "tour": tour,
        "tourney_id": tourney_id,
        "season": season,
        "tourney_date": tourney_date,
        "match_num": match_num,
        "round": round,
        "surface": surface,
        "tourney_level": tourney_level,
        "best_of": best_of,
        "draw_size": draw_size,
        "completion_status": completion_status,
        "minutes": minutes,
        "has_stat_anomaly": has_stat_anomaly,
        "winner_id": winner_id,
        "loser_id": loser_id,
        "winner_elo_before": winner_elo_before,
        "loser_elo_before": loser_elo_before,
        "winner_matches_before": winner_matches_before,
        "loser_matches_before": loser_matches_before,
        "winner_surface_elo_before": winner_surface_elo_before,
        "loser_surface_elo_before": loser_surface_elo_before,
        "winner_surface_matches_before": winner_surface_matches_before,
        "loser_surface_matches_before": loser_surface_matches_before,
        "winner_rank": winner_rank,
        "loser_rank": loser_rank,
        "winner_rank_points": winner_rank_points,
        "loser_rank_points": loser_rank_points,
        "winner_age": winner_age,
        "loser_age": loser_age,
        "winner_height_cm": winner_height_cm,
        "loser_height_cm": loser_height_cm,
        "winner_hand": winner_hand,
        "loser_hand": loser_hand,
        "w_ace": w_stats[0],
        "w_df": w_stats[1],
        "w_svpt": w_stats[2],
        "w_1st_in": w_stats[3],
        "w_1st_won": w_stats[4],
        "w_2nd_won": w_stats[5],
        "w_bp_saved": w_stats[6],
        "w_bp_faced": w_stats[7],
        "l_ace": l_stats[0],
        "l_df": l_stats[1],
        "l_svpt": l_stats[2],
        "l_1st_in": l_stats[3],
        "l_1st_won": l_stats[4],
        "l_2nd_won": l_stats[5],
        "l_bp_saved": l_stats[6],
        "l_bp_faced": l_stats[7],
    }


def test_no_forbidden_leakage_columns_in_feature_lists() -> None:
    assert set(ALL_FEATURE_COLUMNS).isdisjoint(FORBIDDEN_LEAKAGE_COLUMNS)
    assert len(set(ALL_FEATURE_COLUMNS)) == len(ALL_FEATURE_COLUMNS)
    assert set(ANTISYMMETRIC_FEATURE_COLUMNS).isdisjoint(set(CONTEXT_FEATURE_COLUMNS))


def test_compute_pair_features_exact_antisymmetry() -> None:
    snap_a = PlayerPreMatchSnapshot(
        overall_elo=1820.0,
        surface_elo=1890.0,
        matches_before=120,
        surface_matches_before=45,
        rank=4.0,
        rank_points=6500.0,
        age=23.5,
        height_cm=191.0,
        hand="L",
        form_win_rate_10=0.8,
        form_win_rate_25=0.76,
        surface_form_win_rate_15=0.85,
        rolling_service_pts_won=0.69,
        rolling_return_pts_won=0.41,
        rolling_ace_rate=0.11,
        rolling_df_rate=0.03,
        rolling_first_serve_won=0.77,
        rolling_bp_saved=0.68,
        rolling_bp_converted=0.44,
        days_since_prev_tourney=14,
        tourney_matches_played=3,
        tourney_minutes_played=340.0,
        recent_matches_14d=5,
    )
    snap_b = PlayerPreMatchSnapshot(
        overall_elo=1680.0,
        surface_elo=1650.0,
        matches_before=60,
        surface_matches_before=20,
        rank=22.0,
        rank_points=1900.0,
        age=28.2,
        height_cm=185.0,
        hand="R",
        form_win_rate_10=0.5,
        form_win_rate_25=0.56,
        surface_form_win_rate_15=0.6,
        rolling_service_pts_won=0.64,
        rolling_return_pts_won=0.37,
        rolling_ace_rate=0.08,
        rolling_df_rate=0.04,
        rolling_first_serve_won=0.72,
        rolling_bp_saved=0.61,
        rolling_bp_converted=0.39,
        days_since_prev_tourney=210,
        tourney_matches_played=2,
        tourney_minutes_played=205.0,
        recent_matches_14d=2,
    )

    feats_ab = compute_pair_features(
        snap_a,
        snap_b,
        surface="Clay",
        tourney_level="G",
        best_of=5,
        draw_size=128,
        h2h_p1_wins=5,
        h2h_p2_wins=2,
        h2h_surface_p1_wins=3,
        h2h_surface_p2_wins=1,
    )
    feats_ba = compute_pair_features(
        snap_b,
        snap_a,
        surface="Clay",
        tourney_level="G",
        best_of=5,
        draw_size=128,
        h2h_p1_wins=2,
        h2h_p2_wins=5,
        h2h_surface_p1_wins=1,
        h2h_surface_p2_wins=3,
    )

    for col in ANTISYMMETRIC_FEATURE_COLUMNS:
        assert feats_ab[col] == pytest.approx(-feats_ba[col], abs=1e-12), f"Column {col} not antisymmetric"

    for col in CONTEXT_FEATURE_COLUMNS:
        assert feats_ab[col] == pytest.approx(feats_ba[col], abs=1e-12), f"Context {col} changed on swap"

    # Negation helper on a DataFrame must match swapping inputs exactly.
    df_ab = pd.DataFrame([feats_ab])
    df_flipped = negate_antisymmetric_features(df_ab)
    for col in ALL_FEATURE_COLUMNS:
        assert df_flipped[col].iloc[0] == pytest.approx(feats_ba[col], abs=1e-12)


def test_zero_target_leakage_future_perturbation_invariance() -> None:
    """Mutating match k's stats/duration or any future match must not change features up to k."""
    base_matches = pd.DataFrame(
        [
            _make_match_row(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=1,
                round="R32",
                winner_id=1,
                loser_id=2,
                minutes=85.0,
            ),
            _make_match_row(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=2,
                round="R16",
                winner_id=1,
                loser_id=3,
                minutes=110.0,
            ),
            _make_match_row(
                tourney_id="2022-002",
                tourney_date=date(2022, 2, 14),
                match_num=1,
                round="QF",
                winner_id=2,
                loser_id=1,
                minutes=145.0,
            ),
            _make_match_row(
                tourney_id="2022-003",
                tourney_date=date(2022, 3, 10),
                match_num=1,
                round="SF",
                winner_id=1,
                loser_id=2,
                minutes=95.0,
            ),
        ]
    )

    perturbed = base_matches.copy()
    # Perturb match 2 (index 2) post-match minutes and serve stats dramatically,
    # and flip match 3 (index 3) winner/loser completely.
    perturbed.loc[2, "minutes"] = 350.0
    perturbed.loc[2, "w_ace"] = 50
    perturbed.loc[2, "w_svpt"] = 120
    perturbed.loc[2, "w_1st_won"] = 90
    perturbed.loc[3, "winner_id"] = 2
    perturbed.loc[3, "loser_id"] = 1

    ds_base = build_feature_dataset(base_matches, seed=42)
    ds_pert = build_feature_dataset(perturbed, seed=42)

    # Matches 0, 1, AND match 2 itself must have bit-for-bit identical pre-match features.
    feature_cols = list(ALL_FEATURE_COLUMNS)
    pd.testing.assert_frame_equal(
        ds_base.iloc[:3][feature_cols].reset_index(drop=True),
        ds_pert.iloc[:3][feature_cols].reset_index(drop=True),
        check_exact=True,
    )

    # Match 3 (which comes AFTER match 2) SHOULD reflect match 2's perturbed stats.
    assert ds_base.iloc[3]["rolling_ace_rate_diff"] != ds_pert.iloc[3]["rolling_ace_rate_diff"]


def test_chronological_rolling_stats_h2h_and_fatigue_exact_values() -> None:
    """Verify exact pre-match form, weighted serve/return, H2H, and layoff calculations."""
    # Provide rows deliberately out of chronological order.
    matches = pd.DataFrame(
        [
            # Match 3 (later tournament, 200 days after tourney 1 -> >180-day layoff for player 1)
            _make_match_row(
                tourney_id="2022-020",
                tourney_date=date(2022, 7, 29),
                match_num=1,
                round="R32",
                surface="Hard",
                winner_id=1,
                loser_id=2,
                minutes=100.0,
            ),
            # Match 2 (same tourney 1, R16: player 1 already played 1 match / 80 min)
            _make_match_row(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=2,
                round="R16",
                surface="Hard",
                winner_id=1,
                loser_id=3,
                minutes=120.0,
                w_stats=(8, 2, 60, 40, 30, 12, 1, 2),
                l_stats=(2, 4, 50, 30, 15, 10, 0, 4),
            ),
            # Match 1 (tourney 1, R32: first career match for both 1 and 2)
            _make_match_row(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=1,
                round="R32",
                surface="Hard",
                winner_id=1,
                loser_id=2,
                minutes=80.0,
                w_stats=(10, 0, 100, 60, 48, 22, 4, 5),  # spw = 70/100 = 0.70, ace = 0.10
                l_stats=(5, 5, 100, 50, 30, 20, 2, 6),   # spw = 50/100 = 0.50, rpw for 1 = 50/100 = 0.50
            ),
        ]
    )

    ds = build_feature_dataset(matches, seed=42)
    assert ds["match_uid"].tolist() == [
        "atp:2022-001:1",
        "atp:2022-001:2",
        "atp:2022-020:1",
    ]

    # Match 1: neither player has prior history -> rolling form/stats & days_since_prev are NaN.
    row0 = ds.iloc[0]
    assert math.isnan(row0["form_win_rate_10_diff"])
    assert math.isnan(row0["rolling_service_pts_won_diff"])
    assert math.isnan(row0["log_days_since_prev_tourney_diff"])
    assert row0["h2h_win_diff"] == 0.0
    assert row0["tourney_matches_played_diff"] == 0.0

    # Match 2 (1 vs 3 in same tourney): player 1 has 1 prior match & 80 minutes in 2022-001.
    row1 = ds.iloc[1]
    sign1 = 1.0 if row1["p1_id"] == 1 else -1.0
    assert row1["tourney_matches_played_diff"] == pytest.approx(sign1 * 1.0)
    assert row1["tourney_minutes_played_diff"] == pytest.approx(sign1 * 80.0)
    assert row1["recent_matches_14d_diff"] == pytest.approx(sign1 * 1.0)

    # Match 3 (1 vs 2 on 2022-07-29, 200 days after 2022-01-10):
    # Player 1 is 2-0 (form=1.0), Player 2 is 0-1 (form=0.0), H2H is 1-0 for Player 1.
    # Weighted spw for Player 1: (70 + 42) / (100 + 60) = 112 / 160 = 0.70.
    # Weighted spw for Player 2: 50 / 100 = 0.50 -> diff = +0.20 (from player 1's view).
    # Both have 200 days layoff -> log_days_since_prev_tourney_diff == 0.0, long_layoff_diff == 0.0.
    row2 = ds.iloc[2]
    sign2 = 1.0 if row2["p1_id"] == 1 else -1.0
    assert row2["form_win_rate_10_diff"] == pytest.approx(sign2 * 1.0)
    assert row2["surface_form_win_rate_15_diff"] == pytest.approx(sign2 * 1.0)
    assert row2["rolling_service_pts_won_diff"] == pytest.approx(sign2 * 0.20)
    assert row2["h2h_win_diff"] == pytest.approx(sign2 * 1.0)
    assert row2["h2h_smoothed_rate_diff"] == pytest.approx(sign2 * (1.0 / 3.0))
    assert row2["h2h_surface_win_diff"] == pytest.approx(sign2 * 1.0)
    assert row2["log_days_since_prev_tourney_diff"] == pytest.approx(0.0)
    assert row2["long_layoff_diff"] == pytest.approx(0.0)
    assert row2["tourney_matches_played_diff"] == pytest.approx(0.0)


def test_walkovers_and_stat_anomalies_excluded_from_state_updates() -> None:
    """Walkovers must not update form/H2H/fatigue; stat anomalies must not pollute serve windows."""
    matches = pd.DataFrame(
        [
            # Match 1: walkover (should not appear in output by default and must NOT update state)
            _make_match_row(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=1,
                round="R32",
                completion_status="walkover",
                minutes=None,
                winner_id=1,
                loser_id=2,
                w_stats=(None,) * 8,
                l_stats=(None,) * 8,
            ),
            # Match 2: completed match with stat anomaly (updates form/H2H, NOT serve/return stats)
            _make_match_row(
                tourney_id="2022-002",
                tourney_date=date(2022, 2, 1),
                match_num=1,
                round="R32",
                completion_status="completed",
                has_stat_anomaly=True,
                winner_id=1,
                loser_id=2,
                w_stats=(99, 0, 100, 99, 99, 99, 0, 0),
                l_stats=(0, 0, 100, 50, 10, 10, 0, 0),
            ),
            # Match 3: clean rematch between 1 and 2
            _make_match_row(
                tourney_id="2022-003",
                tourney_date=date(2022, 3, 1),
                match_num=1,
                round="R32",
                completion_status="completed",
                winner_id=1,
                loser_id=2,
            ),
        ]
    )

    ds = build_feature_dataset(matches, seed=42)
    # Walkover excluded from output dataset -> 2 rows left.
    assert ds["match_uid"].tolist() == ["atp:2022-002:1", "atp:2022-003:1"]

    # Entering Match 2, walkover had zero effect: H2H is 0 and form is NaN.
    assert ds.iloc[0]["h2h_win_diff"] == 0.0
    assert math.isnan(ds.iloc[0]["form_win_rate_10_diff"])

    # Entering Match 3, Match 2 updated H2H (1-0) and form, but its anomalous stats were skipped.
    sign = 1.0 if ds.iloc[1]["p1_id"] == 1 else -1.0
    assert ds.iloc[1]["h2h_win_diff"] == pytest.approx(sign * 1.0)
    assert math.isnan(ds.iloc[1]["rolling_service_pts_won_diff"])
    assert math.isnan(ds.iloc[1]["rolling_return_pts_won_diff"])


def test_null_surface_and_symmetric_target_balance() -> None:
    """NULL surfaces yield NaN surface features while keeping overall/blended features valid."""
    rows = [
        _make_match_row(
            tourney_id="2022-900",
            tourney_date=date(2022, 4, 1),
            match_num=i,
            surface=None if i == 1 else "Hard",
            winner_id=10 + (i % 5),
            loser_id=20 + (i % 5),
        )
        for i in range(1, 201)
    ]
    ds = build_feature_dataset(pd.DataFrame(rows), seed=42)
    assert len(ds) == 200

    # NULL surface row has NaN surface diffs, valid overall/blended diffs, and 0.0 surface interactions.
    null_row = ds.loc[ds["match_uid"] == "atp:2022-900:1"].iloc[0]
    assert math.isnan(null_row["surface_elo_diff"])
    assert math.isnan(null_row["log_surface_matches_diff"])
    assert math.isnan(null_row["h2h_surface_win_diff"])
    assert not math.isnan(null_row["overall_elo_diff"])
    assert not math.isnan(null_row["blended_elo_diff"])
    assert null_row["surface_elo_diff_x_clay"] == 0.0
    assert null_row["surface_elo_diff_x_grass"] == 0.0

    # Target balance across 200 matches should be close to 50% and deterministic.
    win_rate = float(ds["p1_win"].mean())
    assert 0.35 <= win_rate <= 0.65
    ds_repeat = build_feature_dataset(pd.DataFrame(rows), seed=42)
    pd.testing.assert_series_equal(ds["p1_win"], ds_repeat["p1_win"])


def test_feature_config_validation() -> None:
    with pytest.raises(ValueError, match="surface_weight"):
        FeatureConfig(surface_weight=1.5)
    with pytest.raises(ValueError, match="form_window_long"):
        FeatureConfig(form_window_short=20, form_window_long=10)
    with pytest.raises(ValueError, match="stat_window"):
        FeatureConfig(stat_window=0)


# =============================================================================
# PostgreSQL integration test (skipped automatically if DB is unavailable)
# =============================================================================


@pytest.fixture
def db_conn() -> Iterator[psycopg.Connection]:
    try:
        conn = get_connection()
    except (ValueError, psycopg.Error) as exc:
        pytest.skip(f"PostgreSQL unavailable for feature integration tests: {exc}")

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.match_elo')")
            row = cur.fetchone()
            if row is None or row[0] is None:
                pytest.skip("Table `match_elo` does not exist; run scripts/compute_elo.py first.")
            cur.execute("SELECT COUNT(*) FROM match_elo WHERE tour = 'atp'")
            count_row = cur.fetchone()
            if count_row is None or int(count_row[0]) == 0:
                pytest.skip("No ATP Elo rows loaded; run scripts/compute_elo.py first.")
        yield conn
    finally:
        conn.close()


def test_fetch_and_build_atp_feature_dataset_from_postgres(
    db_conn: psycopg.Connection,
) -> None:
    """Verify SQL fetch excludes `*_after`/`score` and builds a balanced ATP dataset."""
    raw = fetch_matches_for_features(db_conn, tour="atp")
    assert not raw.empty
    assert "score" not in raw.columns
    assert all(not col.endswith("_after") for col in raw.columns)

    dataset = build_feature_dataset(raw, seed=42)
    assert not dataset.empty
    assert set(ALL_FEATURE_COLUMNS).issubset(dataset.columns)
    assert set(ALL_FEATURE_COLUMNS).isdisjoint(FORBIDDEN_LEAKAGE_COLUMNS)

    # Rated match counts should align with Milestone 3 evaluation splits if full dataset is loaded.
    win_rate = float(dataset["p1_win"].mean())
    assert 0.48 <= win_rate <= 0.52
    assert not dataset["overall_elo_diff"].isna().any()
    assert not dataset["blended_elo_diff"].isna().any()
