"""Pure DataFrame match reconciliation (2000-2025) and TML curation (2026+).

Implements all 50 column rules from `docs/milestone_7_5_reconciliation_plan.md`:
  - `reconcile_matches_2000_2025()`: aligns Sackmann and TML 1-to-1 across
    2000-2025, merges the real match union, applies primary/backfill/math-guard
    rules across all 50 columns, enforces per-`tourney_id` metadata consistency
    and unique `(tourney_id, match_num)`, and exports Tier-1 (high-impact) and
    Tier-2 (bulk low-impact) conflict tables.
  - `curate_tml_matches_2026_plus()`: normalizes live 2026+ TML seasons into
    the exact same 50-column curated schema (collapsing any Davis Cup split IDs,
    propagating `indoor`, guarding against `SvGms == 0` when `svpt > 0`, etc.).

No file I/O or database access happens in this module.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

import pandas as pd

from tennis_analytics.cleaning import (
    MAX_VALID_HEIGHT_CM,
    MIN_VALID_HEIGHT_CM,
    RAW_TO_SQL_STAT_COLUMNS,
)
from tennis_analytics.reconcile_overrides import (
    AGE_PREFER_TML_PLAYERS,
    AGE_PREFER_TML_TOURNEYS,
    ENTRY_CODE_ALIASES,
    INDOOR_TOURNEY_OVERRIDES,
    MATCH_FIELD_OVERRIDES,
    MINUTES_PREFER_SACKMANN_TOURNEYS,
    PLAYER_PROFILE_OVERRIDES,
    SACKMANN_DUPLICATE_ID_MAP,
    SACKMANN_MATCH_EXCLUSIONS,
    SACKMANN_MATCH_PLAYER_FIXES,
    SACKMANN_WINNER_LOSER_SWAPS,
    SURFACE_TOURNEY_OVERRIDES,
    TML_MATCH_PLAYER_FIXES,
    TOURNEY_DATE_OVERRIDES,
    TOURNEY_NAME_FIXES,
    normalize_ioc_code,
    normalize_tml_id,
)
from tennis_analytics.reconcile_players import PlayerReconciliationResult
from tennis_analytics.tml import SACKMANN_MATCH_COLUMNS, normalize_compact_name

CURATED_MATCH_COLUMNS: tuple[str, ...] = (
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
    "indoor",
    "tourney_date",
    "match_num",
    "winner_id",
    "winner_seed",
    "winner_entry",
    "winner_name",
    "winner_hand",
    "winner_ht",
    "winner_ioc",
    "winner_age",
    "loser_id",
    "loser_seed",
    "loser_entry",
    "loser_name",
    "loser_hand",
    "loser_ht",
    "loser_ioc",
    "loser_age",
    "score",
    "best_of",
    "round",
    "minutes",
    *RAW_TO_SQL_STAT_COLUMNS.keys(),
    "winner_rank",
    "winner_rank_points",
    "loser_rank",
    "loser_rank_points",
)

MATCH_CONFLICT_COLUMNS: tuple[str, ...] = (
    "tier",
    "season",
    "tourney_id",
    "tourney_name",
    "tourney_level",
    "tourney_date",
    "winner_id",
    "winner_name",
    "loser_id",
    "loser_name",
    "column",
    "sackmann_value",
    "tml_value",
    "current_curated_value",
    "detail",
)

_STAT_SUFFIXES: tuple[str, ...] = (
    "ace",
    "df",
    "svpt",
    "1stIn",
    "1stWon",
    "2ndWon",
    "SvGms",
    "bpSaved",
    "bpFaced",
)
_OTHER_16_STAT_SUFFIXES: tuple[str, ...] = (
    "ace",
    "df",
    "svpt",
    "1stIn",
    "1stWon",
    "2ndWon",
    "bpSaved",
    "bpFaced",
)
_VALID_HANDS: frozenset[str] = frozenset({"R", "L", "A"})
_VALID_INDOOR: frozenset[str] = frozenset({"I", "O"})
_MAX_ALIGN_DAY_GAP = 14
_WO_RE = re.compile(r"\bw/o\b|\bwalkover\b", re.IGNORECASE)
_INCOMPLETE_SCORE_RE = re.compile(
    r"W/O|WALKOVER|RET|DEF|ABD|UNF|WEA|PLAYED",
    re.IGNORECASE,
)
_DC_SPLIT_ID_RE = re.compile(
    r"^(\d{4}-.*-DC-\d{4}-.+?-[A-Z]{3}-[A-Z]{3}-)0[2-9]$"
)
_LEADING_ZERO_ID_RE = re.compile(r"^(\d{4}-)0+(\d+)$")
_ZERO_ZERO_RET_RE = re.compile(r"(?:^|\s)0-0\s+ret\.?$", re.IGNORECASE)
_TRAILING_RET_RE = re.compile(r"\s+ret\.?$", re.IGNORECASE)
_TRAILING_SUPER_TB_RE = re.compile(r"^(.*?)\s*\[(\d+)-(\d+)\]$")
_SET_SCORE_TOKEN_RE = re.compile(r"^(\d+)-(\d+)(?:\(\d+\))?$")
_BRACKET_SCORE_TOKEN_RE = re.compile(r"^\[(\d+)-(\d+)\]$")

_INT_CURATED_COLUMNS: tuple[str, ...] = (
    "draw_size",
    "match_num",
    "winner_seed",
    "winner_ht",
    "loser_seed",
    "loser_ht",
    "best_of",
    "minutes",
    *RAW_TO_SQL_STAT_COLUMNS.keys(),
    "winner_rank",
    "winner_rank_points",
    "loser_rank",
    "loser_rank_points",
)
_FLOAT_CURATED_COLUMNS: tuple[str, ...] = ("winner_age", "loser_age")
_TEXT_CURATED_COLUMNS: tuple[str, ...] = tuple(
    col
    for col in CURATED_MATCH_COLUMNS
    if col not in _INT_CURATED_COLUMNS and col not in _FLOAT_CURATED_COLUMNS
)

_SACKMANN_SWAP_PAIRS: tuple[tuple[str, str], ...] = (
    ("winner_id", "loser_id"),
    ("winner_seed", "loser_seed"),
    ("winner_entry", "loser_entry"),
    ("winner_name", "loser_name"),
    ("winner_hand", "loser_hand"),
    ("winner_ht", "loser_ht"),
    ("winner_ioc", "loser_ioc"),
    ("winner_age", "loser_age"),
    ("winner_rank", "loser_rank"),
    ("winner_rank_points", "loser_rank_points"),
    *((f"w_{s}", f"l_{s}") for s in _STAT_SUFFIXES),
)

_ROUND_ORDER: dict[str, int] = {
    "RR": 1,
    "R128": 2,
    "R64": 3,
    "R32": 4,
    "R16": 5,
    "QF": 6,
    "SF": 7,
    "BR": 8,
    "F": 9,
}


@dataclass(frozen=True, slots=True)
class MatchReconciliationSummary:
    """High-level counts from a match reconciliation or curation run."""

    total_curated_matches: int
    aligned_pass1: int
    aligned_pass2: int
    aligned_reversed: int
    tml_only_matches: int
    sackmann_only_matches: int
    sackmann_duplicates_dropped: int
    sackmann_excluded_rows: int
    dc_split_ids_collapsed: int
    indoor_rows_propagated: int
    svgms_score_verified_sackmann: int
    svgms_score_verified_tml: int
    tier1_conflicts: int
    tier2_conflicts: int
    tier1_by_column: Mapping[str, int]
    tier2_by_column: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class MatchReconciliationResult:
    """Curated 50-column matches plus Tier-1/Tier-2 conflict logs and summary."""

    matches: pd.DataFrame
    conflicts_tier1: pd.DataFrame
    conflicts_tier2: pd.DataFrame
    summary: MatchReconciliationSummary


def _clean_str(value: object) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if not text or text.lower() in {"nan", "none", "<na>"}:
        return None
    return text


def _clean_int(value: object, *, min_value: int | None = None, max_value: int | None = None) -> int | None:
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
    if min_value is not None and rounded < min_value:
        return None
    if max_value is not None and rounded > max_value:
        return None
    return int(rounded)


def _clean_pos_float(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return num


def _clean_hand(value: object) -> str | None:
    text = _clean_str(value)
    if text is None:
        return None
    upper = text.upper()
    return upper if upper in _VALID_HANDS else None


def _clean_entry(value: object) -> str | None:
    text = _clean_str(value)
    if text is None:
        return None
    upper = text.upper()
    return ENTRY_CODE_ALIASES.get(upper, upper)


def _clean_indoor(value: object) -> str | None:
    text = _clean_str(value)
    if text is None:
        return None
    upper = text.upper()
    return upper if upper in _VALID_INDOOR else None


def _clean_date_str(value: object) -> str | None:
    text = _clean_str(value)
    if text is None:
        return None
    digits = re.sub(r"\.0$", "", text)
    if not re.fullmatch(r"\d{8}", digits):
        return None
    try:
        date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None
    return digits


def _date_to_ordinal(date_str: str | None) -> int | None:
    if date_str is None:
        return None
    return date(int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])).toordinal()


def _compute_age_from_dob(tourney_date_str: str | None, dob_str: object) -> float | None:
    """Compute exact 1-decimal player age on `tourney_date_str` from a verified YYYYMMDD DOB."""
    if tourney_date_str is None:
        return None
    clean_dob = _clean_date_str(dob_str)
    if clean_dob is None:
        return None
    match_day = date(int(tourney_date_str[:4]), int(tourney_date_str[4:6]), int(tourney_date_str[6:8]))
    birth_day = date(int(clean_dob[:4]), int(clean_dob[4:6]), int(clean_dob[6:8]))
    age_years = (match_day - birth_day).days / 365.25
    return round(age_years, 1) if age_years > 0 else None


def _extract_season(tourney_id: object, tourney_date: object) -> int:
    tid = _clean_str(tourney_id)
    if tid is not None:
        m = re.match(r"^(\d{4})", tid)
        if m:
            return int(m.group(1))
    d = _clean_date_str(tourney_date)
    if d is not None:
        return int(d[:4])
    raise ValueError(f"Could not derive season from tourney_id={tourney_id!r}, tourney_date={tourney_date!r}.")


def normalize_curated_tourney_id(tourney_id: object) -> tuple[str, bool]:
    """Normalize a tourney_id: strip leading zeros and collapse DC per-rubber `-02..-09` splits.

    Returns `(normalized_id, was_dc_split_collapsed)`.
    """
    tid = _clean_str(tourney_id)
    if tid is None:
        raise ValueError("Found missing tourney_id value in match data.")
    tid = _LEADING_ZERO_ID_RE.sub(r"\g<1>\g<2>", tid)
    collapsed = _DC_SPLIT_ID_RE.sub(r"\g<1>01", tid)
    return collapsed, collapsed != tid


def _normalize_tourney_name(name: object) -> str | None:
    cleaned = _clean_str(name)
    if cleaned is None:
        return None
    return TOURNEY_NAME_FIXES.get(cleaned, cleaned)


def _normalize_score_key(score: object) -> str:
    text = _clean_str(score)
    if text is None:
        return ""
    s = text.lower()
    s = s.replace("walkover", "w/o").replace("ret.", "ret").replace("def.", "def")
    s = _ZERO_ZERO_RET_RE.sub(" ret", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _is_strictly_incomplete_untagged_score(
    score: str,
    *,
    best_of: int | None,
    is_fast4: bool,
) -> bool:
    """Return True if an untagged score is unambiguously incomplete (e.g. missing trailing `RET`)."""
    if _INCOMPLETE_SCORE_RE.search(score):
        return False
    tokens = score.split()
    if not tokens:
        return False

    sets_needed = (best_of // 2) + 1 if best_of in (3, 5) else 2
    winner_completed_sets = 0
    for token in tokens:
        mb = _BRACKET_SCORE_TOKEN_RE.match(token)
        if mb:
            b1, b2 = int(mb.group(1)), int(mb.group(2))
            if max(b1, b2) >= 10 and abs(b1 - b2) >= 2:
                if b1 > b2:
                    winner_completed_sets += 1
                continue
            return True

        ms = _SET_SCORE_TOKEN_RE.match(token)
        if not ms:
            return False
        g1, g2 = int(ms.group(1)), int(ms.group(2))
        if is_fast4:
            completed = max(g1, g2) == 4
        else:
            completed = (g1 >= 6 or g2 >= 6) and (abs(g1 - g2) >= 2 or {g1, g2} == {6, 7})
        if not completed:
            return True
        if g1 > g2:
            winner_completed_sets += 1

    return winner_completed_sets < sets_needed


def _reconcile_score(
    s_score: str | None,
    t_score: str | None,
    *,
    best_of: int | None,
    is_fast4: bool,
) -> tuple[str | None, bool]:
    """Resolve Sackmann vs TML score string, returning `(chosen_score, is_unresolved_conflict)`."""
    if s_score is None:
        return t_score, False
    if t_score is None:
        return s_score, False
    if _normalize_score_key(s_score) == _normalize_score_key(t_score):
        return s_score, False

    # 1. Sackmann omitted trailing `RET` on an unambiguously incomplete match score.
    if _TRAILING_RET_RE.search(t_score) and not _INCOMPLETE_SCORE_RE.search(s_score):
        t_base = _TRAILING_RET_RE.sub("", t_score).strip()
        if _normalize_score_key(s_score) == _normalize_score_key(t_base) and _is_strictly_incomplete_untagged_score(
            s_score, best_of=best_of, is_fast4=is_fast4
        ):
            return t_score, False

    # 2. Davis Cup match tiebreak: prefer TML winner-first `[10-X]` over Sackmann inverted `[X-10]` or `[0-1]`/`[1-0]`.
    ms = _TRAILING_SUPER_TB_RE.match(s_score)
    mt = _TRAILING_SUPER_TB_RE.match(t_score)
    if ms and mt and _normalize_score_key(ms.group(1)) == _normalize_score_key(mt.group(1)):
        s1, s2 = int(ms.group(2)), int(ms.group(3))
        t1, t2 = int(mt.group(2)), int(mt.group(3))
        if t1 >= 10 and t1 > t2 and ((s1 == t2 and s2 == t1) or max(s1, s2) <= 1):
            return t_score, False

    return s_score, True


def expected_svgms_from_score(score: object) -> int | None:
    """Compute the exact total service games (`w_SvGms + l_SvGms`) implied by a completed match score.

    Returns `None` for walkovers, retirements, defaults, abandoned matches, or unparseable strings.
    """
    text = _clean_str(score)
    if text is None or _INCOMPLETE_SCORE_RE.search(text):
        return None
    total = 0
    for token in text.split():
        if token.startswith("["):
            continue  # Match tiebreak has 0 service games.
        m = re.match(r"^(\d+)-(\d+)(?:\(\d+\))?$", token)
        if not m:
            return None
        g1, g2 = int(m.group(1)), int(m.group(2))
        if (g1 == 7 and g2 == 6) or (g1 == 6 and g2 == 7):
            total += 12  # Set tiebreak is not a service game.
        else:
            total += g1 + g2
    return total if total > 0 else None


def is_serve_side_valid(
    stats: Mapping[str, int | None],
    prefix: str,
    *,
    is_walkover: bool,
) -> bool:
    """Return True if a player's serve/BP box score satisfies all tennis arithmetic invariants."""
    vals = [stats[f"{prefix}_{s}"] for s in _OTHER_16_STAT_SUFFIXES]
    if all(v is None for v in vals):
        return False

    ace = stats[f"{prefix}_ace"]
    df = stats[f"{prefix}_df"]
    svpt = stats[f"{prefix}_svpt"]
    first_in = stats[f"{prefix}_1stIn"]
    first_won = stats[f"{prefix}_1stWon"]
    second_won = stats[f"{prefix}_2ndWon"]
    bp_saved = stats[f"{prefix}_bpSaved"]
    bp_faced = stats[f"{prefix}_bpFaced"]

    if any(v is not None and v < 0 for v in vals):
        return False
    if not is_walkover and svpt == 0:
        return False
    if first_in is not None and svpt is not None and first_in > svpt:
        return False
    if first_won is not None and first_in is not None and first_won > first_in:
        return False
    if (
        second_won is not None
        and df is not None
        and svpt is not None
        and first_in is not None
        and (second_won + df) > (svpt - first_in)
    ):
        return False
    if ace is not None and first_won is not None and second_won is not None and ace > (first_won + second_won):
        return False
    if bp_saved is not None and bp_faced is not None and bp_saved > bp_faced:
        return False
    return True


