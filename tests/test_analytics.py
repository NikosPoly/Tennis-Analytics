"""Unit and PostgreSQL integration tests for `tennis_analytics.analytics`."""

from __future__ import annotations

from datetime import date

import pandas as pd
import psycopg
import pytest

from tennis_analytics.analytics import (
    FEATURE_LABELS,
    H2H_SUMMARY_COLUMNS,
    MATCH_CATALOG_COLUMNS,
    SERVE_RETURN_METRICS,
    allowed_surfaces_for_level,
    build_match_catalog_labels,
    build_player_display_labels,
    default_best_of_for_level,
    fetch_available_seasons,
    fetch_available_tours,
    fetch_head_to_head_matches,
    fetch_head_to_head_summary,
    fetch_match_catalog,
    fetch_match_filter_options,
    fetch_player_career_stats,
    fetch_player_directory,
    fetch_player_elo_history,
    fetch_tour_overview,
    format_feature_label,
    format_hand,
    format_indoor,
    format_month_year,
    format_split_badge,
    format_tourney_level,
    is_player_inactive,
    orient_head_to_head_summary,
    sort_surface_rows,
)
from tennis_analytics.prediction.features import ALL_FEATURE_COLUMNS


# =============================================================================
# Pure unit tests (no PostgreSQL required)
# =============================================================================


def test_feature_labels_cover_all_ml_features() -> None:
    missing = set(ALL_FEATURE_COLUMNS) - set(FEATURE_LABELS)
    assert not missing, f"Missing human-readable labels for features: {sorted(missing)}"
    assert format_feature_label("blended_elo_diff") == "Blended Elo gap (50/50)"
    assert format_feature_label("custom_future_feature") == "Custom future feature"
    assert format_tourney_level("g") == "Grand Slam"
    assert format_tourney_level("500") == "ATP 500"
    assert format_tourney_level("250") == "ATP 250"
    assert format_tourney_level(None) == "Other"
    assert format_indoor("I") == "Indoor"
    assert format_indoor("O") == "Outdoor"
    assert format_indoor(None) == "—"
    assert format_hand("L") == "Left-handed"
    assert format_hand(None) == "Unknown"
    assert len(SERVE_RETURN_METRICS) == 11


def test_inactivity_and_modern_format_helpers() -> None:
    ref = date(2026, 6, 1)
    assert is_player_inactive(date(2024, 11, 19), ref) is True
    assert is_player_inactive(date(2026, 5, 1), ref) is False
    assert is_player_inactive(None, ref) is False
    assert is_player_inactive(pd.NaT, ref) is False
    assert format_month_year(date(2024, 11, 19)) == "Nov 2024"
    assert format_month_year(None) == "—"
    assert default_best_of_for_level("G") == 5
    assert default_best_of_for_level("g") == 5
    assert default_best_of_for_level("M") == 3
    assert default_best_of_for_level("A") == 3
    assert default_best_of_for_level(None) == 3
    assert allowed_surfaces_for_level("G") == ("Hard", "Clay", "Grass")
    assert allowed_surfaces_for_level("M") == ("Hard", "Clay", "Carpet")
    assert allowed_surfaces_for_level("F") == ("Hard", "Carpet")
    assert allowed_surfaces_for_level("O") == ("Hard", "Clay", "Grass")
    assert allowed_surfaces_for_level("500") == ("Hard", "Clay", "Grass", "Carpet")
    assert allowed_surfaces_for_level("250") == ("Hard", "Clay", "Grass", "Carpet")
    assert allowed_surfaces_for_level("A") == ("Hard", "Clay", "Grass", "Carpet")
    assert allowed_surfaces_for_level("D") == ("Hard", "Clay", "Grass", "Carpet")


def test_sort_surface_rows_canonical_order() -> None:
    df = pd.DataFrame(
        {
            "surface": ["Grass", "Unknown", "Clay", "All", "Carpet", "Hard", "IndoorWood"],
            "wins": [10, 1, 20, 60, 5, 24, 2],
        }
    )
    ordered = sort_surface_rows(df)
    assert ordered["surface"].tolist() == [
        "All",
        "Hard",
        "Clay",
        "Grass",
        "Carpet",
        "Unknown",
        "IndoorWood",
    ]


