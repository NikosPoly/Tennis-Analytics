"""Chronological per-tour player & H2H rolling state tracker for match prediction.

Maintains strictly pre-match rolling form, weighted serve/return statistics,
head-to-head counts, and fatigue/layoff state in canonical match order so both
historical dataset construction (`features.py`) and live inference (`inference.py`)
share one state-transition implementation with zero train-serve skew.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

from tennis_analytics.elo import DEFAULT_UPDATE_STATUSES, sort_matches_chronologically

ServeTuple = tuple[int, int, int, int, int, int, int, int]

STATE_UPDATE_COLUMNS: tuple[str, ...] = (
    "tour",
    "tourney_id",
    "tourney_date",
    "surface",
    "completion_status",
    "minutes",
    "has_stat_anomaly",
    "winner_id",
    "loser_id",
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


@dataclass(frozen=True, slots=True)
class ParsedMatchState:
    """Normalized match fields used to advance `PlayerStateTracker` after a match."""

    tour: str
    tourney_id: str
    match_date: date
    surface: str | None
    completion_status: str
    minutes: float | None
    has_stat_anomaly: bool
    winner_id: int
    loser_id: int
    winner_rank: float | None
    loser_rank: float | None
    winner_rank_points: float | None
    loser_rank_points: float | None
    winner_age: float | None
    loser_age: float | None
    winner_height_cm: float | None
    loser_height_cm: float | None
    winner_hand: str | None
    loser_hand: str | None
    w_serve_stats: ServeTuple | None
    l_serve_stats: ServeTuple | None


@dataclass(slots=True)
class _PlayerRollingState:
    """Mutable chronological state tracked per `(tour, player_id)`."""

    recent_results: deque[int]
    surface_results: dict[str, deque[int]] = field(default_factory=dict)
    # Serve tuple: (ace, df, svpt, first_in, first_won, second_won, bp_saved, bp_faced)
    serve_window: deque[ServeTuple] = field(default_factory=deque)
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


def is_missing(value: object) -> bool:
    """Return True if `value` is None, NaN, or pd.NA."""
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except TypeError:
        return False


def opt_float(value: object) -> float | None:
    """Convert a scalar value to float, returning None when missing or NaN."""
    if is_missing(value):
        return None
    val = float(value)  # type: ignore[arg-type]
    return None if math.isnan(val) else val


def opt_int(value: object) -> int | None:
    """Convert a scalar value to int, returning None when missing."""
    if is_missing(value):
        return None
    return int(value)  # type: ignore[arg-type]


def opt_text(value: object) -> str | None:
    """Return stripped text or None for missing/blank values."""
    if is_missing(value):
        return None
    text = str(value).strip()
    return text if text else None


def to_date(value: object) -> date:
    """Convert date, datetime, Timestamp, or ISO string into `datetime.date`."""
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.to_datetime(value, errors="raise").date()


def _safe_ratio(num: int | float, denom: int | float) -> float | None:
    if denom <= 0:
        return None
    return float(num) / float(denom)


def extract_serve_tuple(
    ace: object,
    df: object,
    svpt: object,
    first_in: object,
    first_won: object,
    second_won: object,
    bp_saved: object,
    bp_faced: object,
) -> ServeTuple | None:
    """Return a clean integer serve tuple or None if any stat is missing or svpt <= 0."""
    raw = (ace, df, svpt, first_in, first_won, second_won, bp_saved, bp_faced)
    if any(is_missing(v) for v in raw):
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


def iter_parsed_match_states(ordered: pd.DataFrame) -> Iterator[ParsedMatchState]:
    """Yield normalized `ParsedMatchState` entries from a sorted matches DataFrame."""
    rows = zip(
        *(ordered[col].tolist() for col in STATE_UPDATE_COLUMNS),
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

        yield ParsedMatchState(
            tour=str(raw_tour).strip().lower(),
            tourney_id=str(raw_tourney_id),
            match_date=to_date(raw_date),
            surface=opt_text(raw_surface),
            completion_status=str(raw_status).strip().lower(),
            minutes=opt_float(raw_minutes),
            has_stat_anomaly=False if is_missing(raw_anomaly) else bool(raw_anomaly),
            winner_id=int(raw_w_id),
            loser_id=int(raw_l_id),
            winner_rank=opt_float(raw_w_rank),
            loser_rank=opt_float(raw_l_rank),
            winner_rank_points=opt_float(raw_w_pts),
            loser_rank_points=opt_float(raw_l_pts),
            winner_age=opt_float(raw_w_age),
            loser_age=opt_float(raw_l_age),
            winner_height_cm=opt_float(raw_w_ht),
            loser_height_cm=opt_float(raw_l_ht),
            winner_hand=opt_text(raw_w_hand),
            loser_hand=opt_text(raw_l_hand),
            w_serve_stats=extract_serve_tuple(
                w_ace, w_df, w_svpt, w_1st_in, w_1st_won, w_2nd_won, w_bp_saved, w_bp_faced
            ),
            l_serve_stats=extract_serve_tuple(
                l_ace, l_df, l_svpt, l_1st_in, l_1st_won, l_2nd_won, l_bp_saved, l_bp_faced
            ),
        )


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
            rolling: dict[str, object] = {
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

    def update_from_parsed_match(self, match: ParsedMatchState) -> None:
        """Advance rolling, H2H, and fatigue state from a `ParsedMatchState`."""
        self.update_after_match(
            tour=match.tour,
            tourney_id=match.tourney_id,
            match_date=match.match_date,
            surface=match.surface,
            completion_status=match.completion_status,
            minutes=match.minutes,
            has_stat_anomaly=match.has_stat_anomaly,
            winner_id=match.winner_id,
            loser_id=match.loser_id,
            winner_rank=match.winner_rank,
            loser_rank=match.loser_rank,
            winner_rank_points=match.winner_rank_points,
            loser_rank_points=match.loser_rank_points,
            winner_age=match.winner_age,
            loser_age=match.loser_age,
            winner_height_cm=match.winner_height_cm,
            loser_height_cm=match.loser_height_cm,
            winner_hand=match.winner_hand,
            loser_hand=match.loser_hand,
            w_serve_stats=match.w_serve_stats,
            l_serve_stats=match.l_serve_stats,
        )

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
        w_serve_stats: ServeTuple | None,
        l_serve_stats: ServeTuple | None,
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
    for parsed in iter_parsed_match_states(ordered):
        tracker.update_from_parsed_match(parsed)
    return tracker
