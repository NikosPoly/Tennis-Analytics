"""Strictly leakage-free historical matchup prediction and real match replay.

Provides two chronological evaluation & exploration modes sharing the exact same
`PlayerStateTracker`, `compute_pair_features()`, and `score_match_snapshots()`
path as live inference and model training:

1. `predict_match_as_of`: Rewinds both players strictly to matches with
   `tourney_date < as_of_date`, reconstructing historical Elo, rankings, age,
   rolling form/serve/return stats, H2H, and layoff state without future leakage.
2. `replay_historical_match`: Replays an actual played match from PostgreSQL (or
   an in-memory DataFrame) using strict chronological tuple order
   `(tourney_date, tourney_id, round_order, match_num) < target_key` — including
   earlier rounds inside the same tournament — guaranteeing bit-for-bit parity
   with `build_feature_dataset()` while comparing ML vs. Blended Elo against the
   real outcome and evaluation split (`train` / `val` / unseen `test`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.cleaning import normalize_tour
from tennis_analytics.db import (
    ROUND_ORDER,
    UNKNOWN_ROUND_SORT_KEY,
    get_connection,
    query_dataframe,
    round_order_sql_case,
)
from tennis_analytics.elo import DEFAULT_ELO_CONFIG, sort_matches_chronologically
from tennis_analytics.metrics import binary_brier_score, binary_log_loss
from tennis_analytics.prediction.inference import (
    DEFAULT_DRAW_SIZE_BY_LEVEL,
    InferenceContext,
    MatchPrediction,
    PlayerProfile,
    load_player_profiles,
    normalize_indoor,
    normalize_surface,
    normalize_tourney_level,
    resolve_player_age,
    resolve_player_from_lookup,
    score_match_snapshots,
)
from tennis_analytics.prediction.modeling import (
    DEFAULT_SPLIT_CONFIG,
    SplitConfig,
    TrainedModelArtifact,
    load_model_artifact,
)
from tennis_analytics.prediction.state import (
    is_missing,
    opt_float,
    opt_int,
    opt_text,
    replay_player_state_tracker,
    to_date,
)

EVALUATION_SPLITS: tuple[str, ...] = (
    "burn_in",
    "train",
    "val",
    "test",
    "post_test",
)


@dataclass(frozen=True, slots=True)
class HistoricalMatchupPrediction:
    """Result of a strictly pre-date hypothetical matchup prediction."""

    prediction: MatchPrediction
    as_of_date: date
    evaluation_split: str
    split_config: SplitConfig
    player_a_matches_before: int
    player_b_matches_before: int
    player_a_surface_matches_before: int | None
    player_b_surface_matches_before: int | None
    player_a_rank: float | None
    player_b_rank: float | None
    player_a_age: float | None
    player_b_age: float | None
    player_a_last_match_date: date | None
    player_b_last_match_date: date | None
    prior_matches_replayed: int


@dataclass(frozen=True, slots=True)
class MatchReplayResult:
    """Strict pre-match replay and outcome verification for a real played match."""

    prediction: MatchPrediction
    match_uid: str
    tourney_id: str
    tourney_name: str
    season: int
    tourney_date: date
    round: str | None
    draw_size: int | None
    score: str | None
    completion_status: str
    minutes: int | None
    is_rated_match: bool
    winner_id: int
    winner_name: str
    loser_id: int
    loser_name: str
    actual_winner_is_player_a: bool
    evaluation_split: str
    split_config: SplitConfig
    ml_prob_actual_winner: float
    blended_elo_prob_actual_winner: float
    overall_elo_prob_actual_winner: float
    surface_elo_prob_actual_winner: float
    ml_correct: bool
    blended_elo_correct: bool
    ml_log_loss: float
    blended_elo_log_loss: float
    ml_brier_score: float
    blended_elo_brier_score: float
    player_a_rank: float | None
    player_b_rank: float | None
    player_a_age: float | None
    player_b_age: float | None
    player_a_matches_before: int
    player_b_matches_before: int
    player_a_surface_matches_before: int | None
    player_b_surface_matches_before: int | None
    player_a_tourney_matches_played: int
    player_b_tourney_matches_played: int
    player_a_tourney_minutes_played: float
    player_b_tourney_minutes_played: float
    prior_matches_replayed: int


def classify_evaluation_split(
    season: int,
    split_config: SplitConfig = DEFAULT_SPLIT_CONFIG,
) -> str:
    """Classify `season` relative to `split_config` (`burn_in`/`train`/`val`/`test`/`post_test`)."""
    if season < split_config.train_start:
        return "burn_in"
    if season <= split_config.train_end:
        return "train"
    if season < split_config.val_start:
        return "gap"
    if season <= split_config.val_end:
        return "val"
    if season < split_config.test_start:
        return "gap"
    if season <= split_config.test_end:
        return "test"
    return "post_test"


def _round_sort_key(round_code: object) -> int:
    text = opt_text(round_code)
    if text is None:
        return UNKNOWN_ROUND_SORT_KEY
    return ROUND_ORDER.get(text, UNKNOWN_ROUND_SORT_KEY)


_PAIR_HISTORY_SELECT_COLUMNS = f"""
    m.match_uid,
    m.tour,
    m.tourney_id,
    t.season,
    t.tourney_date,
    m.match_num,
    m.round,
    {round_order_sql_case("m.round")} AS round_order,
    t.surface,
    t.indoor,
    t.tourney_level,
    m.best_of,
    t.draw_size,
    m.completion_status,
    m.minutes,
    m.has_stat_anomaly,
    m.winner_id,
    m.loser_id,
    e.elo_updated,
    e.winner_elo_after,
    e.loser_elo_after,
    e.winner_matches_before,
    e.loser_matches_before,
    e.winner_surface_elo_after,
    e.loser_surface_elo_after,
    e.winner_surface_matches_before,
    e.loser_surface_matches_before,
    m.winner_rank,
    m.loser_rank,
    m.winner_rank_points,
    m.loser_rank_points,
    m.winner_age,
    m.loser_age,
    pw.height_cm AS winner_height_cm,
    pl.height_cm AS loser_height_cm,
    pw.hand AS winner_hand,
    pl.hand AS loser_hand,
    m.w_ace,
    m.w_df,
    m.w_svpt,
    m.w_1st_in,
    m.w_1st_won,
    m.w_2nd_won,
    m.w_bp_saved,
    m.w_bp_faced,
    m.l_ace,
    m.l_df,
    m.l_svpt,
    m.l_1st_in,
    m.l_1st_won,
    m.l_2nd_won,
    m.l_bp_saved,
    m.l_bp_faced
