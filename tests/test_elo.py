"""Unit tests for `tennis_analytics.elo`."""

from __future__ import annotations

import math
import random
from collections.abc import Iterator
from datetime import date

import pandas as pd
import psycopg
import pytest

from tennis_analytics.db import apply_schema, get_connection
from tennis_analytics.elo import (
    DEFAULT_ELO_CONFIG,
    MATCH_ELO_COLUMNS,
    REQUIRED_MATCH_COLUMNS,
    EloConfig,
    binary_accuracy,
    binary_brier_score,
    binary_log_loss,
    blended_elo,
    compute_and_load_elo,
    compute_elo,
    dynamic_k_factor,
    evaluate_elo_baselines,
    expected_win_probability,
)


def _make_match(
    *,
    match_uid: str | None = None,
    tour: str = "atp",
    tourney_id: str = "2020-001",
    tourney_date: date = date(2020, 1, 6),
    match_num: int = 1,
    round: str = "R32",
    surface: str | None = "Hard",
    tourney_level: str | None = "A",
    completion_status: str = "completed",
    winner_id: int = 1,
    loser_id: int = 2,
    season: int | None = None,
    winner_rank: int | None = None,
    loser_rank: int | None = None,
) -> dict[str, object]:
    uid = match_uid if match_uid is not None else f"{tour}:{tourney_id}:{match_num}"
    row: dict[str, object] = {
        "match_uid": uid,
        "tour": tour,
        "tourney_id": tourney_id,
        "tourney_date": tourney_date,
        "match_num": match_num,
        "round": round,
        "surface": surface,
        "tourney_level": tourney_level,
        "completion_status": completion_status,
        "winner_id": winner_id,
        "loser_id": loser_id,
    }
    if season is not None:
        row["season"] = season
    if winner_rank is not None or loser_rank is not None:
        row["winner_rank"] = winner_rank
        row["loser_rank"] = loser_rank
    return row


def test_expected_win_probability_symmetry_and_extremes() -> None:
    assert expected_win_probability(1500.0, 1500.0) == pytest.approx(0.5)
    p_ab = expected_win_probability(1750.0, 1550.0)
    p_ba = expected_win_probability(1550.0, 1750.0)
    assert p_ab + p_ba == pytest.approx(1.0)
    assert p_ab > 0.5

    # 400-point advantage corresponds to 10:1 odds (10 / 11).
    assert expected_win_probability(1900.0, 1500.0) == pytest.approx(10.0 / 11.0)

    # Extreme rating gaps should not overflow.
    assert expected_win_probability(200_000.0, 1500.0) == 1.0
    assert expected_win_probability(1500.0, 200_000.0) == 0.0


def test_dynamic_k_factor_decays_and_applies_grand_slam_boost() -> None:
    k0 = dynamic_k_factor(0, tourney_level="A")
    k50 = dynamic_k_factor(50, tourney_level="A")
    k200 = dynamic_k_factor(200, tourney_level="A")
    k0_slam = dynamic_k_factor(0, tourney_level="G")

    assert k0 == pytest.approx(250.0 / math.pow(5.0, 0.4))
    assert k0 > k50 > k200 > 0.0
    assert k0_slam == pytest.approx(k0 * DEFAULT_ELO_CONFIG.grand_slam_k_multiplier)


def test_blended_elo_combines_and_falls_back_on_missing_surface() -> None:
    assert blended_elo(1800.0, 2000.0, surface_weight=0.5) == pytest.approx(1900.0)
    assert blended_elo(1800.0, 2000.0, surface_weight=0.25) == pytest.approx(1850.0)
    assert blended_elo(1800.0, None, surface_weight=0.5) == pytest.approx(1800.0)
    assert blended_elo(1800.0, float("nan"), surface_weight=0.5) == pytest.approx(1800.0)


