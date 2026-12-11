"""Pure DataFrame adapter for TennisMyLife (TML) ATP match CSVs.

Normalizes TML match CSVs (`2026.csv`, etc.) into the Sackmann raw match schema
consumed by `tennis_analytics.cleaning`, and deterministically cross-walks
official 4-character ATP player IDs (`S0AG`, `A0E2`, ...) to Sackmann integer
`player_id`s while synthesizing deterministic high-range IDs for brand-new
debutants not yet present in `atp_players.csv`.

No database I/O or file mutation happens in this module.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from tennis_analytics.cleaning import (
    MIN_VALID_BIRTH_YEAR,
    MAX_VALID_BIRTH_YEAR,
    RAW_TO_SQL_STAT_COLUMNS,
    clean_text_series,
)

logger = logging.getLogger(__name__)

# Deterministic synthetic integer ID range for genuine new debutants absent from
# Sackmann's `atp_players.csv` (whose max ATP ID is ~215,000).
TML_SYNTHETIC_ID_BASE = 900_000_000
TML_SYNTHETIC_ID_SPAN = 100_000_000

# Map TML tour-level sub-codes to Sackmann's canonical `tourney_level` code.
TML_LEVEL_MAP: dict[str, str] = {
    "250": "A",
    "500": "A",
}

# Verified TML ATP ID -> Sackmann integer `player_id` overrides for players
# whose spelling or nickname differs from `atp_players.csv`.
TML_PLAYER_ID_OVERRIDES: dict[str, int] = {
    "S0H2": 207686,  # Aleksandr Shevchenko -> Alexander Shevchenko (KAZ)
    "S0NV": 209406,  # Abdullah Shelbayh -> Abedallah Shelbayh (JOR)
    "K0P9": 213933,  # Kaan Isik Kosaner -> Kaan Isak Kosaner (TUR)
    "H0CD": 207834,  # Alex Hernandez -> Juan Alejandro Hernandez Serrano (MEX)
    "Z0BL": 209403,  # Fares Zakaria -> Faris Zakaryia (EGY)
}

SACKMANN_MATCH_COLUMNS: tuple[str, ...] = (
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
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

RAW_PLAYER_COLUMNS: tuple[str, ...] = (
    "player_id",
    "name_first",
    "name_last",
    "hand",
    "dob",
    "ioc",
    "height",
    "wikidata_id",
)

_DAYS_PER_YEAR = 365.25


@dataclass(frozen=True, slots=True)
class PlayerCrosswalkEntry:
    """Audit record describing how a single TML player ID resolved to Sackmann."""

    tml_id: str
    tml_name: str
    ioc: str | None
    sackmann_id: int
    matched_name: str
    method: str
    was_ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class TmlAdaptationResult:
    """Sackmann-compatible match DataFrame plus synthetic debutants and diagnostics."""

    matches: pd.DataFrame
    synthetic_players: pd.DataFrame
    crosswalk: tuple[PlayerCrosswalkEntry, ...]
    level_remapped_rows: int
    tourney_dates_collapsed: int
    davis_cup_rounds_filled: int


def _ascii_lower(value: object) -> str:
    """Fold Unicode accents to ASCII lowercase text."""
    if value is None or (isinstance(value, float) and math.isnan(value)) or pd.isna(value):
        return ""
    text = str(value).strip()
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()


def normalize_compact_name(value: object) -> str:
    """Normalize a player name to lowercase ASCII alphanumerics only."""
    return re.sub(r"[^a-z0-9]+", "", _ascii_lower(value))


def normalize_name_tokens(value: object) -> tuple[str, ...]:
    """Extract lowercase ASCII alphanumeric tokens from a player name."""
    return tuple(re.findall(r"[a-z0-9]+", _ascii_lower(value)))


def split_player_name(full_name: str) -> tuple[str | None, str | None]:
    """Split a full player display name into `(name_first, name_last)`."""
    cleaned = re.sub(r"\s+", " ", full_name).strip()
    if not cleaned:
        return None, None
    parts = cleaned.split(" ", 1)
    if len(parts) == 1:
        return None, parts[0]
    return parts[0], parts[1]


def estimate_birth_year(tourney_date: object, age: object) -> int | None:
    """Estimate a player's birth year from a raw `YYYYMMDD` match date and age."""
    if tourney_date is None or age is None or pd.isna(tourney_date) or pd.isna(age):
        return None
    try:
        age_years = float(age)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(age_years) or age_years <= 0:
        return None

    date_str = re.sub(r"\.0$", "", str(tourney_date).strip())
    if not re.fullmatch(r"\d{8}", date_str):
        return None
    try:
        match_day = date(int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8]))
    except ValueError:
        return None

    birth_day = match_day - timedelta(days=round(age_years * _DAYS_PER_YEAR))
    if MIN_VALID_BIRTH_YEAR <= birth_day.year <= MAX_VALID_BIRTH_YEAR:
        return birth_day.year
    return None


