"""Validate raw ATP match CSV files before designing database tables."""

import argparse
from pathlib import Path

import pandas as pd

TOURNEY_COLUMNS = [
    "tourney_name",
    "surface",
    "tourney_level",
    "draw_size",
    "tourney_date",
]

CATEGORICAL_COLUMNS = [
    "surface",
    "tourney_level",
    "round",
    "best_of",
]

STAT_SUFFIXES = [
    "ace",
    "df",
    "svpt",
    "1stIn",
    "1stWon",
    "2ndWon",
    "SvGms",
    "bpSaved",
    "bpFaced",
]


def load_matches(paths: list[Path]) -> pd.DataFrame:
    """Load one or more match CSV files into a single DataFrame."""
    frames = [pd.read_csv(path, low_memory=False) for path in paths]
    return pd.concat(frames, ignore_index=True)


def check_primary_key(df: pd.DataFrame) -> None:
    """Check 1: Is (tourney_id, match_num) non-null and unique?"""
    print("=== 1. Primary key candidate: (tourney_id, match_num) ===")
    key_cols = ["tourney_id", "match_num"]

    nulls = df[key_cols].isna().sum()
    print("Null counts:")
    for col, count in nulls.items():
        print(f"  {col}: {count}")

    dups = df[df.duplicated(subset=key_cols, keep=False)]
    print(f"Duplicate rows on (tourney_id, match_num): {len(dups)}")
    if not dups.empty:
        print(dups[key_cols + ["tourney_name", "round", "winner_name", "loser_name"]].head(10))


def check_tournament_consistency(df: pd.DataFrame) -> None:
    """Check 2: Does each tourney_id have one surface, level, draw_size, name, and date?"""
    print("\n=== 2. Tournament-level column consistency ===")
    nunique = df.groupby("tourney_id")[TOURNEY_COLUMNS].nunique(dropna=False)
    inconsistent = nunique[(nunique > 1).any(axis=1)]

    print(f"Total distinct tourney_id values: {len(nunique)}")
    print(f"Tournaments with >1 value in any tournament column: {len(inconsistent)}")
    if not inconsistent.empty:
        print(inconsistent)


def check_categorical_values(df: pd.DataFrame) -> None:
    """Check 3: Which values appear in surface, tourney_level, round, and best_of?"""
    print("\n=== 3. Distinct values in key categorical columns ===")
    for col in CATEGORICAL_COLUMNS:
        counts = df[col].value_counts(dropna=False)
        formatted = ", ".join(f"{val!r}: {cnt}" for val, cnt in counts.items())
        print(f"  {col}: {formatted}")


def check_missing_values(df: pd.DataFrame) -> None:
    """Check 4: Missing values per column (count and percentage)."""
    print("\n=== 4. Missing values per column ===")
    missing = df.isna().sum()
    with_nulls = missing[missing > 0].sort_values(ascending=False)
    complete_count = (missing == 0).sum()

    print(f"Columns with 0 missing values: {complete_count}/{len(df.columns)}")
    if with_nulls.empty:
        print("No missing values in any column.")
        return

    print(f"Columns with missing values ({len(with_nulls)}):")
    total = len(df)
    for col, count in with_nulls.items():
        pct = 100.0 * count / total
        print(f"  {col:<20} {count:>5} ({pct:5.1f}%)")