"""

_PAIR_HISTORY_FROM_JOINS = """
FROM matches AS m
JOIN tournaments AS t
    ON t.tour = m.tour
   AND t.tourney_id = m.tourney_id
JOIN match_elo AS e
    ON e.match_uid = m.match_uid
JOIN players AS pw
    ON pw.tour = m.tour
   AND pw.player_id = m.winner_id
JOIN players AS pl
    ON pl.tour = m.tour
   AND pl.player_id = m.loser_id
"""

# Disjoint two-branch UNION ALL hits both winner and loser indexes with zero duplicate H2H rows.
_FETCH_PAIR_MATCHES_BEFORE_DATE_SQL = f"""
WITH pair_matches AS (
    SELECT {_PAIR_HISTORY_SELECT_COLUMNS}
    {_PAIR_HISTORY_FROM_JOINS}
    WHERE m.tour = %s
      AND m.winner_id IN (%s, %s)
      AND t.tourney_date < %s

    UNION ALL

    SELECT {_PAIR_HISTORY_SELECT_COLUMNS}
    {_PAIR_HISTORY_FROM_JOINS}
    WHERE m.tour = %s
      AND m.loser_id IN (%s, %s)
      AND m.winner_id NOT IN (%s, %s)
      AND t.tourney_date < %s
)
SELECT *
FROM pair_matches
ORDER BY tourney_date ASC, tourney_id ASC, round_order ASC, match_num ASC
"""

_ROUND_ORDER_EXPR = round_order_sql_case("m.round")

_FETCH_PAIR_MATCHES_BEFORE_KEY_SQL = f"""
WITH pair_matches AS (
    SELECT {_PAIR_HISTORY_SELECT_COLUMNS}
    {_PAIR_HISTORY_FROM_JOINS}
    WHERE m.tour = %s
      AND m.winner_id IN (%s, %s)
      AND (t.tourney_date, m.tourney_id, {_ROUND_ORDER_EXPR}, m.match_num) < (%s, %s, %s, %s)

    UNION ALL

    SELECT {_PAIR_HISTORY_SELECT_COLUMNS}
    {_PAIR_HISTORY_FROM_JOINS}
    WHERE m.tour = %s
      AND m.loser_id IN (%s, %s)
      AND m.winner_id NOT IN (%s, %s)
      AND (t.tourney_date, m.tourney_id, {_ROUND_ORDER_EXPR}, m.match_num) < (%s, %s, %s, %s)
)
SELECT *
FROM pair_matches
ORDER BY tourney_date ASC, tourney_id ASC, round_order ASC, match_num ASC
"""

# Strictly selects `match_elo.*_before` (never `*_after`) for the target match.
_FETCH_TARGET_MATCH_SQL = f"""
SELECT
    m.match_uid,
    m.tour,
    m.tourney_id,
    t.season,
    t.tourney_name,
    t.tourney_date,
    m.match_num,
    m.round,
    {_ROUND_ORDER_EXPR} AS round_order,
    t.surface,
    t.indoor,
    t.tourney_level,
    m.best_of,
    t.draw_size,
    m.score,
    m.completion_status,
    m.minutes,
    m.winner_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pw.name_first, pw.name_last)), '') AS winner_name,
    pw.hand AS winner_hand,
    pw.height_cm AS winner_height_cm,
    m.winner_age,
    m.winner_rank,
    m.winner_rank_points,
    m.loser_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pl.name_first, pl.name_last)), '') AS loser_name,
    pl.hand AS loser_hand,
    pl.height_cm AS loser_height_cm,
    m.loser_age,
    m.loser_rank,
    m.loser_rank_points,
    e.winner_elo_before,
    e.loser_elo_before,
    e.winner_matches_before,
    e.loser_matches_before,
    e.winner_surface_elo_before,
    e.loser_surface_elo_before,
    e.winner_surface_matches_before,
    e.loser_surface_matches_before
