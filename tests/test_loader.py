"""Unit tests for `tennis_analytics.loader` CSV discovery, preparation, and dry-run loading."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from tennis_analytics.loader import discover_match_files, load_tour, prepare_tour_data


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


def _sample_player_rows() -> list[dict[str, object]]:
    return [
        {
            "player_id": 1001,
            "name_first": "Player",
            "name_last": "One",
            "hand": "R",
            "dob": "19980510",
            "ioc": "ESP",
            "height": 188,
            "wikidata_id": "Q1",
        },
        {
            "player_id": 1002,
            "name_first": "Player",
            "name_last": "Two",
            "hand": "L",
            "dob": "20010816",
            "ioc": "ITA",
            "height": 191,
            "wikidata_id": "Q2",
        },
    ]


def _sample_match_row(
    *,
    tourney_id: str,
    tourney_date: int,
    match_num: int,
    score: str = "6-4 6-3",
    w_df: int = 2,
    w_2nd_won: int = 18,
) -> dict[str, object]:
    return {
        "tourney_id": tourney_id,
        "tourney_name": "Sample Open",
        "surface": "Hard",
        "draw_size": 32,
        "tourney_level": "A",
        "tourney_date": tourney_date,
        "match_num": match_num,
        "winner_id": 1001,
        "winner_seed": 1,
        "winner_entry": None,
        "winner_name": "Player One",
        "winner_hand": "R",
        "winner_ht": 188,
        "winner_ioc": "ESP",
        "winner_age": 26.0,
        "loser_id": 1002,
        "loser_seed": 2,
        "loser_entry": None,
        "loser_name": "Player Two",
        "loser_hand": "L",
        "loser_ht": 191,
        "loser_ioc": "ITA",
        "loser_age": 23.0,
        "score": score,
        "best_of": 3,
        "round": "F",
        "minutes": 95,
        "w_ace": 8,
        "w_df": w_df,
        "w_svpt": 70,
        "w_1stIn": 45,
        "w_1stWon": 36,
        "w_2ndWon": w_2nd_won,
        "w_SvGms": 10,
        "w_bpSaved": 2,
        "w_bpFaced": 3,
        "l_ace": 5,
        "l_df": 3,
        "l_svpt": 68,
        "l_1stIn": 40,
        "l_1stWon": 28,
        "l_2ndWon": 14,
        "l_SvGms": 10,
        "l_bpSaved": 1,
        "l_bpFaced": 4,
        "winner_rank": 5,
        "winner_rank_points": 4500,
        "loser_rank": 12,
        "loser_rank_points": 2900,
    }


def test_discover_match_files_sorts_filters_and_validates(tmp_path: Path) -> None:
    atp_dir = tmp_path / "atp"
    atp_dir.mkdir()
    for name in (
        "atp_matches_2025.csv",
        "atp_matches_2023.csv",
        "atp_matches_2024.csv",
        "atp_matches_qual_2024.csv",  # ignored non-matching pattern
        "wta_matches_2024.csv",  # ignored other tour
    ):
        (atp_dir / name).write_text("col\n", encoding="utf-8")

    all_files = discover_match_files(tmp_path, "ATP")
    assert [p.name for p in all_files] == [
        "atp_matches_2023.csv",
        "atp_matches_2024.csv",
        "atp_matches_2025.csv",
    ]

    filtered = discover_match_files(tmp_path, "atp", start_year=2024, end_year=2025)
    assert [p.name for p in filtered] == [
        "atp_matches_2024.csv",
        "atp_matches_2025.csv",
    ]

    with pytest.raises(ValueError, match="start_year"):
        discover_match_files(tmp_path, "atp", start_year=2025, end_year=2024)

    with pytest.raises(FileNotFoundError, match="Raw data directory not found"):
        discover_match_files(tmp_path, "wta")

    with pytest.raises(FileNotFoundError, match="No match CSV files found"):
        discover_match_files(tmp_path, "atp", start_year=2030, end_year=2031)


def test_prepare_tour_data_and_dry_run_load_tour(tmp_path: Path) -> None:
    atp_dir = tmp_path / "atp"
    _write_csv(atp_dir / "atp_players.csv", _sample_player_rows())
    _write_csv(
        atp_dir / "atp_matches_2024.csv",
        [
            _sample_match_row(tourney_id="2024-001", tourney_date=20240115, match_num=1),
            _sample_match_row(
                tourney_id="2024-001",
                tourney_date=20240115,
                match_num=2,
                score="W/O",
            ),
        ],
    )
    _write_csv(
        atp_dir / "atp_matches_2025.csv",
        [
            # Intentional serve-math anomaly: 2ndWon (25) + df (5) = 30 > svpt (70) - 1stIn (45) = 25
            _sample_match_row(
                tourney_id="2025-001",
                tourney_date=20250113,
                match_num=1,
                w_df=5,
                w_2nd_won=25,
            ),
        ],
    )

    prepared = prepare_tour_data(tmp_path, tour="ATP")
    assert prepared.tour == "atp"
    assert len(prepared.match_files) == 2
    assert len(prepared.players) == 2
    assert len(prepared.tournaments) == 2
    assert len(prepared.matches) == 3
    assert prepared.stat_anomaly_uids == ("atp:2025-001:1",)
    assert prepared.completion_status_counts == {"completed": 2, "walkover": 1}

    summary = load_tour(conn=None, raw_dir=tmp_path, tour="atp", dry_run=True)
    assert summary.dry_run is True
    assert summary.match_files == 2
    assert summary.players_prepared == 2
    assert summary.tournaments_prepared == 2
    assert summary.matches_prepared == 3
    assert summary.players_affected == 0
    assert summary.tournaments_affected == 0
    assert summary.matches_affected == 0
    assert summary.stat_anomalies == 1
    assert summary.stat_anomaly_sample == ("atp:2025-001:1",)

    with pytest.raises(ValueError, match="conn is required"):
        load_tour(conn=None, raw_dir=tmp_path, tour="atp", dry_run=False)
