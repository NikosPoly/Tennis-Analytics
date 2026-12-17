"""Real Match Replay view: live cascading filter browser and strictly pre-match verification."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from data import get_match_catalog, get_match_filter_options, get_match_replay
from tennis_analytics.analytics import (
    TOURNEY_LEVEL_LABELS,
    build_match_catalog_labels,
    format_indoor,
    format_tourney_level,
)
from tennis_analytics.charts import format_model_name
from views.matchup_predictor import render_prediction_details, render_split_banner

CATALOG_LIMIT = 500


def _opt_str(val: object) -> str | None:
    if val is None or val == "All":
        return None
    text = str(val).strip()
    return text if text else None


def _opt_int(val: object) -> int | None:
    if val is None or val == "All":
        return None
    return int(val)  # type: ignore[arg-type]


def render_match_replay(
    tour: str,
    directory: pd.DataFrame,
    *,
    split_config: object | None = None,
) -> None:
    """Render the Real Match Replay & Outcome Verification sub-view with live cascading filters."""
    key_season = f"replay_season_{tour}"
    key_tourney = f"replay_tourney_{tour}"
    key_level = f"replay_level_{tour}"
    key_surface = f"replay_surface_{tour}"
    key_round = f"replay_round_{tour}"
    key_player = f"replay_player_{tour}"
    key_opponent = f"replay_opponent_{tour}"

    player_labels = ["Any player", *directory["display_label"].tolist()]
    label_to_pid = dict(
        zip(
            directory["display_label"].tolist(),
            directory["player_id"].astype(int).tolist(),
            strict=True,
        )
    )

    for key in (key_season, key_tourney, key_level, key_surface, key_round):
        if key not in st.session_state:
            st.session_state[key] = "All"
    if key_player not in st.session_state or st.session_state[key_player] not in player_labels:
        st.session_state[key_player] = "Any player"
    if (
        key_opponent not in st.session_state
        or st.session_state[key_opponent] not in player_labels
    ):
        st.session_state[key_opponent] = "Any player"

    def _clear_filters() -> None:
        st.session_state[key_season] = "All"
        st.session_state[key_tourney] = "All"
        st.session_state[key_level] = "All"
        st.session_state[key_surface] = "All"
        st.session_state[key_round] = "All"
        st.session_state[key_player] = "Any player"
        st.session_state[key_opponent] = "Any player"

    cur_player_id = label_to_pid.get(st.session_state[key_player])
    cur_opponent_id = label_to_pid.get(st.session_state[key_opponent])
    same_player_pair = (
        cur_player_id is not None
        and cur_opponent_id is not None
        and cur_player_id == cur_opponent_id
    )

    # Fetch live cascading options & exact total match count for current filter values.
    query_player_id = None if same_player_pair else cur_player_id
    query_opponent_id = None if same_player_pair else cur_opponent_id

    def _load_opts():
        return get_match_filter_options(
            tour,
            season=_opt_int(st.session_state[key_season]),
            tourney_level=_opt_str(st.session_state[key_level]),
            surface=_opt_str(st.session_state[key_surface]),
            tourney_name=_opt_str(st.session_state[key_tourney]),
            round_name=_opt_str(st.session_state[key_round]),
            player_id=query_player_id,
            opponent_id=query_opponent_id,
        )

    opts = _load_opts()

    # Reconcile stale dropdown values cleanly (e.g. Grass -> All after switching Wimbledon -> Roland Garros).
    season_options: list[str | int] = ["All", *opts.seasons]
    tourney_options: list[str] = ["All", *opts.tournaments]
    level_options: list[str] = ["All", *opts.levels]
    surface_options: list[str] = ["All", *opts.surfaces]
    round_options: list[str] = ["All", *opts.rounds]

    reconciled = False
    for key, valid_opts in (
        (key_season, season_options),
        (key_tourney, tourney_options),
        (key_level, level_options),
        (key_surface, surface_options),
        (key_round, round_options),
    ):
        if st.session_state[key] not in valid_opts:
            st.session_state[key] = "All"
            reconciled = True

    if reconciled:
        opts = _load_opts()
        season_options = ["All", *opts.seasons]
        tourney_options = ["All", *opts.tournaments]
        level_options = ["All", *opts.levels]
        surface_options = ["All", *opts.surfaces]
        round_options = ["All", *opts.rounds]

    # Filter Row 1: Season, Tournament, Level, Surface, Round.
    f1, f2, f3, f4, f5 = st.columns([1.2, 2.3, 1.6, 1.3, 1.2])
    with f1:
        selected_season = st.selectbox(
            "Season",
            options=season_options,
            key=key_season,
        )
    with f2:
        selected_tourney = st.selectbox(
            "Tournament",
            options=tourney_options,
            format_func=lambda name: "All Tournaments" if name == "All" else name,
            key=key_tourney,
        )
    with f3:
        selected_level = st.selectbox(
            "Level",
            options=level_options,
            format_func=lambda code: (
                "All Levels"
                if code == "All"
                else f"{code} — {TOURNEY_LEVEL_LABELS.get(code, code)}"
            ),
            key=key_level,
        )
    with f4:
        selected_surface = st.selectbox(
            "Surface",
            options=surface_options,
            key=key_surface,
        )
    with f5:
        selected_round = st.selectbox(
            "Round",
            options=round_options,
            key=key_round,
        )

    # Filter Row 2: Player, Opponent, Reset Filters.
    p1, p2, p3 = st.columns([3.2, 3.2, 1.2], vertical_alignment="bottom")
    with p1:
        selected_player_lbl = st.selectbox(
            "Player (optional)",
            options=player_labels,
            key=key_player,
        )
    with p2:
        selected_opponent_lbl = st.selectbox(
            "Opponent (optional)",
            options=player_labels,
            key=key_opponent,
        )
    with p3:
        st.button(
            "Reset Filters",
            on_click=_clear_filters,
            width="stretch",
            key=f"replay_clear_{tour}",
        )

    player_id = label_to_pid.get(selected_player_lbl)
    opponent_id = label_to_pid.get(selected_opponent_lbl)
    if player_id is not None and opponent_id is not None and player_id == opponent_id:
        st.info("Select two different players when filtering by both Player and Opponent.")
        return

    # Refresh exact count if player/opponent changed on this run.
    active_season = _opt_int(selected_season)
    active_tourney = _opt_str(selected_tourney)
    active_level = _opt_str(selected_level)
    active_surface = _opt_str(selected_surface)
    active_round = _opt_str(selected_round)

    final_opts = get_match_filter_options(
        tour,
        season=active_season,
        tourney_level=active_level,
        surface=active_surface,
        tourney_name=active_tourney,
        round_name=active_round,
        player_id=player_id,
        opponent_id=opponent_id,
    )

    if final_opts.total_matches == 0:
        active_parts: list[str] = []
        if active_season is not None:
            active_parts.append(f"Season: `{active_season}`")
        if active_tourney is not None:
            active_parts.append(f"Tournament: `{active_tourney}`")
        if active_level is not None:
            active_parts.append(f"Level: `{format_tourney_level(active_level)}`")
        if active_surface is not None:
            active_parts.append(f"Surface: `{active_surface}`")
        if active_round is not None:
            active_parts.append(f"Round: `{active_round}`")
        if player_id is not None:
            active_parts.append(f"Player: **{selected_player_lbl}**")
        if opponent_id is not None:
            active_parts.append(f"Opponent: **{selected_opponent_lbl}**")
        filter_desc = " · ".join(active_parts) if active_parts else "current filters"
        st.warning(
            f"**0 matches found** for {filter_desc}. "
            "Adjust one of the filters or click **Reset Filters**."
        )
        return

    catalog = get_match_catalog(
        tour,
        season=active_season,
        tourney_level=active_level,
        surface=active_surface,
        tourney_name=active_tourney,
        round_name=active_round,
        player_id=player_id,
        opponent_id=opponent_id,
        limit=CATALOG_LIMIT,
    )

    match_labels = build_match_catalog_labels(catalog, split_config=split_config).tolist()
    label_to_row = {lbl: catalog.iloc[idx] for idx, lbl in enumerate(match_labels)}

    key_match = f"replay_selected_match_{tour}"
    if key_match not in st.session_state or st.session_state[key_match] not in label_to_row:
        st.session_state[key_match] = match_labels[0]

    key_swapped = f"replay_swapped_{tour}"
    key_last_uid = f"replay_last_uid_{tour}"

    def _toggle_perspective() -> None:
        st.session_state[key_swapped] = not bool(st.session_state.get(key_swapped, False))

    total_n = final_opts.total_matches
    if total_n == 1:
        picker_title = "Select Match — 1 match found"
    elif total_n <= len(catalog):
        picker_title = f"Select Match — {total_n:,} matches found"
    else:
        picker_title = (
            f"Select Match — {total_n:,} matches found "
            f"(showing {len(catalog):,} most recent; narrow filters to refine)"
        )

    sel_col, swap_col = st.columns([6.5, 1.5], vertical_alignment="bottom")
    with sel_col:
        chosen_label = st.selectbox(
            picker_title,
            options=match_labels,
            key=key_match,
        )
    with swap_col:
        st.button(
            "⇄ Swap View",
            on_click=_toggle_perspective,
            width="stretch",
            key=f"replay_swap_btn_{tour}",
            help="Flip Player A ↔ Player B orientation to inspect exact swap symmetry.",
        )

    chosen_row = label_to_row[chosen_label]
    match_uid = str(chosen_row["match_uid"])
    if st.session_state.get(key_last_uid) != match_uid:
        st.session_state[key_last_uid] = match_uid
        st.session_state[key_swapped] = False

    winner_id = int(chosen_row["winner_id"])
    loser_id = int(chosen_row["loser_id"])
    default_perspective = (
        player_id if player_id in (winner_id, loser_id) else winner_id
    )
    swapped = bool(st.session_state.get(key_swapped, False))
    perspective_id = (
        (loser_id if default_perspective == winner_id else winner_id)
        if swapped
        else default_perspective
    )

    replay = get_match_replay(
        tour,
        match_uid,
        perspective_player_id=perspective_id,
        top_k_drivers=15,
    )
    prediction = replay.prediction

    st.markdown("---")

    # Evaluation split transparency banner.
    render_split_banner(
        replay.evaluation_split,
        split_config=replay.split_config,
    )

    if not replay.is_rated_match:
        st.info(
            f"Unrated match notice: This match ended in **`{replay.completion_status}`** "
            "and was excluded from official Elo updates and ML training/evaluation splits. "
            "Pre-match probabilities below reflect strictly pre-match state prior to the match."
        )

    # Actual match header & outcome box.
    surf_label = prediction.surface or "Unknown"
    indoor_label = format_indoor(prediction.indoor)
    indoor_clause = f" ({indoor_label})" if indoor_label != "—" else ""
    level_label = format_tourney_level(prediction.tourney_level)
    round_label = replay.round or "—"
    score_display = replay.score or replay.completion_status
    duration_clause = f" · {replay.minutes} min" if replay.minutes is not None else ""

    st.markdown(
        f"### {replay.tourney_name} ({replay.tourney_date}, {round_label})\n"
        f"**Actual Result:** **{replay.winner_name}** def. {replay.loser_name} "
        f"`{score_display}`{duration_clause}  \n"
        f"*{surf_label}{indoor_clause} · {level_label} · Best-of-{prediction.best_of} · "
        f"`{replay.match_uid}`*"
    )

    # Verification KPIs (ML vs. Blended Elo against actual winner).
    model_display = format_model_name(prediction.model_name)
    blended_b = 1.0 - prediction.blended_elo_prob_a
    ml_outcome_tag = (
        f"Picked winner ✓ ({replay.ml_prob_actual_winner * 100.0:.1f}%)"
        if replay.ml_correct
        else f"Upset / missed ✗ ({replay.ml_prob_actual_winner * 100.0:.1f}%)"
    )
    elo_outcome_tag = (
        f"Picked winner ✓ ({replay.blended_elo_prob_actual_winner * 100.0:.1f}%)"
        if replay.blended_elo_correct
        else f"Upset / missed ✗ ({replay.blended_elo_prob_actual_winner * 100.0:.1f}%)"
    )
    ll_delta = replay.ml_log_loss - replay.blended_elo_log_loss
    brier_delta = replay.ml_brier_score - replay.blended_elo_brier_score

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        f"ML Pre-Match ({model_display})",
        f"{prediction.p_player_a_win * 100.0:.1f}% – {prediction.p_player_b_win * 100.0:.1f}%",
        delta=ml_outcome_tag,
        delta_color="off",
        delta_arrow="off",
    )
    k2.metric(
        "Blended Elo (50/50)",
        f"{prediction.blended_elo_prob_a * 100.0:.1f}% – {blended_b * 100.0:.1f}%",
        delta=elo_outcome_tag,
        delta_color="off",
        delta_arrow="off",
    )
    k3.metric(
        "ML Log Loss (lower = better)",
        f"{replay.ml_log_loss:.3f}",
        delta=(
            "Matches Elo"
            if abs(ll_delta) < 5e-4
            else f"{ll_delta:+.3f} vs. Elo ({replay.blended_elo_log_loss:.3f})"
        ),
        delta_color="off" if abs(ll_delta) < 5e-4 else "inverse",
    )
    k4.metric(
        "ML Brier Score (lower = better)",
        f"{replay.ml_brier_score:.3f}",
        delta=(
            "Matches Elo"
            if abs(brier_delta) < 5e-4
            else f"{brier_delta:+.3f} vs. Elo ({replay.blended_elo_brier_score:.3f})"
        ),
        delta_color="off" if abs(brier_delta) < 5e-4 else "inverse",
    )

    render_prediction_details(
        prediction,
        driver_slider_key=f"replay_driver_count_{tour}",
        rank_a=replay.player_a_rank,
        rank_b=replay.player_b_rank,
        age_a=replay.player_a_age,
        age_b=replay.player_b_age,
        matches_a=replay.player_a_matches_before,
        matches_b=replay.player_b_matches_before,
        surface_matches_a=replay.player_a_surface_matches_before,
        surface_matches_b=replay.player_b_surface_matches_before,
        tourney_matches_a=replay.player_a_tourney_matches_played,
        tourney_matches_b=replay.player_b_tourney_matches_played,
        tourney_minutes_a=replay.player_a_tourney_minutes_played,
        tourney_minutes_b=replay.player_b_tourney_minutes_played,
    )

    st.caption(
        f"Strictly pre-match replay: `{replay.prior_matches_replayed:,}` prior pair matches "
        "replayed before this match (including earlier rounds in the same tournament). "
        f"Perspective: **{prediction.player_a_name}** (Player A) vs. **{prediction.player_b_name}** (Player B) · "
        "Exact swap symmetry guaranteed (`P(A, B) + P(B, A) = 100%`)."
    )
