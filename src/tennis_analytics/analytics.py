"""Read-only PostgreSQL query and formatting helpers for player, H2H, and Elo analytics.

Keeps all SQL queries and view-orientation logic cleanly separated from the
Streamlit presentation layer so every query and transformation can be tested
directly with pytest.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
import psycopg

from tennis_analytics.cleaning import normalize_tour

SURFACE_ORDER: tuple[str, ...] = ("All", "Hard", "Clay", "Grass", "Carpet", "Unknown")
INACTIVE_PLAYER_DAYS = 365

TOURNEY_LEVEL_LABELS: dict[str, str] = {
    "G": "Grand Slam",
    "M": "Masters 1000",
    "F": "Tour Finals",
    "A": "ATP 250 / 500",
    "O": "Olympics",
    "D": "Davis Cup",
}

# Valid court surfaces per tournament level (modern ATP + historical Carpet where it existed).
SURFACES_BY_TOURNEY_LEVEL: dict[str, tuple[str, ...]] = {
    "G": ("Hard", "Clay", "Grass"),
    "M": ("Hard", "Clay", "Carpet"),
    "A": ("Hard", "Clay", "Grass", "Carpet"),
    "F": ("Hard", "Carpet"),
    "O": ("Hard", "Clay", "Grass"),
    "D": ("Hard", "Clay", "Grass", "Carpet"),
}

HAND_LABELS: dict[str, str] = {
    "R": "Right-handed",
    "L": "Left-handed",
    "A": "Ambidextrous",
    "U": "Unknown",
}

# (column_name, human_label, group) for weighted serve & return rates in v_player_career_stats.
SERVE_RETURN_METRICS: tuple[tuple[str, str, str], ...] = (
    ("first_serve_in_pct", "1st Serve In %", "Serve"),
    ("first_serve_won_pct", "1st Serve Won %", "Serve"),
    ("second_serve_won_pct", "2nd Serve Won %", "Serve"),
    ("service_pts_won_pct", "Service Points Won %", "Serve"),
    ("bp_saved_pct", "Break Points Saved %", "Serve"),
    ("ace_rate", "Ace Rate %", "Serve"),
    ("df_rate", "Double Fault Rate %", "Serve"),
    ("return_pts_won_pct", "Return Points Won %", "Return"),
    ("return_1st_won_pct", "1st Serve Return Won %", "Return"),
    ("return_2nd_won_pct", "2nd Serve Return Won %", "Return"),
    ("bp_converted_pct", "Break Points Converted %", "Return"),
)

# Human-readable labels for all 38 ML features in `tennis_analytics.prediction.features`.
FEATURE_LABELS: dict[str, str] = {
    # Pre-match Elo & experience
    "overall_elo_diff": "Overall Elo gap",
    "surface_elo_diff": "Surface Elo gap",
    "blended_elo_diff": "Blended Elo gap (50/50)",
    "blended_elo_prob_centered": "Blended Elo win-prob edge",
    "log_matches_played_diff": "Career matches experience gap",
    "log_surface_matches_diff": "Surface experience gap",
    # Elo x tournament context interactions
    "blended_elo_diff_x_bo5": "Blended Elo × Best-of-5 boost",
    "blended_elo_diff_x_slam": "Blended Elo × Grand Slam boost",
    "surface_elo_diff_x_clay": "Surface Elo × Clay boost",
    "surface_elo_diff_x_grass": "Surface Elo × Grass boost",
    # Pre-match ranking & points
    "log_rank_diff": "ATP ranking advantage",
    "log_rank_points_diff": "ATP ranking points gap",
    "unranked_diff": "Ranked vs. unranked indicator",
    # Rolling recent form
    "form_win_rate_10_diff": "Recent win rate (last 10)",
    "form_win_rate_25_diff": "Recent win rate (last 25)",
    "surface_form_win_rate_15_diff": "Surface win rate (last 15)",
    # Rolling serve & return
    "rolling_service_pts_won_diff": "Rolling service points won (20)",
    "rolling_return_pts_won_diff": "Rolling return points won (20)",
    "rolling_ace_rate_diff": "Rolling ace rate (20)",
    "rolling_df_rate_diff": "Rolling double-fault rate (20)",
    "rolling_first_serve_won_diff": "Rolling 1st-serve won % (20)",
    "rolling_bp_saved_diff": "Rolling break points saved % (20)",
    "rolling_bp_converted_diff": "Rolling break points converted % (20)",
    # Head-to-head
    "h2h_win_diff": "Head-to-head net wins",
    "h2h_smoothed_rate_diff": "Head-to-head win rate",
    "h2h_surface_win_diff": "Surface head-to-head net wins",
    # Player profile
    "age_diff": "Age difference",
    "height_diff": "Height difference",
    "lefty_diff": "Left-handed matchup edge",
    # Fatigue, rest & layoff
    "log_days_since_prev_tourney_diff": "Days since previous tournament",
    "long_layoff_diff": "Long layoff (>180 days) gap",
    "tourney_matches_played_diff": "In-tournament matches played",
    "tourney_minutes_played_diff": "In-tournament court minutes",
    "recent_matches_14d_diff": "Recent match load (14 days)",
    # Tournament context (LightGBM)
    "is_best_of_5": "Best-of-5 format context",
    "surface_code": "Court surface context",
    "tourney_level_code": "Tournament level context",
    "draw_size": "Tournament draw size",
}

PLAYER_CAREER_COLUMNS: tuple[str, ...] = (
    "tour",
    "player_id",
    "player_name",
    "hand",
    "ioc",
    "height_cm",
    "birth_year",
    "surface",
    "matches_played",
    "wins",
    "losses",
    "win_pct",
    "walkovers_won",
    "walkovers_lost",
    "titles",
    "finals_reached",
    "matches_with_stats",
    "ace_rate",
    "df_rate",
    "first_serve_in_pct",
    "first_serve_won_pct",
    "second_serve_won_pct",
    "service_pts_won_pct",
    "bp_saved_pct",
    "return_pts_won_pct",
    "return_1st_won_pct",
    "return_2nd_won_pct",
    "bp_converted_pct",
    "first_match_date",
    "last_match_date",
)

H2H_SUMMARY_COLUMNS: tuple[str, ...] = (
    "tour",
    "player_a_id",
    "player_a_name",
    "player_b_id",
    "player_b_name",
    "surface",
    "matches_played",
    "player_a_wins",
    "player_b_wins",
    "player_a_win_pct",
    "walkovers",
    "finals_played",
    "player_a_finals_wins",
    "player_b_finals_wins",
    "first_match_date",
    "last_match_date",
)


@dataclass(frozen=True, slots=True)
class TourOverview:
    """High-level summary of loaded data for a tour."""

    tour: str
    total_matches: int
    total_players: int
    total_tournaments: int
    min_season: int | None
    max_season: int | None
    latest_tourney_date: date | None
    has_match_elo: bool


def format_feature_label(feature: str) -> str:
    """Return a clean human-readable label for a model feature name."""
    if feature in FEATURE_LABELS:
        return FEATURE_LABELS[feature]
    return feature.replace("_", " ").strip().capitalize()


def format_tourney_level(level: str | None) -> str:
    """Return a display label for a tournament level code."""
    if not level:
        return "Other"
    code = level.strip().upper()
    return TOURNEY_LEVEL_LABELS.get(code, code)


def format_hand(hand: str | None) -> str:
    """Return a display label for a player's handedness code."""
    if not hand:
        return "Unknown"
    return HAND_LABELS.get(hand.strip().upper(), hand)


