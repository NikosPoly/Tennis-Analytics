"""Live matchup inference helper backed by PostgreSQL state and saved model artifacts.

Reuses the exact same `PlayerStateTracker` and `compute_pair_features()` from
`tennis_analytics.prediction.features` to guarantee zero train-serve skew and
exact order symmetry (`P(A beats B) + P(B beats A) == 1.0`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.cleaning import normalize_tour
from tennis_analytics.db import get_connection
from tennis_analytics.elo import (
    DEFAULT_ELO_CONFIG,
    blended_elo,
    expected_win_probability,
    sort_matches_chronologically,
)
from tennis_analytics.prediction.features import (
    DEFAULT_FEATURE_CONFIG,
    FeatureConfig,
    PlayerStateTracker,
    _extract_serve_tuple,
    _is_missing,
    _opt_float,
    _opt_text,
    _to_date,
    compute_pair_features,
    fetch_matches_for_features,
)
from tennis_analytics.prediction.modeling import (
    TrainedModelArtifact,
    load_model_artifact,
)

_CANONICAL_SURFACES: dict[str, str] = {
    "hard": "Hard",
    "clay": "Clay",
    "grass": "Grass",
    "carpet": "Carpet",
}

DEFAULT_DRAW_SIZE_BY_LEVEL: dict[str, int] = {
    "G": 128,
    "M": 64,
    "A": 32,
    "F": 8,
    "O": 64,
    "D": 16,
}


@dataclass(frozen=True, slots=True)
class PlayerProfile:
    """Static player metadata plus latest post-match overall and per-surface Elo."""

    player_id: int
    full_name: str
    hand: str | None
    birth_date: date | None
    height_cm: float | None
    ioc: str | None
    overall_elo: float
    matches_played: int
    surface_elos: dict[str, float]
    surface_matches: dict[str, int]


@dataclass(frozen=True, slots=True)
class FeatureDriver:
    """Single pre-match feature contribution toward `player_a` winning (in log-odds)."""

    feature: str
    value: float
    contribution: float


@dataclass(frozen=True, slots=True)
class MatchPrediction:
    """Structured matchup prediction comparing ML probabilities against Elo baselines."""

    tour: str
    model_name: str
    player_a_id: int
    player_a_name: str
    player_b_id: int
    player_b_name: str
    surface: str | None
    tourney_level: str | None
    best_of: int
    match_date: date
    p_player_a_win: float
    p_player_b_win: float
    overall_elo_prob_a: float
    surface_elo_prob_a: float
    blended_elo_prob_a: float
    player_a_overall_elo: float
    player_b_overall_elo: float
    player_a_surface_elo: float | None
    player_b_surface_elo: float | None
    h2h_a_wins: int
    h2h_b_wins: int
    h2h_surface_a_wins: int | None
    h2h_surface_b_wins: int | None
    features: dict[str, float]
    top_drivers: tuple[FeatureDriver, ...]


@dataclass(slots=True)
class InferenceContext:
    """Reusable in-memory player profiles and chronological state for fast predictions."""

    tour: str
    players_by_id: dict[int, PlayerProfile]
    name_to_ids: dict[str, list[int]]
    tracker: PlayerStateTracker
    latest_tourney_date: date
    feature_config: FeatureConfig = DEFAULT_FEATURE_CONFIG

    def resolve_player(self, identifier: int | str) -> PlayerProfile:
        """Resolve a player by integer `player_id` or case-insensitive full name."""
        if isinstance(identifier, bool):
            raise ValueError(f"Invalid player identifier: {identifier!r}")
        if isinstance(identifier, int):
            profile = self.players_by_id.get(identifier)
            if profile is None:
                raise ValueError(
                    f"Unknown {self.tour.upper()} player_id={identifier}."
                )
            return profile

        query = " ".join(str(identifier).strip().split())
        if not query:
            raise ValueError("Player identifier must be a non-empty name or integer player_id.")

        if query.isdigit():
            return self.resolve_player(int(query))

        lower_query = query.lower()
        exact_ids = self.name_to_ids.get(lower_query)
        if exact_ids:
            if len(exact_ids) == 1:
                return self.players_by_id[exact_ids[0]]
            # Disambiguate duplicate names by preferring players with tour matches if unique.
            active_ids = [
                pid for pid in exact_ids if self.players_by_id[pid].matches_played > 0
            ]
            if len(active_ids) == 1:
                return self.players_by_id[active_ids[0]]
            options = ", ".join(
                f"{self.players_by_id[pid].full_name} (id={pid}, matches={self.players_by_id[pid].matches_played})"
                for pid in exact_ids[:5]
            )
            raise ValueError(
                f"Ambiguous player name {query!r}. Pass an integer player_id instead. Matches: {options}"
            )

        # Fallback: substring suggestions for helpful error messages.
        suggestions = [
            f"{self.players_by_id[pid].full_name} (id={pid})"
            for name_key, pids in self.name_to_ids.items()
            if lower_query in name_key
            for pid in pids
        ]
        hint = f" Did you mean: {', '.join(suggestions[:5])}?" if suggestions else ""
        raise ValueError(f"Player {query!r} not found in {self.tour.upper()} players.{hint}")


def normalize_surface(surface: str | None) -> str | None:
    """Normalize surface string to canonical casing (`Hard`, `Clay`, `Grass`, `Carpet`)."""
    if surface is None:
        return None
    cleaned = surface.strip()
    if not cleaned:
        return None
    canonical = _CANONICAL_SURFACES.get(cleaned.lower())
    if canonical is None:
        valid = ", ".join(_CANONICAL_SURFACES.values())
        raise ValueError(f"Unsupported surface {surface!r}. Expected one of: {valid}.")
    return canonical


def normalize_tourney_level(tourney_level: str | None) -> str | None:
    """Normalize tournament level code to uppercase (`G`, `M`, `A`, `F`, `O`, `D`)."""
    if tourney_level is None:
        return None
    cleaned = tourney_level.strip().upper()
    return cleaned if cleaned else None


_FETCH_PLAYERS_SQL = """
SELECT
    player_id,
    NULLIF(BTRIM(CONCAT_WS(' ', name_first, name_last)), '') AS full_name,
    hand,
    birth_date,
    height_cm,
    ioc