FROM matches AS m
JOIN tournaments AS t
    ON t.tour = m.tour
   AND t.tourney_id = m.tourney_id
JOIN match_elo AS e
    ON e.match_uid = m.match_uid
JOIN players AS pw
    ON pw.tour = m.tour
   AND pw.player_id = m.winner_id
JOIN players AS pl
    ON pl.tour = m.tour
   AND pl.player_id = m.loser_id
WHERE m.match_uid = %s
"""


def _fetch_pair_matches_before_date(
    conn: psycopg.Connection,
    *,
    tour: str,
    player_a_id: int,
    player_b_id: int,
    cutoff_date: date,
) -> pd.DataFrame:
    """Fetch all matches involving either player strictly before `cutoff_date`."""
    params = (
        tour,
        player_a_id,
        player_b_id,
        cutoff_date,
        tour,
        player_a_id,
        player_b_id,
        player_a_id,
        player_b_id,
        cutoff_date,
    )
    return query_dataframe(conn, _FETCH_PAIR_MATCHES_BEFORE_DATE_SQL, params)


def _fetch_pair_matches_before_key(
    conn: psycopg.Connection,
    *,
    tour: str,
    player_a_id: int,
    player_b_id: int,
    tourney_date: date,
    tourney_id: str,
    round_order: int,
    match_num: int,
) -> pd.DataFrame:
    """Fetch all matches involving either player strictly before canonical match sort key."""
    params = (
        tour,
        player_a_id,
        player_b_id,
        tourney_date,
        tourney_id,
        round_order,
        match_num,
        tour,
        player_a_id,
        player_b_id,
        player_a_id,
        player_b_id,
        tourney_date,
        tourney_id,
        round_order,
        match_num,
    )
    return query_dataframe(conn, _FETCH_PAIR_MATCHES_BEFORE_KEY_SQL, params)


def _filter_pair_matches_in_memory(
    matches_df: pd.DataFrame,
    *,
    tour: str,
    player_a_id: int,
    player_b_id: int,
    before_date: date | None = None,
    before_key: tuple[date, str, int, int] | None = None,
) -> pd.DataFrame:
    """Filter an in-memory matches DataFrame to pair matches strictly before a cutoff."""
    if matches_df.empty:
        return matches_df.copy()

    pair_ids = {int(player_a_id), int(player_b_id)}
    tour_mask = matches_df["tour"].astype(str).str.strip().str.lower() == tour
    player_mask = matches_df["winner_id"].isin(pair_ids) | matches_df["loser_id"].isin(pair_ids)
    subset = matches_df.loc[tour_mask & player_mask].copy()
    if subset.empty:
        return subset

    ordered = sort_matches_chronologically(subset)
    if before_date is not None:
        date_mask = [to_date(v) < before_date for v in ordered["tourney_date"].tolist()]
        return ordered.loc[date_mask].reset_index(drop=True)

    if before_key is not None:
        key_mask = [
            (to_date(d), str(tid), _round_sort_key(rnd), int(mnum)) < before_key
            for d, tid, rnd, mnum in zip(
                ordered["tourney_date"].tolist(),
                ordered["tourney_id"].tolist(),
                ordered["round"].tolist(),
                ordered["match_num"].tolist(),
                strict=True,
            )
        ]
        return ordered.loc[key_mask].reset_index(drop=True)

    return ordered.reset_index(drop=True)


def _extract_elo_state_from_history(
    ordered_matches: pd.DataFrame,
    *,
    player_id: int,
    surface: str | None,
) -> tuple[float, int, float | None, int | None, date | None]:
    """Extract a player's latest post-match overall/surface Elo and match counts from history."""
    overall_elo = DEFAULT_ELO_CONFIG.initial_rating
    overall_matches = 0
    surface_elo: float | None = (
        DEFAULT_ELO_CONFIG.initial_rating if surface is not None else None
    )
    surface_matches: int | None = 0 if surface is not None else None
    last_played_date: date | None = None
    last_any_date: date | None = None

    if ordered_matches.empty:
        return overall_elo, overall_matches, surface_elo, surface_matches, None

    has_elo_after = (
        "winner_elo_after" in ordered_matches.columns
        and "loser_elo_after" in ordered_matches.columns
    )
    if not has_elo_after:
        raise ValueError(
            "Historical matches DataFrame must include `winner_elo_after` and "
            "`loser_elo_after` columns from `match_elo`."
        )

    elo_updated_col = (
        ordered_matches["elo_updated"].tolist()
        if "elo_updated" in ordered_matches.columns
        else [True] * len(ordered_matches)
    )
    w_s_elo_col = (
        ordered_matches["winner_surface_elo_after"].tolist()
        if "winner_surface_elo_after" in ordered_matches.columns
        else [None] * len(ordered_matches)
    )
    l_s_elo_col = (
        ordered_matches["loser_surface_elo_after"].tolist()
        if "loser_surface_elo_after" in ordered_matches.columns
        else [None] * len(ordered_matches)
    )
    w_s_n_col = (
        ordered_matches["winner_surface_matches_before"].tolist()
        if "winner_surface_matches_before" in ordered_matches.columns
        else [None] * len(ordered_matches)
    )
    l_s_n_col = (
        ordered_matches["loser_surface_matches_before"].tolist()
        if "loser_surface_matches_before" in ordered_matches.columns
        else [None] * len(ordered_matches)
    )

    rows = zip(
        ordered_matches["tourney_date"].tolist(),
        ordered_matches["surface"].tolist(),
        ordered_matches["completion_status"].tolist(),
        ordered_matches["winner_id"].tolist(),
        ordered_matches["loser_id"].tolist(),
        elo_updated_col,
        ordered_matches["winner_elo_after"].tolist(),
        ordered_matches["loser_elo_after"].tolist(),
        ordered_matches["winner_matches_before"].tolist(),
        ordered_matches["loser_matches_before"].tolist(),
        w_s_elo_col,
        l_s_elo_col,
        w_s_n_col,
        l_s_n_col,
        strict=True,
    )

    for (
        raw_date,
        raw_surf,
        raw_status,
        raw_w_id,
        raw_l_id,
        raw_updated,
        w_elo_after,
        l_elo_after,
        w_n_before,
        l_n_before,
        w_s_elo_after,
        l_s_elo_after,
        w_s_n_before,
        l_s_n_before,
    ) in rows:
        w_id = int(raw_w_id)
        l_id = int(raw_l_id)
        if w_id != player_id and l_id != player_id:
            continue

        is_winner = w_id == player_id
        updated_inc = 1 if (not is_missing(raw_updated) and bool(raw_updated)) else 0
        match_day = to_date(raw_date)
        last_any_date = match_day
        status = str(raw_status).strip().lower()
        if status != "walkover":
            last_played_date = match_day

        elo_val = opt_float(w_elo_after if is_winner else l_elo_after)
        n_before = opt_int(w_n_before if is_winner else l_n_before)
        if elo_val is not None:
            overall_elo = elo_val
        if n_before is not None:
            overall_matches = n_before + updated_inc

        row_surf = opt_text(raw_surf)
        if surface is not None and row_surf == surface:
            s_elo_val = opt_float(w_s_elo_after if is_winner else l_s_elo_after)
            s_n_before = opt_int(w_s_n_before if is_winner else l_s_n_before)
            if s_elo_val is not None:
                surface_elo = s_elo_val
            if s_n_before is not None:
                surface_matches = s_n_before + updated_inc

    return (
        overall_elo,
        overall_matches,
        surface_elo,
        surface_matches,
        last_played_date or last_any_date,
    )


