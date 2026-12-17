"""Matchup Predictor tab: unified live/time-machine predictor and real match replay."""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING

import pandas as pd
import streamlit as st

from components import (
    fmt_elo,
    format_inactive_player_notes,
    render_player_pair_selector,
)
from data import (
    get_matchup_prediction_as_of,
    get_model_artifact,
    get_model_artifact_path,
)
from tennis_analytics.analytics import (
    TOURNEY_LEVEL_LABELS,
    allowed_surfaces_for_level,
    default_best_of_for_level,
    format_feature_label,
    format_indoor,
    format_split_badge,
)
from tennis_analytics.charts import (
    build_drivers_chart,
    build_probability_comparison_chart,
    format_model_name,
)
from tennis_analytics.elo import blended_elo

if TYPE_CHECKING:
    from tennis_analytics.prediction.inference import MatchPrediction

LEVEL_OPTIONS: tuple[str, ...] = ("G", "M", "500", "250", "F", "O", "D")


def _fmt_rank(val: float | None) -> str:
    return f"#{int(val)}" if val is not None else "Unranked"


def _fmt_age(val: float | None) -> str:
    return f"{val:.1f} yrs" if val is not None else "—"


def build_snapshot_table(
    prediction: MatchPrediction,
    *,
    rank_a: float | None = None,
    rank_b: float | None = None,
    age_a: float | None = None,
    age_b: float | None = None,
    matches_a: int | None = None,
    matches_b: int | None = None,
    surface_matches_a: int | None = None,
    surface_matches_b: int | None = None,
    tourney_matches_a: int | None = None,
    tourney_matches_b: int | None = None,
    tourney_minutes_a: float | None = None,
    tourney_minutes_b: float | None = None,
) -> pd.DataFrame:
    """Build a compact pre-match Elo, rank, age, experience, and H2H comparison table."""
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
            prediction.player_a_name: fmt_elo(prediction.player_a_overall_elo),
            prediction.player_b_name: fmt_elo(prediction.player_b_overall_elo),
            "Diff (A − B)": f"{prediction.player_a_overall_elo - prediction.player_b_overall_elo:+.1f}",
        },
        {
            "Metric": f"{surf_label} Elo",
            prediction.player_a_name: fmt_elo(prediction.player_a_surface_elo),
            prediction.player_b_name: fmt_elo(prediction.player_b_surface_elo),
            "Diff (A − B)": surf_diff,
        },
        {
            "Metric": "Blended Elo (50/50)",
            prediction.player_a_name: f"{blended_a:.1f}",
            prediction.player_b_name: f"{blended_b:.1f}",
            "Diff (A − B)": f"{blended_a - blended_b:+.1f}",
        },
    ]

    if rank_a is not None or rank_b is not None:
        rank_diff = (
            f"{int(rank_a - rank_b):+d}"
            if rank_a is not None and rank_b is not None
            else "—"
        )
        rows.append(
            {
                "Metric": "ATP Ranking",
                prediction.player_a_name: _fmt_rank(rank_a),
                prediction.player_b_name: _fmt_rank(rank_b),
                "Diff (A − B)": rank_diff,
            }
        )

    if age_a is not None or age_b is not None:
        age_diff = (
            f"{age_a - age_b:+.1f} yrs"
            if age_a is not None and age_b is not None
            else "—"
        )
        rows.append(
            {
                "Metric": "Age",
                prediction.player_a_name: _fmt_age(age_a),
                prediction.player_b_name: _fmt_age(age_b),
                "Diff (A − B)": age_diff,
            }
        )

    if matches_a is not None and matches_b is not None:
        rows.append(
            {
                "Metric": "Prior Rated Matches (All)",
                prediction.player_a_name: f"{matches_a:,}",
                prediction.player_b_name: f"{matches_b:,}",
                "Diff (A − B)": f"{matches_a - matches_b:+,d}",
            }
        )

    if surface_matches_a is not None and surface_matches_b is not None:
        rows.append(
            {
                "Metric": f"Prior Rated Matches ({surf_label})",
                prediction.player_a_name: f"{surface_matches_a:,}",
                prediction.player_b_name: f"{surface_matches_b:,}",
                "Diff (A − B)": f"{surface_matches_a - surface_matches_b:+,d}",
            }
        )

    if tourney_matches_a is not None and tourney_matches_b is not None:
        mins_a = f"{tourney_minutes_a:.0f} min" if tourney_minutes_a is not None else "—"
        mins_b = f"{tourney_minutes_b:.0f} min" if tourney_minutes_b is not None else "—"
        mins_diff = (
            f"{tourney_minutes_a - tourney_minutes_b:+.0f} min"
            if tourney_minutes_a is not None and tourney_minutes_b is not None
            else "—"
        )
        rows.append(
            {
                "Metric": "In-Tournament Load (Before Match)",
                prediction.player_a_name: f"{tourney_matches_a} matches ({mins_a})",
                prediction.player_b_name: f"{tourney_matches_b} matches ({mins_b})",
                "Diff (A − B)": mins_diff,
            }
        )

    rows.append(
        {
            "Metric": "Head-to-Head Wins (All)",
            prediction.player_a_name: str(prediction.h2h_a_wins),
            prediction.player_b_name: str(prediction.h2h_b_wins),
            "Diff (A − B)": f"{prediction.h2h_a_wins - prediction.h2h_b_wins:+d}",
        }
    )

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


