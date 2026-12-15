"""Pure DataFrame cleaning functions for players, tournaments, and matches.

Each public function takes raw Sackmann CSV DataFrame(s) and returns a cleaned
DataFrame whose columns, types, and nullability match `sql/schema.sql` 1-to-1.
No database I/O or file mutation happens in this module.
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd

MIN_VALID_HEIGHT_CM = 140
MAX_VALID_HEIGHT_CM = 230
MIN_VALID_BIRTH_YEAR = 1800
MAX_VALID_BIRTH_YEAR = 2100
MIN_VALID_SEASON = 1850
MAX_VALID_SEASON = 2100

PLAYERS_COLUMNS: tuple[str, ...] = (
    "tour",
    "player_id",
    "atp_id",
    "name_first",
    "name_last",
    "hand",
    "birth_date",
    "birth_year",
    "ioc",
    "country_history",
    "height_cm",
    "wikidata_id",
)

TOURNAMENTS_COLUMNS: tuple[str, ...] = (
    "tour",
    "tourney_id",
    "season",
    "tourney_name",
    "surface",
    "tourney_level",
    "indoor",
    "draw_size",
    "tourney_date",
)

RAW_TO_SQL_STAT_COLUMNS: dict[str, str] = {
    "w_ace": "w_ace",
    "w_df": "w_df",
    "w_svpt": "w_svpt",
    "w_1stIn": "w_1st_in",
    "w_1stWon": "w_1st_won",
    "w_2ndWon": "w_2nd_won",
    "w_SvGms": "w_sv_gms",
    "w_bpSaved": "w_bp_saved",
    "w_bpFaced": "w_bp_faced",
    "l_ace": "l_ace",
    "l_df": "l_df",
    "l_svpt": "l_svpt",
    "l_1stIn": "l_1st_in",
    "l_1stWon": "l_1st_won",
    "l_2ndWon": "l_2nd_won",
    "l_SvGms": "l_sv_gms",
    "l_bpSaved": "l_bp_saved",
    "l_bpFaced": "l_bp_faced",
}

STAT_COLUMNS: tuple[str, ...] = tuple(RAW_TO_SQL_STAT_COLUMNS.values())

MATCHES_COLUMNS: tuple[str, ...] = (
    "match_uid",
    "tour",
    "tourney_id",
    "match_num",
    "round",
    "best_of",
    "score",
    "completion_status",
    "minutes",
    "has_stat_anomaly",
    "winner_id",
    "winner_seed",
    "winner_entry",
    "winner_age",
    "winner_rank",
    "winner_rank_points",
    "loser_id",
    "loser_seed",
    "loser_entry",
    "loser_age",
    "loser_rank",
    "loser_rank_points",
    *STAT_COLUMNS,
)

_REQUIRED_PLAYER_RAW_COLUMNS = (
    "player_id",
    "name_first",
    "name_last",
    "hand",
    "dob",
    "ioc",
    "height",
    "wikidata_id",
)

_REQUIRED_TOURNAMENT_RAW_COLUMNS = (
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
    "tourney_date",
)

_REQUIRED_MATCH_RAW_COLUMNS = (
    "tourney_id",
    "match_num",
    "winner_id",
    "winner_seed",
    "winner_entry",
    "winner_age",
    "loser_id",
    "loser_seed",
    "loser_entry",
    "loser_age",
    "score",
    "best_of",
    "round",
    "minutes",
    "winner_rank",
    "winner_rank_points",
    "loser_rank",
    "loser_rank_points",
    *RAW_TO_SQL_STAT_COLUMNS.keys(),
)


def normalize_tour(tour: str) -> str:
    """Return a normalized lowercase tour code (e.g. 'atp', 'wta')."""
    normalized = tour.strip().lower()
    if not normalized:
        raise ValueError("tour must be a non-empty string.")
    return normalized


def _validate_required_columns(df: pd.DataFrame, required: Iterable[str], context: str) -> None:
    """Raise ValueError if any expected raw column is absent."""
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required {context} column(s): {', '.join(missing)}")


def clean_text_series(series: pd.Series) -> pd.Series:
    """Trim whitespace, collapse internal spaces, and turn blanks into pd.NA."""
    cleaned = (
        series.astype("string")
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )
    return cleaned.mask(cleaned == "", pd.NA)


def clean_indoor_series(series: pd.Series) -> pd.Series:
    """Normalize tournament `indoor` values to `'I'`, `'O'`, or `pd.NA`."""
    cleaned = clean_text_series(series).str.upper()
    return cleaned.where(cleaned.isin(["I", "O"]), pd.NA)


def _normalize_yyyymmdd_strings(series: pd.Series) -> pd.Series:
    """Normalize raw YYYYMMDD values (strings, ints, or floats) to clean digit strings."""
    return (
        clean_text_series(series)
        .str.replace(r"\.0$", "", regex=True)
    )


def _to_nullable_int(
    series: pd.Series,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> pd.Series:
    """Convert numeric values to nullable Int64, setting out-of-range values to pd.NA."""
    numeric = pd.to_numeric(series, errors="coerce")
    non_whole = numeric.notna() & (np.floor(numeric) != numeric)
    numeric = numeric.mask(non_whole, np.nan)
    if min_value is not None:
        numeric = numeric.mask(numeric < min_value, np.nan)
    if max_value is not None:
        numeric = numeric.mask(numeric > max_value, np.nan)
    return numeric.astype("Int64")


def _to_required_int(
    series: pd.Series,
    column_name: str,
    *,
    min_value: int | None = None,
) -> pd.Series:
    """Convert a required integer column to Int64 and fail on nulls or invalid values."""
    values = _to_nullable_int(series, min_value=min_value)
    bad_count = int(values.isna().sum())
    if bad_count > 0:
        raise ValueError(f"Column {column_name!r} has {bad_count} missing or invalid integer value(s).")
    return values


def _to_positive_float(series: pd.Series) -> pd.Series:
    """Convert numeric values to float64, setting non-positive values to NaN."""
    numeric = pd.to_numeric(series, errors="coerce").astype("float64")
    return numeric.mask(numeric <= 0, np.nan)


def parse_dob(dob_series: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Parse raw YYYYMMDD DOBs into (birth_date, birth_year).

    Full valid dates yield both `birth_date` (Python `date`) and `birth_year`
    (`Int64`). Partial historical dates such as '18890000' yield `None` for
    `birth_date` while preserving `birth_year`.
    """
    raw = _normalize_yyyymmdd_strings(dob_series)
    parsed_ts = pd.to_datetime(raw, format="%Y%m%d", errors="coerce")

    # Reject dates outside the universal valid birth-year range so birth_date and
    # birth_year stay strictly consistent with schema CHECK constraints.
    out_of_range = parsed_ts.notna() & (
        (parsed_ts.dt.year < MIN_VALID_BIRTH_YEAR)
        | (parsed_ts.dt.year > MAX_VALID_BIRTH_YEAR)
    )
    parsed_ts = parsed_ts.mask(out_of_range, pd.NaT)

    # Extract 4-digit year prefix for partial dates (e.g. '18890000' -> 1889).
    prefix_year = _to_nullable_int(
        raw.str.extract(r"^(\d{4})", expand=False),
        min_value=MIN_VALID_BIRTH_YEAR,
        max_value=MAX_VALID_BIRTH_YEAR,
    )
    valid_year = parsed_ts.dt.year.astype("Int64")
    birth_year = valid_year.combine_first(prefix_year).astype("Int64")

    birth_date = pd.Series(
        [ts.date() if pd.notna(ts) else None for ts in parsed_ts],
        index=dob_series.index,
        dtype="object",
    )
    return birth_date, birth_year