def _resolve_players_for_historical(
    player_a: int | str,
    player_b: int | str,
    *,
    tour: str,
    players_context: InferenceContext | None,
    conn: psycopg.Connection | None,
) -> tuple[PlayerProfile, PlayerProfile]:
    """Resolve two players from a cached `InferenceContext` or PostgreSQL `players` table."""
    if players_context is not None:
        return (
            players_context.resolve_player(player_a),
            players_context.resolve_player(player_b),
        )
    if conn is None:
        raise ValueError(
            "Provide either `players_context` or a PostgreSQL `conn` to resolve players."
        )
    players_by_id, name_to_ids = load_player_profiles(conn, tour=tour)
    return (
        resolve_player_from_lookup(
            player_a, tour=tour, players_by_id=players_by_id, name_to_ids=name_to_ids
        ),
        resolve_player_from_lookup(
            player_b, tour=tour, players_by_id=players_by_id, name_to_ids=name_to_ids
        ),
    )


def predict_match_as_of(
    player_a: int | str,
    player_b: int | str,
    as_of_date: date | str,
    surface: str | None = "Hard",
    tourney_level: str | None = "250",
    best_of: int = 3,
    *,
    indoor: str | None = None,
    draw_size: int | None = None,
    tour: str = "atp",
    top_k_drivers: int = 8,
    conn: psycopg.Connection | None = None,
    players_context: InferenceContext | None = None,
    matches_df: pd.DataFrame | None = None,
    artifact: TrainedModelArtifact | None = None,
    artifact_path: Path | None = None,
) -> HistoricalMatchupPrediction:
    """Predict a hypothetical matchup as of `as_of_date` using strictly prior matches.

    Only matches with `tourney_date < as_of_date` enter Elo, rankings, rolling
    form/serve/return stats, H2H, and fatigue/layoff calculations, guaranteeing
    strict zero future leakage and exact swap symmetry (`P(A, B) + P(B, A) == 1.0`).
    """
    normalized_tour = normalize_tour(tour)
    cutoff_date = to_date(as_of_date)
    canonical_surface = normalize_surface(surface)
    canonical_indoor = normalize_indoor(indoor)
    canonical_level = normalize_tourney_level(tourney_level)
    if best_of <= 0:
        raise ValueError(f"best_of must be positive, got {best_of!r}.")

    loaded_artifact = (
        artifact
        if artifact is not None
        else load_model_artifact(artifact_path, tour=normalized_tour)
    )
    cfg = loaded_artifact.feature_config

    if matches_df is not None:
        prof_a, prof_b = _resolve_players_for_historical(
            player_a,
            player_b,
            tour=normalized_tour,
            players_context=players_context,
            conn=conn,
        )
        if prof_a.player_id == prof_b.player_id:
            raise ValueError(
                f"Cannot predict a match of a player against themselves ({prof_a.full_name})."
            )
        prior_matches = _filter_pair_matches_in_memory(
            matches_df,
            tour=normalized_tour,
            player_a_id=prof_a.player_id,
            player_b_id=prof_b.player_id,
            before_date=cutoff_date,
        )
    elif conn is not None:
        prof_a, prof_b = _resolve_players_for_historical(
            player_a,
            player_b,
            tour=normalized_tour,
            players_context=players_context,
            conn=conn,
        )
        if prof_a.player_id == prof_b.player_id:
            raise ValueError(
                f"Cannot predict a match of a player against themselves ({prof_a.full_name})."
            )
        prior_matches = _fetch_pair_matches_before_date(
            conn,
            tour=normalized_tour,
            player_a_id=prof_a.player_id,
            player_b_id=prof_b.player_id,
            cutoff_date=cutoff_date,
        )
    else:
        with get_connection() as db_conn:
            prof_a, prof_b = _resolve_players_for_historical(
                player_a,
                player_b,
                tour=normalized_tour,
                players_context=players_context,
                conn=db_conn,
            )
            if prof_a.player_id == prof_b.player_id:
                raise ValueError(
                    f"Cannot predict a match of a player against themselves ({prof_a.full_name})."
                )
            prior_matches = _fetch_pair_matches_before_date(
                db_conn,
                tour=normalized_tour,
                player_a_id=prof_a.player_id,
                player_b_id=prof_b.player_id,
                cutoff_date=cutoff_date,
            )

    ordered_prior = (
        sort_matches_chronologically(prior_matches)
        if not prior_matches.empty
        else prior_matches
    )
    tracker = replay_player_state_tracker(ordered_prior, config=cfg)

    a_elo, a_n, a_s_elo, a_s_n, a_last_date = _extract_elo_state_from_history(
        ordered_prior, player_id=prof_a.player_id, surface=canonical_surface
    )
    b_elo, b_n, b_s_elo, b_s_n, b_last_date = _extract_elo_state_from_history(
        ordered_prior, player_id=prof_b.player_id, surface=canonical_surface
    )

    meta_a = tracker.get_latest_player_metadata(normalized_tour, prof_a.player_id)
    meta_b = tracker.get_latest_player_metadata(normalized_tour, prof_b.player_id)
    age_a = resolve_player_age(prof_a, meta_a, cutoff_date)
    age_b = resolve_player_age(prof_b, meta_b, cutoff_date)
    rank_a = opt_float(meta_a.get("last_rank"))
    rank_b = opt_float(meta_b.get("last_rank"))

    snap_a = tracker.snapshot_for_match(
        tour=normalized_tour,
        player_id=prof_a.player_id,
        surface=canonical_surface,
        tourney_id="__historical__",
        match_date=cutoff_date,
        overall_elo=a_elo,
        surface_elo=a_s_elo,
        matches_before=a_n,
        surface_matches_before=a_s_n,
        rank=rank_a,
        rank_points=opt_float(meta_a.get("last_rank_points")),
        age=age_a,
        height_cm=prof_a.height_cm,
        hand=prof_a.hand,
    )
    snap_b = tracker.snapshot_for_match(
        tour=normalized_tour,
        player_id=prof_b.player_id,
        surface=canonical_surface,
        tourney_id="__historical__",
        match_date=cutoff_date,
        overall_elo=b_elo,
        surface_elo=b_s_elo,
        matches_before=b_n,
        surface_matches_before=b_s_n,
        rank=rank_b,
        rank_points=opt_float(meta_b.get("last_rank_points")),
        age=age_b,
        height_cm=prof_b.height_cm,
        hand=prof_b.hand,
    )

    h2h_a = tracker.get_h2h_wins(normalized_tour, prof_a.player_id, prof_b.player_id)
    h2h_b = tracker.get_h2h_wins(normalized_tour, prof_b.player_id, prof_a.player_id)
    if canonical_surface is not None:
        h2h_s_a: int | None = tracker.get_h2h_wins(
            normalized_tour, prof_a.player_id, prof_b.player_id, surface=canonical_surface
        )
        h2h_s_b: int | None = tracker.get_h2h_wins(
            normalized_tour, prof_b.player_id, prof_a.player_id, surface=canonical_surface
        )
    else:
        h2h_s_a = None
        h2h_s_b = None

    effective_draw_size = (
        draw_size
        if draw_size is not None
        else (
            DEFAULT_DRAW_SIZE_BY_LEVEL.get(canonical_level)
            if canonical_level is not None
            else None
        )
    )

    prediction = score_match_snapshots(
        tour=normalized_tour,
        player_a_id=prof_a.player_id,
        player_a_name=prof_a.full_name,
        snap_a=snap_a,
        player_b_id=prof_b.player_id,
        player_b_name=prof_b.full_name,
        snap_b=snap_b,
        surface=canonical_surface,
        indoor=canonical_indoor,
        tourney_level=canonical_level,
        best_of=best_of,
        draw_size=effective_draw_size,
        match_date=cutoff_date,
        h2h_a_wins=h2h_a,
        h2h_b_wins=h2h_b,
        h2h_surface_a_wins=h2h_s_a,
        h2h_surface_b_wins=h2h_s_b,
        artifact=loaded_artifact,
        top_k_drivers=top_k_drivers,
    )

    return HistoricalMatchupPrediction(
        prediction=prediction,
        as_of_date=cutoff_date,
        evaluation_split=classify_evaluation_split(
            cutoff_date.year, loaded_artifact.split_config
        ),
        split_config=loaded_artifact.split_config,
        player_a_matches_before=a_n,
        player_b_matches_before=b_n,
        player_a_surface_matches_before=a_s_n,
        player_b_surface_matches_before=b_s_n,
        player_a_rank=rank_a,
        player_b_rank=rank_b,
        player_a_age=age_a,
        player_b_age=age_b,
        player_a_last_match_date=a_last_date,
        player_b_last_match_date=b_last_date,
        prior_matches_replayed=len(ordered_prior),
    )