def _coerce_optional_date(value: object) -> date | None:
    """Convert a `date` or pandas Timestamp to `datetime.date`, or `None` when missing."""
    if value is None or pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.Timestamp(value).date()


def is_player_inactive(
    last_match_date: object,
    reference_date: object,
    *,
    threshold_days: int = INACTIVE_PLAYER_DAYS,
) -> bool:
    """Return True when a player has no tour match within `threshold_days` of `reference_date`."""
    last_dt = _coerce_optional_date(last_match_date)
    ref_dt = _coerce_optional_date(reference_date)
    if last_dt is None or ref_dt is None:
        return False
    return (ref_dt - last_dt).days > threshold_days


def format_month_year(value: object) -> str:
    """Format a date-like value as `'Nov 2024'`, or `'—'` when missing."""
    dt = _coerce_optional_date(value)
    return "—" if dt is None else dt.strftime("%b %Y")


def default_best_of_for_level(tourney_level: str | None) -> int:
    """Return modern ATP match format (`5` for Grand Slams `'G'`, `3` for all other levels)."""
    if tourney_level and tourney_level.strip().upper() == "G":
        return 5
    return 3


def allowed_surfaces_for_level(tourney_level: str | None) -> tuple[str, ...]:
    """Return valid court surfaces for a tournament level (including historical Carpet where used)."""
    if not tourney_level:
        return ("Hard", "Clay", "Grass", "Carpet")
    return SURFACES_BY_TOURNEY_LEVEL.get(
        tourney_level.strip().upper(),
        ("Hard", "Clay", "Grass", "Carpet"),
    )


