"""Pure chronological overall and surface Elo engine and baseline evaluation.

Computes strictly pre-match (`*_before`) and post-match (`*_after`) overall and
surface-specific Elo ratings per tour in deterministic chronological order:

    (tour, tourney_date, tourney_id, round_order, match_num)

Key conventions:
- Initial rating is 1500.0 for overall Elo and for each distinct surface.
- Dynamic K-factor follows the FiveThirtyEight / Tennis Abstract formulation:
  `K(n) = k_numerator / (n + k_offset) ** k_shape`, scaled by
  `grand_slam_k_multiplier` (1.1 by default) for Grand Slam (`tourney_level == 'G'`)
  matches.
- By default, `completed` and `retired` matches update Elo, whereas `walkover`,
  `abandoned`, and `default` matches keep `elo_updated = False` with
  `*_after = *_before` and unchanged prior match counts.
- Matches with `surface IS NULL` still update overall Elo while leaving all
  surface Elo columns `NULL` so unknown surfaces never pollute surface pools.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.cleaning import normalize_tour
from tennis_analytics.db import DEFAULT_SCHEMA_PATH, apply_schema, upsert_dataframe

MATCH_ELO_COLUMNS: tuple[str, ...] = (
    "match_uid",
    "tour",
    "surface",
    "elo_updated",
    "winner_elo_before",
    "winner_elo_after",
    "loser_elo_before",
    "loser_elo_after",
    "winner_matches_before",
    "loser_matches_before",
    "winner_surface_elo_before",
    "winner_surface_elo_after",
    "loser_surface_elo_before",
    "loser_surface_elo_after",
    "winner_surface_matches_before",
    "loser_surface_matches_before",
)

REQUIRED_MATCH_COLUMNS: tuple[str, ...] = (
    "match_uid",
    "tour",
    "tourney_id",
    "tourney_date",
    "match_num",
    "round",
    "surface",
    "tourney_level",
    "completion_status",
    "winner_id",
    "loser_id",
)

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

_UNKNOWN_ROUND_SORT_KEY = 10_000
_PROB_EPS = 1e-15

DEFAULT_UPDATE_STATUSES: tuple[str, ...] = ("completed", "retired")

DEFAULT_TIME_SPLITS: tuple[tuple[str, int, int], ...] = (
    ("train_post_burnin", 2002, 2021),
    ("val", 2022, 2023),
    ("test", 2024, 2026),
)


@dataclass(frozen=True, slots=True)
class EloConfig:
    """Hyperparameters and match-eligibility rules for chronological Elo."""

    initial_rating: float = 1500.0
    scale: float = 400.0
    k_numerator: float = 250.0
    k_offset: float = 5.0
    k_shape: float = 0.4
    grand_slam_k_multiplier: float = 1.1
    update_statuses: tuple[str, ...] = DEFAULT_UPDATE_STATUSES
    inactivity_days_threshold: int = 180
    inactivity_decay_factor: float = 0.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_rating):
            raise ValueError("initial_rating must be finite.")
        if self.scale <= 0.0 or not math.isfinite(self.scale):
            raise ValueError("scale must be positive and finite.")
        if self.k_numerator <= 0.0 or not math.isfinite(self.k_numerator):
            raise ValueError("k_numerator must be positive and finite.")
        if self.k_offset <= 0.0 or not math.isfinite(self.k_offset):
            raise ValueError("k_offset must be positive and finite.")
        if self.k_shape < 0.0 or not math.isfinite(self.k_shape):
            raise ValueError("k_shape must be non-negative and finite.")
        if self.grand_slam_k_multiplier <= 0.0 or not math.isfinite(self.grand_slam_k_multiplier):
            raise ValueError("grand_slam_k_multiplier must be positive and finite.")
        if not self.update_statuses:
            raise ValueError("update_statuses must contain at least one completion status.")
        if self.inactivity_days_threshold <= 0:
            raise ValueError("inactivity_days_threshold must be positive.")
        if not (0.0 <= self.inactivity_decay_factor <= 1.0):
            raise ValueError("inactivity_decay_factor must lie in [0.0, 1.0].")


DEFAULT_ELO_CONFIG = EloConfig()


def expected_win_probability(
    rating_a: float,
    rating_b: float,
    *,
    scale: float = 400.0,
) -> float:
    """Return Elo expected win probability for player A against player B."""
    if scale <= 0.0:
        raise ValueError("scale must be positive.")
    exponent = (rating_b - rating_a) / scale
    if exponent > 300.0:
        return 0.0
    if exponent < -300.0:
        return 1.0
    return 1.0 / (1.0 + math.pow(10.0, exponent))


def dynamic_k_factor(
    matches_played: int,
    *,
    tourney_level: str | None = None,
    config: EloConfig = DEFAULT_ELO_CONFIG,
) -> float:
    """Return experience-decayed Elo K-factor with optional Grand Slam boost."""
    if matches_played < 0:
        raise ValueError("matches_played must be non-negative.")
    base_k = config.k_numerator / math.pow(matches_played + config.k_offset, config.k_shape)
    if tourney_level == "G":
        return base_k * config.grand_slam_k_multiplier
    return base_k


def blended_elo(
    overall_elo: float,
    surface_elo: float | None,
    *,
    surface_weight: float = 0.5,
) -> float:
    """Blend overall and surface Elo (falls back to overall when surface is missing)."""
    if not (0.0 <= surface_weight <= 1.0):
        raise ValueError("surface_weight must lie in [0.0, 1.0].")
    if surface_elo is None or pd.isna(surface_elo):
        return float(overall_elo)
    return (1.0 - surface_weight) * float(overall_elo) + surface_weight * float(surface_elo)


def _normalize_optional_text(value: object) -> str | None:
    """Return stripped text or None for missing/blank values."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text if text else None


