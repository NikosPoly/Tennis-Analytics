"""Strictly pre-match chronological feature pipeline and symmetric dataset builder.

Builds leakage-free match prediction features in canonical chronological order:

    (tour, tourney_date, tourney_id, round_order, match_num)

Zero-leakage guarantees:
- Only reads `match_elo.*_before` columns (never `*_after`) and pre-match player
  snapshots (`rank`, `rank_points`, `age`, `height_cm`, `hand`).
- Emits match `i`'s feature row strictly *before* updating rolling recent form,
  rolling serve/return ratios, head-to-head records, and fatigue/layoff state
  with match `i`.
- Reuses the exact same `PlayerStateTracker` and `compute_pair_features()` for
  both historical dataset creation and live matchup inference (`predict_match`),
  preventing train-serve skew.
- Assigns `p1` / `p2` symmetrically via a deterministic hash of `(seed, match_uid)`
  so `p1_win` is balanced and orientation is invariant to dataset slicing.
"""

from __future__ import annotations

import hashlib
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import pandas as pd
import psycopg

from tennis_analytics.cleaning import normalize_tour
from tennis_analytics.elo import (
    DEFAULT_UPDATE_STATUSES,
    blended_elo,
    expected_win_probability,
    sort_matches_chronologically,
)

SURFACE_CODES: dict[str, int] = {
    "Hard": 0,
    "Clay": 1,
    "Grass": 2,
    "Carpet": 3,
}
UNKNOWN_SURFACE_CODE = -1

TOURNEY_LEVEL_CODES: dict[str, int] = {
    "G": 0,
    "M": 1,
    "F": 2,
    "A": 3,
    "O": 4,
    "D": 5,
}
UNKNOWN_TOURNEY_LEVEL_CODE = -1

METADATA_COLUMNS: tuple[str, ...] = (
    "match_uid",
    "tour",
    "tourney_id",
    "season",
    "tourney_date",
    "match_num",
    "round",
    "surface",
    "tourney_level",
    "best_of",
    "completion_status",
    "p1_id",
    "p2_id",
    "p1_win",
)

BASELINE_COLUMNS: tuple[str, ...] = (
    "p1_rank",
    "p2_rank",
    "p1_elo_before",
    "p2_elo_before",
    "p1_surface_elo_before",
    "p2_surface_elo_before",
    "p1_blended_elo_before",
    "p2_blended_elo_before",
)

# Strictly antisymmetric features: swapping (p1, p2) -> (p2, p1) negates every column.
ANTISYMMETRIC_FEATURE_COLUMNS: tuple[str, ...] = (
    # Pre-match Elo & experience
    "overall_elo_diff",
    "surface_elo_diff",
    "blended_elo_diff",
    "blended_elo_prob_centered",
    "log_matches_played_diff",
    "log_surface_matches_diff",
    # Antisymmetric Elo x tournament-context interactions
    "blended_elo_diff_x_bo5",
    "blended_elo_diff_x_slam",
    "surface_elo_diff_x_clay",
    "surface_elo_diff_x_grass",
    # Pre-match ranking & points
    "log_rank_diff",
    "log_rank_points_diff",
    "unranked_diff",
    # Rolling recent form (strictly prior rated matches)
    "form_win_rate_10_diff",
    "form_win_rate_25_diff",
    "surface_form_win_rate_15_diff",
    # Rolling weighted serve & return stats (strictly prior stat-valid matches)
    "rolling_service_pts_won_diff",
    "rolling_return_pts_won_diff",
    "rolling_ace_rate_diff",
    "rolling_df_rate_diff",
    "rolling_first_serve_won_diff",
    "rolling_bp_saved_diff",
    "rolling_bp_converted_diff",
    # Head-to-head (strictly prior rated matches)
    "h2h_win_diff",
    "h2h_smoothed_rate_diff",
    "h2h_surface_win_diff",
    # Player profile & physical attributes
    "age_diff",
    "height_diff",
    "lefty_diff",
    # Fatigue, rest & layoff approximations
    "log_days_since_prev_tourney_diff",
    "long_layoff_diff",
    "tourney_matches_played_diff",
    "tourney_minutes_played_diff",
    "recent_matches_14d_diff",
)

# Tournament-level context features (invariant to swapping p1 and p2).
CONTEXT_FEATURE_COLUMNS: tuple[str, ...] = (
    "is_best_of_5",
    "surface_code",
    "tourney_level_code",
    "draw_size",
)

ALL_FEATURE_COLUMNS: tuple[str, ...] = (
    ANTISYMMETRIC_FEATURE_COLUMNS + CONTEXT_FEATURE_COLUMNS
)

REQUIRED_INPUT_COLUMNS: tuple[str, ...] = (
    "match_uid",
    "tour",
    "tourney_id",
    "season",
    "tourney_date",
    "match_num",
    "round",
    "surface",
    "tourney_level",
    "best_of",
    "draw_size",
    "completion_status",
    "minutes",
    "has_stat_anomaly",
    "winner_id",
    "loser_id",
    "winner_elo_before",
    "loser_elo_before",
    "winner_matches_before",
    "loser_matches_before",
    "winner_surface_elo_before",
    "loser_surface_elo_before",
    "winner_surface_matches_before",
    "loser_surface_matches_before",
    "winner_rank",
    "loser_rank",
    "winner_rank_points",
    "loser_rank_points",
    "winner_age",
    "loser_age",
    "winner_height_cm",
    "loser_height_cm",
    "winner_hand",
    "loser_hand",
    "w_ace",
    "w_df",
    "w_svpt",
    "w_1st_in",
    "w_1st_won",
    "w_2nd_won",
    "w_bp_saved",
    "w_bp_faced",
    "l_ace",
    "l_df",
    "l_svpt",
    "l_1st_in",
    "l_1st_won",
    "l_2nd_won",
    "l_bp_saved",
    "l_bp_faced",
)