def build_drivers_table(prediction: MatchPrediction) -> pd.DataFrame:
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


def render_split_banner(
    split_name: str,
    *,
    split_config: object | None = None,
    prefix: str = "",
) -> None:
    """Display a color-coded evaluation split banner (`test` / `val` / `train` / `burn_in`)."""
    badge = format_split_badge(split_name, split_config=split_config)
    text = f"{prefix}**Evaluation Split: {badge.label}** — {badge.explanation}"
    if badge.severity == "success":
        st.success(text)
    elif badge.severity == "warning":
        st.warning(text)
    else:
        st.info(text)


def render_prediction_details(
    prediction: MatchPrediction,
    *,
    driver_slider_key: str,
    rank_a: float | None = None,
    rank_b: float | None = None,
    age_a: float | None = None,
    age_b: float | None = None,
    matches_a: int | None = None,
    matches_b: int | None = None,
    surface_matches_a: int | None = None,
    surface_matches_b: int | None = None,
    tourney_matches_a: int | None = None,
    tourney_matches_b: int | None = None,
    tourney_minutes_a: float | None = None,
    tourney_minutes_b: float | None = None,
) -> None:
    """Render shared probability chart, pre-match snapshot table, and drivers chart/table."""
    prob_fig = build_probability_comparison_chart(prediction)
    st.plotly_chart(prob_fig, width="stretch")

    st.markdown("### Pre-Match Snapshot")
    st.dataframe(
        build_snapshot_table(
            prediction,
            rank_a=rank_a,
            rank_b=rank_b,
            age_a=age_a,
            age_b=age_b,
            matches_a=matches_a,
            matches_b=matches_b,
            surface_matches_a=surface_matches_a,
            surface_matches_b=surface_matches_b,
            tourney_matches_a=tourney_matches_a,
            tourney_matches_b=tourney_matches_b,
            tourney_minutes_a=tourney_minutes_a,
            tourney_minutes_b=tourney_minutes_b,
        ),
        width="stretch",
        hide_index=True,
    )

    st.markdown("### Key Pre-Match Drivers")
    driver_count = st.slider(
        "Number of top drivers to display",
        min_value=4,
        max_value=15,
        value=8,
        step=1,
        key=driver_slider_key,
    )
    drivers_fig = build_drivers_chart(prediction, max_drivers=driver_count)
    st.plotly_chart(drivers_fig, width="stretch")

    if prediction.top_drivers:
        with st.expander("Inspect exact driver values & log-odds impacts"):
            st.dataframe(
                build_drivers_table(prediction),
                width="stretch",
                hide_index=True,
            )


