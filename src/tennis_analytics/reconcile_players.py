"""Pure DataFrame player reconciliation and enrichment for Milestone 7.5.

Takes Sackmann's raw `atp_players.csv` plus TML (2000-2026+) and optional
Sackmann (2000-2025) match DataFrames, and produces:
  1. A curated `atp_players` DataFrame preserving Sackmann's exact `dob` and
     `wikidata_id`, attaching TML's official 4-char `atp_id`, collapsing
     verified Sackmann duplicate numeric IDs losslessly, cross-backfilling
     `hand` and `height` (clean integer cm), appending 2026+ debutants with
     deterministic synthetic `player_id`s, and deriving `country_history`.
  2. Strict 1-to-1 `atp_id <-> player_id` lookup maps for match reconciliation.
  3. A deduplicated `player_conflicts` DataFrame (one row per unresolved
     `(atp_id, attribute)` disagreement) so real disagreements are surfaced
     for ground-truth review rather than silently guessed.

No file I/O or database access happens in this module.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from tennis_analytics.cleaning import (
    MAX_VALID_BIRTH_YEAR,
    MAX_VALID_HEIGHT_CM,
    MIN_VALID_BIRTH_YEAR,
    MIN_VALID_HEIGHT_CM,
)
from tennis_analytics.reconcile_overrides import (
    COUNTRY_SWITCH_HISTORY,
    PLAYER_ID_OVERRIDES,
    PLAYER_PROFILE_OVERRIDES,
    SACKMANN_DUPLICATE_ID_MAP,
    normalize_ioc_code,
    normalize_tml_id,
)
from tennis_analytics.tml import (
    PlayerCrosswalkEntry,
    RAW_PLAYER_COLUMNS,
    estimate_birth_year,
    normalize_compact_name,
    normalize_name_tokens,
    split_player_name,
    synthetic_player_id,
)

CURATED_PLAYER_COLUMNS: tuple[str, ...] = (
    "player_id",
    "atp_id",
    "name_first",
    "name_last",
    "hand",
    "dob",
    "ioc",
    "country_history",
    "height",
    "wikidata_id",
)

PLAYER_CONFLICT_COLUMNS: tuple[str, ...] = (
    "atp_id",
    "player_id",
    "player_name",
    "attribute",
    "sackmann_value",
    "tml_value",
    "current_curated_value",
    "diff_magnitude",
    "detail",
    "tml_matches",
)

_VALID_HANDS: frozenset[str] = frozenset({"R", "L", "A"})
_DAYS_PER_YEAR = 365.25
_DOB_CONFLICT_THRESHOLD_DAYS = 365
_ALLOWED_PROFILE_OVERRIDE_KEYS: frozenset[str] = frozenset(
    {"name_first", "name_last", "hand", "dob", "ioc", "height"}
)


@dataclass(frozen=True, slots=True)
class PlayerReconciliationSummary:
    """High-level counts from a curated player reconciliation run."""

    total_curated_players: int
    tml_players_total: int
    tml_matched_to_sackmann: int
    synthetic_debutants: int
    sackmann_duplicates_collapsed: int
    hands_backfilled_from_tml: int
    heights_backfilled_from_sackmann: int
    heights_added_from_tml: int
    unresolved_conflicts: int
    conflicts_by_attribute: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class PlayerReconciliationResult:
    """Outputs of `reconcile_players()` for curated CSV export and match alignment."""

    players: pd.DataFrame
    tml_to_player_id: dict[str, int]
    player_id_to_atp_id: dict[int, str]
    crosswalk: tuple[PlayerCrosswalkEntry, ...]
    conflicts: pd.DataFrame
    summary: PlayerReconciliationSummary


@dataclass(frozen=True, slots=True)
class _SackmannRecord:
    player_id: int
    name_first: str | None
    name_last: str | None
    full_name: str
    hand: str | None
    dob: str | None
    birth_date: date | None
    birth_year: int | None
    ioc: str | None
    height: int | None
    wikidata_id: str | None
    tokens: frozenset[str]


@dataclass(slots=True)
class _TmlPlayerAggregate:
    atp_id: str
    name: str | None = None
    name_latest_date: int = -1
    ioc: str | None = None
    ioc_latest_date: int = -1
    hand: str | None = None
    hand_latest_date: int = -1
    height: int | None = None
    height_latest_date: int = -1
    est_birth_dates: list[date] | None = None
    birth_year: int | None = None
    match_count: int = 0
    ioc_by_year: list[tuple[int, str]] | None = None


def _clean_opt_str(value: object) -> str | None:
    """Return stripped single-spaced string or None."""
    if value is None or pd.isna(value):
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if not text or text.lower() in {"nan", "none", "<na>"}:
        return None
    return text


def _clean_hand(value: object) -> str | None:
    """Normalize handedness to 'R', 'L', 'A', or None ('U' -> None)."""
    text = _clean_opt_str(value)
    if text is None:
        return None
    upper = text.upper()
    return upper if upper in _VALID_HANDS else None


def _clean_height_cm(value: object) -> int | None:
    """Validate integer height in [140, 230] cm, returning None if missing/corrupt."""
    if value is None or pd.isna(value):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    rounded = round(num)
    if abs(num - rounded) > 1e-6:
        return None
    if MIN_VALID_HEIGHT_CM <= rounded <= MAX_VALID_HEIGHT_CM:
        return int(rounded)
    return None


def _clean_dob_string(value: object) -> tuple[str | None, date | None, int | None]:
    """Normalize raw YYYYMMDD DOB string into `(dob_str, exact_date, birth_year)`."""
    text = _clean_opt_str(value)
    if text is None:
        return None, None, None
    digits = re.sub(r"\.0$", "", text)
    year_match = re.match(r"^(\d{4})", digits)
    if not year_match:
        return None, None, None
    year = int(year_match.group(1))
    if not (MIN_VALID_BIRTH_YEAR <= year <= MAX_VALID_BIRTH_YEAR):
        return None, None, None

    if re.fullmatch(r"\d{8}", digits):
        month = int(digits[4:6])
        day = int(digits[6:8])
        if month == 0 or day == 0:
            return digits, None, year
        try:
            exact = date(year, month, day)
            return digits, exact, year
        except ValueError:
            return f"{year}0000", None, year

    return f"{year}0000", None, year


def _parse_yyyymmdd_int(value: object) -> tuple[int, int | None, date | None]:
    """Parse raw match date into `(sort_key, year, exact_date)`."""
    text = _clean_opt_str(value)
    if text is None:
        return -1, None, None
    digits = re.sub(r"\.0$", "", text)
    if not re.fullmatch(r"\d{8}", digits):
        return -1, None, None
    year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
    try:
        dt = date(year, month, day)
    except ValueError:
        return -1, None, None
    return int(digits), year, dt


def _estimate_birth_date(match_day: date | None, age: object) -> date | None:
    """Estimate exact birth date from a match date and numeric age."""
    if match_day is None or age is None or pd.isna(age):
        return None
    try:
        age_years = float(age)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(age_years) or age_years <= 0:
        return None
    birth_day = match_day - timedelta(days=round(age_years * _DAYS_PER_YEAR))
    if MIN_VALID_BIRTH_YEAR <= birth_day.year <= MAX_VALID_BIRTH_YEAR:
        return birth_day
    return None


def _median_date(dates: list[date]) -> date | None:
    """Return the median date from a non-empty list of dates."""
    if not dates:
        return None
    ordered = sorted(dates)
    return ordered[len(ordered) // 2]


def _format_country_runs(year_ioc_pairs: list[tuple[int, str]]) -> str | None:
    """Compress chronological `(year, ioc)` observations into a readable history string.

    Examples:
      - `[(2020, 'ESP'), (2025, 'ESP')]` -> `'ESP'`
      - `[(2010, 'GER'), (2013, 'GER'), (2014, 'POL'), (2025, 'POL')]`
        -> `'GER (2010-2013), POL (2014-2025)'`
    """
    if not year_ioc_pairs:
        return None

    # Determine dominant IOC per year (in case a single mid-year switch occurred,
    # keep chronological transition order by sorting on year then preserving runs).
    by_year: dict[int, Counter[str]] = {}
    for yr, code in year_ioc_pairs:
        by_year.setdefault(yr, Counter())[code] += 1

    yearly_codes = [(yr, counts.most_common(1)[0][0]) for yr, counts in sorted(by_year.items())]
    unique_codes = {code for _, code in yearly_codes}
    if len(unique_codes) == 1:
        return yearly_codes[0][1]

    runs: list[tuple[str, int, int]] = []
    for yr, code in yearly_codes:
        if runs and runs[-1][0] == code:
            prev_code, start_yr, _ = runs[-1]
            runs[-1] = (prev_code, start_yr, yr)
        else:
            runs.append((code, yr, yr))

    parts = [
        f"{code} ({start})" if start == end else f"{code} ({start}-{end})"
        for code, start, end in runs
    ]
    return ", ".join(parts)


def _collapse_sackmann_players(
    players_df: pd.DataFrame,
    duplicate_id_map: Mapping[int, int],
) -> tuple[dict[int, _SackmannRecord], int]:
    """Parse Sackmann `atp_players.csv` and losslessly collapse verified duplicate IDs."""
    missing = [col for col in RAW_PLAYER_COLUMNS if col not in players_df.columns]
    if missing:
        raise ValueError(f"Missing required players column(s): {', '.join(missing)}")

    raw_rows: dict[int, dict[str, object]] = {}
    for row in players_df[list(RAW_PLAYER_COLUMNS)].itertuples(index=False, name=None):
        raw_pid, first, last, hand, dob, ioc, height, wikidata = row
        if raw_pid is None or pd.isna(raw_pid):
            continue
        pid = int(raw_pid)
        if pid in raw_rows:
            raise ValueError(f"Duplicate player_id={pid} found in raw players DataFrame.")
        dob_str, birth_date, birth_year = _clean_dob_string(dob)
        raw_rows[pid] = {
            "player_id": pid,
            "name_first": _clean_opt_str(first),
            "name_last": _clean_opt_str(last),
            "hand": _clean_hand(hand),
            "dob": dob_str,
            "birth_date": birth_date,
            "birth_year": birth_year,
            "ioc": normalize_ioc_code(ioc),
            "height": _clean_height_cm(height),
            "wikidata_id": _clean_opt_str(wikidata),
        }

    collapsed_count = 0
    for dup_id, canon_id in duplicate_id_map.items():
        if dup_id == canon_id or dup_id not in raw_rows:
            continue
        dup_row = raw_rows.pop(dup_id)
        collapsed_count += 1
        if canon_id not in raw_rows:
            # If the canonical ID is absent in a filtered test slice, promote the row.
            dup_row["player_id"] = canon_id
            raw_rows[canon_id] = dup_row
            continue
        canon_row = raw_rows[canon_id]
        # Lossless backfill: fill only missing fields on the canonical row.
        for field in ("name_first", "name_last", "hand", "height", "ioc", "wikidata_id"):
            if canon_row[field] is None and dup_row[field] is not None:
                canon_row[field] = dup_row[field]
        # Prefer exact DOB over partial/missing DOB.
        if canon_row["birth_date"] is None and dup_row["birth_date"] is not None:
            canon_row["dob"] = dup_row["dob"]
            canon_row["birth_date"] = dup_row["birth_date"]
            canon_row["birth_year"] = dup_row["birth_year"]
        elif canon_row["dob"] is None and dup_row["dob"] is not None:
            canon_row["dob"] = dup_row["dob"]
            canon_row["birth_year"] = dup_row["birth_year"]

    records: dict[int, _SackmannRecord] = {}
    for pid, r in raw_rows.items():
        first_s = str(r["name_first"] or "")
        last_s = str(r["name_last"] or "")
        full_name = f"{first_s} {last_s}".strip()
        records[pid] = _SackmannRecord(
            player_id=pid,
            name_first=r["name_first"],  # type: ignore[arg-type]
            name_last=r["name_last"],  # type: ignore[arg-type]
            full_name=full_name,
            hand=r["hand"],  # type: ignore[arg-type]
            dob=r["dob"],  # type: ignore[arg-type]
            birth_date=r["birth_date"],  # type: ignore[arg-type]
            birth_year=r["birth_year"],  # type: ignore[arg-type]
            ioc=r["ioc"],  # type: ignore[arg-type]
            height=r["height"],  # type: ignore[arg-type]
            wikidata_id=r["wikidata_id"],  # type: ignore[arg-type]
            tokens=frozenset(normalize_name_tokens(full_name)),
        )
    return records, collapsed_count


def _collect_sackmann_match_signals(
    sackmann_matches_df: pd.DataFrame | None,
    duplicate_id_map: Mapping[int, int],
) -> tuple[Counter[int], dict[int, list[tuple[int, str]]]]:
    """Collect canonical Sackmann active match counts and per-year IOC history."""
    counts: Counter[int] = Counter()
    ioc_history: dict[int, list[tuple[int, str]]] = {}

    if sackmann_matches_df is None or sackmann_matches_df.empty:
        return counts, ioc_history

    has_date = "tourney_date" in sackmann_matches_df.columns
    for prefix in ("winner", "loser"):
        id_col = f"{prefix}_id"
        ioc_col = f"{prefix}_ioc"
        if id_col not in sackmann_matches_df.columns:
            continue
        has_ioc = ioc_col in sackmann_matches_df.columns
        cols = [id_col]
        if has_date:
            cols.append("tourney_date")
        if has_ioc:
            cols.append(ioc_col)

        for row in sackmann_matches_df[cols].itertuples(index=False, name=None):
            raw_pid = row[0]
            if raw_pid is None or pd.isna(raw_pid):
                continue
            try:
                pid = duplicate_id_map.get(int(raw_pid), int(raw_pid))
            except (TypeError, ValueError):
                continue
            counts[pid] += 1
            if has_date and has_ioc:
                _, yr, _ = _parse_yyyymmdd_int(row[1])
                code = normalize_ioc_code(row[2])
                if yr is not None and code is not None:
                    ioc_history.setdefault(pid, []).append((yr, code))

    return counts, ioc_history


def _aggregate_tml_players(tml_matches_df: pd.DataFrame) -> dict[str, _TmlPlayerAggregate]:
    """Collect canonical TML players and their latest/best attributes from match rows."""
    required = (
        "tourney_date",
        "winner_id",
        "winner_name",
        "winner_hand",
        "winner_ht",
        "winner_ioc",
        "winner_age",
        "loser_id",
        "loser_name",
        "loser_hand",
        "loser_ht",
        "loser_ioc",
        "loser_age",
    )
    missing = [col for col in required if col not in tml_matches_df.columns]
    if missing:
        raise ValueError(f"Missing required TML match column(s): {', '.join(missing)}")

    aggregates: dict[str, _TmlPlayerAggregate] = {}
    if tml_matches_df.empty:
        return aggregates

    for prefix in ("winner", "loser"):
        cols = [
            f"{prefix}_id",
            f"{prefix}_name",
            f"{prefix}_hand",
            f"{prefix}_ht",
            f"{prefix}_ioc",
            f"{prefix}_age",
            "tourney_date",
        ]
        for row in tml_matches_df[cols].itertuples(index=False, name=None):
            raw_id, raw_name, raw_hand, raw_ht, raw_ioc, raw_age, raw_date = row
            atp_id = normalize_tml_id(raw_id)
            if atp_id is None:
                raise ValueError(f"Found missing {prefix}_id value in TML match data.")

            agg = aggregates.get(atp_id)
            if agg is None:
                agg = _TmlPlayerAggregate(atp_id=atp_id, est_birth_dates=[], ioc_by_year=[])
                aggregates[atp_id] = agg

            agg.match_count += 1
            date_key, yr, match_day = _parse_yyyymmdd_int(raw_date)

            name = _clean_opt_str(raw_name)
            if name is not None and (agg.name is None or date_key >= agg.name_latest_date):
                agg.name = name
                agg.name_latest_date = date_key

            ioc = normalize_ioc_code(raw_ioc)
            if ioc is not None:
                if agg.ioc is None or date_key >= agg.ioc_latest_date:
                    agg.ioc = ioc
                    agg.ioc_latest_date = date_key
                if yr is not None and agg.ioc_by_year is not None:
                    agg.ioc_by_year.append((yr, ioc))

            hand = _clean_hand(raw_hand)
            if hand is not None and (agg.hand is None or date_key >= agg.hand_latest_date):
                agg.hand = hand
                agg.hand_latest_date = date_key

            ht = _clean_height_cm(raw_ht)
            if ht is not None and (agg.height is None or date_key >= agg.height_latest_date):
                agg.height = ht
                agg.height_latest_date = date_key

            est_bday = _estimate_birth_date(match_day, raw_age)
            if est_bday is not None and agg.est_birth_dates is not None:
                agg.est_birth_dates.append(est_bday)
            if agg.birth_year is None:
                agg.birth_year = estimate_birth_year(raw_date, raw_age)

    for agg in aggregates.values():
        if agg.est_birth_dates:
            med = _median_date(agg.est_birth_dates)
            if med is not None:
                agg.birth_year = med.year

    return aggregates


def _select_best_record(
    candidates: list[_SackmannRecord],
    player: _TmlPlayerAggregate,
    active_counts: Mapping[int, int],
) -> tuple[_SackmannRecord, bool]:
    """Disambiguate duplicate-name Sackmann candidates deterministically."""
    if len(candidates) == 1:
        return candidates[0], False

    pool = candidates

    if player.ioc is not None:
        ioc_matches = [c for c in pool if c.ioc == player.ioc]
        if ioc_matches:
            pool = ioc_matches

    if len(pool) > 1 and player.birth_year is not None:
        dob_matches = [
            c
            for c in pool
            if c.birth_year is not None and abs(c.birth_year - player.birth_year) <= 1
        ]
        if dob_matches:
            pool = dob_matches

    chosen = min(
        pool,
        key=lambda c: (
            -active_counts.get(c.player_id, 0),
            0 if c.birth_year is not None else 1,
            c.player_id,
        ),
    )
    return chosen, True


def _resolve_tml_crosswalk(
    tml_players: Mapping[str, _TmlPlayerAggregate],
    sack_records: Mapping[int, _SackmannRecord],
    active_counts: Mapping[int, int],
    overrides: Mapping[str, int],
    duplicate_id_map: Mapping[int, int],
) -> tuple[dict[str, int], list[PlayerCrosswalkEntry]]:
    """Map every canonical TML `atp_id` to a unique canonical integer `player_id`."""
    by_compact: dict[str, list[_SackmannRecord]] = {}
    by_sorted_tokens: dict[tuple[str, ...], list[_SackmannRecord]] = {}
    by_ioc: dict[str, list[_SackmannRecord]] = {}

    for rec in sack_records.values():
        compact = normalize_compact_name(rec.full_name)
        if compact:
            by_compact.setdefault(compact, []).append(rec)
        tokens_tuple = normalize_name_tokens(rec.full_name)
        if tokens_tuple:
            by_sorted_tokens.setdefault(tuple(sorted(tokens_tuple)), []).append(rec)
        if rec.ioc is not None and len(rec.tokens) >= 2:
            by_ioc.setdefault(rec.ioc, []).append(rec)

    used_ids: set[int] = set(sack_records.keys())
    tml_to_pid: dict[str, int] = {}
    pid_to_tml: dict[int, str] = {}
    entries: list[PlayerCrosswalkEntry] = []

    for atp_id in sorted(tml_players.keys()):
        player = tml_players[atp_id]
        player_name = player.name or ""
        matched: _SackmannRecord | None = None
        method = ""
        was_ambig = False

        # Layer 1: explicit verified override (normalized IOCs checked for safety).
        if atp_id in overrides:
            raw_target = int(overrides[atp_id])
            target_id = duplicate_id_map.get(raw_target, raw_target)
            if target_id not in sack_records:
                raise ValueError(
                    f"Override for TML ID {atp_id!r} points to unknown Sackmann player_id={target_id}."
                )
            matched = sack_records[target_id]
            method = "override"
        else:
            # Layer 2: compact ASCII name match.
            compact_hits = by_compact.get(normalize_compact_name(player_name), [])
            if compact_hits:
                matched, was_ambig = _select_best_record(compact_hits, player, active_counts)
                method = "compact_name"
            else:
                # Layer 3: sorted token match (Eastern name order).
                tokens_tuple = normalize_name_tokens(player_name)
                token_hits = by_sorted_tokens.get(tuple(sorted(tokens_tuple)), [])
                if token_hits:
                    matched, was_ambig = _select_best_record(token_hits, player, active_counts)
                    method = "token_name"
                else:
                    # Layer 4: guarded token-subset match (exact normalized IOC + DOB +-1y).
                    token_set = frozenset(tokens_tuple)
                    subset_hits: list[_SackmannRecord] = []
                    if (
                        player.ioc is not None
                        and player.birth_year is not None
                        and len(token_set) >= 2
                    ):
                        for cand in by_ioc.get(player.ioc, ()):
                            if cand.birth_year is None or abs(cand.birth_year - player.birth_year) > 1:
                                continue
                            if token_set.issubset(cand.tokens) or cand.tokens.issubset(token_set):
                                subset_hits.append(cand)
                    if subset_hits:
                        matched, was_ambig = _select_best_record(subset_hits, player, active_counts)
                        method = "subset_name_ioc_dob"

        if matched is not None:
            if matched.player_id in pid_to_tml:
                other_id = pid_to_tml[matched.player_id]
                raise ValueError(
                    f"Many-to-one crosswalk collision: TML IDs {other_id!r} and {atp_id!r} "
                    f"both resolved to Sackmann player_id={matched.player_id} ({matched.full_name}). "
                    "Add a TML_ID_ALIASES or PLAYER_ID_OVERRIDES entry."
                )
            tml_to_pid[atp_id] = matched.player_id
            pid_to_tml[matched.player_id] = atp_id
            entries.append(
                PlayerCrosswalkEntry(
                    tml_id=atp_id,
                    tml_name=player_name,
                    ioc=player.ioc,
                    sackmann_id=matched.player_id,
                    matched_name=matched.full_name,
                    method=method,
                    was_ambiguous=was_ambig,
                )
            )
            continue

        # Layer 5: brand-new debutant -> deterministic synthetic integer ID.
        synth_id = synthetic_player_id(atp_id, used_ids)
        used_ids.add(synth_id)
        tml_to_pid[atp_id] = synth_id
        pid_to_tml[synth_id] = atp_id
        entries.append(
            PlayerCrosswalkEntry(
                tml_id=atp_id,
                tml_name=player_name,
                ioc=player.ioc,
                sackmann_id=synth_id,
                matched_name=player_name,
                method="synthetic_debutant",
                was_ambiguous=False,
            )
        )

    return tml_to_pid, entries


def reconcile_players(
    players_df: pd.DataFrame,
    tml_matches_df: pd.DataFrame,
    *,
    sackmann_matches_df: pd.DataFrame | None = None,
    id_overrides: Mapping[str, int] | None = None,
    duplicate_id_map: Mapping[int, int] | None = None,
    profile_overrides: Mapping[str, Mapping[str, object]] | None = None,
    country_switch_history: Mapping[str, str] | None = None,
    min_height_conflict_cm: int = 4,
) -> PlayerReconciliationResult:
    """Build the curated `atp_players` table, 1-to-1 ID maps, and player conflict log.

    Rules applied (per `docs/milestone_7_5_reconciliation_plan.md`):
      - Base: Sackmann `atp_players.csv` with verified duplicate numeric IDs
        collapsed losslessly into their canonical `player_id`.
      - `atp_id`: official TML ATP ID attached for all players active in TML
        (after normalizing `TML_ID_ALIASES`).
      - `hand`: Sackmann primary (`'U'` -> `NULL`), backfilled from TML; real
        `R`/`L`/`A` disagreements logged in `conflicts`.
      - `height`: TML primary (validated integer cm in `[140, 230]`), backfilled
        from Sackmann; disagreements `>= min_height_conflict_cm` (default `4` cm,
        treating `1–3 cm` imperial rounding as TML-preferred) logged in `conflicts`
        sorted largest first.
      - `dob`: Sackmann exact `YYYYMMDD` primary; `YYYY0000` estimated for
        missing/synthetic debutants; median TML age discrepancy `> 365` days logged.
      - `ioc` & `country_history`: normalized via `IOC_CODE_ALIASES`; TML latest
        IOC preferred on switches, chronological match runs formatted as
        `"A (y1-y2), B (y3-y4)"`, static cross-source IOC diffs logged in `conflicts`,
        and verified entries in `country_switch_history` / `profile_overrides`
        applied cleanly.
    """
    eff_id_overrides = dict(PLAYER_ID_OVERRIDES) if id_overrides is None else dict(id_overrides)
    eff_dup_map = (
        dict(SACKMANN_DUPLICATE_ID_MAP) if duplicate_id_map is None else dict(duplicate_id_map)
    )
    eff_profile_overrides = (
        dict(PLAYER_PROFILE_OVERRIDES) if profile_overrides is None else dict(profile_overrides)
    )
    eff_country_history = (
        dict(COUNTRY_SWITCH_HISTORY)
        if country_switch_history is None
        else dict(country_switch_history)
    )

    for ov_atp_id, ov_fields in eff_profile_overrides.items():
        unknown_keys = set(ov_fields.keys()) - _ALLOWED_PROFILE_OVERRIDE_KEYS
        if unknown_keys:
            raise ValueError(
                f"Unknown profile override key(s) for {ov_atp_id!r}: {sorted(unknown_keys)}"
            )

    sack_records, duplicates_collapsed = _collapse_sackmann_players(players_df, eff_dup_map)
    active_counts, sack_ioc_by_year = _collect_sackmann_match_signals(
        sackmann_matches_df, eff_dup_map
    )
    tml_players = _aggregate_tml_players(tml_matches_df)

    tml_to_pid, crosswalk = _resolve_tml_crosswalk(
        tml_players=tml_players,
        sack_records=sack_records,
        active_counts=active_counts,
        overrides=eff_id_overrides,
        duplicate_id_map=eff_dup_map,
    )
    pid_to_atp_id = {pid: atp_id for atp_id, pid in tml_to_pid.items()}

    curated_rows: list[dict[str, object]] = []
    conflict_rows: list[dict[str, object]] = []

    hands_backfilled = 0
    heights_backfilled = 0
    heights_added = 0
    synthetic_count = 0

    # 1. Emit all canonical Sackmann players, enriching those active in TML.
    for pid in sorted(sack_records.keys()):
        rec = sack_records[pid]
        atp_id = pid_to_atp_id.get(pid)
        tml = tml_players.get(atp_id) if atp_id is not None else None
        overrides_for_player = eff_profile_overrides.get(atp_id, {}) if atp_id is not None else {}

        name_first = rec.name_first
        name_last = rec.name_last
        dob = rec.dob
        if dob is None and tml is not None and tml.birth_year is not None:
            dob = f"{tml.birth_year}0000"
        wikidata_id = rec.wikidata_id

        # Hand: Sackmann primary, TML backfill.
        hand = rec.hand
        if hand is None and tml is not None and tml.hand is not None:
            hand = tml.hand
            hands_backfilled += 1

        # Height: TML primary (clean int cm), Sackmann backfill.
        if tml is not None and tml.height is not None:
            height: int | None = tml.height
            if rec.height is None:
                heights_added += 1
        else:
            height = rec.height
            if tml is not None and rec.height is not None:
                heights_backfilled += 1

        # IOC & country_history.
        sack_ioc = rec.ioc
        tml_ioc = tml.ioc if tml is not None else None
        combined_year_iocs: list[tuple[int, str]] = []
        if pid in sack_ioc_by_year:
            combined_year_iocs.extend(sack_ioc_by_year[pid])
        if tml is not None and tml.ioc_by_year:
            combined_year_iocs.extend(tml.ioc_by_year)

        ioc = tml_ioc if tml_ioc is not None else sack_ioc
        if atp_id is not None and atp_id in eff_country_history:
            country_history: str | None = eff_country_history[atp_id]
        else:
            run_history = _format_country_runs(combined_year_iocs)
            if (
                sack_ioc is not None
                and tml_ioc is not None
                and sack_ioc != tml_ioc
                and (run_history is None or "," not in run_history)
            ):
                country_history = f"{sack_ioc}, {tml_ioc}"
            else:
                country_history = run_history if run_history is not None else ioc

        # Apply explicit verified ground-truth profile overrides (if any).
        if "name_first" in overrides_for_player:
            name_first = _clean_opt_str(overrides_for_player["name_first"])
        if "name_last" in overrides_for_player:
            name_last = _clean_opt_str(overrides_for_player["name_last"])
        if "hand" in overrides_for_player:
            hand = _clean_hand(overrides_for_player["hand"])
        if "dob" in overrides_for_player:
            dob, _, _ = _clean_dob_string(overrides_for_player["dob"])
        if "ioc" in overrides_for_player:
            ioc = normalize_ioc_code(overrides_for_player["ioc"])
            if atp_id is not None and atp_id not in eff_country_history:
                country_history = ioc
        if "height" in overrides_for_player:
            height = _clean_height_cm(overrides_for_player["height"])

        # Log unresolved cross-source disagreements (never silently guess).
        if tml is not None and atp_id is not None:
            display_name = tml.name or rec.full_name

            if (
                "hand" not in overrides_for_player
                and rec.hand is not None
                and tml.hand is not None
                and rec.hand != tml.hand
            ):
                conflict_rows.append(
                    {
                        "atp_id": atp_id,
                        "player_id": pid,
                        "player_name": display_name,
                        "attribute": "hand",
                        "sackmann_value": rec.hand,
                        "tml_value": tml.hand,
                        "current_curated_value": hand,
                        "diff_magnitude": 1000.0,
                        "detail": f"hand mismatch ({rec.hand} vs {tml.hand})",
                        "tml_matches": tml.match_count,
                    }
                )

            if (
                "height" not in overrides_for_player
                and rec.height is not None
                and tml.height is not None
                and rec.height != tml.height
            ):
                diff_cm = abs(rec.height - tml.height)
                if diff_cm >= min_height_conflict_cm:
                    conflict_rows.append(
                        {
                            "atp_id": atp_id,
                            "player_id": pid,
                            "player_name": display_name,
                            "attribute": "height",
                            "sackmann_value": str(rec.height),
                            "tml_value": str(tml.height),
                            "current_curated_value": str(height) if height is not None else None,
                            "diff_magnitude": float(diff_cm),
                            "detail": f"height diff {diff_cm} cm",
                            "tml_matches": tml.match_count,
                        }
                    )

            if (
                "dob" not in overrides_for_player
                and rec.birth_date is not None
                and tml.est_birth_dates
            ):
                med_est = _median_date(tml.est_birth_dates)
                if med_est is not None:
                    diff_days = abs((rec.birth_date - med_est).days)
                    if diff_days > _DOB_CONFLICT_THRESHOLD_DAYS:
                        conflict_rows.append(
                            {
                                "atp_id": atp_id,
                                "player_id": pid,
                                "player_name": display_name,
                                "attribute": "dob",
                                "sackmann_value": rec.birth_date.isoformat(),
                                "tml_value": med_est.isoformat(),
                                "current_curated_value": dob,
                                "diff_magnitude": float(diff_days),
                                "detail": f"median estimated DOB differs by {diff_days} days",
                                "tml_matches": tml.match_count,
                            }
                        )

            if (
                "ioc" not in overrides_for_player
                and atp_id not in eff_country_history
                and sack_ioc is not None
                and tml_ioc is not None
                and sack_ioc != tml_ioc
            ):
                conflict_rows.append(
                    {
                        "atp_id": atp_id,
                        "player_id": pid,
                        "player_name": display_name,
                        "attribute": "ioc",
                        "sackmann_value": sack_ioc,
                        "tml_value": tml_ioc,
                        "current_curated_value": ioc,
                        "diff_magnitude": 100.0,
                        "detail": f"nationality switch or IOC diff ({sack_ioc} vs {tml_ioc}); verify switch years",
                        "tml_matches": tml.match_count,
                    }
                )

        curated_rows.append(
            {
                "player_id": pid,
                "atp_id": atp_id if atp_id is not None else pd.NA,
                "name_first": name_first if name_first is not None else pd.NA,
                "name_last": name_last if name_last is not None else pd.NA,
                "hand": hand if hand is not None else pd.NA,
                "dob": dob if dob is not None else pd.NA,
                "ioc": ioc if ioc is not None else pd.NA,
                "country_history": country_history if country_history is not None else pd.NA,
                "height": height if height is not None else pd.NA,
                "wikidata_id": wikidata_id if wikidata_id is not None else pd.NA,
            }
        )

    # 2. Append brand-new TML debutants (synthetic_debutant entries).
    for entry in crosswalk:
        if entry.method != "synthetic_debutant":
            continue
        synthetic_count += 1
        tml = tml_players[entry.tml_id]
        overrides_for_player = eff_profile_overrides.get(entry.tml_id, {})

        name_first, name_last = split_player_name(tml.name or "")
        hand = tml.hand
        dob = f"{tml.birth_year}0000" if tml.birth_year is not None else None
        ioc = tml.ioc
        height = tml.height
        country_history = (
            eff_country_history[entry.tml_id]
            if entry.tml_id in eff_country_history
            else (_format_country_runs(tml.ioc_by_year or []) or ioc)
        )

        if "name_first" in overrides_for_player:
            name_first = _clean_opt_str(overrides_for_player["name_first"])
        if "name_last" in overrides_for_player:
            name_last = _clean_opt_str(overrides_for_player["name_last"])
        if "hand" in overrides_for_player:
            hand = _clean_hand(overrides_for_player["hand"])
        if "dob" in overrides_for_player:
            dob, _, _ = _clean_dob_string(overrides_for_player["dob"])
        if "ioc" in overrides_for_player:
            ioc = normalize_ioc_code(overrides_for_player["ioc"])
            if entry.tml_id not in eff_country_history and country_history is None:
                country_history = ioc
        if "height" in overrides_for_player:
            height = _clean_height_cm(overrides_for_player["height"])

        curated_rows.append(
            {
                "player_id": entry.sackmann_id,
                "atp_id": entry.tml_id,
                "name_first": name_first if name_first is not None else pd.NA,
                "name_last": name_last if name_last is not None else pd.NA,
                "hand": hand if hand is not None else pd.NA,
                "dob": dob if dob is not None else pd.NA,
                "ioc": ioc if ioc is not None else pd.NA,
                "country_history": country_history if country_history is not None else pd.NA,
                "height": height if height is not None else pd.NA,
                "wikidata_id": pd.NA,
            }
        )

    curated_df = pd.DataFrame(curated_rows, columns=CURATED_PLAYER_COLUMNS)
    if not curated_df.empty:
        curated_df["player_id"] = curated_df["player_id"].astype("Int64")
        curated_df["height"] = curated_df["height"].astype("Int64")
        for text_col in (
            "atp_id",
            "name_first",
            "name_last",
            "hand",
            "dob",
            "ioc",
            "country_history",
            "wikidata_id",
        ):
            curated_df[text_col] = curated_df[text_col].astype("string")
        curated_df = curated_df.sort_values("player_id", kind="mergesort").reset_index(drop=True)

    conflicts_df = pd.DataFrame(conflict_rows, columns=PLAYER_CONFLICT_COLUMNS)
    if not conflicts_df.empty:
        conflicts_df = conflicts_df.sort_values(
            ["attribute", "diff_magnitude", "tml_matches", "atp_id"],
            ascending=[True, False, False, True],
            kind="mergesort",
        ).reset_index(drop=True)

    conflicts_by_attr = (
        dict(Counter(conflicts_df["attribute"].tolist())) if not conflicts_df.empty else {}
    )
    summary = PlayerReconciliationSummary(
        total_curated_players=len(curated_df),
        tml_players_total=len(tml_players),
        tml_matched_to_sackmann=len(tml_players) - synthetic_count,
        synthetic_debutants=synthetic_count,
        sackmann_duplicates_collapsed=duplicates_collapsed,
        hands_backfilled_from_tml=hands_backfilled,
        heights_backfilled_from_sackmann=heights_backfilled,
        heights_added_from_tml=heights_added,
        unresolved_conflicts=len(conflicts_df),
        conflicts_by_attribute=conflicts_by_attr,
    )

    return PlayerReconciliationResult(
        players=curated_df,
        tml_to_player_id=tml_to_pid,
        player_id_to_atp_id=pid_to_atp_id,
        crosswalk=tuple(crosswalk),
        conflicts=conflicts_df,
        summary=summary,
    )
