"""CLI script to apply idempotent PostgreSQL analytics views."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from tennis_analytics.db import DEFAULT_VIEWS_PATH, apply_views, get_connection

VIEW_NAMES: tuple[str, ...] = (
    "v_match_details",
    "v_player_career_stats",
    "v_head_to_head",
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for applying SQL views."""
    parser = argparse.ArgumentParser(
        description="Apply idempotent PostgreSQL analytics views from sql/views.sql."
    )
    parser.add_argument(
        "--views",
        type=Path,
        default=DEFAULT_VIEWS_PATH,
        help=f"Path to views SQL file (default: {DEFAULT_VIEWS_PATH.name})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        with get_connection() as conn:
            apply_views(conn, views_path=args.views)
            counts: list[tuple[str, int]] = []
            with conn.cursor() as cur:
                for view_name in VIEW_NAMES:
                    cur.execute(
                        sql.SQL("SELECT COUNT(*) FROM {}").format(
                            sql.Identifier(view_name)
                        )
                    )
                    row = cur.fetchone()
                    counts.append((view_name, int(row[0]) if row is not None else 0))
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Applied views from {args.views}:")
    for view_name, count in counts:
        print(f"  {view_name:<24} : {count:>8,} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