def sort_surface_rows(
    df: pd.DataFrame,
    *,
    surface_col: str = "surface",
) -> pd.DataFrame:
    """Order surface summary rows as All, Hard, Clay, Grass, Carpet, Unknown, then others."""
    if df.empty or surface_col not in df.columns:
        return df.copy()

    order_map = {name: idx for idx, name in enumerate(SURFACE_ORDER)}
    ordered = df.copy()
    ordered["_surface_rank"] = (
        ordered[surface_col].map(order_map).fillna(len(SURFACE_ORDER)).astype(int)
    )
    ordered = (
        ordered.sort_values(
            by=["_surface_rank", surface_col],
            ascending=[True, True],
            kind="mergesort",
        )
        .drop(columns=["_surface_rank"])
        .reset_index(drop=True)
    )
    return ordered


def build_player_display_labels(directory: pd.DataFrame) -> pd.Series:
    """Build crisp dropdown labels, disambiguating duplicate names with IOC and player_id."""
    if directory.empty:
        return pd.Series(dtype="object")

    names = directory["player_name"].fillna("").astype(str).str.strip()
    ids = directory["player_id"].astype(int)
    iocs = (
        directory["ioc"].fillna("").astype(str).str.strip()
        if "ioc" in directory.columns
        else pd.Series([""] * len(directory), index=directory.index)
    )

    resolved_names = [
        name if name else f"Player #{pid}"
        for name, pid in zip(names.tolist(), ids.tolist(), strict=True)
    ]
    counts: dict[str, int] = {}
    for name in resolved_names:
        counts[name] = counts.get(name, 0) + 1

    labels: list[str] = []
    for name, pid, ioc in zip(resolved_names, ids.tolist(), iocs.tolist(), strict=True):
        if counts[name] > 1:
            suffix = f"{ioc}, #{pid}" if ioc else f"#{pid}"
            labels.append(f"{name} ({suffix})")
        else:
            labels.append(name)

    return pd.Series(labels, index=directory.index, dtype="object")


