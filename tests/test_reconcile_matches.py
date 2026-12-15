"""Unit tests for `tennis_analytics.reconcile_matches`."""

from __future__ import annotations

import pandas as pd

from tennis_analytics.reconcile_matches import (
    CURATED_MATCH_COLUMNS,
    MATCH_CONFLICT_COLUMNS,
    curate_tml_matches_2026_plus,
    expected_svgms_from_score,
    is_age_within_1dec_tolerance,
    is_serve_side_valid,
    normalize_curated_tourney_id,
    reconcile_matches_2000_2025,
)
from tennis_analytics.reconcile_players import reconcile_players
from tennis_analytics.tml import RAW_PLAYER_COLUMNS, SACKMANN_MATCH_COLUMNS


def _make_players_df(rows: list[dict[str, object]]) -> pd.DataFrame:
    normalized = []
    for row in rows:
        item: dict[str, object] = {col: pd.NA for col in RAW_PLAYER_COLUMNS}
        item.update(row)
        normalized.append(item)
    df = pd.DataFrame(normalized, columns=RAW_PLAYER_COLUMNS)
    df["dob"] = df["dob"].astype("string")
    return df


def _make_tml_row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tourney_id": "2025-580",
        "tourney_name": "Australian Open",
        "surface": "Hard",
        "draw_size": 128,
        "tourney_level": "G",
        "indoor": "O",
        "tourney_date": 20250112,
        "match_num": 1,
        "winner_id": "S0AG",
        "winner_seed": 1,
        "winner_entry": None,
        "winner_name": "Jannik Sinner",
        "winner_hand": "R",
        "winner_ht": 191,
        "winner_ioc": "ITA",
        "winner_age": 23.412,
        "winner_rank": 1,
        "winner_rank_points": 11830,
        "loser_id": "A0E2",
        "loser_seed": 3,
        "loser_entry": None,
        "loser_name": "Carlos Alcaraz",
        "loser_hand": "R",
        "loser_ht": 183,
        "loser_ioc": "ESP",
        "loser_age": 21.694,
        "loser_rank": 3,
        "loser_rank_points": 7010,
        "score": "6-4 6-3 6-4",
        "best_of": 5,
        "round": "F",
        "minutes": 132,
        "w_ace": 10,
        "w_df": 2,
        "w_svpt": 85,
        "w_1stIn": 55,
        "w_1stWon": 44,
        "w_2ndWon": 18,
        "w_SvGms": 15,
        "w_bpSaved": 3,
        "w_bpFaced": 4,
        "l_ace": 8,
        "l_df": 3,
        "l_svpt": 90,
        "l_1stIn": 58,
        "l_1stWon": 40,
        "l_2ndWon": 16,
        "l_SvGms": 14,
        "l_bpSaved": 5,
        "l_bpFaced": 9,
    }
    base.update(overrides)
    return base


def _make_sackmann_row(**overrides: object) -> dict[str, object]:
    base = {k: v for k, v in _make_tml_row().items() if k in SACKMANN_MATCH_COLUMNS}
    base["winner_id"] = 206173
    base["loser_id"] = 207989
    base["winner_age"] = 23.4
    base["loser_age"] = 21.7
    base.update(overrides)
    return base