def check_impossible_stats(df: pd.DataFrame) -> None:
    """Check 5: Look for impossible or suspicious numeric values and serve stats."""
    print("\n=== 5. Impossible / suspicious statistics ===")

    same_player = (df["winner_id"] == df["loser_id"]).sum()
    print(f"  winner_id == loser_id: {same_player}")

    stat_cols = [f"{p}_{s}" for p in ("w", "l") for s in STAT_SUFFIXES]
    numeric_non_neg = stat_cols + [
        "minutes",
        "winner_ht",
        "loser_ht",
        "winner_age",
        "loser_age",
        "winner_rank",
        "loser_rank",
        "winner_rank_points",
        "loser_rank_points",
    ]
    neg_counts = (df[numeric_non_neg] < 0).sum()
    neg_cols = neg_counts[neg_counts > 0]
    print(f"  Columns with negative values: {len(neg_cols)}")
    for col, count in neg_cols.items():
        print(f"    {col}: {count}")

    # Check if stats are all-or-nothing or sometimes partially missing
    missing_per_row = df[stat_cols].isna().sum(axis=1)
    partial_stats = ((missing_per_row > 0) & (missing_per_row < len(stat_cols))).sum()
    print(f"  Rows with partially missing stats: {partial_stats}")

    # Serve and break-point sanity rules for both winner (w) and loser (l)
    for prefix, label in (("w", "winner"), ("l", "loser")):
        svpt = df[f"{prefix}_svpt"]
        first_in = df[f"{prefix}_1stIn"]
        first_won = df[f"{prefix}_1stWon"]
        second_won = df[f"{prefix}_2ndWon"]
        df_col = df[f"{prefix}_df"]
        ace = df[f"{prefix}_ace"]
        bp_saved = df[f"{prefix}_bpSaved"]
        bp_faced = df[f"{prefix}_bpFaced"]

        rules = {
            f"{prefix}_1stIn > {prefix}_svpt": first_in > svpt,
            f"{prefix}_1stWon > {prefix}_1stIn": first_won > first_in,
            f"{prefix}_2ndWon + {prefix}_df > ({prefix}_svpt - {prefix}_1stIn)": (
                second_won + df_col > svpt - first_in
            ),
            f"{prefix}_ace > {prefix}_1stWon + {prefix}_2ndWon": (
                ace > first_won + second_won
            ),
            f"{prefix}_bpSaved > {prefix}_bpFaced": bp_saved > bp_faced,
        }
        print(f"  Serve/BP rules ({label}):")
        any_violation = False
        for desc, mask in rules.items():
            count = int(mask.sum())
            if count > 0:
                any_violation = True
                print(f"    VIOLATION {desc}: {count}")
                sample_cols = [
                    "tourney_id",
                    "tourney_name",
                    "winner_name",
                    "loser_name",
                    "score",
                    f"{prefix}_svpt",
                    f"{prefix}_1stIn",
                    f"{prefix}_1stWon",
                    f"{prefix}_2ndWon",
                    f"{prefix}_df",
                    f"{prefix}_ace",
                ]
                for _, row in df[mask][sample_cols].head(5).iterrows():
                    print(f"      -> {dict(row)}")
        if not any_violation:
            print("    All rules passed (0 violations).")

    # Zero-filled stats and extreme durations
    zero_svpt = ((df["w_svpt"] == 0) | (df["l_svpt"] == 0)).sum()
    zero_min = (df["minutes"] == 0).sum()
    long_min = (df["minutes"] > 400).sum()
    print(f"  w_svpt == 0 or l_svpt == 0: {zero_svpt}")
    print(f"  minutes == 0: {zero_min} | minutes > 400: {long_min}")


def check_scores(df: pd.DataFrame) -> None:
    """Check 6: Inspect retirements, walkovers, defaults, and non-standard scores."""
    print("\n=== 6. Special score outcomes (RET, W/O, DEF, etc.) ===")
    scores = df["score"].fillna("")

    # Extract any alphabetic tokens (e.g. RET, W/O, DEF, Walkover) from score strings
    has_letters = scores.str.contains(r"[A-Za-z]", regex=True)
    special = df[has_letters]
    print(f"  Matches with letters in score: {len(special)} / {len(df)}")

    tokens = (
        scores[has_letters]
        .str.findall(r"[A-Za-z/]+")
        .explode()
        .value_counts()
    )
    print("  Alphabetic tokens found:")
    for token, count in tokens.items():
        print(f"    {token!r}: {count}")

    print("\n  Sample special scores:")
    for _, row in special.head(10).iterrows():
        print(
            f"    {row['tourney_id']} | {row['tourney_level']} | "
            f"{row['score']!r} | w_svpt={row['w_svpt']} | minutes={row['minutes']}"
        )

    print("\n  Walkover (W/O) stat status:")
    wo = df[scores.str.contains("W/O", regex=False)]
    print(f"    Total W/O: {len(wo)}")
    print(f"    W/O with NaN w_svpt: {int(wo['w_svpt'].isna().sum())}")
    print(f"    W/O with w_svpt == 0: {int((wo['w_svpt'] == 0).sum())}")
    print(f"    W/O with w_svpt > 0: {int((wo['w_svpt'] > 0).sum())}")

    rare = special[~scores[has_letters].str.contains("RET|W/O", regex=True)]
    print(f"\n  Rare special scores (not RET or W/O): {len(rare)}")
    for _, row in rare.head(10).iterrows():
        print(
            f"    {row['tourney_id']} | {row['tourney_name']} | {row['round']} | "
            f"{row['winner_name']} d. {row['loser_name']} | "
            f"{row['score']!r} | w_svpt={row['w_svpt']} | minutes={row['minutes']}"
        )

    # Breakdown of missing stats by tourney_level and whether score has letters
    missing_stats = df["w_svpt"].isna()
    print(f"\n  Missing-stat rows ({int(missing_stats.sum())}) by tourney_level and score type:")
    breakdown = (
        df[missing_stats]
        .assign(special_score=has_letters[missing_stats])
        .groupby(["tourney_level", "special_score"])
        .size()
    )
    for (level, is_special), count in breakdown.items():
        print(f"    level={level!r}, special_score={is_special}: {count}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate raw ATP match CSV files."
    )
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        default=[Path("data/raw/atp/atp_matches_2025.csv")],
        help="CSV file(s) to validate (default: data/raw/atp/atp_matches_2025.csv)",
    )
    args = parser.parse_args()

    df = load_matches(args.files)
    print(f"Loaded {len(df):,} rows and {len(df.columns)} columns from {len(args.files)} file(s).\n")

    check_primary_key(df)
    check_tournament_consistency(df)
    check_categorical_values(df)
    check_missing_values(df)
    check_impossible_stats(df)
    check_scores(df)


if __name__ == "__main__":
    main()
