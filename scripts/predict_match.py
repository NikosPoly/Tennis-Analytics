"""CLI script to predict a tennis matchup using the trained ML model and Elo baselines."""

from __future__ import annotations

import argparse
import math
import sys
from datetime import date
from pathlib import Path

import psycopg

from tennis_analytics.prediction.inference import MatchPrediction, predict_match


def _print_prediction(pred: MatchPrediction) -> None:
    surf_label = pred.surface or "Unknown"
    indoor_suffix = (
        " (Indoor)" if pred.indoor == "I" else (" (Outdoor)" if pred.indoor == "O" else "")
    )
    level_label = pred.tourney_level or "-"
    print(f"\n=== Matchup Prediction ({pred.tour.upper()} | {pred.model_name}) ===")
    print(f"  Matchup  : {pred.player_a_name} vs {pred.player_b_name}")
    print(
        f"  Context  : {surf_label}{indoor_suffix} | Level {level_label} "
        f"| Best-of-{pred.best_of} | As of {pred.match_date}"
    )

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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Predict match win probability for two players using the trained ML model."
    )
    parser.add_argument("player_a", help="Player A full name or integer player_id")
    parser.add_argument("player_b", help="Player B full name or integer player_id")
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
        "--date",
        dest="match_date",
        default=None,
        help="Optional ISO match date YYYY-MM-DD (defaults to latest tour date in DB)",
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
        parsed_date = date.fromisoformat(args.match_date) if args.match_date else None
        prediction = predict_match(
            args.player_a,
            args.player_b,
            surface=args.surface,
            tourney_level=args.tourney_level,
            best_of=args.best_of,
            indoor=args.indoor,
            match_date=parsed_date,
            tour=args.tour,
            top_k_drivers=args.top_drivers,
            artifact_path=args.artifact,
        )
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_prediction(prediction)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