def classify_completion_status(score_series: pd.Series) -> pd.Series:
    """Derive a normalized match completion_status from raw score strings."""
    scores = clean_text_series(score_series).fillna("")

    is_walkover = scores.str.contains(r"\bw/o\b|\bwalkover\b", case=False, regex=True)
    is_abandoned = scores.str.contains(
        r"\babd\b|\babandoned\b|\bunfinished\b", case=False, regex=True
    )
    is_default = scores.str.contains(r"\bdef\b|\bdefault\b", case=False, regex=True)
    is_retired = scores.str.contains(r"\bret\b|\bretired\b", case=False, regex=True)

    status = np.select(
        [
            is_walkover.to_numpy(dtype=bool),
            is_abandoned.to_numpy(dtype=bool),
            is_default.to_numpy(dtype=bool),
            is_retired.to_numpy(dtype=bool),
        ],
        ["walkover", "abandoned", "default", "retired"],
        default="completed",
    )
    return pd.Series(status, index=score_series.index, dtype="string")


def detect_stat_anomalies(df: pd.DataFrame) -> pd.Series:
    """Flag rows violating serve or break-point arithmetic consistency rules."""
    anomaly = np.zeros(len(df), dtype=bool)

    for prefix in ("w", "l"):
        svpt = df[f"{prefix}_svpt"]
        first_in = df[f"{prefix}_1st_in"]
        first_won = df[f"{prefix}_1st_won"]
        second_won = df[f"{prefix}_2nd_won"]
        df_count = df[f"{prefix}_df"]
        ace = df[f"{prefix}_ace"]
        bp_saved = df[f"{prefix}_bp_saved"]
        bp_faced = df[f"{prefix}_bp_faced"]

        checks = (
            first_in > svpt,
            first_won > first_in,
            (second_won + df_count) > (svpt - first_in),
            ace > (first_won + second_won),
            bp_saved > bp_faced,
        )
        for mask in checks:
            anomaly |= mask.fillna(False).to_numpy(dtype=bool)

    return pd.Series(anomaly, index=df.index, dtype=bool)


