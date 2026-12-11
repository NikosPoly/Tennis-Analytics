"""Head-to-Head Explorer tab: rivalry summary, surface splits, Elo curves, and match log."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from components import (
    fmt_elo,
    fmt_pct,
    format_inactive_player_notes,
    render_player_pair_selector,
)
from data import (
    get_head_to_head_matches,
    get_head_to_head_summary,
    get_player_elo_history,
)
from tennis_analytics.analytics import format_tourney_level
from tennis_analytics.charts import build_h2h_elo_chart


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
            f"{player_a_name} Win %": summary_df["player_a_win_pct"].map(fmt_pct),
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
            f"{player_a_name} Elo": recent["player_a_elo_before"].map(fmt_elo),
            f"{player_b_name} Elo": recent["player_b_elo_before"].map(fmt_elo),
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

    pair = render_player_pair_selector(
        directory,
        tour=tour,
        key_prefix="h2h",
        default_a=("Rafael Nadal", "Jannik Sinner"),
        default_b=("Novak Djokovic", "Carlos Alcaraz"),
    )
    row_a, row_b = pair.row_a, pair.row_b
    pid_a, pid_b = pair.pid_a, pair.pid_b
    name_a, name_b = pair.name_a, pair.name_b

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
        f"{fmt_elo(elo_a)} vs {fmt_elo(elo_b)}",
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

    inactive_notes = format_inactive_player_notes(
        (name_a, row_a["last_match_date"]),
        (name_b, row_b["last_match_date"]),
        reference_date=latest_tourney_date,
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
