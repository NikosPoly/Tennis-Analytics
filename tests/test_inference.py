"""Unit and PostgreSQL integration tests for `tennis_analytics.prediction.inference`."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg
import pytest

from tennis_analytics.prediction.features import build_feature_dataset
from tennis_analytics.prediction.inference import (
    InferenceContext,
    PlayerProfile,
    load_inference_context,
    normalize_indoor,
    normalize_surface,
    predict_match,
    replay_player_state_tracker,
)
from tennis_analytics.prediction.modeling import (
    SplitConfig,
    default_artifact_path,
    load_model_artifact,
    train_and_evaluate_models,
)


def _make_in_memory_fixture() -> tuple[InferenceContext, object, object]:
    """Create a synthetic in-memory InferenceContext plus fitted Logistic & LightGBM artifacts."""
    rng = np.random.default_rng(7)
    rows: list[dict[str, object]] = []
    for season in (2021, 2022, 2023):
        base = date(season, 1, 10)
        for i in range(120):
            p_a = int(rng.integers(1, 11))
            p_b = int(rng.integers(1, 11))
            while p_b == p_a:
                p_b = int(rng.integers(1, 11))
            # Player 1 is strongest, Player 10 weakest.
            elo_a = 1950.0 - 40.0 * p_a
            elo_b = 1950.0 - 40.0 * p_b
            prob_a = 1.0 / (1.0 + 10.0 ** ((elo_b - elo_a) / 400.0))
            w_id, l_id = (p_a, p_b) if rng.random() < prob_a else (p_b, p_a)
            w_elo, l_elo = (elo_a, elo_b) if w_id == p_a else (elo_b, elo_a)
            t_id = f"{season}-{100 + (i // 10)}"
            surf = ("Hard", "Clay", "Grass")[i % 3]
            rows.append(
                {
                    "match_uid": f"atp:{t_id}:{i + 1}",
                    "tour": "atp",
                    "tourney_id": t_id,
                    "season": season,
                    "tourney_date": base + timedelta(days=int((i // 10) * 14)),
                    "match_num": i + 1,
                    "round": "R32",
                    "surface": surf,
                    "indoor": "I" if i % 4 == 0 else "O",
                    "tourney_level": "G" if i % 6 == 0 else ("500" if i % 2 == 0 else "250"),
                    "best_of": 5 if i % 6 == 0 else 3,
                    "draw_size": 32,
                    "completion_status": "completed",
                    "minutes": 95.0,
                    "has_stat_anomaly": False,
                    "winner_id": w_id,
                    "loser_id": l_id,
                    "winner_elo_before": w_elo,
                    "loser_elo_before": l_elo,
                    "winner_matches_before": 40 + i,
                    "loser_matches_before": 40 + i,
                    "winner_surface_elo_before": w_elo + (30.0 if surf == "Clay" and w_id == 1 else 0.0),
                    "loser_surface_elo_before": l_elo,
                    "winner_surface_matches_before": 15 + (i // 3),
                    "loser_surface_matches_before": 15 + (i // 3),
                    "winner_rank": float(w_id * 2),
                    "loser_rank": float(l_id * 2),
                    "winner_rank_points": float(5000 - w_id * 300),
                    "loser_rank_points": float(5000 - l_id * 300),
                    "winner_age": 22.0 + (w_id % 7),
                    "loser_age": 22.0 + (l_id % 7),
                    "winner_height_cm": 182.0 + (w_id % 10),
                    "loser_height_cm": 182.0 + (l_id % 10),
                    "winner_hand": "L" if w_id == 1 else "R",
                    "loser_hand": "L" if l_id == 1 else "R",
                    "w_ace": 9,
                    "w_df": 2,
                    "w_svpt": 80,
                    "w_1st_in": 50,
                    "w_1st_won": 40,
                    "w_2nd_won": 16,
                    "w_bp_saved": 3,
                    "w_bp_faced": 4,
                    "l_ace": 4,
                    "l_df": 4,
                    "l_svpt": 80,
                    "l_1st_in": 45,
                    "l_1st_won": 28,
                    "l_2nd_won": 14,
                    "l_bp_saved": 2,
                    "l_bp_faced": 6,
                }
            )

    raw_df = pd.DataFrame(rows)
    ds = build_feature_dataset(raw_df, seed=42)
    tracker = replay_player_state_tracker(raw_df)

    split_cfg = SplitConfig(
        train_start=2021, train_end=2021, val_start=2022, val_end=2022, test_start=2023, test_end=2023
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
        lgbm_n_estimators=40,
        lgbm_early_stopping_rounds=20,
        n_jobs=1,
    )

    players_by_id: dict[int, PlayerProfile] = {}
    name_to_ids: dict[str, list[int]] = {}
    for pid in range(1, 11):
        name = f"Player {pid}"
        base_elo = 1950.0 - 40.0 * pid
        players_by_id[pid] = PlayerProfile(
            player_id=pid,
            full_name=name,
            hand="L" if pid == 1 else "R",
            birth_date=date(2001 - (pid % 7), 5, 1),
            height_cm=182.0 + (pid % 10),
            ioc="ESP",
            overall_elo=base_elo,
            matches_played=80,
            surface_elos={"Hard": base_elo, "Clay": base_elo + (40.0 if pid == 1 else 0.0), "Grass": base_elo},
            surface_matches={"Hard": 35, "Clay": 25, "Grass": 20},
        )
        name_to_ids.setdefault(name.lower(), []).append(pid)

    # Add a duplicate-name pair to test ambiguity handling.
    for dup_pid in (101, 102):
        players_by_id[dup_pid] = PlayerProfile(
            player_id=dup_pid,
            full_name="Alex Smith",
            hand="R",
            birth_date=date(1999, 1, 1),
            height_cm=185.0,
            ioc="USA",
            overall_elo=1500.0,
            matches_played=10,
            surface_elos={},
            surface_matches={},
        )
        name_to_ids.setdefault("alex smith", []).append(dup_pid)

    ctx = InferenceContext(
        tour="atp",
        players_by_id=players_by_id,
        name_to_ids=name_to_ids,
        tracker=tracker,
        latest_tourney_date=date(2023, 6, 1),
    )
    return ctx, lr_run.artifact, lgb_run.artifact


def test_predict_match_order_symmetry_and_drivers() -> None:
    ctx, lr_artifact, lgb_artifact = _make_in_memory_fixture()

    for artifact in (lr_artifact, lgb_artifact):
        pred_ab = predict_match(
            "player 1",
            "Player 9",
            surface="clay",
            tourney_level="g",
            best_of=5,
            context=ctx,
            artifact=artifact,
        )
        pred_ba = predict_match(
            9,
            1,
            surface="Clay",
            tourney_level="G",
            best_of=5,
            context=ctx,
            artifact=artifact,
        )

        # Exact order symmetry for probabilities and Elo baselines.
        assert pred_ab.p_player_a_win + pred_ba.p_player_a_win == pytest.approx(1.0, abs=1e-12)
        assert pred_ab.p_player_a_win == pytest.approx(pred_ba.p_player_b_win, abs=1e-12)
        assert pred_ab.blended_elo_prob_a + pred_ba.blended_elo_prob_a == pytest.approx(1.0, abs=1e-12)

        # Stronger player (Player 1) should clearly be favored over weaker Player 9.
        assert pred_ab.p_player_a_win > 0.65
        assert pred_ab.surface == "Clay"
        assert pred_ab.tourney_level == "G"
        assert len(pred_ab.top_drivers) > 0

        # Drivers negate symmetrically on swap.
        drivers_ab = {d.feature: d.contribution for d in pred_ab.top_drivers}
        drivers_ba = {d.feature: d.contribution for d in pred_ba.top_drivers}
        for feat, val in drivers_ab.items():
            if feat in drivers_ba:
                assert val == pytest.approx(-drivers_ba[feat], abs=1e-12)


def test_player_resolution_and_validation_errors() -> None:
    ctx, lr_artifact, _ = _make_in_memory_fixture()

    with pytest.raises(ValueError, match="against themselves"):
        predict_match("Player 1", 1, context=ctx, artifact=lr_artifact)

    with pytest.raises(ValueError, match="Ambiguous player name"):
        predict_match("Alex Smith", "Player 1", context=ctx, artifact=lr_artifact)

    with pytest.raises(ValueError, match="not found"):
        predict_match("Nonexistent Player", "Player 1", context=ctx, artifact=lr_artifact)

    with pytest.raises(ValueError, match="Unsupported surface"):
        normalize_surface("Ice")
    with pytest.raises(ValueError, match="Unsupported indoor"):
        normalize_indoor("Roof")
    assert normalize_indoor("indoor") == "I"
    assert normalize_indoor("outdoor") == "O"
    assert normalize_indoor(None) is None

    # Curated 500/250 levels and indoor context preserve exact order symmetry.
    pred_in = predict_match(
        "Player 1", "Player 9", surface="Hard", tourney_level="500", indoor="indoor", context=ctx, artifact=lr_artifact
    )
    pred_in_rev = predict_match(
        "Player 9", "Player 1", surface="Hard", tourney_level="500", indoor="I", context=ctx, artifact=lr_artifact
    )
    assert pred_in.indoor == "I"
    assert pred_in.tourney_level == "500"
    assert pred_in.features["indoor_code"] == 1.0
    assert pred_in.features["tourney_level_code"] == 3.0
    assert pred_in.p_player_a_win + pred_in_rev.p_player_a_win == pytest.approx(1.0, abs=1e-12)


# =============================================================================
# PostgreSQL + trained artifact integration test (skipped if DB/artifact absent)
# =============================================================================


def test_live_atp_predict_match_sanity(pg_elo_conn: psycopg.Connection) -> None:
    artifact_file = default_artifact_path("atp")
    if not artifact_file.exists():
        pytest.skip(f"Trained artifact not found at {artifact_file}; run scripts/train_model.py first.")

    artifact = load_model_artifact(artifact_file)
    ctx = load_inference_context(pg_elo_conn, tour="atp", feature_config=artifact.feature_config)

    # Sinner vs Alcaraz symmetry check on Hard Bo5.
    ab = predict_match(
        "Jannik Sinner",
        "Carlos Alcaraz",
        surface="Hard",
        tourney_level="G",
        best_of=5,
        context=ctx,
        artifact=artifact,
    )
    ba = predict_match(
        "Carlos Alcaraz",
        "Jannik Sinner",
        surface="Hard",
        tourney_level="G",
        best_of=5,
        context=ctx,
        artifact=artifact,
    )
    assert ab.p_player_a_win + ba.p_player_a_win == pytest.approx(1.0, abs=1e-12)
    assert 0.05 < ab.p_player_a_win < 0.95
    assert ab.player_a_overall_elo > 2000.0
    assert ab.player_b_overall_elo > 2000.0
    assert len(ab.top_drivers) > 0

    # Historical surface sanity: Rafael Nadal should have a higher win probability
    # against Roger Federer on Clay than on Grass.
    nadal_clay = predict_match(
        "Rafael Nadal",
        "Roger Federer",
        surface="Clay",
        tourney_level="G",
        best_of=5,
        context=ctx,
        artifact=artifact,
    )
    nadal_grass = predict_match(
        "Rafael Nadal",
        "Roger Federer",
        surface="Grass",
        tourney_level="G",
        best_of=5,
        context=ctx,
        artifact=artifact,
    )
    assert nadal_clay.p_player_a_win > nadal_grass.p_player_a_win + 0.10