def clean_players(df: pd.DataFrame, tour: str = "atp") -> pd.DataFrame:
    """Clean raw or curated `<tour>_players.csv` rows to match the `players` table schema."""
    normalized_tour = normalize_tour(tour)
    _validate_required_columns(df, _REQUIRED_PLAYER_RAW_COLUMNS, context="players")

    if df.empty:
        return pd.DataFrame(columns=PLAYERS_COLUMNS)

    player_id = _to_required_int(df["player_id"], "player_id")
    if player_id.duplicated().any():
        dup_ids = player_id[player_id.duplicated()].unique()[:5].tolist()
        raise ValueError(f"Duplicate player_id value(s) found: {dup_ids}")

    if "atp_id" in df.columns:
        atp_id = clean_text_series(df["atp_id"])
        non_null_atp = atp_id.dropna()
        if non_null_atp.duplicated().any():
            dup_atp = non_null_atp[non_null_atp.duplicated()].unique()[:5].tolist()
            raise ValueError(f"Duplicate atp_id value(s) found: {dup_atp}")
    else:
        atp_id = pd.Series(pd.NA, index=df.index, dtype="string")

    if "country_history" in df.columns:
        country_history = clean_text_series(df["country_history"])
    else:
        country_history = pd.Series(pd.NA, index=df.index, dtype="string")

    birth_date, birth_year = parse_dob(df["dob"])
    height_cm = _to_nullable_int(
        df["height"],
        min_value=MIN_VALID_HEIGHT_CM,
        max_value=MAX_VALID_HEIGHT_CM,
    )

    cleaned = pd.DataFrame(
        {
            "tour": pd.Series(normalized_tour, index=df.index, dtype="string"),
            "player_id": player_id,
            "atp_id": atp_id,
            "name_first": clean_text_series(df["name_first"]),
            "name_last": clean_text_series(df["name_last"]),
            "hand": clean_text_series(df["hand"]),
            "birth_date": birth_date,
            "birth_year": birth_year,
            "ioc": clean_text_series(df["ioc"]),
            "country_history": country_history,
            "height_cm": height_cm,
            "wikidata_id": clean_text_series(df["wikidata_id"]),
        }
    )
    return cleaned.loc[:, list(PLAYERS_COLUMNS)].reset_index(drop=True)