def _to_date(value: object) -> date:
    """Convert date/Timestamp/ISO-string values to a Python `datetime.date`."""
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = pd.to_datetime(value, errors="raise")
    return parsed.date()


def _apply_inactivity_decay(
    rating: float,
    days_since_last_match: int,
    config: EloConfig,
) -> float:
    """Mean-revert a rating toward `initial_rating` after an extended tour layoff."""
    if (
        config.inactivity_decay_factor <= 0.0
        or days_since_last_match <= config.inactivity_days_threshold
    ):
        return rating
    excess_years = (days_since_last_match - config.inactivity_days_threshold) / 365.25
    retention = math.pow(1.0 - config.inactivity_decay_factor, excess_years)
    return config.initial_rating + (rating - config.initial_rating) * retention


def sort_matches_chronologically(matches: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of `matches` sorted in canonical chronological order."""
    if matches.empty:
        return matches.copy()

    ordered = matches.copy()
    ordered["_sort_date"] = pd.to_datetime(ordered["tourney_date"], errors="raise")
    ordered["_sort_round"] = (
        ordered["round"]
        .map(ROUND_ORDER)
        .fillna(_UNKNOWN_ROUND_SORT_KEY)
        .astype("int64")
    )
    ordered = ordered.sort_values(
        by=["tour", "_sort_date", "tourney_id", "_sort_round", "match_num"],
        kind="mergesort",
    ).drop(columns=["_sort_date", "_sort_round"])
    return ordered.reset_index(drop=True)


def _empty_match_elo_frame() -> pd.DataFrame:
    """Return an empty `match_elo` DataFrame with canonical columns and dtypes."""
    return pd.DataFrame(
        {
            "match_uid": pd.Series(dtype="object"),
            "tour": pd.Series(dtype="object"),
            "surface": pd.Series(dtype="object"),
            "elo_updated": pd.Series(dtype="bool"),
            "winner_elo_before": pd.Series(dtype="float64"),
            "winner_elo_after": pd.Series(dtype="float64"),
            "loser_elo_before": pd.Series(dtype="float64"),
            "loser_elo_after": pd.Series(dtype="float64"),
            "winner_matches_before": pd.Series(dtype="int64"),
            "loser_matches_before": pd.Series(dtype="int64"),
            "winner_surface_elo_before": pd.Series(dtype="float64"),
            "winner_surface_elo_after": pd.Series(dtype="float64"),
            "loser_surface_elo_before": pd.Series(dtype="float64"),
            "loser_surface_elo_after": pd.Series(dtype="float64"),
            "winner_surface_matches_before": pd.Series(dtype="Int64"),
            "loser_surface_matches_before": pd.Series(dtype="Int64"),
        },
        columns=list(MATCH_ELO_COLUMNS),
    )


def compute_elo(
    matches: pd.DataFrame,
    *,
    config: EloConfig = DEFAULT_ELO_CONFIG,
) -> pd.DataFrame:
    """Compute chronological pre-match and post-match overall and surface Elo ratings.

    Input rows may arrive in any order and across one or more tours; each tour is
    processed in canonical chronological order with completely isolated player pools.
    """
    missing = [col for col in REQUIRED_MATCH_COLUMNS if col not in matches.columns]
    if missing:
        raise ValueError(f"Missing required match column(s) for Elo computation: {missing}")

    if matches.empty:
        return _empty_match_elo_frame()

    if matches["match_uid"].duplicated().any():
        dup = matches.loc[matches["match_uid"].duplicated(), "match_uid"].iloc[0]
        raise ValueError(f"Duplicate match_uid detected: {dup!r}")

    if (matches["winner_id"] == matches["loser_id"]).any():
        bad_uid = matches.loc[matches["winner_id"] == matches["loser_id"], "match_uid"].iloc[0]
        raise ValueError(f"Self-match detected (winner_id == loser_id) on match_uid={bad_uid!r}")

    ordered = sort_matches_chronologically(matches)
    update_statuses = set(config.update_statuses)

    # State dictionaries keyed per tour so ATP/WTA pools never collide.
    overall_ratings: dict[tuple[str, int], float] = {}
    overall_counts: dict[tuple[str, int], int] = {}
    surface_ratings: dict[tuple[str, int, str], float] = {}
    surface_counts: dict[tuple[str, int, str], int] = {}
    player_surfaces: dict[tuple[str, int], set[str]] = {}
    last_active_date: dict[tuple[str, int], date] = {}

    def _effective_ratings(
        tour_code: str,
        player_id: int,
        surface_name: str | None,
        match_day: date,
        *,
        persist_decay: bool,
    ) -> tuple[float, int, float | None, int | None]:
        key = (tour_code, player_id)
        overall = overall_ratings.get(key, config.initial_rating)
        overall_n = overall_counts.get(key, 0)

        prev_day = last_active_date.get(key)
        days_off = (match_day - prev_day).days if prev_day is not None else 0
        has_layoff = (
            config.inactivity_decay_factor > 0.0
            and prev_day is not None
            and days_off > config.inactivity_days_threshold
        )

        if has_layoff:
            overall = _apply_inactivity_decay(overall, days_off, config)
            if persist_decay:
                overall_ratings[key] = overall
                for tracked_surface in player_surfaces.get(key, ()):
                    s_key = (tour_code, player_id, tracked_surface)
                    surface_ratings[s_key] = _apply_inactivity_decay(
                        surface_ratings[s_key], days_off, config
                    )

        if surface_name is None:
            return overall, overall_n, None, None

        surf_key = (tour_code, player_id, surface_name)
        surf_rating = surface_ratings.get(surf_key, config.initial_rating)
        if has_layoff and not persist_decay and surf_key in surface_ratings:
            surf_rating = _apply_inactivity_decay(surf_rating, days_off, config)
        surf_n = surface_counts.get(surf_key, 0)
        return overall, overall_n, surf_rating, surf_n

    out_match_uid: list[str] = []
    out_tour: list[str] = []
    out_surface: list[str | None] = []
    out_updated: list[bool] = []
    out_w_before: list[float] = []
    out_w_after: list[float] = []
    out_l_before: list[float] = []
    out_l_after: list[float] = []
    out_w_n: list[int] = []
    out_l_n: list[int] = []
    out_ws_before: list[float | None] = []
    out_ws_after: list[float | None] = []
    out_ls_before: list[float | None] = []
    out_ls_after: list[float | None] = []
    out_ws_n: list[int | None] = []
    out_ls_n: list[int | None] = []

    match_rows = zip(
        ordered["match_uid"].tolist(),
        ordered["tour"].tolist(),
        ordered["tourney_date"].tolist(),
        ordered["surface"].tolist(),
        ordered["tourney_level"].tolist(),
        ordered["completion_status"].tolist(),
        ordered["winner_id"].tolist(),
        ordered["loser_id"].tolist(),
        strict=True,
    )

    for (
        raw_uid,
        raw_tour,
        raw_date,
        raw_surface,
        raw_level,
        raw_status,
        raw_winner_id,
        raw_loser_id,
    ) in match_rows:
        match_uid = str(raw_uid)
        tour_code = str(raw_tour).strip().lower()
        match_day = _to_date(raw_date)
        surface_name = _normalize_optional_text(raw_surface)
        tourney_level = _normalize_optional_text(raw_level)
        status = str(raw_status).strip().lower()
        winner_id = int(raw_winner_id)
        loser_id = int(raw_loser_id)

        should_update = status in update_statuses

        w_before, w_n_before, ws_before, ws_n_before = _effective_ratings(
            tour_code,
            winner_id,
            surface_name,
            match_day,
            persist_decay=should_update,
        )
        l_before, l_n_before, ls_before, ls_n_before = _effective_ratings(
            tour_code,
            loser_id,
            surface_name,
            match_day,
            persist_decay=should_update,
        )

        if should_update:
            exp_w = expected_win_probability(w_before, l_before, scale=config.scale)
            surprise = 1.0 - exp_w
            k_w = dynamic_k_factor(w_n_before, tourney_level=tourney_level, config=config)
            k_l = dynamic_k_factor(l_n_before, tourney_level=tourney_level, config=config)

            w_after = w_before + k_w * surprise
            l_after = l_before - k_l * surprise

            w_key = (tour_code, winner_id)
            l_key = (tour_code, loser_id)
            overall_ratings[w_key] = w_after
            overall_ratings[l_key] = l_after
            overall_counts[w_key] = w_n_before + 1
            overall_counts[l_key] = l_n_before + 1
            last_active_date[w_key] = match_day
            last_active_date[l_key] = match_day

            if surface_name is not None:
                assert ws_before is not None and ls_before is not None
                assert ws_n_before is not None and ls_n_before is not None
                exp_ws = expected_win_probability(ws_before, ls_before, scale=config.scale)
                surf_surprise = 1.0 - exp_ws
                k_ws = dynamic_k_factor(
                    ws_n_before, tourney_level=tourney_level, config=config
                )
                k_ls = dynamic_k_factor(
                    ls_n_before, tourney_level=tourney_level, config=config
                )

                ws_after: float | None = ws_before + k_ws * surf_surprise
                ls_after: float | None = ls_before - k_ls * surf_surprise

                ws_key = (tour_code, winner_id, surface_name)
                ls_key = (tour_code, loser_id, surface_name)
                surface_ratings[ws_key] = ws_after
                surface_ratings[ls_key] = ls_after
                surface_counts[ws_key] = ws_n_before + 1
                surface_counts[ls_key] = ls_n_before + 1
                player_surfaces.setdefault(w_key, set()).add(surface_name)
                player_surfaces.setdefault(l_key, set()).add(surface_name)
            else:
                ws_after = None
                ls_after = None
        else:
            w_after = w_before
            l_after = l_before
            ws_after = ws_before
            ls_after = ls_before

        out_match_uid.append(match_uid)
        out_tour.append(tour_code)
        out_surface.append(surface_name)
        out_updated.append(should_update)
        out_w_before.append(w_before)
        out_w_after.append(w_after)
        out_l_before.append(l_before)
        out_l_after.append(l_after)
        out_w_n.append(w_n_before)
        out_l_n.append(l_n_before)
        out_ws_before.append(ws_before)
        out_ws_after.append(ws_after)
        out_ls_before.append(ls_before)
        out_ls_after.append(ls_after)
        out_ws_n.append(ws_n_before)
        out_ls_n.append(ls_n_before)

    return pd.DataFrame(
        {
            "match_uid": pd.Series(out_match_uid, dtype="object"),
            "tour": pd.Series(out_tour, dtype="object"),
            "surface": pd.Series(out_surface, dtype="object"),
            "elo_updated": pd.Series(out_updated, dtype="bool"),
            "winner_elo_before": pd.Series(out_w_before, dtype="float64"),
            "winner_elo_after": pd.Series(out_w_after, dtype="float64"),
            "loser_elo_before": pd.Series(out_l_before, dtype="float64"),
            "loser_elo_after": pd.Series(out_l_after, dtype="float64"),
            "winner_matches_before": pd.Series(out_w_n, dtype="int64"),
            "loser_matches_before": pd.Series(out_l_n, dtype="int64"),
            "winner_surface_elo_before": pd.Series(out_ws_before, dtype="float64"),
            "winner_surface_elo_after": pd.Series(out_ws_after, dtype="float64"),
            "loser_surface_elo_before": pd.Series(out_ls_before, dtype="float64"),
            "loser_surface_elo_after": pd.Series(out_ls_after, dtype="float64"),
            "winner_surface_matches_before": pd.Series(out_ws_n, dtype="Int64"),
            "loser_surface_matches_before": pd.Series(out_ls_n, dtype="Int64"),
        },
        columns=list(MATCH_ELO_COLUMNS),
    )


def binary_log_loss(
    y_true: Sequence[int] | pd.Series,
    y_prob: Sequence[float] | pd.Series,
    *,
    eps: float = _PROB_EPS,
) -> float:
    """Compute mean binary cross-entropy (log loss) with safe probability clipping."""
    targets = list(y_true)
    probs = list(y_prob)
    if len(targets) != len(probs):
        raise ValueError("y_true and y_prob must have identical length.")
    if not targets:
        raise ValueError("Cannot compute log loss on an empty sequence.")

    total = 0.0
    for y, p in zip(targets, probs, strict=True):
        if y not in (0, 1):
            raise ValueError(f"y_true values must be 0 or 1, got {y!r}.")
        p_clipped = min(max(float(p), eps), 1.0 - eps)
        total += -math.log(p_clipped) if y == 1 else -math.log(1.0 - p_clipped)
    return total / len(targets)


def binary_brier_score(
    y_true: Sequence[int] | pd.Series,
    y_prob: Sequence[float] | pd.Series,
) -> float:
    """Compute mean Brier score `mean((y_prob - y_true) ** 2)`."""
    targets = list(y_true)
    probs = list(y_prob)
    if len(targets) != len(probs):
        raise ValueError("y_true and y_prob must have identical length.")
    if not targets:
        raise ValueError("Cannot compute Brier score on an empty sequence.")

    total = 0.0
    for y, p in zip(targets, probs, strict=True):
        if y not in (0, 1):
            raise ValueError(f"y_true values must be 0 or 1, got {y!r}.")
        diff = float(p) - float(y)
        total += diff * diff
    return total / len(targets)


def binary_accuracy(
    y_true: Sequence[int] | pd.Series,
    y_prob: Sequence[float] | pd.Series,
) -> float:
    """Compute symmetric accuracy, crediting exact 0.5 ties as 0.5."""
    targets = list(y_true)
    probs = list(y_prob)
    if len(targets) != len(probs):
        raise ValueError("y_true and y_prob must have identical length.")
    if not targets:
        raise ValueError("Cannot compute accuracy on an empty sequence.")

    correct = 0.0
    for y, p in zip(targets, probs, strict=True):
        if y not in (0, 1):
            raise ValueError(f"y_true values must be 0 or 1, got {y!r}.")
        p_val = float(p)
        if p_val == 0.5:
            correct += 0.5
        elif (p_val > 0.5 and y == 1) or (p_val < 0.5 and y == 0):
            correct += 1.0
    return correct / len(targets)


def evaluate_elo_baselines(
    matches_with_elo: pd.DataFrame,
    *,
    splits: Sequence[tuple[str, int, int]] = DEFAULT_TIME_SPLITS,
    surface_weight: float = 0.5,
    scale: float = 400.0,
    eval_statuses: tuple[str, ...] = DEFAULT_UPDATE_STATUSES,
) -> pd.DataFrame:
    """Evaluate Rank, Overall Elo, Surface Elo, and Blended Elo across season splits.

    Because log loss, Brier score, and tie-symmetric accuracy are invariant to
    swapping player 1 and player 2 (`p -> 1 - p` and `y -> 1 - y`), evaluating on
    pre-match winner probabilities yields the exact same scores as symmetric
    random `p1`/`p2` assignment without any ordering bias.
    """
    required = {
        "season",
        "completion_status",
        "winner_elo_before",
        "loser_elo_before",
        "winner_surface_elo_before",
        "loser_surface_elo_before",
    }
    missing = sorted(required - set(matches_with_elo.columns))
    if missing:
        raise ValueError(f"Missing required column(s) for evaluation: {missing}")

    eligible = matches_with_elo.loc[
        matches_with_elo["completion_status"].isin(eval_statuses)
    ].copy()

    has_ranks = {"winner_rank", "loser_rank"}.issubset(eligible.columns)
    records: list[dict[str, object]] = []

    for split_name, start_season, end_season in splits:
        subset = eligible.loc[
            eligible["season"].between(start_season, end_season)
        ]
        n_total = len(subset)
        if n_total == 0:
            continue

        if has_ranks:
            ranked = subset.loc[
                subset["winner_rank"].notna() & subset["loser_rank"].notna()
            ]
            if not ranked.empty:
                rank_probs = [
                    1.0 if w_r < l_r else (0.0 if w_r > l_r else 0.5)
                    for w_r, l_r in zip(
                        ranked["winner_rank"].tolist(),
                        ranked["loser_rank"].tolist(),
                        strict=True,
                    )
                ]
                rank_targets = [1] * len(rank_probs)
                records.append(
                    {
                        "split": split_name,
                        "start_season": start_season,
                        "end_season": end_season,
                        "model": "higher_rank",
                        "n_matches": len(ranked),
                        "coverage": len(ranked) / n_total,
                        "log_loss": float("nan"),
                        "brier_score": float("nan"),
                        "accuracy": binary_accuracy(rank_targets, rank_probs),
                    }
                )

        w_overall = subset["winner_elo_before"].tolist()
        l_overall = subset["loser_elo_before"].tolist()
        w_surf = subset["winner_surface_elo_before"].tolist()
        l_surf = subset["loser_surface_elo_before"].tolist()

        overall_probs: list[float] = []
        surface_probs: list[float] = []
        blended_probs: list[float] = []

        for wo, lo, ws, ls in zip(w_overall, l_overall, w_surf, l_surf, strict=True):
            overall_probs.append(expected_win_probability(wo, lo, scale=scale))

            # Fall back to overall Elo when surface is NULL so all Elo models are
            # scored on the exact same match set.
            if ws is None or ls is None or pd.isna(ws) or pd.isna(ls):
                surface_probs.append(overall_probs[-1])
            else:
                surface_probs.append(expected_win_probability(ws, ls, scale=scale))

            wb = blended_elo(wo, ws, surface_weight=surface_weight)
            lb = blended_elo(lo, ls, surface_weight=surface_weight)
            blended_probs.append(expected_win_probability(wb, lb, scale=scale))

        targets = [1] * n_total
        for model_name, probs in (
            ("overall_elo", overall_probs),
            ("surface_elo", surface_probs),
            (f"blended_elo_{int(round(surface_weight * 100))}", blended_probs),
        ):
            records.append(
                {
                    "split": split_name,
                    "start_season": start_season,
                    "end_season": end_season,
                    "model": model_name,
                    "n_matches": n_total,
                    "coverage": 1.0,
                    "log_loss": binary_log_loss(targets, probs),
                    "brier_score": binary_brier_score(targets, probs),
                    "accuracy": binary_accuracy(targets, probs),
                }
            )

    return pd.DataFrame(
        records,
        columns=[
            "split",
            "start_season",
            "end_season",
            "model",
            "n_matches",
            "coverage",
            "log_loss",
            "brier_score",
            "accuracy",
        ],
    )


@dataclass(frozen=True, slots=True)
class EloRunSummary:
    """Summary of an end-to-end PostgreSQL Elo computation and evaluation run."""

    tour: str
    matches_processed: int
    matches_updated: int
    matches_skipped: int
    rows_affected: int
    evaluation: pd.DataFrame
    peak_overall: tuple[tuple[str, float, int], ...]
    elapsed_seconds: float
    dry_run: bool = False


_FETCH_MATCHES_SQL = """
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
    m.completion_status,
    m.winner_id,
    m.loser_id,
    m.winner_rank,
    m.loser_rank,
    NULLIF(BTRIM(CONCAT_WS(' ', pw.name_first, pw.name_last)), '') AS winner_name,
    NULLIF(BTRIM(CONCAT_WS(' ', pl.name_first, pl.name_last)), '') AS loser_name
FROM matches AS m
JOIN tournaments AS t
    ON t.tour = m.tour
   AND t.tourney_id = m.tourney_id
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


def fetch_matches_for_elo(
    conn: psycopg.Connection,
    tour: str = "atp",
) -> pd.DataFrame:
    """Fetch matches for `tour` from PostgreSQL in canonical chronological order."""
    normalized_tour = normalize_tour(tour)
    with conn.cursor() as cur:
        cur.execute(_FETCH_MATCHES_SQL, (normalized_tour,))
        rows = cur.fetchall()
        columns = [desc[0] for desc in cur.description or ()]
    return pd.DataFrame(rows, columns=columns)


def load_match_elo(
    conn: psycopg.Connection,
    elo_df: pd.DataFrame,
    *,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> int:
    """Idempotently bulk-upsert `elo_df` into PostgreSQL `match_elo`."""
    if ensure_schema:
        apply_schema(conn, schema_path=schema_path)
    with conn.transaction():
        return upsert_dataframe(
            conn,
            "match_elo",
            elo_df,
            MATCH_ELO_COLUMNS,
            conflict_columns=("match_uid",),
        )


def _extract_peak_overall(
    merged: pd.DataFrame,
    *,
    top_n: int = 5,
) -> tuple[tuple[str, float, int], ...]:
    """Return top `top_n` players by peak post-match overall Elo and peak season."""
    rated = merged.loc[merged["elo_updated"]]
    if rated.empty or top_n <= 0:
        return ()

    peak_idx = rated.groupby("winner_id")["winner_elo_after"].idxmax()
    peaks = (
        rated.loc[peak_idx, ["winner_name", "winner_elo_after", "season"]]
        .sort_values("winner_elo_after", ascending=False)
        .head(top_n)
    )
    return tuple(
        (str(name), float(elo), int(season))
        for name, elo, season in zip(
            peaks["winner_name"].tolist(),
            peaks["winner_elo_after"].tolist(),
            peaks["season"].tolist(),
            strict=True,
        )
    )


def compute_and_load_elo(
    conn: psycopg.Connection,
    tour: str = "atp",
    *,
    config: EloConfig = DEFAULT_ELO_CONFIG,
    surface_weight: float = 0.5,
    ensure_schema: bool = True,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    dry_run: bool = False,
    top_peaks: int = 5,
) -> EloRunSummary:
    """End-to-end helper: fetch matches, compute Elo, upsert `match_elo`, and evaluate."""
    started = time.perf_counter()
    normalized_tour = normalize_tour(tour)

    matches_df = fetch_matches_for_elo(conn, tour=normalized_tour)
    if matches_df.empty:
        raise ValueError(
            f"No matches found in PostgreSQL for tour={normalized_tour!r}. "
            "Run scripts/load_db.py first."
        )

    elo_df = compute_elo(matches_df, config=config)

    if dry_run:
        rows_affected = 0
    else:
        rows_affected = load_match_elo(
            conn,
            elo_df,
            ensure_schema=ensure_schema,
            schema_path=schema_path,
        )

    merged = matches_df.merge(
        elo_df,
        on=["match_uid", "tour", "surface"],
        how="inner",
        validate="one_to_one",
    )
    evaluation = evaluate_elo_baselines(
        merged,
        surface_weight=surface_weight,
        scale=config.scale,
        eval_statuses=config.update_statuses,
    )
    peaks = _extract_peak_overall(merged, top_n=top_peaks)

    matches_updated = int(elo_df["elo_updated"].sum())
    matches_processed = len(elo_df)
    elapsed = time.perf_counter() - started

    return EloRunSummary(
        tour=normalized_tour,
        matches_processed=matches_processed,
        matches_updated=matches_updated,
        matches_skipped=matches_processed - matches_updated,
        rows_affected=rows_affected,
        evaluation=evaluation,
        peak_overall=peaks,
        elapsed_seconds=elapsed,
        dry_run=dry_run,
    )