def test_compute_elo_sorts_chronologically_and_updates_exactly() -> None:
    # Provide rounds deliberately out of order within the same tournament.
    raw = pd.DataFrame(
        [
            _make_match(
                tourney_id="2020-580",
                tourney_date=date(2020, 1, 20),
                round="F",
                match_num=300,
                tourney_level="G",
                winner_id=1,
                loser_id=3,
            ),
            _make_match(
                tourney_id="2020-580",
                tourney_date=date(2020, 1, 20),
                round="SF",
                match_num=299,
                tourney_level="G",
                winner_id=1,
                loser_id=2,
            ),
            _make_match(
                tourney_id="2020-001",
                tourney_date=date(2020, 1, 6),
                round="ER",
                match_num=5,
                tourney_level="A",
                winner_id=2,
                loser_id=3,
            ),
            _make_match(
                tourney_id="2020-001",
                tourney_date=date(2020, 1, 6),
                round="RR",
                match_num=4,
                tourney_level="A",
                winner_id=3,
                loser_id=1,
            ),
        ]
    )

    elo = compute_elo(raw)

    assert tuple(elo.columns) == MATCH_ELO_COLUMNS
    # Canonical order: 2020-001 ER (5) -> 2020-001 RR (4) -> 2020-580 SF (299) -> 2020-580 F (300)
    assert elo["match_uid"].tolist() == [
        "atp:2020-001:5",
        "atp:2020-001:4",
        "atp:2020-580:299",
        "atp:2020-580:300",
    ]

    # Match 0: both players debut at 1500, equal K -> zero-sum update
    k0 = dynamic_k_factor(0, tourney_level="A")
    assert elo.loc[0, "winner_elo_before"] == pytest.approx(1500.0)
    assert elo.loc[0, "loser_elo_before"] == pytest.approx(1500.0)
    assert elo.loc[0, "winner_elo_after"] == pytest.approx(1500.0 + 0.5 * k0)
    assert elo.loc[0, "loser_elo_after"] == pytest.approx(1500.0 - 0.5 * k0)
    assert elo.loc[0, "winner_matches_before"] == 0
    assert elo.loc[0, "loser_matches_before"] == 0

    # Match 1: player 3 (loser of match 0) enters with updated rating and 1 prior match
    assert elo.loc[1, "winner_elo_before"] == pytest.approx(elo.loc[0, "loser_elo_after"])
    assert elo.loc[1, "winner_matches_before"] == 1
    assert elo.loc[1, "loser_elo_before"] == pytest.approx(1500.0)
    assert elo.loc[1, "loser_matches_before"] == 0


def test_compute_elo_completion_status_policy() -> None:
    raw = pd.DataFrame(
        [
            _make_match(match_num=1, completion_status="completed", winner_id=1, loser_id=2),
            _make_match(match_num=2, completion_status="walkover", winner_id=2, loser_id=1),
            _make_match(match_num=3, completion_status="abandoned", winner_id=2, loser_id=1),
            _make_match(match_num=4, completion_status="default", winner_id=2, loser_id=1),
            _make_match(match_num=5, completion_status="retired", winner_id=2, loser_id=1),
        ]
    )

    elo = compute_elo(raw)

    assert elo["elo_updated"].tolist() == [True, False, False, False, True]

    # After match 1 (completed), player 1 has rating > 1500 and 1 match; player 2 < 1500 and 1 match.
    p1_after_m1 = float(elo.loc[0, "winner_elo_after"])
    p2_after_m1 = float(elo.loc[0, "loser_elo_after"])

    # Matches 2, 3, 4 (walkover, abandoned, default) must not alter ratings or counts.
    for idx in (1, 2, 3):
        assert elo.loc[idx, "winner_elo_before"] == pytest.approx(p2_after_m1)
        assert elo.loc[idx, "winner_elo_after"] == pytest.approx(p2_after_m1)
        assert elo.loc[idx, "loser_elo_before"] == pytest.approx(p1_after_m1)
        assert elo.loc[idx, "loser_elo_after"] == pytest.approx(p1_after_m1)
        assert elo.loc[idx, "winner_surface_elo_after"] == pytest.approx(
            elo.loc[idx, "winner_surface_elo_before"]
        )
        assert elo.loc[idx, "winner_matches_before"] == 1
        assert elo.loc[idx, "loser_matches_before"] == 1

    # Match 5 (retired) starts from the same post-m1 ratings and DOES update ratings.
    assert elo.loc[4, "winner_elo_before"] == pytest.approx(p2_after_m1)
    assert elo.loc[4, "winner_elo_after"] > p2_after_m1
    assert elo.loc[4, "loser_elo_after"] < p1_after_m1
    assert elo.loc[4, "winner_matches_before"] == 1


