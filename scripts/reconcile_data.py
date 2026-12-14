"""CLI script to generate the curated ATP dataset (`data/curated/atp/`) and conflict reports.

Reads untouched source CSVs from `data/raw/atp/` (Sackmann) and `data/raw/tml/` (TML):
  - Enriches `atp_players.csv` across all discovered TML seasons (2000-2026+)
  - Reconciles 2000-2025 overlapping matches from both sources (50 columns)
  - Curates 2026+ live TML seasons into the exact same 50-column schema
  - Optionally exports deduplicated player & match conflict CSVs for review

No raw files, SQL schemas, or PostgreSQL tables are modified by this script.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from tennis_analytics.reconcile_matches import (
    CURATED_MATCH_COLUMNS,
    MATCH_CONFLICT_COLUMNS,
    MatchReconciliationResult,
    curate_tml_matches_2026_plus,
    reconcile_matches_2000_2025,
)
from tennis_analytics.reconcile_players import (
    PlayerReconciliationResult,
    reconcile_players,
)

DEFAULT_RAW_DIR = Path("data/raw")
DEFAULT_CURATED_DIR = Path("data/curated/atp")
DEFAULT_START_YEAR = 2000
DEFAULT_OVERLAP_END_YEAR = 2025

_YEAR_FILE_RE = re.compile(r"^(\d{4})$")
_SACKMANN_FILE_RE = re.compile(r"^atp_matches_(\d{4})$")


@dataclass(frozen=True, slots=True)
class ReconciliationRunReport:
    """Bundle of results and output metadata returned by `run_reconciliation()`."""

    overlap_years: tuple[int, ...]
    tml_only_years: tuple[int, ...]
    players_result: PlayerReconciliationResult
    overlap_result: MatchReconciliationResult | None
    live_result: MatchReconciliationResult | None
    written_files: tuple[Path, ...]
    elapsed_seconds: float
    dry_run: bool


def _discover_year_files(
    directory: Path,
    pattern: re.Pattern[str],
    *,
    start_year: int,
    end_year: int | None,
) -> dict[int, Path]:
    """Return `{year: csv_path}` sorted by year within `[start_year, end_year]`."""
    if not directory.is_dir():
        raise FileNotFoundError(f"Directory not found: {directory}")
    found: dict[int, Path] = {}
    for path in sorted(directory.glob("*.csv")):
        m = pattern.match(path.stem)
        if not m:
            continue
        yr = int(m.group(1))
        if yr < start_year:
            continue
        if end_year is not None and yr > end_year:
            continue
        found[yr] = path
    return dict(sorted(found.items()))


def _read_sackmann_matches(paths: dict[int, Path]) -> pd.DataFrame:
    frames = [
        pd.read_csv(
            path,
            dtype={"tourney_id": "string", "tourney_date": "string", "score": "string"},
            low_memory=False,
        )
        for path in paths.values()
    ]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _read_tml_matches(paths: dict[int, Path]) -> pd.DataFrame:
    frames = [
        pd.read_csv(
            path,
            dtype={
                "tourney_id": "string",
                "tourney_date": "string",
                "winner_id": "string",
                "loser_id": "string",
                "score": "string",
            },
            low_memory=False,
        )
        for path in paths.values()
    ]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _write_curated_matches_by_season(
    matches_df: pd.DataFrame,
    curated_dir: Path,
) -> list[Path]:
    """Write one `atp_matches_YYYY.csv` per derived season (`tourney_id[:4]`)."""
    written: list[Path] = []
    if matches_df.empty:
        return written

    seasons = matches_df["tourney_id"].astype("string").str.slice(0, 4).astype(int)
    for season in sorted(seasons.unique().tolist()):
        out_path = curated_dir / f"atp_matches_{season}.csv"
        slice_df = matches_df.loc[seasons == season, list(CURATED_MATCH_COLUMNS)]
        slice_df.to_csv(out_path, index=False)
        written.append(out_path)
    return written


def run_reconciliation(
    *,
    raw_dir: Path = DEFAULT_RAW_DIR,
    curated_dir: Path = DEFAULT_CURATED_DIR,
    start_year: int = DEFAULT_START_YEAR,
    end_year: int | None = None,
    overlap_end_year: int = DEFAULT_OVERLAP_END_YEAR,
    export_conflicts: bool = False,
    dry_run: bool = False,
) -> ReconciliationRunReport:
    """Execute the full player + match reconciliation pipeline and optionally write CSV outputs."""
    t0 = time.perf_counter()

    sack_dir = raw_dir / "atp"
    tml_dir = raw_dir / "tml"
    players_path = sack_dir / "atp_players.csv"
    if not players_path.is_file():
        raise FileNotFoundError(f"Sackmann players file not found: {players_path}")

    tml_files = _discover_year_files(
        tml_dir, _YEAR_FILE_RE, start_year=start_year, end_year=end_year
    )
    if not tml_files:
        raise FileNotFoundError(
            f"No TML YYYY.csv files found in {tml_dir} for years >= {start_year}."
        )

    overlap_tml_files = {yr: p for yr, p in tml_files.items() if yr <= overlap_end_year}
    live_tml_files = {yr: p for yr, p in tml_files.items() if yr > overlap_end_year}

    sack_files = _discover_year_files(
        sack_dir,
        _SACKMANN_FILE_RE,
        start_year=start_year,
        end_year=min(overlap_end_year, end_year) if end_year is not None else overlap_end_year,
    )
    missing_sack = sorted(set(overlap_tml_files) - set(sack_files))
    if missing_sack:
        raise FileNotFoundError(
            f"Missing Sackmann atp_matches_YYYY.csv for overlap year(s): {missing_sack}"
        )
    overlap_sack_files = {yr: sack_files[yr] for yr in overlap_tml_files}

    players_raw = pd.read_csv(
        players_path,
        dtype={"dob": "string", "wikidata_id": "string"},
        low_memory=False,
    )
    overlap_sack_df = _read_sackmann_matches(overlap_sack_files)
    overlap_tml_df = _read_tml_matches(overlap_tml_files)
    live_tml_df = _read_tml_matches(live_tml_files)

    all_tml_frames = [df for df in (overlap_tml_df, live_tml_df) if not df.empty]
    all_tml_df = pd.concat(all_tml_frames, ignore_index=True)

    players_result = reconcile_players(
        players_raw,
        all_tml_df,
        sackmann_matches_df=overlap_sack_df if not overlap_sack_df.empty else None,
    )

    overlap_result: MatchReconciliationResult | None = None
    if overlap_tml_files:
        overlap_result = reconcile_matches_2000_2025(
            overlap_sack_df,
            overlap_tml_df,
            players_result,
        )

    live_result: MatchReconciliationResult | None = None
    if live_tml_files:
        live_result = curate_tml_matches_2026_plus(
            live_tml_df,
            players_result,
        )

    written: list[Path] = []
    if not dry_run:
        curated_dir.mkdir(parents=True, exist_ok=True)
        players_out = curated_dir / "atp_players.csv"
        players_result.players.to_csv(players_out, index=False)
        written.append(players_out)

        match_frames = [
            res.matches
            for res in (overlap_result, live_result)
            if res is not None and not res.matches.empty
        ]
        if match_frames:
            combined_matches = pd.concat(match_frames, ignore_index=True)
            written.extend(_write_curated_matches_by_season(combined_matches, curated_dir))

        if export_conflicts:
            conflicts_dir = curated_dir / "conflicts"
            conflicts_dir.mkdir(parents=True, exist_ok=True)

            p_conf_path = conflicts_dir / "player_conflicts.csv"
            players_result.conflicts.to_csv(p_conf_path, index=False)
            written.append(p_conf_path)

            t1_frames = [
                res.conflicts_tier1
                for res in (overlap_result, live_result)
                if res is not None and not res.conflicts_tier1.empty
            ]
            t1_df = (
                pd.concat(t1_frames, ignore_index=True)
                if t1_frames
                else pd.DataFrame(columns=MATCH_CONFLICT_COLUMNS)
            )
            t1_path = conflicts_dir / "match_conflicts_tier1.csv"
            t1_df.to_csv(t1_path, index=False)
            written.append(t1_path)

            t2_frames = [
                res.conflicts_tier2
                for res in (overlap_result, live_result)
                if res is not None and not res.conflicts_tier2.empty
            ]
            t2_df = (
                pd.concat(t2_frames, ignore_index=True)
                if t2_frames
                else pd.DataFrame(columns=MATCH_CONFLICT_COLUMNS)
            )
            t2_path = conflicts_dir / "match_conflicts_tier2.csv"
            t2_df.to_csv(t2_path, index=False)
            written.append(t2_path)

    elapsed = time.perf_counter() - t0
    return ReconciliationRunReport(
        overlap_years=tuple(overlap_tml_files.keys()),
        tml_only_years=tuple(live_tml_files.keys()),
        players_result=players_result,
        overlap_result=overlap_result,
        live_result=live_result,
        written_files=tuple(written),
        elapsed_seconds=elapsed,
        dry_run=dry_run,
    )


def _format_counts(counts: dict[str, int] | object) -> str:
    if not isinstance(counts, dict) or not counts:
        return "none"
    return ", ".join(
        f"{k}={v:,}" for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    )


def _print_report(report: ReconciliationRunReport, curated_dir: Path) -> None:
    mode = "DRY RUN (no files written)" if report.dry_run else f"WRITTEN -> {curated_dir}"
    print(f"\n=== ATP Curated Dataset Reconciliation [{mode}] ===")

    if report.overlap_years:
        print(f"  Reconciled seasons : {report.overlap_years[0]}-{report.overlap_years[-1]} ({len(report.overlap_years)} files)")
    if report.tml_only_years:
        print(f"  Live TML seasons   : {report.tml_only_years[0]}-{report.tml_only_years[-1]} ({len(report.tml_only_years)} files)")

    ps = report.players_result.summary
    print("\n--- Players (`atp_players.csv`) ---")
    print(f"  Total curated rows          : {ps.total_curated_players:,}")
    print(f"  TML players matched         : {ps.tml_matched_to_sackmann:,} / {ps.tml_players_total:,}")
    print(f"  Synthetic debutants (2026+) : {ps.synthetic_debutants:,}")
    print(f"  Sackmann duplicates merged  : {ps.sackmann_duplicates_collapsed:,}")
    print(
        f"  Bio backfills               : hand(TML)=+{ps.hands_backfilled_from_tml:,}, "
        f"height(TML)=+{ps.heights_added_from_tml:,}, height(Sack)=+{ps.heights_backfilled_from_sackmann:,}"
    )
    print(
        f"  Unresolved player conflicts : {ps.unresolved_conflicts:,} "
        f"({_format_counts(dict(ps.conflicts_by_attribute))})"
    )

    if report.overlap_result is not None:
        ms = report.overlap_result.summary
        print("\n--- Reconciled Matches (2000-2025) ---")
        print(f"  Total curated matches       : {ms.total_curated_matches:,}")
        print(
            f"  Aligned 1-to-1              : {ms.aligned_pass1 + ms.aligned_pass2:,} "
            f"(pass1={ms.aligned_pass1:,}, pass2={ms.aligned_pass2:,}, reversed={ms.aligned_reversed:,})"
        )
        print(
            f"  Source-only included        : TML-only={ms.tml_only_matches:,}, "
            f"Sackmann-only={ms.sackmann_only_matches:,}"
        )
        print(
            f"  Sackmann rows dropped       : duplicates={ms.sackmann_duplicates_dropped:,}, "
            f"excluded={ms.sackmann_excluded_rows:,}"
        )
        print(
            f"  Normalizations              : DC splits collapsed={ms.dc_split_ids_collapsed:,}, "
            f"indoor propagated={ms.indoor_rows_propagated:,}"
        )
        print(
            f"  SvGms score-verified        : Sackmann={ms.svgms_score_verified_sackmann:,}, "
            f"TML={ms.svgms_score_verified_tml:,}"
        )
        print(
            f"  Tier-1 conflicts            : {ms.tier1_conflicts:,} "
            f"({_format_counts(dict(ms.tier1_by_column))})"
        )
        print(
            f"  Tier-2 conflicts            : {ms.tier2_conflicts:,} "
            f"({_format_counts(dict(ms.tier2_by_column))})"
        )

    if report.live_result is not None:
        ls = report.live_result.summary
        print("\n--- Live TML Matches (2026+) ---")
        print(f"  Total curated matches       : {ls.total_curated_matches:,}")
        print(
            f"  Normalizations              : DC splits collapsed={ls.dc_split_ids_collapsed:,}, "
            f"indoor propagated={ls.indoor_rows_propagated:,}"
        )
        print(
            f"  Tier-1 conflicts            : {ls.tier1_conflicts:,} "
            f"({_format_counts(dict(ls.tier1_by_column))})"
        )

    if not report.dry_run:
        print(f"\n  Files written               : {len(report.written_files)}")
    print(f"  Elapsed                     : {report.elapsed_seconds:.2f}s")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate curated ATP CSVs under data/curated/atp/ from raw Sackmann + TML archives."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help="Base raw directory containing atp/ and tml/ (default: data/raw)",
    )
    parser.add_argument(
        "--curated-dir",
        type=Path,
        default=DEFAULT_CURATED_DIR,
        help="Output directory for curated ATP CSVs (default: data/curated/atp)",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        default=DEFAULT_START_YEAR,
        help="First season year to process (default: 2000)",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        default=None,
        help="Optional last season year to process (default: latest TML YYYY.csv)",
    )
    parser.add_argument(
        "--overlap-end-year",
        type=int,
        default=DEFAULT_OVERLAP_END_YEAR,
        help="Last season year reconciled from both Sackmann and TML; later years use live TML (default: 2025)",
    )
    parser.add_argument(
        "--export-conflicts",
        action="store_true",
        help="Export player_conflicts.csv, match_conflicts_tier1.csv, and match_conflicts_tier2.csv under <curated-dir>/conflicts/",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run full reconciliation in memory and print summary without writing any files",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_reconciliation(
            raw_dir=args.raw_dir,
            curated_dir=args.curated_dir,
            start_year=args.start_year,
            end_year=args.end_year,
            overlap_end_year=args.overlap_end_year,
            export_conflicts=args.export_conflicts,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    _print_report(report, args.curated_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