def is_age_within_1dec_tolerance(sack_age: float, tml_age: float) -> bool:
    """Check whether Sackmann's 1-decimal age equals `floor_1dec(tml_age)` or `ceil_1dec(tml_age)`."""
    sack_1dec = round(sack_age, 1)
    tml_floor = math.floor(tml_age * 10.0 + 1e-9) / 10.0
    tml_ceil = math.ceil(tml_age * 10.0 - 1e-9) / 10.0
    return abs(sack_1dec - tml_floor) <= 1e-9 or abs(sack_1dec - tml_ceil) <= 1e-9


def _validate_match_columns(df: pd.DataFrame, required: tuple[str, ...], source_name: str) -> None:
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required {source_name} match column(s): {', '.join(missing)}")


def _build_player_bio_lookup(players_df: pd.DataFrame) -> dict[str, dict[str, object]]:
    """Index curated player attributes by canonical `atp_id`."""
    lookup: dict[str, dict[str, object]] = {}
    if players_df.empty:
        return lookup
    cols = ["player_id", "atp_id", "name_first", "name_last", "hand", "ioc", "height"]
    for pid, atp_id, first, last, hand, ioc, height in players_df[cols].itertuples(
        index=False, name=None
    ):
        aid = _clean_str(atp_id)
        if aid is None:
            continue
        full_name = f"{_clean_str(first) or ''} {_clean_str(last) or ''}".strip() or None
        lookup[aid] = {
            "player_id": int(pid),
            "name": full_name,
            "hand": _clean_hand(hand),
            "ioc": normalize_ioc_code(ioc),
            "height": _clean_int(height, min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM),
        }
    return lookup