# Forbidden post-match columns that must never appear in feature matrices.
FORBIDDEN_LEAKAGE_COLUMNS: frozenset[str] = frozenset(
    {
        "score",
        "minutes",
        "winner_elo_after",
        "loser_elo_after",
        "winner_surface_elo_after",
        "loser_surface_elo_after",
        "w_ace",
        "w_df",
        "w_svpt",
        "w_1st_in",
        "w_1st_won",
        "w_2nd_won",
        "w_sv_gms",
        "w_bp_saved",
        "w_bp_faced",
        "l_ace",
        "l_df",
        "l_svpt",
        "l_1st_in",
        "l_1st_won",
        "l_2nd_won",
        "l_sv_gms",
        "l_bp_saved",
        "l_bp_faced",
    }
)


@dataclass(frozen=True, slots=True)
class FeatureConfig:
    """Hyperparameters governing rolling windows, blending, and eligibility."""

    surface_weight: float = 0.5
    elo_scale: float = 400.0
    form_window_short: int = 10
    form_window_long: int = 25
    surface_form_window: int = 15
    stat_window: int = 20
    recent_load_days: int = 14
    layoff_days_threshold: int = 180
    h2h_smoothing: float = 2.0
    rated_statuses: tuple[str, ...] = DEFAULT_UPDATE_STATUSES

    def __post_init__(self) -> None:
        if not (0.0 <= self.surface_weight <= 1.0):
            raise ValueError("surface_weight must lie in [0.0, 1.0].")
        if self.elo_scale <= 0.0:
            raise ValueError("elo_scale must be positive.")
        if self.form_window_short <= 0 or self.form_window_long < self.form_window_short:
            raise ValueError("form_window_long must be >= form_window_short > 0.")
        if self.surface_form_window <= 0:
            raise ValueError("surface_form_window must be positive.")
        if self.stat_window <= 0:
            raise ValueError("stat_window must be positive.")
        if self.recent_load_days <= 0:
            raise ValueError("recent_load_days must be positive.")
        if self.layoff_days_threshold <= 0:
            raise ValueError("layoff_days_threshold must be positive.")
        if self.h2h_smoothing <= 0.0:
            raise ValueError("h2h_smoothing must be positive.")
        if not self.rated_statuses:
            raise ValueError("rated_statuses must not be empty.")


DEFAULT_FEATURE_CONFIG = FeatureConfig()


@dataclass(frozen=True, slots=True)
class PlayerPreMatchSnapshot:
    """Complete strictly pre-match state for a single player entering a match."""

    overall_elo: float
    surface_elo: float | None
    matches_before: int
    surface_matches_before: int | None
    rank: float | None
    rank_points: float | None
    age: float | None
    height_cm: float | None
    hand: str | None
    form_win_rate_10: float | None
    form_win_rate_25: float | None
    surface_form_win_rate_15: float | None
    rolling_service_pts_won: float | None
    rolling_return_pts_won: float | None
    rolling_ace_rate: float | None
    rolling_df_rate: float | None
    rolling_first_serve_won: float | None
    rolling_bp_saved: float | None
    rolling_bp_converted: float | None
    days_since_prev_tourney: int | None
    tourney_matches_played: int
    tourney_minutes_played: float
    recent_matches_14d: int


@dataclass(slots=True)
class _PlayerRollingState:
    """Mutable chronological state tracked per `(tour, player_id)`."""

    recent_results: deque[int]
    surface_results: dict[str, deque[int]] = field(default_factory=dict)
    # Serve tuple: (ace, df, svpt, first_in, first_won, second_won, bp_saved, bp_faced)
    serve_window: deque[tuple[int, int, int, int, int, int, int, int]] = field(
        default_factory=deque
    )
    # Return tuple: (opp_svpt, opp_first_won, opp_second_won, opp_bp_saved, opp_bp_faced)
    return_window: deque[tuple[int, int, int, int, int]] = field(default_factory=deque)
    recent_match_dates: deque[date] = field(default_factory=deque)
    last_tourney_id: str | None = None
    last_tourney_date: date | None = None
    prev_tourney_date: date | None = None
    current_tourney_matches: int = 0
    current_tourney_minutes: float = 0.0
    last_rank: float | None = None
    last_rank_points: float | None = None
    last_age: float | None = None
    height_cm: float | None = None
    hand: str | None = None


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except TypeError:
        return False


def _opt_float(value: object) -> float | None:
    if _is_missing(value):
        return None
    val = float(value)
    return None if math.isnan(val) else val


def _opt_int(value: object) -> int | None:
    if _is_missing(value):
        return None
    return int(value)


def _opt_text(value: object) -> str | None:
    if _is_missing(value):
        return None
    text = str(value).strip()
    return text if text else None


def _to_date(value: object) -> date:
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.to_datetime(value, errors="raise").date()


def _safe_diff(a: float | None, b: float | None) -> float:
    if a is None or b is None:
        return float("nan")
    return float(a) - float(b)


def _safe_ratio(num: int | float, denom: int | float) -> float | None:
    if denom <= 0:
        return None
    return float(num) / float(denom)


def _deterministic_p1_is_winner(match_uid: str, seed: int) -> bool:
    """Hash `(seed, match_uid)` into a reproducible 50/50 boolean orientation."""
    digest = hashlib.blake2b(
        f"{seed}:{match_uid}".encode("utf-8"),
        digest_size=8,
    ).digest()
    return (digest[0] & 1) == 1


def encode_surface(surface: str | None) -> int:
    """Encode surface string into a stable integer code."""
    if surface is None:
        return UNKNOWN_SURFACE_CODE
    return SURFACE_CODES.get(surface, UNKNOWN_SURFACE_CODE)


def encode_tourney_level(tourney_level: str | None) -> int:
    """Encode tournament level string into a stable integer code."""
    if tourney_level is None:
        return UNKNOWN_TOURNEY_LEVEL_CODE
    return TOURNEY_LEVEL_CODES.get(tourney_level, UNKNOWN_TOURNEY_LEVEL_CODE)


