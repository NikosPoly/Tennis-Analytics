"""Unit tests for `tennis_analytics.tml`."""

from __future__ import annotations

import pandas as pd
import pytest

from tennis_analytics.cleaning import clean_matches, clean_players, extract_tournaments
from tennis_analytics.tml import (
    RAW_PLAYER_COLUMNS,
    SACKMANN_MATCH_COLUMNS,
    TML_SYNTHETIC_ID_BASE,
    TML_SYNTHETIC_ID_SPAN,
    adapt_tml_matches,
    build_tml_player_crosswalk,
    estimate_birth_year,
    normalize_compact_name,
    normalize_tml_matches,
    split_player_name,
    synthetic_player_id,
)


def _make_tml_row(**overrides: object) -> dict[str, object]:
    """Return a valid single-row TML match dict (50 columns including `indoor`)."""
    base: dict[str, object] = {
        "tourney_id": "2026-339",
        "tourney_name": "Brisbane",
        "surface": "Hard",
        "draw_size": 32,
        "tourney_level": "250",
        "indoor": "O",
        "tourney_date": 20260104,
        "match_num": 1,
        "winner_id": "A0E2",
        "winner_seed": 1,
        "winner_entry": None,
        "winner_name": "Carlos Alcaraz",
        "winner_hand": "R",
        "winner_ht": 183,
        "winner_ioc": "ESP",
        "winner_age": 22.67,
        "winner_rank": 1,
        "winner_rank_points": 9000,
        "loser_id": "AG37",
        "loser_seed": 2,
        "loser_entry": None,
        "loser_name": "Felix Auger-Aliassime",
        "loser_hand": "R",
        "loser_ht": 193,
        "loser_ioc": "CAN",
        "loser_age": 25.41,
        "loser_rank": 5,
        "loser_rank_points": 4190,
        "score": "6-4 6-4",
        "best_of": 3,
        "round": "F",
        "minutes": 95,
        "w_ace": 7,
        "w_df": 1,
        "w_svpt": 60,
        "w_1stIn": 40,
        "w_1stWon": 32,
        "w_2ndWon": 12,
        "w_SvGms": 10,
        "w_bpSaved": 2,
        "w_bpFaced": 3,
        "l_ace": 8,
        "l_df": 3,
        "l_svpt": 62,
        "l_1stIn": 38,
        "l_1stWon": 28,
        "l_2ndWon": 11,
        "l_SvGms": 10,
        "l_bpSaved": 3,
        "l_bpFaced": 6,
    }
    base.update(overrides)
    return base


def _make_players_df(rows: list[dict[str, object]]) -> pd.DataFrame:
    normalized_rows = []
    for row in rows:
        item: dict[str, object] = {col: pd.NA for col in RAW_PLAYER_COLUMNS}
        item.update(row)
        normalized_rows.append(item)
    df = pd.DataFrame(normalized_rows, columns=RAW_PLAYER_COLUMNS)
    df["dob"] = df["dob"].astype("string")
    return df


def test_name_birth_year_and_synthetic_id_helpers() -> None:
    assert normalize_compact_name("Christopher O'Connell") == "christopheroconnell"
    assert normalize_compact_name("Felix Auger-Aliassime") == "felixaugeraliassime"
    assert normalize_compact_name("José  García") == "josegarcia"

    assert split_player_name("Matiej Reiter") == ("Matiej", "Reiter")
    assert split_player_name("Rafalentino Ali Da Costa") == ("Rafalentino", "Ali Da Costa")
    assert split_player_name("Mononym") == (None, "Mononym")

    assert estimate_birth_year(20260104, 22.67) == 2003
    assert estimate_birth_year(20260525, None) is None
    assert estimate_birth_year("bad", 20.0) is None

    used = {100001, 206173}
    sid_1 = synthetic_player_id("800569381", used)
    sid_2 = synthetic_player_id("800569381", used)
    assert sid_1 == sid_2
    assert TML_SYNTHETIC_ID_BASE <= sid_1 < TML_SYNTHETIC_ID_BASE + TML_SYNTHETIC_ID_SPAN

    # Collision probing deterministically advances if target slot is already taken.
    sid_probe = synthetic_player_id("800569381", used | {sid_1})
    assert sid_probe != sid_1
    assert TML_SYNTHETIC_ID_BASE <= sid_probe < TML_SYNTHETIC_ID_BASE + TML_SYNTHETIC_ID_SPAN