def _patch_sackmann_matches(
    sackmann_df: pd.DataFrame,
    duplicate_id_map: Mapping[int, int],
) -> tuple[pd.DataFrame, int, int]:
    """Return a patched copy of Sackmann matches ready for 1-to-1 alignment.

    Applies:
      1. Confirmed non-official / abandoned exclusions (`SACKMANN_MATCH_EXCLUSIONS`).
      2. Confirmed player-attribution fixes (`SACKMANN_MATCH_PLAYER_FIXES`).
      3. Confirmed inverted walkover swaps (`SACKMANN_WINNER_LOSER_SWAPS`).
      4. Canonicalizes `winner_id`/`loser_id` via `SACKMANN_DUPLICATE_ID_MAP`.
      5. Drops exact duplicate `(tourney_id, canon_winner_id, canon_loser_id, norm_score)` rows.
    """
    _validate_match_columns(sackmann_df, SACKMANN_MATCH_COLUMNS, "Sackmann")
    if sackmann_df.empty:
        out = sackmann_df.copy()
        out["_season"] = pd.Series(dtype="int64")
        out["_w_pid"] = pd.Series(dtype="int64")
        out["_l_pid"] = pd.Series(dtype="int64")
        out["_norm_score"] = pd.Series(dtype="string")
        out["_date_ord"] = pd.Series(dtype="Int64")
        return out, 0, 0

    df = sackmann_df.copy().reset_index(drop=True)
    seasons = [
        _extract_season(tid, tdate)
        for tid, tdate in zip(df["tourney_id"], df["tourney_date"], strict=True)
    ]
    df["_season"] = seasons

    # 1. Confirmed exclusions (e.g. 2025 ESA vs ROU unfinished ABD dead rubber).
    keep_mask = [True] * len(df)
    excluded_count = 0
    for idx, (season, tname, wname, lname, score) in enumerate(
        zip(
            df["_season"],
            df["tourney_name"],
            df["winner_name"],
            df["loser_name"],
            df["score"],
            strict=True,
        )
    ):
        tname_l = (_clean_str(tname) or "").lower()
        w_comp = normalize_compact_name(wname)
        l_comp = normalize_compact_name(lname)
        score_l = (_clean_str(score) or "").lower()
        for ex_season, ex_tname, ex_w, ex_l, ex_score in SACKMANN_MATCH_EXCLUSIONS:
            if (
                season == ex_season
                and ex_tname in tname_l
                and w_comp == ex_w
                and l_comp == ex_l
                and ex_score in score_l
            ):
                keep_mask[idx] = False
                excluded_count += 1
                break
    if excluded_count:
        df = df.loc[keep_mask].reset_index(drop=True)

    # 2. Confirmed Sackmann player attribution fixes (e.g. 2023 RG Eduardo -> Emilio Nava).
    for fix_season, fix_tname, wrong_pid, correct_pid in SACKMANN_MATCH_PLAYER_FIXES:
        tname_match = (
            (df["_season"] == fix_season)
            & df["tourney_name"].fillna("").astype(str).str.lower().str.contains(fix_tname, regex=False)
        )
        if not tname_match.any():
            continue
        for id_col in ("winner_id", "loser_id"):
            num_ids = pd.to_numeric(df[id_col], errors="coerce")
            hit = tname_match & (num_ids == wrong_pid)
            if hit.any():
                df.loc[hit, id_col] = correct_pid

    # 3. Confirmed inverted winner/loser swaps (e.g. 2024 Paris Olympics Struff/Moutet W/O).
    for swap_season, swap_tname, swap_w, swap_l in SACKMANN_WINNER_LOSER_SWAPS:
        for idx, (season, tname, wname, lname) in enumerate(
            zip(df["_season"], df["tourney_name"], df["winner_name"], df["loser_name"], strict=True)
        ):
            if (
                season == swap_season
                and swap_tname in (_clean_str(tname) or "").lower()
                and normalize_compact_name(wname) == swap_w
                and normalize_compact_name(lname) == swap_l
            ):
                for w_col, l_col in _SACKMANN_SWAP_PAIRS:
                    if df[w_col].dtype != df[l_col].dtype:
                        df[w_col] = df[w_col].astype("object")
                        df[l_col] = df[l_col].astype("object")
                    w_val = df.at[idx, w_col]
                    df.at[idx, w_col] = df.at[idx, l_col]
                    df.at[idx, l_col] = w_val

    # 4. Canonicalize Sackmann player IDs via verified duplicate map.
    w_pids: list[int] = []
    l_pids: list[int] = []
    for wid, lid in zip(df["winner_id"], df["loser_id"], strict=True):
        w_int = _clean_int(wid)
        l_int = _clean_int(lid)
        if w_int is None or l_int is None:
            raise ValueError(f"Found missing/invalid Sackmann winner_id={wid!r} or loser_id={lid!r}.")
        w_pids.append(duplicate_id_map.get(w_int, w_int))
        l_pids.append(duplicate_id_map.get(l_int, l_int))
    df["_w_pid"] = w_pids
    df["_l_pid"] = l_pids
    df["_norm_score"] = [_normalize_score_key(s) for s in df["score"]]
    df["_date_ord"] = [_date_to_ordinal(_clean_date_str(d)) for d in df["tourney_date"]]

    # 5. Drop exact duplicate Sackmann rows (e.g. 2025 ESA vs ROU Ghetu def. Cruz x2).
    # Include `round` so legitimate same-tournament RR + knockout rematches with identical scores are preserved.
    dedup_keys = [
        (_clean_str(tid), _clean_str(rnd), wp, lp, ns)
        for tid, rnd, wp, lp, ns in zip(
            df["tourney_id"], df["round"], df["_w_pid"], df["_l_pid"], df["_norm_score"], strict=True
        )
    ]
    seen_keys: set[tuple[str | None, str | None, int, int, str]] = set()
    dup_keep: list[bool] = []
    dups_dropped = 0
    for key in dedup_keys:
        if key in seen_keys:
            dup_keep.append(False)
            dups_dropped += 1
        else:
            seen_keys.add(key)
            dup_keep.append(True)
    if dups_dropped:
        df = df.loc[dup_keep].reset_index(drop=True)

    return df, dups_dropped, excluded_count


def _patch_tml_matches(
    tml_df: pd.DataFrame,
    player_result: PlayerReconciliationResult,
    player_bio: Mapping[str, Mapping[str, object]],
) -> tuple[pd.DataFrame, int]:
    """Return a normalized copy of TML matches ready for alignment or 2026+ curation."""
    _validate_match_columns(tml_df, CURATED_MATCH_COLUMNS, "TML")
    if tml_df.empty:
        out = tml_df.copy()
        out["_season"] = pd.Series(dtype="int64")
        out["_w_atp_id"] = pd.Series(dtype="string")
        out["_l_atp_id"] = pd.Series(dtype="string")
        out["_w_pid"] = pd.Series(dtype="int64")
        out["_l_pid"] = pd.Series(dtype="int64")
        out["_norm_score"] = pd.Series(dtype="string")
        out["_date_ord"] = pd.Series(dtype="Int64")
        out["_clean_tid"] = pd.Series(dtype="string")
        return out, 0

    df = tml_df.copy().reset_index(drop=True)

    # 1. Normalize tourney_id (collapse DC WG2 per-rubber -02..-09 splits to -01).
    clean_tids: list[str] = []
    dc_collapsed = 0
    for raw_tid in df["tourney_id"]:
        tid, was_collapsed = normalize_curated_tourney_id(raw_tid)
        clean_tids.append(tid)
        if was_collapsed:
            dc_collapsed += 1
    df["_clean_tid"] = clean_tids
    df["_season"] = [
        _extract_season(tid, tdate)
        for tid, tdate in zip(clean_tids, df["tourney_date"], strict=True)
    ]

    # 2. Canonicalize TML ATP IDs via TML_ID_ALIASES.
    w_atp: list[str] = []
    l_atp: list[str] = []
    for wid, lid in zip(df["winner_id"], df["loser_id"], strict=True):
        wa = normalize_tml_id(wid)
        la = normalize_tml_id(lid)
        if wa is None or la is None:
            raise ValueError(f"Found missing TML winner_id={wid!r} or loser_id={lid!r}.")
        w_atp.append(wa)
        l_atp.append(la)

    # 3. Apply confirmed TML match player attribution fixes (e.g. 2022 DC KOR Seong Chan Hong).
    for fix_season, fix_tname, wrong_tml_id, correct_sack_id in TML_MATCH_PLAYER_FIXES:
        replacement_atp = player_result.player_id_to_atp_id.get(correct_sack_id)
        if replacement_atp is None:
            # Fallback if filtered test slice didn't include the replacement player in TML.
            replacement_atp = str(correct_sack_id)
        bio = player_bio.get(replacement_atp, {})
        for idx, (season, tname) in enumerate(zip(df["_season"], df["tourney_name"], strict=True)):
            if season != fix_season or fix_tname not in (_clean_str(tname) or "").lower():
                continue
            if w_atp[idx] == wrong_tml_id:
                w_atp[idx] = replacement_atp
                for bio_key, col_name in (
                    ("name", "winner_name"),
                    ("hand", "winner_hand"),
                    ("height", "winner_ht"),
                    ("ioc", "winner_ioc"),
                ):
                    if bio.get(bio_key) is not None:
                        if df[col_name].dtype != "object":
                            df[col_name] = df[col_name].astype("object")
                        df.at[idx, col_name] = bio[bio_key]
            if l_atp[idx] == wrong_tml_id:
                l_atp[idx] = replacement_atp
                for bio_key, col_name in (
                    ("name", "loser_name"),
                    ("hand", "loser_hand"),
                    ("height", "loser_ht"),
                    ("ioc", "loser_ioc"),
                ):
                    if bio.get(bio_key) is not None:
                        if df[col_name].dtype != "object":
                            df[col_name] = df[col_name].astype("object")
                        df.at[idx, col_name] = bio[bio_key]

    df["_w_atp_id"] = w_atp
    df["_l_atp_id"] = l_atp

    # Map canonical ATP IDs -> canonical integer player_ids for 1-to-1 Sackmann alignment.
    w_pids: list[int] = []
    l_pids: list[int] = []
    for wa, la in zip(w_atp, l_atp, strict=True):
        if wa in player_result.tml_to_player_id:
            w_pids.append(player_result.tml_to_player_id[wa])
        elif wa.isdigit():
            w_pids.append(int(wa))
        else:
            raise ValueError(f"Unmapped TML winner_id={wa!r}; run reconcile_players() on matching TML data.")
        if la in player_result.tml_to_player_id:
            l_pids.append(player_result.tml_to_player_id[la])
        elif la.isdigit():
            l_pids.append(int(la))
        else:
            raise ValueError(f"Unmapped TML loser_id={la!r}; run reconcile_players() on matching TML data.")

    df["_w_pid"] = w_pids
    df["_l_pid"] = l_pids
    df["_norm_score"] = [_normalize_score_key(s) for s in df["score"]]
    df["_date_ord"] = [_date_to_ordinal(_clean_date_str(d)) for d in df["tourney_date"]]
    return df, dc_collapsed


