"""Idempotent PostgreSQL bulk loader for cleaned tennis datasets.

Uses PostgreSQL `COPY` into temporary staging tables followed by set-based
`INSERT ... ON CONFLICT DO UPDATE` so full multi-decade loads run in a few
seconds, enforce all constraints atomically, and remain safe to re-run.
"""

from __future__ import annotations

import logging
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.cleaning import (
    MATCHES_COLUMNS,
    PLAYERS_COLUMNS,
    TOURNAMENTS_COLUMNS,
    clean_matches,
    clean_players,
    extract_tournaments,
    normalize_tour,
)
from tennis_analytics.db import DEFAULT_SCHEMA_PATH, apply_schema, upsert_dataframe
from tennis_analytics.tml import adapt_tml_matches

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
    tml_files: tuple[Path, ...] = ()
    tml_synthetic_players: int = 0


@dataclass(frozen=True, slots=True)
class LoadWriteResult:
    """Database write counts returned by `load_prepared_data()`."""

    players_affected: int
    tournaments_affected: int
    matches_affected: int
    players_deleted: int = 0
    tournaments_deleted: int = 0
    matches_deleted: int = 0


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
    tml_files: int = 0
    tml_synthetic_players: int = 0
    players_deleted: int = 0
    tournaments_deleted: int = 0
    matches_deleted: int = 0