def _resolve_replay_orientation(
    *,
    winner_id: int,
    winner_name: str,
    loser_id: int,
    loser_name: str,
    perspective_player: int | str | None,
) -> bool:
    """Return True if `player_a` should be the actual winner, False if `player_a` is the loser."""
    if perspective_player is None:
        return True
    if isinstance(perspective_player, bool):
        raise ValueError(f"Invalid perspective_player: {perspective_player!r}")
    if isinstance(perspective_player, int):
        if perspective_player == winner_id:
            return True
        if perspective_player == loser_id:
            return False
        raise ValueError(
            f"perspective_player={perspective_player} did not play in this match "
            f"({winner_name} [id={winner_id}] vs {loser_name} [id={loser_id}])."
        )

    query = " ".join(str(perspective_player).strip().split())
    if not query:
        return True
    if query.isdigit():
        return _resolve_replay_orientation(
            winner_id=winner_id,
            winner_name=winner_name,
            loser_id=loser_id,
            loser_name=loser_name,
            perspective_player=int(query),
        )
    lower = query.lower()
    if lower == winner_name.lower():
        return True
    if lower == loser_name.lower():
        return False
    raise ValueError(
        f"perspective_player={perspective_player!r} did not play in this match "
        f"({winner_name} vs {loser_name})."
    )