def _base_players() -> pd.DataFrame:
    return _make_players_df(
        [
            {"player_id": 206173, "name_first": "Jannik", "name_last": "Sinner", "hand": "R", "dob": "20010816", "ioc": "ITA", "height": 191},
            {"player_id": 207989, "name_first": "Carlos", "name_last": "Alcaraz", "hand": "R", "dob": "20030505", "ioc": "ESP", "height": 183},
            {"player_id": 105526, "name_first": "Jan Lennard", "name_last": "Struff", "hand": "R", "dob": "19900425", "ioc": "GER", "height": 193},
            {"player_id": 144869, "name_first": "Corentin", "name_last": "Moutet", "hand": "L", "dob": "19990419", "ioc": "FRA", "height": 175},
            {"player_id": 111805, "name_first": "Seong Chan", "name_last": "Hong", "hand": "R", "dob": "19970630", "ioc": "KOR", "height": 175},
            {"player_id": 126555, "name_first": "Tung-Lin", "name_last": "Wu", "hand": "R", "dob": "19980512", "ioc": "TPE", "height": 188},
            {"player_id": 207182, "name_first": "Emilio", "name_last": "Nava", "hand": "R", "dob": "20011202", "ioc": "USA", "height": 185},
            {"player_id": 124013, "name_first": "Eduardo", "name_last": "Nava", "hand": "R", "dob": "19970301", "ioc": "USA", "height": 183},
            {"player_id": 212021, "name_first": "Martin", "name_last": "Landaluce", "hand": "R", "dob": "20060108", "ioc": "ESP", "height": 191},
            {"player_id": 211776, "name_first": "Martin", "name_last": "Landaluce", "hand": "R", "dob": "20060108", "ioc": "ESP", "height": 191},
            {"player_id": 214001, "name_first": "Gabriel", "name_last": "Ghetu", "hand": "R", "dob": "20070101", "ioc": "ROU", "height": 185},
            {"player_id": 214002, "name_first": "Cesar", "name_last": "Cruz", "hand": "R", "dob": "20060101", "ioc": "ESA", "height": 180},
            {"player_id": 214003, "name_first": "Juan Carlos", "name_last": "Fuentes Vasquez", "hand": "R", "dob": "20050101", "ioc": "ESA", "height": 180},
        ]
    )


def test_math_helpers_svgms_serve_invariants_age_tolerance_and_dc_split() -> None:
    # Score -> expected service games (tiebreaks = 12, super-tiebreak = 0, incomplete = None)
    assert expected_svgms_from_score("6-4 6-3 6-4") == 29
    assert expected_svgms_from_score("7-6(4) 6-7(2) 7-5") == 36
    assert expected_svgms_from_score("6-4 4-6 [10-8]") == 20
    assert expected_svgms_from_score("6-4 2-1 RET") is None
    assert expected_svgms_from_score("W/O") is None

    # Exact [floor_1dec(tml), ceil_1dec(tml)] age tolerance rule
    assert is_age_within_1dec_tolerance(22.5, 22.568) is True
    assert is_age_within_1dec_tolerance(22.6, 22.568) is True
    assert is_age_within_1dec_tolerance(22.7, 22.568) is False
    assert is_age_within_1dec_tolerance(22.4, 22.568) is False
    assert is_age_within_1dec_tolerance(22.5, 22.500) is True
    assert is_age_within_1dec_tolerance(22.6, 22.500) is False

    # Serve math invariants
    good = {
        "w_ace": 5, "w_df": 2, "w_svpt": 60, "w_1stIn": 40,
        "w_1stWon": 32, "w_2ndWon": 12, "w_bpSaved": 2, "w_bpFaced": 3,
    }
    assert is_serve_side_valid(good, "w", is_walkover=False) is True
    bad_2nd = {**good, "w_2ndWon": 19, "w_df": 2}  # 19 + 2 = 21 > 60 - 40 = 20
    assert is_serve_side_valid(bad_2nd, "w", is_walkover=False) is False
    bad_zero = {**good, "w_svpt": 0, "w_1stIn": 0, "w_1stWon": 0, "w_2ndWon": 0, "w_ace": 0, "w_df": 0}
    assert is_serve_side_valid(bad_zero, "w", is_walkover=False) is False

    # Tourney ID normalization
    assert normalize_curated_tourney_id("2025-M-DC-2025-WG2-M-GER-ITA-03") == (
        "2025-M-DC-2025-WG2-M-GER-ITA-01",
        True,
    )
    assert normalize_curated_tourney_id("2005-0301") == ("2005-301", False)
    assert normalize_curated_tourney_id("2025-580") == ("2025-580", False)


