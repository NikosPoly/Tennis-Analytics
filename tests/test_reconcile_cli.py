"""End-to-end CLI tests for `scripts/reconcile_data.py`."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pandas as pd

from tennis_analytics.reconcile_matches import CURATED_MATCH_COLUMNS, MATCH_CONFLICT_COLUMNS
from tennis_analytics.reconcile_players import CURATED_PLAYER_COLUMNS, PLAYER_CONFLICT_COLUMNS
from tennis_analytics.tml import RAW_PLAYER_COLUMNS, SACKMANN_MATCH_COLUMNS


def _load_cli_module() -> ModuleType:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "reconcile_data.py"
    spec = importlib.util.spec_from_file_location("reconcile_data_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_fixture_raw_dir(raw_dir: Path) -> None:
    atp_dir = raw_dir / "atp"
    tml_dir = raw_dir / "tml"
    atp_dir.mkdir(parents=True)
    tml_dir.mkdir(parents=True)

    players = pd.DataFrame(
        [
            {
                "player_id": 206173, "name_first": "Jannik", "name_last": "Sinner",
                "hand": "R", "dob": "20010816", "ioc": "ITA", "height": 191, "wikidata_id": "Q54812588",
            },
            {
                "player_id": 207989, "name_first": "Carlos", "name_last": "Alcaraz",
                "hand": "R", "dob": "20030505", "ioc": "ESP", "height": 183, "wikidata_id": "Q85518537",
            },
        ],
        columns=RAW_PLAYER_COLUMNS,
    )
    players.to_csv(atp_dir / "atp_players.csv", index=False)

    tml_2025_row = {
        "tourney_id": "2025-580", "tourney_name": "Australian Open", "surface": "Hard",
        "draw_size": 128, "tourney_level": "G", "indoor": "O", "tourney_date": 20250112,
        "match_num": 1, "winner_id": "S0AG", "winner_seed": 1, "winner_entry": "",
        "winner_name": "Jannik Sinner", "winner_hand": "R", "winner_ht": 191, "winner_ioc": "ITA",
        "winner_age": 23.412, "loser_id": "A0E2", "loser_seed": 3, "loser_entry": "",
        "loser_name": "Carlos Alcaraz", "loser_hand": "R", "loser_ht": 183, "loser_ioc": "ESP",
        "loser_age": 21.694, "score": "6-4 6-3 6-4", "best_of": 5, "round": "F", "minutes": 132,
        "w_ace": 10, "w_df": 2, "w_svpt": 85, "w_1stIn": 55, "w_1stWon": 44, "w_2ndWon": 18,
        "w_SvGms": 15, "w_bpSaved": 3, "w_bpFaced": 4,
        "l_ace": 8, "l_df": 3, "l_svpt": 90, "l_1stIn": 58, "l_1stWon": 40, "l_2ndWon": 16,
        "l_SvGms": 14, "l_bpSaved": 5, "l_bpFaced": 9,
        "winner_rank": 1, "winner_rank_points": 11830, "loser_rank": 3, "loser_rank_points": 7010,
    }
    pd.DataFrame([tml_2025_row], columns=CURATED_MATCH_COLUMNS).to_csv(tml_dir / "2025.csv", index=False)

    sack_2025_row = {k: v for k, v in tml_2025_row.items() if k in SACKMANN_MATCH_COLUMNS}
    sack_2025_row["winner_id"] = 206173
    sack_2025_row["loser_id"] = 207989
    sack_2025_row["winner_age"] = 23.4
    sack_2025_row["loser_age"] = 21.7
    sack_2025_row["surface"] = "Clay"  # intentional Tier-1 conflict
    pd.DataFrame([sack_2025_row], columns=SACKMANN_MATCH_COLUMNS).to_csv(
        atp_dir / "atp_matches_2025.csv", index=False
    )

    # 2026 live TML with a brand-new debutant
    tml_2026_row = {
        **tml_2025_row,
        "tourney_id": "2026-339",
        "tourney_name": "Brisbane",
        "tourney_level": "250",
        "tourney_date": 20260104,
        "loser_id": "D0Q0",
        "loser_name": "Rafalentino Ali Da Costa",
        "loser_ioc": "INA",
        "loser_age": 19.10,
    }
    pd.DataFrame([tml_2026_row], columns=CURATED_MATCH_COLUMNS).to_csv(tml_dir / "2026.csv", index=False)


def test_cli_dry_run_writes_nothing_and_full_run_is_idempotent(tmp_path: Path) -> None:
    cli = _load_cli_module()
    raw_dir = tmp_path / "raw"
    curated_dir = tmp_path / "curated" / "atp"
    _write_fixture_raw_dir(raw_dir)

    # 1. Dry run leaves curated_dir absent.
    rc = cli.main(
        [
            "--raw-dir", str(raw_dir),
            "--curated-dir", str(curated_dir),
            "--start-year", "2025",
            "--export-conflicts",
            "--dry-run",
        ]
    )
    assert rc == 0
    assert not curated_dir.exists()

    # 2. Full run creates curated players, per-season matches, and all 3 conflict CSVs.
    args = [
        "--raw-dir", str(raw_dir),
        "--curated-dir", str(curated_dir),
        "--start-year", "2025",
        "--export-conflicts",
    ]
    assert cli.main(args) == 0

    players_csv = curated_dir / "atp_players.csv"
    m2025_csv = curated_dir / "atp_matches_2025.csv"
    m2026_csv = curated_dir / "atp_matches_2026.csv"
    p_conf = curated_dir / "conflicts" / "player_conflicts.csv"
    t1_conf = curated_dir / "conflicts" / "match_conflicts_tier1.csv"
    t2_conf = curated_dir / "conflicts" / "match_conflicts_tier2.csv"

    for path in (players_csv, m2025_csv, m2026_csv, p_conf, t1_conf, t2_conf):
        assert path.is_file(), f"Expected output file missing: {path}"

    players_out = pd.read_csv(players_csv, dtype={"dob": "string"})
    assert list(players_out.columns) == list(CURATED_PLAYER_COLUMNS)
    assert len(players_out) == 3  # 2 Sackmann + 1 synthetic 2026 debutant

    m2025_out = pd.read_csv(m2025_csv)
    m2026_out = pd.read_csv(m2026_csv)
    assert list(m2025_out.columns) == list(CURATED_MATCH_COLUMNS)
    assert list(m2026_out.columns) == list(CURATED_MATCH_COLUMNS)
    assert len(m2025_out) == 1
    assert len(m2026_out) == 1

    t1_out = pd.read_csv(t1_conf)
    assert list(t1_out.columns) == list(MATCH_CONFLICT_COLUMNS)
    assert len(t1_out) == 1 and t1_out.loc[0, "column"] == "surface"

    p_conf_out = pd.read_csv(p_conf)
    assert list(p_conf_out.columns) == list(PLAYER_CONFLICT_COLUMNS)

    # 3. Re-running produces byte-identical outputs (idempotent).
    snap_before = {p.name: p.read_text(encoding="utf-8") for p in (players_csv, m2025_csv, m2026_csv, t1_conf)}
    assert cli.main(args) == 0
    snap_after = {p.name: p.read_text(encoding="utf-8") for p in (players_csv, m2025_csv, m2026_csv, t1_conf)}
    assert snap_before == snap_after
