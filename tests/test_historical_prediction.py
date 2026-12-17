"""Unit and PostgreSQL integration tests for `tennis_analytics.prediction.historical`."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg
import pytest

from tennis_analytics.elo import compute_elo
from tennis_analytics.metrics import binary_brier_score, binary_log_loss
from tennis_analytics.prediction.features import (
    ALL_FEATURE_COLUMNS,
    ANTISYMMETRIC_FEATURE_COLUMNS,
    build_feature_dataset,
    fetch_matches_for_features,
)
from tennis_analytics.prediction.historical import (
    classify_evaluation_split,
    predict_match_as_of,
    replay_historical_match,
)
from tennis_analytics.prediction.inference import InferenceContext, PlayerProfile
from tennis_analytics.prediction.modeling import (
    DEFAULT_SPLIT_CONFIG,
    SplitConfig,
    default_artifact_path,
    load_model_artifact,
    train_and_evaluate_models,
)
from tennis_analytics.prediction.state import replay_player_state_tracker


def _make_historical_fixture() -> tuple[pd.DataFrame, InferenceContext, object, object]:
    """Create synthetic multi-season matches with real Elo ratings, profiles, and models."""
    rng = np.random.default_rng(19)
    raw_rows: list[dict[str, object]] = []
    round_seq = ("R32", "R16", "QF", "SF", "F")

    for season in (2021, 2022, 2023):
        base = date(season, 1, 10)
        for t_idx in range(12):
            t_id = f"{season}-{100 + t_idx}"
            t_date = base + timedelta(days=t_idx * 25)
            surf = ("Hard", "Clay", "Grass")[t_idx % 3]
            level = "G" if t_idx % 4 == 0 else ("500" if t_idx % 2 == 0 else "250")
            best_of = 5 if level == "G" else 3
            indoor = "I" if t_idx % 4 == 1 else "O"

            # Create multi-round matches within each tournament so replay tests
            # exercise same-tournament prior rounds (matches/minutes played).
            for m_idx in range(10):
                rnd = round_seq[min(m_idx // 2, len(round_seq) - 1)]
                if m_idx == 9:
                    # Final features Players 1 and 2 on alternating tournaments
                    # after they played earlier rounds in the same event.
                    p_a, p_b = (1, 2) if t_idx % 2 == 0 else (1, 3)
                elif m_idx == 0:
                    p_a, p_b = 1, 7
                elif m_idx == 1:
                    p_a, p_b = 2, 8
                else:
                    p_a = int(rng.integers(1, 11))
                    p_b = int(rng.integers(1, 11))
                    while p_b == p_a:
                        p_b = int(rng.integers(1, 11))

                strength_a = 2000.0 - 45.0 * p_a + (40.0 if surf == "Clay" and p_a == 1 else 0.0)
                strength_b = 2000.0 - 45.0 * p_b + (40.0 if surf == "Clay" and p_b == 1 else 0.0)
                prob_a = 1.0 / (1.0 + 10.0 ** ((strength_b - strength_a) / 400.0))
                w_id, l_id = (p_a, p_b) if rng.random() < prob_a else (p_b, p_a)

                is_walkover = season == 2023 and t_idx == 5 and m_idx == 4
                status = "walkover" if is_walkover else "completed"
                raw_rows.append(
                    {
                        "match_uid": f"atp:{t_id}:{m_idx + 1}",
                        "tour": "atp",
                        "tourney_id": t_id,
                        "tourney_name": f"Event {t_id}",
                        "season": season,
                        "tourney_date": t_date,
                        "match_num": m_idx + 1,
                        "round": rnd,
                        "surface": surf,
                        "indoor": indoor,
                        "tourney_level": level,
                        "best_of": best_of,
                        "draw_size": 128 if level == "G" else 32,
                        "score": "W/O" if is_walkover else "6-4 6-3",
                        "completion_status": status,
                        "minutes": None if is_walkover else float(85 + (m_idx * 7)),
                        "has_stat_anomaly": False,
                        "winner_id": w_id,
                        "loser_id": l_id,
                        "winner_name": f"Player {w_id}",
                        "loser_name": f"Player {l_id}",
                        "winner_rank": float(w_id * 2),
                        "loser_rank": float(l_id * 2),
                        "winner_rank_points": float(5500 - w_id * 350),
                        "loser_rank_points": float(5500 - l_id * 350),
                        "winner_age": 20.0 + (season - 2021) + (w_id % 6),
                        "loser_age": 20.0 + (season - 2021) + (l_id % 6),
                        "winner_height_cm": 182.0 + (w_id % 9),
                        "loser_height_cm": 182.0 + (l_id % 9),
                        "winner_hand": "L" if w_id == 1 else "R",
                        "loser_hand": "L" if l_id == 1 else "R",
                        "w_ace": None if is_walkover else 9,
                        "w_df": None if is_walkover else 2,
                        "w_svpt": None if is_walkover else 80,
                        "w_1st_in": None if is_walkover else 50,
                        "w_1st_won": None if is_walkover else 40,
                        "w_2nd_won": None if is_walkover else 16,
                        "w_bp_saved": None if is_walkover else 3,
                        "w_bp_faced": None if is_walkover else 4,
                        "l_ace": None if is_walkover else 4,
                        "l_df": None if is_walkover else 4,
                        "l_svpt": None if is_walkover else 80,
                        "l_1st_in": None if is_walkover else 45,
                        "l_1st_won": None if is_walkover else 28,
                        "l_2nd_won": None if is_walkover else 14,
                        "l_bp_saved": None if is_walkover else 2,
                        "l_bp_faced": None if is_walkover else 6,
                    }
                )

    raw_df = pd.DataFrame(raw_rows)
    elo_df = compute_elo(raw_df)
    elo_cols = [c for c in elo_df.columns if c not in ("tour", "surface")]
    full_df = raw_df.merge(elo_df[elo_cols], on="match_uid", how="inner")

    ds = build_feature_dataset(full_df, seed=42)
    tracker = replay_player_state_tracker(full_df)

    split_cfg = SplitConfig(
        train_start=2021,
        train_end=2021,
        val_start=2022,
        val_end=2022,
        test_start=2023,
        test_end=2023,
    )
    lr_run = train_and_evaluate_models(
        ds,
        split_config=split_cfg,
        select_model="logistic_regression",
        logistic_c_grid=(0.25,),
        lgbm_candidates=({"num_leaves": 7, "max_depth": 3, "min_child_samples": 10, "learning_rate": 0.05},),
        lgbm_n_estimators=25,
        lgbm_early_stopping_rounds=10,
        n_jobs=1,
    )
    lgb_run = train_and_evaluate_models(
        ds,
        split_config=split_cfg,
        select_model="lightgbm",
        logistic_c_grid=(0.25,),
        lgbm_candidates=({"num_leaves": 7, "max_depth": 3, "min_child_samples": 5, "learning_rate": 0.1},),
        lgbm_n_estimators=35,
        lgbm_early_stopping_rounds=15,
        n_jobs=1,
    )

    players_by_id: dict[int, PlayerProfile] = {}
    name_to_ids: dict[str, list[int]] = {}
    for pid in range(1, 11):
        name = f"Player {pid}"
        players_by_id[pid] = PlayerProfile(
            player_id=pid,
            full_name=name,
            hand="L" if pid == 1 else "R",
            birth_date=date(2001 - (pid % 6), 1, 10),
            height_cm=182.0 + (pid % 9),
            ioc="ESP",
            overall_elo=1500.0,
            matches_played=50,
            surface_elos={},
            surface_matches={},
        )
        name_to_ids.setdefault(name.lower(), []).append(pid)

    ctx = InferenceContext(
        tour="atp",
        players_by_id=players_by_id,
        name_to_ids=name_to_ids,
        tracker=tracker,
        latest_tourney_date=date(2023, 12, 1),
    )
    return full_df, ctx, lr_run.artifact, lgb_run.artifact


def test_classify_evaluation_split() -> None:
    assert classify_evaluation_split(2000, DEFAULT_SPLIT_CONFIG) == "burn_in"
    assert classify_evaluation_split(2001, DEFAULT_SPLIT_CONFIG) == "burn_in"
    assert classify_evaluation_split(2002, DEFAULT_SPLIT_CONFIG) == "train"
    assert classify_evaluation_split(2021, DEFAULT_SPLIT_CONFIG) == "train"
    assert classify_evaluation_split(2022, DEFAULT_SPLIT_CONFIG) == "val"
    assert classify_evaluation_split(2023, DEFAULT_SPLIT_CONFIG) == "val"
    assert classify_evaluation_split(2024, DEFAULT_SPLIT_CONFIG) == "test"
    assert classify_evaluation_split(2026, DEFAULT_SPLIT_CONFIG) == "test"
    assert classify_evaluation_split(2027, DEFAULT_SPLIT_CONFIG) == "post_test"

    gap_cfg = SplitConfig(
        train_start=2010, train_end=2015, val_start=2017, val_end=2018, test_start=2020, test_end=2022
    )
    assert classify_evaluation_split(2016, gap_cfg) == "gap"
    assert classify_evaluation_split(2019, gap_cfg) == "gap"


def test_predict_match_as_of_zero_future_leakage_and_symmetry() -> None:
    full_df, ctx, lr_artifact, lgb_artifact = _make_historical_fixture()
    cutoff = date(2022, 6, 1)

    # Corrupt all rows on or after `cutoff` AND inject a brand-new match on `cutoff` itself.
    mutated = full_df.copy()
    future_mask = mutated["tourney_date"] >= cutoff
    assert future_mask.any()
    mutated.loc[future_mask, "winner_id"], mutated.loc[future_mask, "loser_id"] = (
        mutated.loc[future_mask, "loser_id"].to_numpy(),
        mutated.loc[future_mask, "winner_id"].to_numpy(),
    )
    mutated.loc[future_mask, "winner_elo_after"] = 9999.0
    mutated.loc[future_mask, "loser_elo_after"] = 100.0
    mutated.loc[future_mask, "winner_rank"] = 999.0
    mutated.loc[future_mask, "loser_rank"] = 999.0

    same_day_row = full_df.iloc[0].to_dict()
    same_day_row.update(
        {
            "match_uid": "atp:2022-999:1",
            "tourney_id": "2022-999",
            "season": 2022,
            "tourney_date": cutoff,
            "winner_id": 9,
            "loser_id": 1,
            "winner_elo_after": 3000.0,
            "loser_elo_after": 900.0,
        }
    )
    mutated = pd.concat([mutated, pd.DataFrame([same_day_row])], ignore_index=True)

    for artifact in (lr_artifact, lgb_artifact):
        res_clean = predict_match_as_of(
            "Player 1",
            "Player 9",
            cutoff,
            surface="Clay",
            tourney_level="G",
            best_of=5,
            indoor="O",
            players_context=ctx,
            matches_df=full_df,
            artifact=artifact,
        )
        res_mutated = predict_match_as_of(
            "Player 1",
            "Player 9",
            cutoff,
            surface="Clay",
            tourney_level="G",
            best_of=5,
            indoor="O",
            players_context=ctx,
            matches_df=mutated,
            artifact=artifact,
        )
        res_swapped = predict_match_as_of(
            "Player 9",
            "Player 1",
            cutoff,
            surface="Clay",
            tourney_level="G",
            best_of=5,
            indoor="O",
            players_context=ctx,
            matches_df=full_df,
            artifact=artifact,
        )

        # Strict zero future leakage: mutating on/after `cutoff` changes nothing.
        assert res_clean.prediction.p_player_a_win == pytest.approx(
            res_mutated.prediction.p_player_a_win, abs=1e-15
        )
        assert res_clean.prediction.blended_elo_prob_a == pytest.approx(
            res_mutated.prediction.blended_elo_prob_a, abs=1e-15
        )
        assert res_clean.player_a_matches_before == res_mutated.player_a_matches_before
        assert res_clean.player_b_matches_before == res_mutated.player_b_matches_before
        assert res_clean.prediction.h2h_a_wins == res_mutated.prediction.h2h_a_wins
        assert res_clean.prediction.h2h_b_wins == res_mutated.prediction.h2h_b_wins
        assert res_clean.evaluation_split == "val"
        assert res_clean.player_a_last_match_date is not None
        assert res_clean.player_a_last_match_date < cutoff

        # Exact swap symmetry.
        assert (
            res_clean.prediction.p_player_a_win + res_swapped.prediction.p_player_a_win
            == pytest.approx(1.0, abs=1e-12)
        )
        assert (
            res_clean.prediction.blended_elo_prob_a
            + res_swapped.prediction.blended_elo_prob_a
            == pytest.approx(1.0, abs=1e-12)
        )

    # Pre-debut cold-start check before any matches exist.
    cold = predict_match_as_of(
        "Player 1",
        "Player 2",
        date(2020, 1, 1),
        surface="Hard",
        players_context=ctx,
        matches_df=full_df,
        artifact=lgb_artifact,
    )
    assert cold.prior_matches_replayed == 0
    assert cold.player_a_matches_before == 0
    assert cold.player_b_matches_before == 0
    assert cold.player_a_surface_matches_before == 0
    assert cold.prediction.player_a_overall_elo == 1500.0
    assert cold.prediction.player_b_overall_elo == 1500.0
    assert cold.prediction.player_a_surface_elo == 1500.0
    assert cold.player_a_last_match_date is None
    assert cold.evaluation_split == "burn_in"


def test_predict_match_as_of_pair_subset_matches_full_replay() -> None:
    full_df, ctx, _, lgb_artifact = _make_historical_fixture()
    cutoff = date(2023, 5, 1)

    pair_df = full_df.loc[
        full_df["winner_id"].isin({1, 2}) | full_df["loser_id"].isin({1, 2})
    ].copy()
    assert len(pair_df) < len(full_df)

    res_full = predict_match_as_of(
        1, 2, cutoff, surface="Hard", tourney_level="500", players_context=ctx, matches_df=full_df, artifact=lgb_artifact
    )
    res_pair = predict_match_as_of(
        1, 2, cutoff, surface="Hard", tourney_level="500", players_context=ctx, matches_df=pair_df, artifact=lgb_artifact
    )

    assert res_full.prediction.p_player_a_win == pytest.approx(
        res_pair.prediction.p_player_a_win, abs=1e-15
    )
    for col in ALL_FEATURE_COLUMNS:
        v1 = res_full.prediction.features[col]
        v2 = res_pair.prediction.features[col]
        if math.isnan(v1) and math.isnan(v2):
            continue
        assert v1 == pytest.approx(v2, abs=1e-15), f"Feature mismatch on {col}"


def test_replay_historical_match_exact_parity_with_feature_dataset() -> None:
    full_df, _, lr_artifact, lgb_artifact = _make_historical_fixture()
    dataset = build_feature_dataset(full_df, seed=42)

    # Pick a 2023 tournament Final where both finalists played earlier rounds in the same event.
    target_uid = "atp:2023-106:10"
    ds_row = dataset.loc[dataset["match_uid"] == target_uid].iloc[0]
    p1_id = int(ds_row["p1_id"])

    for artifact in (lr_artifact, lgb_artifact):
        # Replay from p1's exact orientation in `build_feature_dataset`.
        replay_p1 = replay_historical_match(
            target_uid,
            perspective_player=p1_id,
            matches_df=full_df,
            artifact=artifact,
        )
        replay_other = replay_historical_match(
            target_uid,
            perspective_player=int(ds_row["p2_id"]),
            matches_df=full_df,
            artifact=artifact,
        )

        # Bit-for-bit parity on all 39 features and predicted probability.
        for col in ALL_FEATURE_COLUMNS:
            expected_val = float(ds_row[col])
            actual_val = replay_p1.prediction.features[col]
            if math.isnan(expected_val) and math.isnan(actual_val):
                continue
            assert actual_val == pytest.approx(expected_val, abs=1e-12), f"Parity failed on {col}"

        expected_prob = float(artifact.estimator.predict_proba_p1(pd.DataFrame([ds_row]))[0])
        assert replay_p1.prediction.p_player_a_win == pytest.approx(expected_prob, abs=1e-12)

        # Exact swap symmetry & perspective-invariant verification metrics.
        assert (
            replay_p1.prediction.p_player_a_win + replay_other.prediction.p_player_a_win
            == pytest.approx(1.0, abs=1e-12)
        )
        assert replay_p1.ml_prob_actual_winner == pytest.approx(
            replay_other.ml_prob_actual_winner, abs=1e-12
        )
        assert replay_p1.ml_log_loss == pytest.approx(
            binary_log_loss([1], [replay_p1.ml_prob_actual_winner]), abs=1e-12
        )
        assert replay_p1.ml_brier_score == pytest.approx(
            binary_brier_score([1], [replay_p1.ml_prob_actual_winner]), abs=1e-12
        )
        assert replay_p1.evaluation_split == "test"
        assert replay_p1.is_rated_match is True
        # Earlier rounds in the same tournament were replayed before the Final.
        assert replay_p1.player_a_tourney_matches_played >= 1
        assert replay_p1.player_b_tourney_matches_played >= 1
        assert replay_p1.player_a_tourney_minutes_played > 0.0

        # Antisymmetric features negate on perspective swap.
        for col in ANTISYMMETRIC_FEATURE_COLUMNS:
            v1 = replay_p1.prediction.features[col]
            v2 = replay_other.prediction.features[col]
            if math.isnan(v1) and math.isnan(v2):
                continue
            assert v1 == pytest.approx(-v2, abs=1e-12)

    # Walkover replay flags unrated match cleanly.
    wo_replay = replay_historical_match(
        "atp:2023-105:5",
        matches_df=full_df,
        artifact=lgb_artifact,
    )
    assert wo_replay.completion_status == "walkover"
    assert wo_replay.is_rated_match is False

    # Validation errors.
    with pytest.raises(ValueError, match="not found"):
        replay_historical_match("atp:9999-999:1", matches_df=full_df, artifact=lgb_artifact)
    with pytest.raises(ValueError, match="did not play"):
        replay_historical_match(
            target_uid, perspective_player=999, matches_df=full_df, artifact=lgb_artifact
        )


# =============================================================================
# PostgreSQL + trained artifact integration tests (skipped if DB/artifact absent)
# =============================================================================


def test_live_db_predict_match_as_of_historical_sanity(
    pg_elo_conn: psycopg.Connection,
) -> None:
    artifact_file = default_artifact_path("atp")
    if not artifact_file.exists():
        pytest.skip(f"Trained artifact not found at {artifact_file}; run scripts/train_model.py first.")
    artifact = load_model_artifact(artifact_file)

    # Pre-Roland Garros 2008: Nadal vs Federer on Clay Bo5.
    rg_2008 = predict_match_as_of(
        "Rafael Nadal",
        "Roger Federer",
        date(2008, 5, 25),
        surface="Clay",
        tourney_level="G",
        best_of=5,
        indoor="O",
        conn=pg_elo_conn,
        artifact=artifact,
    )
    rg_2008_rev = predict_match_as_of(
        "Roger Federer",
        "Rafael Nadal",
        date(2008, 5, 25),
        surface="Clay",
        tourney_level="G",
        best_of=5,
        indoor="O",
        conn=pg_elo_conn,
        artifact=artifact,
    )

    assert rg_2008.prediction.p_player_a_win + rg_2008_rev.prediction.p_player_a_win == pytest.approx(
        1.0, abs=1e-12
    )
    assert rg_2008.evaluation_split == "train"
    # Historical ages in May 2008: Nadal ~21.97, Federer ~26.79.
    assert rg_2008.player_a_age is not None and 21.5 < rg_2008.player_a_age < 22.5
    assert rg_2008.player_b_age is not None and 26.3 < rg_2008.player_b_age < 27.3
    # Historical H2H before RG 2008 was 10-6 (far less than career 24-16).
    assert rg_2008.prediction.h2h_a_wins + rg_2008.prediction.h2h_b_wins < 20
    # Nadal strongly favored over Federer on Clay entering RG 2008.
    assert rg_2008.prediction.p_player_a_win > 0.60


def test_live_db_replay_real_unseen_test_match_parity(
    pg_elo_conn: psycopg.Connection,
) -> None:
    artifact_file = default_artifact_path("atp")
    if not artifact_file.exists():
        pytest.skip(f"Trained artifact not found at {artifact_file}; run scripts/train_model.py first.")
    artifact = load_model_artifact(artifact_file)

    with pg_elo_conn.cursor() as cur:
        cur.execute(
            """
            SELECT m.match_uid
            FROM matches AS m
            JOIN tournaments AS t
                ON t.tour = m.tour AND t.tourney_id = m.tourney_id
            WHERE m.tour = 'atp'
              AND t.season >= 2024
              AND t.tourney_level = 'G'
              AND m.round = 'F'
              AND m.completion_status = 'completed'
            ORDER BY t.tourney_date DESC
            LIMIT 1
            """
        )
        row = cur.fetchone()
    if row is None:
        pytest.skip("No completed >=2024 Grand Slam Final found in database.")
    match_uid = str(row[0])

    replay_w = replay_historical_match(match_uid, conn=pg_elo_conn, artifact=artifact)
    replay_l = replay_historical_match(
        match_uid,
        perspective_player=replay_w.loser_id,
        conn=pg_elo_conn,
        artifact=artifact,
    )

    assert replay_w.evaluation_split == "test"
    assert replay_w.is_rated_match is True
    assert replay_w.player_a_tourney_matches_played >= 5
    assert replay_w.player_b_tourney_matches_played >= 5
    assert replay_w.prediction.p_player_a_win + replay_l.prediction.p_player_a_win == pytest.approx(
        1.0, abs=1e-12
    )

    # Verify bit-for-bit feature parity against the full-tour `build_feature_dataset` pipeline.
    all_matches = fetch_matches_for_features(pg_elo_conn, tour="atp")
    full_ds = build_feature_dataset(all_matches, config=artifact.feature_config, seed=artifact.seed)
    ds_row = full_ds.loc[full_ds["match_uid"] == match_uid].iloc[0]
    replay_oriented = replay_w if int(ds_row["p1_id"]) == replay_w.winner_id else replay_l

    for col in ALL_FEATURE_COLUMNS:
        expected_val = float(ds_row[col])
        actual_val = replay_oriented.prediction.features[col]
        if math.isnan(expected_val) and math.isnan(actual_val):
            continue
        assert actual_val == pytest.approx(expected_val, abs=1e-12), f"DB parity mismatch on {col}"