def test_reconcile_2000_2025_column_rules_svgms_proof_and_conflict_tiers() -> None:
    players_df = _base_players()

    # Match 1: TML wrote w_SvGms=0, l_SvGms=0 (like 2017 RG) + Sackmann has real 15, 14 (=29);
    #          Sackmann has bad 2ndWon+df math on loser -> TML loser stats kept;
    #          Sackmann has Alt entry (lowercased) -> uppercased ALT;
    #          Sackmann age 23.4 within [23.4, 23.5] of TML 23.412 -> no age conflict;
    #          Sackmann loser_age 22.9 vs TML 21.694 -> Tier-1 age conflict (>=0.5 yrs);
    #          Surface disagrees (Clay vs Hard) -> Sackmann primary + Tier-1 conflict;
    #          Rank disagrees (1 vs 2) -> TML primary + Tier-2 conflict.
    tml_1 = _make_tml_row(
        tourney_id="2017-520",
        tourney_name="Us Open",  # should normalize to "US Open"
        surface="Hard",
        tourney_level="G",
        indoor="O",
        tourney_date=20170529,
        match_num=1,
        winner_entry=None,
        loser_entry="Alt",
        winner_age=23.412,
        loser_age=21.694,
        winner_rank=1,
        w_SvGms=0,
        l_SvGms=0,
        minutes=140,
    )
    sack_1 = _make_sackmann_row(
        tourney_id="2017-520",
        tourney_name="US Open",
        surface="Clay",
        tourney_level="G",
        tourney_date=20170529,
        match_num=101,
        winner_entry=None,
        loser_entry="ALT",
        winner_age=23.4,
        loser_age=22.9,  # >0.5 yr off from 21.694 -> Tier 1
        winner_rank=2,  # diff -> Tier 2
        best_of=3,  # Sackmann GS best_of=3 bug -> TML 5 wins + Tier 1 log
        w_SvGms=15,
        l_SvGms=14,
        l_2ndWon=35,  # 35 + 3 = 38 > 90 - 58 = 32 -> invalid serve math!
        minutes=0,  # invalid <= 0 -> TML 140 kept, zero conflict!
    )

    # Match 2: TML missing serve stats completely -> valid Sackmann box score backfilled!
    #          Also TML has exact SvGms (10+10=20) while Sackmann has wrong (4+5=9) -> TML proven!
    tml_2 = _make_tml_row(
        tourney_id="2005-339",
        tourney_name="Brisbane",
        surface=None,  # backfilled from Sackmann "Hard"
        tourney_level="250",
        indoor="O",
        tourney_date=20050103,
        match_num=2,
        score="6-4 6-4",
        best_of=3,
        round="SF",
        w_ace=None, w_df=None, w_svpt=None, w_1stIn=None, w_1stWon=None, w_2ndWon=None, w_bpSaved=None, w_bpFaced=None,
        l_ace=None, l_df=None, l_svpt=None, l_1stIn=None, l_1stWon=None, l_2ndWon=None, l_bpSaved=None, l_bpFaced=None,
        w_SvGms=10,
        l_SvGms=10,
    )
    sack_2 = _make_sackmann_row(
        tourney_id="2005-0339",
        tourney_name="Brisbane",
        surface="Hard",
        tourney_level="A",
        tourney_date=20050103,
        match_num=20,
        score="6-4 6-4",
        best_of=3,
        round="SF",
        w_SvGms=4,
        l_SvGms=5,
    )

    # Match 3: TML-only match (e.g. 2016 DC extra) + Match 4: Sackmann-only match (2005 DC).
    tml_3 = _make_tml_row(
        tourney_id="2016-M-DC-2016-G1-M-NED-SWE-01",
        tourney_name="Davis Cup G1 R2: NED vs SWE",
        surface="Clay",
        tourney_level="D",
        indoor=None,
        tourney_date=20160715,
        match_num=1,
        round=None,  # DC missing round -> filled as 'RR'
        score="6-2 6-3",
        best_of=3,
    )
    sack_4 = _make_sackmann_row(
        tourney_id="2005-D040",
        tourney_name="Davis Cup G2 PO: GHA vs GEO",
        surface="Hard",
        tourney_level="D",
        tourney_date=20050715,
        match_num=1,
        round="RR",
        score="6-4 6-3 6-1",
        best_of=5,
    )

    tml_df = pd.DataFrame([tml_1, tml_2, tml_3])
    sack_df = pd.DataFrame([sack_1, sack_2, sack_4])
    p_res = reconcile_players(players_df, tml_df, sackmann_matches_df=sack_df)
    res = reconcile_matches_2000_2025(sack_df, tml_df, p_res)

    assert list(res.matches.columns) == list(CURATED_MATCH_COLUMNS)
    assert list(res.conflicts_tier1.columns) == list(MATCH_CONFLICT_COLUMNS)
    assert list(res.conflicts_tier2.columns) == list(MATCH_CONFLICT_COLUMNS)
    assert res.summary.total_curated_matches == 4
    assert res.summary.aligned_pass1 == 2
    assert res.summary.tml_only_matches == 1
    assert res.summary.sackmann_only_matches == 1
    assert res.summary.svgms_score_verified_sackmann == 1
    assert res.summary.svgms_score_verified_tml == 1

    by_tid = res.matches.set_index("tourney_id")

    # Match 1 verifications
    m1 = by_tid.loc["2017-520"]
    assert m1["tourney_name"] == "US Open"
    assert m1["surface"] == "Clay"
    assert int(m1["best_of"]) == 5
    assert m1["loser_entry"] == "ALT"
    assert int(m1["w_SvGms"]) == 15 and int(m1["l_SvGms"]) == 14
    assert int(m1["l_2ndWon"]) == 16  # TML valid stats kept over Sackmann's math-invalid 35
    assert int(m1["minutes"]) == 140
    assert float(m1["winner_age"]) == 23.4
    assert int(m1["winner_rank"]) == 1

    # Match 2 verifications
    m2 = by_tid.loc["2005-339"]
    assert m2["surface"] == "Hard"  # backfilled from Sackmann
    assert m2["tourney_level"] == "250"  # TML level preserved
    assert int(m2["w_ace"]) == 10 and int(m2["l_ace"]) == 8  # Sackmann serve box backfilled
    assert int(m2["w_SvGms"]) == 10 and int(m2["l_SvGms"]) == 10  # TML proven vs score=20

    # Match 3 & Match 4 verifications
    assert by_tid.loc["2016-M-DC-2016-G1-M-NED-SWE-01", "round"] == "RR"
    assert by_tid.loc["2005-D040", "winner_id"] == "S0AG"
    assert pd.isna(by_tid.loc["2005-D040", "indoor"])

    # Conflict tier checks
    t1_cols = set(res.conflicts_tier1["column"].tolist())
    t2_cols = set(res.conflicts_tier2["column"].tolist())
    assert {"surface", "best_of", "loser_age"} <= t1_cols
    assert "winner_age" not in t1_cols and "winner_age" not in t2_cols  # within [floor, ceil]
    assert "winner_rank" in t2_cols


