"""Validate raw player CSV files and cross-check them against match CSV files."""

import argparse
from pathlib import Path

import pandas as pd


def load_players(path: Path) -> pd.DataFrame:
    """Load a players CSV, keeping dob as raw text so partial dates stay visible."""
    return pd.read_csv(path, dtype={"dob": "string"}, low_memory=False)


def load_matches(paths: list[Path]) -> pd.DataFrame:
    """Load one or more match CSV files into a single DataFrame."""
    frames = [pd.read_csv(path, low_memory=False) for path in paths]
    return pd.concat(frames, ignore_index=True)


def check_players_table(players: pd.DataFrame) -> None:
    """Validate players CSV structure, keys, missingness, hand, dob, and height."""
    print("=== 1. Primary key candidate: player_id ===")
    null_ids = int(players["player_id"].isna().sum())
    dup_ids = int(players.duplicated(subset=["player_id"], keep=False).sum())
    print(f"  Null player_id: {null_ids}")
    print(f"  Duplicate player_id rows: {dup_ids}")

    print("\n=== 2. Missing values per column ===")
    total = len(players)
    for col, count in players.isna().sum().sort_values(ascending=False).items():
        pct = 100.0 * count / total
        print(f"  {col:<15} {count:>6} ({pct:5.1f}%)")

    print("\n=== 3. Distinct values in hand ===")
    counts = players["hand"].value_counts(dropna=False)
    formatted = ", ".join(f"{val!r}: {cnt}" for val, cnt in counts.items())
    print(f"  hand: {formatted}")

    print("\n=== 4. Date of birth (dob) format check ===")
    non_null_dob = players["dob"].dropna()
    parsed = pd.to_datetime(non_null_dob, format="%Y%m%d", errors="coerce")
    bad_dob = non_null_dob[parsed.isna()]
    print(f"  Non-null dob values: {len(non_null_dob):,}")
    print(f"  Invalid YYYYMMDD dates (cannot load as SQL DATE): {len(bad_dob):,}")
    if not bad_dob.empty:
        print("  Sample invalid dob values:", bad_dob.head(10).tolist())

    print("\n=== 5. Height sanity check ===")
    ht = players["height"].dropna()
    print(
        f"  Non-null heights: {len(ht):,} | "
        f"min={ht.min():.0f}, max={ht.max():.0f} | "
        f"<=0: {int((ht <= 0).sum())} | <140 or >230: {int(((ht < 140) | (ht > 230)).sum())}"
    )
    weird_ht = players[(players["height"] < 140) | (players["height"] > 230)]
    if not weird_ht.empty:
        print("  Sample unusual heights:")
        for _, row in weird_ht.head(10).iterrows():
            print(
                f"    id={row['player_id']} | {row['name_first']} {row['name_last']} | "
                f"height={row['height']}"
            )


def extract_match_players(matches: pd.DataFrame) -> pd.DataFrame:
    """Stack winner and loser player attributes from match rows into one table."""
    w = matches[
        ["winner_id", "winner_name", "winner_hand", "winner_ht", "winner_ioc"]
    ].rename(
        columns={
            "winner_id": "player_id",
            "winner_name": "name",
            "winner_hand": "hand",
            "winner_ht": "height",
            "winner_ioc": "ioc",
        }
    )
    l = matches[
        ["loser_id", "loser_name", "loser_hand", "loser_ht", "loser_ioc"]
    ].rename(
        columns={
            "loser_id": "player_id",
            "loser_name": "name",
            "loser_hand": "hand",
            "loser_ht": "height",
            "loser_ioc": "ioc",
        }
    )
    return pd.concat([w, l], ignore_index=True)


def check_matches_vs_players(players: pd.DataFrame, matches: pd.DataFrame) -> None:
    """Cross-check player IDs and attributes in match CSVs against players CSV."""
    print("\n=== 6. Match player IDs vs players CSV (foreign key check) ===")
    mp = extract_match_players(matches)
    match_ids = set(mp["player_id"].dropna().unique())
    player_ids = set(players["player_id"].dropna().unique())
    missing_ids = sorted(match_ids - player_ids)

    print(f"  Distinct players in matches: {len(match_ids):,}")
    print(f"  Players missing from players CSV: {len(missing_ids):,}")
    if missing_ids:
        sample = mp[mp["player_id"].isin(missing_ids[:10])].drop_duplicates("player_id")
        for _, row in sample.iterrows():
            print(f"    missing id={row['player_id']} | name={row['name']!r} | ioc={row['ioc']!r}")

    print("\n=== 7. Player attribute consistency within matches ===")
    for col in ("name", "hand", "height", "ioc"):
        nunique = mp.groupby("player_id")[col].nunique(dropna=True)
        conflicts = nunique[nunique > 1]
        print(f"  Players with >1 non-null {col!r} across matches: {len(conflicts)}")
        if not conflicts.empty:
            for pid in conflicts.index[:5]:
                vals = mp.loc[mp["player_id"] == pid, col].dropna().unique().tolist()
                print(f"    player_id={pid}: {vals}")

    print("\n=== 8. Match player attributes vs players CSV ===")
    players_clean = players.copy()
    players_clean["full_name"] = (
        players_clean["name_first"].fillna("").str.strip()
        + " "
        + players_clean["name_last"].fillna("").str.strip()
    ).str.strip()

    # Deduplicate (player_id, attr) combinations observed in matches
    mp_unique = mp.drop_duplicates(subset=["player_id", "name", "hand", "height", "ioc"])
    merged = mp_unique.merge(
        players_clean[["player_id", "full_name", "hand", "height", "ioc"]],
        on="player_id",
        how="inner",
        suffixes=("_match", "_players"),
    )

    comparisons = [
        ("name", "name", "full_name"),
        ("hand", "hand_match", "hand_players"),
        ("height", "height_match", "height_players"),
        ("ioc", "ioc_match", "ioc_players"),
    ]
    for label, col_m, col_p in comparisons:
        both_present = merged[col_m].notna() & merged[col_p].notna()
        disagree = merged[both_present & (merged[col_m] != merged[col_p])]
        only_in_match = merged[merged[col_m].notna() & merged[col_p].isna()]
        only_in_players = merged[merged[col_m].isna() & merged[col_p].notna()]

        print(
            f"  {label:<6} | true mismatches: {len(disagree):>4} | "
            f"only in matches: {len(only_in_match):>4} | "
            f"only in players CSV: {len(only_in_players):>4}"
        )
        for _, row in disagree.head(5).iterrows():
            print(
                f"    id={row['player_id']}: match={row[col_m]!r} vs players={row[col_p]!r}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate raw player CSV and cross-check against match CSV(s)."
    )
    parser.add_argument(
        "--players",
        type=Path,
        default=Path("data/raw/atp/atp_players.csv"),
        help="Path to players CSV (default: data/raw/atp/atp_players.csv)",
    )
    parser.add_argument(
        "matches",
        nargs="*",
        type=Path,
        default=[Path("data/raw/atp/atp_matches_2025.csv")],
        help="Match CSV file(s) to cross-check (default: data/raw/atp/atp_matches_2025.csv)",
    )
    args = parser.parse_args()

    players = load_players(args.players)
    print(f"Loaded {len(players):,} players from {args.players}.\n")
    check_players_table(players)

    if args.matches:
        matches = load_matches(args.matches)
        print(
            f"\nCross-checking against {len(matches):,} matches "
            f"from {len(args.matches)} file(s)..."
        )
        check_matches_vs_players(players, matches)


if __name__ == "__main__":
    main()
