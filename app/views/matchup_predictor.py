"""Matchup Predictor tab: compare ML vs. Elo win probabilities and inspect pre-match drivers."""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING

import pandas as pd
import streamlit as st

from data import get_model_artifact_path, get_prediction_resources
from tennis_analytics.analytics import (
    TOURNEY_LEVEL_LABELS,
    allowed_surfaces_for_level,
    default_best_of_for_level,
    format_feature_label,
    format_month_year,
    is_player_inactive,
)
from tennis_analytics.charts import (
    build_drivers_chart,
    build_probability_comparison_chart,
    format_model_name,
)
from tennis_analytics.elo import blended_elo

if TYPE_CHECKING:
    from tennis_analytics.prediction.inference import MatchPrediction

LEVEL_OPTIONS: tuple[str, ...] = ("G", "M", "A", "F", "O", "D")


def _pick_default_label(
    directory: pd.DataFrame,
    preferred_names: tuple[str, ...],
    fallback_idx: int,
) -> str:
    names = directory["player_name"].tolist()
    labels = directory["display_label"].tolist()
    for name in preferred_names:
        if name in names:
            return labels[names.index(name)]
    return labels[min(fallback_idx, len(labels) - 1)]


def _fmt_elo(val: float | None) -> str:
    return "—" if val is None else f"{val:.1f}"


def _build_snapshot_table(prediction: MatchPrediction) -> pd.DataFrame:
    """Build a compact pre-match Elo and H2H comparison table for Player A vs. Player B."""
    surf_label = prediction.surface or "Unknown"
    blended_a = blended_elo(
        prediction.player_a_overall_elo,
        prediction.player_a_surface_elo,
    )
    blended_b = blended_elo(
        prediction.player_b_overall_elo,
        prediction.player_b_surface_elo,
    )
    surf_diff = (
        f"{prediction.player_a_surface_elo - prediction.player_b_surface_elo:+.1f}"
        if prediction.player_a_surface_elo is not None
        and prediction.player_b_surface_elo is not None
        else "—"
    )

    rows = [
        {
            "Metric": "Overall Elo",
            prediction.player_a_name: _fmt_elo(prediction.player_a_overall_elo),
            prediction.player_b_name: _fmt_elo(prediction.player_b_overall_elo),
            "Diff (A − B)": f"{prediction.player_a_overall_elo - prediction.player_b_overall_elo:+.1f}",
        },
        {
            "Metric": f"{surf_label} Elo",
            prediction.player_a_name: _fmt_elo(prediction.player_a_surface_elo),
            prediction.player_b_name: _fmt_elo(prediction.player_b_surface_elo),
            "Diff (A − B)": surf_diff,
        },
        {
            "Metric": "Blended Elo (50/50)",
            prediction.player_a_name: f"{blended_a:.1f}",
            prediction.player_b_name: f"{blended_b:.1f}",
            "Diff (A − B)": f"{blended_a - blended_b:+.1f}",
        },
        {
            "Metric": "Head-to-Head Wins (All)",
            prediction.player_a_name: str(prediction.h2h_a_wins),
            prediction.player_b_name: str(prediction.h2h_b_wins),
            "Diff (A − B)": f"{prediction.h2h_a_wins - prediction.h2h_b_wins:+d}",
        },
    ]

    if (
        prediction.h2h_surface_a_wins is not None
        and prediction.h2h_surface_b_wins is not None
    ):
        rows.append(
            {
                "Metric": f"Head-to-Head Wins ({surf_label})",
                prediction.player_a_name: str(prediction.h2h_surface_a_wins),
                prediction.player_b_name: str(prediction.h2h_surface_b_wins),
                "Diff (A − B)": f"{prediction.h2h_surface_a_wins - prediction.h2h_surface_b_wins:+d}",
            }
        )

    return pd.DataFrame(rows)