def compute_pair_features(
    p1: PlayerPreMatchSnapshot,
    p2: PlayerPreMatchSnapshot,
    *,
    surface: str | None,
    tourney_level: str | None,
    best_of: int | None,
    draw_size: int | None,
    h2h_p1_wins: int,
    h2h_p2_wins: int,
    h2h_surface_p1_wins: int | None,
    h2h_surface_p2_wins: int | None,
    config: FeatureConfig = DEFAULT_FEATURE_CONFIG,
) -> dict[str, float]:
    """Compute strictly pre-match antisymmetric + context features for `(p1, p2)`.

    Shared by both historical dataset construction (`build_feature_dataset`) and
    live matchup inference (`predict_match`) to eliminate train-serve skew.
    """
    p1_blended = blended_elo(
        p1.overall_elo, p1.surface_elo, surface_weight=config.surface_weight
    )
    p2_blended = blended_elo(
        p2.overall_elo, p2.surface_elo, surface_weight=config.surface_weight
    )

    overall_elo_diff = p1.overall_elo - p2.overall_elo
    surface_elo_diff = _safe_diff(p1.surface_elo, p2.surface_elo)
    blended_elo_diff = p1_blended - p2_blended
    blended_prob = expected_win_probability(
        p1_blended, p2_blended, scale=config.elo_scale
    )

    log_matches_played_diff = math.log1p(p1.matches_before) - math.log1p(
        p2.matches_before
    )
    if p1.surface_matches_before is not None and p2.surface_matches_before is not None:
        log_surface_matches_diff = math.log1p(p1.surface_matches_before) - math.log1p(
            p2.surface_matches_before
        )
    else:
        log_surface_matches_diff = float("nan")

    is_bo5 = 1.0 if best_of == 5 else 0.0
    is_slam = 1.0 if tourney_level == "G" else 0.0
    surface_diff_or_zero = 0.0 if math.isnan(surface_elo_diff) else surface_elo_diff

    if p1.rank is not None and p2.rank is not None and p1.rank > 0 and p2.rank > 0:
        # Positive when p1 is higher-ranked (smaller rank number).
        log_rank_diff = math.log(p2.rank) - math.log(p1.rank)
    else:
        log_rank_diff = float("nan")

    if (
        p1.rank_points is not None
        and p2.rank_points is not None
        and p1.rank_points >= 0
        and p2.rank_points >= 0
    ):
        log_rank_points_diff = math.log1p(p1.rank_points) - math.log1p(p2.rank_points)
    else:
        log_rank_points_diff = float("nan")

    unranked_diff = float(p2.rank is None) - float(p1.rank is None)

    h2h_total = h2h_p1_wins + h2h_p2_wins
    h2h_win_diff = float(h2h_p1_wins - h2h_p2_wins)
    h2h_smoothed_rate_diff = h2h_win_diff / (h2h_total + config.h2h_smoothing)
    if (
        surface is not None
        and h2h_surface_p1_wins is not None
        and h2h_surface_p2_wins is not None
    ):
        h2h_surface_win_diff = float(h2h_surface_p1_wins - h2h_surface_p2_wins)
    else:
        h2h_surface_win_diff = float("nan")

    lefty_diff = float(p1.hand == "L") - float(p2.hand == "L")

    if (
        p1.days_since_prev_tourney is not None
        and p2.days_since_prev_tourney is not None
    ):
        log_days_diff = math.log1p(max(0, p1.days_since_prev_tourney)) - math.log1p(
            max(0, p2.days_since_prev_tourney)
        )
    else:
        log_days_diff = float("nan")

    p1_layoff = (
        p1.days_since_prev_tourney is not None
        and p1.days_since_prev_tourney > config.layoff_days_threshold
    )
    p2_layoff = (
        p2.days_since_prev_tourney is not None
        and p2.days_since_prev_tourney > config.layoff_days_threshold
    )
    long_layoff_diff = float(p1_layoff) - float(p2_layoff)

    return {
        "overall_elo_diff": overall_elo_diff,
        "surface_elo_diff": surface_elo_diff,
        "blended_elo_diff": blended_elo_diff,
        "blended_elo_prob_centered": blended_prob - 0.5,
        "log_matches_played_diff": log_matches_played_diff,
        "log_surface_matches_diff": log_surface_matches_diff,
        "blended_elo_diff_x_bo5": blended_elo_diff * is_bo5,
        "blended_elo_diff_x_slam": blended_elo_diff * is_slam,
        "surface_elo_diff_x_clay": (
            surface_diff_or_zero if surface == "Clay" else 0.0
        ),
        "surface_elo_diff_x_grass": (
            surface_diff_or_zero if surface == "Grass" else 0.0
        ),
        "log_rank_diff": log_rank_diff,
        "log_rank_points_diff": log_rank_points_diff,
        "unranked_diff": unranked_diff,
        "form_win_rate_10_diff": _safe_diff(p1.form_win_rate_10, p2.form_win_rate_10),
        "form_win_rate_25_diff": _safe_diff(p1.form_win_rate_25, p2.form_win_rate_25),
        "surface_form_win_rate_15_diff": _safe_diff(
            p1.surface_form_win_rate_15, p2.surface_form_win_rate_15
        ),
        "rolling_service_pts_won_diff": _safe_diff(
            p1.rolling_service_pts_won, p2.rolling_service_pts_won
        ),
        "rolling_return_pts_won_diff": _safe_diff(
            p1.rolling_return_pts_won, p2.rolling_return_pts_won
        ),
        "rolling_ace_rate_diff": _safe_diff(p1.rolling_ace_rate, p2.rolling_ace_rate),
        "rolling_df_rate_diff": _safe_diff(p1.rolling_df_rate, p2.rolling_df_rate),
        "rolling_first_serve_won_diff": _safe_diff(
            p1.rolling_first_serve_won, p2.rolling_first_serve_won
        ),
        "rolling_bp_saved_diff": _safe_diff(p1.rolling_bp_saved, p2.rolling_bp_saved),
        "rolling_bp_converted_diff": _safe_diff(
            p1.rolling_bp_converted, p2.rolling_bp_converted
        ),
        "h2h_win_diff": h2h_win_diff,
        "h2h_smoothed_rate_diff": h2h_smoothed_rate_diff,
        "h2h_surface_win_diff": h2h_surface_win_diff,
        "age_diff": _safe_diff(p1.age, p2.age),
        "height_diff": _safe_diff(p1.height_cm, p2.height_cm),
        "lefty_diff": lefty_diff,
        "log_days_since_prev_tourney_diff": log_days_diff,
        "long_layoff_diff": long_layoff_diff,
        "tourney_matches_played_diff": float(
            p1.tourney_matches_played - p2.tourney_matches_played
        ),
        "tourney_minutes_played_diff": float(
            p1.tourney_minutes_played - p2.tourney_minutes_played
        ),
        "recent_matches_14d_diff": float(
            p1.recent_matches_14d - p2.recent_matches_14d
        ),
        "is_best_of_5": is_bo5,
        "surface_code": float(encode_surface(surface)),
        "tourney_level_code": float(encode_tourney_level(tourney_level)),
        "draw_size": float(draw_size) if draw_size is not None else float("nan"),
    }