FROM players
WHERE tour = %s
"""

_FETCH_LATEST_OVERALL_ELO_SQL = """
WITH player_elo_events AS (
    SELECT
        m.winner_id AS player_id,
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
        e.winner_elo_after AS overall_elo,
        e.winner_matches_before + CASE WHEN e.elo_updated THEN 1 ELSE 0 END AS matches_played
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour AND t.tourney_id = m.tourney_id
    JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s

    UNION ALL

    SELECT
        m.loser_id AS player_id,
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
        e.loser_elo_after AS overall_elo,
        e.loser_matches_before + CASE WHEN e.elo_updated THEN 1 ELSE 0 END AS matches_played
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour AND t.tourney_id = m.tourney_id
    JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
)
SELECT DISTINCT ON (player_id)
    player_id,
    overall_elo,
    matches_played
FROM player_elo_events
ORDER BY player_id, tourney_date DESC, tourney_id DESC, round_order DESC, match_num DESC
"""

_FETCH_LATEST_SURFACE_ELO_SQL = """
WITH player_surface_events AS (
    SELECT
        m.winner_id AS player_id,
        e.surface,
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
        e.winner_surface_elo_after AS surface_elo,
        e.winner_surface_matches_before + CASE WHEN e.elo_updated THEN 1 ELSE 0 END AS surface_matches
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour AND t.tourney_id = m.tourney_id
    JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND e.surface IS NOT NULL

    UNION ALL

    SELECT
        m.loser_id AS player_id,
        e.surface,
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
        e.loser_surface_elo_after AS surface_elo,
        e.loser_surface_matches_before + CASE WHEN e.elo_updated THEN 1 ELSE 0 END AS surface_matches
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour AND t.tourney_id = m.tourney_id
    JOIN match_elo AS e
        ON e.match_uid = m.match_uid
    WHERE m.tour = %s
      AND e.surface IS NOT NULL
)
SELECT DISTINCT ON (player_id, surface)
    player_id,
    surface,
    surface_elo,
    surface_matches