def test_compute_elo_surface_isolation_and_null_surface() -> None:
    raw = pd.DataFrame(
        [
            _make_match(match_num=1, surface="Clay", winner_id=1, loser_id=2),
            _make_match(match_num=2, surface="Hard", winner_id=1, loser_id=2),
            _make_match(match_num=3, surface=None, winner_id=1, loser_id=2),
            _make_match(match_num=4, surface="Clay", winner_id=1, loser_id=2),
        ]
    )

    elo = compute_elo(raw)

    # Match 2 on Hard: players still start at 1500 Hard Elo with 0 Hard matches,
    # even though overall Elo already updated after match 1 on Clay.
    assert elo.loc[1, "winner_elo_before"] > 1500.0
    assert elo.loc[1, "winner_matches_before"] == 1
    assert elo.loc[1, "winner_surface_elo_before"] == pytest.approx(1500.0)
    assert elo.loc[1, "winner_surface_matches_before"] == 0

    # Match 3 with NULL surface: overall Elo updates, surface columns are NULL.
    assert pd.isna(elo.loc[2, "surface"])
    assert elo.loc[2, "elo_updated"]
    assert elo.loc[2, "winner_elo_after"] > elo.loc[2, "winner_elo_before"]
    for col in (
        "winner_surface_elo_before",
        "winner_surface_elo_after",
        "loser_surface_elo_before",
        "loser_surface_elo_after",
        "winner_surface_matches_before",
        "loser_surface_matches_before",
    ):
        assert pd.isna(elo.loc[2, col])

    # Match 4 back on Clay: resumes from match 1's Clay Elo with 1 prior Clay match
    # (unaffected by match 2 Hard and match 3 NULL surface).
    assert elo.loc[3, "winner_matches_before"] == 3
    assert elo.loc[3, "winner_surface_matches_before"] == 1
    assert elo.loc[3, "winner_surface_elo_before"] == pytest.approx(
        elo.loc[0, "winner_surface_elo_after"]
    )


def test_compute_elo_isolates_multiple_tours() -> None:
    raw = pd.DataFrame(
        [
            _make_match(tour="atp", match_num=1, winner_id=100, loser_id=200),
            _make_match(tour="wta", match_num=1, winner_id=100, loser_id=200),
        ]
    )

    elo = compute_elo(raw)

    # Same player_ids across tours both debut at 1500 with 0 prior matches.
    assert elo["winner_elo_before"].tolist() == [1500.0, 1500.0]
    assert elo["winner_matches_before"].tolist() == [0, 0]


def test_compute_elo_has_zero_target_leakage() -> None:
    base_matches = pd.DataFrame(
        [
            _make_match(match_num=1, tourney_date=date(2020, 1, 6), winner_id=1, loser_id=2),
            _make_match(match_num=2, tourney_date=date(2020, 1, 13), winner_id=1, loser_id=3),
            _make_match(match_num=3, tourney_date=date(2020, 1, 20), winner_id=2, loser_id=3),
            _make_match(match_num=4, tourney_date=date(2020, 1, 27), winner_id=1, loser_id=2),
        ]
    )
    flipped_matches = base_matches.copy()
    # Flip the outcome of match 3 (index 2).
    flipped_matches.loc[2, ["winner_id", "loser_id"]] = [3, 2]

    base_elo = compute_elo(base_matches)
    flipped_elo = compute_elo(flipped_matches)

    # Matches 1 and 2 must be completely identical.
    pd.testing.assert_frame_equal(base_elo.iloc[:2], flipped_elo.iloc[:2])

    # Match 3's pre-match ratings for players 2 and 3 must be unchanged (just swapped).
    assert base_elo.loc[2, "winner_elo_before"] == pytest.approx(
        flipped_elo.loc[2, "loser_elo_before"]
    )
    assert base_elo.loc[2, "loser_elo_before"] == pytest.approx(
        flipped_elo.loc[2, "winner_elo_before"]
    )
    # Match 4's pre-match ratings DO reflect match 3's flipped outcome.
    assert base_elo.loc[3, "loser_elo_before"] != pytest.approx(
        flipped_elo.loc[3, "loser_elo_before"]
    )