def _align_matches_greedy(
    sack_df: pd.DataFrame,
    tml_df: pd.DataFrame,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]], list[int], list[int]]:
    """Align Sackmann and TML matches 1-to-1 in 3 passes (date gap <= 14 days)."""
    s_yr = sack_df["_season"].tolist()
    t_yr = tml_df["_season"].tolist()
    s_w = sack_df["_w_pid"].tolist()
    s_l = sack_df["_l_pid"].tolist()
    t_w = tml_df["_w_pid"].tolist()
    t_l = tml_df["_l_pid"].tolist()
    s_sc = sack_df["_norm_score"].tolist()
    t_sc = tml_df["_norm_score"].tolist()
    s_ord = sack_df["_date_ord"].tolist()
    t_ord = tml_df["_date_ord"].tolist()

    used_s: set[int] = set()
    used_t: set[int] = set()

    def _pair_buckets(
        s_buckets: Mapping[object, list[int]],
        t_buckets: Mapping[object, list[int]],
    ) -> list[tuple[int, int]]:
        pairs: list[tuple[int, int]] = []
        for key, s_idxs in s_buckets.items():
            t_idxs = t_buckets.get(key)
            if not t_idxs:
                continue
            candidates: list[tuple[int, int, int]] = []
            for si in s_idxs:
                if si in used_s:
                    continue
                so = s_ord[si]
                for ti in t_idxs:
                    if ti in used_t:
                        continue
                    to = t_ord[ti]
                    gap = 0 if (so is None or to is None) else abs(so - to)
                    if gap <= _MAX_ALIGN_DAY_GAP:
                        candidates.append((gap, si, ti))
            candidates.sort()
            for _, si, ti in candidates:
                if si not in used_s and ti not in used_t:
                    used_s.add(si)
                    used_t.add(ti)
                    pairs.append((si, ti))
        return pairs

    # Pass 1: exact (season, w_pid, l_pid, norm_score)
    sb1: dict[tuple[int, int, int, str], list[int]] = defaultdict(list)
    tb1: dict[tuple[int, int, int, str], list[int]] = defaultdict(list)
    for i in range(len(sack_df)):
        sb1[(s_yr[i], s_w[i], s_l[i], s_sc[i])].append(i)
    for j in range(len(tml_df)):
        tb1[(t_yr[j], t_w[j], t_l[j], t_sc[j])].append(j)
    pass1 = _pair_buckets(sb1, tb1)

    # Pass 2: same (season, w_pid, l_pid), different score string
    sb2: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    tb2: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for i in range(len(sack_df)):
        if i not in used_s:
            sb2[(s_yr[i], s_w[i], s_l[i])].append(i)
    for j in range(len(tml_df)):
        if j not in used_t:
            tb2[(t_yr[j], t_w[j], t_l[j])].append(j)
    pass2 = _pair_buckets(sb2, tb2)

    # Pass 3: reversed winner/loser safety net
    sb3: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    tb3: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for i in range(len(sack_df)):
        if i not in used_s:
            sb3[(s_yr[i], s_w[i], s_l[i])].append(i)
    for j in range(len(tml_df)):
        if j not in used_t:
            tb3[(t_yr[j], t_l[j], t_w[j])].append(j)
    pass3 = _pair_buckets(sb3, tb3)

    only_s = [i for i in range(len(sack_df)) if i not in used_s]
    only_t = [j for j in range(len(tml_df)) if j not in used_t]
    return pass1, pass2, pass3, only_s, only_t


def _extract_stats_dict(row: Mapping[str, object]) -> dict[str, int | None]:
    return {
        f"{p}_{s}": _clean_int(row[f"{p}_{s}"], min_value=0)
        for p in ("w", "l")
        for s in _STAT_SUFFIXES
    }


