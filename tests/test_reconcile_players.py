"""Unit tests for `tennis_analytics.reconcile_overrides` and `reconcile_players`."""

from __future__ import annotations

import pandas as pd
import pytest

from tennis_analytics.reconcile_overrides import (
    IOC_CODE_ALIASES,
    PLAYER_ID_OVERRIDES,
    SACKMANN_DUPLICATE_ID_MAP,
    TML_ID_ALIASES,
    canonicalize_sackmann_id,
    normalize_ioc_code,
    normalize_tml_id,
)
from tennis_analytics.reconcile_players import (
    CURATED_PLAYER_COLUMNS,
    PLAYER_CONFLICT_COLUMNS,
    reconcile_players,
)
from tennis_analytics.tml import (
    RAW_PLAYER_COLUMNS,
    TML_SYNTHETIC_ID_BASE,
    TML_SYNTHETIC_ID_SPAN,
)


def _make_players_df(rows: list[dict[str, object]]) -> pd.DataFrame:
    normalized = []
    for row in rows:
        item: dict[str, object] = {col: pd.NA for col in RAW_PLAYER_COLUMNS}
        item.update(row)
        normalized.append(item)
    df = pd.DataFrame(normalized, columns=RAW_PLAYER_COLUMNS)
    df["dob"] = df["dob"].astype("string")
    return df


def _make_tml_match_row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tourney_date": 20250115,
        "winner_id": "A0E2",
        "winner_name": "Carlos Alcaraz",
        "winner_hand": "R",
        "winner_ht": 183,
        "winner_ioc": "ESP",
        "winner_age": 21.70,
        "loser_id": "S0AG",
        "loser_name": "Jannik Sinner",
        "loser_hand": "R",
        "loser_ht": 191,
        "loser_ioc": "ITA",
        "loser_age": 23.42,
    }
    base.update(overrides)
    return base


def test_override_tables_are_internally_consistent() -> None:
    # IOC aliases map uppercase 3-letter codes to distinct uppercase 3-letter codes without chains.
    assert IOC_CODE_ALIASES
    for src, dst in IOC_CODE_ALIASES.items():
        assert len(src) == 3 and src == src.upper()
        assert len(dst) == 3 and dst == dst.upper()
        assert src != dst
        assert dst not in IOC_CODE_ALIASES

    # TML ID aliases have no self-loops or chains, and PLAYER_ID_OVERRIDES uses canonical keys.
    for old_id, canon_id in TML_ID_ALIASES.items():
        assert old_id != canon_id
        assert canon_id not in TML_ID_ALIASES
        assert old_id not in PLAYER_ID_OVERRIDES

    # Sackmann duplicate map has no self-loops or chains, and no override points to a dropped duplicate.
    for dup_id, canon_id in SACKMANN_DUPLICATE_ID_MAP.items():
        assert dup_id != canon_id
        assert canon_id not in SACKMANN_DUPLICATE_ID_MAP
    assert set(PLAYER_ID_OVERRIDES.values()).isdisjoint(SACKMANN_DUPLICATE_ID_MAP.keys())

    # Helper functions work cleanly.
    assert normalize_ioc_code(" lib ") == "LBN"
    assert normalize_ioc_code("ESP") == "ESP"
    assert normalize_ioc_code(None) is None
    assert normalize_tml_id(" M0L0 ") == "A0G8"
    assert normalize_tml_id("A0E2") == "A0E2"
    assert canonicalize_sackmann_id(211776) == 212021
    assert canonicalize_sackmann_id(207989) == 207989


