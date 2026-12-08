"""CLI script to compute chronological Elo ratings, load `match_elo`, and print baselines."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.db import DEFAULT_SCHEMA_PATH, get_connection
from tennis_analytics.elo import EloConfig, EloRunSummary, compute_and_load_elo


def _fmt_float(value: object, decimals: int = 4) -> str:
    if value is None or pd.isna(value):
        return "-"
    return f"{float(value):.{decimals}f}"


def _print_summary(summary: EloRunSummary) -> None:
    """Print Elo persistence summary, top peak Elo check, and baseline evaluation."""
    mode = "DRY RUN (no database writes)" if summary.dry_run else "LOADED"
    print(f"\n=== {summary.tour.upper()} Elo Summary [{mode}] ===")
    print(f"  matches processed : {summary.matches_processed:>8,}")
    print(f"  elo updated       : {summary.matches_updated:>8,}")
    print(f"  elo skipped       : {summary.matches_skipped:>8,}")
    if not summary.dry_run:
        print(f"  match_elo upserted: {summary.rows_affected:>8,}")
    print(f"  elapsed           : {summary.elapsed_seconds:.2f}s")

    if summary.peak_overall:
        print("\nTop Peak Overall Elo:")
        for rank, (name, peak_elo, season) in enumerate(summary.peak_overall, start=1):
            print(f"  {rank}. {name:<24} {peak_elo:>7.1f}  ({season})")

    if not summary.evaluation.empty:
        print("\nBaseline Evaluation (strictly pre-match ratings):")
        header = (
            f"  {'split':<18} {'seasons':<10} {'model':<16} "
            f"{'n':>7} {'log_loss':>9} {'brier':>8} {'accuracy':>9}"
        )
        print(header)
        print("  " + "-" * (len(header) - 2))
        for row in summary.evaluation.itertuples(index=False):
            seasons = f"{row.start_season}-{row.end_season}"
            print(
                f"  {row.split:<18} {seasons:<10} {row.model:<16} "
                f"{row.n_matches:>7,} {_fmt_float(row.log_loss):>9} "
                f"{_fmt_float(row.brier_score):>8} {_fmt_float(row.accuracy):>9}"
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for Elo computation."""
    parser = argparse.ArgumentParser(
        description="Compute chronological overall and surface Elo ratings and load match_elo."
    )
    parser.add_argument(
        "--tour",
        default="atp",
        help="Tour code to compute Elo for (default: atp)",
    )
    parser.add_argument(
        "--surface-weight",
        type=float,
        default=0.5,
        help="Surface Elo blend weight for baseline evaluation (default: 0.5)",
    )
    parser.add_argument(
        "--inactivity-decay",
        type=float,
        default=0.0,
        help="Annual mean-reversion decay after inactivity threshold (default: 0.0)",
    )
    parser.add_argument(
        "--inactivity-days",
        type=int,
        default=180,
        help="Days of tour inactivity before decay applies (default: 180)",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=DEFAULT_SCHEMA_PATH,
        help=f"Path to schema SQL file (default: {DEFAULT_SCHEMA_PATH.name})",
    )
    parser.add_argument(
        "--skip-schema",
        action="store_true",
        help="Skip executing schema.sql before writing match_elo",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute ratings and print evaluation without writing to match_elo",
    )
    args = parser.parse_args(argv)

    if not (0.0 <= args.surface_weight <= 1.0):
        parser.error("--surface-weight must lie in [0.0, 1.0]")
    if not (0.0 <= args.inactivity_decay <= 1.0):
        parser.error("--inactivity-decay must lie in [0.0, 1.0]")
    if args.inactivity_days <= 0:
        parser.error("--inactivity-days must be positive")

    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = EloConfig(
        inactivity_days_threshold=args.inactivity_days,
        inactivity_decay_factor=args.inactivity_decay,
    )

    try:
        with get_connection() as conn:
            summary = compute_and_load_elo(
                conn,
                tour=args.tour,
                config=config,
                surface_weight=args.surface_weight,
                ensure_schema=not args.skip_schema,
                schema_path=args.schema,
                dry_run=args.dry_run,
            )
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