FROM player_surface_events
ORDER BY player_id, surface, tourney_date DESC, tourney_id DESC, round_order DESC, match_num DESC
"""


def replay_player_state_tracker(
    matches: pd.DataFrame,
    *,
    config: FeatureConfig = DEFAULT_FEATURE_CONFIG,
) -> PlayerStateTracker:
    """Replay matches chronologically into a `PlayerStateTracker` without building rows."""
    tracker = PlayerStateTracker(config=config)
    if matches.empty:
        return tracker

    ordered = sort_matches_chronologically(matches)
    rows = zip(
        ordered["tour"].tolist(),
        ordered["tourney_id"].tolist(),
        ordered["tourney_date"].tolist(),
        ordered["surface"].tolist(),
        ordered["completion_status"].tolist(),
        ordered["minutes"].tolist(),
        ordered["has_stat_anomaly"].tolist(),
        ordered["winner_id"].tolist(),
        ordered["loser_id"].tolist(),
        ordered["winner_rank"].tolist(),
        ordered["loser_rank"].tolist(),
        ordered["winner_rank_points"].tolist(),
        ordered["loser_rank_points"].tolist(),
        ordered["winner_age"].tolist(),
        ordered["loser_age"].tolist(),
        ordered["winner_height_cm"].tolist(),
        ordered["loser_height_cm"].tolist(),
        ordered["winner_hand"].tolist(),
        ordered["loser_hand"].tolist(),
        ordered["w_ace"].tolist(),
        ordered["w_df"].tolist(),
        ordered["w_svpt"].tolist(),
        ordered["w_1st_in"].tolist(),
        ordered["w_1st_won"].tolist(),
        ordered["w_2nd_won"].tolist(),
        ordered["w_bp_saved"].tolist(),
        ordered["w_bp_faced"].tolist(),
        ordered["l_ace"].tolist(),
        ordered["l_df"].tolist(),
        ordered["l_svpt"].tolist(),
        ordered["l_1st_in"].tolist(),
        ordered["l_1st_won"].tolist(),
        ordered["l_2nd_won"].tolist(),
        ordered["l_bp_saved"].tolist(),
        ordered["l_bp_faced"].tolist(),
        strict=True,
    )

    for row in rows:
        (
            raw_tour,
            raw_tourney_id,
            raw_date,
            raw_surface,
            raw_status,
            raw_minutes,
            raw_anomaly,
            raw_w_id,
            raw_l_id,
            raw_w_rank,
            raw_l_rank,
            raw_w_pts,
            raw_l_pts,
            raw_w_age,
            raw_l_age,
            raw_w_ht,
            raw_l_ht,
            raw_w_hand,
            raw_l_hand,
            w_ace,
            w_df,
            w_svpt,
            w_1st_in,
            w_1st_won,
            w_2nd_won,
            w_bp_saved,
            w_bp_faced,
            l_ace,
            l_df,
            l_svpt,
            l_1st_in,
            l_1st_won,
            l_2nd_won,
            l_bp_saved,
            l_bp_faced,
        ) = row

        tracker.update_after_match(
            tour=str(raw_tour).strip().lower(),
            tourney_id=str(raw_tourney_id),
            match_date=_to_date(raw_date),
            surface=_opt_text(raw_surface),
            completion_status=str(raw_status).strip().lower(),
            minutes=_opt_float(raw_minutes),
            has_stat_anomaly=False if _is_missing(raw_anomaly) else bool(raw_anomaly),
            winner_id=int(raw_w_id),
            loser_id=int(raw_l_id),
            winner_rank=_opt_float(raw_w_rank),
            loser_rank=_opt_float(raw_l_rank),
            winner_rank_points=_opt_float(raw_w_pts),
            loser_rank_points=_opt_float(raw_l_pts),
            winner_age=_opt_float(raw_w_age),
            loser_age=_opt_float(raw_l_age),
            winner_height_cm=_opt_float(raw_w_ht),
            loser_height_cm=_opt_float(raw_l_ht),
            winner_hand=_opt_text(raw_w_hand),
            loser_hand=_opt_text(raw_l_hand),
            w_serve_stats=_extract_serve_tuple(
                w_ace, w_df, w_svpt, w_1st_in, w_1st_won, w_2nd_won, w_bp_saved, w_bp_faced
            ),
            l_serve_stats=_extract_serve_tuple(
                l_ace, l_df, l_svpt, l_1st_in, l_1st_won, l_2nd_won, l_bp_saved, l_bp_faced
            ),
        )

    return tracker


def load_inference_context(
    conn: psycopg.Connection,
    *,
    tour: str = "atp",
    feature_config: FeatureConfig = DEFAULT_FEATURE_CONFIG,
) -> InferenceContext:
    """Build a reusable `InferenceContext` from PostgreSQL player, match, and Elo tables."""
    normalized_tour = normalize_tour(tour)

    with conn.cursor() as cur:
        cur.execute(_FETCH_PLAYERS_SQL, (normalized_tour,))
        player_rows = cur.fetchall()

        cur.execute(_FETCH_LATEST_OVERALL_ELO_SQL, (normalized_tour, normalized_tour))
        overall_elo_map: dict[int, tuple[float, int]] = {
            int(pid): (float(elo), int(n_matches))
            for pid, elo, n_matches in cur.fetchall()
        }

        cur.execute(_FETCH_LATEST_SURFACE_ELO_SQL, (normalized_tour, normalized_tour))
        surface_elo_map: dict[int, dict[str, float]] = {}
        surface_matches_map: dict[int, dict[str, int]] = {}
        for pid, surf, s_elo, s_n in cur.fetchall():
            pid_int = int(pid)
            surf_str = str(surf)
            surface_elo_map.setdefault(pid_int, {})[surf_str] = float(s_elo)
            surface_matches_map.setdefault(pid_int, {})[surf_str] = int(s_n)

    raw_matches = fetch_matches_for_features(conn, tour=normalized_tour)
    tracker = replay_player_state_tracker(raw_matches, config=feature_config)

    players_by_id: dict[int, PlayerProfile] = {}
    name_to_ids: dict[str, list[int]] = {}
    for pid, full_name, hand, birth_date, height_cm, ioc in player_rows:
        pid_int = int(pid)
        display_name = str(full_name).strip() if full_name else f"Player {pid_int}"
        overall_elo, n_played = overall_elo_map.get(
            pid_int, (DEFAULT_ELO_CONFIG.initial_rating, 0)
        )
        profile = PlayerProfile(
            player_id=pid_int,
            full_name=display_name,
            hand=_opt_text(hand),
            birth_date=_to_date(birth_date) if birth_date is not None else None,
            height_cm=_opt_float(height_cm),
            ioc=_opt_text(ioc),
            overall_elo=overall_elo,
            matches_played=n_played,
            surface_elos=surface_elo_map.get(pid_int, {}),
            surface_matches=surface_matches_map.get(pid_int, {}),
        )
        players_by_id[pid_int] = profile
        name_to_ids.setdefault(display_name.lower(), []).append(pid_int)

    latest_day = tracker.latest_date(normalized_tour) or date.today()
    return InferenceContext(
        tour=normalized_tour,
        players_by_id=players_by_id,
        name_to_ids=name_to_ids,
        tracker=tracker,
        latest_tourney_date=latest_day,
        feature_config=feature_config,
    )


def _resolve_player_age(
    profile: PlayerProfile,
    latest_meta: dict[str, object],
    match_date: date,
) -> float | None:
    """Estimate player age at `match_date` from `birth_date` or latest observed match age."""
    if profile.birth_date is not None:
        return max(0.0, (match_date - profile.birth_date).days / 365.25)
    last_age = latest_meta.get("last_age")
    if last_age is None:
        return None
    last_date = latest_meta.get("last_tourney_date")
    if isinstance(last_date, date):
        delta_years = max(0, (match_date - last_date).days) / 365.25
        return float(last_age) + delta_years
    return float(last_age)


def predict_match(
    player_a: int | str,
    player_b: int | str,
    surface: str | None = "Hard",
    tourney_level: str | None = "A",
    best_of: int = 3,
    *,
    draw_size: int | None = None,
    match_date: date | None = None,
    tour: str = "atp",
    top_k_drivers: int = 8,
    conn: psycopg.Connection | None = None,
    context: InferenceContext | None = None,
    artifact: TrainedModelArtifact | None = None,
    artifact_path: Path | None = None,
) -> MatchPrediction:
    """Predict win probability for `player_a` vs `player_b` using the trained ML artifact.

    Guarantees exact order symmetry (`P(A, B) + P(B, A) == 1.0`) and returns
    overall/surface/blended Elo baselines plus top log-odds feature drivers.
    """
    normalized_tour = normalize_tour(tour)
    canonical_surface = normalize_surface(surface)
    canonical_level = normalize_tourney_level(tourney_level)
    if best_of <= 0:
        raise ValueError(f"best_of must be positive, got {best_of!r}.")

    loaded_artifact = (
        artifact
        if artifact is not None
        else load_model_artifact(artifact_path, tour=normalized_tour)
    )
    cfg = loaded_artifact.feature_config

    if context is not None:
        ctx = context
    elif conn is not None:
        ctx = load_inference_context(conn, tour=normalized_tour, feature_config=cfg)
    else:
        with get_connection() as db_conn:
            ctx = load_inference_context(
                db_conn, tour=normalized_tour, feature_config=cfg
            )

    prof_a = ctx.resolve_player(player_a)
    prof_b = ctx.resolve_player(player_b)
    if prof_a.player_id == prof_b.player_id:
        raise ValueError(
            f"Cannot predict a match of a player against themselves ({prof_a.full_name})."
        )

    effective_date = match_date if match_date is not None else ctx.latest_tourney_date
    effective_draw_size = (
        draw_size
        if draw_size is not None
        else (
            DEFAULT_DRAW_SIZE_BY_LEVEL.get(canonical_level)
            if canonical_level is not None
            else None
        )
    )

    def _build_snapshot(prof: PlayerProfile):
        meta = ctx.tracker.get_latest_player_metadata(normalized_tour, prof.player_id)
        if canonical_surface is not None:
            surf_elo: float | None = prof.surface_elos.get(
                canonical_surface, DEFAULT_ELO_CONFIG.initial_rating
            )
            surf_matches: int | None = prof.surface_matches.get(canonical_surface, 0)
        else:
            surf_elo = None
            surf_matches = None

        return ctx.tracker.snapshot_for_match(
            tour=normalized_tour,
            player_id=prof.player_id,
            surface=canonical_surface,
            tourney_id="__inference__",
            match_date=effective_date,
            overall_elo=prof.overall_elo,
            surface_elo=surf_elo,
            matches_before=prof.matches_played,
            surface_matches_before=surf_matches,
            rank=_opt_float(meta.get("last_rank")),
            rank_points=_opt_float(meta.get("last_rank_points")),
            age=_resolve_player_age(prof, meta, effective_date),
            height_cm=prof.height_cm,
            hand=prof.hand,
        )

    snap_a = _build_snapshot(prof_a)
    snap_b = _build_snapshot(prof_b)

    h2h_a = ctx.tracker.get_h2h_wins(normalized_tour, prof_a.player_id, prof_b.player_id)
    h2h_b = ctx.tracker.get_h2h_wins(normalized_tour, prof_b.player_id, prof_a.player_id)
    if canonical_surface is not None:
        h2h_s_a: int | None = ctx.tracker.get_h2h_wins(
            normalized_tour, prof_a.player_id, prof_b.player_id, surface=canonical_surface
        )
        h2h_s_b: int | None = ctx.tracker.get_h2h_wins(
            normalized_tour, prof_b.player_id, prof_a.player_id, surface=canonical_surface
        )
    else:
        h2h_s_a = None
        h2h_s_b = None

    features = compute_pair_features(
        snap_a,
        snap_b,
        surface=canonical_surface,
        tourney_level=canonical_level,
        best_of=best_of,
        draw_size=effective_draw_size,
        h2h_p1_wins=h2h_a,
        h2h_p2_wins=h2h_b,
        h2h_surface_p1_wins=h2h_s_a,
        h2h_surface_p2_wins=h2h_s_b,
        config=cfg,
    )
    feature_row = pd.DataFrame([features])

    p_a = float(loaded_artifact.estimator.predict_proba_p1(feature_row)[0])
    p_b = 1.0 - p_a

    # Compute Elo baselines for transparent comparison.
    overall_prob_a = expected_win_probability(
        snap_a.overall_elo, snap_b.overall_elo, scale=cfg.elo_scale
    )
    if snap_a.surface_elo is not None and snap_b.surface_elo is not None:
        surface_prob_a = expected_win_probability(
            snap_a.surface_elo, snap_b.surface_elo, scale=cfg.elo_scale
        )
    else:
        surface_prob_a = overall_prob_a

    blended_a = blended_elo(
        snap_a.overall_elo, snap_a.surface_elo, surface_weight=cfg.surface_weight
    )
    blended_b = blended_elo(
        snap_b.overall_elo, snap_b.surface_elo, surface_weight=cfg.surface_weight
    )
    blended_prob_a = expected_win_probability(blended_a, blended_b, scale=cfg.elo_scale)

    # Extract top log-odds drivers (ordered by absolute magnitude).
    contrib_df = loaded_artifact.estimator.feature_contributions(feature_row)
    contrib_series = contrib_df.iloc[0]
    ranked_drivers = sorted(
        (
            FeatureDriver(
                feature=str(feat),
                value=float(features[str(feat)]),
                contribution=float(val),
            )
            for feat, val in contrib_series.items()
            if not math.isnan(float(val)) and abs(float(val)) > 1e-9
        ),
        key=lambda d: abs(d.contribution),
        reverse=True,
    )

    return MatchPrediction(
        tour=normalized_tour,
        model_name=loaded_artifact.model_name,
        player_a_id=prof_a.player_id,
        player_a_name=prof_a.full_name,
        player_b_id=prof_b.player_id,
        player_b_name=prof_b.full_name,
        surface=canonical_surface,
        tourney_level=canonical_level,
        best_of=best_of,
        match_date=effective_date,
        p_player_a_win=p_a,
        p_player_b_win=p_b,
        overall_elo_prob_a=overall_prob_a,
        surface_elo_prob_a=surface_prob_a,
        blended_elo_prob_a=blended_prob_a,
        player_a_overall_elo=snap_a.overall_elo,
        player_b_overall_elo=snap_b.overall_elo,
        player_a_surface_elo=snap_a.surface_elo,
        player_b_surface_elo=snap_b.surface_elo,
        h2h_a_wins=h2h_a,
        h2h_b_wins=h2h_b,
        h2h_surface_a_wins=h2h_s_a,
        h2h_surface_b_wins=h2h_s_b,
        features=features,
        top_drivers=tuple(ranked_drivers[: max(0, top_k_drivers)]),
    )