def test_compute_elo_inactivity_decay() -> None:
    raw = pd.DataFrame(
        [
            _make_match(
                tourney_id="2020-001",
                tourney_date=date(2020, 1, 6),
                match_num=1,
                winner_id=1,
                loser_id=2,
            ),
            # 1 year + 180 days later -> exactly 1.0 excess year beyond 180-day threshold
            _make_match(
                tourney_id="2021-001",
                tourney_date=date(2021, 7, 5),
                match_num=1,
                winner_id=1,
                loser_id=3,
            ),
            # Same tournament (0 days later) -> must NOT decay a second time
            _make_match(
                tourney_id="2021-001",
                tourney_date=date(2021, 7, 5),
                match_num=2,
                round="R16",
                winner_id=1,
                loser_id=2,
            ),
        ]
    )

    no_decay = compute_elo(raw, config=EloConfig(inactivity_decay_factor=0.0))
    with_decay = compute_elo(
        raw,
        config=EloConfig(inactivity_days_threshold=180, inactivity_decay_factor=0.2),
    )

    p1_after_m1 = float(no_decay.loc[0, "winner_elo_after"])
    # Without decay, player 1 enters match 2 with exact post-m1 rating.
    assert no_decay.loc[1, "winner_elo_before"] == pytest.approx(p1_after_m1)

    # With 20% annual decay beyond 180 days, player 1's pre-match rating moves toward 1500.
    p1_before_m2_decayed = float(with_decay.loc[1, "winner_elo_before"])
    assert 1500.0 < p1_before_m2_decayed < p1_after_m1

    # Match 3 (same tournament date): player 1's pre-match rating equals post-match-2 rating.
    assert with_decay.loc[2, "winner_elo_before"] == pytest.approx(
        with_decay.loc[1, "winner_elo_after"]
    )


def test_compute_elo_handles_empty_and_rejects_invalid_inputs() -> None:
    empty = pd.DataFrame(columns=list(REQUIRED_MATCH_COLUMNS))
    result = compute_elo(empty)
    assert tuple(result.columns) == MATCH_ELO_COLUMNS
    assert result.empty

    with pytest.raises(ValueError, match="Missing required match column"):
        compute_elo(pd.DataFrame({"match_uid": ["atp:2020-001:1"]}))

    dup = pd.DataFrame([_make_match(match_num=1), _make_match(match_num=1)])
    with pytest.raises(ValueError, match="Duplicate match_uid"):
        compute_elo(dup)

    self_match = pd.DataFrame([_make_match(winner_id=7, loser_id=7)])
    with pytest.raises(ValueError, match="Self-match detected"):
        compute_elo(self_match)


