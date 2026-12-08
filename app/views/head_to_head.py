"""Head-to-Head Explorer tab: rivalry summary, surface splits, Elo curves, and match log."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from data import (
    get_head_to_head_matches,
    get_head_to_head_summary,
    get_player_elo_history,
)
from tennis_analytics.analytics import (
    format_month_year,
    format_tourney_level,
    is_player_inactive,
)
from tennis_analytics.charts import build_h2h_elo_chart


def _fmt_pct(val: object) -> str:
    if val is None or pd.isna(val):
        return "—"
    return f"{float(val) * 100.0:.1f}%"


def _fmt_elo(val: object) -> str:
    if val is None or pd.isna(val):
        return "—"
    return f"{float(val):.1f}"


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


def _format_h2h_table(
    summary_df: pd.DataFrame,
    player_a_name: str,
    player_b_name: str,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Surface": summary_df["surface"],
            "Matches": summary_df["matches_played"].astype(int),
            f"{player_a_name} Wins": summary_df["player_a_wins"].astype(int),
            f"{player_b_name} Wins": summary_df["player_b_wins"].astype(int),
            f"{player_a_name} Win %": summary_df["player_a_win_pct"].map(_fmt_pct),
            "Finals": summary_df["finals_played"].astype(int),
            f"{player_a_name} Finals": summary_df["player_a_finals_wins"].astype(int),
            f"{player_b_name} Finals": summary_df["player_b_finals_wins"].astype(int),
            "Walkovers": summary_df["walkovers"].astype(int),
        }
    )


def _format_h2h_match_log(
    matches_df: pd.DataFrame,
    player_a_name: str,
    player_b_name: str,
) -> pd.DataFrame:
    recent = matches_df.iloc[::-1].copy()
    return pd.DataFrame(
        {
            "Date": recent["tourney_date"],
            "Tournament": recent["tourney_name"],
            "Surface": recent["surface"].fillna("Unknown"),
            "Level": recent["tourney_level"].map(format_tourney_level),
            "Round": recent["round"].fillna("—"),
            "Winner": recent["winner_name"].fillna("Unknown"),
            "Score": recent["score"].fillna(recent["completion_status"]),
            "Status": recent["completion_status"],
            f"{player_a_name} Elo": recent["player_a_elo_before"].map(_fmt_elo),
            f"{player_b_name} Elo": recent["player_b_elo_before"].map(_fmt_elo),
            "Upset": recent["is_upset"].map(
                lambda v: "—" if pd.isna(v) else ("Yes" if bool(v) else "No")
            ),
        }
    )


def render_head_to_head(
    tour: str,
    directory: pd.DataFrame,
    *,
    latest_tourney_date: date | None = None,
) -> None:
    """Render the Head-to-Head Explorer tab."""
    if len(directory) < 2:
        st.info("At least two players are required for Head-to-Head exploration.")
        return

    labels = directory["display_label"].tolist()
    key_a = f"h2h_player_a_{tour}"
    key_b = f"h2h_player_b_{tour}"

    if key_a not in st.session_state or st.session_state[key_a] not in labels:
        st.session_state[key_a] = _pick_default_label(
            directory, ("Rafael Nadal", "Jannik Sinner"), 0
        )
    if key_b not in st.session_state or st.session_state[key_b] not in labels:
        st.session_state[key_b] = _pick_default_label(
            directory, ("Novak Djokovic", "Carlos Alcaraz"), 1
        )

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
            key=f"h2h_swap_{tour}",
        )
    with col_b:
        label_b = st.selectbox("Player B", options=labels, key=key_b)

    row_a = directory[directory["display_label"] == label_a].iloc[0]
    row_b = directory[directory["display_label"] == label_b].iloc[0]
    pid_a = int(row_a["player_id"])
    pid_b = int(row_b["player_id"])
    name_a = str(row_a["player_name"] or label_a)
    name_b = str(row_b["player_name"] or label_b)

    if pid_a == pid_b:
        st.info("Select two different players to compare their head-to-head rivalry.")
        return

    with st.spinner(f"Loading rivalry data for {name_a} vs {name_b}..."):
        summary_df = get_head_to_head_summary(tour, pid_a, pid_b)
        matches_df = get_head_to_head_matches(tour, pid_a, pid_b)
        hist_a = get_player_elo_history(tour, pid_a)
        hist_b = get_player_elo_history(tour, pid_b)

    # Top rivalry KPI metrics.
    has_meetings = not summary_df.empty
    if has_meetings:
        all_h2h = summary_df[summary_df["surface"] == "All"].iloc[0]
        a_wins = int(all_h2h["player_a_wins"])
        b_wins = int(all_h2h["player_b_wins"])
        finals_played = int(all_h2h["finals_played"])
        a_finals = int(all_h2h["player_a_finals_wins"])
        b_finals = int(all_h2h["player_b_finals_wins"])
        walkovers = int(all_h2h["walkovers"])
        span_text = f"{all_h2h['first_match_date'].year}–{all_h2h['last_match_date'].year}"
    else:
        a_wins = b_wins = finals_played = a_finals = b_finals = walkovers = 0
        span_text = "No meetings"

    elo_a = row_a["current_elo"]
    elo_b = row_b["current_elo"]
    elo_gap = (
        f"{float(elo_a) - float(elo_b):+.1f} ({name_a} − {name_b})"
        if pd.notna(elo_a) and pd.notna(elo_b)
        else None
    )

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        f"H2H ({name_a} – {name_b})",
        f"{a_wins} – {b_wins}",
        delta=f"{a_wins + b_wins} official matches",
        delta_color="off",
        delta_arrow="off",
    )
    k2.metric(
        "Finals Record",
        f"{a_finals} – {b_finals}",
        delta=f"{finals_played} tour finals",
        delta_color="off",
        delta_arrow="off",
    )
    k3.metric(
        "Latest Overall Elo",
        f"{_fmt_elo(elo_a)} vs {_fmt_elo(elo_b)}",
        delta=elo_gap,
        delta_color="off",
        delta_arrow="off",
    )
    k4.metric(
        "Rivalry Span",
        span_text,
        delta=f"{walkovers} walkover(s)" if walkovers > 0 else "0 walkovers",
        delta_color="off",
        delta_arrow="off",
    )

    inactive_notes: list[str] = []
    if is_player_inactive(row_a["last_match_date"], latest_tourney_date):
        inactive_notes.append(
            f"**{name_a}** (last tour match: {format_month_year(row_a['last_match_date'])})"
        )
    if is_player_inactive(row_b["last_match_date"], latest_tourney_date):
        inactive_notes.append(
            f"**{name_b}** (last tour match: {format_month_year(row_b['last_match_date'])})"
        )
    if inactive_notes:
        st.caption(
            "Inactive / retired notice: "
            + " and ".join(inactive_notes)
            + " — Latest Elo reflects their final recorded rating in this dataset."
        )

    # Surface breakdown table.
    st.markdown("---")
    st.markdown("### Surface Breakdown")
    if has_meetings:
        st.dataframe(
            _format_h2h_table(summary_df, name_a, name_b),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info(
            f"No official tour meetings recorded between **{name_a}** and **{name_b}** "
            "in this dataset — comparing their career Elo trajectories below."
        )

    # Side-by-side Elo curves.
    st.markdown("### Side-by-Side Elo Trajectories")
    elo_surface_choice = st.segmented_control(
        "Elo rating scope",
        options=["All", "Hard", "Clay", "Grass", "Carpet"],
        default="All",
        key=f"h2h_elo_surface_{tour}",
    )
    effective_scope = elo_surface_choice or "All"
    h2h_fig = build_h2h_elo_chart(
        hist_a,
        hist_b,
        player_a_name=name_a,
        player_b_name=name_b,
        h2h_matches=matches_df,
        surface=effective_scope,
    )
    st.plotly_chart(h2h_fig, width="stretch")

    # Full rivalry match log.
    if not matches_df.empty:
        st.markdown("### Rivalry Match Log")
        st.dataframe(
            _format_h2h_match_log(matches_df, name_a, name_b),
            width="stretch",
            hide_index=True,
        )
