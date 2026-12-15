"""CLI script to clean curated or raw tennis CSVs and load them idempotently into PostgreSQL."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import psycopg

from tennis_analytics.db import DEFAULT_SCHEMA_PATH, get_connection
from tennis_analytics.loader import LoadSummary, load_tour


def _print_summary(summary: LoadSummary) -> None:
    """Print a concise summary of prepared and persisted row counts."""
    mode = "DRY RUN (no database writes)" if summary.dry_run else "LOADED"
    print(f"\n=== {summary.tour.upper()} Load Summary [{mode}] ===")
    if summary.tml_files > 0:
        sack_files = summary.match_files - summary.tml_files
        print(
            f"  Match CSV files : {summary.match_files} "
            f"({sack_files} Sackmann, {summary.tml_files} TML)"
        )
    else:
        print(f"  Match CSV files : {summary.match_files}")

    synth_note = (
        f" (+{summary.tml_synthetic_players} synthetic TML)"
        if summary.tml_synthetic_players > 0
        else ""
    )
    p_del = (
        f" | {summary.players_deleted:>5,} pruned"
        if (not summary.dry_run and summary.players_deleted > 0)
        else ""
    )
    print(
        f"  players         : {summary.players_prepared:>7,} prepared{synth_note}"
        + ("" if summary.dry_run else f" | {summary.players_affected:>7,} inserted/updated{p_del}")
    )
    t_del = (
        f" | {summary.tournaments_deleted:>5,} pruned"
        if (not summary.dry_run and summary.tournaments_deleted > 0)
        else ""
    )
    print(
        f"  tournaments     : {summary.tournaments_prepared:>7,} prepared"
        + ("" if summary.dry_run else f" | {summary.tournaments_affected:>7,} inserted/updated{t_del}")
    )
    m_del = (
        f" | {summary.matches_deleted:>5,} pruned"
        if (not summary.dry_run and summary.matches_deleted > 0)
        else ""
    )
    print(
        f"  matches         : {summary.matches_prepared:>7,} prepared"
        + ("" if summary.dry_run else f" | {summary.matches_affected:>7,} inserted/updated{m_del}")
    )

    status_parts = ", ".join(
        f"{status}={count:,}"
        for status, count in summary.completion_status_counts.items()
    )
    print(f"  completion      : {status_parts}")

    if summary.stat_anomalies > 0:
        sample = ", ".join(summary.stat_anomaly_sample)
        print(
            f"  stat anomalies  : {summary.stat_anomalies} flagged "
            f"(sample: {sample})"
        )
    else:
        print("  stat anomalies  : 0")

    print(f"  elapsed         : {summary.elapsed_seconds:.2f}s")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the database loader."""
    parser = argparse.ArgumentParser(
        description="Clean raw tennis CSVs and load players, tournaments, and matches into PostgreSQL."
    )
    parser.add_argument(
        "--tour",
        default="atp",
        help="Tour code matching <data-dir>/<tour>/ (default: atp)",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        default=None,
        help="Optional first season year to load (default: all available files)",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        default=None,
        help="Optional last season year to load (default: all available files)",
    )
    parser.add_argument(
        "--data-dir",
        "--raw-dir",
        dest="data_dir",
        type=Path,
        default=Path("data/curated"),
        help="Base directory containing <tour>/ CSV files (default: data/curated; --raw-dir alias supported)",
    )
    parser.add_argument(
        "--tml-dir",
        type=Path,
        default=None,
        help="Directory containing TennisMyLife <year>.csv files (default: <data-dir>/tml when --tml-years is set)",
    )
    parser.add_argument(
        "--tml-years",
        type=int,
        nargs="+",
        default=None,
        help="Season year(s) to load from TML instead of Sackmann (ATP only, e.g. --tml-years 2026)",
    )
    parser.add_argument(
        "--replace-seasons",
        type=int,
        nargs="+",
        default=None,
        help="Season year(s) whose stale DB matches/orphaned tournaments not in this load should be pruned atomically",
    )
    parser.add_argument(
        "--replace-tour",
        action="store_true",
        help="Atomically prune stale matches, orphaned tournaments, and obsolete players for the full tour",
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
        help="Skip executing schema.sql before loading",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and clean CSVs and print summary without connecting to PostgreSQL",
    )
    args = parser.parse_args(argv)

    if (
        args.start_year is not None
        and args.end_year is not None
        and args.start_year > args.end_year
    ):
        parser.error("--start-year must be <= --end-year")
    if args.tml_dir is not None and not args.tml_years:
        parser.error("--tml-years is required when --tml-dir is specified")
    if args.replace_tour and (args.start_year is not None or args.end_year is not None):
        parser.error("--replace-tour cannot be combined with --start-year or --end-year")
    if args.replace_tour and args.replace_seasons:
        parser.error("--replace-tour cannot be combined with --replace-seasons")

    return args


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args(argv)

    try:
        if args.dry_run:
            summary = load_tour(
                conn=None,
                raw_dir=args.data_dir,
                tour=args.tour,
                start_year=args.start_year,
                end_year=args.end_year,
                tml_dir=args.tml_dir,
                tml_years=args.tml_years,
                replace_seasons=args.replace_seasons,
                replace_tour=args.replace_tour,
                dry_run=True,
            )
        else:
            with get_connection() as conn:
                summary = load_tour(
                    conn=conn,
                    raw_dir=args.data_dir,
                    tour=args.tour,
                    start_year=args.start_year,
                    end_year=args.end_year,
                    tml_dir=args.tml_dir,
                    tml_years=args.tml_years,
                    replace_seasons=args.replace_seasons,
                    replace_tour=args.replace_tour,
                    ensure_schema=not args.skip_schema,
                    schema_path=args.schema,
                    dry_run=False,
                )
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