def test_build_player_display_labels_disambiguates_duplicates_only() -> None:
    directory = pd.DataFrame(
        {
            "player_id": [104925, 200001, 200002, 200003],
            "player_name": ["Novak Djokovic", "Alex Smith", "Alex Smith", None],
            "ioc": ["SRB", "USA", None, "FRA"],
        }
    )
    labels = build_player_display_labels(directory)
    assert labels.tolist() == [
        "Novak Djokovic",
        "Alex Smith (USA, #200001)",
        "Alex Smith (#200002)",
        "Player #200003",
    ]


def test_orient_head_to_head_summary_swaps_when_reversed() -> None:
    canonical = pd.DataFrame(
        [
            {
                "tour": "atp",
                "player_a_id": 100,
                "player_a_name": "Player One",
                "player_b_id": 200,
                "player_b_name": "Player Two",
                "surface": "Clay",
                "matches_played": 10,
                "player_a_wins": 7,
                "player_b_wins": 3,
                "player_a_win_pct": 0.7,
                "walkovers": 1,
                "finals_played": 4,
                "player_a_finals_wins": 3,
                "player_b_finals_wins": 1,
                "first_match_date": date(2015, 5, 1),
                "last_match_date": date(2023, 6, 1),
            },
            {
                "tour": "atp",
                "player_a_id": 100,
                "player_a_name": "Player One",
                "player_b_id": 200,
                "player_b_name": "Player Two",
                "surface": "All",
                "matches_played": 15,
                "player_a_wins": 9,
                "player_b_wins": 6,
                "player_a_win_pct": 0.6,
                "walkovers": 1,
                "finals_played": 5,
                "player_a_finals_wins": 3,
                "player_b_finals_wins": 2,
                "first_match_date": date(2015, 5, 1),
                "last_match_date": date(2023, 6, 1),
            },
        ]
    )

    forward = orient_head_to_head_summary(canonical, 100, 200)
    assert forward["surface"].tolist() == ["All", "Clay"]
    assert forward.loc[0, "player_a_wins"] == 9
    assert forward.loc[0, "player_b_wins"] == 6
    assert forward.loc[0, "player_a_win_pct"] == pytest.approx(0.6)

    reversed_df = orient_head_to_head_summary(canonical, 200, 100)
    assert reversed_df["surface"].tolist() == ["All", "Clay"]
    assert reversed_df.loc[0, "player_a_id"] == 200
    assert reversed_df.loc[0, "player_a_name"] == "Player Two"
    assert reversed_df.loc[0, "player_b_id"] == 100
    assert reversed_df.loc[0, "player_b_name"] == "Player One"
    assert reversed_df.loc[0, "player_a_wins"] == 6
    assert reversed_df.loc[0, "player_b_wins"] == 9
    assert reversed_df.loc[0, "player_a_finals_wins"] == 2
    assert reversed_df.loc[0, "player_b_finals_wins"] == 3
    assert reversed_df.loc[0, "player_a_win_pct"] == pytest.approx(0.4)

    empty = orient_head_to_head_summary(pd.DataFrame(), 100, 200)
    assert empty.empty
    assert list(empty.columns) == list(H2H_SUMMARY_COLUMNS)

    with pytest.raises(ValueError, match="two distinct"):
        orient_head_to_head_summary(canonical, 100, 100)


def test_split_badge_and_match_catalog_labels() -> None:
    test_badge = format_split_badge("test")
    assert test_badge.short_tag == "[TEST]"
    assert test_badge.severity == "success"
    assert "2024–2026" in test_badge.label

    train_badge = format_split_badge("train")
    assert train_badge.short_tag == "[TRAIN]"
    assert train_badge.severity == "warning"

    val_badge = format_split_badge("val")
    assert val_badge.short_tag == "[VAL]"
    assert val_badge.severity == "info"

    burn_badge = format_split_badge("burn_in")
    assert burn_badge.short_tag == "[WARM-UP]"

    catalog = pd.DataFrame(
        [
            {
                "match_uid": "atp:2025-540:127",
                "tourney_id": "2025-540",
                "season": 2025,
                "tourney_date": date(2025, 6, 30),
                "tourney_name": "Wimbledon",
                "surface": "Grass",
                "round": "F",
                "winner_id": 206173,
                "winner_name": "Jannik Sinner",
                "loser_id": 207989,
                "loser_name": "Carlos Alcaraz",
                "score": "4-6 6-4 6-4 6-4",
                "completion_status": "completed",
            },
            {
                "match_uid": "atp:2008-540:127",
                "tourney_id": "2008-540",
                "season": 2008,
                "tourney_date": date(2008, 6, 23),
                "tourney_name": "Wimbledon",
                "surface": "Grass",
                "round": "F",
                "winner_id": 104745,
                "winner_name": "Rafael Nadal",
                "loser_id": 103819,
                "loser_name": "Roger Federer",
                "score": None,
                "completion_status": "walkover",
            },
        ]
    )
    labels = build_match_catalog_labels(catalog)
    assert len(labels) == 2
    assert "[TEST]" in labels.iloc[0]
    assert "Jannik Sinner def. Carlos Alcaraz" in labels.iloc[0]
    assert "[TRAIN]" in labels.iloc[1]
    assert "(walkover)" in labels.iloc[1]
    assert build_match_catalog_labels(pd.DataFrame()).empty