def negate_antisymmetric_features(
    features: pd.DataFrame,
    columns: tuple[str, ...] | list[str] | None = None,
) -> pd.DataFrame:
    """Return a copy of `features` corresponding to swapping `(p1, p2) -> (p2, p1)`.

    Every column in `ANTISYMMETRIC_FEATURE_COLUMNS` present in `features` is
    negated while tournament context columns remain unchanged.
    """
    flipped = features.copy()
    target_cols = (
        ANTISYMMETRIC_FEATURE_COLUMNS if columns is None else tuple(columns)
    )
    for col in target_cols:
        if col in flipped.columns:
            flipped[col] = -flipped[col]
    return flipped


class PlayerStateTracker:
    """Chronological per-tour player & H2H state tracker with strict pre-match reads."""

    def __init__(self, config: FeatureConfig = DEFAULT_FEATURE_CONFIG) -> None:
        self.config = config
        self._players: dict[tuple[str, int], _PlayerRollingState] = {}
        self._h2h: dict[tuple[str, int, int], int] = {}
        self._h2h_surface: dict[tuple[str, int, int, str], int] = {}
        self._latest_date_by_tour: dict[str, date] = {}

    def _get_player(self, tour: str, player_id: int) -> _PlayerRollingState:
        key = (tour, player_id)
        state = self._players.get(key)
        if state is None:
            state = _PlayerRollingState(
                recent_results=deque(maxlen=self.config.form_window_long),
                serve_window=deque(maxlen=self.config.stat_window),
                return_window=deque(maxlen=self.config.stat_window),
            )
            self._players[key] = state
        return state

    def latest_date(self, tour: str) -> date | None:
        """Return the latest `tourney_date` observed for `tour`."""
        return self._latest_date_by_tour.get(tour.strip().lower())

    def get_h2h_wins(
        self,
        tour: str,
        player_id: int,
        opponent_id: int,
        *,
        surface: str | None = None,
    ) -> int:
        """Return prior rated wins by `player_id` over `opponent_id`."""
        tour_code = tour.strip().lower()
        if surface is None:
            return self._h2h.get((tour_code, player_id, opponent_id), 0)
        return self._h2h_surface.get((tour_code, player_id, opponent_id, surface), 0)

    def _summarize_rolling_stats(
        self,
        state: _PlayerRollingState,
        surface: str | None,
        tourney_id: str,
        match_date: date,
    ) -> dict[str, object]:
        cfg = self.config
        n_recent = len(state.recent_results)
        if n_recent > 0:
            short_slice = list(state.recent_results)[-cfg.form_window_short :]
            form_10: float | None = sum(short_slice) / len(short_slice)
            form_25: float | None = sum(state.recent_results) / n_recent
        else:
            form_10 = None
            form_25 = None

        surf_form: float | None = None
        if surface is not None:
            s_deque = state.surface_results.get(surface)
            if s_deque:
                surf_form = sum(s_deque) / len(s_deque)

        # Weighted serve ratios across prior stat-valid matches.
        if state.serve_window:
            sum_ace = sum_df = sum_svpt = sum_1st_in = 0
            sum_1st_won = sum_2nd_won = sum_bp_saved = sum_bp_faced = 0
            for (
                ace,
                df,
                svpt,
                first_in,
                first_won,
                second_won,
                bp_saved,
                bp_faced,
            ) in state.serve_window:
                sum_ace += ace
                sum_df += df
                sum_svpt += svpt
                sum_1st_in += first_in
                sum_1st_won += first_won
                sum_2nd_won += second_won
                sum_bp_saved += bp_saved
                sum_bp_faced += bp_faced

            spw = _safe_ratio(sum_1st_won + sum_2nd_won, sum_svpt)
            ace_rate = _safe_ratio(sum_ace, sum_svpt)
            df_rate = _safe_ratio(sum_df, sum_svpt)
            first_won_pct = _safe_ratio(sum_1st_won, sum_1st_in)
            bp_saved_pct = _safe_ratio(sum_bp_saved, sum_bp_faced)
        else:
            spw = ace_rate = df_rate = first_won_pct = bp_saved_pct = None

        # Weighted return ratios across prior stat-valid matches.
        if state.return_window:
            sum_opp_svpt = sum_ret_won = sum_opp_bp_faced = sum_bp_conv = 0
            for (
                opp_svpt,
                opp_first_won,
                opp_second_won,
                opp_bp_saved,
                opp_bp_faced,
            ) in state.return_window:
                sum_opp_svpt += opp_svpt
                sum_ret_won += opp_svpt - opp_first_won - opp_second_won
                sum_opp_bp_faced += opp_bp_faced
                sum_bp_conv += opp_bp_faced - opp_bp_saved

            rpw = _safe_ratio(sum_ret_won, sum_opp_svpt)
            bp_conv_pct = _safe_ratio(sum_bp_conv, sum_opp_bp_faced)
        else:
            rpw = bp_conv_pct = None

        # Fatigue & layoff metrics relative to (tourney_id, match_date).
        if state.last_tourney_id is None:
            days_since_prev: int | None = None
            tourney_matches = 0
            tourney_minutes = 0.0
        elif state.last_tourney_id == tourney_id:
            if state.prev_tourney_date is not None:
                days_since_prev = max(0, (match_date - state.prev_tourney_date).days)
            else:
                days_since_prev = None
            tourney_matches = state.current_tourney_matches
            tourney_minutes = state.current_tourney_minutes
        else:
            assert state.last_tourney_date is not None
            days_since_prev = max(0, (match_date - state.last_tourney_date).days)
            tourney_matches = 0
            tourney_minutes = 0.0

        # Prune dates outside the rolling `recent_load_days` window.
        recent_count = 0
        for prev_day in state.recent_match_dates:
            delta = (match_date - prev_day).days
            if 0 <= delta <= cfg.recent_load_days:
                recent_count += 1

        return {
            "form_win_rate_10": form_10,
            "form_win_rate_25": form_25,
            "surface_form_win_rate_15": surf_form,
            "rolling_service_pts_won": spw,
            "rolling_return_pts_won": rpw,
            "rolling_ace_rate": ace_rate,
            "rolling_df_rate": df_rate,
            "rolling_first_serve_won": first_won_pct,
            "rolling_bp_saved": bp_saved_pct,
            "rolling_bp_converted": bp_conv_pct,
            "days_since_prev_tourney": days_since_prev,
            "tourney_matches_played": tourney_matches,
            "tourney_minutes_played": tourney_minutes,
            "recent_matches_14d": recent_count,
        }

    def snapshot_for_match(
        self,
        *,
        tour: str,
        player_id: int,
        surface: str | None,
        tourney_id: str,
        match_date: date,
        overall_elo: float,
        surface_elo: float | None,
        matches_before: int,
        surface_matches_before: int | None,
        rank: float | None,
        rank_points: float | None,
        age: float | None,
        height_cm: float | None,
        hand: str | None,
    ) -> PlayerPreMatchSnapshot:
        """Build a pre-match snapshot combining tracked history with match-time metadata."""
        tour_code = tour.strip().lower()
        state = self._players.get((tour_code, player_id))
        if state is None:
            rolling = {
                "form_win_rate_10": None,
                "form_win_rate_25": None,
                "surface_form_win_rate_15": None,
                "rolling_service_pts_won": None,
                "rolling_return_pts_won": None,
                "rolling_ace_rate": None,
                "rolling_df_rate": None,
                "rolling_first_serve_won": None,
                "rolling_bp_saved": None,
                "rolling_bp_converted": None,
                "days_since_prev_tourney": None,
                "tourney_matches_played": 0,
                "tourney_minutes_played": 0.0,
                "recent_matches_14d": 0,
            }
        else:
            rolling = self._summarize_rolling_stats(
                state, surface=surface, tourney_id=tourney_id, match_date=match_date
            )

        return PlayerPreMatchSnapshot(
            overall_elo=float(overall_elo),
            surface_elo=surface_elo,
            matches_before=int(matches_before),
            surface_matches_before=surface_matches_before,
            rank=rank,
            rank_points=rank_points,
            age=age,
            height_cm=height_cm,
            hand=hand,
            form_win_rate_10=rolling["form_win_rate_10"],  # type: ignore[arg-type]
            form_win_rate_25=rolling["form_win_rate_25"],  # type: ignore[arg-type]
            surface_form_win_rate_15=rolling["surface_form_win_rate_15"],  # type: ignore[arg-type]
            rolling_service_pts_won=rolling["rolling_service_pts_won"],  # type: ignore[arg-type]
            rolling_return_pts_won=rolling["rolling_return_pts_won"],  # type: ignore[arg-type]
            rolling_ace_rate=rolling["rolling_ace_rate"],  # type: ignore[arg-type]
            rolling_df_rate=rolling["rolling_df_rate"],  # type: ignore[arg-type]
            rolling_first_serve_won=rolling["rolling_first_serve_won"],  # type: ignore[arg-type]
            rolling_bp_saved=rolling["rolling_bp_saved"],  # type: ignore[arg-type]
            rolling_bp_converted=rolling["rolling_bp_converted"],  # type: ignore[arg-type]
            days_since_prev_tourney=rolling["days_since_prev_tourney"],  # type: ignore[arg-type]
            tourney_matches_played=rolling["tourney_matches_played"],  # type: ignore[arg-type]
            tourney_minutes_played=rolling["tourney_minutes_played"],  # type: ignore[arg-type]
            recent_matches_14d=rolling["recent_matches_14d"],  # type: ignore[arg-type]
        )

    def get_latest_player_metadata(self, tour: str, player_id: int) -> dict[str, object]:
        """Return latest observed rank, rank_points, age, date, height, and hand."""
        state = self._players.get((tour.strip().lower(), player_id))
        if state is None:
            return {
                "last_rank": None,
                "last_rank_points": None,
                "last_age": None,
                "last_tourney_date": None,
                "height_cm": None,
                "hand": None,
            }
        return {
            "last_rank": state.last_rank,
            "last_rank_points": state.last_rank_points,
            "last_age": state.last_age,
            "last_tourney_date": state.last_tourney_date,
            "height_cm": state.height_cm,
            "hand": state.hand,
        }

    def update_after_match(
        self,
        *,
        tour: str,
        tourney_id: str,
        match_date: date,
        surface: str | None,
        completion_status: str,
        minutes: float | None,
        has_stat_anomaly: bool,
        winner_id: int,
        loser_id: int,
        winner_rank: float | None,
        loser_rank: float | None,
        winner_rank_points: float | None,
        loser_rank_points: float | None,
        winner_age: float | None,
        loser_age: float | None,
        winner_height_cm: float | None,
        loser_height_cm: float | None,
        winner_hand: str | None,
        loser_hand: str | None,
        w_serve_stats: tuple[int, int, int, int, int, int, int, int] | None,
        l_serve_stats: tuple[int, int, int, int, int, int, int, int] | None,
    ) -> None:
        """Advance rolling, H2H, and fatigue state strictly *after* a match completes."""
        tour_code = tour.strip().lower()
        status = completion_status.strip().lower()

        prev_latest = self._latest_date_by_tour.get(tour_code)
        if prev_latest is None or match_date > prev_latest:
            self._latest_date_by_tour[tour_code] = match_date

        w_state = self._get_player(tour_code, winner_id)
        l_state = self._get_player(tour_code, loser_id)

        # Keep latest observed pre-match metadata for live inference fallback.
        if winner_rank is not None:
            w_state.last_rank = winner_rank
        if winner_rank_points is not None:
            w_state.last_rank_points = winner_rank_points
        if winner_age is not None:
            w_state.last_age = winner_age
        if winner_height_cm is not None:
            w_state.height_cm = winner_height_cm
        if winner_hand is not None:
            w_state.hand = winner_hand

        if loser_rank is not None:
            l_state.last_rank = loser_rank
        if loser_rank_points is not None:
            l_state.last_rank_points = loser_rank_points
        if loser_age is not None:
            l_state.last_age = loser_age
        if loser_height_cm is not None:
            l_state.height_cm = loser_height_cm
        if loser_hand is not None:
            l_state.hand = loser_hand

        if status not in self.config.rated_statuses:
            return

        # 1. Rolling form (overall & per surface)
        w_state.recent_results.append(1)
        l_state.recent_results.append(0)
        if surface is not None:
            w_surf = w_state.surface_results.setdefault(
                surface, deque(maxlen=self.config.surface_form_window)
            )
            l_surf = l_state.surface_results.setdefault(
                surface, deque(maxlen=self.config.surface_form_window)
            )
            w_surf.append(1)
            l_surf.append(0)

        # 2. Head-to-head counts (overall & per surface)
        h2h_key = (tour_code, winner_id, loser_id)
        self._h2h[h2h_key] = self._h2h.get(h2h_key, 0) + 1
        if surface is not None:
            h2h_s_key = (tour_code, winner_id, loser_id, surface)
            self._h2h_surface[h2h_s_key] = self._h2h_surface.get(h2h_s_key, 0) + 1

        # 3. Rolling serve & return stats (excluding stat anomalies and walkovers)
        if not has_stat_anomaly:
            if w_serve_stats is not None:
                w_state.serve_window.append(w_serve_stats)
                l_state.return_window.append(
                    (
                        w_serve_stats[2],  # svpt
                        w_serve_stats[4],  # 1st_won
                        w_serve_stats[5],  # 2nd_won
                        w_serve_stats[6],  # bp_saved
                        w_serve_stats[7],  # bp_faced
                    )
                )
            if l_serve_stats is not None:
                l_state.serve_window.append(l_serve_stats)
                w_state.return_window.append(
                    (
                        l_serve_stats[2],  # svpt
                        l_serve_stats[4],  # 1st_won
                        l_serve_stats[5],  # 2nd_won
                        l_serve_stats[6],  # bp_saved
                        l_serve_stats[7],  # bp_faced
                    )
                )

        # 4. Fatigue, tournament progression & recent-match dates
        match_minutes = float(minutes) if minutes is not None and minutes > 0 else 0.0
        for p_state in (w_state, l_state):
            if p_state.last_tourney_id != tourney_id:
                p_state.prev_tourney_date = p_state.last_tourney_date
                p_state.last_tourney_id = tourney_id
                p_state.last_tourney_date = match_date
                p_state.current_tourney_matches = 1
                p_state.current_tourney_minutes = match_minutes
            else:
                p_state.current_tourney_matches += 1
                p_state.current_tourney_minutes += match_minutes

            p_state.recent_match_dates.append(match_date)
            while (
                p_state.recent_match_dates
                and (match_date - p_state.recent_match_dates[0]).days
                > self.config.recent_load_days
            ):
                p_state.recent_match_dates.popleft()