def test_confirmed_audit_patches_and_dc_split_collapse() -> None:
    players_df = _base_players()

    # 1. 2024 Paris Olympics inverted W/O (Sackmann Struff def Moutet -> swapped to Moutet def Struff)
    tml_oly = _make_tml_row(
        tourney_id="2024-96", tourney_name="Paris Olympics", tourney_level="O", surface="Clay",
        tourney_date=20240729, match_num=1, score="W/O", best_of=3, round="R32",
        winner_id="M021", winner_name="Corentin Moutet", winner_hand="L", winner_ht=175, winner_ioc="FRA", winner_age=25.2,
        loser_id="SL28", loser_name="Jan-Lennard Struff", loser_hand="R", loser_ht=193, loser_ioc="GER", loser_age=34.2,
    )
    sack_oly = _make_sackmann_row(
        tourney_id="2024-96", tourney_name="Paris Olympics", tourney_level="O", surface="Clay",
        tourney_date=20240729, match_num=1, score="W/O", best_of=3, round="R32",
        winner_id=105526, winner_name="Jan Lennard Struff", winner_hand="R", winner_ht=193, winner_ioc="GER", winner_age=34.2,
        loser_id=144869, loser_name="Corentin Moutet", loser_hand="L", loser_ht=175, loser_ioc="FRA", loser_age=25.2,
    )

    # 2. 2023 Roland Garros brother fix (Sackmann Eduardo Nava 124013 -> Emilio Nava 207182)
    tml_rg = _make_tml_row(
        tourney_id="2023-520", tourney_name="Roland Garros", tourney_level="G", surface="Clay",
        tourney_date=20230529, match_num=1, score="6-4 6-4 6-4", best_of=5, round="R128",
        winner_id="S0AG", winner_name="Jannik Sinner", winner_ioc="ITA", winner_age=21.7,
        loser_id="N0AM", loser_name="Emilio Nava", loser_ioc="USA", loser_age=21.5,
    )
    sack_rg = _make_sackmann_row(
        tourney_id="2023-520", tourney_name="Roland Garros", tourney_level="G", surface="Clay",
        tourney_date=20230529, match_num=1, score="6-4 6-4 6-4", best_of=5, round="R128",
        winner_id=206173, winner_name="Jannik Sinner", winner_ioc="ITA", winner_age=21.7,
        loser_id=124013, loser_name="Eduardo Nava", loser_ioc="USA", loser_age=26.2,
    )

    # 3. 2022 DC KOR Seong Chan Hong fix (TML W857 -> Seong Chan Hong) + include real H09F match so player map knows him
    tml_hong_ref = _make_tml_row(
        tourney_id="2023-339", tourney_name="Brisbane", tourney_level="250", surface="Hard",
        tourney_date=20230102, match_num=1, score="6-3 6-3", best_of=3, round="R32",
        winner_id="S0AG", winner_name="Jannik Sinner", winner_ioc="ITA", winner_age=21.4,
        loser_id="H09F", loser_name="Seong Chan Hong", loser_ioc="KOR", loser_age=25.5,
    )
    tml_dc_kor = _make_tml_row(
        tourney_id="2022-M-DC-2022-FIN-M-ESP-KOR-01", tourney_name="Davis Cup Finals RR: ESP vs KOR",
        tourney_level="D", surface="Hard", tourney_date=20220914, match_num=1, score="6-2 6-2", best_of=3, round="RR",
        winner_id="A0E2", winner_name="Carlos Alcaraz", winner_ioc="ESP", winner_age=19.3,
        loser_id="W857", loser_name="Tung-Lin Wu", loser_ioc="TPE", loser_age=24.3,
    )
    sack_dc_kor = _make_sackmann_row(
        tourney_id="2022-M-DC-2022-FIN-M-ESP-KOR-01", tourney_name="Davis Cup Finals RR: ESP vs KOR",
        tourney_level="D", surface="Hard", tourney_date=20220914, match_num=1, score="6-2 6-2", best_of=3, round="RR",
        winner_id=207989, winner_name="Carlos Alcaraz", winner_ioc="ESP", winner_age=19.3,
        loser_id=111805, loser_name="Seong Chan Hong", loser_ioc="KOR", loser_age=25.2,
    )

    # 4. 2025 DC ESA vs ROU: Sackmann duplicate match + ABD dead rubber; TML split IDs -01 and -02
    tml_dc_1 = _make_tml_row(
        tourney_id="2025-M-DC-2025-WG2-M-ESA-ROU-01", tourney_name="Davis Cup WG2 R1: ESA vs ROU",
        tourney_level="D", surface="Hard", tourney_date=20250913, match_num=1, score="6-1 2-6 6-2", best_of=3, round="RR",
        winner_id="G001", winner_name="Gabriel Ghetu", winner_ioc="ROU", winner_age=18.7,
        loser_id="C001", loser_name="Cesar Cruz", loser_ioc="ESA", loser_age=19.7,
    )
    tml_dc_2 = _make_tml_row(
        tourney_id="2025-M-DC-2025-WG2-M-ESA-ROU-02", tourney_name="Davis Cup WG2 R1: ESA vs ROU",
        tourney_level="D", surface="Hard", tourney_date=20250914, match_num=1, score="6-4 6-4", best_of=3, round="RR",
        winner_id="L0IL", winner_name="Martin Landaluce", winner_ioc="ESP", winner_age=19.7,
        loser_id="C001", loser_name="Cesar Cruz", loser_ioc="ESA", loser_age=19.7,
    )
    sack_dc_1a = _make_sackmann_row(
        tourney_id="2025-M-DC-2025-WG2-M-ESA-ROU-01", tourney_name="Davis Cup WG2 R1: ESA vs ROU",
        tourney_level="D", surface="Hard", tourney_date=20250913, match_num=2, score="6-1 2-6 6-2", best_of=3, round="RR",
        winner_id=214001, winner_name="Gabriel Ghetu", winner_ioc="ROU", winner_age=18.7,
        loser_id=214002, loser_name="Cesar Cruz", loser_ioc="ESA", loser_age=19.7,
    )
    sack_dc_1b_dup = {**sack_dc_1a, "match_num": 3}  # duplicate row in Sackmann!
    sack_dc_2_dupid = _make_sackmann_row(
        tourney_id="2025-M-DC-2025-WG2-M-ESA-ROU-01", tourney_name="Davis Cup WG2 R1: ESA vs ROU",
        tourney_level="D", surface="Hard", tourney_date=20250913, match_num=4, score="6-4 6-4", best_of=3, round="RR",
        winner_id=211776, winner_name="Martin Landaluce", winner_ioc="ESP", winner_age=19.7,  # duplicate Sackmann ID!
        loser_id=214002, loser_name="Cesar Cruz", loser_ioc="ESA", loser_age=19.7,
    )
    sack_dc_abd = _make_sackmann_row(
        tourney_id="2025-M-DC-2025-WG2-M-ESA-ROU-01", tourney_name="Davis Cup WG2 R1: ESA vs ROU",
        tourney_level="D", surface="Hard", tourney_date=20250913, match_num=5, score="6-4 3-0 ABD", best_of=3, round="RR",
        winner_id=214001, winner_name="Gabriel Ghetu", winner_ioc="ROU", winner_age=18.7,
        loser_id=214003, loser_name="Juan Carlos Fuentes Vasquez", loser_ioc="ESA", loser_age=20.7,
    )

    tml_df = pd.DataFrame([tml_oly, tml_rg, tml_hong_ref, tml_dc_kor, tml_dc_1, tml_dc_2])
    sack_df = pd.DataFrame([sack_oly, sack_rg, sack_dc_kor, sack_dc_1a, sack_dc_1b_dup, sack_dc_2_dupid, sack_dc_abd])

    p_res = reconcile_players(players_df, tml_df, sackmann_matches_df=sack_df)
    res = reconcile_matches_2000_2025(sack_df, tml_df, p_res)

    assert res.summary.sackmann_duplicates_dropped == 1
    assert res.summary.sackmann_excluded_rows == 1
    assert res.summary.aligned_reversed == 0  # Olympics swapped cleanly before alignment!
    assert res.summary.aligned_pass1 == 5
    assert res.summary.tml_only_matches == 1  # tml_hong_ref
    assert res.summary.sackmann_only_matches == 0
    assert res.summary.dc_split_ids_collapsed == 1

    # Check Olympics orientation, RG brother, DC KOR Hong, and collapsed DC WG2 unique match_nums + min date.
    oly_row = res.matches.loc[res.matches["tourney_id"] == "2024-96"].iloc[0]
    assert oly_row["winner_id"] == "M021" and oly_row["loser_id"] == "SL28"

    rg_row = res.matches.loc[res.matches["tourney_id"] == "2023-520"].iloc[0]
    assert rg_row["loser_id"] == "N0AM"

    kor_row = res.matches.loc[res.matches["tourney_id"] == "2022-M-DC-2022-FIN-M-ESP-KOR-01"].iloc[0]
    assert kor_row["loser_id"] == "H09F"

    dc_rows = res.matches.loc[res.matches["tourney_id"] == "2025-M-DC-2025-WG2-M-ESA-ROU-01"]
    assert len(dc_rows) == 2
    assert dc_rows["match_num"].tolist() == [1, 2]
    assert dc_rows["tourney_date"].unique().tolist() == ["20250913"]