def orient_head_to_head_summary(
    df: pd.DataFrame,
    player_a_id: int,
    player_b_id: int,
) -> pd.DataFrame:
    """Orient canonical `v_head_to_head` rows so `player_a_*` matches `player_a_id`."""
    if player_a_id == player_b_id:
        raise ValueError("Head-to-head requires two distinct player IDs.")

    if df.empty:
        return pd.DataFrame(columns=list(H2H_SUMMARY_COLUMNS))

    oriented = df.copy()
    if player_a_id > player_b_id:
        oriented["player_a_id"], oriented["player_b_id"] = (
            df["player_b_id"].to_numpy(),
            df["player_a_id"].to_numpy(),
        )
        oriented["player_a_name"], oriented["player_b_name"] = (
            df["player_b_name"].to_numpy(),
            df["player_a_name"].to_numpy(),
        )
        oriented["player_a_wins"], oriented["player_b_wins"] = (
            df["player_b_wins"].to_numpy(),
            df["player_a_wins"].to_numpy(),
        )
        oriented["player_a_finals_wins"], oriented["player_b_finals_wins"] = (
            df["player_b_finals_wins"].to_numpy(),
            df["player_a_finals_wins"].to_numpy(),
        )
        oriented["player_a_win_pct"] = oriented["player_a_win_pct"].map(
            lambda v: None if pd.isna(v) else 1.0 - float(v)
        )

    return sort_surface_rows(oriented, surface_col="surface")


def _query_dataframe(
    conn: psycopg.Connection,
    query: str,
    params: tuple[object, ...] = (),
) -> pd.DataFrame:
    """Execute a read-only SQL query and return the results as a pandas DataFrame."""
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
        columns = [desc.name for desc in cur.description] if cur.description else []
    return pd.DataFrame(rows, columns=columns)


_FETCH_AVAILABLE_TOURS_SQL = """
SELECT DISTINCT tour
FROM matches
ORDER BY tour ASC
"""

_FETCH_TOUR_OVERVIEW_SQL = """
WITH match_stats AS (
    SELECT
        COUNT(*)::INTEGER AS total_matches,
        COUNT(DISTINCT tourney_id)::INTEGER AS total_tournaments
    FROM matches
    WHERE tour = %s
),
player_stats AS (
    SELECT COUNT(DISTINCT player_id)::INTEGER AS total_players
    FROM (
        SELECT winner_id AS player_id FROM matches WHERE tour = %s
        UNION
        SELECT loser_id AS player_id FROM matches WHERE tour = %s
    ) AS p
),
season_stats AS (
    SELECT
        MIN(season)::INTEGER AS min_season,
        MAX(season)::INTEGER AS max_season,
        MAX(tourney_date) AS latest_tourney_date
    FROM tournaments
    WHERE tour = %s
),
elo_stats AS (
    SELECT EXISTS (
        SELECT 1 FROM match_elo WHERE tour = %s LIMIT 1
    ) AS has_match_elo
)
SELECT
    ms.total_matches,
    ps.total_players,
    ms.total_tournaments,
    ss.min_season,
    ss.max_season,
    ss.latest_tourney_date,
    es.has_match_elo
FROM match_stats AS ms
CROSS JOIN player_stats AS ps
CROSS JOIN season_stats AS ss
CROSS JOIN elo_stats AS es
"""

_FETCH_PLAYER_DIRECTORY_CAREER_SQL = """
SELECT
    player_id,
    player_name,
    hand,
    ioc,
    height_cm,
    birth_year,
    matches_played,
    wins,
    losses,
    win_pct,
    titles,
    finals_reached,
    first_match_date,
    last_match_date
FROM v_player_career_stats
WHERE tour = %s
  AND surface = 'All'
  AND matches_played >= %s
"""