# =============================================================================
# PostgreSQL integration tests (skipped automatically if DB is unavailable)
# =============================================================================


@pytest.fixture(scope="module")
def atp_directory(pg_analytics_conn: psycopg.Connection) -> pd.DataFrame:
    """Fetch the ATP player directory once for reuse across DB integration tests."""
    return fetch_player_directory(pg_analytics_conn, tour="atp", min_matches=1)


def test_fetch_tour_overview_and_player_directory(
    pg_analytics_conn: psycopg.Connection,
    atp_directory: pd.DataFrame,
) -> None:
    tours = fetch_available_tours(pg_analytics_conn)
    assert "atp" in tours

    overview = fetch_tour_overview(pg_analytics_conn, tour="atp")
    assert overview.tour == "atp"
    assert overview.total_matches > 0
    assert overview.total_players > 0
    assert overview.total_tournaments > 0
    assert overview.min_season is not None
    assert overview.max_season is not None
    assert overview.min_season <= overview.max_season
    assert overview.latest_tourney_date is not None
    assert overview.has_match_elo is True

    assert not atp_directory.empty
    assert (atp_directory["matches_played"] >= 1).all()
    assert atp_directory["display_label"].is_unique
    # Top row should be a high-Elo legend (e.g. Djokovic, Sinner, Alcaraz, Nadal, Federer).
    assert float(atp_directory.iloc[0]["peak_elo"]) > 2200.0


def test_fetch_player_career_stats_and_elo_history(
    pg_analytics_conn: psycopg.Connection,
    atp_directory: pd.DataFrame,
) -> None:
    nadal_rows = atp_directory[atp_directory["player_name"] == "Rafael Nadal"]
    if nadal_rows.empty:
        pytest.skip("Rafael Nadal not present in loaded dataset.")
    nadal_id = int(nadal_rows.iloc[0]["player_id"])

    career = fetch_player_career_stats(pg_analytics_conn, nadal_id, tour="atp")
    assert not career.empty
    assert career.iloc[0]["surface"] == "All"
    assert "Clay" in set(career["surface"])
    assert career.iloc[0]["atp_id"] == "N409"
    assert career.iloc[0]["country_history"] == "ESP"

    history = fetch_player_elo_history(pg_analytics_conn, nadal_id, tour="atp")
    assert not history.empty
    assert set(history["result"].unique()).issubset({"W", "L"})
    assert history["tourney_date"].is_monotonic_increasing
    assert history["elo_after"].notna().all()
    assert float(history["elo_after"].max()) > 2300.0
    assert "indoor" in history.columns
    assert set(history["indoor"].dropna().unique()) <= {"I", "O"}