def _extract_serve_tuple(
    ace: object,
    df: object,
    svpt: object,
    first_in: object,
    first_won: object,
    second_won: object,
    bp_saved: object,
    bp_faced: object,
) -> tuple[int, int, int, int, int, int, int, int] | None:
    """Return a clean integer serve tuple or None if any stat is missing or svpt <= 0."""
    raw = (ace, df, svpt, first_in, first_won, second_won, bp_saved, bp_faced)
    if any(_is_missing(v) for v in raw):
        return None
    svpt_int = int(svpt)  # type: ignore[arg-type]
    if svpt_int <= 0:
        return None
    return (
        int(ace),  # type: ignore[arg-type]
        int(df),  # type: ignore[arg-type]
        svpt_int,
        int(first_in),  # type: ignore[arg-type]
        int(first_won),  # type: ignore[arg-type]
        int(second_won),  # type: ignore[arg-type]
        int(bp_saved),  # type: ignore[arg-type]
        int(bp_faced),  # type: ignore[arg-type]
    )


def _validate_input_matches(matches: pd.DataFrame) -> None:
    missing = [col for col in REQUIRED_INPUT_COLUMNS if col not in matches.columns]
    if missing:
        raise ValueError(f"Missing required column(s) for feature pipeline: {missing}")
    if matches["match_uid"].duplicated().any():
        dup = matches.loc[matches["match_uid"].duplicated(), "match_uid"].iloc[0]
        raise ValueError(f"Duplicate match_uid detected: {dup!r}")
    if (matches["winner_id"] == matches["loser_id"]).any():
        bad = matches.loc[matches["winner_id"] == matches["loser_id"], "match_uid"].iloc[0]
        raise ValueError(f"Self-match detected on match_uid={bad!r}")