_FETCH_PLAYER_DIRECTORY_ELO_SQL = """
WITH elo_rows AS MATERIALIZED (
    SELECT
        v.player_id,
        t.tourney_date,
        m.tourney_id,
        CASE m.round
            WHEN 'ER'   THEN 10
            WHEN 'R128' THEN 20
            WHEN 'R64'  THEN 30
            WHEN 'R32'  THEN 40
            WHEN 'R16'  THEN 50
            WHEN 'RR'   THEN 55
            WHEN 'QF'   THEN 60
            WHEN 'SF'   THEN 70
            WHEN 'BR'   THEN 80
            WHEN 'F'    THEN 90
            ELSE 10000
        END AS round_order,
        m.match_num,
        v.elo_after
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour AND t.tourney_id = m.tourney_id
    JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    CROSS JOIN LATERAL (
        VALUES
            (m.winner_id, e.winner_elo_after),
            (m.loser_id, e.loser_elo_after)
    ) AS v(player_id, elo_after)
    WHERE m.tour = %s
),
latest_elo AS (
    SELECT DISTINCT ON (player_id)
        player_id,
        elo_after AS current_elo
    FROM elo_rows
    ORDER BY player_id, tourney_date DESC, tourney_id DESC, round_order DESC, match_num DESC
),
peak_elo AS (
    SELECT
        player_id,
        MAX(elo_after) AS peak_elo
    FROM elo_rows
    GROUP BY player_id
)
SELECT
    le.player_id,
    le.current_elo,
    pe.peak_elo
FROM latest_elo AS le
JOIN peak_elo AS pe
    ON pe.player_id = le.player_id
"""

_FETCH_PLAYER_CAREER_STATS_SQL = """
SELECT
    tour,
    player_id,
    player_name,
    hand,
    ioc,
    height_cm,
    birth_year,
    surface,
    matches_played,
    wins,
    losses,
    win_pct,
    walkovers_won,
    walkovers_lost,
    titles,
    finals_reached,
    matches_with_stats,
    ace_rate,
    df_rate,
    first_serve_in_pct,
    first_serve_won_pct,
    second_serve_won_pct,
    service_pts_won_pct,
    bp_saved_pct,
    return_pts_won_pct,
    return_1st_won_pct,
    return_2nd_won_pct,
    bp_converted_pct,
    first_match_date,
    last_match_date
FROM v_player_career_stats
WHERE tour = %s
  AND player_id = %s
"""

_FETCH_PLAYER_ELO_HISTORY_SQL = """
WITH player_matches AS (
    SELECT
        m.match_uid,
        m.tourney_id,
        m.season,
        m.tourney_date,
        m.tourney_name,
        m.surface,
        m.tourney_level,
        m.round,
        m.round_order,
        m.match_num,
        m.best_of,
        m.score,
        m.completion_status,
        m.minutes,
        m.is_upset,
        'W'::TEXT AS result,
        m.winner_rank AS player_rank,
        m.loser_id AS opponent_id,
        m.loser_name AS opponent_name,
        m.loser_rank AS opponent_rank,
        e.elo_updated,
        e.winner_elo_before AS elo_before,
        e.winner_elo_after AS elo_after,
        e.winner_surface_elo_before AS surface_elo_before,
        e.winner_surface_elo_after AS surface_elo_after
    FROM v_match_details AS m
    LEFT JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND m.winner_id = %s

    UNION ALL

    SELECT
        m.match_uid,
        m.tourney_id,
        m.season,
        m.tourney_date,
        m.tourney_name,
        m.surface,
        m.tourney_level,
        m.round,
        m.round_order,
        m.match_num,
        m.best_of,
        m.score,
        m.completion_status,
        m.minutes,
        m.is_upset,
        'L'::TEXT AS result,
        m.loser_rank AS player_rank,
        m.winner_id AS opponent_id,
        m.winner_name AS opponent_name,
        m.winner_rank AS opponent_rank,
        e.elo_updated,
        e.loser_elo_before AS elo_before,
        e.loser_elo_after AS elo_after,
        e.loser_surface_elo_before AS surface_elo_before,
        e.loser_surface_elo_after AS surface_elo_after
    FROM v_match_details AS m
    LEFT JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND m.loser_id = %s
)
SELECT *
FROM player_matches
ORDER BY tourney_date ASC, tourney_id ASC, round_order ASC NULLS LAST, match_num ASC
"""

