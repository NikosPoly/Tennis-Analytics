"""Download raw tennis match and player CSVs from the Sackmann archive."""

from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = "https://raw.githubusercontent.com/Aneeshers/tennis-sackmann-archive/main"
TIMEOUT_SECONDS = 30


def download_file(url: str, dest: Path, force: bool = False) -> str:
    """Download url to dest atomically. Returns 'skipped', 'downloaded', or 'failed'."""
    if dest.exists() and dest.stat().st_size > 0 and not force:
        print(f"  [skip] {dest.name} (already exists)")
        return "skipped"

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Tennis-Analytics/1.0"},
    )

    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = response.read()
        tmp_path.write_bytes(data)
        tmp_path.replace(dest)
        size_kb = len(data) / 1024
        print(f"  [ok]   {dest.name} ({size_kb:.1f} KB)")
        return "downloaded"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if tmp_path.exists():
            tmp_path.unlink()
        print(f"  [fail] {dest.name}: {exc}", file=sys.stderr)
        return "failed"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for downloading raw CSVs."""
    parser = argparse.ArgumentParser(
        description="Download ATP/WTA player and match CSV files into data/."
    )
    parser.add_argument(
        "--tour",
        choices=("atp", "wta"),
        default="atp",
        help="Tour to download (default: atp)",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        default=2000,
        help="First season year to download (default: 2000)",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        default=2026,
        help="Last season year to download (default: 2026)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw"),
        help="Base directory for raw CSV files; saved under <output-dir>/<tour>/ (default: data/raw)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download files even if they already exist locally",
    )
    args = parser.parse_args(argv)

    if args.start_year > args.end_year:
        parser.error("--start-year must be <= --end-year")

    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    filenames = [f"{args.tour}_players.csv"] + [
        f"{args.tour}_matches_{year}.csv"
        for year in range(args.start_year, args.end_year + 1)
    ]

    tour_dir = args.output_dir / args.tour
    print(
        f"Downloading {len(filenames)} file(s) for {args.tour.upper()} "
        f"({args.start_year}-{args.end_year}) into {tour_dir}/..."
    )

    counts = {"downloaded": 0, "skipped": 0, "failed": 0}
    for filename in filenames:
        url = f"{BASE_URL}/{args.tour}/{filename}"
        status = download_file(url, tour_dir / filename, force=args.force)
        counts[status] += 1

    print(
        f"\nDone: {counts['downloaded']} downloaded, "
        f"{counts['skipped']} skipped, {counts['failed']} failed."
    )
    return 1 if counts["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