def test_curate_2026_plus_indoor_propagation_svgms_zero_guard_and_id_aliases() -> None:
    players_df = _base_players()
    tml_2026 = pd.DataFrame(
        [
            # 2026-429 Stockholm: 1 row has indoor='I', 1 row missing indoor -> propagated to 'I'.
            # Also tests SvGms == 0 when svpt > 0 -> converted to NULL, never 0!
            _make_tml_row(
                tourney_id="2026-429", tourney_name="Stockholm", tourney_level="250",
                indoor="I", tourney_date=20261012, match_num=1, w_SvGms=0, l_SvGms=0,
            ),
            _make_tml_row(
                tourney_id="2026-429", tourney_name="Stockholm", tourney_level="250",
                indoor=None, tourney_date=20261014, match_num=2, winner_hand="U", minutes=0,
            ),
            # 2003-481 override test (explicit indoor='I' overrides 1-row 'O' typo).
            _make_tml_row(
                tourney_id="2003-481", tourney_name="Copenhagen", tourney_level="250",
                indoor="O", tourney_date=20030224, match_num=1,
            ),
        ]
    )

    p_res = reconcile_players(players_df, tml_2026)
    res = curate_tml_matches_2026_plus(tml_2026, p_res)

    assert list(res.matches.columns) == list(CURATED_MATCH_COLUMNS)
    assert res.summary.indoor_rows_propagated == 1
    stockholm = res.matches.loc[res.matches["tourney_id"] == "2026-429"]
    assert stockholm["indoor"].tolist() == ["I", "I"]
    assert stockholm["tourney_date"].unique().tolist() == ["20261012"]
    assert pd.isna(stockholm.iloc[0]["w_SvGms"])
    assert pd.isna(stockholm.iloc[0]["l_SvGms"])
    assert pd.isna(stockholm.iloc[1]["winner_hand"])
    assert pd.isna(stockholm.iloc[1]["minutes"])

    cph = res.matches.loc[res.matches["tourney_id"] == "2003-481"].iloc[0]
    assert cph["indoor"] == "I"


