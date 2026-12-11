"""Shared pytest fixtures for PostgreSQL integration tests."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest

from tennis_analytics.db import apply_schema, apply_views, get_connection


@pytest.fixture(scope="module")
def pg_conn() -> Iterator[psycopg.Connection]:
    """Open a PostgreSQL connection for a test module, or skip if DB is unavailable."""
    try:
        conn = get_connection()
    except (ValueError, psycopg.Error) as exc:
        pytest.skip(f"PostgreSQL unavailable for integration tests: {exc}")

    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="module")
def pg_matches_conn(pg_conn: psycopg.Connection) -> psycopg.Connection:
    """Ensure `matches` exists with loaded ATP rows and schema DDL is applied."""
    with pg_conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.matches')")
        row = cur.fetchone()
        if row is None or row[0] is None:
            pytest.skip("Table `matches` does not exist; run scripts/load_db.py first.")
        cur.execute("SELECT COUNT(*) FROM matches WHERE tour = 'atp'")
        count_row = cur.fetchone()
        if count_row is None or int(count_row[0]) == 0:
            pytest.skip("No ATP matches loaded; run scripts/load_db.py first.")

    apply_schema(pg_conn)
    return pg_conn


@pytest.fixture(scope="module")
def pg_views_conn(pg_matches_conn: psycopg.Connection) -> psycopg.Connection:
    """Ensure SQL analytics views are applied on top of loaded ATP matches."""
    apply_views(pg_matches_conn)
    return pg_matches_conn


@pytest.fixture(scope="module")
def pg_elo_conn(pg_matches_conn: psycopg.Connection) -> psycopg.Connection:
    """Ensure `match_elo` exists and contains ATP ratings."""
    with pg_matches_conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.match_elo')")
        row = cur.fetchone()
        if row is None or row[0] is None:
            pytest.skip(
                "Table `match_elo` does not exist; run scripts/compute_elo.py first."
            )
        cur.execute("SELECT COUNT(*) FROM match_elo WHERE tour = 'atp'")
        count_row = cur.fetchone()
        if count_row is None or int(count_row[0]) == 0:
            pytest.skip("No ATP Elo rows loaded; run scripts/compute_elo.py first.")
    return pg_matches_conn


@pytest.fixture(scope="module")
def pg_analytics_conn(
    pg_elo_conn: psycopg.Connection,
    pg_views_conn: psycopg.Connection,
) -> psycopg.Connection:
    """Ensure both `match_elo` and SQL analytics views are ready."""
    assert pg_elo_conn is pg_views_conn
    return pg_elo_conn


@pytest.fixture(scope="module")
def require_full_atp_2000_2025(pg_matches_conn: psycopg.Connection) -> None:
    """Skip tests requiring the full ATP 2000–2025+ dataset when only partial data is loaded."""
    with pg_matches_conn.cursor() as cur:
        cur.execute(
            """
            SELECT MIN(season), MAX(season), COUNT(DISTINCT season)
            FROM tournaments
            WHERE tour = 'atp'
            """
        )
        row = cur.fetchone()

    if row is None or row[0] is None:
        pytest.skip("Full ATP 2000-2025 dataset not loaded.")

    min_season, max_season, distinct_seasons = int(row[0]), int(row[1]), int(row[2])
    if not (min_season <= 2000 and max_season >= 2025 and distinct_seasons >= 26):
        pytest.skip("Full ATP 2000-2025 dataset not loaded.")
