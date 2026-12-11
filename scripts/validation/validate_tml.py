"""Validate TennisMyLife (TML) match CSVs and audit player ID cross-walking."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

import pandas as pd

from tennis_analytics.cleaning import clean_matches, clean_players, extract_tournaments
from tennis_analytics.tml import adapt_tml_matches


def compute_sackmann_match_counts(sackmann_dir: Path, tour: str = "atp") -> dict[int, int]:
    """Count historical Sackmann match appearances per `player_id` for tie-breaking."""
    counts: Counter[int] = Counter()
    if not sackmann_dir.is_dir():
        return {}
    for path in sorted(sackmann_dir.glob(f"{tour}_matches_*.csv")):
        df = pd.read_csv(path, usecols=["winner_id", "loser_id"], low_memory=False)
        for col in ("winner_id", "loser_id"):
            for pid in df[col].dropna().astype(int).tolist():
                counts[pid] += 1
    return dict(counts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate TML ATP match CSV(s), player ID cross-walk, and cleaning readiness."
    )
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        default=[Path("data/raw/tml/2026.csv")],
        help="TML match CSV file(s) to validate (default: data/raw/tml/2026.csv)",
    )
    parser.add_argument(
        "--players",
        type=Path,
        default=Path("data/raw/atp/atp_players.csv"),
        help="Path to Sackmann players CSV (default: data/raw/atp/atp_players.csv)",
    )
    parser.add_argument(
        "--sackmann-dir",
        type=Path,
        default=Path("data/raw/atp"),
        help="Directory with Sackmann match CSVs for active-player tie-breaking (default: data/raw/atp)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    tml_frames = [pd.read_csv(path, low_memory=False) for path in args.files]
    tml_raw = pd.concat(tml_frames, ignore_index=True)
    players_raw = pd.read_csv(args.players, dtype={"dob": "string"}, low_memory=False)
    active_counts = compute_sackmann_match_counts(args.sackmann_dir, tour="atp")

    print(
        f"Loaded {len(tml_raw):,} TML match rows from {len(args.files)} file(s) "
        f"and {len(players_raw):,} Sackmann players.\n"
    )

    result = adapt_tml_matches(
        tml_raw,
        players_raw,
        active_match_counts=active_counts,
    )

    print("=== 1. TML Normalization Summary ===")
    print(f"  Matches adapted          : {len(result.matches):,}")
    print(f"  tourney_level remapped   : {result.level_remapped_rows:,} (250/500 -> A)")
    print(f"  tourney_date collapsed   : {result.tourney_dates_collapsed:,} tournament(s) -> MIN(date)")
    print(f"  Davis Cup rounds filled  : {result.davis_cup_rounds_filled:,} (NULL -> RR)")

    print("\n=== 2. Player ID Cross-Walk Audit ===")
    method_counts = Counter(e.method for e in result.crosswalk)
    ambig_entries = [e for e in result.crosswalk if e.was_ambiguous]
    print(f"  Distinct TML players     : {len(result.crosswalk):,}")
    for method, cnt in sorted(method_counts.items()):
        print(f"    {method:<22}: {cnt:>4}")
    print(f"  Disambiguated duplicates : {len(ambig_entries)}")

    # Check for many-to-one TML -> Sackmann collisions.
    sack_to_tml: dict[int, list[str]] = {}
    for entry in result.crosswalk:
        sack_to_tml.setdefault(entry.sackmann_id, []).append(f"{entry.tml_id} ({entry.tml_name})")
    collisions = {sid: vals for sid, vals in sack_to_tml.items() if len(vals) > 1}
    print(f"  Many-to-one ID collisions: {len(collisions)}")
    for sid, vals in collisions.items():
        print(f"    COLLISION sackmann_id={sid}: {vals}")

    for label, subset in (
        ("Overrides", [e for e in result.crosswalk if e.method == "override"]),
        ("Token-order matches", [e for e in result.crosswalk if e.method == "token_name"]),
        ("Subset (IOC+DOB) matches", [e for e in result.crosswalk if e.method == "subset_name_ioc_dob"]),
        ("Disambiguated duplicates", ambig_entries),
        ("Synthetic debutants", [e for e in result.crosswalk if e.method == "synthetic_debutant"]),
    ):
        if subset:
            print(f"\n  {label} ({len(subset)}):")
            for e in subset:
                print(
                    f"    {e.tml_id:<10} | {e.tml_name:<30} ({e.ioc}) -> "
                    f"{e.sackmann_id} ({e.matched_name})"
                )

    print("\n=== 3. Cleaning & Schema Dry-Run Verification ===")
    combined_players_raw = (
        pd.concat([players_raw, result.synthetic_players], ignore_index=True)
        if not result.synthetic_players.empty
        else players_raw
    )
    cleaned_players = clean_players(combined_players_raw, tour="atp")
    tournaments = extract_tournaments(result.matches, tour="atp")
    cleaned_matches = clean_matches(result.matches, tour="atp")

    player_ids = set(cleaned_players["player_id"].tolist())
    missing_w = set(cleaned_matches["winner_id"].tolist()) - player_ids
    missing_l = set(cleaned_matches["loser_id"].tolist()) - player_ids
    anomalies = cleaned_matches.loc[cleaned_matches["has_stat_anomaly"], "match_uid"].tolist()
    status_counts = cleaned_matches["completion_status"].value_counts().to_dict()

    print(f"  Cleaned players     : {len(cleaned_players):,} (+{len(result.synthetic_players)} synthetic)")
    print(f"  Cleaned tournaments : {len(tournaments):,} (levels={tournaments['tourney_level'].value_counts().to_dict()})")
    print(f"  Cleaned matches     : {len(cleaned_matches):,}")
    print(f"  Completion status   : {status_counts}")
    print(f"  Stat anomalies      : {len(anomalies)} {anomalies[:5]}")
    print(f"  Missing FK winners  : {len(missing_w)} | losers: {len(missing_l)}")

    return 1 if (missing_w or missing_l or collisions) else 0


if __name__ == "__main__":
    raise SystemExit(main())