def _build_drivers_table(prediction: MatchPrediction) -> pd.DataFrame:
    """Format top pre-match drivers as a detailed inspection table."""
    rows = []
    for driver in prediction.top_drivers:
        favors = (
            prediction.player_a_name
            if driver.contribution >= 0.0
            else prediction.player_b_name
        )
        rows.append(
            {
                "Driver": format_feature_label(driver.feature),
                "Feature": driver.feature,
                "Diff (A − B)": (
                    "—" if math.isnan(driver.value) else f"{driver.value:+.3f}"
                ),
                "Log-Odds Impact": f"{driver.contribution:+.4f}",
                "Favors": favors,
            }
        )
    return pd.DataFrame(rows)


def render_matchup_predictor(
    tour: str,
    directory: pd.DataFrame,
    *,
    latest_tourney_date: date | None = None,
) -> None:
    """Render the Matchup Predictor tab."""
    if len(directory) < 2:
        st.info("At least two players are required to predict a matchup.")
        return

    # Verify ML dependencies & trained artifact cleanly before rendering controls.
    try:
        from tennis_analytics.prediction.inference import predict_match

        artifact_path = get_model_artifact_path(tour)
    except ImportError as exc:
        st.warning(
            "ML dependencies are not installed in this environment. "
            "Install them to enable Matchup Predictor:\n"
            "```bash\n"
            'pip install -e ".[ml,app]"\n'
            "```\n"
            f"Details: `{exc}`"
        )
        return

    if not artifact_path.exists():
        st.warning(
            f"No trained model artifact found for **{tour.upper()}** at `{artifact_path}`.\n\n"
            "Train and save the model first:\n"
            "```bash\n"
            f"python scripts/train_model.py --tour {tour}\n"
            "```\n"
            "Then click **Refresh DB & Model Cache** in the sidebar."
        )
        return

    labels = directory["display_label"].tolist()
    key_a = f"pred_player_a_{tour}"
    key_b = f"pred_player_b_{tour}"

    if key_a not in st.session_state or st.session_state[key_a] not in labels:
        st.session_state[key_a] = _pick_default_label(
            directory, ("Jannik Sinner", "Novak Djokovic"), 0
        )
    if key_b not in st.session_state or st.session_state[key_b] not in labels:
        st.session_state[key_b] = _pick_default_label(
            directory, ("Carlos Alcaraz", "Rafael Nadal"), 1
        )

    def _swap_players() -> None:
        st.session_state[key_a], st.session_state[key_b] = (
            st.session_state[key_b],
            st.session_state[key_a],
        )

    # Player selectors & swap button.
    col_a, col_swap, col_b = st.columns([5, 1.3, 5], vertical_alignment="bottom")
    with col_a:
        label_a = st.selectbox("Player A", options=labels, key=key_a)
    with col_swap:
        st.button(
            "⇄ Swap",
            on_click=_swap_players,
            width="stretch",
            key=f"pred_swap_{tour}",
        )
    with col_b:
        label_b = st.selectbox("Player B", options=labels, key=key_b)

    # Match context controls (two-way synced to modern ATP rules + valid surfaces per level).
    key_surface = f"pred_surface_{tour}"
    key_level = f"pred_level_{tour}"
    key_best_of = f"pred_best_of_{tour}"
    key_last_bo3_level = f"pred_last_bo3_level_{tour}"

    if key_level not in st.session_state or st.session_state[key_level] not in LEVEL_OPTIONS:
        st.session_state[key_level] = "G"
    if (
        key_last_bo3_level not in st.session_state
        or st.session_state[key_last_bo3_level] not in LEVEL_OPTIONS
        or st.session_state[key_last_bo3_level] == "G"
    ):
        st.session_state[key_last_bo3_level] = "M"
    if key_best_of not in st.session_state or st.session_state[key_best_of] not in (3, 5):
        st.session_state[key_best_of] = default_best_of_for_level(st.session_state[key_level])

    def _sync_surface_to_level(lvl: str) -> None:
        valid_surfs = allowed_surfaces_for_level(lvl)
        if st.session_state.get(key_surface) not in valid_surfs:
            st.session_state[key_surface] = valid_surfs[0]

    _sync_surface_to_level(st.session_state[key_level])

    def _on_level_change() -> None:
        lvl = st.session_state[key_level]
        st.session_state[key_best_of] = default_best_of_for_level(lvl)
        if lvl != "G":
            st.session_state[key_last_bo3_level] = lvl
        _sync_surface_to_level(lvl)

    def _on_best_of_change() -> None:
        selected_bo = st.session_state[key_best_of]
        if selected_bo is None:
            st.session_state[key_best_of] = default_best_of_for_level(
                st.session_state[key_level]
            )
            return
        if selected_bo == 5:
            st.session_state[key_level] = "G"
        elif selected_bo == 3 and st.session_state[key_level] == "G":
            st.session_state[key_level] = st.session_state[key_last_bo3_level]
        _sync_surface_to_level(st.session_state[key_level])

    valid_surfaces = list(allowed_surfaces_for_level(st.session_state[key_level]))

    ctx_col1, ctx_col2, ctx_col3 = st.columns([2, 2, 2])
    with ctx_col1:
        surface = st.selectbox(
            "Court Surface",
            options=valid_surfaces,
            format_func=lambda s: "Carpet (historical / what-if)" if s == "Carpet" else s,
            key=key_surface,
        )
    with ctx_col2:
        tourney_level = st.selectbox(
            "Tournament Level",
            options=list(LEVEL_OPTIONS),
            format_func=lambda code: f"{code} — {TOURNEY_LEVEL_LABELS.get(code, code)}",
            key=key_level,
            on_change=_on_level_change,
        )
    with ctx_col3:
        best_of = st.segmented_control(
            "Match Format",
            options=[3, 5],
            format_func=lambda sets: f"Best-of-{sets}",
            key=key_best_of,
            on_change=_on_best_of_change,
            help="Synced to modern ATP rules: Grand Slams are Best-of-5; all other tour levels are Best-of-3.",
        )
        effective_best_of = (
            int(best_of) if best_of in (3, 5) else default_best_of_for_level(tourney_level)
        )

    row_a = directory[directory["display_label"] == label_a].iloc[0]
    row_b = directory[directory["display_label"] == label_b].iloc[0]
    pid_a = int(row_a["player_id"])
    pid_b = int(row_b["player_id"])

    if pid_a == pid_b:
        st.info("Select two different players to generate a matchup prediction.")
        return

    artifact, context = get_prediction_resources(tour)
    prediction = predict_match(
        pid_a,
        pid_b,
        surface=surface,
        tourney_level=tourney_level,
        best_of=effective_best_of,
        tour=tour,
        top_k_drivers=15,
        context=context,
        artifact=artifact,
    )

    # Headline prediction summary metrics (symmetric A – B display).
    ml_fav_name = (
        prediction.player_a_name
        if prediction.p_player_a_win >= prediction.p_player_b_win
        else prediction.player_b_name
    )
    blended_b = 1.0 - prediction.blended_elo_prob_a
    elo_fav_name = (
        prediction.player_a_name
        if prediction.blended_elo_prob_a >= blended_b
        else prediction.player_b_name
    )
    ml_shift_pp = (prediction.p_player_a_win - prediction.blended_elo_prob_a) * 100.0
    if abs(ml_shift_pp) < 0.05:
        shift_value = "0.0 pp"
        shift_note = "Matches Blended Elo"
    elif ml_shift_pp > 0:
        shift_value = f"+{ml_shift_pp:.1f} pp"
        shift_note = f"Extra edge for {prediction.player_a_name}"
    else:
        shift_value = f"+{abs(ml_shift_pp):.1f} pp"
        shift_note = f"Extra edge for {prediction.player_b_name}"

    model_display = format_model_name(prediction.model_name)
    surf_h2h_note = (
        f"{surface}: {prediction.h2h_surface_a_wins}–{prediction.h2h_surface_b_wins}"
        if prediction.h2h_surface_a_wins is not None
        and prediction.h2h_surface_b_wins is not None
        else "No surface H2H"
    )

    st.markdown("---")

    ref_date = latest_tourney_date or prediction.match_date
    inactive_players: list[str] = []
    if is_player_inactive(row_a["last_match_date"], ref_date):
        inactive_players.append(
            f"**{prediction.player_a_name}** (last tour match: {format_month_year(row_a['last_match_date'])})"
        )
    if is_player_inactive(row_b["last_match_date"], ref_date):
        inactive_players.append(
            f"**{prediction.player_b_name}** (last tour match: {format_month_year(row_b['last_match_date'])})"
        )
    if inactive_players:
        st.info(
            "Inactive / retired player notice: "
            + " and ".join(inactive_players)
            + f". This prediction evaluates a hypothetical comeback as of `{prediction.match_date}` "
            "using their final recorded Elo and rolling stats (with layoff & age adjustments applied)."
        )

    if surface == "Carpet":
        prof_a = context.players_by_id.get(pid_a)
        prof_b = context.players_by_id.get(pid_b)
        no_carpet: list[str] = []
        if prof_a is not None and prof_a.surface_matches.get("Carpet", 0) == 0:
            no_carpet.append(f"**{prediction.player_a_name}**")
        if prof_b is not None and prof_b.surface_matches.get("Carpet", 0) == 0:
            no_carpet.append(f"**{prediction.player_b_name}**")
        if len(no_carpet) == 1:
            zero_note = (
                f" {no_carpet[0]} has 0 recorded Carpet matches and falls back to the initial `1500` Carpet Elo."
            )
        elif len(no_carpet) == 2:
            zero_note = (
                f" {no_carpet[0]} and {no_carpet[1]} have 0 recorded Carpet matches and fall back to the initial `1500` Carpet Elo."
            )
        else:
            zero_note = ""
        st.info(
            "Historical / what-if surface notice: **Carpet** was phased out by the ATP after 2008."
            + zero_note
        )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        f"ML Win Prob ({model_display})",
        f"{prediction.p_player_a_win * 100.0:.1f}% – {prediction.p_player_b_win * 100.0:.1f}%",
        delta=f"Favors {ml_fav_name}",
        delta_color="off",
        delta_arrow="off",
    )
    m2.metric(
        "Blended Elo (50/50)",
        f"{prediction.blended_elo_prob_a * 100.0:.1f}% – {blended_b * 100.0:.1f}%",
        delta=f"Favors {elo_fav_name}",
        delta_color="off",
        delta_arrow="off",
    )
    m3.metric(
        "ML vs. Blended Elo",
        shift_value,
        delta=shift_note,
        delta_color="off",
        delta_arrow="off",
    )
    m4.metric(
        "Head-to-Head",
        f"{prediction.h2h_a_wins} – {prediction.h2h_b_wins}",
        delta=surf_h2h_note,
        delta_color="off",
        delta_arrow="off",
    )

    # ML vs. Elo probability comparison chart.
    prob_fig = build_probability_comparison_chart(prediction)
    st.plotly_chart(prob_fig, width="stretch")

    # Pre-match Elo & H2H snapshot table.
    st.markdown("### Pre-Match Snapshot")
    st.dataframe(_build_snapshot_table(prediction), width="stretch", hide_index=True)

    # Top pre-match drivers chart.
    st.markdown("### Key Pre-Match Drivers")
    driver_count = st.slider(
        "Number of top drivers to display",
        min_value=4,
        max_value=15,
        value=8,
        step=1,
        key=f"pred_driver_count_{tour}",
    )
    drivers_fig = build_drivers_chart(prediction, max_drivers=driver_count)
    st.plotly_chart(drivers_fig, width="stretch")

    if prediction.top_drivers:
        with st.expander("Inspect exact driver values & log-odds impacts"):
            st.dataframe(
                _build_drivers_table(prediction),
                width="stretch",
                hide_index=True,
            )

    st.caption(
        f"Context: {surface} · {TOURNEY_LEVEL_LABELS.get(tourney_level, tourney_level)} · "
        f"Best-of-{effective_best_of} · Player state as of `{prediction.match_date}` · "
        f"Exact swap symmetry guaranteed (`P(A, B) + P(B, A) = 100%`)."
    )
