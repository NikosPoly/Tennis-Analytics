"""Tennis Analytics interactive Streamlit explorer & matchup app.

Launch from the repository root:
    streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import psycopg
import streamlit as st

from data import get_available_tours, get_player_directory, get_tour_overview
from tennis_analytics.analytics import TourOverview
from views.head_to_head import render_head_to_head
from views.matchup_predictor import render_matchup_predictor
from views.player_explorer import render_player_explorer

st.set_page_config(
    page_title="Tennis Analytics",
    page_icon="🎾",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _render_sidebar() -> tuple[str, TourOverview]:
    """Render sidebar controls and dataset status; return (selected_tour, overview)."""
    with st.sidebar:
        st.title("🎾 Tennis Analytics")
        st.caption("PostgreSQL Analytics · Chronological Elo · Leakage-Free ML")

        try:
            tours = get_available_tours()
        except (ValueError, psycopg.Error) as exc:
            st.error(
                "Could not connect to PostgreSQL.\n\n"
                "Make sure Docker PostgreSQL is running and data is loaded:\n"
                "```bash\n"
                "docker compose up -d --wait\n"
                "python scripts/load_db.py\n"
                "python scripts/apply_views.py\n"
                "python scripts/compute_elo.py\n"
                "```\n"
                f"Details: `{exc}`"
            )
            st.stop()

        if not tours:
            st.warning(
                "PostgreSQL is running, but no matches are loaded yet. "
                "Run `python scripts/load_db.py` first."
            )
            st.stop()

        selected_tour = st.selectbox(
            "Tour",
            options=tours,
            format_func=lambda t: t.upper(),
            index=0,
        )

        overview = get_tour_overview(selected_tour)

        st.markdown("---")
        st.markdown("**Dataset Status**")
        season_range = (
            f"{overview.min_season}–{overview.max_season}"
            if overview.min_season is not None and overview.max_season is not None
            else "—"
        )
        c1, c2 = st.columns(2)
        c1.metric("Seasons", season_range)
        c2.metric("Matches", f"{overview.total_matches:,}")
        c3, c4 = st.columns(2)
        c3.metric("Players", f"{overview.total_players:,}")
        c4.metric("Events", f"{overview.total_tournaments:,}")
        if overview.latest_tourney_date is not None:
            st.caption(f"Latest tournament week: `{overview.latest_tourney_date}`")

        if not overview.has_match_elo:
            st.warning(
                "`match_elo` is empty for this tour. Run `python scripts/compute_elo.py` "
                "to enable Elo trajectories."
            )

        st.markdown("---")
        if st.button("Refresh DB & Model Cache", width="stretch"):
            st.cache_data.clear()
            st.cache_resource.clear()
            st.rerun()

        st.caption(
            "Data: Jeff Sackmann (Tennis Abstract) via `tennis-sackmann-archive` · "
            "CC BY-NC-SA 4.0"
        )

    return selected_tour, overview


def main() -> None:
    tour, overview = _render_sidebar()

    try:
        directory = get_player_directory(tour, min_matches=1)
    except psycopg.Error as exc:
        st.error(
            "Failed to query SQL analytics views (`v_player_career_stats` / `v_match_details`). "
            "Run `python scripts/apply_views.py` and refresh.\n\n"
            f"Details: `{exc}`"
        )
        st.stop()

    st.title(f"Tennis Analytics — {tour.upper()} Explorer")

    tab_player, tab_h2h, tab_predictor = st.tabs(
        [
            "🎾 Player Explorer",
            "⚔️ Head-to-Head Explorer",
            "🤖 Matchup Predictor",
        ]
    )

    with tab_player:
        render_player_explorer(
            tour,
            directory,
            latest_tourney_date=overview.latest_tourney_date,
        )

    with tab_h2h:
        render_head_to_head(
            tour,
            directory,
            latest_tourney_date=overview.latest_tourney_date,
        )

    with tab_predictor:
        render_matchup_predictor(
            tour,
            directory,
            latest_tourney_date=overview.latest_tourney_date,
        )


if __name__ == "__main__":
    main()