def _load_target_match_row(
    match_uid: str,
    *,
    conn: psycopg.Connection | None,
    matches_df: pd.DataFrame | None,
) -> dict[str, object]:
    """Load the target match metadata and pre-match `match_elo.*_before` fields."""
    if matches_df is not None:
        sub = matches_df.loc[matches_df["match_uid"] == match_uid]
        if sub.empty:
            raise ValueError(f"Match {match_uid!r} not found in provided matches DataFrame.")
        row = sub.iloc[0].to_dict()
        row.setdefault("tourney_name", str(row["tourney_id"]))
        row.setdefault("score", None)
        row.setdefault("winner_name", f"Player {int(row['winner_id'])}")
        row.setdefault("loser_name", f"Player {int(row['loser_id'])}")
        row["round_order"] = _round_sort_key(row.get("round"))
        return row

    if conn is None:
        raise ValueError("Provide either `conn` or `matches_df` to load target match.")
    df = query_dataframe(conn, _FETCH_TARGET_MATCH_SQL, (match_uid,))
    if df.empty:
        raise ValueError(
            f"Match {match_uid!r} not found in PostgreSQL `matches` / `match_elo`."
        )
    return df.iloc[0].to_dict()


def replay_historical_match(
    match_uid: str,
    *,
    perspective_player: int | str | None = None,
    top_k_drivers: int = 8,
    conn: psycopg.Connection | None = None,
    matches_df: pd.DataFrame | None = None,
    artifact: TrainedModelArtifact | None = None,
    artifact_path: Path | None = None,
) -> MatchReplayResult:
    """Replay a real played match strictly from pre-match state and verify the outcome.

    Replays all prior matches involving either player strictly before the target
    match's canonical sort key `(tourney_date, tourney_id, round_order, match_num)`,
    including earlier rounds inside the same tournament, producing features and
    probabilities bit-for-bit identical to `build_feature_dataset()`.
    """
    cleaned_uid = str(match_uid).strip()
    if not cleaned_uid:
        raise ValueError("match_uid must be a non-empty string.")

    def _run_with_connection(db_conn: psycopg.Connection | None) -> MatchReplayResult:
        target = _load_target_match_row(cleaned_uid, conn=db_conn, matches_df=matches_df)
        normalized_tour = normalize_tour(str(target["tour"]))
        loaded_artifact = (
            artifact
            if artifact is not None
            else load_model_artifact(artifact_path, tour=normalized_tour)
        )
        cfg = loaded_artifact.feature_config

        tourney_id = str(target["tourney_id"])
        tourney_name = opt_text(target.get("tourney_name")) or tourney_id
        season = int(target["season"])
        tourney_date = to_date(target["tourney_date"])
        match_num = int(target["match_num"])
        round_name = opt_text(target.get("round"))
        round_order = int(target["round_order"])
        surface = opt_text(target.get("surface"))
        indoor = opt_text(target.get("indoor"))
        tourney_level = opt_text(target.get("tourney_level"))
        best_of = opt_int(target.get("best_of")) or 3
        draw_size = opt_int(target.get("draw_size"))
        score = opt_text(target.get("score"))
        completion_status = str(target["completion_status"]).strip().lower()
        minutes = opt_int(target.get("minutes"))
        winner_id = int(target["winner_id"])
        loser_id = int(target["loser_id"])
        winner_name = opt_text(target.get("winner_name")) or f"Player {winner_id}"
        loser_name = opt_text(target.get("loser_name")) or f"Player {loser_id}"

        winner_is_a = _resolve_replay_orientation(
            winner_id=winner_id,
            winner_name=winner_name,
            loser_id=loser_id,
            loser_name=loser_name,
            perspective_player=perspective_player,
        )

        if matches_df is not None:
            prior_matches = _filter_pair_matches_in_memory(
                matches_df,
                tour=normalized_tour,
                player_a_id=winner_id,
                player_b_id=loser_id,
                before_key=(tourney_date, tourney_id, round_order, match_num),
            )
        else:
            assert db_conn is not None
            prior_matches = _fetch_pair_matches_before_key(
                db_conn,
                tour=normalized_tour,
                player_a_id=winner_id,
                player_b_id=loser_id,
                tourney_date=tourney_date,
                tourney_id=tourney_id,
                round_order=round_order,
                match_num=match_num,
            )

        tracker = replay_player_state_tracker(prior_matches, config=cfg)

        w_snap = tracker.snapshot_for_match(
            tour=normalized_tour,
            player_id=winner_id,
            surface=surface,
            tourney_id=tourney_id,
            match_date=tourney_date,
            overall_elo=float(target["winner_elo_before"]),
            surface_elo=opt_float(target.get("winner_surface_elo_before")),
            matches_before=int(target["winner_matches_before"]),
            surface_matches_before=opt_int(target.get("winner_surface_matches_before")),
            rank=opt_float(target.get("winner_rank")),
            rank_points=opt_float(target.get("winner_rank_points")),
            age=opt_float(target.get("winner_age")),
            height_cm=opt_float(target.get("winner_height_cm")),
            hand=opt_text(target.get("winner_hand")),
        )
        l_snap = tracker.snapshot_for_match(
            tour=normalized_tour,
            player_id=loser_id,
            surface=surface,
            tourney_id=tourney_id,
            match_date=tourney_date,
            overall_elo=float(target["loser_elo_before"]),
            surface_elo=opt_float(target.get("loser_surface_elo_before")),
            matches_before=int(target["loser_matches_before"]),
            surface_matches_before=opt_int(target.get("loser_surface_matches_before")),
            rank=opt_float(target.get("loser_rank")),
            rank_points=opt_float(target.get("loser_rank_points")),
            age=opt_float(target.get("loser_age")),
            height_cm=opt_float(target.get("loser_height_cm")),
            hand=opt_text(target.get("loser_hand")),
        )

        if winner_is_a:
            p_a_id, p_a_name, snap_a = winner_id, winner_name, w_snap
            p_b_id, p_b_name, snap_b = loser_id, loser_name, l_snap
        else:
            p_a_id, p_a_name, snap_a = loser_id, loser_name, l_snap
            p_b_id, p_b_name, snap_b = winner_id, winner_name, w_snap

        h2h_a = tracker.get_h2h_wins(normalized_tour, p_a_id, p_b_id)
        h2h_b = tracker.get_h2h_wins(normalized_tour, p_b_id, p_a_id)
        if surface is not None:
            h2h_s_a: int | None = tracker.get_h2h_wins(
                normalized_tour, p_a_id, p_b_id, surface=surface
            )
            h2h_s_b: int | None = tracker.get_h2h_wins(
                normalized_tour, p_b_id, p_a_id, surface=surface
            )
        else:
            h2h_s_a = None
            h2h_s_b = None

        prediction = score_match_snapshots(
            tour=normalized_tour,
            player_a_id=p_a_id,
            player_a_name=p_a_name,
            snap_a=snap_a,
            player_b_id=p_b_id,
            player_b_name=p_b_name,
            snap_b=snap_b,
            surface=surface,
            indoor=indoor,
            tourney_level=tourney_level,
            best_of=best_of,
            draw_size=draw_size,
            match_date=tourney_date,
            h2h_a_wins=h2h_a,
            h2h_b_wins=h2h_b,
            h2h_surface_a_wins=h2h_s_a,
            h2h_surface_b_wins=h2h_s_b,
            artifact=loaded_artifact,
            top_k_drivers=top_k_drivers,
        )

        p_ml_win = prediction.p_player_a_win if winner_is_a else prediction.p_player_b_win
        p_blended_win = (
            prediction.blended_elo_prob_a
            if winner_is_a
            else (1.0 - prediction.blended_elo_prob_a)
        )
        p_overall_win = (
            prediction.overall_elo_prob_a
            if winner_is_a
            else (1.0 - prediction.overall_elo_prob_a)
        )
        p_surface_win = (
            prediction.surface_elo_prob_a
            if winner_is_a
            else (1.0 - prediction.surface_elo_prob_a)
        )

        return MatchReplayResult(
            prediction=prediction,
            match_uid=cleaned_uid,
            tourney_id=tourney_id,
            tourney_name=tourney_name,
            season=season,
            tourney_date=tourney_date,
            round=round_name,
            draw_size=draw_size,
            score=score,
            completion_status=completion_status,
            minutes=minutes,
            is_rated_match=completion_status in set(cfg.rated_statuses),
            winner_id=winner_id,
            winner_name=winner_name,
            loser_id=loser_id,
            loser_name=loser_name,
            actual_winner_is_player_a=winner_is_a,
            evaluation_split=classify_evaluation_split(season, loaded_artifact.split_config),
            split_config=loaded_artifact.split_config,
            ml_prob_actual_winner=p_ml_win,
            blended_elo_prob_actual_winner=p_blended_win,
            overall_elo_prob_actual_winner=p_overall_win,
            surface_elo_prob_actual_winner=p_surface_win,
            ml_correct=p_ml_win >= 0.5,
            blended_elo_correct=p_blended_win >= 0.5,
            ml_log_loss=binary_log_loss([1], [p_ml_win]),
            blended_elo_log_loss=binary_log_loss([1], [p_blended_win]),
            ml_brier_score=binary_brier_score([1], [p_ml_win]),
            blended_elo_brier_score=binary_brier_score([1], [p_blended_win]),
            player_a_rank=snap_a.rank,
            player_b_rank=snap_b.rank,
            player_a_age=snap_a.age,
            player_b_age=snap_b.age,
            player_a_matches_before=snap_a.matches_before,
            player_b_matches_before=snap_b.matches_before,
            player_a_surface_matches_before=snap_a.surface_matches_before,
            player_b_surface_matches_before=snap_b.surface_matches_before,
            player_a_tourney_matches_played=snap_a.tourney_matches_played,
            player_b_tourney_matches_played=snap_b.tourney_matches_played,
            player_a_tourney_minutes_played=snap_a.tourney_minutes_played,
            player_b_tourney_minutes_played=snap_b.tourney_minutes_played,
            prior_matches_replayed=len(prior_matches),
        )

    if matches_df is not None or conn is not None:
        return _run_with_connection(conn)

    with get_connection() as db_conn:
        return _run_with_connection(db_conn)
