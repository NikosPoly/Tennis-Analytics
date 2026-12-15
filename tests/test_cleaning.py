"""Unit and local-data integration tests for `tennis_analytics.cleaning`."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from tennis_analytics.cleaning import (
    MATCHES_COLUMNS,
    PLAYERS_COLUMNS,
    STAT_COLUMNS,
    TOURNAMENTS_COLUMNS,
    clean_matches,
    clean_players,
    classify_completion_status,
    extract_tournaments,
)

RAW_ATP_DIR = Path(__file__).resolve().parents[1] / "data" / "raw" / "atp"
CURATED_ATP_DIR = Path(__file__).resolve().parents[1] / "data" / "curated" / "atp"


def _make_raw_match_row(**overrides: object) -> dict[str, object]:
    """Build a valid single raw match row matching Sackmann CSV columns."""
    row: dict[str, object] = {
        "tourney_id": "2025-9900",
        "tourney_name": "United Cup",
        "surface": "Hard",
        "draw_size": 18,
        "tourney_level": "A",
        "tourney_date": 20241227,
        "match_num": 400,
        "winner_id": 126203,
        "winner_seed": 1,
        "winner_entry": None,
        "winner_name": "Taylor Fritz",
        "winner_hand": "R",
        "winner_ht": 196,
        "winner_ioc": "USA",
        "winner_age": 27.1,
        "loser_id": 128034,
        "loser_seed": 2,
        "loser_entry": "WC",
        "loser_name": "Hubert Hurkacz",
        "loser_hand": "R",
        "loser_ht": 196,
        "loser_ioc": "POL",
        "loser_age": 27.8,
        "score": "6-4 5-7 7-6(4)",
        "best_of": 3,
        "round": "F",
        "minutes": 138,
        "w_ace": 13,
        "w_df": 3,
        "w_svpt": 96,
        "w_1stIn": 62,
        "w_1stWon": 51,
        "w_2ndWon": 20,
        "w_SvGms": 17,
        "w_bpSaved": 0,
        "w_bpFaced": 1,
        "l_ace": 17,
        "l_df": 0,
        "l_svpt": 96,
        "l_1stIn": 64,
        "l_1stWon": 51,
        "l_2ndWon": 20,
        "l_SvGms": 17,
        "l_bpSaved": 1,
        "l_bpFaced": 2,
        "winner_rank": 4,
        "winner_rank_points": 5100,
        "loser_rank": 16,
        "loser_rank_points": 2640,
    }
    row.update(overrides)
    return row


def test_clean_players_dob_heights_and_whitespace() -> None:
    raw = pd.DataFrame(
        [
            {
                "player_id": 100001,
                "name_first": "  Gardnar  ",
                "name_last": " Mulloy ",
                "hand": "R",
                "dob": "19131122",
                "ioc": " USA ",
                "height": 185,
                "wikidata_id": "Q54544",
            },
            {
                "player_id": 100002,
                "name_first": "Old   Player",
                "name_last": "",
                "hand": "A",
                "dob": "18890000",  # partial year-only date
                "ioc": None,
                "height": 132,  # corrupt height (< 140 cm)
                "wikidata_id": None,
            },
            {
                "player_id": 100003,
                "name_first": "Boundary",
                "name_last": "Tall",
                "hand": "L",
                "dob": 19870522.0,  # float-formatted YYYYMMDD
                "ioc": "SRB",
                "height": 230,  # valid upper bound
                "wikidata_id": "Q5812",
            },
            {
                "player_id": 100004,
                "name_first": "Missing",
                "name_last": "Dob",
                "hand": None,
                "dob": None,
                "ioc": "ESP",
                "height": 245,  # corrupt height (> 230 cm)
                "wikidata_id": None,
            },
        ]
    )

    cleaned = clean_players(raw, tour="ATP")

    assert tuple(cleaned.columns) == PLAYERS_COLUMNS
    assert cleaned["tour"].tolist() == ["atp", "atp", "atp", "atp"]
    assert cleaned.loc[0, "name_first"] == "Gardnar"
    assert cleaned.loc[0, "birth_date"] == date(1913, 11, 22)
    assert cleaned.loc[0, "birth_year"] == 1913
    assert cleaned.loc[0, "height_cm"] == 185

    assert cleaned.loc[1, "name_first"] == "Old Player"
    assert pd.isna(cleaned.loc[1, "name_last"])
    assert cleaned.loc[1, "birth_date"] is None
    assert cleaned.loc[1, "birth_year"] == 1889
    assert pd.isna(cleaned.loc[1, "height_cm"])

    assert cleaned.loc[2, "birth_date"] == date(1987, 5, 22)
    assert cleaned.loc[2, "birth_year"] == 1987
    assert cleaned.loc[2, "height_cm"] == 230

    assert cleaned.loc[3, "birth_date"] is None
    assert pd.isna(cleaned.loc[3, "birth_year"])
    assert pd.isna(cleaned.loc[3, "height_cm"])


def test_clean_players_rejects_duplicate_ids() -> None:
    raw = pd.DataFrame(
        [
            {
                "player_id": 100001,
                "name_first": "A",
                "name_last": "B",
                "hand": "R",
                "dob": None,
                "ioc": "USA",
                "height": None,
                "wikidata_id": None,
            },
            {
                "player_id": 100001,
                "name_first": "C",
                "name_last": "D",
                "hand": "L",
                "dob": None,
                "ioc": "ESP",
                "height": None,
                "wikidata_id": None,
            },
        ]
    )
    with pytest.raises(ValueError, match="Duplicate player_id"):
        clean_players(raw)


def test_clean_players_curated_atp_id_and_country_history() -> None:
    curated = pd.DataFrame(
        [
            {
                "player_id": 104467,
                "atp_id": " O207 ",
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
                "player_id": 100001,
                "atp_id": "",  # inactive pre-2000 player -> NULL atp_id
                "name_first": "Gardnar",
                "name_last": "Mulloy",
                "hand": "R",
                "dob": "19131122",
                "ioc": "USA",
                "country_history": "USA",
                "height": 185,
                "wikidata_id": "Q54544",
            },
            {
                "player_id": 100002,
                "atp_id": None,  # second NULL atp_id is allowed
                "name_first": "Old",
                "name_last": "Player",
                "hand": None,
                "dob": "18890000",
                "ioc": None,
                "country_history": None,
                "height": None,
                "wikidata_id": None,
            },
        ]
    )
    cleaned = clean_players(curated, tour="atp")
    assert tuple(cleaned.columns) == PLAYERS_COLUMNS
    assert cleaned.loc[0, "atp_id"] == "O207"
    assert cleaned.loc[0, "country_history"] == "ALG (2002-2013), MAR (2014-2022)"
    assert pd.isna(cleaned.loc[1, "atp_id"])
    assert pd.isna(cleaned.loc[2, "atp_id"])

    dup_atp = pd.DataFrame(
        [
            {
                "player_id": 100001,
                "atp_id": "S0AG",
                "name_first": "A",
                "name_last": "B",
                "hand": "R",
                "dob": None,
                "ioc": "ITA",
                "country_history": "ITA",
                "height": 191,
                "wikidata_id": None,
            },
            {
                "player_id": 100002,
                "atp_id": "S0AG",
                "name_first": "C",
                "name_last": "D",
                "hand": "R",
                "dob": None,
                "ioc": "ITA",
                "country_history": "ITA",
                "height": 191,
                "wikidata_id": None,
            },
        ]
    )
    with pytest.raises(ValueError, match="Duplicate atp_id"):
        clean_players(dup_atp)


def test_extract_tournaments_derives_season_from_tourney_id() -> None:
    raw = pd.DataFrame(
        [
            _make_raw_match_row(
                tourney_id="2025-9900",
                tourney_name="  United   Cup ",
                tourney_date=20241227,
                match_num=400,
            ),
            _make_raw_match_row(
                tourney_id="2025-9900",
                tourney_name="United Cup",
                tourney_date=20241227,
                match_num=399,
            ),
            _make_raw_match_row(
                tourney_id="2005-9999",
                tourney_name="Davis Cup Tie",
                surface=None,
                draw_size=0,
                tourney_level="D",
                tourney_date=20050304,
                match_num=1,
            ),
        ]
    )

    tournaments = extract_tournaments(raw, tour="atp")

    assert tuple(tournaments.columns) == TOURNAMENTS_COLUMNS
    assert len(tournaments) == 2

    # Sorted chronologically by tourney_date: 2005 first, then 2025 United Cup.
    assert tournaments.loc[0, "tourney_id"] == "2005-9999"
    assert tournaments.loc[0, "season"] == 2005
    assert pd.isna(tournaments.loc[0, "surface"])
    assert pd.isna(tournaments.loc[0, "draw_size"])

    assert tournaments.loc[1, "tourney_id"] == "2025-9900"
    assert tournaments.loc[1, "tourney_name"] == "United Cup"
    assert tournaments.loc[1, "season"] == 2025
    assert tournaments.loc[1, "tourney_date"] == date(2024, 12, 27)


def test_extract_tournaments_rejects_inconsistent_metadata() -> None:
    raw = pd.DataFrame(
        [
            _make_raw_match_row(tourney_id="2025-580", surface="Hard", match_num=1),
            _make_raw_match_row(tourney_id="2025-580", surface="Clay", match_num=2),
        ]
    )
    with pytest.raises(ValueError, match="Inconsistent tournament metadata"):
        extract_tournaments(raw)


def test_extract_tournaments_normalizes_and_validates_indoor() -> None:
    raw = pd.DataFrame(
        [
            _make_raw_match_row(tourney_id="2025-429", indoor=" i ", match_num=1),
            _make_raw_match_row(tourney_id="2025-429", indoor="I", match_num=2),
            _make_raw_match_row(tourney_id="2025-580", indoor="o", match_num=1),
            _make_raw_match_row(tourney_id="2025-D001", indoor="?", match_num=1),
        ]
    )
    tournaments = extract_tournaments(raw, tour="atp").set_index("tourney_id")
    assert tournaments.loc["2025-429", "indoor"] == "I"
    assert tournaments.loc["2025-580", "indoor"] == "O"
    assert pd.isna(tournaments.loc["2025-D001", "indoor"])

    mixed = pd.DataFrame(
        [
            _make_raw_match_row(tourney_id="2025-429", indoor="I", match_num=1),
            _make_raw_match_row(tourney_id="2025-429", indoor="O", match_num=2),
        ]
    )
    with pytest.raises(ValueError, match="Inconsistent tournament metadata"):
        extract_tournaments(mixed)


def test_classify_completion_status_all_variants() -> None:
    scores = pd.Series(
        [
            "6-4 6-3",
            "6-7(4) 6-5 RET",
            "W/O",
            "Walkover",
            "6-2 1-0 DEF",
            "Def",
            "Default",
            "ABD",
            "Played and abandoned",
            "Played and unfinished",
            None,
        ]
    )
    result = classify_completion_status(scores).tolist()
    assert result == [
        "completed",
        "retired",
        "walkover",
        "walkover",
        "default",
        "default",
        "default",
        "abandoned",
        "abandoned",
        "abandoned",
        "completed",
    ]


def test_clean_matches_nulls_zero_minutes_and_walkover_stats() -> None:
    zero_stats = {
        raw_col: 0
        for raw_col in (
            "w_ace", "w_df", "w_svpt", "w_1stIn", "w_1stWon",
            "w_2ndWon", "w_SvGms", "w_bpSaved", "w_bpFaced",
            "l_ace", "l_df", "l_svpt", "l_1stIn", "l_1stWon",
            "l_2ndWon", "l_SvGms", "l_bpSaved", "l_bpFaced",
        )
    }
    raw = pd.DataFrame(
        [
            # 1. Normal match
            _make_raw_match_row(match_num=1, minutes=138),
            # 2. Walkover stored with 0 stats and 0 minutes
            _make_raw_match_row(match_num=2, score="W/O", minutes=0, **zero_stats),
            # 3. Non-walkover with both w_svpt == 0 and l_svpt == 0
            _make_raw_match_row(match_num=3, score="6-4 6-4", minutes=0, **zero_stats),
            # 4. Early retirement where only loser never served (l_svpt == 0, w_svpt == 4)
            _make_raw_match_row(
                match_num=4,
                score="1-0 RET",
                minutes=5,
                w_ace=1, w_df=0, w_svpt=4, w_1stIn=3, w_1stWon=3,
                w_2ndWon=1, w_SvGms=1, w_bpSaved=0, w_bpFaced=0,
                l_ace=0, l_df=0, l_svpt=0, l_1stIn=0, l_1stWon=0,
                l_2ndWon=0, l_SvGms=0, l_bpSaved=0, l_bpFaced=0,
            ),
        ]
    )

    cleaned = clean_matches(raw, tour="atp")

    assert tuple(cleaned.columns) == MATCHES_COLUMNS
    assert cleaned.loc[0, "match_uid"] == "atp:2025-9900:1"
    assert cleaned.loc[0, "minutes"] == 138
    assert cleaned.loc[0, "w_1st_in"] == 62
    assert bool(cleaned.loc[0, "has_stat_anomaly"]) is False

    # Walkover & double-zero svpt rows must have NULL minutes and NULL stats
    for idx in (1, 2):
        assert pd.isna(cleaned.loc[idx, "minutes"])
        for stat_col in STAT_COLUMNS:
            assert pd.isna(cleaned.loc[idx, stat_col])

    # Early retirement with w_svpt=4, l_svpt=0 keeps valid stats
    assert cleaned.loc[3, "completion_status"] == "retired"
    assert cleaned.loc[3, "w_svpt"] == 4
    assert cleaned.loc[3, "l_svpt"] == 0


def test_clean_matches_flags_stat_anomaly_without_dropping() -> None:
    raw = pd.DataFrame(
        [
            _make_raw_match_row(match_num=1),
            # Upstream quirk: 2ndWon (25) + df (10) = 35 > svpt (96) - 1stIn (62) = 34
            _make_raw_match_row(match_num=2, w_df=10, w_2ndWon=25),
        ]
    )

    cleaned = clean_matches(raw)

    assert len(cleaned) == 2
    assert cleaned["has_stat_anomaly"].tolist() == [False, True]


def test_clean_matches_rejects_self_match_and_duplicate_uid() -> None:
    self_match = pd.DataFrame([_make_raw_match_row(winner_id=100, loser_id=100)])
    with pytest.raises(ValueError, match="winner_id == loser_id"):
        clean_matches(self_match)

    dup_uid = pd.DataFrame(
        [
            _make_raw_match_row(match_num=10),
            _make_raw_match_row(match_num=10),
        ]
    )
    with pytest.raises(ValueError, match="Duplicate match_uid"):
        clean_matches(dup_uid)


def test_clean_functions_handle_empty_dataframes() -> None:
    empty_players = pd.DataFrame(
        columns=["player_id", "name_first", "name_last", "hand", "dob", "ioc", "height", "wikidata_id"]
    )
    assert tuple(clean_players(empty_players).columns) == PLAYERS_COLUMNS
    assert clean_players(empty_players).empty

    empty_matches = pd.DataFrame(columns=list(_make_raw_match_row().keys()))
    assert tuple(extract_tournaments(empty_matches).columns) == TOURNAMENTS_COLUMNS
    assert extract_tournaments(empty_matches).empty
    assert tuple(clean_matches(empty_matches).columns) == MATCHES_COLUMNS
    assert clean_matches(empty_matches).empty


@pytest.mark.skipif(
    not (RAW_ATP_DIR / "atp_players.csv").exists()
    or not list(RAW_ATP_DIR.glob("atp_matches_*.csv")),
    reason="Local raw ATP CSV files not present in data/raw/atp/",
)
def test_clean_full_local_atp_dataset() -> None:
    players_raw = pd.read_csv(
        RAW_ATP_DIR / "atp_players.csv",
        dtype={"dob": "string"},
        low_memory=False,
    )
    match_files = sorted(RAW_ATP_DIR.glob("atp_matches_*.csv"))
    matches_raw = pd.concat(
        [pd.read_csv(path, low_memory=False) for path in match_files],
        ignore_index=True,
    )

    players = clean_players(players_raw, tour="atp")
    tournaments = extract_tournaments(matches_raw, tour="atp")
    matches = clean_matches(matches_raw, tour="atp")

    assert len(players) == len(players_raw)
    assert players["height_cm"].dropna().between(140, 230).all()
    assert players["birth_year"].notna().sum() > players["birth_date"].notna().sum()

    assert len(tournaments) == matches["tourney_id"].nunique()
    assert tournaments["season"].notna().all()

    assert len(matches) == len(matches_raw)
    assert (matches["minutes"] == 0).sum() == 0
    walkovers = matches["completion_status"] == "walkover"
    assert matches.loc[walkovers, "w_svpt"].isna().all()
    assert matches.loc[walkovers, "l_svpt"].isna().all()
    assert set(matches["completion_status"].unique()) == {
        "completed",
        "retired",
        "walkover",
        "default",
        "abandoned",
    }
    assert 0 < int(matches["has_stat_anomaly"].sum()) < 50


@pytest.mark.skipif(
    not (CURATED_ATP_DIR / "atp_players.csv").exists()
    or not list(CURATED_ATP_DIR.glob("atp_matches_*.csv")),
    reason="Local curated ATP CSV files not present in data/curated/atp/",
)
def test_clean_curated_players_and_tournaments_local() -> None:
    players_raw = pd.read_csv(
        CURATED_ATP_DIR / "atp_players.csv",
        dtype={"dob": "string", "atp_id": "string", "country_history": "string"},
        low_memory=False,
    )
    players = clean_players(players_raw, tour="atp")
    assert len(players) == len(players_raw)
    assert int(players["atp_id"].notna().sum()) >= 2800
    assert int(players["country_history"].str.contains(",", na=False).sum()) >= 20

    match_files = sorted(CURATED_ATP_DIR.glob("atp_matches_*.csv"))
    matches_raw = pd.concat(
        [pd.read_csv(path, low_memory=False) for path in match_files],
        ignore_index=True,
    )
    tournaments = extract_tournaments(matches_raw, tour="atp")
    assert tournaments["indoor"].dropna().isin(["I", "O"]).all()
    assert int(tournaments["indoor"].notna().sum()) > 1500
