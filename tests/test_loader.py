"""Unit tests for `tennis_analytics.loader` CSV discovery, preparation, and dry-run loading."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import psycopg
import pytest

from tennis_analytics.loader import (
    discover_match_files,
    load_prepared_data,
    load_tour,
    prepare_tour_data,
)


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


def _sample_tml_row(
    *,
    tourney_id: str,
    tourney_date: int,
    match_num: int,
    winner_id: str,
    winner_name: str,
    loser_id: str,
    loser_name: str,
    tourney_level: str = "250",
) -> dict[str, object]:
    row = _sample_match_row(
        tourney_id=tourney_id,
        tourney_date=tourney_date,
        match_num=match_num,
    )
    row["tourney_level"] = tourney_level
    row["indoor"] = "O"
    row["winner_id"] = winner_id
    row["winner_name"] = winner_name
    row["loser_id"] = loser_id
    row["loser_name"] = loser_name
    return row


def test_prepare_tour_data_with_tml_override_and_active_disambiguation(tmp_path: Path) -> None:
    atp_dir = tmp_path / "atp"
    tml_dir = tmp_path / "tml"

    # Duplicate Sackmann rows for Player One (only 1001 is active in 2025 matches).
    players = _sample_player_rows() + [
        {
            "player_id": 9999,
            "name_first": "Player",
            "name_last": "One",
            "hand": "R",
            "dob": "19980510",
            "ioc": "ESP",
            "height": 188,
            "wikidata_id": None,
        }
    ]
    _write_csv(atp_dir / "atp_players.csv", players)
    _write_csv(
        atp_dir / "atp_matches_2025.csv",
        [_sample_match_row(tourney_id="2025-001", tourney_date=20250110, match_num=1)],
    )
    # Stale partial Sackmann 2026 file that should be completely overridden by TML 2026.
    _write_csv(
        atp_dir / "atp_matches_2026.csv",
        [_sample_match_row(tourney_id="2026-0339", tourney_date=20260104, match_num=99)],
    )
    _write_csv(
        tml_dir / "2026.csv",
        [
            _sample_tml_row(
                tourney_id="2026-339",
                tourney_date=20260104,
                match_num=1,
                winner_id="P001",
                winner_name="Player One",
                loser_id="NEW1",
                loser_name="Brand New",
                tourney_level="250",
            ),
            _sample_tml_row(
                tourney_id="2026-339",
                tourney_date=20260106,
                match_num=2,
                winner_id="P001",
                winner_name="Player One",
                loser_id="P002",
                loser_name="Player Two",
                tourney_level="250",
            ),
        ],
    )

    prepared = prepare_tour_data(tmp_path, tour="atp", tml_years=(2026,))
    assert len(prepared.match_files) == 2
    assert [p.name for p in prepared.tml_files] == ["2026.csv"]
    assert prepared.tml_synthetic_players == 1
    assert len(prepared.players) == 4  # 3 Sackmann + 1 synthesized debutant
    # Sackmann 2026-0339 was excluded; TML 2026-339 normalized to level 'A' and single start date.
    assert set(prepared.tournaments["tourney_id"].tolist()) == {"2025-001", "2026-339"}
    t26 = prepared.tournaments.loc[prepared.tournaments["tourney_id"] == "2026-339"].iloc[0]
    assert t26["tourney_level"] == "A"
    assert str(t26["tourney_date"]) == "2026-01-04"
    # Active match count from 2025 disambiguates Player One to 1001 (not 9999).
    m26 = prepared.matches.loc[prepared.matches["tourney_id"] == "2026-339"]
    assert (m26["winner_id"] == 1001).all()

    # Even when loading ONLY 2026, historical Sackmann 2025 still disambiguates Player One -> 1001.
    prepared_2026_only = prepare_tour_data(
        tmp_path,
        tour="atp",
        start_year=2026,
        end_year=2026,
        tml_years=(2026,),
    )
    assert (prepared_2026_only.matches["winner_id"] == 1001).all()

    # Validation guardrails.
    with pytest.raises(ValueError, match="tour='atp' only"):
        prepare_tour_data(tmp_path, tour="wta", tml_years=(2026,))
    with pytest.raises(ValueError, match="tml_years must be provided"):
        prepare_tour_data(tmp_path, tour="atp", tml_dir=tml_dir)
    with pytest.raises(ValueError, match="earlier than start_year"):
        prepare_tour_data(tmp_path, tour="atp", start_year=2027, tml_years=(2026,))
    with pytest.raises(FileNotFoundError, match="TML match CSV not found"):
        prepare_tour_data(tmp_path, tour="atp", tml_years=(2027,))
    with pytest.raises(ValueError, match="not present in prepared data"):
        load_tour(
            conn=None,
            raw_dir=tmp_path,
            tour="atp",
            start_year=2026,
            end_year=2026,
            tml_years=(2026,),
            replace_seasons=(2025,),
            dry_run=True,
        )


def test_load_prepared_data_replace_seasons_is_atomic_and_idempotent(
    pg_conn: psycopg.Connection,
    tmp_path: Path,
) -> None:
    """Verify replace_seasons prunes stale matches/tournaments and is 0-write on re-run."""
    test_tour = "_test_replace"
    tour_dir = tmp_path / test_tour
    _write_csv(tour_dir / f"{test_tour}_players.csv", _sample_player_rows())
    _write_csv(
        tour_dir / f"{test_tour}_matches_2025.csv",
        [_sample_match_row(tourney_id="2025-001", tourney_date=20250110, match_num=1)],
    )
    _write_csv(
        tour_dir / f"{test_tour}_matches_2026.csv",
        [
            _sample_match_row(tourney_id="2026-0339", tourney_date=20260104, match_num=400),
            _sample_match_row(tourney_id="2026-0339", tourney_date=20260104, match_num=399),
        ],
    )
    initial = prepare_tour_data(tmp_path, tour=test_tour)

    # Replacement 2026 batch uses a different tourney_id (`2026-339`) and match_num (`1`).
    _write_csv(
        tour_dir / f"{test_tour}_matches_2026.csv",
        [
            _sample_match_row(tourney_id="2026-339", tourney_date=20260104, match_num=1),
        ],
    )
    refreshed = prepare_tour_data(tmp_path, tour=test_tour)

    with pg_conn.transaction(force_rollback=True):
        load_prepared_data(pg_conn, initial, ensure_schema=False)

        first_replace = load_prepared_data(
            pg_conn,
            refreshed,
            ensure_schema=False,
            replace_seasons=(2026,),
        )
        assert first_replace.matches_deleted == 2
        assert first_replace.tournaments_deleted == 1
        assert first_replace.matches_affected == 1

        # Re-running with identical data must be strictly 0-write idempotent.
        second_replace = load_prepared_data(
            pg_conn,
            refreshed,
            ensure_schema=False,
            replace_seasons=(2026,),
        )
        assert second_replace.players_affected == 0
        assert second_replace.tournaments_affected == 0
        assert second_replace.matches_affected == 0
        assert second_replace.matches_deleted == 0
        assert second_replace.tournaments_deleted == 0

        # Confirm 2025 remained intact and only the new 2026 match/tournament exist.
        with pg_conn.cursor() as cur:
            cur.execute(
                "SELECT tourney_id, match_num FROM matches WHERE tour = %s ORDER BY tourney_id, match_num",
                (test_tour,),
            )
            assert cur.fetchall() == [("2025-001", 1), ("2026-339", 1)]
            cur.execute(
                "SELECT tourney_id FROM tournaments WHERE tour = %s ORDER BY tourney_id",
                (test_tour,),
            )
            assert cur.fetchall() == [("2025-001",), ("2026-339",)]


def test_prepare_tour_data_curated_resolves_atp_ids_and_validates_unknown(tmp_path: Path) -> None:
    atp_dir = tmp_path / "atp"
    _write_csv(
        atp_dir / "atp_players.csv",
        [
            {
                "player_id": 206173,
                "atp_id": "S0AG",
                "name_first": "Jannik",
                "name_last": "Sinner",
                "hand": "R",
                "dob": "20010816",
                "ioc": "ITA",
                "country_history": "ITA",
                "height": 191,
                "wikidata_id": "Q54812588",
            },
            {
                "player_id": 104467,
                "atp_id": "O207",
                "name_first": "Lamine",
                "name_last": "Ouahab",
                "hand": "R",
                "dob": "19841222",
                "ioc": "MAR",
                "country_history": "ALG (2002-2013), MAR (2014-2022)",
                "height": 185,
                "wikidata_id": "Q1355625",
            },
            {
                "player_id": 104421,
                "atp_id": "104421",
                "name_first": "Martin",
                "name_last": "Vilarrubi",
                "hand": "R",
                "dob": "19840902",
                "ioc": "URU",
                "country_history": "URU",
                "height": 180,
                "wikidata_id": None,
            },
        ],
    )
    row1 = _sample_match_row(tourney_id="2025-429", tourney_date=20251013, match_num=1)
    row1["tourney_level"] = "250"
    row1["indoor"] = "I"
    row1["winner_id"] = "S0AG"
    row1["loser_id"] = "O207"

    row2 = _sample_match_row(tourney_id="2025-429", tourney_date=20251013, match_num=2)
    row2["tourney_level"] = "250"
    row2["indoor"] = "I"
    row2["winner_id"] = "S0AG"
    row2["loser_id"] = "104421"

    _write_csv(atp_dir / "atp_matches_2025.csv", [row1, row2])

    prepared = prepare_tour_data(tmp_path, tour="atp")
    assert prepared.players["atp_id"].tolist() == ["S0AG", "O207", "104421"]
    assert prepared.players.loc[1, "country_history"] == "ALG (2002-2013), MAR (2014-2022)"
    assert prepared.tournaments.loc[0, "tourney_level"] == "250"
    assert prepared.tournaments.loc[0, "indoor"] == "I"
    assert prepared.matches["winner_id"].tolist() == [206173, 206173]
    assert prepared.matches["loser_id"].tolist() == [104467, 104421]

    # Unknown 4-char atp_id must fail loudly.
    bad_row = {**row1, "loser_id": "ZZZZ"}
    _write_csv(atp_dir / "atp_matches_2025.csv", [bad_row])
    with pytest.raises(ValueError, match="unmapped curated loser_id"):
        prepare_tour_data(tmp_path, tour="atp")

    # Safety guardrail: replace_tour cannot be combined with year filters or replace_seasons.
    with pytest.raises(ValueError, match="replace_tour cannot be combined with start_year"):
        load_tour(conn=None, raw_dir=tmp_path, tour="atp", start_year=2025, replace_tour=True, dry_run=True)
    with pytest.raises(ValueError, match="replace_tour cannot be combined with replace_seasons"):
        load_tour(
            conn=None, raw_dir=tmp_path, tour="atp", replace_seasons=(2025,), replace_tour=True, dry_run=True
        )


def test_load_prepared_data_replace_tour_prunes_obsolete_players_and_is_idempotent(
    pg_conn: psycopg.Connection,
    tmp_path: Path,
) -> None:
    """Verify replace_tour prunes stale matches, tournaments, and collapsed duplicate players."""
    test_tour = "_test_replace_tour"
    tour_dir = tmp_path / test_tour

    # Initial raw-style load has a duplicate player_id=9999 and old tourney_id 2016-M020.
    raw_players = _sample_player_rows() + [
        {
            "player_id": 9999,
            "name_first": "Duplicate",
            "name_last": "Player",
            "hand": "R",
            "dob": "19980510",
            "ioc": "ESP",
            "height": 188,
            "wikidata_id": None,
        }
    ]
    _write_csv(tour_dir / f"{test_tour}_players.csv", raw_players)
    m_old = _sample_match_row(tourney_id="2016-M020", tourney_date=20160509, match_num=1)
    m_old["loser_id"] = 9999
    _write_csv(tour_dir / f"{test_tour}_matches_2016.csv", [m_old])
    initial = prepare_tour_data(tmp_path, tour=test_tour)

    # Curated replacement merges duplicate 9999 away, adds atp_id/country_history/indoor, fixes tourney_id -> 2016-416.
    curated_players = [
        {**_sample_player_rows()[0], "atp_id": "P001", "country_history": "ESP"},
        {**_sample_player_rows()[1], "atp_id": "P002", "country_history": "ARG, ITA"},
    ]
    _write_csv(tour_dir / f"{test_tour}_players.csv", curated_players)
    m_new = _sample_match_row(tourney_id="2016-416", tourney_date=20160509, match_num=1)
    m_new["tourney_level"] = "500"
    m_new["indoor"] = "O"
    m_new["winner_id"] = "P001"
    m_new["loser_id"] = "P002"
    _write_csv(tour_dir / f"{test_tour}_matches_2016.csv", [m_new])
    curated = prepare_tour_data(tmp_path, tour=test_tour)

    with pg_conn.transaction(force_rollback=True):
        load_prepared_data(pg_conn, initial, ensure_schema=False)

        first = load_prepared_data(pg_conn, curated, ensure_schema=False, replace_tour=True)
        assert first.matches_deleted == 1
        assert first.tournaments_deleted == 1
        assert first.players_deleted == 1
        assert first.players_affected == 2
        assert first.tournaments_affected == 1
        assert first.matches_affected == 1

        # Re-running with identical curated data must be strictly 0-write, 0-delete idempotent.
        second = load_prepared_data(pg_conn, curated, ensure_schema=False, replace_tour=True)
        assert second.players_affected == 0
        assert second.tournaments_affected == 0
        assert second.matches_affected == 0
        assert second.players_deleted == 0
        assert second.tournaments_deleted == 0
        assert second.matches_deleted == 0

        with pg_conn.cursor() as cur:
            cur.execute(
                "SELECT player_id, atp_id, country_history FROM players WHERE tour = %s ORDER BY player_id",
                (test_tour,),
            )
            assert cur.fetchall() == [(1001, "P001", "ESP"), (1002, "P002", "ARG, ITA")]
            cur.execute(
                "SELECT tourney_id, tourney_level, indoor FROM tournaments WHERE tour = %s",
                (test_tour,),
            )
            assert cur.fetchall() == [("2016-416", "500", "O")]
