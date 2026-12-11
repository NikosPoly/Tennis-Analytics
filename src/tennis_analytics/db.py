"""PostgreSQL configuration, connection helpers, schema application, and bulk upserts."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv
from psycopg import sql

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5433

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_SCHEMA_PATH = PROJECT_ROOT / "sql" / "schema.sql"
DEFAULT_VIEWS_PATH = PROJECT_ROOT / "sql" / "views.sql"

# Canonical round progression matching `sql/views.sql` (`v_match_details.round_order`).
ROUND_ORDER: dict[str, int] = {
    "ER": 10,
    "R128": 20,
    "R64": 30,
    "R32": 40,
    "R16": 50,
    "RR": 55,
    "QF": 60,
    "SF": 70,
    "BR": 80,
    "F": 90,
}
UNKNOWN_ROUND_SORT_KEY = 10_000

_SQL_COLUMN_REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    """Connection settings for the local PostgreSQL database."""

    host: str
    port: int
    dbname: str
    user: str
    password: str = field(repr=False)

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> DatabaseConfig:
        """Load database configuration from environment variables and `.env`."""
        dotenv_file = env_path if env_path is not None else DEFAULT_ENV_PATH
        load_dotenv(dotenv_path=dotenv_file)

        required_vars = ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")
        missing = [var for var in required_vars if not os.getenv(var)]
        if missing:
            missing_list = ", ".join(missing)
            raise ValueError(
                f"Missing required database environment variable(s): {missing_list}. "
                f"Check {dotenv_file} or your shell environment."
            )

        raw_port = os.getenv("POSTGRES_PORT", str(DEFAULT_PORT))
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(
                f"Invalid POSTGRES_PORT value: {raw_port!r} (expected an integer)."
            ) from exc

        return cls(
            host=os.getenv("POSTGRES_HOST", DEFAULT_HOST),
            port=port,
            dbname=os.environ["POSTGRES_DB"],
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
        )

    def connect_kwargs(self) -> dict[str, str | int]:
        """Return keyword arguments suitable for `psycopg.connect`."""
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
        }


def get_connection(
    config: DatabaseConfig | None = None,
    *,
    env_path: Path | None = None,
) -> psycopg.Connection:
    """Open and return a PostgreSQL connection."""
    cfg = config if config is not None else DatabaseConfig.from_env(env_path=env_path)
    return psycopg.connect(**cfg.connect_kwargs())


def apply_sql_file(conn: psycopg.Connection, sql_path: Path) -> None:
    """Execute an idempotent SQL script inside a single transaction."""
    sql_text = sql_path.read_text(encoding="utf-8")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(sql_text)


def apply_schema(
    conn: psycopg.Connection,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> None:
    """Execute the idempotent SQL schema file inside a transaction."""
    apply_sql_file(conn, schema_path)


def apply_views(
    conn: psycopg.Connection,
    views_path: Path = DEFAULT_VIEWS_PATH,
) -> None:
    """Execute the idempotent SQL analytics views file inside a transaction."""
    apply_sql_file(conn, views_path)


def round_order_sql_case(
    column: str = "m.round",
    *,
    unknown_value: int = UNKNOWN_ROUND_SORT_KEY,
) -> str:
    """Return a SQL CASE expression mapping round codes to canonical sort integers."""
    if not _SQL_COLUMN_REF_RE.match(column):
        raise ValueError(f"Invalid SQL column reference: {column!r}")
    when_clauses = "\n".join(
        f"    WHEN '{code}' THEN {order}" for code, order in ROUND_ORDER.items()
    )
    return f"CASE {column}\n{when_clauses}\n    ELSE {int(unknown_value)}\nEND"


def query_dataframe(
    conn: psycopg.Connection,
    query: str,
    params: Sequence[object] = (),
) -> pd.DataFrame:
    """Execute a read-only SQL query and return the results as a pandas DataFrame."""
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
        columns = [desc.name for desc in cur.description] if cur.description else []
    return pd.DataFrame(rows, columns=columns)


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