def _extract_birth_year_from_dob(dob: object) -> int | None:
    """Extract a 4-digit birth year from a raw Sackmann `dob` value."""
    if dob is None or pd.isna(dob):
        return None
    raw = re.sub(r"\.0$", "", str(dob).strip())
    match = re.match(r"^(\d{4})", raw)
    if not match:
        return None
    year = int(match.group(1))
    if MIN_VALID_BIRTH_YEAR <= year <= MAX_VALID_BIRTH_YEAR:
        return year
    return None


def synthetic_player_id(tml_id: str, used_ids: set[int]) -> int:
    """Return a deterministic integer `player_id` in `[900_000_000, 999_999_999]`."""
    key = f"tml:{tml_id.strip().upper()}".encode("utf-8")
    digest = hashlib.blake2b(key, digest_size=8).digest()
    offset = int.from_bytes(digest, "big") % TML_SYNTHETIC_ID_SPAN
    candidate = TML_SYNTHETIC_ID_BASE + offset
    while candidate in used_ids:
        offset = (offset + 1) % TML_SYNTHETIC_ID_SPAN
        candidate = TML_SYNTHETIC_ID_BASE + offset
    return candidate


def _clean_opt_str(value: object) -> str | None:
    """Return stripped non-empty string or None."""
    if value is None or pd.isna(value):
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if text else None


def normalize_tml_matches(tml_df: pd.DataFrame) -> tuple[pd.DataFrame, int, int, int]:
    """Normalize TML match structure into Sackmann column/value conventions.

    Transformations applied on a copy of `tml_df`:
      1. Validate all 49 Sackmann match columns are present.
      2. Remap `tourney_level` `'250'` and `'500'` -> `'A'`.
      3. Collapse per-match `tourney_date` to per-`tourney_id` `MIN(tourney_date)`
         so `extract_tournaments()` receives one consistent start date per event.
      4. Fill blank `round` on Davis Cup matches (`tourney_level == 'D'`) as `'RR'`.
      5. Reorder columns to `SACKMANN_MATCH_COLUMNS` (dropping TML-only extras like `indoor`).

    Returns `(normalized_df, level_remapped_rows, tourney_dates_collapsed, davis_cup_rounds_filled)`.
    """
    missing = [col for col in SACKMANN_MATCH_COLUMNS if col not in tml_df.columns]
    if missing:
        raise ValueError(f"Missing required TML match column(s): {', '.join(missing)}")

    if tml_df.empty:
        return pd.DataFrame(columns=SACKMANN_MATCH_COLUMNS), 0, 0, 0

    df = tml_df.loc[:, list(SACKMANN_MATCH_COLUMNS)].copy()

    # 1. Normalize tourney_level ('250', '500' -> 'A').
    levels = clean_text_series(df["tourney_level"])
    remapped_mask = levels.isin(TML_LEVEL_MAP.keys()).fillna(False)
    level_remapped_rows = int(remapped_mask.sum())
    df["tourney_level"] = levels.replace(TML_LEVEL_MAP)

    # 2. Normalize tourney_date to one start date (MIN) per tourney_id.
    tourney_ids = clean_text_series(df["tourney_id"])
    if tourney_ids.isna().any():
        raise ValueError("Found missing tourney_id value(s) in TML match data.")
    df["tourney_id"] = tourney_ids

    raw_dates = clean_text_series(df["tourney_date"]).str.replace(r"\.0$", "", regex=True)
    parsed_dates = pd.to_datetime(raw_dates, format="%Y%m%d", errors="coerce")
    if parsed_dates.isna().any():
        bad = df.loc[parsed_dates.isna(), "tourney_date"].head(5).tolist()
        raise ValueError(f"Found unparseable tourney_date value(s) in TML data: {bad}")

    df["_parsed_date"] = parsed_dates
    dates_per_tourney = df.groupby("tourney_id", sort=False)["_parsed_date"].nunique()
    tourney_dates_collapsed = int((dates_per_tourney > 1).sum())
    min_dates = df.groupby("tourney_id", sort=False)["_parsed_date"].transform("min")
    df["tourney_date"] = min_dates.dt.strftime("%Y%m%d")
    df = df.drop(columns=["_parsed_date"])

    # 3. Fill missing round on Davis Cup ties with canonical 'RR'.
    rounds = clean_text_series(df["round"])
    dc_missing_round = (df["tourney_level"] == "D").fillna(False) & rounds.isna()
    davis_cup_rounds_filled = int(dc_missing_round.sum())
    if davis_cup_rounds_filled > 0:
        rounds = rounds.mask(dc_missing_round, "RR")
    df["round"] = rounds

    return df, level_remapped_rows, tourney_dates_collapsed, davis_cup_rounds_filled