def _apply_profile_overrides_to_match_row(
    rec: dict[str, object],
    profile_overrides: Mapping[str, Mapping[str, object]],
) -> None:
    """Keep match-level player bio columns consistent with `PLAYER_PROFILE_OVERRIDES`."""
    t_date = rec.get("tourney_date")
    t_date_str = t_date if isinstance(t_date, str) else None
    for prefix in ("winner", "loser"):
        aid = rec[f"{prefix}_id"]
        if not isinstance(aid, str) or aid not in profile_overrides:
            continue
        ov = profile_overrides[aid]
        if "hand" in ov:
            rec[f"{prefix}_hand"] = _clean_hand(ov["hand"])
        if "height" in ov:
            rec[f"{prefix}_ht"] = _clean_int(
                ov["height"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM
            )
        if "ioc" in ov:
            rec[f"{prefix}_ioc"] = normalize_ioc_code(ov["ioc"])
        if "dob" in ov:
            verified_age = _compute_age_from_dob(t_date_str, ov["dob"])
            if verified_age is not None:
                rec[f"{prefix}_age"] = verified_age


def _reconcile_aligned_pair(
    s: Mapping[str, object],
    t: Mapping[str, object],
    *,
    is_reversed: bool,
    surface_overrides: Mapping[str, str],
    tourney_date_overrides: Mapping[str, str],
    minutes_prefer_sackmann: frozenset[str],
    age_prefer_tml_tourneys: frozenset[str],
    age_prefer_tml_players: frozenset[str],
    match_field_overrides: Mapping[tuple[str, str, str], Mapping[str, object]],
    profile_overrides: Mapping[str, Mapping[str, object]],
    conflicts_t1: list[dict[str, object]],
    conflicts_t2: list[dict[str, object]],
) -> tuple[dict[str, object], str | None]:
    """Reconcile one aligned `(Sackmann, TML)` match pair across all 50 columns.

    Returns `(curated_row_dict, svgms_winner_tag)` where `svgms_winner_tag` is
    `'sackmann'`, `'tml'`, or `None` when score-proven.
    """
    tid = str(t["_clean_tid"])
    season = int(t["_season"])
    t_name = _normalize_tourney_name(t["tourney_name"]) or _normalize_tourney_name(s["tourney_name"])
    t_level = _clean_str(t["tourney_level"]) or _clean_str(s["tourney_level"])
    w_id = str(t["_w_atp_id"])
    l_id = str(t["_l_atp_id"])
    w_name = _clean_str(t["winner_name"]) or _clean_str(s["winner_name"])
    l_name = _clean_str(t["loser_name"]) or _clean_str(s["loser_name"])

    match_key = (tid, w_id, l_id)
    field_ov = match_field_overrides.get(match_key, {})

    # Pre-compute dates for conflict context.
    s_date = _clean_date_str(s["tourney_date"])
    t_date = _clean_date_str(t["tourney_date"])
    if tid in tourney_date_overrides:
        tourney_date: str | None = tourney_date_overrides[tid]
    else:
        tourney_date = s_date if s_date is not None else t_date

    def _log(tier: str, col: str, s_val: object, t_val: object, cur_val: object, detail: str) -> None:
        if col in field_ov:
            return
        entry = {
            "tier": tier,
            "season": season,
            "tourney_id": tid,
            "tourney_name": t_name,
            "tourney_level": t_level,
            "tourney_date": tourney_date,
            "winner_id": w_id,
            "winner_name": w_name,
            "loser_id": l_id,
            "loser_name": l_name,
            "column": col,
            "sackmann_value": None if s_val is None else str(s_val),
            "tml_value": None if t_val is None else str(t_val),
            "current_curated_value": None if cur_val is None else str(cur_val),
            "detail": detail,
        }
        if tier == "tier1":
            conflicts_t1.append(entry)
        else:
            conflicts_t2.append(entry)

    if is_reversed:
        _log(
            "tier1",
            "winner_reversal",
            f"{_clean_str(s['winner_name'])} def. {_clean_str(s['loser_name'])}",
            f"{w_name} def. {l_name}",
            f"{w_name} def. {l_name}",
            "unexpected winner/loser reversal between Sackmann and TML",
        )

    # Surface: Sackmann primary, TML backfill, explicit override, log all real diffs (Tier 1).
    s_surf = _clean_str(s["surface"])
    t_surf = _clean_str(t["surface"])
    if tid in surface_overrides:
        surface: str | None = surface_overrides[tid]
    else:
        surface = s_surf if s_surf is not None else t_surf
        if s_surf is not None and t_surf is not None and s_surf != t_surf:
            _log("tier1", "surface", s_surf, t_surf, surface, "surface disagreement")

    # Draw size: TML primary (actual player count), Sackmann backfill.
    t_draw = _clean_int(t["draw_size"], min_value=1)
    s_draw = _clean_int(s["draw_size"], min_value=1)
    draw_size = t_draw if t_draw is not None else s_draw

    # Indoor: TML exclusive.
    indoor = _clean_indoor(t["indoor"])

    # Tourney date: Sackmann primary, TML backfill; explicit override suppresses conflict.
    if tid not in tourney_date_overrides and s_date is not None and t_date is not None and s_date != t_date:
        s_ord = _date_to_ordinal(s_date)
        t_ord = _date_to_ordinal(t_date)
        gap_days = abs(s_ord - t_ord) if (s_ord is not None and t_ord is not None) else 0
        tier = "tier1" if gap_days >= 4 else "tier2"
        _log(tier, "tourney_date", s_date, t_date, tourney_date, f"date differs by {gap_days} day(s)")

    # Match num: TML primary, Sackmann backfill.
    t_mnum = _clean_int(t["match_num"], min_value=1)
    s_mnum = _clean_int(s["match_num"], min_value=1)
    match_num = t_mnum if t_mnum is not None else s_mnum

    # Best_of: TML primary (fixes GS/NextGen/DC best_of bugs), Sackmann backfill; log real diffs (Tier 1).
    t_bo = _clean_int(t["best_of"], min_value=1)
    s_bo = _clean_int(s["best_of"], min_value=1)
    best_of = t_bo if t_bo is not None else s_bo
    if s_bo is not None and t_bo is not None and s_bo != t_bo:
        _log("tier1", "best_of", s_bo, t_bo, best_of, "best_of disagreement")

    # Score: Sackmann primary, TML backfill; normalize cosmetic 0-0 RET, missing RET, and DC super-TB.
    s_score = _clean_str(s["score"])
    t_score = _clean_str(t["score"])
    is_fast4 = tid.endswith("-7696")
    score, has_score_conflict = _reconcile_score(s_score, t_score, best_of=best_of, is_fast4=is_fast4)
    if has_score_conflict:
        _log("tier1", "score", s_score, t_score, score, "non-cosmetic score disagreement")

    # Round: Sackmann primary, TML backfill (fill DC missing as 'RR'); log real diffs (Tier 1).
    s_round = _clean_str(s["round"])
    t_round = _clean_str(t["round"])
    round_val = s_round if s_round is not None else t_round
    if round_val is None and t_level == "D":
        round_val = "RR"
    if s_round is not None and t_round is not None and s_round != t_round:
        _log("tier1", "round", s_round, t_round, round_val, "round disagreement")

    # Minutes: TML primary (>0), Sackmann (>0) backfill (or Sackmann preferred for flagged placeholder events).
    t_min = _clean_int(t["minutes"], min_value=1)
    s_min = _clean_int(s["minutes"], min_value=1)
    if tid in minutes_prefer_sackmann:
        minutes = s_min if s_min is not None else t_min
    else:
        minutes = t_min if t_min is not None else s_min
        if s_min is not None and t_min is not None and s_min != t_min:
            diff_m = abs(s_min - t_min)
            tier = "tier1" if diff_m >= 30 else "tier2"
            _log(tier, "minutes", s_min, t_min, minutes, f"minutes differ by {diff_m}")

    # Player-side columns (when `is_reversed` is True, don't mix Sackmann's swapped side metadata).
    rec: dict[str, object] = {
        "tourney_id": tid,
        "tourney_name": t_name,
        "surface": surface,
        "draw_size": draw_size,
        "tourney_level": t_level,
        "indoor": indoor,
        "tourney_date": tourney_date,
        "match_num": match_num,
        "winner_id": w_id,
        "winner_name": w_name,
        "loser_id": l_id,
        "loser_name": l_name,
        "score": score,
        "best_of": best_of,
        "round": round_val,
        "minutes": minutes,
    }

    for prefix in ("winner", "loser"):
        s_pfx = ("loser" if prefix == "winner" else "winner") if is_reversed else prefix
        atp_id = w_id if prefix == "winner" else l_id
        p_ov = profile_overrides.get(atp_id, {})

        # Seed: Sackmann primary, TML backfill; log real diffs (Tier 1).
        s_seed = _clean_int(s[f"{s_pfx}_seed"], min_value=1)
        t_seed = _clean_int(t[f"{prefix}_seed"], min_value=1)
        seed = s_seed if s_seed is not None else t_seed
        if s_seed is not None and t_seed is not None and s_seed != t_seed:
            _log("tier1", f"{prefix}_seed", s_seed, t_seed, seed, "seed disagreement")
        rec[f"{prefix}_seed"] = seed

        # Entry: Sackmann primary (uppercased), TML backfill; log real diffs (Tier 1).
        s_entry = _clean_entry(s[f"{s_pfx}_entry"])
        t_entry = _clean_entry(t[f"{prefix}_entry"])
        entry_val = s_entry if s_entry is not None else t_entry
        if s_entry is not None and t_entry is not None and s_entry != t_entry:
            _log("tier1", f"{prefix}_entry", s_entry, t_entry, entry_val, "entry disagreement")
        rec[f"{prefix}_entry"] = entry_val

        # Hand: Sackmann primary ('U' -> NULL), TML backfill; log real diffs (Tier 1) unless overridden.
        s_hand = _clean_hand(s[f"{s_pfx}_hand"])
        t_hand = _clean_hand(t[f"{prefix}_hand"])
        hand = s_hand if s_hand is not None else t_hand
        if (
            "hand" not in p_ov
            and s_hand is not None
            and t_hand is not None
            and s_hand != t_hand
        ):
            _log("tier1", f"{prefix}_hand", s_hand, t_hand, hand, "hand disagreement")
        rec[f"{prefix}_hand"] = hand

        # Height: TML primary (clean int 140-230), Sackmann backfill (conflicts deduplicated in player_conflicts).
        t_ht = _clean_int(t[f"{prefix}_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM)
        s_ht = _clean_int(s[f"{s_pfx}_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM)
        rec[f"{prefix}_ht"] = t_ht if t_ht is not None else s_ht

        # IOC: TML primary (modern IOC alias), Sackmann backfill (switches tracked in player_conflicts).
        t_ioc = normalize_ioc_code(t[f"{prefix}_ioc"])
        s_ioc = normalize_ioc_code(s[f"{s_pfx}_ioc"])
        rec[f"{prefix}_ioc"] = t_ioc if t_ioc is not None else s_ioc

        # Age: verified DOB override -> TML-preferred tournament/player -> Sackmann 1-decimal primary.
        s_age = _clean_pos_float(s[f"{s_pfx}_age"])
        t_age = _clean_pos_float(t[f"{prefix}_age"])
        verified_dob_age = _compute_age_from_dob(tourney_date, p_ov["dob"]) if "dob" in p_ov else None
        if verified_dob_age is not None:
            age_val: float | None = verified_dob_age
        elif tid in age_prefer_tml_tourneys or atp_id in age_prefer_tml_players:
            if t_age is not None:
                age_val = round(t_age, 1)
            elif s_age is not None:
                age_val = round(s_age, 1)
            else:
                age_val = None
        else:
            if s_age is not None:
                age_val = round(s_age, 1)
            elif t_age is not None:
                age_val = round(t_age, 1)
            else:
                age_val = None
            if s_age is not None and t_age is not None and not is_age_within_1dec_tolerance(s_age, t_age):
                diff_age = abs(round(s_age, 1) - t_age)
                tier = "tier1" if diff_age >= 0.5 else "tier2"
                _log(
                    tier,
                    f"{prefix}_age",
                    round(s_age, 1),
                    round(t_age, 3),
                    age_val,
                    f"outside [floor_1dec, ceil_1dec] tolerance (diff {diff_age:.2f} yrs)",
                )
        rec[f"{prefix}_age"] = age_val

        # Rank & rank_points: TML primary when equal, cross-backfill; log real diffs (Tier 2).
        t_rank = _clean_int(t[f"{prefix}_rank"], min_value=1)
        s_rank = _clean_int(s[f"{s_pfx}_rank"], min_value=1)
        rank_val = t_rank if t_rank is not None else s_rank
        if s_rank is not None and t_rank is not None and s_rank != t_rank:
            _log(
                "tier2",
                f"{prefix}_rank",
                s_rank,
                t_rank,
                rank_val,
                f"rank differs by {abs(s_rank - t_rank)}",
            )
        rec[f"{prefix}_rank"] = rank_val

        t_pts = _clean_int(t[f"{prefix}_rank_points"], min_value=0)
        s_pts = _clean_int(s[f"{s_pfx}_rank_points"], min_value=0)
        pts_val = t_pts if t_pts is not None else s_pts
        if s_pts is not None and t_pts is not None and s_pts != t_pts:
            _log(
                "tier2",
                f"{prefix}_rank_points",
                s_pts,
                t_pts,
                pts_val,
                f"rank_points differ by {abs(s_pts - t_pts)}",
            )
        rec[f"{prefix}_rank_points"] = pts_val

    # Serve & break-point stats (18 columns).
    is_wo = bool(score is not None and _WO_RE.search(score))
    s_stats_raw = _extract_stats_dict(s)
    if is_reversed:
        s_stats = {
            f"{('l' if p == 'w' else 'w')}_{suf}": s_stats_raw[f"{p}_{suf}"]
            for p in ("w", "l")
            for suf in _STAT_SUFFIXES
        }
    else:
        s_stats = s_stats_raw
    t_stats = _extract_stats_dict(t)

    # 16 serve/BP stats (excluding SvGms): TML primary + math-guarded Sackmann backfill.
    for side in ("w", "l"):
        t_valid = is_serve_side_valid(t_stats, side, is_walkover=is_wo)
        s_valid = is_serve_side_valid(s_stats, side, is_walkover=is_wo)
        for suf in _OTHER_16_STAT_SUFFIXES:
            col = f"{side}_{suf}"
            tv, sv = t_stats[col], s_stats[col]
            if t_valid:
                chosen = tv if tv is not None else (sv if s_valid else None)
                if s_valid and tv is not None and sv is not None and tv != sv:
                    _log("tier2", col, sv, tv, chosen, f"serve stat diff ({sv} vs {tv})")
            elif s_valid:
                chosen = sv
            else:
                # Neither side passed strict math (or both empty): preserve NULL for walkovers/empty.
                chosen = None
            rec[col] = chosen

    # w_SvGms & l_SvGms: score ground-truth proof first, then Sackmann primary + TML (>0) backfill.
    s_w_sg, s_l_sg = s_stats["w_SvGms"], s_stats["l_SvGms"]
    t_w_sg, t_l_sg = t_stats["w_SvGms"], t_stats["l_SvGms"]

    # Treat 0 as missing when player clearly served points in a non-walkover match.
    if not is_wo:
        if s_w_sg == 0 and (s_stats["w_svpt"] or 0) > 0:
            s_w_sg = None
        if s_l_sg == 0 and (s_stats["l_svpt"] or 0) > 0:
            s_l_sg = None
        if t_w_sg == 0 and (t_stats["w_svpt"] or 0) > 0:
            t_w_sg = None
        if t_l_sg == 0 and (t_stats["l_svpt"] or 0) > 0:
            t_l_sg = None

    exp_sg = expected_svgms_from_score(score)
    s_pair_ok = s_w_sg is not None and s_l_sg is not None
    t_pair_ok = t_w_sg is not None and t_l_sg is not None
    s_matches_score = bool(exp_sg is not None and s_pair_ok and (s_w_sg + s_l_sg) == exp_sg)  # type: ignore[operator]
    t_matches_score = bool(exp_sg is not None and t_pair_ok and (t_w_sg + t_l_sg) == exp_sg)  # type: ignore[operator]

    svgms_tag: str | None = None
    if s_matches_score and not t_matches_score:
        w_sg, l_sg = s_w_sg, s_l_sg
        t_raw_present = t_stats["w_SvGms"] is not None or t_stats["l_SvGms"] is not None
        if t_raw_present and (s_w_sg != t_stats["w_SvGms"] or s_l_sg != t_stats["l_SvGms"]):
            svgms_tag = "sackmann"
    elif t_matches_score and not s_matches_score:
        w_sg, l_sg = t_w_sg, t_l_sg
        s_raw_present = s_stats["w_SvGms"] is not None or s_stats["l_SvGms"] is not None
        if s_raw_present and (t_w_sg != s_stats["w_SvGms"] or t_l_sg != s_stats["l_SvGms"]):
            svgms_tag = "tml"
    else:
        w_sg = s_w_sg if s_w_sg is not None else t_w_sg
        l_sg = s_l_sg if s_l_sg is not None else t_l_sg
        if s_w_sg is not None and t_w_sg is not None and s_w_sg != t_w_sg:
            _log("tier2", "w_SvGms", s_w_sg, t_w_sg, w_sg, f"SvGms diff (expected total={exp_sg})")
        if s_l_sg is not None and t_l_sg is not None and s_l_sg != t_l_sg:
            _log("tier2", "l_SvGms", s_l_sg, t_l_sg, l_sg, f"SvGms diff (expected total={exp_sg})")

    rec["w_SvGms"] = w_sg
    rec["l_SvGms"] = l_sg

    # Apply player profile overrides and verified per-match field overrides.
    _apply_profile_overrides_to_match_row(rec, profile_overrides)
    for col, val in field_ov.items():
        if col not in rec:
            raise ValueError(f"Unknown match override column {col!r} for {match_key}.")
        rec[col] = val

    return rec, svgms_tag


def _curate_tml_only_row(
    t: Mapping[str, object],
    *,
    surface_overrides: Mapping[str, str],
    tourney_date_overrides: Mapping[str, str],
    match_field_overrides: Mapping[tuple[str, str, str], Mapping[str, object]],
    profile_overrides: Mapping[str, Mapping[str, object]],
) -> dict[str, object]:
    """Normalize a single TML-only (2000-2025 extra or 2026+) row into the 50-column curated schema."""
    tid = str(t["_clean_tid"])
    t_level = _clean_str(t["tourney_level"])
    w_id = str(t["_w_atp_id"])
    l_id = str(t["_l_atp_id"])
    score = _clean_str(t["score"])
    is_wo = bool(score is not None and _WO_RE.search(score))

    round_val = _clean_str(t["round"])
    if round_val is None and t_level == "D":
        round_val = "RR"

    surface = surface_overrides.get(tid, _clean_str(t["surface"]))
    tourney_date = tourney_date_overrides.get(tid, _clean_date_str(t["tourney_date"]))
    w_age_raw = _clean_pos_float(t["winner_age"])
    l_age_raw = _clean_pos_float(t["loser_age"])

    rec: dict[str, object] = {
        "tourney_id": tid,
        "tourney_name": _normalize_tourney_name(t["tourney_name"]),
        "surface": surface,
        "draw_size": _clean_int(t["draw_size"], min_value=1),
        "tourney_level": t_level,
        "indoor": _clean_indoor(t["indoor"]),
        "tourney_date": tourney_date,
        "match_num": _clean_int(t["match_num"], min_value=1),
        "winner_id": w_id,
        "winner_seed": _clean_int(t["winner_seed"], min_value=1),
        "winner_entry": _clean_entry(t["winner_entry"]),
        "winner_name": _clean_str(t["winner_name"]),
        "winner_hand": _clean_hand(t["winner_hand"]),
        "winner_ht": _clean_int(t["winner_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM),
        "winner_ioc": normalize_ioc_code(t["winner_ioc"]),
        "winner_age": round(w_age_raw, 1) if w_age_raw is not None else None,
        "loser_id": l_id,
        "loser_seed": _clean_int(t["loser_seed"], min_value=1),
        "loser_entry": _clean_entry(t["loser_entry"]),
        "loser_name": _clean_str(t["loser_name"]),
        "loser_hand": _clean_hand(t["loser_hand"]),
        "loser_ht": _clean_int(t["loser_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM),
        "loser_ioc": normalize_ioc_code(t["loser_ioc"]),
        "loser_age": round(l_age_raw, 1) if l_age_raw is not None else None,
        "score": score,
        "best_of": _clean_int(t["best_of"], min_value=1),
        "round": round_val,
        "minutes": _clean_int(t["minutes"], min_value=1),
        "winner_rank": _clean_int(t["winner_rank"], min_value=1),
        "winner_rank_points": _clean_int(t["winner_rank_points"], min_value=0),
        "loser_rank": _clean_int(t["loser_rank"], min_value=1),
        "loser_rank_points": _clean_int(t["loser_rank_points"], min_value=0),
    }

    t_stats = _extract_stats_dict(t)
    for side in ("w", "l"):
        side_valid = is_serve_side_valid(t_stats, side, is_walkover=is_wo)
        for suf in _OTHER_16_STAT_SUFFIXES:
            col = f"{side}_{suf}"
            rec[col] = t_stats[col] if side_valid else None
        sg = t_stats[f"{side}_SvGms"]
        if not is_wo and sg == 0 and (t_stats[f"{side}_svpt"] or 0) > 0:
            sg = None
        rec[f"{side}_SvGms"] = sg

    _apply_profile_overrides_to_match_row(rec, profile_overrides)
    match_key = (tid, w_id, l_id)
    for col, val in match_field_overrides.get(match_key, {}).items():
        if col not in rec:
            raise ValueError(f"Unknown match override column {col!r} for {match_key}.")
        rec[col] = val

    return rec


def _curate_sackmann_only_row(
    s: Mapping[str, object],
    *,
    player_id_to_atp_id: Mapping[int, str],
    surface_overrides: Mapping[str, str],
    tourney_date_overrides: Mapping[str, str],
    match_field_overrides: Mapping[tuple[str, str, str], Mapping[str, object]],
    profile_overrides: Mapping[str, Mapping[str, object]],
) -> dict[str, object]:
    """Normalize a genuine Sackmann-only match (e.g. 2005 DC GHA vs GEO) into the 50-column schema."""
    tid, _ = normalize_curated_tourney_id(s["tourney_id"])
    t_level = _clean_str(s["tourney_level"])
    w_pid = int(s["_w_pid"])
    l_pid = int(s["_l_pid"])
    w_id = player_id_to_atp_id.get(w_pid, str(w_pid))
    l_id = player_id_to_atp_id.get(l_pid, str(l_pid))
    score = _clean_str(s["score"])
    is_wo = bool(score is not None and _WO_RE.search(score))

    round_val = _clean_str(s["round"])
    if round_val is None and t_level == "D":
        round_val = "RR"

    surface = surface_overrides.get(tid, _clean_str(s["surface"]))
    tourney_date = tourney_date_overrides.get(tid, _clean_date_str(s["tourney_date"]))
    w_age_raw = _clean_pos_float(s["winner_age"])
    l_age_raw = _clean_pos_float(s["loser_age"])

    rec: dict[str, object] = {
        "tourney_id": tid,
        "tourney_name": _normalize_tourney_name(s["tourney_name"]),
        "surface": surface,
        "draw_size": _clean_int(s["draw_size"], min_value=1),
        "tourney_level": t_level,
        "indoor": None,
        "tourney_date": tourney_date,
        "match_num": _clean_int(s["match_num"], min_value=1),
        "winner_id": w_id,
        "winner_seed": _clean_int(s["winner_seed"], min_value=1),
        "winner_entry": _clean_entry(s["winner_entry"]),
        "winner_name": _clean_str(s["winner_name"]),
        "winner_hand": _clean_hand(s["winner_hand"]),
        "winner_ht": _clean_int(s["winner_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM),
        "winner_ioc": normalize_ioc_code(s["winner_ioc"]),
        "winner_age": round(w_age_raw, 1) if w_age_raw is not None else None,
        "loser_id": l_id,
        "loser_seed": _clean_int(s["loser_seed"], min_value=1),
        "loser_entry": _clean_entry(s["loser_entry"]),
        "loser_name": _clean_str(s["loser_name"]),
        "loser_hand": _clean_hand(s["loser_hand"]),
        "loser_ht": _clean_int(s["loser_ht"], min_value=MIN_VALID_HEIGHT_CM, max_value=MAX_VALID_HEIGHT_CM),
        "loser_ioc": normalize_ioc_code(s["loser_ioc"]),
        "loser_age": round(l_age_raw, 1) if l_age_raw is not None else None,
        "score": score,
        "best_of": _clean_int(s["best_of"], min_value=1),
        "round": round_val,
        "minutes": _clean_int(s["minutes"], min_value=1),
        "winner_rank": _clean_int(s["winner_rank"], min_value=1),
        "winner_rank_points": _clean_int(s["winner_rank_points"], min_value=0),
        "loser_rank": _clean_int(s["loser_rank"], min_value=1),
        "loser_rank_points": _clean_int(s["loser_rank_points"], min_value=0),
    }

    s_stats = _extract_stats_dict(s)
    for side in ("w", "l"):
        side_valid = is_serve_side_valid(s_stats, side, is_walkover=is_wo)
        for suf in _OTHER_16_STAT_SUFFIXES:
            col = f"{side}_{suf}"
            rec[col] = s_stats[col] if side_valid else None
        sg = s_stats[f"{side}_SvGms"]
        if not is_wo and sg == 0 and (s_stats[f"{side}_svpt"] or 0) > 0:
            sg = None
        rec[f"{side}_SvGms"] = sg

    _apply_profile_overrides_to_match_row(rec, profile_overrides)
    match_key = (tid, w_id, l_id)
    for col, val in match_field_overrides.get(match_key, {}).items():
        if col not in rec:
            raise ValueError(f"Unknown match override column {col!r} for {match_key}.")
        rec[col] = val

    return rec


def _enforce_tournament_consistency(
    rows: list[dict[str, object]],
    *,
    indoor_overrides: Mapping[str, str],
    surface_overrides: Mapping[str, str],
    tourney_date_overrides: Mapping[str, str],
    conflicts_t1: list[dict[str, object]],
) -> tuple[list[dict[str, object]], int]:
    """Ensure every `tourney_id` has 1 consistent metadata tuple and unique `match_num`s."""
    if not rows:
        return rows, 0

    by_tid: dict[str, list[int]] = defaultdict(list)
    for idx, rec in enumerate(rows):
        by_tid[str(rec["tourney_id"])].append(idx)

    indoor_propagated = 0

    for tid, idxs in by_tid.items():
        # 1. Explicit date override or collapse tourney_date to MIN(tourney_date) per tourney_id.
        if tid in tourney_date_overrides:
            override_date = tourney_date_overrides[tid]
            for i in idxs:
                rows[i]["tourney_date"] = override_date
        else:
            valid_dates = [str(rows[i]["tourney_date"]) for i in idxs if rows[i]["tourney_date"] is not None]
            if valid_dates:
                min_date = min(valid_dates)
                for i in idxs:
                    rows[i]["tourney_date"] = min_date

        # 2. Indoor: explicit override -> intra-tourney single-value propagation -> majority + Tier-1 log.
        if tid in indoor_overrides:
            target_indoor = indoor_overrides[tid]
            for i in idxs:
                if rows[i]["indoor"] is None:
                    indoor_propagated += 1
                rows[i]["indoor"] = target_indoor
        else:
            non_null_indoor = [str(rows[i]["indoor"]) for i in idxs if rows[i]["indoor"] is not None]
            unique_indoor = set(non_null_indoor)
            if len(unique_indoor) == 1:
                only_val = next(iter(unique_indoor))
                for i in idxs:
                    if rows[i]["indoor"] is None:
                        rows[i]["indoor"] = only_val
                        indoor_propagated += 1
            elif len(unique_indoor) > 1:
                counts = Counter(non_null_indoor)
                majority = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                sample = rows[idxs[0]]
                conflicts_t1.append(
                    {
                        "tier": "tier1",
                        "season": _extract_season(tid, sample["tourney_date"]),
                        "tourney_id": tid,
                        "tourney_name": sample["tourney_name"],
                        "tourney_level": sample["tourney_level"],
                        "tourney_date": sample["tourney_date"],
                        "winner_id": None,
                        "winner_name": None,
                        "loser_id": None,
                        "loser_name": None,
                        "column": "indoor",
                        "sackmann_value": None,
                        "tml_value": str(dict(sorted(counts.items()))),
                        "current_curated_value": majority,
                        "detail": f"mixed indoor values within tourney_id ({dict(sorted(counts.items()))})",
                    }
                )
                for i in idxs:
                    rows[i]["indoor"] = majority

        # 3. Surface, tourney_name, tourney_level, draw_size: ensure single consistent value per tourney_id.
        if tid in surface_overrides:
            for i in idxs:
                rows[i]["surface"] = surface_overrides[tid]
        for attr in ("surface", "tourney_name", "tourney_level", "draw_size"):
            non_null_vals = [rows[i][attr] for i in idxs if rows[i][attr] is not None]
            if not non_null_vals:
                continue
            counts_attr = Counter(non_null_vals)
            chosen_attr = sorted(counts_attr.items(), key=lambda kv: (-kv[1], str(kv[0])))[0][0]
            for i in idxs:
                rows[i][attr] = chosen_attr

        # 4. Guarantee unique positive match_num within each tourney_id.
        mnums = [rows[i]["match_num"] for i in idxs]
        has_missing_or_dup = any(m is None for m in mnums) or len(set(mnums)) != len(mnums)
        if has_missing_or_dup:
            ordered = sorted(
                idxs,
                key=lambda i: (
                    _ROUND_ORDER.get(str(rows[i]["round"] or ""), 99),
                    rows[i]["match_num"] if isinstance(rows[i]["match_num"], int) else 999_999,
                    str(rows[i]["winner_id"] or ""),
                    str(rows[i]["loser_id"] or ""),
                ),
            )
            for new_num, i in enumerate(ordered, start=1):
                rows[i]["match_num"] = new_num

    return rows, indoor_propagated


def _finalize_curated_dataframe(rows: list[dict[str, object]]) -> pd.DataFrame:
    """Convert curated row dicts to a strictly typed, deterministically sorted DataFrame."""
    if not rows:
        return pd.DataFrame(columns=CURATED_MATCH_COLUMNS)

    df = pd.DataFrame(rows, columns=CURATED_MATCH_COLUMNS)
    for col in _INT_CURATED_COLUMNS:
        df[col] = pd.array(df[col].tolist(), dtype="Int64")
    for col in _FLOAT_CURATED_COLUMNS:
        df[col] = pd.array(df[col].tolist(), dtype="Float64")
    for col in _TEXT_CURATED_COLUMNS:
        df[col] = pd.array(df[col].tolist(), dtype="string")

    same_player = (df["winner_id"] == df["loser_id"]).fillna(False)
    if same_player.any():
        bad = df.loc[same_player, ["tourney_id", "match_num", "winner_id", "loser_id"]].head(5)
        raise ValueError(
            f"Curated match data has winner_id == loser_id on {int(same_player.sum())} row(s): "
            f"{bad.to_dict('records')}"
        )

    dup_uid = df.duplicated(subset=["tourney_id", "match_num"])
    if dup_uid.any():
        bad = df.loc[dup_uid, ["tourney_id", "match_num"]].head(5)
        raise ValueError(
            f"Curated match data has duplicate (tourney_id, match_num) on {int(dup_uid.sum())} row(s): "
            f"{bad.to_dict('records')}"
        )

    return df.sort_values(
        ["tourney_date", "tourney_id", "match_num"],
        kind="mergesort",
        na_position="last",
    ).reset_index(drop=True)


def _finalize_conflicts_dataframe(rows: list[dict[str, object]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=MATCH_CONFLICT_COLUMNS)
    df = pd.DataFrame(rows, columns=MATCH_CONFLICT_COLUMNS)
    return df.sort_values(
        ["column", "season", "tourney_id", "winner_id"],
        kind="mergesort",
        na_position="last",
    ).reset_index(drop=True)


def reconcile_matches_2000_2025(
    sackmann_df: pd.DataFrame,
    tml_df: pd.DataFrame,
    player_result: PlayerReconciliationResult,
    *,
    duplicate_id_map: Mapping[int, int] | None = None,
    indoor_overrides: Mapping[str, str] | None = None,
    surface_overrides: Mapping[str, str] | None = None,
    tourney_date_overrides: Mapping[str, str] | None = None,
    minutes_prefer_sackmann: frozenset[str] | None = None,
    age_prefer_tml_tourneys: frozenset[str] | None = None,
    age_prefer_tml_players: frozenset[str] | None = None,
    match_field_overrides: Mapping[tuple[str, str, str], Mapping[str, object]] | None = None,
    profile_overrides: Mapping[str, Mapping[str, object]] | None = None,
) -> MatchReconciliationResult:
    """Reconcile overlapping 2000-2025 Sackmann and TML matches into the 50-column curated schema."""
    eff_dup_map = (
        dict(SACKMANN_DUPLICATE_ID_MAP) if duplicate_id_map is None else dict(duplicate_id_map)
    )
    eff_indoor_ov = (
        dict(INDOOR_TOURNEY_OVERRIDES) if indoor_overrides is None else dict(indoor_overrides)
    )
    eff_surface_ov = (
        dict(SURFACE_TOURNEY_OVERRIDES) if surface_overrides is None else dict(surface_overrides)
    )
    eff_date_ov = (
        dict(TOURNEY_DATE_OVERRIDES) if tourney_date_overrides is None else dict(tourney_date_overrides)
    )
    eff_min_sack = (
        MINUTES_PREFER_SACKMANN_TOURNEYS
        if minutes_prefer_sackmann is None
        else frozenset(minutes_prefer_sackmann)
    )
    eff_age_tml_tourneys = (
        AGE_PREFER_TML_TOURNEYS
        if age_prefer_tml_tourneys is None
        else frozenset(age_prefer_tml_tourneys)
    )
    eff_age_tml_players = (
        AGE_PREFER_TML_PLAYERS
        if age_prefer_tml_players is None
        else frozenset(age_prefer_tml_players)
    )
    eff_match_ov = (
        dict(MATCH_FIELD_OVERRIDES) if match_field_overrides is None else dict(match_field_overrides)
    )
    eff_profile_ov = (
        dict(PLAYER_PROFILE_OVERRIDES) if profile_overrides is None else dict(profile_overrides)
    )

    player_bio = _build_player_bio_lookup(player_result.players)
    s_patched, dups_dropped, excluded_rows = _patch_sackmann_matches(sackmann_df, eff_dup_map)
    t_patched, dc_collapsed = _patch_tml_matches(tml_df, player_result, player_bio)

    pass1, pass2, pass3, only_s, only_t = _align_matches_greedy(s_patched, t_patched)

    s_records = s_patched.to_dict("records")
    t_records = t_patched.to_dict("records")

    curated_rows: list[dict[str, object]] = []
    conflicts_t1: list[dict[str, object]] = []
    conflicts_t2: list[dict[str, object]] = []
    svgms_sack = 0
    svgms_tml = 0

    for si, ti in pass1 + pass2:
        row, sv_tag = _reconcile_aligned_pair(
            s_records[si],
            t_records[ti],
            is_reversed=False,
            surface_overrides=eff_surface_ov,
            tourney_date_overrides=eff_date_ov,
            minutes_prefer_sackmann=eff_min_sack,
            age_prefer_tml_tourneys=eff_age_tml_tourneys,
            age_prefer_tml_players=eff_age_tml_players,
            match_field_overrides=eff_match_ov,
            profile_overrides=eff_profile_ov,
            conflicts_t1=conflicts_t1,
            conflicts_t2=conflicts_t2,
        )
        curated_rows.append(row)
        if sv_tag == "sackmann":
            svgms_sack += 1
        elif sv_tag == "tml":
            svgms_tml += 1

    for si, ti in pass3:
        row, sv_tag = _reconcile_aligned_pair(
            s_records[si],
            t_records[ti],
            is_reversed=True,
            surface_overrides=eff_surface_ov,
            tourney_date_overrides=eff_date_ov,
            minutes_prefer_sackmann=eff_min_sack,
            age_prefer_tml_tourneys=eff_age_tml_tourneys,
            age_prefer_tml_players=eff_age_tml_players,
            match_field_overrides=eff_match_ov,
            profile_overrides=eff_profile_ov,
            conflicts_t1=conflicts_t1,
            conflicts_t2=conflicts_t2,
        )
        curated_rows.append(row)
        if sv_tag == "sackmann":
            svgms_sack += 1
        elif sv_tag == "tml":
            svgms_tml += 1

    for ti in only_t:
        curated_rows.append(
            _curate_tml_only_row(
                t_records[ti],
                surface_overrides=eff_surface_ov,
                tourney_date_overrides=eff_date_ov,
                match_field_overrides=eff_match_ov,
                profile_overrides=eff_profile_ov,
            )
        )

    for si in only_s:
        curated_rows.append(
            _curate_sackmann_only_row(
                s_records[si],
                player_id_to_atp_id=player_result.player_id_to_atp_id,
                surface_overrides=eff_surface_ov,
                tourney_date_overrides=eff_date_ov,
                match_field_overrides=eff_match_ov,
                profile_overrides=eff_profile_ov,
            )
        )

    curated_rows, indoor_propagated = _enforce_tournament_consistency(
        curated_rows,
        indoor_overrides=eff_indoor_ov,
        surface_overrides=eff_surface_ov,
        tourney_date_overrides=eff_date_ov,
        conflicts_t1=conflicts_t1,
    )

    curated_df = _finalize_curated_dataframe(curated_rows)
    t1_df = _finalize_conflicts_dataframe(conflicts_t1)
    t2_df = _finalize_conflicts_dataframe(conflicts_t2)

    summary = MatchReconciliationSummary(
        total_curated_matches=len(curated_df),
        aligned_pass1=len(pass1),
        aligned_pass2=len(pass2),
        aligned_reversed=len(pass3),
        tml_only_matches=len(only_t),
        sackmann_only_matches=len(only_s),
        sackmann_duplicates_dropped=dups_dropped,
        sackmann_excluded_rows=excluded_rows,
        dc_split_ids_collapsed=dc_collapsed,
        indoor_rows_propagated=indoor_propagated,
        svgms_score_verified_sackmann=svgms_sack,
        svgms_score_verified_tml=svgms_tml,
        tier1_conflicts=len(t1_df),
        tier2_conflicts=len(t2_df),
        tier1_by_column=dict(Counter(t1_df["column"].tolist())) if not t1_df.empty else {},
        tier2_by_column=dict(Counter(t2_df["column"].tolist())) if not t2_df.empty else {},
    )

    return MatchReconciliationResult(
        matches=curated_df,
        conflicts_tier1=t1_df,
        conflicts_tier2=t2_df,
        summary=summary,
    )


def curate_tml_matches_2026_plus(
    tml_df: pd.DataFrame,
    player_result: PlayerReconciliationResult,
    *,
    indoor_overrides: Mapping[str, str] | None = None,
    surface_overrides: Mapping[str, str] | None = None,
    tourney_date_overrides: Mapping[str, str] | None = None,
    match_field_overrides: Mapping[tuple[str, str, str], Mapping[str, object]] | None = None,
    profile_overrides: Mapping[str, Mapping[str, object]] | None = None,
) -> MatchReconciliationResult:
    """Curate live 2026+ TML match data into the exact same 50-column curated schema."""
    eff_indoor_ov = (
        dict(INDOOR_TOURNEY_OVERRIDES) if indoor_overrides is None else dict(indoor_overrides)
    )
    eff_surface_ov = (
        dict(SURFACE_TOURNEY_OVERRIDES) if surface_overrides is None else dict(surface_overrides)
    )
    eff_date_ov = (
        dict(TOURNEY_DATE_OVERRIDES) if tourney_date_overrides is None else dict(tourney_date_overrides)
    )
    eff_match_ov = (
        dict(MATCH_FIELD_OVERRIDES) if match_field_overrides is None else dict(match_field_overrides)
    )
    eff_profile_ov = (
        dict(PLAYER_PROFILE_OVERRIDES) if profile_overrides is None else dict(profile_overrides)
    )

    player_bio = _build_player_bio_lookup(player_result.players)
    t_patched, dc_collapsed = _patch_tml_matches(tml_df, player_result, player_bio)

    curated_rows = [
        _curate_tml_only_row(
            row,
            surface_overrides=eff_surface_ov,
            tourney_date_overrides=eff_date_ov,
            match_field_overrides=eff_match_ov,
            profile_overrides=eff_profile_ov,
        )
        for row in t_patched.to_dict("records")
    ]
    conflicts_t1: list[dict[str, object]] = []
    curated_rows, indoor_propagated = _enforce_tournament_consistency(
        curated_rows,
        indoor_overrides=eff_indoor_ov,
        surface_overrides=eff_surface_ov,
        tourney_date_overrides=eff_date_ov,
        conflicts_t1=conflicts_t1,
    )

    curated_df = _finalize_curated_dataframe(curated_rows)
    t1_df = _finalize_conflicts_dataframe(conflicts_t1)
    t2_df = pd.DataFrame(columns=MATCH_CONFLICT_COLUMNS)

    summary = MatchReconciliationSummary(
        total_curated_matches=len(curated_df),
        aligned_pass1=0,
        aligned_pass2=0,
        aligned_reversed=0,
        tml_only_matches=len(curated_df),
        sackmann_only_matches=0,
        sackmann_duplicates_dropped=0,
        sackmann_excluded_rows=0,
        dc_split_ids_collapsed=dc_collapsed,
        indoor_rows_propagated=indoor_propagated,
        svgms_score_verified_sackmann=0,
        svgms_score_verified_tml=0,
        tier1_conflicts=len(t1_df),
        tier2_conflicts=0,
        tier1_by_column=dict(Counter(t1_df["column"].tolist())) if not t1_df.empty else {},
        tier2_by_column={},
    )

    return MatchReconciliationResult(
        matches=curated_df,
        conflicts_tier1=t1_df,
        conflicts_tier2=t2_df,
        summary=summary,
    )