def build_feature_dataset(
    matches: pd.DataFrame,
    *,
    config: FeatureConfig = DEFAULT_FEATURE_CONFIG,
    seed: int = 42,
    include_non_rated: bool = False,
    return_tracker: bool = False,
) -> pd.DataFrame | tuple[pd.DataFrame, PlayerStateTracker]:
    """Build a leakage-free symmetric `p1`/`p2` dataset from chronological matches.

    Parameters
    ----------
    matches:
        DataFrame with `REQUIRED_INPUT_COLUMNS` (containing `match_elo.*_before`
        ratings and pre-match player metadata). May arrive in any row order.
    config:
        Feature window sizes, Elo surface weight, and eligibility statuses.
    seed:
        Fixed seed for deterministic 50/50 `p1`/`p2` assignment per `match_uid`.
    include_non_rated:
        When False (default), returns only rated matches (`completed`, `retired`)
        suitable for model training and evaluation. Non-rated matches never
        mutate rolling/H2H/fatigue state either way.
    return_tracker:
        When True, returns `(dataset, tracker)` so callers (e.g., live inference)
        can reuse the end-of-history `PlayerStateTracker`.
    """
    _validate_input_matches(matches)

    tracker = PlayerStateTracker(config=config)
    all_output_cols = list(METADATA_COLUMNS + BASELINE_COLUMNS + ALL_FEATURE_COLUMNS)

    if matches.empty:
        empty_df = pd.DataFrame(columns=all_output_cols)
        return (empty_df, tracker) if return_tracker else empty_df

    ordered = sort_matches_chronologically(matches)
    rated_statuses = set(config.rated_statuses)
    records: list[dict[str, object]] = []

    cols_iter = zip(
        ordered["match_uid"].tolist(),
        ordered["tour"].tolist(),
        ordered["tourney_id"].tolist(),
        ordered["season"].tolist(),
        ordered["tourney_date"].tolist(),
        ordered["match_num"].tolist(),
        ordered["round"].tolist(),
        ordered["surface"].tolist(),
        ordered["tourney_level"].tolist(),
        ordered["best_of"].tolist(),
        ordered["draw_size"].tolist(),
        ordered["completion_status"].tolist(),
        ordered["minutes"].tolist(),
        ordered["has_stat_anomaly"].tolist(),
        ordered["winner_id"].tolist(),
        ordered["loser_id"].tolist(),
        ordered["winner_elo_before"].tolist(),
        ordered["loser_elo_before"].tolist(),
        ordered["winner_matches_before"].tolist(),
        ordered["loser_matches_before"].tolist(),
        ordered["winner_surface_elo_before"].tolist(),
        ordered["loser_surface_elo_before"].tolist(),
        ordered["winner_surface_matches_before"].tolist(),
        ordered["loser_surface_matches_before"].tolist(),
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

    for row in cols_iter:
        (
            raw_uid,
            raw_tour,
            raw_tourney_id,
            raw_season,
            raw_date,
            raw_match_num,
            raw_round,
            raw_surface,
            raw_level,
            raw_best_of,
            raw_draw_size,
            raw_status,
            raw_minutes,
            raw_anomaly,
            raw_w_id,
            raw_l_id,
            raw_w_elo,
            raw_l_elo,
            raw_w_n,
            raw_l_n,
            raw_ws_elo,
            raw_ls_elo,
            raw_ws_n,
            raw_ls_n,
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

        match_uid = str(raw_uid)
        tour_code = str(raw_tour).strip().lower()
        tourney_id = str(raw_tourney_id)
        season = int(raw_season)
        match_date = _to_date(raw_date)
        match_num = int(raw_match_num)
        round_name = _opt_text(raw_round)
        surface = _opt_text(raw_surface)
        tourney_level = _opt_text(raw_level)
        best_of = _opt_int(raw_best_of)
        draw_size = _opt_int(raw_draw_size)
        status = str(raw_status).strip().lower()
        minutes = _opt_float(raw_minutes)
        has_anomaly = False if _is_missing(raw_anomaly) else bool(raw_anomaly)

        winner_id = int(raw_w_id)
        loser_id = int(raw_l_id)
        w_elo = float(raw_w_elo)
        l_elo = float(raw_l_elo)
        w_n = int(raw_w_n)
        l_n = int(raw_l_n)
        ws_elo = _opt_float(raw_ws_elo)
        ls_elo = _opt_float(raw_ls_elo)
        ws_n = _opt_int(raw_ws_n)
        ls_n = _opt_int(raw_ls_n)
        w_rank = _opt_float(raw_w_rank)
        l_rank = _opt_float(raw_l_rank)
        w_pts = _opt_float(raw_w_pts)
        l_pts = _opt_float(raw_l_pts)
        w_age = _opt_float(raw_w_age)
        l_age = _opt_float(raw_l_age)
        w_ht = _opt_float(raw_w_ht)
        l_ht = _opt_float(raw_l_ht)
        w_hand = _opt_text(raw_w_hand)
        l_hand = _opt_text(raw_l_hand)

        # Step 1: Emit strictly pre-match features BEFORE updating state.
        if include_non_rated or status in rated_statuses:
            w_snap = tracker.snapshot_for_match(
                tour=tour_code,
                player_id=winner_id,
                surface=surface,
                tourney_id=tourney_id,
                match_date=match_date,
                overall_elo=w_elo,
                surface_elo=ws_elo,
                matches_before=w_n,
                surface_matches_before=ws_n,
                rank=w_rank,
                rank_points=w_pts,
                age=w_age,
                height_cm=w_ht,
                hand=w_hand,
            )
            l_snap = tracker.snapshot_for_match(
                tour=tour_code,
                player_id=loser_id,
                surface=surface,
                tourney_id=tourney_id,
                match_date=match_date,
                overall_elo=l_elo,
                surface_elo=ls_elo,
                matches_before=l_n,
                surface_matches_before=ls_n,
                rank=l_rank,
                rank_points=l_pts,
                age=l_age,
                height_cm=l_ht,
                hand=l_hand,
            )

            p1_is_winner = _deterministic_p1_is_winner(match_uid, seed)
            if p1_is_winner:
                p1_id, p2_id = winner_id, loser_id
                p1_snap, p2_snap = w_snap, l_snap
                p1_win = 1
            else:
                p1_id, p2_id = loser_id, winner_id
                p1_snap, p2_snap = l_snap, w_snap
                p1_win = 0

            h2h_p1 = tracker.get_h2h_wins(tour_code, p1_id, p2_id)
            h2h_p2 = tracker.get_h2h_wins(tour_code, p2_id, p1_id)
            if surface is not None:
                h2h_s_p1: int | None = tracker.get_h2h_wins(
                    tour_code, p1_id, p2_id, surface=surface
                )
                h2h_s_p2: int | None = tracker.get_h2h_wins(
                    tour_code, p2_id, p1_id, surface=surface
                )
            else:
                h2h_s_p1 = None
                h2h_s_p2 = None

            feats = compute_pair_features(
                p1_snap,
                p2_snap,
                surface=surface,
                tourney_level=tourney_level,
                best_of=best_of,
                draw_size=draw_size,
                h2h_p1_wins=h2h_p1,
                h2h_p2_wins=h2h_p2,
                h2h_surface_p1_wins=h2h_s_p1,
                h2h_surface_p2_wins=h2h_s_p2,
                config=config,
            )

            p1_blended = blended_elo(
                p1_snap.overall_elo,
                p1_snap.surface_elo,
                surface_weight=config.surface_weight,
            )
            p2_blended = blended_elo(
                p2_snap.overall_elo,
                p2_snap.surface_elo,
                surface_weight=config.surface_weight,
            )

            record: dict[str, object] = {
                "match_uid": match_uid,
                "tour": tour_code,
                "tourney_id": tourney_id,
                "season": season,
                "tourney_date": match_date,
                "match_num": match_num,
                "round": round_name,
                "surface": surface,
                "tourney_level": tourney_level,
                "best_of": best_of,
                "completion_status": status,
                "p1_id": p1_id,
                "p2_id": p2_id,
                "p1_win": p1_win,
                "p1_rank": p1_snap.rank if p1_snap.rank is not None else np.nan,
                "p2_rank": p2_snap.rank if p2_snap.rank is not None else np.nan,
                "p1_elo_before": p1_snap.overall_elo,
                "p2_elo_before": p2_snap.overall_elo,
                "p1_surface_elo_before": (
                    p1_snap.surface_elo if p1_snap.surface_elo is not None else np.nan
                ),
                "p2_surface_elo_before": (
                    p2_snap.surface_elo if p2_snap.surface_elo is not None else np.nan
                ),
                "p1_blended_elo_before": p1_blended,
                "p2_blended_elo_before": p2_blended,
            }
            record.update(feats)
            records.append(record)

        # Step 2: Advance state strictly AFTER emitting pre-match features.
        w_serve = _extract_serve_tuple(
            w_ace, w_df, w_svpt, w_1st_in, w_1st_won, w_2nd_won, w_bp_saved, w_bp_faced
        )
        l_serve = _extract_serve_tuple(
            l_ace, l_df, l_svpt, l_1st_in, l_1st_won, l_2nd_won, l_bp_saved, l_bp_faced
        )
        tracker.update_after_match(
            tour=tour_code,
            tourney_id=tourney_id,
            match_date=match_date,
            surface=surface,
            completion_status=status,
            minutes=minutes,
            has_stat_anomaly=has_anomaly,
            winner_id=winner_id,
            loser_id=loser_id,
            winner_rank=w_rank,
            loser_rank=l_rank,
            winner_rank_points=w_pts,
            loser_rank_points=l_pts,
            winner_age=w_age,
            loser_age=l_age,
            winner_height_cm=w_ht,
            loser_height_cm=l_ht,
            winner_hand=w_hand,
            loser_hand=l_hand,
            w_serve_stats=w_serve,
            l_serve_stats=l_serve,
        )

    dataset = pd.DataFrame(records, columns=all_output_cols)
    if not dataset.empty:
        dataset["p1_win"] = dataset["p1_win"].astype("int64")
        dataset["season"] = dataset["season"].astype("int64")
        for col in ALL_FEATURE_COLUMNS:
            dataset[col] = dataset[col].astype("float64")

    return (dataset, tracker) if return_tracker else dataset


# Strictly selects ONLY `match_elo.*_before` columns (never `*_after`) and never
# selects `matches.score`.
_FETCH_FEATURES_SQL = """
SELECT
    m.match_uid,
    m.tour,
    m.tourney_id,
    t.season,
    t.tourney_date,
    m.match_num,
    m.round,
    t.surface,
    t.tourney_level,
    m.best_of,
    t.draw_size,
    m.completion_status,
    m.minutes,
    m.has_stat_anomaly,
    m.winner_id,
    m.loser_id,
    e.winner_elo_before,
    e.loser_elo_before,
    e.winner_matches_before,
    e.loser_matches_before,
    e.winner_surface_elo_before,
    e.loser_surface_elo_before,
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
WHERE m.tour = %s
ORDER BY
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
    END,
    m.match_num
"""


def fetch_matches_for_features(
    conn: psycopg.Connection,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch matches joined with strictly pre-match `match_elo.*_before` columns."""
    normalized_tour = normalize_tour(tour)
    with conn.cursor() as cur:
        cur.execute(_FETCH_FEATURES_SQL, (normalized_tour,))
        rows = cur.fetchall()
        columns = [desc[0] for desc in cur.description or ()]
    return pd.DataFrame(rows, columns=columns)