def extract_tournaments(matches_df: pd.DataFrame, tour: str = "atp") -> pd.DataFrame:
    """Extract unique, validated tournament rows matching the `tournaments` table schema."""
    normalized_tour = normalize_tour(tour)
    _validate_required_columns(
        matches_df, _REQUIRED_TOURNAMENT_RAW_COLUMNS, context="tournaments"
    )

    if matches_df.empty:
        return pd.DataFrame(columns=TOURNAMENTS_COLUMNS)

    tourney_id = clean_text_series(matches_df["tourney_id"])
    if tourney_id.isna().any():
        raise ValueError("Found missing tourney_id value(s) in match data.")

    tourney_name = clean_text_series(matches_df["tourney_name"])
    if tourney_name.isna().any():
        raise ValueError("Found missing tourney_name value(s) in match data.")

    raw_dates = _normalize_yyyymmdd_strings(matches_df["tourney_date"])
    parsed_dates = pd.to_datetime(raw_dates, format="%Y%m%d", errors="coerce")
    if parsed_dates.isna().any():
        bad_sample = matches_df.loc[parsed_dates.isna(), "tourney_date"].head(5).tolist()
        raise ValueError(f"Found unparseable tourney_date value(s): {bad_sample}")

    tourney_date = pd.Series(
        [ts.date() for ts in parsed_dates],
        index=matches_df.index,
        dtype="object",
    )

    if "indoor" in matches_df.columns:
        indoor = clean_indoor_series(matches_df["indoor"])
    else:
        indoor = pd.Series(pd.NA, index=matches_df.index, dtype="string")

    extracted = pd.DataFrame(
        {
            "tourney_id": tourney_id,
            "tourney_name": tourney_name,
            "surface": clean_text_series(matches_df["surface"]),
            "tourney_level": clean_text_series(matches_df["tourney_level"]),
            "indoor": indoor,
            "draw_size": _to_nullable_int(matches_df["draw_size"], min_value=1),
            "tourney_date": tourney_date,
        }
    )

    attr_cols = [
        "tourney_name",
        "surface",
        "tourney_level",
        "indoor",
        "draw_size",
        "tourney_date",
    ]
    nunique = extracted.groupby("tourney_id", sort=False)[attr_cols].nunique(dropna=False)
    inconsistent_ids = nunique.index[(nunique > 1).any(axis=1)].tolist()
    if inconsistent_ids:
        raise ValueError(
            f"Inconsistent tournament metadata for tourney_id(s): {inconsistent_ids[:5]}"
        )

    deduped = extracted.drop_duplicates(subset=["tourney_id"]).copy()

    season_raw = deduped["tourney_id"].str.extract(r"^(\d{4})", expand=False)
    season = _to_required_int(season_raw, "season", min_value=MIN_VALID_SEASON)
    if (season > MAX_VALID_SEASON).any():
        bad_ids = deduped.loc[season > MAX_VALID_SEASON, "tourney_id"].head(5).tolist()
        raise ValueError(f"Derived season out of range for tourney_id(s): {bad_ids}")

    deduped["tour"] = pd.Series(normalized_tour, index=deduped.index, dtype="string")
    deduped["season"] = season

    return (
        deduped.loc[:, list(TOURNAMENTS_COLUMNS)]
        .sort_values(["tourney_date", "tourney_id"], kind="mergesort")
        .reset_index(drop=True)
    )