@dataclass(frozen=True, slots=True)
class _SackmannCandidate:
    player_id: int
    full_name: str
    ioc: str | None
    birth_year: int | None
    has_dob: bool
    tokens: frozenset[str]


@dataclass(frozen=True, slots=True)
class _TmlPlayerInfo:
    tml_id: str
    name: str
    ioc: str | None
    hand: str | None
    height: float | None
    birth_year: int | None


def _extract_tml_players(tml_df: pd.DataFrame) -> list[_TmlPlayerInfo]:
    """Collect unique TML players and their best non-null attributes from match rows."""
    records: dict[str, dict[str, object]] = {}

    for prefix in ("winner", "loser"):
        id_col = f"{prefix}_id"
        name_col = f"{prefix}_name"
        ioc_col = f"{prefix}_ioc"
        hand_col = f"{prefix}_hand"
        ht_col = f"{prefix}_ht"
        age_col = f"{prefix}_age"

        cols = [id_col, name_col, ioc_col, hand_col, ht_col, age_col, "tourney_date"]
        for row in tml_df[cols].itertuples(index=False, name=None):
            raw_id, raw_name, raw_ioc, raw_hand, raw_ht, raw_age, raw_date = row
            tml_id = _clean_opt_str(raw_id)
            if tml_id is None:
                raise ValueError(f"Found missing {id_col!r} value in TML match data.")

            entry = records.get(tml_id)
            if entry is None:
                entry = {
                    "name": None,
                    "ioc": None,
                    "hand": None,
                    "height": None,
                    "birth_year": None,
                }
                records[tml_id] = entry

            if entry["name"] is None:
                entry["name"] = _clean_opt_str(raw_name)
            if entry["ioc"] is None:
                entry["ioc"] = _clean_opt_str(raw_ioc)
            if entry["hand"] is None:
                entry["hand"] = _clean_opt_str(raw_hand)
            if entry["height"] is None and raw_ht is not None and not pd.isna(raw_ht):
                try:
                    ht_val = float(raw_ht)
                    if math.isfinite(ht_val) and ht_val > 0:
                        entry["height"] = ht_val
                except (TypeError, ValueError):
                    pass
            if entry["birth_year"] is None:
                entry["birth_year"] = estimate_birth_year(raw_date, raw_age)

    result: list[_TmlPlayerInfo] = []
    for tml_id in sorted(records.keys()):
        info = records[tml_id]
        result.append(
            _TmlPlayerInfo(
                tml_id=tml_id,
                name=str(info["name"] or ""),
                ioc=info["ioc"],  # type: ignore[arg-type]
                hand=info["hand"],  # type: ignore[arg-type]
                height=info["height"],  # type: ignore[arg-type]
                birth_year=info["birth_year"],  # type: ignore[arg-type]
            )
        )
    return result


