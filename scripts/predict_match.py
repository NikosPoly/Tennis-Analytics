"""CLI script to predict live/historical tennis matchups and replay real matches."""

from __future__ import annotations

import argparse
import math
import sys
from datetime import date
from pathlib import Path

import psycopg

from tennis_analytics.prediction.historical import (
    HistoricalMatchupPrediction,
    MatchReplayResult,
    predict_match_as_of,
    replay_historical_match,
)
from tennis_analytics.prediction.inference import MatchPrediction
from tennis_analytics.prediction.modeling import SplitConfig

_SPLIT_LABELS: dict[str, str] = {
    "burn_in": "WARM-UP (excluded from fit)",
    "train": "IN-SAMPLE TRAIN (model fitted on this season)",
    "val": "VALIDATION (model selection / tuning)",
    "test": "UNSEEN HELD-OUT TEST",
    "post_test": "UNSEEN POST-TEST",
    "gap": "OUTSIDE SPLIT RANGE",
}


def _format_split_summary(split_name: str, split_config: SplitConfig) -> str:
    label = _SPLIT_LABELS.get(split_name, split_name.upper())
    ranges = {
        "burn_in": f"<{split_config.train_start}",
        "train": f"{split_config.train_start}-{split_config.train_end}",
        "val": f"{split_config.val_start}-{split_config.val_end}",
        "test": f"{split_config.test_start}-{split_config.test_end}",
        "post_test": f">{split_config.test_end}",
    }
    span = ranges.get(split_name)
    return f"{label} [{span}]" if span else label


def _print_probabilities_and_drivers(
    pred: MatchPrediction,
    *,
    rank_a: float | None = None,
    rank_b: float | None = None,
    age_a: float | None = None,
    age_b: float | None = None,
    tourney_matches_a: int | None = None,
    tourney_matches_b: int | None = None,
    tourney_minutes_a: float | None = None,
    tourney_minutes_b: float | None = None,
) -> None:
    surf_label = pred.surface or "Unknown"

    print("\nWin Probabilities:")
    print(
        f"  {pred.model_name:<18} : {pred.player_a_name} {pred.p_player_a_win * 100:5.1f}%  vs  "
        f"{pred.p_player_b_win * 100:5.1f}% {pred.player_b_name}"
    )
    print(
        f"  {'blended_elo_50':<18} : {pred.player_a_name} {pred.blended_elo_prob_a * 100:5.1f}%  vs  "
        f"{(1.0 - pred.blended_elo_prob_a) * 100:5.1f}% {pred.player_b_name}"
    )
    print(
        f"  {'overall_elo':<18} : {pred.player_a_name} {pred.overall_elo_prob_a * 100:5.1f}%  vs  "
        f"{(1.0 - pred.overall_elo_prob_a) * 100:5.1f}% {pred.player_b_name}"
    )
    print(
        f"  {'surface_elo':<18} : {pred.player_a_name} {pred.surface_elo_prob_a * 100:5.1f}%  vs  "
        f"{(1.0 - pred.surface_elo_prob_a) * 100:5.1f}% {pred.player_b_name}"
    )

    print("\nPre-Match Snapshot:")
    print(
        f"  Overall Elo : {pred.player_a_name} {pred.player_a_overall_elo:7.1f}  |  "
        f"{pred.player_b_name} {pred.player_b_overall_elo:7.1f}"
    )
    if pred.player_a_surface_elo is not None and pred.player_b_surface_elo is not None:
        print(
            f"  {surf_label:<7} Elo : {pred.player_a_name} {pred.player_a_surface_elo:7.1f}  |  "
            f"{pred.player_b_name} {pred.player_b_surface_elo:7.1f}"
        )
    if rank_a is not None or rank_b is not None:
        r_a_str = f"#{int(rank_a)}" if rank_a is not None else "Unranked"
        r_b_str = f"#{int(rank_b)}" if rank_b is not None else "Unranked"
        print(f"  ATP Rank    : {pred.player_a_name} {r_a_str:>8}  |  {pred.player_b_name} {r_b_str:>8}")
    if age_a is not None or age_b is not None:
        a_a_str = f"{age_a:.1f}y" if age_a is not None else "-"
        a_b_str = f"{age_b:.1f}y" if age_b is not None else "-"
        print(f"  Age         : {pred.player_a_name} {a_a_str:>8}  |  {pred.player_b_name} {a_b_str:>8}")
    if tourney_matches_a is not None and tourney_matches_b is not None:
        mins_a = f"{tourney_minutes_a:.0f}m" if tourney_minutes_a is not None else "-"
        mins_b = f"{tourney_minutes_b:.0f}m" if tourney_minutes_b is not None else "-"
        print(
            f"  Event Load  : {pred.player_a_name} {tourney_matches_a}m ({mins_a})  |  "
            f"{pred.player_b_name} {tourney_matches_b}m ({mins_b})"
        )
    h2h_surf = (
        f"  ({surf_label}: {pred.h2h_surface_a_wins}-{pred.h2h_surface_b_wins})"
        if pred.h2h_surface_a_wins is not None and pred.h2h_surface_b_wins is not None
        else ""
    )
    print(f"  Head-to-Head: {pred.h2h_a_wins}-{pred.h2h_b_wins}{h2h_surf}")

    if pred.top_drivers:
        print("\nTop Pre-Match Drivers (log-odds favoring Player A > 0, Player B < 0):")
        for driver in pred.top_drivers:
            val_str = "NaN" if math.isnan(driver.value) else f"{driver.value:+.3f}"
            favors = pred.player_a_name if driver.contribution >= 0 else pred.player_b_name
            print(
                f"  {driver.feature:<34} {driver.contribution:+.4f}  "
                f"(value={val_str:>8}, favors {favors})"
            )