def clean_matches(matches_df: pd.DataFrame, tour: str = "atp") -> pd.DataFrame:
    """Clean raw `<tour>_matches_YYYY.csv` rows to match the `matches` table schema."""
    normalized_tour = normalize_tour(tour)
    _validate_required_columns(matches_df, _REQUIRED_MATCH_RAW_COLUMNS, context="matches")

    if matches_df.empty:
        return pd.DataFrame(columns=MATCHES_COLUMNS)

    tourney_id = clean_text_series(matches_df["tourney_id"])
    if tourney_id.isna().any():
        raise ValueError("Found missing tourney_id value(s) in match data.")

    match_num = _to_required_int(matches_df["match_num"], "match_num", min_value=0)
    winner_id = _to_required_int(matches_df["winner_id"], "winner_id")
    loser_id = _to_required_int(matches_df["loser_id"], "loser_id")

    self_matches = (winner_id == loser_id).fillna(False)
    if self_matches.any():
        bad_count = int(self_matches.sum())
        raise ValueError(f"Found {bad_count} match row(s) with winner_id == loser_id.")

    match_uid = (
        pd.Series(normalized_tour, index=matches_df.index, dtype="string")
        + ":"
        + tourney_id
        + ":"
        + match_num.astype("string")
    )
    if match_uid.duplicated().any():
        dup_uids = match_uid[match_uid.duplicated()].unique()[:5].tolist()
        raise ValueError(f"Duplicate match_uid value(s) found: {dup_uids}")

    score = clean_text_series(matches_df["score"])
    completion_status = classify_completion_status(score)

    cleaned_data: dict[str, pd.Series] = {
        "match_uid": match_uid,
        "tour": pd.Series(normalized_tour, index=matches_df.index, dtype="string"),
        "tourney_id": tourney_id,
        "match_num": match_num,
        "round": clean_text_series(matches_df["round"]),
        "best_of": _to_nullable_int(matches_df["best_of"], min_value=1),
        "score": score,
        "completion_status": completion_status,
        # Missing match durations are sometimes stored as 0; store NULL instead.
        "minutes": _to_nullable_int(matches_df["minutes"], min_value=1),
        "winner_id": winner_id,
        "winner_seed": _to_nullable_int(matches_df["winner_seed"], min_value=1),
        "winner_entry": clean_text_series(matches_df["winner_entry"]),
        "winner_age": _to_positive_float(matches_df["winner_age"]),
        "winner_rank": _to_nullable_int(matches_df["winner_rank"], min_value=1),
        "winner_rank_points": _to_nullable_int(
            matches_df["winner_rank_points"], min_value=0
        ),
        "loser_id": loser_id,
        "loser_seed": _to_nullable_int(matches_df["loser_seed"], min_value=1),
        "loser_entry": clean_text_series(matches_df["loser_entry"]),
        "loser_age": _to_positive_float(matches_df["loser_age"]),
        "loser_rank": _to_nullable_int(matches_df["loser_rank"], min_value=1),
        "loser_rank_points": _to_nullable_int(
            matches_df["loser_rank_points"], min_value=0
        ),
    }

    for raw_col, sql_col in RAW_TO_SQL_STAT_COLUMNS.items():
        cleaned_data[sql_col] = _to_nullable_int(matches_df[raw_col], min_value=0)

    cleaned = pd.DataFrame(cleaned_data)

    # Null out all 18 serve/BP stats for walkovers and zero-filled serve-point rows.
    is_walkover = (cleaned["completion_status"] == "walkover").to_numpy(dtype=bool)
    both_svpt_zero = (
        (cleaned["w_svpt"] == 0) & (cleaned["l_svpt"] == 0)
    ).fillna(False).to_numpy(dtype=bool)
    null_stats_mask = is_walkover | both_svpt_zero
    if null_stats_mask.any():
        for stat_col in STAT_COLUMNS:
            cleaned.loc[null_stats_mask, stat_col] = pd.NA

    cleaned["has_stat_anomaly"] = detect_stat_anomalies(cleaned)

    return cleaned.loc[:, list(MATCHES_COLUMNS)].reset_index(drop=True)
