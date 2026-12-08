"""Pure unit tests for Plotly chart builders in `tennis_analytics.charts`."""

from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import pytest

from tennis_analytics.charts import (
    build_drivers_chart,
    build_h2h_elo_chart,
    build_player_elo_chart,
    build_probability_comparison_chart,
    build_serve_return_chart,
)
from tennis_analytics.prediction.inference import FeatureDriver, MatchPrediction


def _sample_elo_history(base_elo: float = 1800.0) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "tourney_date": date(2023, 1, 16),
                "tourney_name": "Australian Open",
                "surface": "Hard",
                "round": "R32",
                "result": "W",
                "opponent_name": "Opponent A",
                "score": "6-4 6-3 6-2",
                "elo_after": base_elo + 15.0,
                "surface_elo_after": base_elo + 25.0,
            },
            {
                "tourney_date": date(2023, 5, 29),
                "tourney_name": "Roland Garros",
                "surface": "Clay",
                "round": "QF",
                "result": "W",
                "opponent_name": "Opponent B",
                "score": "6-2 6-4 6-4",
                "elo_after": base_elo + 40.0,
                "surface_elo_after": base_elo + 60.0,
            },
            {
                "tourney_date": date(2023, 7, 3),
                "tourney_name": "Wimbledon",
                "surface": "Grass",
                "round": "SF",
                "result": "L",
                "opponent_name": "Opponent C",
                "score": "7-6 6-7 6-4 6-3",
                "elo_after": base_elo + 20.0,
                "surface_elo_after": base_elo + 5.0,
            },
        ]
    )


def _sample_prediction() -> MatchPrediction:
    return MatchPrediction(
        tour="atp",
        model_name="lightgbm",
        player_a_id=206173,
        player_a_name="Jannik Sinner",
        player_b_id=207989,
        player_b_name="Carlos Alcaraz",
        surface="Hard",
        tourney_level="G",
        best_of=5,
        match_date=date(2026, 1, 20),
        p_player_a_win=0.58,
        p_player_b_win=0.42,
        overall_elo_prob_a=0.55,
        surface_elo_prob_a=0.61,
        blended_elo_prob_a=0.58,
        player_a_overall_elo=2350.0,
        player_b_overall_elo=2315.0,
        player_a_surface_elo=2380.0,
        player_b_surface_elo=2300.0,
        h2h_a_wins=6,
        h2h_b_wins=8,
        h2h_surface_a_wins=4,
        h2h_surface_b_wins=5,
        features={"blended_elo_diff": 57.5, "surface_elo_diff": 80.0, "h2h_win_diff": -2.0},
        top_drivers=(
            FeatureDriver(feature="surface_elo_diff", value=80.0, contribution=0.28),
            FeatureDriver(feature="blended_elo_diff", value=57.5, contribution=0.19),
            FeatureDriver(feature="h2h_win_diff", value=-2.0, contribution=-0.11),
        ),
    )


def test_build_player_elo_chart_traces_and_empty_state() -> None:
    history = _sample_elo_history(1900.0)
    fig = build_player_elo_chart(
        history,
        player_name="Jannik Sinner",
        show_surfaces=("Hard", "Clay", "Grass"),
    )
    assert isinstance(fig, go.Figure)
    trace_names = [t.name for t in fig.data]
    assert "Overall Elo" in trace_names
    assert any(name.startswith("Peak Overall") for name in trace_names)
    assert "Hard Elo" in trace_names
    assert "Clay Elo" in trace_names
    assert "Grass Elo" in trace_names

    empty_fig = build_player_elo_chart(pd.DataFrame(), player_name="Empty Player")
    assert isinstance(empty_fig, go.Figure)
    assert len(empty_fig.data) == 0
    assert len(empty_fig.layout.annotations) == 1