def test_commit4_overrides_round_aware_dedup_entry_aliases_age_and_scores() -> None:
    players_df = _make_players_df(
        [
            {"player_id": 206173, "name_first": "Jannik", "name_last": "Sinner", "hand": "R", "dob": "20010816", "ioc": "ITA", "height": 191},
            {"player_id": 207989, "name_first": "Carlos", "name_last": "Alcaraz", "hand": "R", "dob": "20030505", "ioc": "ESP", "height": 183},
            {"player_id": 101495, "name_first": "Miguel", "name_last": "Tobon", "hand": "R", "dob": "20060619", "ioc": "COL", "height": 180},
            {"player_id": 209226, "name_first": "Adolfo Daniel", "name_last": "Vallejo", "hand": "R", "dob": "20040428", "ioc": "PAR", "height": 180},
        ]
    )

    # 1. Same tournament, same winner/loser, same score, DIFFERENT rounds (RR + F) -> NOT dropped as duplicate!
    tml_rr = _make_tml_row(
        tourney_id="2024-605", tourney_name="ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20241110, match_num=1, round="RR", score="6-4 6-4", best_of=3,
        winner_entry="WC", loser_entry="LL",
    )
    tml_f = _make_tml_row(
        tourney_id="2024-605", tourney_name="ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20241110, match_num=2, round="F", score="6-4 6-4", best_of=3,
        winner_entry="SE", loser_entry=None,
    )
    sack_rr = _make_sackmann_row(
        tourney_id="2024-605", tourney_name="ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20241110, match_num=1, round="RR", score="6-4 6-4", best_of=3,
        winner_entry="W", loser_entry="L",  # 1-letter entry typos normalize cleanly to WC / LL!
    )
    sack_f = _make_sackmann_row(
        tourney_id="2024-605", tourney_name="ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20241110, match_num=2, round="F", score="6-4 6-4", best_of=3,
        winner_entry="S", loser_entry=None,  # 1-letter entry typo normalizes cleanly to SE!
    )

    # 2. Verified DOB recomputation (T133 Miguel Tobon Sr -> 19680622) + AGE_PREFER_TML_TOURNEYS (2007-8996)
    #    + cosmetic `0-0 RET` == `RET` + missing-RET incomplete score.
    tml_tobon = _make_tml_row(
        tourney_id="2001-D010", tourney_name="Davis Cup", tourney_level="D", surface="Clay",
        tourney_date=20010720, match_num=1, round="RR", score="6-4 RET", best_of=3,
        winner_id="T133", winner_name="Miguel Tobon", winner_ioc="COL", winner_age=33.08,
        loser_id="S0AG", loser_name="Jannik Sinner", loser_ioc="ITA", loser_age=20.0,
    )
    sack_tobon = _make_sackmann_row(
        tourney_id="2001-D010", tourney_name="Davis Cup", tourney_level="D", surface="Clay",
        tourney_date=20010720, match_num=1, round="RR", score="6-4 0-0 RET", best_of=3,
        winner_id=101495, winner_name="Miguel Tobon", winner_ioc="COL", winner_age=18.0,  # bogus Sackmann age
        loser_id=206173, loser_name="Jannik Sinner", loser_ioc="ITA", loser_age=20.0,
    )

    tml_vina = _make_tml_row(
        tourney_id="2007-8996", tourney_name="Vina del Mar", tourney_level="250", surface="Clay",
        tourney_date=20070129, match_num=1, round="R32", score="6-2 3-1 RET", best_of=3,
        winner_age=24.12, loser_age=22.44,
    )
    sack_vina = _make_sackmann_row(
        tourney_id="2007-8996", tourney_name="Vina del Mar", tourney_level="A", surface="Clay",
        tourney_date=20070129, match_num=1, round="R32", score="6-2 3-1", best_of=3,  # missing RET!
        winner_age=25.1, loser_age=23.5,  # Sackmann +1.0 yr Vina del Mar bug
    )

    # 3. 2025-7696 Next Gen date override + DC super-tiebreak [7-10] -> TML [10-7] + Fast4 false RET protection.
    tml_ng = _make_tml_row(
        tourney_id="2025-7696", tourney_name="Next Gen ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20251222, match_num=1, round="RR", score="4-3(2) 4-3(5) 4-2 RET", best_of=5,
        winner_id="V0DP", winner_name="Adolfo Daniel Vallejo", winner_ioc="PAR", winner_age=21.64,
        loser_id="A0E2", loser_name="Carlos Alcaraz", loser_ioc="ESP", loser_age=22.62,
    )
    sack_ng = _make_sackmann_row(
        tourney_id="2025-7696", tourney_name="Next Gen ATP Finals", tourney_level="F", surface="Hard",
        tourney_date=20251217, match_num=1, round="RR", score="4-3(2) 4-3(5) 4-2", best_of=5,
        winner_id=209226, winner_name="Adolfo Daniel Vallejo", winner_ioc="PAR", winner_age=20.6,  # V0DP wrong age
        loser_id=207989, loser_name="Carlos Alcaraz", loser_ioc="ESP", loser_age=22.6,
    )

    tml_dc_stb = _make_tml_row(
        tourney_id="2022-D099", tourney_name="Davis Cup", tourney_level="D", surface="Hard",
        tourney_date=20220916, match_num=1, round="RR", score="6-4 4-6 [10-7]", best_of=3,
    )
    sack_dc_stb = _make_sackmann_row(
        tourney_id="2022-D099", tourney_name="Davis Cup", tourney_level="D", surface="Hard",
        tourney_date=20220916, match_num=1, round="RR", score="6-4 4-6 [7-10]", best_of=3,
    )

    tml_df = pd.DataFrame([tml_rr, tml_f, tml_tobon, tml_vina, tml_ng, tml_dc_stb])
    sack_df = pd.DataFrame([sack_rr, sack_f, sack_tobon, sack_vina, sack_ng, sack_dc_stb])

    p_res = reconcile_players(players_df, tml_df, sackmann_matches_df=sack_df)
    res = reconcile_matches_2000_2025(sack_df, tml_df, p_res)

    assert res.summary.sackmann_duplicates_dropped == 0
    assert res.summary.total_curated_matches == 6

    finals = res.matches.loc[res.matches["tourney_id"] == "2024-605"].set_index("round")
    assert set(finals.index) == {"RR", "F"}
    assert finals.loc["RR", "winner_entry"] == "WC"
    assert finals.loc["RR", "loser_entry"] == "LL"
    assert finals.loc["F", "winner_entry"] == "SE"

    tobon_row = res.matches.loc[res.matches["tourney_id"] == "2001-D010"].iloc[0]
    assert float(tobon_row["winner_age"]) == 33.1  # recomputed from verified 19680622 DOB

    vina_row = res.matches.loc[res.matches["tourney_id"] == "2007-8996"].iloc[0]
    assert float(vina_row["winner_age"]) == 24.1  # TML preferred for 2007-8996
    assert float(vina_row["loser_age"]) == 22.4
    assert vina_row["score"] == "6-2 3-1 RET"  # TML missing-RET fixed!

    ng_row = res.matches.loc[res.matches["tourney_id"] == "2025-7696"].iloc[0]
    assert ng_row["tourney_date"] == "20251217"  # TOURNEY_DATE_OVERRIDES applied
    assert float(ng_row["winner_age"]) == 21.6  # AGE_PREFER_TML_PLAYERS (V0DP) applied
    assert ng_row["score"] == "4-3(2) 4-3(5) 4-2"  # Fast4 false RET NOT accepted!

    dc_row = res.matches.loc[res.matches["tourney_id"] == "2022-D099"].iloc[0]
    assert dc_row["score"] == "6-4 4-6 [10-7]"  # TML winner-first super-TB preferred!

    # Only the intentional Fast4 false-RET score disagreement should remain in Tier-1 conflicts.
    assert len(res.conflicts_tier1) == 1
    assert res.conflicts_tier1.iloc[0]["tourney_id"] == "2025-7696"
    assert res.conflicts_tier1.iloc[0]["column"] == "score"