def test_metrics_are_symmetric_under_random_player_flip_and_evaluate_baselines() -> None:
    rng = random.Random(42)
    winner_probs = [0.82, 0.50, 0.35, 0.91, 0.64, 0.18]
    winner_targets = [1] * len(winner_probs)

    flipped_targets: list[int] = []
    flipped_probs: list[float] = []
    for p in winner_probs:
        if rng.random() < 0.5:
            flipped_targets.append(1)
            flipped_probs.append(p)
        else:
            flipped_targets.append(0)
            flipped_probs.append(1.0 - p)

    assert binary_log_loss(winner_targets, winner_probs) == pytest.approx(
        binary_log_loss(flipped_targets, flipped_probs)
    )
    assert binary_brier_score(winner_targets, winner_probs) == pytest.approx(
        binary_brier_score(flipped_targets, flipped_probs)
    )
    assert binary_accuracy(winner_targets, winner_probs) == pytest.approx(
        binary_accuracy(flipped_targets, flipped_probs)
    )

    # End-to-end baseline evaluation check on a small synthetic dataset.
    matches = pd.DataFrame(
        [
            _make_match(
                tourney_id="2022-001",
                tourney_date=date(2022, 1, 10),
                match_num=1,
                season=2022,
                winner_id=1,
                loser_id=2,
                winner_rank=5,
                loser_rank=20,
            ),
            _make_match(
                tourney_id="2022-002",
                tourney_date=date(2022, 2, 10),
                match_num=1,
                season=2022,
                winner_id=1,
                loser_id=2,
                winner_rank=4,
                loser_rank=25,
            ),
            # Walkover should be excluded from evaluation counts.
            _make_match(
                tourney_id="2022-003",
                tourney_date=date(2022, 3, 10),
                match_num=1,
                season=2022,
                completion_status="walkover",
                winner_id=2,
                loser_id=1,
                winner_rank=25,
                loser_rank=4,
            ),
        ]
    )
    elo = compute_elo(matches)
    merged = matches.merge(elo, on=["match_uid", "tour", "surface"], how="inner")

    eval_df = evaluate_elo_baselines(
        merged,
        splits=(("val", 2022, 2023),),
    )

    assert eval_df["model"].tolist() == [
        "higher_rank",
        "overall_elo",
        "surface_elo",
        "blended_elo_50",
    ]
    assert eval_df["n_matches"].tolist() == [2, 2, 2, 2]
    # Higher rank won both non-walkover matches -> accuracy 1.0; log_loss/brier NaN for rank.
    rank_row = eval_df.loc[eval_df["model"] == "higher_rank"].iloc[0]
    assert rank_row["accuracy"] == pytest.approx(1.0)
    assert pd.isna(rank_row["log_loss"])
    assert pd.isna(rank_row["brier_score"])

    # Overall Elo: match 1 is 0.5 tie (acc 0.5), match 2 predicts player 1 (>0.5, acc 1.0) -> 0.75.
    overall_row = eval_df.loc[eval_df["model"] == "overall_elo"].iloc[0]
    assert overall_row["accuracy"] == pytest.approx(0.75)
    assert overall_row["log_loss"] < math.log(2.0)
    assert overall_row["brier_score"] < 0.25


# =============================================================================
# PostgreSQL integration tests (skipped cleanly when local DB is unavailable)
# =============================================================================


@pytest.fixture(scope="module")
def db_conn() -> Iterator[psycopg.Connection]:
    """Open a PostgreSQL connection for Elo integration tests, or skip if DB is down."""
    try:
        conn = get_connection()
    except (ValueError, psycopg.OperationalError) as exc:
        pytest.skip(f"PostgreSQL unavailable for Elo integration tests: {exc}")

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.matches')")
            row = cur.fetchone()
            if row is None or row[0] is None:
                pytest.skip("Table `matches` does not exist; run scripts/load_db.py first.")
            cur.execute("SELECT COUNT(*) FROM matches WHERE tour = 'atp'")
            count_row = cur.fetchone()
            if count_row is None or int(count_row[0]) == 0:
                pytest.skip("No ATP matches loaded; run scripts/load_db.py first.")

        apply_schema(conn)
        yield conn
    finally:
        conn.close()


def _has_full_atp_2000_2025(conn: psycopg.Connection) -> bool:
    """Return True if loaded ATP data spans at least seasons 2000 through 2025."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT MIN(season), MAX(season), COUNT(DISTINCT season)
            FROM tournaments
            WHERE tour = 'atp'
            """
        )
        row = cur.fetchone()
    if row is None or row[0] is None:
        return False
    min_season, max_season, distinct_seasons = int(row[0]), int(row[1]), int(row[2])
    return min_season <= 2000 and max_season >= 2025 and distinct_seasons >= 26