def test_build_serve_return_chart_traces_and_empty_state() -> None:
    career_row = pd.Series(
        {
            "first_serve_in_pct": 0.64,
            "first_serve_won_pct": 0.78,
            "second_serve_won_pct": 0.56,
            "service_pts_won_pct": 0.70,
            "bp_saved_pct": 0.68,
            "ace_rate": 0.11,
            "df_rate": 0.03,
            "return_pts_won_pct": 0.42,
            "return_1st_won_pct": 0.33,
            "return_2nd_won_pct": 0.55,
            "bp_converted_pct": 0.44,
        }
    )
    fig = build_serve_return_chart(career_row, player_name="Jannik Sinner", surface="Hard")
    assert isinstance(fig, go.Figure)
    assert [t.name for t in fig.data] == ["Serve", "Return"]
    assert len(fig.data[0].x) == 7
    assert len(fig.data[1].x) == 4

    empty_fig = build_serve_return_chart(pd.Series(dtype="float64"), player_name="No Stats")
    assert len(empty_fig.data) == 0
    assert len(empty_fig.layout.annotations) == 1


def test_build_h2h_elo_chart_with_meetings_and_surface_filter() -> None:
    hist_a = _sample_elo_history(2100.0)
    hist_b = _sample_elo_history(2050.0)
    h2h = pd.DataFrame(
        [
            {
                "tourney_date": date(2023, 1, 16),
                "tourney_name": "Australian Open",
                "surface": "Hard",
                "round": "SF",
                "winner_name": "Player A",
                "score": "6-4 6-4 6-3",
                "completion_status": "completed",
                "player_a_won": True,
                "player_a_elo_before": 2110.0,
                "player_b_elo_before": 2060.0,
                "player_a_surface_elo_before": 2120.0,
                "player_b_surface_elo_before": 2070.0,
            },
            {
                "tourney_date": date(2023, 5, 29),
                "tourney_name": "Roland Garros",
                "surface": "Clay",
                "round": "F",
                "winner_name": "Player B",
                "score": "6-3 6-4 6-2",
                "completion_status": "completed",
                "player_a_won": False,
                "player_a_elo_before": 2130.0,
                "player_b_elo_before": 2090.0,
                "player_a_surface_elo_before": 2140.0,
                "player_b_surface_elo_before": 2100.0,
            },
        ]
    )

    fig_all = build_h2h_elo_chart(
        hist_a,
        hist_b,
        player_a_name="Player A",
        player_b_name="Player B",
        h2h_matches=h2h,
        surface="All",
    )
    assert isinstance(fig_all, go.Figure)
    trace_names = [t.name for t in fig_all.data]
    assert "Player A" in trace_names
    assert "Player B" in trace_names
    assert "H2H: Player A win" in trace_names
    assert "H2H: Player B win" in trace_names

    fig_clay = build_h2h_elo_chart(
        hist_a,
        hist_b,
        player_a_name="Player A",
        player_b_name="Player B",
        h2h_matches=h2h,
        surface="Clay",
    )
    clay_traces = [t.name for t in fig_clay.data]
    assert "H2H: Player B win" in clay_traces
    assert "H2H: Player A win" not in clay_traces


def test_build_probability_comparison_and_drivers_charts() -> None:
    pred = _sample_prediction()

    prob_fig = build_probability_comparison_chart(pred)
    assert isinstance(prob_fig, go.Figure)
    assert len(prob_fig.data) == 2
    assert prob_fig.data[0].name == "Jannik Sinner"
    assert prob_fig.data[1].name == "Carlos Alcaraz"
    # Each row sums to 100%.
    for a_pct, b_pct in zip(prob_fig.data[0].x, prob_fig.data[1].x, strict=True):
        assert a_pct + b_pct == pytest.approx(100.0)

    drivers_fig = build_drivers_chart(pred, max_drivers=2)
    assert isinstance(drivers_fig, go.Figure)
    assert len(drivers_fig.data) == 1
    assert len(drivers_fig.data[0].x) == 2
    # Largest magnitude driver sits at top (last item in y array for horizontal bars).
    assert drivers_fig.data[0].y[-1] == "Surface Elo gap"
