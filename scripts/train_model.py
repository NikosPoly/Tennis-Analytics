"""CLI script to build leakage-free features, benchmark models, and save the best artifact."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd
import psycopg

from tennis_analytics.db import get_connection
from tennis_analytics.prediction.features import (
    build_feature_dataset,
    fetch_matches_for_features,
)
from tennis_analytics.prediction.modeling import (
    DEFAULT_SPLIT_CONFIG,
    SplitConfig,
    TrainingRunResult,
    default_artifact_path,
    save_model_artifact,
    train_and_evaluate_models,
)


def _fmt_float(value: object, decimals: int = 4) -> str:
    if value is None or pd.isna(value):
        return "-"
    return f"{float(value):.{decimals}f}"


def _print_summary(
    result: TrainingRunResult,
    *,
    tour: str,
    n_dataset_rows: int,
    feature_seconds: float,
    artifact_path: Path | None,
    metadata_path: Path | None,
    dry_run: bool,
) -> None:
    mode = "DRY RUN (artifact not written)" if dry_run else "SAVED"
    print(f"\n=== {tour.upper()} Match Prediction Benchmark [{mode}] ===")
    print(f"  rated dataset rows : {n_dataset_rows:>8,}  (built in {feature_seconds:.2f}s)")
    print(f"  selected model     : {result.selected_model_name}")
    print(f"  logistic best C    : {result.logistic_model.c_value}")
    print(
        f"  lightgbm best iter : {result.lightgbm_model.best_iteration_} "
        f"(leaves={result.lightgbm_model.lgbm_params.get('num_leaves')}, "
        f"min_child={result.lightgbm_model.lgbm_params.get('min_child_samples')})"
    )
    print(f"  training elapsed   : {result.elapsed_seconds:.2f}s")
    if not dry_run and artifact_path is not None:
        print(f"  model artifact     : {artifact_path}")
        print(f"  metadata sidecar   : {metadata_path}")

    print("\nTime-Split Benchmark Progression (strictly pre-match features):")
    header = (
        f"  {'split':<7} {'seasons':<10} {'model':<20} "
        f"{'n':>7} {'log_loss':>9} {'brier':>8} {'ece':>7} {'accuracy':>9}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for row in result.benchmarks.itertuples(index=False):
        seasons = f"{row.start_season}-{row.end_season}"
        marker = " *" if row.model == result.selected_model_name else ""
        print(
            f"  {row.split:<7} {seasons:<10} {row.model + marker:<20} "
            f"{row.n_matches:>7,} {_fmt_float(row.log_loss):>9} "
            f"{_fmt_float(row.brier_score):>8} {_fmt_float(row.ece):>7} "
            f"{_fmt_float(row.accuracy):>9}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train and benchmark leakage-free tennis match prediction models."
    )
    parser.add_argument("--tour", default="atp", help="Tour code (default: atp)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    parser.add_argument(
        "--train-start",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.train_start,
        help=(
            "First season included in model training after burn-in "
            f"(default: {DEFAULT_SPLIT_CONFIG.train_start})"
        ),
    )
    parser.add_argument(
        "--train-end",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.train_end,
        help=f"Last train season (default: {DEFAULT_SPLIT_CONFIG.train_end})",
    )
    parser.add_argument(
        "--val-start",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.val_start,
        help=f"First validation season (default: {DEFAULT_SPLIT_CONFIG.val_start})",
    )
    parser.add_argument(
        "--val-end",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.val_end,
        help=f"Last validation season (default: {DEFAULT_SPLIT_CONFIG.val_end})",
    )
    parser.add_argument(
        "--test-start",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.test_start,
        help=f"First test season (default: {DEFAULT_SPLIT_CONFIG.test_start})",
    )
    parser.add_argument(
        "--test-end",
        type=int,
        default=DEFAULT_SPLIT_CONFIG.test_end,
        help=f"Last test season (default: {DEFAULT_SPLIT_CONFIG.test_end})",
    )
    parser.add_argument(
        "--select-model",
        choices=("auto", "logistic_regression", "lightgbm"),
        default="auto",
        help="Model to save: auto picks lowest validation log loss (default: auto)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output joblib path (default: models/<tour>_match_predictor.joblib)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run benchmarks without saving the trained model artifact",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        split_config = SplitConfig(
            train_start=args.train_start,
            train_end=args.train_end,
            val_start=args.val_start,
            val_end=args.val_end,
            test_start=args.test_start,
            test_end=args.test_end,
        )
        t0 = time.perf_counter()
        with get_connection() as conn:
            raw_matches = fetch_matches_for_features(conn, tour=args.tour)
        dataset = build_feature_dataset(raw_matches, seed=args.seed)
        feature_seconds = time.perf_counter() - t0

        result = train_and_evaluate_models(
            dataset,
            tour=args.tour,
            split_config=split_config,
            seed=args.seed,
            select_model=args.select_model,
        )

        artifact_path: Path | None = None
        metadata_path: Path | None = None
        if not args.dry_run:
            target_path = args.output if args.output is not None else default_artifact_path(args.tour)
            artifact_path, metadata_path = save_model_artifact(result.artifact, path=target_path)
    except (FileNotFoundError, ValueError, psycopg.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(
        result,
        tour=args.tour,
        n_dataset_rows=len(dataset),
        feature_seconds=feature_seconds,
        artifact_path=artifact_path,
        metadata_path=metadata_path,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