_FETCH_H2H_SUMMARY_SQL = """
SELECT
    tour,
    player_a_id,
    player_a_name,
    player_b_id,
    player_b_name,
    surface,
    matches_played,
    player_a_wins,
    player_b_wins,
    player_a_win_pct,
    walkovers,
    finals_played,
    player_a_finals_wins,
    player_b_finals_wins,
    first_match_date,
    last_match_date
FROM v_head_to_head
WHERE tour = %s
  AND player_a_id = %s
  AND player_b_id = %s
"""

_FETCH_H2H_MATCHES_SQL = """
WITH rivalry_matches AS (
    SELECT
        m.match_uid,
        m.tourney_id,
        m.season,
        m.tourney_date,
        m.tourney_name,
        m.surface,
        m.tourney_level,
        m.round,
        m.round_order,
        m.match_num,
        m.best_of,
        m.score,
        m.completion_status,
        m.minutes,
        m.is_upset,
        m.winner_id,
        m.winner_name,
        m.loser_id,
        m.loser_name,
        TRUE AS player_a_won,
        m.winner_rank AS player_a_rank,
        m.loser_rank AS player_b_rank,
        e.winner_elo_before AS player_a_elo_before,
        e.loser_elo_before AS player_b_elo_before,
        e.winner_elo_after AS player_a_elo_after,
        e.loser_elo_after AS player_b_elo_after,
        e.winner_surface_elo_before AS player_a_surface_elo_before,
        e.loser_surface_elo_before AS player_b_surface_elo_before
    FROM v_match_details AS m
    LEFT JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND m.winner_id = %s
      AND m.loser_id = %s

    UNION ALL

    SELECT
        m.match_uid,
        m.tourney_id,
        m.season,
        m.tourney_date,
        m.tourney_name,
        m.surface,
        m.tourney_level,
        m.round,
        m.round_order,
        m.match_num,
        m.best_of,
        m.score,
        m.completion_status,
        m.minutes,
        m.is_upset,
        m.winner_id,
        m.winner_name,
        m.loser_id,
        m.loser_name,
        FALSE AS player_a_won,
        m.loser_rank AS player_a_rank,
        m.winner_rank AS player_b_rank,
        e.loser_elo_before AS player_a_elo_before,
        e.winner_elo_before AS player_b_elo_before,
        e.loser_elo_after AS player_a_elo_after,
        e.winner_elo_after AS player_b_elo_after,
        e.loser_surface_elo_before AS player_a_surface_elo_before,
        e.winner_surface_elo_before AS player_b_surface_elo_before
    FROM v_match_details AS m
    LEFT JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND m.winner_id = %s
      AND m.loser_id = %s
)
SELECT *
FROM rivalry_matches
ORDER BY tourney_date ASC, tourney_id ASC, round_order ASC NULLS LAST, match_num ASC
"""


def fetch_available_tours(conn: psycopg.Connection) -> list[str]:
    """Return distinct tours present in `matches`, ordered alphabetically."""
    with conn.cursor() as cur:
        cur.execute(_FETCH_AVAILABLE_TOURS_SQL)
        return [str(row[0]) for row in cur.fetchall()]


def fetch_tour_overview(
    conn: psycopg.Connection,
    *,
    tour: str = "atp",
) -> TourOverview:
    """Return high-level match, player, tournament, season, and Elo availability stats."""
    normalized_tour = normalize_tour(tour)
    with conn.cursor() as cur:
        cur.execute(
            _FETCH_TOUR_OVERVIEW_SQL,
            (
                normalized_tour,
                normalized_tour,
                normalized_tour,
                normalized_tour,
                normalized_tour,
            ),
        )
        row = cur.fetchone()

    if row is None:
        return TourOverview(
            tour=normalized_tour,
            total_matches=0,
            total_players=0,
            total_tournaments=0,
            min_season=None,
            max_season=None,
            latest_tourney_date=None,
            has_match_elo=False,
        )

    return TourOverview(
        tour=normalized_tour,
        total_matches=int(row[0]),
        total_players=int(row[1]),
        total_tournaments=int(row[2]),
        min_season=int(row[3]) if row[3] is not None else None,
        max_season=int(row[4]) if row[4] is not None else None,
        latest_tourney_date=row[5],
        has_match_elo=bool(row[6]),
    )