def test_normalize_tml_matches_levels_dates_rounds_and_columns() -> None:
    raw = pd.DataFrame(
        [
            _make_tml_row(
                tourney_id="2026-339",
                tourney_level="250",
                tourney_date=20260104,
                match_num=1,
                round="SF",
            ),
            _make_tml_row(
                tourney_id="2026-339",
                tourney_level="250",
                tourney_date=20260106,
                match_num=2,
                round="F",
            ),
            _make_tml_row(
                tourney_id="2026-500",
                tourney_name="Rotterdam",
                tourney_level="500",
                tourney_date=20260209,
                match_num=1,
                round="R32",
            ),
            _make_tml_row(
                tourney_id="2026-M-DC-2026-QLS-M-ECU-AUS-01",
                tourney_name="Davis Cup QLS R1: ECU vs AUS",
                tourney_level="D",
                tourney_date=20260206,
                match_num=3,
                round=None,
            ),
            _make_tml_row(
                tourney_id="2026-520",
                tourney_name="Roland Garros",
                surface="Clay",
                tourney_level="G",
                tourney_date=20260525,
                match_num=1,
                round=None,
            ),
        ]
    )
    raw_before = raw.copy(deep=True)

    normalized, remapped, collapsed, dc_filled = normalize_tml_matches(raw)

    # Caller's DataFrame is untouched.
    pd.testing.assert_frame_equal(raw, raw_before)

    assert list(normalized.columns) == list(SACKMANN_MATCH_COLUMNS)
    assert "indoor" not in normalized.columns
    assert remapped == 3  # two 250 + one 500
    assert collapsed == 1  # 2026-339 had 20260104 and 20260106
    assert dc_filled == 1  # only Davis Cup missing round filled

    assert normalized["tourney_level"].tolist() == ["A", "A", "A", "D", "G"]
    assert normalized.loc[0, "tourney_date"] == "20260104"
    assert normalized.loc[1, "tourney_date"] == "20260104"
    assert normalized.loc[3, "round"] == "RR"
    assert pd.isna(normalized.loc[4, "round"])


def test_crosswalk_resolution_layers_disambiguation_and_subset_guards() -> None:
    players_df = _make_players_df(
        [
            # Compact name matches (hyphen, apostrophe, spacing)
            {"player_id": 200000, "name_first": "Felix", "name_last": "Auger Aliassime", "dob": "20000808", "ioc": "CAN"},
            {"player_id": 106331, "name_first": "Christopher", "name_last": "Oconnell", "dob": "19940603", "ioc": "AUS"},
            # Reversed Eastern name order (token_name)
            {"player_id": 209414, "name_first": "Bu", "name_last": "Yunchaokete", "dob": "20020119", "ioc": "CHN"},
            # Override target (spelling variant)
            {"player_id": 207686, "name_first": "Alexander", "name_last": "Shevchenko", "dob": "20001129", "ioc": "KAZ"},
            # Subset name + IOC + DOB match (multi-part Spanish surname)
            {"player_id": 210555, "name_first": "Daniel", "name_last": "Merida Aguilar", "dob": "20040926", "ioc": "ESP"},
            # False-positive guard: same surname subset but WRONG birth year / WRONG IOC
            {"player_id": 101111, "name_first": "Alex", "name_last": "Smith Junior", "dob": "19800101", "ioc": "USA"},
            # Duplicate Sackmann records for Jakub Mensik (only 210150 is active in matches)
            {"player_id": 216084, "name_first": "Jakub", "name_last": "Mensik", "dob": "20050901", "ioc": "CZE"},
            {"player_id": 210150, "name_first": "Jakub", "name_last": "Mensik", "dob": "20050901", "ioc": "CZE"},
            # Duplicate Sackmann records where DOB presence breaks the tie
            {"player_id": 213194, "name_first": "Jack", "name_last": "Kennedy", "dob": "20080604", "ioc": "USA"},
            {"player_id": 213605, "name_first": "Jack", "name_last": "Kennedy", "dob": pd.NA, "ioc": "USA"},
        ]
    )

    tml_df = pd.DataFrame(
        [
            _make_tml_row(
                match_num=1,
                winner_id="AG37", winner_name="Felix Auger-Aliassime", winner_ioc="CAN", winner_age=25.4,
                loser_id="O483", loser_name="Christopher O'Connell", loser_ioc="AUS", loser_age=31.6,
            ),
            _make_tml_row(
                match_num=2,
                winner_id="Y09V", winner_name="Yunchaokete Bu", winner_ioc="CHN", winner_age=24.0,
                loser_id="S0H2", loser_name="Aleksandr Shevchenko", loser_ioc="KAZ", loser_age=25.1,
            ),
            _make_tml_row(
                match_num=3,
                winner_id="M0N7", winner_name="Daniel Merida", winner_ioc="ESP", winner_age=21.3,
                loser_id="M0NI", loser_name="Jakub Mensik", loser_ioc="CZE", loser_age=20.3,
            ),
            _make_tml_row(
                match_num=4,
                winner_id="K0NP", winner_name="Jack Kennedy", winner_ioc="USA", winner_age=17.6,
                loser_id="NEW1", loser_name="Alex Smith", loser_ioc="USA", loser_age=19.0,  # too young for 1980 Alex Smith Junior
            ),
        ]
    )

    id_map, entries, synth_df = build_tml_player_crosswalk(
        tml_df,
        players_df,
        active_match_counts={210150: 85},
    )
    by_tml = {e.tml_id: e for e in entries}

    assert id_map["AG37"] == 200000 and by_tml["AG37"].method == "compact_name"
    assert id_map["O483"] == 106331 and by_tml["O483"].method == "compact_name"
    assert id_map["Y09V"] == 209414 and by_tml["Y09V"].method == "token_name"
    assert id_map["S0H2"] == 207686 and by_tml["S0H2"].method == "override"
    assert id_map["M0N7"] == 210555 and by_tml["M0N7"].method == "subset_name_ioc_dob"

    # Active historical match count resolves Jakub Mensik to 210150 (not 216084).
    assert id_map["M0NI"] == 210150 and by_tml["M0NI"].was_ambiguous is True
    # Matching DOB resolves Jack Kennedy to 213194 (not 213605).
    assert id_map["K0NP"] == 213194 and by_tml["K0NP"].was_ambiguous is True

    # Guard prevents 19-year-old Alex Smith from matching 1980 Alex Smith Junior.
    assert by_tml["NEW1"].method == "synthetic_debutant"
    assert TML_SYNTHETIC_ID_BASE <= id_map["NEW1"] < TML_SYNTHETIC_ID_BASE + TML_SYNTHETIC_ID_SPAN
    assert len(synth_df) == 1
    assert int(synth_df.loc[0, "player_id"]) == id_map["NEW1"]
    assert synth_df.loc[0, "name_first"] == "Alex"
    assert synth_df.loc[0, "name_last"] == "Smith"