def test_duplicate_sackmann_collapse_is_lossless_and_unifies_tml_aliases() -> None:
    players_df = _make_players_df(
        [
            # Canonical Landaluce row missing height/wikidata; duplicate row has them.
            {
                "player_id": 212021,
                "name_first": "Martin",
                "name_last": "Landaluce",
                "hand": "R",
                "dob": "20060108",
                "ioc": "ESP",
                "height": pd.NA,
                "wikidata_id": pd.NA,
            },
            {
                "player_id": 211776,
                "name_first": "Martin",
                "name_last": "Landaluce",
                "hand": "U",
                "dob": pd.NA,
                "ioc": "ESP",
                "height": 191,
                "wikidata_id": "Q115000000",
            },
            # Amr Elsayed: TML used M0L0 in 2020-2025 and A0G8 in 2026 -> both unify to A0G8.
            {
                "player_id": 209871,
                "name_first": "Amr",
                "name_last": "Elsayed Abdou Ahmed Mohamed",
                "hand": "U",
                "dob": "20010510",
                "ioc": "EGY",
                "height": pd.NA,
                "wikidata_id": pd.NA,
            },
        ]
    )
    players_before = players_df.copy(deep=True)

    tml_df = pd.DataFrame(
        [
            _make_tml_match_row(
                tourney_date=20240501,
                winner_id="L0IL",
                winner_name="Martin Landaluce",
                winner_hand="R",
                winner_ht=pd.NA,  # backfilled from collapsed duplicate Sackmann row 211776
                winner_ioc="ESP",
                winner_age=18.31,
                loser_id="M0L0",
                loser_name="Amr Elsayed Abdou Ah Mohamed",
                loser_hand="R",
                loser_ht=182,
                loser_ioc="EGY",
                loser_age=22.97,
            ),
            _make_tml_match_row(
                tourney_date=20260201,
                winner_id="A0G8",
                winner_name="Amr Elsayed",
                winner_hand="R",
                winner_ht=182,
                winner_ioc="EGY",
                winner_age=24.73,
                loser_id="L0IL",
                loser_name="Martin Landaluce",
                loser_hand="R",
                loser_ht=pd.NA,
                loser_ioc="ESP",
                loser_age=20.06,
            ),
        ]
    )

    result = reconcile_players(players_df, tml_df)

    # Input DataFrame untouched.
    pd.testing.assert_frame_equal(players_df, players_before)

    assert list(result.players.columns) == list(CURATED_PLAYER_COLUMNS)
    assert list(result.conflicts.columns) == list(PLAYER_CONFLICT_COLUMNS)
    assert result.summary.sackmann_duplicates_collapsed == 1
    assert 211776 not in set(result.players["player_id"].tolist())
    assert len(result.players) == 2

    by_pid = result.players.set_index("player_id")
    # Landaluce preserved height & wikidata from collapsed duplicate 211776.
    assert by_pid.loc[212021, "atp_id"] == "L0IL"
    assert int(by_pid.loc[212021, "height"]) == 191
    assert by_pid.loc[212021, "wikidata_id"] == "Q115000000"

    # Amr Elsayed unified M0L0 + A0G8 to canonical A0G8, backfilled hand (over 'U') & height.
    assert by_pid.loc[209871, "atp_id"] == "A0G8"
    assert by_pid.loc[209871, "hand"] == "R"
    assert int(by_pid.loc[209871, "height"]) == 182
    assert result.tml_to_player_id == {"A0G8": 209871, "L0IL": 212021}
    assert result.conflicts.empty


def test_enrichment_rules_ioc_aliases_synthetic_debutants_and_conflict_logging() -> None:
    players_df = _make_players_df(
        [
            # Player with corrupt Sackmann height (50), valid hand 'R', legacy IOC 'LIB' (same as 'LBN').
            {
                "player_id": 108619,
                "name_first": "Jad",
                "name_last": "Ayoub",
                "hand": "R",
                "dob": "19820315",
                "ioc": "LIB",
                "height": 50,
                "wikidata_id": pd.NA,
            },
            # Player with real hand conflict (Sackmann L vs TML R), height diff (180 vs 191),
            # DOB discrepancy (>365 days), and nationality switch (RUS vs GEO).
            {
                "player_id": 104559,
                "name_first": "Teymuraz",
                "name_last": "Gabashvili",
                "hand": "L",
                "dob": "19850523",
                "ioc": "RUS",
                "height": 180,
                "wikidata_id": "Q312456",
            },
            # Inactive historical player absent from TML stays in curated table with NULL atp_id.
            {
                "player_id": 100001,
                "name_first": "Gardnar",
                "name_last": "Mulloy",
                "hand": "R",
                "dob": "19131122",
                "ioc": "USA",
                "height": 185,
                "wikidata_id": "Q54565",
            },
        ]
    )

    tml_df = pd.DataFrame(
        [
            _make_tml_match_row(
                tourney_date=20010501,
                winner_id="A495",  # override -> 108619, IOC LBN vs LIB alias -> no conflict!
                winner_name="Jao Ayoub",
                winner_hand="R",
                winner_ht=184,
                winner_ioc="LBN",
                winner_age=19.13,
                loser_id="G681",
                loser_name="Teymuraz Gabashvili",
                loser_hand="R",  # conflicts with Sackmann L
                loser_ht=191,  # conflicts with Sackmann 180 (diff 11 cm)
                loser_ioc="GEO",  # conflicts with Sackmann RUS
                loser_age=18.00,  # implies 1983 DOB vs 1985 -> >365d conflict
            ),
            _make_tml_match_row(
                tourney_date=20260310,
                winner_id="D0Q0",  # brand-new 2026 debutant -> synthetic ID
                winner_name="Rafalentino Ali Da Costa",
                winner_hand="R",
                winner_ht=179,
                winner_ioc="INA",
                winner_age=19.10,
                loser_id="A495",
                loser_name="Jao Ayoub",
                loser_hand="R",
                loser_ht=184,
                loser_ioc="LBN",
                loser_age=43.99,
            ),
        ]
    )

    result = reconcile_players(players_df, tml_df)
    by_pid = result.players.set_index("player_id")

    # A495: corrupt Sackmann height ignored, TML 184 used, LIB -> LBN alias produced zero conflicts.
    assert by_pid.loc[108619, "ioc"] == "LBN"
    assert by_pid.loc[108619, "country_history"] == "LBN"
    assert int(by_pid.loc[108619, "height"]) == 184

    # Inactive player preserved with NULL atp_id.
    assert pd.isna(by_pid.loc[100001, "atp_id"])
    assert by_pid.loc[100001, "country_history"] == "USA"

    # Synthetic 2026 debutant appended with deterministic 900M+ player_id and estimated DOB.
    synth_pid = result.tml_to_player_id["D0Q0"]
    assert TML_SYNTHETIC_ID_BASE <= synth_pid < TML_SYNTHETIC_ID_BASE + TML_SYNTHETIC_ID_SPAN
    assert by_pid.loc[synth_pid, "name_first"] == "Rafalentino"
    assert by_pid.loc[synth_pid, "name_last"] == "Ali Da Costa"
    assert by_pid.loc[synth_pid, "dob"] == "20070000"
    assert result.summary.synthetic_debutants == 1

    # Gabashvili: Sackmann primary for hand ('L'), TML primary for height (191) & ioc ('GEO'),
    # country_history records both without fabricated years, and all 4 conflicts are logged!
    assert by_pid.loc[104559, "hand"] == "L"
    assert int(by_pid.loc[104559, "height"]) == 191
    assert by_pid.loc[104559, "ioc"] == "GEO"
    assert by_pid.loc[104559, "country_history"] == "RUS, GEO"

    g681_attrs = set(result.conflicts.loc[result.conflicts["atp_id"] == "G681", "attribute"])
    assert g681_attrs == {"dob", "hand", "height", "ioc"}
    assert "A495" not in set(result.conflicts["atp_id"].tolist())


