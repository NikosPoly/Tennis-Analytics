"""Player Explorer tab: career/surface stats, serve/return profile, Elo curve, and match log."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from components import fmt_elo, fmt_pct, pick_default_player_index
from data import get_player_career_stats, get_player_elo_history
from tennis_analytics.analytics import (
    format_hand,
    format_indoor,
    format_month_year,
    format_tourney_level,
    is_player_inactive,
)
from tennis_analytics.charts import build_player_elo_chart, build_serve_return_chart


def _format_surface_table(career_df: pd.DataFrame) -> pd.DataFrame:
    """Prepare a clean display DataFrame for career and per-surface statistics."""
    display = pd.DataFrame(
        {
            "Surface": career_df["surface"],
            "Matches": career_df["matches_played"].astype(int),
            "W": career_df["wins"].astype(int),
            "L": career_df["losses"].astype(int),
            "Win %": career_df["win_pct"].map(fmt_pct),
            "Titles": career_df["titles"].astype(int),
            "Finals": career_df["finals_reached"].astype(int),
            "1st Serve Won": career_df["first_serve_won_pct"].map(fmt_pct),
            "Service Pts Won": career_df["service_pts_won_pct"].map(fmt_pct),
            "Return Pts Won": career_df["return_pts_won_pct"].map(fmt_pct),
            "BP Saved": career_df["bp_saved_pct"].map(fmt_pct),
            "BP Converted": career_df["bp_converted_pct"].map(fmt_pct),
        }
    )
    return display


def _format_match_log(history: pd.DataFrame) -> pd.DataFrame:
    """Prepare a reverse-chronological match log table for display."""
    recent = history.iloc[::-1].copy()
    cols: dict[str, object] = {
        "Date": recent["tourney_date"],
        "Tournament": recent["tourney_name"],
        "Surface": recent["surface"].fillna("Unknown"),
    }
    if "indoor" in recent.columns:
        cols["Setting"] = recent["indoor"].map(format_indoor)
    cols.update(
        {
            "Level": recent["tourney_level"].map(format_tourney_level),
            "Round": recent["round"].fillna("—"),
            "Res": recent["result"],
            "Opponent": recent["opponent_name"].fillna("Unknown"),
            "Opp Rank": recent["opponent_rank"].map(
                lambda v: "—" if pd.isna(v) else f"#{int(v)}"
            ),
            "Score": recent["score"].fillna(recent["completion_status"]),
            "Elo After": recent["elo_after"].map(fmt_elo),
        }
    )
    return pd.DataFrame(cols)


def render_player_explorer(
    tour: str,
    directory: pd.DataFrame,
    *,
    latest_tourney_date: date | None = None,
) -> None:
    """Render the Player Explorer tab."""
    if directory.empty:
        st.info("No players found in the database for this tour.")
        return

    labels = directory["display_label"].tolist()
    default_idx = pick_default_player_index(
        directory, ("Jannik Sinner", "Novak Djokovic", "Carlos Alcaraz", "Rafael Nadal")
    )

    selected_label = st.selectbox(
        "Select a player",
        options=labels,
        index=default_idx,
        key=f"player_explorer_select_{tour}",
        help="Search by player name. Players are ordered by peak overall Elo.",
    )
    player_row = directory[directory["display_label"] == selected_label].iloc[0]
    player_id = int(player_row["player_id"])
    player_name = str(player_row["player_name"] or selected_label)

    with st.spinner(f"Loading profile for {player_name}..."):
        career_df = get_player_career_stats(tour, player_id)
        history_df = get_player_elo_history(tour, player_id)

    if career_df.empty:
        st.warning(f"No career statistics found for {player_name}.")
        return

    all_row = career_df[career_df["surface"] == "All"].iloc[0]

    last_match_date = all_row["last_match_date"]
    inactive = is_player_inactive(last_match_date, latest_tourney_date)

    # Player bio header.
    bio_parts: list[str] = []
    ioc_val = str(all_row["ioc"]).strip() if pd.notna(all_row["ioc"]) else ""
    hist_val = (
        str(all_row["country_history"]).strip()
        if "country_history" in all_row.index and pd.notna(all_row["country_history"])
        else ""
    )
    if hist_val and "," in hist_val:
        bio_parts.append(f"{ioc_val} ({hist_val})" if ioc_val else hist_val)
    elif ioc_val:
        bio_parts.append(ioc_val)
    bio_parts.append(format_hand(all_row["hand"] if pd.notna(all_row["hand"]) else None))
    if pd.notna(all_row["height_cm"]):
        bio_parts.append(f"{int(all_row['height_cm'])} cm")
    if pd.notna(all_row["birth_year"]):
        bio_parts.append(f"Born {int(all_row['birth_year'])}")
    if pd.notna(all_row["first_match_date"]) and pd.notna(last_match_date):
        active_span = f"Active {all_row['first_match_date'].year}–{last_match_date.year}"
        if inactive:
            active_span += " (inactive / retired)"
        bio_parts.append(active_span)

    st.subheader(player_name)
    st.caption(" · ".join(bio_parts))

    # Peak Elo context from history.
    peak_delta = None
    if not history_df.empty and history_df["elo_after"].notna().any():
        peak_row = history_df.loc[history_df["elo_after"].idxmax()]
        peak_delta = f"{peak_row['season']} {peak_row['tourney_name']}"

    elo_label = "Final / Latest Elo" if inactive else "Current Elo"
    elo_note = (
        f"Last match: {format_month_year(last_match_date)}"
        if inactive
        else f"As of {format_month_year(last_match_date)}"
    )

    # Top KPI cards.
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric(
        "Career Record",
        f"{int(all_row['wins'])}–{int(all_row['losses'])}",
        delta=fmt_pct(all_row["win_pct"]) + " win rate",
        delta_color="off",
        delta_arrow="off",
    )
    col2.metric(
        "Singles Titles",
        f"{int(all_row['titles'])}",
        delta=f"{int(all_row['finals_reached'])} finals",
        delta_color="off",
        delta_arrow="off",
    )
    col3.metric(
        elo_label,
        fmt_elo(player_row["current_elo"]),
        delta=elo_note,
        delta_color="off",
        delta_arrow="off",
    )
    col4.metric(
        "Peak Overall Elo",
        fmt_elo(player_row["peak_elo"]),
        delta=peak_delta,
        delta_color="off",
        delta_arrow="off",
    )
    col5.metric(
        "Walkovers (W–L)",
        f"{int(all_row['walkovers_won'])}–{int(all_row['walkovers_lost'])}",
        delta=f"{int(all_row['matches_with_stats'])} w/ stats",
        delta_color="off",
        delta_arrow="off",
    )

    # Historical Elo trajectory chart.
    st.markdown("---")
    available_surfaces = [
        s
        for s in ("Hard", "Clay", "Grass", "Carpet")
        if not history_df.empty
        and "surface" in history_df.columns
        and (history_df["surface"] == s).any()
    ]
    default_surfaces = [s for s in ("Hard", "Clay", "Grass") if s in available_surfaces]
    selected_surfaces = st.multiselect(
        "Overlay surface Elo lines",
        options=available_surfaces,
        default=default_surfaces,
        key=f"player_elo_surfaces_{tour}_{player_id}",
    )
    elo_fig = build_player_elo_chart(
        history_df,
        player_name=player_name,
        show_surfaces=selected_surfaces,
    )
    st.plotly_chart(elo_fig, width="stretch")

    # Career & per-surface breakdown table.
    st.markdown("### Career & Surface Breakdown")
    st.dataframe(_format_surface_table(career_df), width="stretch", hide_index=True)

    # Serve & return profile chart.
    st.markdown("### Serve & Return Profile")
    surface_options = career_df["surface"].tolist()
    chosen_surface = st.segmented_control(
        "Surface filter for serve & return stats",
        options=surface_options,
        default="All",
        key=f"player_serve_surface_{tour}_{player_id}",
    )
    effective_surface = chosen_surface if chosen_surface in surface_options else "All"
    selected_career_row = career_df[career_df["surface"] == effective_surface].iloc[0]
    sr_fig = build_serve_return_chart(
        selected_career_row,
        player_name=player_name,
        surface=effective_surface,
    )
    st.plotly_chart(sr_fig, width="stretch")

    # Recent match log.
    st.markdown("### Match Log")
    if history_df.empty:
        st.info("No match history available.")
        return

    filter_col, limit_col = st.columns([2, 1])
    with filter_col:
        match_surface_filter = st.selectbox(
            "Filter matches by surface",
            options=["All"] + available_surfaces,
            index=0,
            key=f"player_match_log_surface_{tour}_{player_id}",
        )
    with limit_col:
        max_rows = st.selectbox(
            "Rows to show",
            options=[25, 50, 100, 250, "All"],
            index=0,
            key=f"player_match_log_limit_{tour}",
        )

    filtered_matches = (
        history_df
        if match_surface_filter == "All"
        else history_df[history_df["surface"] == match_surface_filter]
    )
    match_table = _format_match_log(filtered_matches)
    if max_rows != "All":
        match_table = match_table.head(int(max_rows))

    st.dataframe(match_table, width="stretch", hide_index=True)