def fetch_player_directory(
    conn: psycopg.Connection,
    *,
    tour: str = "atp",
    min_matches: int = 1,
) -> pd.DataFrame:
    """Fetch players with career records and current/peak Elo, ordered by peak Elo."""
    if min_matches < 0:
        raise ValueError(f"min_matches must be non-negative, got {min_matches!r}.")
    normalized_tour = normalize_tour(tour)
    career_df = _query_dataframe(
        conn,
        _FETCH_PLAYER_DIRECTORY_CAREER_SQL,
        (normalized_tour, min_matches),
    )
    if career_df.empty:
        career_df["current_elo"] = pd.Series(dtype="float64")
        career_df["peak_elo"] = pd.Series(dtype="float64")
        career_df["display_label"] = pd.Series(dtype="object")
        return career_df

    elo_df = _query_dataframe(
        conn,
        _FETCH_PLAYER_DIRECTORY_ELO_SQL,
        (normalized_tour,),
    )
    df = career_df.merge(elo_df, on="player_id", how="left")
    df = df.sort_values(
        by=["peak_elo", "matches_played", "player_name"],
        ascending=[False, False, True],
        na_position="last",
        kind="mergesort",
    ).reset_index(drop=True)
    df["display_label"] = build_player_display_labels(df)
    return df


def fetch_player_career_stats(
    conn: psycopg.Connection,
    player_id: int,
    *,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch overall ('All') and per-surface career statistics for one player."""
    normalized_tour = normalize_tour(tour)
    df = _query_dataframe(
        conn,
        _FETCH_PLAYER_CAREER_STATS_SQL,
        (normalized_tour, int(player_id)),
    )
    return sort_surface_rows(df, surface_col="surface")


def fetch_player_elo_history(
    conn: psycopg.Connection,
    player_id: int,
    *,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch chronological match log and overall/surface Elo trajectory for one player."""
    normalized_tour = normalize_tour(tour)
    pid = int(player_id)
    return _query_dataframe(
        conn,
        _FETCH_PLAYER_ELO_HISTORY_SQL,
        (normalized_tour, pid, normalized_tour, pid),
    )


def fetch_head_to_head_summary(
    conn: psycopg.Connection,
    player_a_id: int,
    player_b_id: int,
    *,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch overall and per-surface head-to-head stats oriented to `(player_a_id, player_b_id)`."""
    pid_a = int(player_a_id)
    pid_b = int(player_b_id)
    if pid_a == pid_b:
        raise ValueError("Head-to-head requires two distinct player IDs.")

    normalized_tour = normalize_tour(tour)
    canon_a, canon_b = (pid_a, pid_b) if pid_a < pid_b else (pid_b, pid_a)
    raw = _query_dataframe(
        conn,
        _FETCH_H2H_SUMMARY_SQL,
        (normalized_tour, canon_a, canon_b),
    )
    return orient_head_to_head_summary(raw, pid_a, pid_b)


def fetch_head_to_head_matches(
    conn: psycopg.Connection,
    player_a_id: int,
    player_b_id: int,
    *,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch chronological rivalry match log oriented to `(player_a_id, player_b_id)`."""
    pid_a = int(player_a_id)
    pid_b = int(player_b_id)
    if pid_a == pid_b:
        raise ValueError("Head-to-head requires two distinct player IDs.")

    normalized_tour = normalize_tour(tour)
    return _query_dataframe(
        conn,
        _FETCH_H2H_MATCHES_SQL,
        (normalized_tour, pid_a, pid_b, normalized_tour, pid_b, pid_a),
    )
