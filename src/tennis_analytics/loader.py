"""Idempotent PostgreSQL bulk loader for cleaned tennis datasets.

Uses PostgreSQL `COPY` into temporary staging tables followed by set-based
`INSERT ... ON CONFLICT DO UPDATE` so full multi-decade loads run in a few
seconds, enforce all constraints atomically, and remain safe to re-run.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import psycopg
from psycopg import sql

from tennis_analytics.cleaning import (
    MATCHES_COLUMNS,
    PLAYERS_COLUMNS,
    TOURNAMENTS_COLUMNS,
    clean_matches,
    clean_players,
    extract_tournaments,
    normalize_tour,
)
from tennis_analytics.db import DEFAULT_SCHEMA_PATH, apply_schema

logger = logging.getLogger(__name__)

_MATCH_FILE_PATTERN = re.compile(r"^(?P<tour>[a-z0-9_]+)_matches_(?P<year>\d{4})\.csv$")


@dataclass(frozen=True, slots=True)
class PreparedTourData:
    """Cleaned DataFrames and diagnostics ready to load for a single tour."""

    tour: str
    match_files: tuple[Path, ...]
    players: pd.DataFrame
    tournaments: pd.DataFrame
    matches: pd.DataFrame
    stat_anomaly_uids: tuple[str, ...]
    completion_status_counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class LoadSummary:
    """Row counts and timing produced by a database load (or dry run)."""

    tour: str
    match_files: int
    players_prepared: int
    players_affected: int
    tournaments_prepared: int
    tournaments_affected: int
    matches_prepared: int
    matches_affected: int
    stat_anomalies: int
    stat_anomaly_sample: tuple[str, ...]
    completion_status_counts: dict[str, int]
    elapsed_seconds: float
    dry_run: bool = False


def discover_match_files(
    raw_dir: Path,
    tour: str,
    *,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[Path]:
    """Return sorted `<tour>_matches_YYYY.csv` paths under `<raw_dir>/<tour>/`."""
    normalized_tour = normalize_tour(tour)
    if start_year is not None and end_year is not None and start_year > end_year:
        raise ValueError(f"start_year ({start_year}) must be <= end_year ({end_year}).")

    tour_dir = raw_dir / normalized_tour
    if not tour_dir.is_dir():
        raise FileNotFoundError(f"Raw data directory not found: {tour_dir}")

    matched: list[tuple[int, Path]] = []
    for path in tour_dir.glob(f"{normalized_tour}_matches_*.csv"):
        m = _MATCH_FILE_PATTERN.match(path.name)
        if not m or m.group("tour") != normalized_tour:
            continue
        year = int(m.group("year"))
        if start_year is not None and year < start_year:
            continue
        if end_year is not None and year > end_year:
            continue
        matched.append((year, path))

    if not matched:
        raise FileNotFoundError(
            f"No match CSV files found for tour={normalized_tour!r} in {tour_dir} "
            f"(start_year={start_year}, end_year={end_year})."
        )

    matched.sort(key=lambda item: item[0])
    return [path for _, path in matched]


def read_raw_players(players_path: Path) -> pd.DataFrame:
    """Read raw `<tour>_players.csv`, keeping `dob` as string so partial dates stay intact."""
    if not players_path.is_file():
        raise FileNotFoundError(f"Players CSV not found: {players_path}")
    return pd.read_csv(players_path, dtype={"dob": "string"}, low_memory=False)


def read_raw_matches(match_paths: Sequence[Path]) -> pd.DataFrame:
    """Read and concatenate one or more raw `<tour>_matches_YYYY.csv` files."""
    if not match_paths:
        raise ValueError("match_paths must contain at least one CSV path.")
    frames = [pd.read_csv(path, low_memory=False) for path in match_paths]
    return pd.concat(frames, ignore_index=True)


def prepare_tour_data(
    raw_dir: Path,
    tour: str = "atp",
    *,
    start_year: int | None = None,
    end_year: int | None = None,
) -> PreparedTourData:
    """Read and clean raw players, tournaments, and matches for a tour."""
    normalized_tour = normalize_tour(tour)
    players_path = raw_dir / normalized_tour / f"{normalized_tour}_players.csv"
    match_paths = discover_match_files(
        raw_dir,
        normalized_tour,
        start_year=start_year,
        end_year=end_year,
    )

    players_raw = read_raw_players(players_path)
    matches_raw = read_raw_matches(match_paths)

    players = clean_players(players_raw, tour=normalized_tour)
    tournaments = extract_tournaments(matches_raw, tour=normalized_tour)
    matches = clean_matches(matches_raw, tour=normalized_tour)

    anomaly_uids = tuple(
        matches.loc[matches["has_stat_anomaly"], "match_uid"].astype(str).tolist()
    )
    if anomaly_uids:
        logger.warning(
            "Detected %d match(es) with upstream serve/BP stat anomalies (flagged via has_stat_anomaly): %s",
            len(anomaly_uids),
            ", ".join(anomaly_uids[:5]),
        )

    status_counts = {
        str(status): int(count)
        for status, count in matches["completion_status"].value_counts().items()
    }

    return PreparedTourData(
        tour=normalized_tour,
        match_files=tuple(match_paths),
        players=players,
        tournaments=tournaments,
        matches=matches,
        stat_anomaly_uids=anomaly_uids,
        completion_status_counts=status_counts,
    )


def _column_to_python(series: pd.Series) -> list[object]:
    """Convert a pandas Series to native Python objects with None for SQL NULLs."""
    if pd.api.types.is_bool_dtype(series):
        return [None if pd.isna(v) else bool(v) for v in series.tolist()]
    if pd.api.types.is_integer_dtype(series):
        return [None if pd.isna(v) else int(v) for v in series.tolist()]
    if pd.api.types.is_float_dtype(series):
        return [None if pd.isna(v) else float(v) for v in series.tolist()]
    return [None if pd.isna(v) else v for v in series.tolist()]


def _iter_sql_rows(
    df: pd.DataFrame,
    columns: Sequence[str],
) -> Iterator[tuple[object, ...]]:
    """Yield pure Python row tuples matching `columns` for PostgreSQL COPY."""
    col_lists = [_column_to_python(df[col]) for col in columns]
    return zip(*col_lists, strict=True)


def upsert_dataframe(
    conn: psycopg.Connection,
    table: str,
    df: pd.DataFrame,
    columns: Sequence[str],
    conflict_columns: Sequence[str],
) -> int:
    """Bulk-upsert a DataFrame via a temporary staging table and PostgreSQL COPY.

    Returns the number of rows inserted or modified (unchanged rows are skipped
    via `IS DISTINCT FROM`, keeping re-runs fast and free of unnecessary writes).
    """
    if df.empty:
        return 0

    update_columns = [col for col in columns if col not in conflict_columns]
    if not update_columns:
        raise ValueError(f"Table {table!r} must have at least one non-key column to update.")

    stage_name = f"_stage_{table}"
    table_id = sql.Identifier(table)
    stage_id = sql.Identifier(stage_name)
    col_ids = sql.SQL(", ").join(sql.Identifier(col) for col in columns)
    conflict_ids = sql.SQL(", ").join(sql.Identifier(col) for col in conflict_columns)

    set_clauses = sql.SQL(", ").join(
        sql.SQL("{col} = EXCLUDED.{col}").format(col=sql.Identifier(col))
        for col in update_columns
    )
    target_tuple = sql.SQL(", ").join(
        sql.SQL("{tbl}.{col}").format(tbl=table_id, col=sql.Identifier(col))
        for col in update_columns
    )
    excluded_tuple = sql.SQL(", ").join(
        sql.SQL("EXCLUDED.{col}").format(col=sql.Identifier(col))
        for col in update_columns
    )

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DROP TABLE IF EXISTS pg_temp.{stage}").format(stage=stage_id)
        )
        cur.execute(
            sql.SQL(
                "CREATE TEMP TABLE {stage} (LIKE {tbl} INCLUDING DEFAULTS) ON COMMIT DROP"
            ).format(stage=stage_id, tbl=table_id)
        )

        copy_sql = sql.SQL("COPY {stage} ({cols}) FROM STDIN").format(
            stage=stage_id, cols=col_ids
        )
        with cur.copy(copy_sql) as copy:
            for row in _iter_sql_rows(df, columns):
                copy.write_row(row)

        upsert_sql = sql.SQL(
            """
            INSERT INTO {tbl} ({cols})
            SELECT {cols} FROM {stage}
            ON CONFLICT ({conflict}) DO UPDATE
            SET {updates}
            WHERE ({target_vals}) IS DISTINCT FROM ({excluded_vals})
            """
        ).format(
            tbl=table_id,
            cols=col_ids,
            stage=stage_id,
            conflict=conflict_ids,
            updates=set_clauses,
            target_vals=target_tuple,
            excluded_vals=excluded_tuple,
        )
        cur.execute(upsert_sql)
        return cur.rowcount


def load_prepared_data(
    conn: psycopg.Connection,
    prepared: PreparedTourData,
    *,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> tuple[int, int, int]:
    """Load cleaned players, tournaments, and matches atomically in FK order."""
    if ensure_schema:
        apply_schema(conn, schema_path=schema_path)

    with conn.transaction():
        players_affected = upsert_dataframe(
            conn,
            "players",
            prepared.players,
            PLAYERS_COLUMNS,
            conflict_columns=("tour", "player_id"),
        )
        tournaments_affected = upsert_dataframe(
            conn,
            "tournaments",
            prepared.tournaments,
            TOURNAMENTS_COLUMNS,
            conflict_columns=("tour", "tourney_id"),
        )
        matches_affected = upsert_dataframe(
            conn,
            "matches",
            prepared.matches,
            MATCHES_COLUMNS,
            conflict_columns=("match_uid",),
        )

    return players_affected, tournaments_affected, matches_affected


def load_tour(
    conn: psycopg.Connection | None,
    raw_dir: Path,
    tour: str = "atp",
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    dry_run: bool = False,
) -> LoadSummary:
    """End-to-end helper: read, clean, and (unless dry_run) bulk-upsert a tour."""
    started = time.perf_counter()
    prepared = prepare_tour_data(
        raw_dir,
        tour=tour,
        start_year=start_year,
        end_year=end_year,
    )

    if dry_run:
        players_affected = 0
        tournaments_affected = 0
        matches_affected = 0
    else:
        if conn is None:
            raise ValueError("conn is required when dry_run is False.")
        players_affected, tournaments_affected, matches_affected = load_prepared_data(
            conn,
            prepared,
            ensure_schema=ensure_schema,
            schema_path=schema_path,
        )

    elapsed = time.perf_counter() - started
    return LoadSummary(
        tour=prepared.tour,
        match_files=len(prepared.match_files),
        players_prepared=len(prepared.players),
        players_affected=players_affected,
        tournaments_prepared=len(prepared.tournaments),
        tournaments_affected=tournaments_affected,
        matches_prepared=len(prepared.matches),
        matches_affected=matches_affected,
        stat_anomalies=len(prepared.stat_anomaly_uids),
        stat_anomaly_sample=prepared.stat_anomaly_uids[:5],
        completion_status_counts=prepared.completion_status_counts,
        elapsed_seconds=elapsed,
        dry_run=dry_run,
    )