def test_adapt_tml_matches_end_to_end_with_cleaning_pipeline() -> None:
    players_df = _make_players_df(
        [
            {"player_id": 207989, "name_first": "Carlos", "name_last": "Alcaraz", "hand": "R", "dob": "20030505", "ioc": "ESP", "height": 183},
        ]
    )
    tml_df = pd.DataFrame(
        [
            _make_tml_row(
                tourney_id="2026-339",
                tourney_level="250",
                tourney_date=20260104,
                match_num=1,
                winner_id="A0E2",
                winner_name="Carlos Alcaraz",
                winner_ioc="ESP",
                winner_age=22.67,
                loser_id="800569381",
                loser_name="Matiej Reiter",
                loser_ioc="LUX",
                loser_hand="R",
                loser_ht=185,
                loser_age=None,
            ),
            _make_tml_row(
                tourney_id="2026-339",
                tourney_level="250",
                tourney_date=20260105,
                match_num=2,
                winner_id="A0E2",
                winner_name="Carlos Alcaraz",
                winner_ioc="ESP",
                winner_age=22.67,
                loser_id="800569381",
                loser_name="Matiej Reiter",
                loser_ioc="LUX",
                loser_hand="R",
                loser_ht=185,
                loser_age=None,
                score="W/O",
            ),
        ]
    )

    result = adapt_tml_matches(tml_df, players_df, overrides={})
    combined_players_raw = pd.concat([players_df, result.synthetic_players], ignore_index=True)

    cleaned_players = clean_players(combined_players_raw, tour="atp")
    tournaments = extract_tournaments(result.matches, tour="atp")
    cleaned_matches = clean_matches(result.matches, tour="atp")

    assert len(tournaments) == 1
    assert tournaments.loc[0, "tourney_level"] == "A"
    assert int(tournaments.loc[0, "season"]) == 2026

    player_id_set = set(cleaned_players["player_id"].tolist())
    assert set(cleaned_matches["winner_id"].tolist()).issubset(player_id_set)
    assert set(cleaned_matches["loser_id"].tolist()).issubset(player_id_set)
    assert cleaned_matches.loc[1, "completion_status"] == "walkover"
    assert pd.isna(cleaned_matches.loc[1, "w_svpt"])


def test_invalid_override_raises_clear_error() -> None:
    players_df = _make_players_df(
        [
            {"player_id": 207989, "name_first": "Carlos", "name_last": "Alcaraz", "dob": "20030505", "ioc": "ESP"},
            {"player_id": 209071, "name_first": "Junhyun", "name_last": "Lee", "dob": "20000101", "ioc": "KOR"},
        ]
    )
    tml_df = pd.DataFrame(
        [_make_tml_row(winner_id="A0E2", loser_id="BAD1", loser_name="Someone", loser_ioc="EGY")]
    )

    with pytest.raises(ValueError, match="unknown Sackmann player_id"):
        build_tml_player_crosswalk(tml_df, players_df, overrides={"BAD1": 999999})

    with pytest.raises(ValueError, match="conflicts with Sackmann player_id"):
        build_tml_player_crosswalk(tml_df, players_df, overrides={"BAD1": 209071})