def _select_best_candidate(
    candidates: list[_SackmannCandidate],
    player: _TmlPlayerInfo,
    active_counts: Mapping[int, int],
) -> tuple[_SackmannCandidate, bool]:
    """Disambiguate duplicate Sackmann player records deterministically."""
    if len(candidates) == 1:
        return candidates[0], False

    pool = candidates

    # 1. Prefer exact IOC match when available.
    if player.ioc is not None:
        ioc_matches = [c for c in pool if c.ioc == player.ioc]
        if ioc_matches:
            pool = ioc_matches

    # 2. Prefer birth year within +-1 year when available.
    if len(pool) > 1 and player.birth_year is not None:
        dob_matches = [
            c
            for c in pool
            if c.birth_year is not None and abs(c.birth_year - player.birth_year) <= 1
        ]
        if dob_matches:
            pool = dob_matches

    # 3. Deterministic tie-break: most historical Sackmann matches, then non-null
    #    DOB, then smallest player_id.
    chosen = min(
        pool,
        key=lambda c: (
            -active_counts.get(c.player_id, 0),
            0 if c.has_dob else 1,
            c.player_id,
        ),
    )
    return chosen, True


def build_tml_player_crosswalk(
    tml_df: pd.DataFrame,
    players_df: pd.DataFrame,
    *,
    active_match_counts: Mapping[int, int] | None = None,
    overrides: Mapping[str, int] | None = None,
) -> tuple[dict[str, int], tuple[PlayerCrosswalkEntry, ...], pd.DataFrame]:
    """Map every TML player ID in `tml_df` to a Sackmann integer `player_id`.

    Resolution layers (strictly ordered):
      1. `override`: verified explicit TML ATP ID -> Sackmann ID mapping.
      2. `compact_name`: exact ASCII alphanumeric-only match (handles hyphens,
         apostrophes, spacing, and case differences).
      3. `token_name`: exact sorted ASCII token match (handles reversed Eastern
         name order such as `Yunchaokete Bu` <-> `Bu Yunchaokete`).
      4. `subset_name_ioc_dob`: guarded strict token-subset match (`>= 2` tokens)
         requiring exact IOC match AND birth-year agreement within `+-1` year.
      5. `synthetic_debutant`: deterministic `blake2b` integer ID in
         `[900_000_000, 999_999_999]` plus a synthesized raw `players` row.
    """
    required_pcols = ("player_id", "name_first", "name_last", "dob", "ioc")
    missing_p = [c for c in required_pcols if c not in players_df.columns]
    if missing_p:
        raise ValueError(f"Missing required players column(s): {', '.join(missing_p)}")

    active_counts = dict(active_match_counts) if active_match_counts else {}
    effective_overrides = (
        dict(TML_PLAYER_ID_OVERRIDES) if overrides is None else dict(overrides)
    )

    by_id: dict[int, _SackmannCandidate] = {}
    by_compact: dict[str, list[_SackmannCandidate]] = {}
    by_sorted_tokens: dict[tuple[str, ...], list[_SackmannCandidate]] = {}
    by_ioc: dict[str, list[_SackmannCandidate]] = {}

    for row in players_df[list(required_pcols)].itertuples(index=False, name=None):
        raw_pid, first, last, dob, ioc = row
        if raw_pid is None or pd.isna(raw_pid):
            continue
        pid = int(raw_pid)
        first_s = _clean_opt_str(first) or ""
        last_s = _clean_opt_str(last) or ""
        full_name = f"{first_s} {last_s}".strip()
        ioc_clean = _clean_opt_str(ioc)
        birth_year = _extract_birth_year_from_dob(dob)
        tokens_tuple = normalize_name_tokens(full_name)

        cand = _SackmannCandidate(
            player_id=pid,
            full_name=full_name,
            ioc=ioc_clean,
            birth_year=birth_year,
            has_dob=birth_year is not None,
            tokens=frozenset(tokens_tuple),
        )
        by_id[pid] = cand

        compact = normalize_compact_name(full_name)
        if compact:
            by_compact.setdefault(compact, []).append(cand)
        if tokens_tuple:
            by_sorted_tokens.setdefault(tuple(sorted(tokens_tuple)), []).append(cand)
        if ioc_clean is not None and len(cand.tokens) >= 2:
            by_ioc.setdefault(ioc_clean, []).append(cand)

    used_ids: set[int] = set(by_id.keys())
    tml_players = _extract_tml_players(tml_df)

    id_map: dict[str, int] = {}
    entries: list[PlayerCrosswalkEntry] = []
    synthetic_rows: list[dict[str, object]] = []

    for player in tml_players:
        # Layer 1: explicit verified override (guarded against IOC mismatch typos).
        if player.tml_id in effective_overrides:
            target_id = int(effective_overrides[player.tml_id])
            if target_id not in by_id:
                raise ValueError(
                    f"Override for TML ID {player.tml_id!r} points to unknown Sackmann player_id={target_id}."
                )
            cand = by_id[target_id]
            if player.ioc is not None and cand.ioc is not None and player.ioc != cand.ioc:
                raise ValueError(
                    f"Override for TML ID {player.tml_id!r} ({player.name}, {player.ioc}) "
                    f"conflicts with Sackmann player_id={target_id} ({cand.full_name}, {cand.ioc})."
                )
            id_map[player.tml_id] = cand.player_id
            entries.append(
                PlayerCrosswalkEntry(
                    tml_id=player.tml_id,
                    tml_name=player.name,
                    ioc=player.ioc,
                    sackmann_id=cand.player_id,
                    matched_name=cand.full_name,
                    method="override",
                    was_ambiguous=False,
                )
            )
            continue

        # Layer 2: compact ASCII name match.
        compact_hits = by_compact.get(normalize_compact_name(player.name), [])
        if compact_hits:
            chosen, was_ambig = _select_best_candidate(compact_hits, player, active_counts)
            id_map[player.tml_id] = chosen.player_id
            entries.append(
                PlayerCrosswalkEntry(
                    tml_id=player.tml_id,
                    tml_name=player.name,
                    ioc=player.ioc,
                    sackmann_id=chosen.player_id,
                    matched_name=chosen.full_name,
                    method="compact_name",
                    was_ambiguous=was_ambig,
                )
            )
            continue

        # Layer 3: sorted token match (e.g. 'Yunchaokete Bu' <-> 'Bu Yunchaokete').
        player_tokens_tuple = normalize_name_tokens(player.name)
        token_hits = by_sorted_tokens.get(tuple(sorted(player_tokens_tuple)), [])
        if token_hits:
            chosen, was_ambig = _select_best_candidate(token_hits, player, active_counts)
            id_map[player.tml_id] = chosen.player_id
            entries.append(
                PlayerCrosswalkEntry(
                    tml_id=player.tml_id,
                    tml_name=player.name,
                    ioc=player.ioc,
                    sackmann_id=chosen.player_id,
                    matched_name=chosen.full_name,
                    method="token_name",
                    was_ambiguous=was_ambig,
                )
            )
            continue

        # Layer 4: strictly guarded token-subset match requiring exact IOC AND
        # birth-year agreement within +-1 year (handles middle/second surnames).
        player_token_set = frozenset(player_tokens_tuple)
        subset_hits: list[_SackmannCandidate] = []
        if (
            player.ioc is not None
            and player.birth_year is not None
            and len(player_token_set) >= 2
        ):
            for cand in by_ioc.get(player.ioc, ()):
                if cand.birth_year is None or abs(cand.birth_year - player.birth_year) > 1:
                    continue
                if player_token_set.issubset(cand.tokens) or cand.tokens.issubset(player_token_set):
                    subset_hits.append(cand)

        if subset_hits:
            chosen, was_ambig = _select_best_candidate(subset_hits, player, active_counts)
            id_map[player.tml_id] = chosen.player_id
            entries.append(
                PlayerCrosswalkEntry(
                    tml_id=player.tml_id,
                    tml_name=player.name,
                    ioc=player.ioc,
                    sackmann_id=chosen.player_id,
                    matched_name=chosen.full_name,
                    method="subset_name_ioc_dob",
                    was_ambiguous=was_ambig,
                )
            )
            continue

        # Layer 5: brand-new debutant -> deterministic synthetic integer ID.
        synth_id = synthetic_player_id(player.tml_id, used_ids)
        used_ids.add(synth_id)
        name_first, name_last = split_player_name(player.name)
        dob_value = f"{player.birth_year}0000" if player.birth_year is not None else pd.NA

        id_map[player.tml_id] = synth_id
        synthetic_rows.append(
            {
                "player_id": synth_id,
                "name_first": name_first if name_first is not None else pd.NA,
                "name_last": name_last if name_last is not None else pd.NA,
                "hand": player.hand if player.hand is not None else pd.NA,
                "dob": dob_value,
                "ioc": player.ioc if player.ioc is not None else pd.NA,
                "height": player.height if player.height is not None else pd.NA,
                "wikidata_id": pd.NA,
            }
        )
        entries.append(
            PlayerCrosswalkEntry(
                tml_id=player.tml_id,
                tml_name=player.name,
                ioc=player.ioc,
                sackmann_id=synth_id,
                matched_name=player.name,
                method="synthetic_debutant",
                was_ambiguous=False,
            )
        )

    synthetic_df = (
        pd.DataFrame(synthetic_rows, columns=RAW_PLAYER_COLUMNS)
        if synthetic_rows
        else pd.DataFrame(columns=RAW_PLAYER_COLUMNS)
    )
    if not synthetic_df.empty:
        synthetic_df["dob"] = synthetic_df["dob"].astype("string")

    return id_map, tuple(entries), synthetic_df