def test_compute_and_load_elo_is_idempotent_and_matches_row_parity(
    db_conn: psycopg.Connection,
) -> None:
    first = compute_and_load_elo(db_conn, tour="atp")
    second = compute_and_load_elo(db_conn, tour="atp")

    assert second.rows_affected == 0
    assert first.matches_processed == second.matches_processed

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM matches WHERE tour = 'atp'")
        matches_count = int(cur.fetchone()[0])

        cur.execute("SELECT COUNT(*) FROM match_elo WHERE tour = 'atp'")
        elo_count = int(cur.fetchone()[0])
        assert elo_count == matches_count

        # Verify completion-status update policy matches persisted `elo_updated`.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM match_elo AS e
            JOIN matches AS m ON m.match_uid = e.match_uid
            WHERE e.tour = 'atp'
              AND (
                  (m.completion_status IN ('completed', 'retired') AND NOT e.elo_updated)
                  OR (m.completion_status NOT IN ('completed', 'retired') AND e.elo_updated)
              )
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Verify surface column in `match_elo` stays consistent with `tournaments.surface`.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM match_elo AS e
            JOIN matches AS m ON m.match_uid = e.match_uid
            JOIN tournaments AS t
                ON t.tour = m.tour AND t.tourney_id = m.tourney_id
            WHERE e.tour = 'atp'
              AND e.surface IS DISTINCT FROM t.surface
            """
        )
        assert int(cur.fetchone()[0]) == 0


def test_atp_historical_elo_sanity_and_validation_baselines(
    db_conn: psycopg.Connection,
) -> None:
    """Spot-check ATP historical Elo invariants and baseline validation quality."""
    if not _has_full_atp_2000_2025(db_conn):
        pytest.skip("Full ATP 2000-2025 dataset not loaded.")

    summary = compute_and_load_elo(db_conn, tour="atp")

    # Check validation (2022-2023) baseline performance beats random guessing clearly,
    # and blended surface Elo improves both log loss and Brier score over overall Elo.
    val_eval = summary.evaluation.loc[summary.evaluation["split"] == "val"]
    by_model = val_eval.set_index("model")
    assert float(by_model.loc["overall_elo", "log_loss"]) < 0.65
    assert float(by_model.loc["overall_elo", "brier_score"]) < 0.23
    assert float(by_model.loc["blended_elo_50", "log_loss"]) < float(
        by_model.loc["overall_elo", "log_loss"]
    )
    assert float(by_model.loc["blended_elo_50", "brier_score"]) < float(
        by_model.loc["overall_elo", "brier_score"]
    )

    with db_conn.cursor() as cur:
        # Big Three peak overall Elo should sit comfortably above 2200.
        cur.execute(
            """
            SELECT
                NULLIF(BTRIM(CONCAT_WS(' ', p.name_first, p.name_last)), '') AS player_name,
                MAX(e.winner_elo_after) AS peak_overall_elo
            FROM match_elo AS e
            JOIN matches AS m ON m.match_uid = e.match_uid
            JOIN players AS p
                ON p.tour = m.tour AND p.player_id = m.winner_id
            WHERE e.tour = 'atp'
              AND e.elo_updated
              AND NULLIF(BTRIM(CONCAT_WS(' ', p.name_first, p.name_last)), '') IN (
                  'Roger Federer', 'Rafael Nadal', 'Novak Djokovic'
              )
            GROUP BY 1
            """
        )
        peaks = {str(name): float(peak) for name, peak in cur.fetchall()}
        for legend in ("Roger Federer", "Rafael Nadal", "Novak Djokovic"):
            assert 2200.0 < peaks[legend] < 2600.0

        # Rafael Nadal's peak Clay Elo should clearly exceed his peak Hard and Grass Elo.
        cur.execute(
            """
            SELECT e.surface, MAX(e.winner_surface_elo_after) AS peak_surface_elo
            FROM match_elo AS e
            JOIN matches AS m ON m.match_uid = e.match_uid
            JOIN players AS p
                ON p.tour = m.tour AND p.player_id = m.winner_id
            WHERE e.tour = 'atp'
              AND e.elo_updated
              AND e.surface IN ('Hard', 'Clay', 'Grass')
              AND NULLIF(BTRIM(CONCAT_WS(' ', p.name_first, p.name_last)), '') = 'Rafael Nadal'
            GROUP BY e.surface
            """
        )
        nadal_surfaces = {str(surf): float(val) for surf, val in cur.fetchall()}
        assert nadal_surfaces["Clay"] > nadal_surfaces["Hard"] + 50.0
        assert nadal_surfaces["Clay"] > nadal_surfaces["Grass"] + 50.0