def _print_historical_prediction(result: HistoricalMatchupPrediction) -> None:
    pred = result.prediction
    surf_label = pred.surface or "Unknown"
    indoor_suffix = (
        " (Indoor)" if pred.indoor == "I" else (" (Outdoor)" if pred.indoor == "O" else "")
    )
    level_label = pred.tourney_level or "-"
    print(f"\n=== Matchup Prediction ({pred.tour.upper()} | {pred.model_name}) ===")
    print(f"  Matchup  : {pred.player_a_name} vs {pred.player_b_name}")
    print(
        f"  Context  : {surf_label}{indoor_suffix} | Level {level_label} "
        f"| Best-of-{pred.best_of} | As of {result.as_of_date}"
    )
    print(
        f"  State    : strictly matches < {result.as_of_date} "
        f"({result.prior_matches_replayed:,} prior pair matches replayed) | "
        f"{_format_split_summary(result.evaluation_split, result.split_config)}"
    )
    _print_probabilities_and_drivers(
        pred,
        rank_a=result.player_a_rank,
        rank_b=result.player_b_rank,
        age_a=result.player_a_age,
        age_b=result.player_b_age,
    )


def _print_match_replay(result: MatchReplayResult) -> None:
    pred = result.prediction
    surf_label = pred.surface or "Unknown"
    indoor_suffix = (
        " (Indoor)" if pred.indoor == "I" else (" (Outdoor)" if pred.indoor == "O" else "")
    )
    level_label = pred.tourney_level or "-"
    round_label = result.round or "-"
    score_label = result.score or result.completion_status
    mins_suffix = f" ({result.minutes} min)" if result.minutes is not None else ""
    rated_note = "" if result.is_rated_match else f" [UNRATED: {result.completion_status}]"

    print(f"\n=== Real Match Replay ({pred.tour.upper()} | {pred.model_name}) ===")
    print(f"  Match    : {result.tourney_name} ({result.tourney_date}, {round_label}) [{result.match_uid}]")
    print(f"  Context  : {surf_label}{indoor_suffix} | Level {level_label} | Best-of-{pred.best_of}")
    print(f"  Split    : {_format_split_summary(result.evaluation_split, result.split_config)}")
    print(
        f"  Outcome  : {result.winner_name} def. {result.loser_name} "
        f"{score_label}{mins_suffix}{rated_note}"
    )

    ml_pick = "YES" if result.ml_correct else "NO"
    elo_pick = "YES" if result.blended_elo_correct else "NO"
    ll_delta = result.ml_log_loss - result.blended_elo_log_loss
    print("\nOutcome Verification (against actual winner):")
    print(
        f"  {pred.model_name:<18} : P(winner)={result.ml_prob_actual_winner * 100:5.1f}%  "
        f"Correct={ml_pick:<3}  LogLoss={result.ml_log_loss:.4f}  Brier={result.ml_brier_score:.4f}"
    )
    print(
        f"  {'blended_elo_50':<18} : P(winner)={result.blended_elo_prob_actual_winner * 100:5.1f}%  "
        f"Correct={elo_pick:<3}  LogLoss={result.blended_elo_log_loss:.4f}  "
        f"Brier={result.blended_elo_brier_score:.4f}"
    )
    print(f"  ML vs Blended Elo  : ΔLogLoss={ll_delta:+.4f} (negative favors ML)")

    _print_probabilities_and_drivers(
        pred,
        rank_a=result.player_a_rank,
        rank_b=result.player_b_rank,
        age_a=result.player_a_age,
        age_b=result.player_b_age,
        tourney_matches_a=result.player_a_tourney_matches_played,
        tourney_matches_b=result.player_b_tourney_matches_played,
        tourney_minutes_a=result.player_a_tourney_minutes_played,
        tourney_minutes_b=result.player_b_tourney_minutes_played,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Predict a live or historical tennis matchup (as of today or --as-of YYYY-MM-DD), "
            "or replay an actual played match with --replay-match <match_uid>."
        )
    )
    parser.add_argument(
        "player_a",
        nargs="?",
        default=None,
        help="Player A full name or integer player_id (omit when using --replay-match)",
    )
    parser.add_argument(
        "player_b",
        nargs="?",
        default=None,
        help="Player B full name or integer player_id (omit when using --replay-match)",
    )
    parser.add_argument(
        "--replay-match",
        dest="replay_match_uid",
        default=None,
        help="Replay an actual match by match_uid (e.g. atp:2025-540:127) and verify against its real outcome",
    )
    parser.add_argument(
        "--perspective",
        default=None,
        help="Optional player name or player_id to display as Player A in --replay-match mode",
    )
    parser.add_argument(
        "--surface",
        default="Hard",
        help="Court surface: Hard, Clay, Grass, or Carpet (default: Hard)",
    )
    parser.add_argument(
        "--level",
        dest="tourney_level",
        default="250",
        help="Tournament level code: G, M, 500, 250, F, O, D, A (default: 250)",
    )
    parser.add_argument(
        "--indoor",
        default=None,
        help="Optional court setting: I/indoor or O/outdoor (default: unspecified)",
    )
    parser.add_argument(
        "--best-of",
        type=int,
        default=3,
        choices=(3, 5),
        help="Match format: 3 or 5 sets (default: 3)",
    )
    parser.add_argument("--tour", default="atp", help="Tour code (default: atp)")
    parser.add_argument(
        "--as-of",
        "--date",
        dest="as_of_date",
        default=None,
        help=(
            "ISO match date YYYY-MM-DD (defaults to today). Past dates strictly rewind "
            "Elo, rankings, age, rolling stats, and H2H to matches before that date."
        ),
    )
    parser.add_argument(
        "--artifact",
        type=Path,
        default=None,
        help="Optional path to trained joblib artifact",
    )
    parser.add_argument(
        "--top-drivers",
        type=int,
        default=8,
        help="Number of top feature drivers to display (default: 8)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.replay_match_uid:
            replay = replay_historical_match(
                args.replay_match_uid,
                perspective_player=args.perspective,
                top_k_drivers=args.top_drivers,
                artifact_path=args.artifact,
            )
            _print_match_replay(replay)
            return 0

        if not args.player_a or not args.player_b:
            print(
                "Error: provide both player_a and player_b, or pass --replay-match <match_uid>.",
                file=sys.stderr,
            )
            return 2

        effective_date = (
            date.fromisoformat(args.as_of_date) if args.as_of_date else date.today()
        )
        result = predict_match_as_of(
            args.player_a,
            args.player_b,
            effective_date,
            surface=args.surface,
            tourney_level=args.tourney_level,
            best_of=args.best_of,
            indoor=args.indoor,
            tour=args.tour,
            top_k_drivers=args.top_drivers,
            artifact_path=args.artifact,
        )
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_historical_prediction(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