def adapt_tml_matches(
    tml_df: pd.DataFrame,
    players_df: pd.DataFrame,
    *,
    active_match_counts: Mapping[int, int] | None = None,
    overrides: Mapping[str, int] | None = None,
) -> TmlAdaptationResult:
    """Convert raw TML matches to Sackmann schema + integer `player_id`s."""
    normalized, level_remapped, dates_collapsed, dc_rounds_filled = normalize_tml_matches(
        tml_df
    )
    if normalized.empty:
        return TmlAdaptationResult(
            matches=normalized,
            synthetic_players=pd.DataFrame(columns=RAW_PLAYER_COLUMNS),
            crosswalk=(),
            level_remapped_rows=0,
            tourney_dates_collapsed=0,
            davis_cup_rounds_filled=0,
        )

    # Pass raw `tml_df` to the crosswalk so exact match dates (before collapsing)
    # are used for `estimate_birth_year()`.
    id_map, crosswalk, synthetic_players = build_tml_player_crosswalk(
        tml_df,
        players_df,
        active_match_counts=active_match_counts,
        overrides=overrides,
    )

    adapted = normalized.copy()
    for col in ("winner_id", "loser_id"):
        cleaned_ids = clean_text_series(adapted[col])
        mapped = cleaned_ids.map(id_map)
        if mapped.isna().any():
            missing_vals = cleaned_ids[mapped.isna()].unique()[:5].tolist()
            raise ValueError(f"Unmapped TML {col} value(s): {missing_vals}")
        adapted[col] = mapped.astype("Int64")

    same_player = (adapted["winner_id"] == adapted["loser_id"]).fillna(False)
    if same_player.any():
        bad = adapted.loc[same_player, ["tourney_id", "match_num", "winner_name", "loser_name"]].head(5)
        raise ValueError(
            f"TML crosswalk mapped winner_id == loser_id on {int(same_player.sum())} row(s): "
            f"{bad.to_dict('records')}"
        )

    return TmlAdaptationResult(
        matches=adapted,
        synthetic_players=synthetic_players,
        crosswalk=crosswalk,
        level_remapped_rows=level_remapped,
        tourney_dates_collapsed=dates_collapsed,
        davis_cup_rounds_filled=dc_rounds_filled,
    )