def test_fetch_head_to_head_orientation_and_matches(
    pg_analytics_conn: psycopg.Connection,
    atp_directory: pd.DataFrame,
) -> None:
    nadal_rows = atp_directory[atp_directory["player_name"] == "Rafael Nadal"]
    djokovic_rows = atp_directory[atp_directory["player_name"] == "Novak Djokovic"]
    if nadal_rows.empty or djokovic_rows.empty:
        pytest.skip("Nadal/Djokovic not present in loaded dataset.")

    nadal_id = int(nadal_rows.iloc[0]["player_id"])
    djokovic_id = int(djokovic_rows.iloc[0]["player_id"])

    summary_nd = fetch_head_to_head_summary(pg_analytics_conn, nadal_id, djokovic_id, tour="atp")
    summary_dn = fetch_head_to_head_summary(pg_analytics_conn, djokovic_id, nadal_id, tour="atp")

    assert summary_nd.iloc[0]["surface"] == "All"
    assert summary_dn.iloc[0]["surface"] == "All"
    assert int(summary_nd.iloc[0]["player_a_id"]) == nadal_id
    assert int(summary_dn.iloc[0]["player_a_id"]) == djokovic_id
    assert int(summary_nd.iloc[0]["player_a_wins"]) == int(summary_dn.iloc[0]["player_b_wins"])
    assert int(summary_nd.iloc[0]["player_b_wins"]) == int(summary_dn.iloc[0]["player_a_wins"])
    assert float(summary_nd.iloc[0]["player_a_win_pct"]) + float(
        summary_dn.iloc[0]["player_a_win_pct"]
    ) == pytest.approx(1.0)

    matches_nd = fetch_head_to_head_matches(pg_analytics_conn, nadal_id, djokovic_id, tour="atp")
    matches_dn = fetch_head_to_head_matches(pg_analytics_conn, djokovic_id, nadal_id, tour="atp")
    assert len(matches_nd) == len(matches_dn)
    assert len(matches_nd) > 0
    assert matches_nd["tourney_date"].is_monotonic_increasing
    assert (matches_nd["player_a_won"] == ~matches_dn["player_a_won"]).all()

    with pytest.raises(ValueError, match="two distinct"):
        fetch_head_to_head_summary(pg_analytics_conn, nadal_id, nadal_id, tour="atp")
    with pytest.raises(ValueError, match="two distinct"):
        fetch_head_to_head_matches(pg_analytics_conn, nadal_id, nadal_id, tour="atp")


def test_fetch_available_seasons_and_match_catalog(
    pg_analytics_conn: psycopg.Connection,
    atp_directory: pd.DataFrame,
) -> None:
    seasons = fetch_available_seasons(pg_analytics_conn, tour="atp")
    assert seasons
    assert seasons == sorted(seasons, reverse=True)
    assert 2025 in seasons

    slams = fetch_match_catalog(
        pg_analytics_conn,
        tour="atp",
        season=2025,
        tourney_level="G",
        round_name="F",
        limit=20,
    )
    assert list(slams.columns) == list(MATCH_CATALOG_COLUMNS)
    assert len(slams) == 4
    assert (slams["season"] == 2025).all()
    assert (slams["tourney_level"] == "G").all()
    assert (slams["round"] == "F").all()

    labels = build_match_catalog_labels(slams)
    assert labels.is_unique

    # Cascading filter options & exact counts (e.g. Wimbledon 2015 QF -> 4 matches, Grass only).
    wim_2015_qf = fetch_match_filter_options(
        pg_analytics_conn,
        tour="atp",
        season=2015,
        tourney_name="Wimbledon",
        round_name="QF",
    )
    assert wim_2015_qf.total_matches == 4
    assert wim_2015_qf.surfaces == ("Grass",)
    assert wim_2015_qf.levels == ("G",)
    assert "F" in wim_2015_qf.rounds and "QF" in wim_2015_qf.rounds
    assert "Roland Garros" in wim_2015_qf.tournaments

    rg_2015 = fetch_match_catalog(
        pg_analytics_conn,
        tour="atp",
        season=2015,
        tourney_name="Roland Garros",
        limit=200,
    )
    assert len(rg_2015) == 127
    assert (rg_2015["tourney_name"] == "Roland Garros").all()

    nadal_rows = atp_directory[atp_directory["player_name"] == "Rafael Nadal"]
    federer_rows = atp_directory[atp_directory["player_name"] == "Roger Federer"]
    if not nadal_rows.empty and not federer_rows.empty:
        nadal_id = int(nadal_rows.iloc[0]["player_id"])
        federer_id = int(federer_rows.iloc[0]["player_id"])
        rivalry = fetch_match_catalog(
            pg_analytics_conn,
            tour="atp",
            player_id=nadal_id,
            opponent_id=federer_id,
            surface="Grass",
            limit=50,
        )
        assert not rivalry.empty
        assert (rivalry["surface"] == "Grass").all()
        assert set(rivalry["winner_id"]).union(set(rivalry["loser_id"])) == {
            nadal_id,
            federer_id,
        }

    with pytest.raises(ValueError, match="positive"):
        fetch_match_catalog(pg_analytics_conn, limit=0)
    with pytest.raises(ValueError, match="distinct"):
        fetch_match_catalog(pg_analytics_conn, player_id=100, opponent_id=100)