def _render_live_and_time_machine(
    tour: str,
    directory: pd.DataFrame,
    *,
    latest_tourney_date: date | None,
) -> None:
    """Render unified Matchup Predictor with Match Date (live/upcoming + historical rewind)."""
    pair = render_player_pair_selector(
        directory,
        tour=tour,
        key_prefix="pred",
        default_a=("Jannik Sinner", "Novak Djokovic"),
        default_b=("Carlos Alcaraz", "Rafael Nadal"),
    )

    today = date.today()
    min_picker_date = date(2000, 1, 1)
    max_picker_date = date(max(today.year + 2, 2028), 12, 31)

    key_date = f"pred_match_date_{tour}"
    key_surface = f"pred_surface_{tour}"
    key_indoor = f"pred_indoor_{tour}"
    key_level = f"pred_level_{tour}"
    key_best_of = f"pred_best_of_{tour}"
    key_last_bo3_level = f"pred_last_bo3_level_{tour}"

    if key_date not in st.session_state or not isinstance(st.session_state[key_date], date):
        st.session_state[key_date] = today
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
    if key_indoor not in st.session_state or st.session_state[key_indoor] not in ("O", "I"):
        st.session_state[key_indoor] = "I" if st.session_state[key_level] == "F" else "O"

    def _is_historical_date(chosen: date) -> bool:
        return latest_tourney_date is not None and chosen <= latest_tourney_date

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
        if lvl == "F":
            st.session_state[key_indoor] = "I"
        elif lvl in ("G", "O"):
            st.session_state[key_indoor] = "O"

    def _on_surface_change() -> None:
        surf = st.session_state[key_surface]
        if surf == "Carpet":
            st.session_state[key_indoor] = "I"
        elif surf == "Grass":
            st.session_state[key_indoor] = "O"

    def _on_best_of_change() -> None:
        selected_bo = st.session_state[key_best_of]
        if selected_bo is None:
            st.session_state[key_best_of] = default_best_of_for_level(
                st.session_state[key_level]
            )
            return
        # Enforce modern ATP G <-> Bo5 sync for live/upcoming matchups, while allowing
        # historical Best-of-5 Masters finals / ATP Finals / Davis Cup in Time-Machine mode.
        if not _is_historical_date(st.session_state[key_date]):
            if selected_bo == 5:
                st.session_state[key_level] = "G"
            elif selected_bo == 3 and st.session_state[key_level] == "G":
                st.session_state[key_level] = st.session_state[key_last_bo3_level]
            _sync_surface_to_level(st.session_state[key_level])

    def _reset_to_today() -> None:
        st.session_state[key_date] = date.today()
        st.session_state[key_best_of] = default_best_of_for_level(
            st.session_state[key_level]
        )

    valid_surfaces = list(allowed_surfaces_for_level(st.session_state[key_level]))
    is_historical_now = _is_historical_date(st.session_state[key_date])

    ctx_date, ctx_surf, ctx_in, ctx_lvl, ctx_bo = st.columns([1.7, 1.8, 1.4, 2.0, 1.7])
    with ctx_date:
        raw_selected_date = st.date_input(
            "Match Date",
            min_value=min_picker_date,
            max_value=max_picker_date,
            key=key_date,
            help=(
                "Defaults to today. Pick any past date to rewind Elo, rankings, age, "
                "rolling stats, and H2H strictly before that date."
            ),
        )
        selected_date = raw_selected_date if isinstance(raw_selected_date, date) else today
    with ctx_surf:
        carpet_label = (
            "Carpet"
            if selected_date.year <= 2008
            else "Carpet (historical / what-if)"
        )
        surface = st.selectbox(
            "Court Surface",
            options=valid_surfaces,
            format_func=lambda s: carpet_label if s == "Carpet" else s,
            key=key_surface,
            on_change=_on_surface_change,
        )
    with ctx_in:
        indoor = st.segmented_control(
            "Setting",
            options=["O", "I"],
            format_func=format_indoor,
            key=key_indoor,
        )
        effective_indoor = indoor if indoor in ("O", "I") else "O"
    with ctx_lvl:
        tourney_level = st.selectbox(
            "Tournament Level",
            options=list(LEVEL_OPTIONS),
            format_func=lambda code: f"{code} — {TOURNEY_LEVEL_LABELS.get(code, code)}",
            key=key_level,
            on_change=_on_level_change,
        )
    with ctx_bo:
        bo_help = (
            "Time-Machine mode: Best-of-3 and Best-of-5 can be chosen freely "
            "(e.g. historical Bo5 Masters finals or Davis Cup ties)."
            if is_historical_now
            else "Synced to modern ATP rules: Grand Slams are Best-of-5; all other tour levels are Best-of-3."
        )
        best_of = st.segmented_control(
            "Match Format",
            options=[3, 5],
            format_func=lambda sets: f"Best-of-{sets}",
            key=key_best_of,
            on_change=_on_best_of_change,
            help=bo_help,
        )
        effective_best_of = (
            int(best_of) if best_of in (3, 5) else default_best_of_for_level(tourney_level)
        )

    pid_a, pid_b = pair.pid_a, pair.pid_b
    if pid_a == pid_b:
        st.info("Select two different players to generate a matchup prediction.")
        return

    result = get_matchup_prediction_as_of(
        tour,
        pid_a,
        pid_b,
        selected_date,
        surface,
        tourney_level,
        effective_best_of,
        effective_indoor,
        top_k_drivers=15,
    )
    prediction = result.prediction
    is_historical = _is_historical_date(selected_date)

    st.markdown("---")

    # Mode / date transparency banners.
    if is_historical:
        badge = format_split_badge(result.evaluation_split, split_config=result.split_config)
        b_col, btn_col = st.columns([6, 1.4], vertical_alignment="center")
        with b_col:
            msg = (
                f"⏱️ **Time-Machine Mode (`{selected_date}`):** Rewound strictly to "
                f"`{result.prior_matches_replayed:,}` prior pair matches played before "
                f"`{selected_date}` · **{badge.label}**."
            )
            if badge.severity == "warning":
                st.warning(msg)
            elif badge.severity == "success":
                st.success(msg)
            else:
                st.info(msg)
        with btn_col:
            st.button(
                "↩ Reset to Today",
                on_click=_reset_to_today,
                width="stretch",
                key=f"pred_reset_today_{tour}",
            )
    elif (
        latest_tourney_date is not None
        and (selected_date - latest_tourney_date).days > 180
    ):
        lag_days = (selected_date - latest_tourney_date).days
        st.info(
            f"Selected date (`{selected_date}`) is **{lag_days:,} days** after the latest "
            f"match loaded in PostgreSQL (`{latest_tourney_date}`). Age and layoff features "
            "are projected forward to the selected date using the latest available DB state."
        )

    # Pre-debut cold-start notice.
    pre_debut: list[str] = []
    if result.player_a_matches_before == 0:
        pre_debut.append(f"**{prediction.player_a_name}**")
    if result.player_b_matches_before == 0:
        pre_debut.append(f"**{prediction.player_b_name}**")
    if pre_debut:
        verb = "has" if len(pre_debut) == 1 else "have"
        st.info(
            f"Pre-debut notice: {' and '.join(pre_debut)} {verb} `0` recorded {tour.upper()} "
            f"matches before `{selected_date}` and falls back to initial `1500.0` Elo "
            "with unranked/cold-start rolling features."
        )

    # Inactive / retired player notice strictly as of `selected_date`.
    inactive_candidates: list[tuple[str, object]] = []
    if result.player_a_matches_before > 0:
        inactive_candidates.append((prediction.player_a_name, result.player_a_last_match_date))
    if result.player_b_matches_before > 0:
        inactive_candidates.append((prediction.player_b_name, result.player_b_last_match_date))
    inactive_players = format_inactive_player_notes(
        *inactive_candidates,
        reference_date=selected_date,
    )
    if inactive_players:
        st.info(
            "Inactive / retired player notice: "
            + " and ".join(inactive_players)
            + f". This prediction evaluates a hypothetical match on `{selected_date}` "
            "using their last recorded Elo and rolling stats before that date "
            "(with layoff & age adjustments applied)."
        )

    if surface == "Carpet":
        no_carpet: list[str] = []
        if (result.player_a_surface_matches_before or 0) == 0:
            no_carpet.append(f"**{prediction.player_a_name}**")
        if (result.player_b_surface_matches_before or 0) == 0:
            no_carpet.append(f"**{prediction.player_b_name}**")
        if len(no_carpet) == 1:
            zero_note = (
                f" {no_carpet[0]} has `0` recorded Carpet matches before `{selected_date}` "
                "and falls back to the initial `1500` Carpet Elo."
            )
        elif len(no_carpet) == 2:
            zero_note = (
                f" {no_carpet[0]} and {no_carpet[1]} have `0` recorded Carpet matches before "
                f"`{selected_date}` and fall back to the initial `1500` Carpet Elo."
            )
        else:
            zero_note = ""
        if selected_date.year >= 2009 or zero_note:
            base_msg = (
                "Historical / what-if surface notice: **Carpet** was phased out by the ATP after 2008."
                if selected_date.year >= 2009
                else "Carpet surface experience notice:"
            )
            st.info(base_msg + zero_note)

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

    render_prediction_details(
        prediction,
        driver_slider_key=f"pred_driver_count_{tour}",
        rank_a=result.player_a_rank,
        rank_b=result.player_b_rank,
        age_a=result.player_a_age,
        age_b=result.player_b_age,
        matches_a=result.player_a_matches_before,
        matches_b=result.player_b_matches_before,
        surface_matches_a=result.player_a_surface_matches_before,
        surface_matches_b=result.player_b_surface_matches_before,
    )

    db_note = (
        f" · Latest DB match week: `{latest_tourney_date}`"
        if latest_tourney_date is not None and not is_historical
        else ""
    )
    st.caption(
        f"Context: {surface} ({format_indoor(effective_indoor)}) · "
        f"{TOURNEY_LEVEL_LABELS.get(tourney_level, tourney_level)} · "
        f"Best-of-{effective_best_of} · Match date: `{selected_date}`"
        f"{db_note} · Exact swap symmetry guaranteed (`P(A, B) + P(B, A) = 100%`)."
    )


def render_matchup_predictor(
    tour: str,
    directory: pd.DataFrame,
    *,
    latest_tourney_date: date | None = None,
) -> None:
    """Render the Matchup Predictor tab (Unified Live/Time-Machine + Real Match Replay)."""
    if len(directory) < 2:
        st.info("At least two players are required to predict a matchup.")
        return

    # Verify ML dependencies & trained artifact cleanly before rendering controls.
    try:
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

    mode = st.segmented_control(
        "Predictor Mode",
        options=["matchup", "replay"],
        format_func=lambda m: (
            "🎯 Matchup Predictor (Live / Time-Machine)"
            if m == "matchup"
            else "📼 Real Match Replay"
        ),
        default="matchup",
        key=f"pred_mode_{tour}",
        label_visibility="collapsed",
    )
    active_mode = mode if mode in ("matchup", "replay") else "matchup"

    if active_mode == "replay":
        from views.match_replay import render_match_replay

        artifact = get_model_artifact(tour)
        render_match_replay(
            tour,
            directory,
            split_config=artifact.split_config,
        )
        return

    _render_live_and_time_machine(
        tour,
        directory,
        latest_tourney_date=latest_tourney_date,
    )
