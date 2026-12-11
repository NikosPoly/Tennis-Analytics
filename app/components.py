"""Shared formatting helpers and reusable Streamlit widgets for explorer views."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import streamlit as st

from tennis_analytics.analytics import format_month_year, is_player_inactive


@dataclass(frozen=True, slots=True)
class SelectedPlayerPair:
    """Resolved player rows, IDs, and display names from a two-player selector."""

    row_a: pd.Series
    row_b: pd.Series
    pid_a: int
    pid_b: int
    name_a: str
    name_b: str


def fmt_pct(val: object) -> str:
    """Format a `[0, 1]` proportion as `'72.5%'`, or `'—'` when missing."""
    if val is None or pd.isna(val):
        return "—"
    return f"{float(val) * 100.0:.1f}%"


def fmt_elo(val: object) -> str:
    """Format an Elo rating to one decimal place, or `'—'` when missing."""
    if val is None or pd.isna(val):
        return "—"
    return f"{float(val):.1f}"


def pick_default_player_index(
    directory: pd.DataFrame,
    preferred_names: tuple[str, ...],
    fallback_idx: int = 0,
) -> int:
    """Return the index of the first preferred player present in `directory`."""
    names = directory["player_name"].tolist()
    for name in preferred_names:
        if name in names:
            return names.index(name)
    return min(fallback_idx, max(0, len(names) - 1))


def pick_default_label(
    directory: pd.DataFrame,
    preferred_names: tuple[str, ...],
    fallback_idx: int,
) -> str:
    """Return the dropdown label of the first preferred player present in `directory`."""
    idx = pick_default_player_index(directory, preferred_names, fallback_idx=fallback_idx)
    return str(directory["display_label"].iloc[idx])


def render_player_pair_selector(
    directory: pd.DataFrame,
    *,
    tour: str,
    key_prefix: str,
    default_a: tuple[str, ...],
    default_b: tuple[str, ...],
) -> SelectedPlayerPair:
    """Render side-by-side Player A / Swap / Player B selectors and return resolved players."""
    labels = directory["display_label"].tolist()
    key_a = f"{key_prefix}_player_a_{tour}"
    key_b = f"{key_prefix}_player_b_{tour}"

    if key_a not in st.session_state or st.session_state[key_a] not in labels:
        st.session_state[key_a] = pick_default_label(directory, default_a, 0)
    if key_b not in st.session_state or st.session_state[key_b] not in labels:
        st.session_state[key_b] = pick_default_label(directory, default_b, 1)

    def _swap_players() -> None:
        st.session_state[key_a], st.session_state[key_b] = (
            st.session_state[key_b],
            st.session_state[key_a],
        )

    col_a, col_swap, col_b = st.columns([5, 1.3, 5], vertical_alignment="bottom")
    with col_a:
        label_a = st.selectbox("Player A", options=labels, key=key_a)
    with col_swap:
        st.button(
            "⇄ Swap",
            on_click=_swap_players,
            width="stretch",
            key=f"{key_prefix}_swap_{tour}",
        )
    with col_b:
        label_b = st.selectbox("Player B", options=labels, key=key_b)

    row_a = directory[directory["display_label"] == label_a].iloc[0]
    row_b = directory[directory["display_label"] == label_b].iloc[0]
    return SelectedPlayerPair(
        row_a=row_a,
        row_b=row_b,
        pid_a=int(row_a["player_id"]),
        pid_b=int(row_b["player_id"]),
        name_a=str(row_a["player_name"] or label_a),
        name_b=str(row_b["player_name"] or label_b),
    )


def format_inactive_player_notes(
    *players: tuple[str, object],
    reference_date: object,
) -> list[str]:
    """Return formatted inactive-player notice clauses for any inactive player in `players`."""
    notes: list[str] = []
    for name, last_match_date in players:
        if is_player_inactive(last_match_date, reference_date):
            notes.append(
                f"**{name}** (last tour match: {format_month_year(last_match_date)})"
            )
    return notes
