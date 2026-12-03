"""PostgreSQL configuration, connection helpers, and schema application."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from dotenv import load_dotenv

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5433

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_SCHEMA_PATH = PROJECT_ROOT / "sql" / "schema.sql"
DEFAULT_VIEWS_PATH = PROJECT_ROOT / "sql" / "views.sql"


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