def _discover_match_files_by_year(
    raw_dir: Path,
    tour: str,
    *,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[tuple[int, Path]]:
    """Return sorted `(year, path)` pairs for `<tour>_matches_YYYY.csv` files."""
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

    matched.sort(key=lambda item: item[0])
    return matched


def discover_match_files(
    raw_dir: Path,
    tour: str,
    *,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[Path]:
    """Return sorted `<tour>_matches_YYYY.csv` paths under `<raw_dir>/<tour>/`."""
    normalized_tour = normalize_tour(tour)
    matched = _discover_match_files_by_year(
        raw_dir,
        normalized_tour,
        start_year=start_year,
        end_year=end_year,
    )
    if not matched:
        tour_dir = raw_dir / normalized_tour
        raise FileNotFoundError(
            f"No match CSV files found for tour={normalized_tour!r} in {tour_dir} "
            f"(start_year={start_year}, end_year={end_year})."
        )
    return [path for _, path in matched]


def _resolve_tml_override_files(
    raw_dir: Path,
    tour: str,
    *,
    tml_dir: Path | None,
    tml_years: Sequence[int] | None,
    start_year: int | None,
    end_year: int | None,
) -> dict[int, Path]:
    """Validate and resolve requested TML `<year>.csv` override paths."""
    if not tml_years:
        if tml_dir is not None:
            raise ValueError("tml_years must be provided when tml_dir is specified.")
        return {}

    if tour != "atp":
        raise ValueError(
            f"TML overrides are currently supported for tour='atp' only (got {tour!r})."
        )

    effective_dir = tml_dir if tml_dir is not None else raw_dir / "tml"
    if not effective_dir.is_dir():
        raise FileNotFoundError(f"TML data directory not found: {effective_dir}")

    resolved: dict[int, Path] = {}
    for year in sorted(set(int(y) for y in tml_years)):
        if start_year is not None and year < start_year:
            raise ValueError(f"tml_year ({year}) is earlier than start_year ({start_year}).")
        if end_year is not None and year > end_year:
            raise ValueError(f"tml_year ({year}) is later than end_year ({end_year}).")
        path = effective_dir / f"{year}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"TML match CSV not found for {year}: {path}")
        resolved[year] = path
    return resolved


def _count_sackmann_player_matches(
    raw_dir: Path,
    tour: str,
    *,
    exclude_years: set[int] | None = None,
) -> dict[int, int]:
    """Count historical Sackmann match appearances per `player_id` for TML tie-breaking."""
    counts: Counter[int] = Counter()
    excluded = exclude_years or set()
    for year, path in _discover_match_files_by_year(raw_dir, tour):
        if year in excluded:
            continue
        frame = pd.read_csv(path, usecols=["winner_id", "loser_id"], low_memory=False)
        for col in ("winner_id", "loser_id"):
            for pid in frame[col].dropna().astype(int).tolist():
                counts[pid] += 1
    return dict(counts)


def read_raw_players(players_path: Path) -> pd.DataFrame:
    """Read raw or curated `<tour>_players.csv`, keeping string codes intact."""
    if not players_path.is_file():
        raise FileNotFoundError(f"Players CSV not found: {players_path}")
    return pd.read_csv(
        players_path,
        dtype={"dob": "string", "atp_id": "string", "country_history": "string"},
        low_memory=False,
    )


def read_raw_matches(match_paths: Sequence[Path]) -> pd.DataFrame:
    """Read and concatenate one or more raw or curated `<tour>_matches_YYYY.csv` files."""
    if not match_paths:
        raise ValueError("match_paths must contain at least one CSV path.")
    frames = [pd.read_csv(path, low_memory=False) for path in match_paths]
    return pd.concat(frames, ignore_index=True)


def _resolve_curated_match_player_ids(
    matches_raw: pd.DataFrame,
    players_cleaned: pd.DataFrame,
) -> pd.DataFrame:
    """Map curated match `winner_id`/`loser_id` (4-char `atp_id`) to integer `player_id`.

    When `players_cleaned` has no populated `atp_id` values (raw Sackmann / WTA
    input), returns `matches_raw` unchanged. Otherwise translates every `atp_id`
    to its canonical integer `player_id`, still accepting numeric Sackmann IDs
    for players without an `atp_id`.
    """
    if matches_raw.empty or "atp_id" not in players_cleaned.columns:
        return matches_raw

    has_atp_id = players_cleaned["atp_id"].notna()
    if not has_atp_id.any():
        return matches_raw

    atp_to_pid: dict[str, int] = dict(
        zip(
            players_cleaned.loc[has_atp_id, "atp_id"].astype(str).tolist(),
            players_cleaned.loc[has_atp_id, "player_id"].astype(int).tolist(),
            strict=True,
        )
    )

    resolved = matches_raw.copy()
    for col in ("winner_id", "loser_id"):
        if col not in resolved.columns:
            continue
        mapped_ids: list[int | None] = []
        unknown: list[str] = []
        for raw_val in resolved[col].tolist():
            if raw_val is None or pd.isna(raw_val):
                mapped_ids.append(None)
                continue
            text = re.sub(r"\.0$", "", str(raw_val).strip())
            if not text:
                mapped_ids.append(None)
                continue
            pid = atp_to_pid.get(text)
            if pid is not None:
                mapped_ids.append(pid)
                continue
            if re.fullmatch(r"-?\d+", text):
                mapped_ids.append(int(text))
                continue
            unknown.append(text)
            mapped_ids.append(None)

        if unknown:
            sample = sorted(set(unknown))[:5]
            raise ValueError(
                f"Found {len(unknown)} unmapped curated {col} value(s) absent from "
                f"players.atp_id: {sample}"
            )
        resolved[col] = pd.array(mapped_ids, dtype="Int64")

    return resolved


def prepare_tour_data(
    raw_dir: Path,
    tour: str = "atp",
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    tml_dir: Path | None = None,
    tml_years: Sequence[int] | None = None,
) -> PreparedTourData:
    """Read and clean raw players, tournaments, and matches for a tour.

    When `tml_years` is provided (ATP only), `<tml_dir>/<year>.csv` replaces the
    corresponding Sackmann `atp_matches_<year>.csv` file via `adapt_tml_matches()`,
    normalizing tournament levels/dates/rounds and cross-walking TML ATP player
    IDs to Sackmann integer IDs.
    """
    normalized_tour = normalize_tour(tour)
    players_path = raw_dir / normalized_tour / f"{normalized_tour}_players.csv"

    tml_override_map = _resolve_tml_override_files(
        raw_dir,
        normalized_tour,
        tml_dir=tml_dir,
        tml_years=tml_years,
        start_year=start_year,
        end_year=end_year,
    )
    tml_year_set = set(tml_override_map.keys())

    sackmann_by_year = [
        (year, path)
        for year, path in _discover_match_files_by_year(
            raw_dir,
            normalized_tour,
            start_year=start_year,
            end_year=end_year,
        )
        if year not in tml_year_set
    ]
    if not sackmann_by_year and not tml_override_map:
        tour_dir = raw_dir / normalized_tour
        raise FileNotFoundError(
            f"No match CSV files found for tour={normalized_tour!r} in {tour_dir} "
            f"(start_year={start_year}, end_year={end_year})."
        )

    players_raw = read_raw_players(players_path)

    match_frames: list[pd.DataFrame] = []
    if sackmann_by_year:
        match_frames.append(read_raw_matches([path for _, path in sackmann_by_year]))

    tml_files: tuple[Path, ...] = ()
    tml_synthetic_count = 0
    if tml_override_map:
        tml_files = tuple(tml_override_map[y] for y in sorted(tml_override_map))
        tml_raw = read_raw_matches(tml_files)
        active_counts = _count_sackmann_player_matches(
            raw_dir,
            normalized_tour,
            exclude_years=tml_year_set,
        )
        adapted = adapt_tml_matches(
            tml_raw,
            players_raw,
            active_match_counts=active_counts,
        )
        match_frames.append(adapted.matches)
        if not adapted.synthetic_players.empty:
            tml_synthetic_count = len(adapted.synthetic_players)
            players_raw = pd.concat(
                [players_raw, adapted.synthetic_players],
                ignore_index=True,
            )
            logger.info(
                "Synthesized %d new debutant player row(s) from TML %s.",
                tml_synthetic_count,
                sorted(tml_year_set),
            )

    matches_raw = (
        match_frames[0]
        if len(match_frames) == 1
        else pd.concat(match_frames, ignore_index=True)
    )

    players = clean_players(players_raw, tour=normalized_tour)
    matches_for_cleaning = _resolve_curated_match_player_ids(matches_raw, players)
    tournaments = extract_tournaments(matches_for_cleaning, tour=normalized_tour)
    matches = clean_matches(matches_for_cleaning, tour=normalized_tour)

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

    combined_files = tuple(
        path
        for _, path in sorted(
            [*sackmann_by_year, *tml_override_map.items()],
            key=lambda item: item[0],
        )
    )

    return PreparedTourData(
        tour=normalized_tour,
        match_files=combined_files,
        players=players,
        tournaments=tournaments,
        matches=matches,
        stat_anomaly_uids=anomaly_uids,
        completion_status_counts=status_counts,
        tml_files=tml_files,
        tml_synthetic_players=tml_synthetic_count,
    )


def load_prepared_data(
    conn: psycopg.Connection,
    prepared: PreparedTourData,
    *,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    replace_seasons: Sequence[int] | None = None,
    replace_tour: bool = False,
) -> LoadWriteResult:
    """Load cleaned players, tournaments, and matches atomically in FK order.

    When `replace_tour` is True, stale `matches`, orphaned `tournaments`, and
    obsolete `players` (e.g. collapsed duplicate IDs) for `prepared.tour` absent
    from `prepared` are pruned atomically inside the same transaction.
    When `replace_seasons` is provided instead, pruning is scoped to those
    `(tour, season)` buckets only. Re-running with identical input deletes and
    updates 0 rows.
    """
    seasons_to_replace = sorted(set(int(s) for s in replace_seasons)) if replace_seasons else []
    if replace_tour and seasons_to_replace:
        raise ValueError("replace_tour cannot be combined with replace_seasons.")

    if seasons_to_replace:
        prepared_seasons = set(prepared.tournaments["season"].dropna().astype(int).tolist())
        missing_seasons = [s for s in seasons_to_replace if s not in prepared_seasons]
        if missing_seasons:
            raise ValueError(
                f"replace_seasons {missing_seasons} not present in prepared data "
                f"(available: {sorted(prepared_seasons)[:5]}..{sorted(prepared_seasons)[-5:] if prepared_seasons else []})."
            )

    if ensure_schema:
        apply_schema(conn, schema_path=schema_path)

    players_deleted = 0
    matches_deleted = 0
    tournaments_deleted = 0

    with conn.transaction():
        if replace_tour:
            keep_pids = prepared.players["player_id"].dropna().astype(int).tolist()
            with conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS pg_temp._keep_player_ids")
                cur.execute(
                    "CREATE TEMP TABLE _keep_player_ids (player_id INTEGER PRIMARY KEY) ON COMMIT DROP"
                )
                with cur.copy("COPY _keep_player_ids (player_id) FROM STDIN") as copy:
                    for pid in keep_pids:
                        copy.write_row((pid,))
                # Clear atp_id on obsolete players about to be pruned so unique (tour, atp_id) cannot collide.
                cur.execute(
                    """
                    UPDATE players AS p
                    SET atp_id = NULL
                    WHERE p.tour = %s
                      AND p.atp_id IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1
                          FROM _keep_player_ids AS k
                          WHERE k.player_id = p.player_id
                      )
                    """,
                    (prepared.tour,),
                )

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

        if replace_tour or seasons_to_replace:
            if replace_tour:
                keep_uids = prepared.matches["match_uid"].astype(str).tolist()
            else:
                season_tourney_ids = set(
                    prepared.tournaments.loc[
                        prepared.tournaments["season"].isin(seasons_to_replace),
                        "tourney_id",
                    ]
                    .astype(str)
                    .tolist()
                )
                keep_uids = (
                    prepared.matches.loc[
                        prepared.matches["tourney_id"].astype(str).isin(season_tourney_ids),
                        "match_uid",
                    ]
                    .astype(str)
                    .tolist()
                )
            with conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS pg_temp._keep_match_uids")
                cur.execute(
                    "CREATE TEMP TABLE _keep_match_uids (match_uid TEXT PRIMARY KEY) ON COMMIT DROP"
                )
                with cur.copy("COPY _keep_match_uids (match_uid) FROM STDIN") as copy:
                    for uid in keep_uids:
                        copy.write_row((uid,))
                if replace_tour:
                    cur.execute(
                        """
                        DELETE FROM matches AS m
                        WHERE m.tour = %s
                          AND NOT EXISTS (
                              SELECT 1
                              FROM _keep_match_uids AS k
                              WHERE k.match_uid = m.match_uid
                          )
                        """,
                        (prepared.tour,),
                    )
                else:
                    cur.execute(
                        """
                        DELETE FROM matches AS m
                        USING tournaments AS t
                        WHERE m.tour = t.tour
                          AND m.tourney_id = t.tourney_id
                          AND m.tour = %s
                          AND t.season = ANY(%s)
                          AND NOT EXISTS (
                              SELECT 1
                              FROM _keep_match_uids AS k
                              WHERE k.match_uid = m.match_uid
                          )
                        """,
                        (prepared.tour, seasons_to_replace),
                    )
                matches_deleted = max(cur.rowcount, 0)

        matches_affected = upsert_dataframe(
            conn,
            "matches",
            prepared.matches,
            MATCHES_COLUMNS,
            conflict_columns=("match_uid",),
        )

        if replace_tour:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM tournaments AS t
                    WHERE t.tour = %s
                      AND NOT EXISTS (
                          SELECT 1
                          FROM matches AS m
                          WHERE m.tour = t.tour
                            AND m.tourney_id = t.tourney_id
                      )
                    """,
                    (prepared.tour,),
                )
                tournaments_deleted = max(cur.rowcount, 0)

                cur.execute(
                    """
                    DELETE FROM players AS p
                    WHERE p.tour = %s
                      AND NOT EXISTS (
                          SELECT 1
                          FROM _keep_player_ids AS k
                          WHERE k.player_id = p.player_id
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM matches AS m
                          WHERE m.tour = p.tour
                            AND (m.winner_id = p.player_id OR m.loser_id = p.player_id)
                      )
                    """,
                    (prepared.tour,),
                )
                players_deleted = max(cur.rowcount, 0)
        elif seasons_to_replace:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM tournaments AS t
                    WHERE t.tour = %s
                      AND t.season = ANY(%s)
                      AND NOT EXISTS (
                          SELECT 1
                          FROM matches AS m
                          WHERE m.tour = t.tour
                            AND m.tourney_id = t.tourney_id
                      )
                    """,
                    (prepared.tour, seasons_to_replace),
                )
                tournaments_deleted = max(cur.rowcount, 0)

    return LoadWriteResult(
        players_affected=players_affected,
        tournaments_affected=tournaments_affected,
        matches_affected=matches_affected,
        players_deleted=players_deleted,
        tournaments_deleted=tournaments_deleted,
        matches_deleted=matches_deleted,
    )


def load_tour(
    conn: psycopg.Connection | None,
    raw_dir: Path,
    tour: str = "atp",
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    tml_dir: Path | None = None,
    tml_years: Sequence[int] | None = None,
    replace_seasons: Sequence[int] | None = None,
    replace_tour: bool = False,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    dry_run: bool = False,
) -> LoadSummary:
    """End-to-end helper: read, clean, and (unless dry_run) bulk-upsert a tour."""
    if replace_tour and (start_year is not None or end_year is not None):
        raise ValueError("replace_tour cannot be combined with start_year or end_year filters.")
    if replace_tour and replace_seasons:
        raise ValueError("replace_tour cannot be combined with replace_seasons.")

    started = time.perf_counter()
    prepared = prepare_tour_data(
        raw_dir,
        tour=tour,
        start_year=start_year,
        end_year=end_year,
        tml_dir=tml_dir,
        tml_years=tml_years,
    )

    if dry_run:
        if replace_seasons:
            prepared_seasons = set(prepared.tournaments["season"].dropna().astype(int).tolist())
            missing_seasons = [s for s in sorted(set(int(x) for x in replace_seasons)) if s not in prepared_seasons]
            if missing_seasons:
                raise ValueError(
                    f"replace_seasons {missing_seasons} not present in prepared data."
                )
        write_result = LoadWriteResult(0, 0, 0, 0, 0, 0)
    else:
        if conn is None:
            raise ValueError("conn is required when dry_run is False.")
        write_result = load_prepared_data(
            conn,
            prepared,
            ensure_schema=ensure_schema,
            schema_path=schema_path,
            replace_seasons=replace_seasons,
            replace_tour=replace_tour,
        )

    elapsed = time.perf_counter() - started
    return LoadSummary(
        tour=prepared.tour,
        match_files=len(prepared.match_files),
        players_prepared=len(prepared.players),
        players_affected=write_result.players_affected,
        tournaments_prepared=len(prepared.tournaments),
        tournaments_affected=write_result.tournaments_affected,
        matches_prepared=len(prepared.matches),
        matches_affected=write_result.matches_affected,
        stat_anomalies=len(prepared.stat_anomaly_uids),
        stat_anomaly_sample=prepared.stat_anomaly_uids[:5],
        completion_status_counts=prepared.completion_status_counts,
        elapsed_seconds=elapsed,
        dry_run=dry_run,
        tml_files=len(prepared.tml_files),
        tml_synthetic_players=prepared.tml_synthetic_players,
        players_deleted=write_result.players_deleted,
        tournaments_deleted=write_result.tournaments_deleted,
        matches_deleted=write_result.matches_deleted,
    )