def test_chronological_country_history_and_profile_overrides_clear_conflicts() -> None:
    players_df = _make_players_df(
        [
            {
                "player_id": 104559,
                "name_first": "Teymuraz",
                "name_last": "Gabashvili",
                "hand": "L",
                "dob": "19850523",
                "ioc": "RUS",
                "height": 180,
                "wikidata_id": pd.NA,
            },
            {
                "player_id": 105000,
                "name_first": "Jan",
                "name_last": "Switcher",
                "hand": "R",
                "dob": "19900101",
                "ioc": "GER",
                "height": 185,
                "wikidata_id": pd.NA,
            },
        ]
    )

    sack_matches = pd.DataFrame(
        [
            {"tourney_date": 20100501, "winner_id": 105000, "winner_ioc": "GER", "loser_id": 104559, "loser_ioc": "RUS"},
            {"tourney_date": 20130501, "winner_id": 105000, "winner_ioc": "GER", "loser_id": 104559, "loser_ioc": "RUS"},
        ]
    )
    tml_matches = pd.DataFrame(
        [
            _make_tml_match_row(
                tourney_date=20140601,
                winner_id="S999",
                winner_name="Jan Switcher",
                winner_hand="R",
                winner_ht=185,
                winner_ioc="POL",
                winner_age=24.41,
                loser_id="G681",
                loser_name="Teymuraz Gabashvili",
                loser_hand="R",
                loser_ht=188,
                loser_ioc="GEO",
                loser_age=29.02,
            ),
            _make_tml_match_row(
                tourney_date=20160601,
                winner_id="S999",
                winner_name="Jan Switcher",
                winner_hand="R",
                winner_ht=185,
                winner_ioc="POL",
                winner_age=26.41,
                loser_id="G681",
                loser_name="Teymuraz Gabashvili",
                loser_hand="R",
                loser_ht=188,
                loser_ioc="GEO",
                loser_age=31.02,
            ),
        ]
    )

    result = reconcile_players(
        players_df,
        tml_matches,
        sackmann_matches_df=sack_matches,
        profile_overrides={"G681": {"hand": "R", "height": 188}},
        country_switch_history={"G681": "RUS (2000-2021), GEO (2022-2025)"},
    )
    by_pid = result.players.set_index("player_id")

    # Auto-detected chronological switch years from Sackmann (2010-2013 GER) + TML (2014-2016 POL).
    assert by_pid.loc[105000, "ioc"] == "POL"
    assert by_pid.loc[105000, "country_history"] == "GER (2010-2013), POL (2014-2016)"

    # Explicit overrides applied and removed G681 from unresolved conflicts.
    assert by_pid.loc[104559, "hand"] == "R"
    assert int(by_pid.loc[104559, "height"]) == 188
    assert by_pid.loc[104559, "country_history"] == "RUS (2000-2021), GEO (2022-2025)"
    assert "G681" not in set(result.conflicts["atp_id"].tolist())


def test_many_to_one_tml_collision_raises_clear_error() -> None:
    players_df = _make_players_df(
        [
            {
                "player_id": 102093,
                "name_first": "Martin",
                "name_last": "Damm",
                "hand": "L",
                "dob": "20030930",
                "ioc": "USA",
                "height": 203,
                "wikidata_id": pd.NA,
            },
        ]
    )
    tml_df = pd.DataFrame(
        [
            _make_tml_match_row(
                winner_id="X001",
                winner_name="Martin Damm",
                winner_ioc="USA",
                winner_age=21.3,
                loser_id="X002",
                loser_name="Martin Damm",
                loser_ioc="CZE",
                loser_age=52.4,
            )
        ]
    )

    with pytest.raises(ValueError, match="Many-to-one crosswalk collision"):
        reconcile_players(players_df, tml_df, id_overrides={})
