"""Cached PostgreSQL data loaders for the Streamlit app."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import streamlit as st

from tennis_analytics.analytics import (
    MatchFilterOptions,
    TourOverview,
    fetch_available_seasons,
    fetch_available_tours,
    fetch_head_to_head_matches,
    fetch_head_to_head_summary,
    fetch_match_catalog,
    fetch_match_filter_options,
    fetch_player_career_stats,
    fetch_player_directory,
    fetch_player_elo_history,
    fetch_tour_overview,
)
from tennis_analytics.db import get_connection

if TYPE_CHECKING:
    from tennis_analytics.prediction.historical import (
        HistoricalMatchupPrediction,
        MatchReplayResult,
    )
    from tennis_analytics.prediction.inference import InferenceContext
    from tennis_analytics.prediction.modeling import TrainedModelArtifact


@st.cache_data(ttl=300, show_spinner=False)
def get_available_tours() -> list[str]:
    """Return available tours from PostgreSQL."""
    with get_connection() as conn:
        return fetch_available_tours(conn)


@st.cache_data(ttl=300, show_spinner=False)
def get_available_seasons(tour: str) -> list[int]:
    """Return available seasons for `tour`, ordered most-recent first."""
    with get_connection() as conn:
        return fetch_available_seasons(conn, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_tour_overview(tour: str) -> TourOverview:
    """Return high-level dataset stats for the selected tour."""
    with get_connection() as conn:
        return fetch_tour_overview(conn, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_player_directory(tour: str, min_matches: int = 1) -> pd.DataFrame:
    """Return active players with career totals and current/peak Elo."""
    with get_connection() as conn:
        return fetch_player_directory(conn, tour=tour, min_matches=min_matches)


@st.cache_data(ttl=300, show_spinner=False)
def get_player_career_stats(tour: str, player_id: int) -> pd.DataFrame:
    """Return overall and per-surface career stats for one player."""
    with get_connection() as conn:
        return fetch_player_career_stats(conn, player_id, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_player_elo_history(tour: str, player_id: int) -> pd.DataFrame:
    """Return chronological Elo and match history for one player."""
    with get_connection() as conn:
        return fetch_player_elo_history(conn, player_id, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_head_to_head_summary(
    tour: str,
    player_a_id: int,
    player_b_id: int,
) -> pd.DataFrame:
    """Return overall and per-surface H2H summary oriented to (player_a_id, player_b_id)."""
    with get_connection() as conn:
        return fetch_head_to_head_summary(conn, player_a_id, player_b_id, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_head_to_head_matches(
    tour: str,
    player_a_id: int,
    player_b_id: int,
) -> pd.DataFrame:
    """Return chronological H2H match log oriented to (player_a_id, player_b_id)."""
    with get_connection() as conn:
        return fetch_head_to_head_matches(conn, player_a_id, player_b_id, tour=tour)


@st.cache_data(ttl=300, show_spinner=False)
def get_match_filter_options(
    tour: str,
    *,
    season: int | None = None,
    tourney_level: str | None = None,
    surface: str | None = None,
    tourney_name: str | None = None,
    round_name: str | None = None,
    player_id: int | None = None,
    opponent_id: int | None = None,
) -> MatchFilterOptions:
    """Return exact match count and valid cascading dropdown options for current filters."""
    with get_connection() as conn:
        return fetch_match_filter_options(
            conn,
            tour=tour,
            season=season,
            tourney_level=tourney_level,
            surface=surface,
            tourney_name=tourney_name,
            round_name=round_name,
            player_id=player_id,
            opponent_id=opponent_id,
        )


@st.cache_data(ttl=300, show_spinner=False)
def get_match_catalog(
    tour: str,
    *,
    season: int | None = None,
    tourney_level: str | None = None,
    surface: str | None = None,
    tourney_name: str | None = None,
    round_name: str | None = None,
    player_id: int | None = None,
    opponent_id: int | None = None,
    search_query: str | None = None,
    limit: int = 500,
) -> pd.DataFrame:
    """Return filtered replayable matches from PostgreSQL."""
    with get_connection() as conn:
        return fetch_match_catalog(
            conn,
            tour=tour,
            season=season,
            tourney_level=tourney_level,
            surface=surface,
            tourney_name=tourney_name,
            round_name=round_name,
            player_id=player_id,
            opponent_id=opponent_id,
            search_query=search_query,
            limit=limit,
        )


def get_model_artifact_path(tour: str) -> Path:
    """Return the expected default path for a tour's trained ML artifact."""
    from tennis_analytics.prediction.modeling import default_artifact_path

    return default_artifact_path(tour)


@st.cache_resource(show_spinner="Loading trained ML model...")
def get_model_artifact(tour: str) -> TrainedModelArtifact:
    """Load and cache the trained ML model artifact for `tour`."""
    from tennis_analytics.prediction.modeling import load_model_artifact

    return load_model_artifact(tour=tour)


@st.cache_resource(show_spinner="Loading player profiles...")
def get_player_profiles_context(tour: str) -> InferenceContext:
    """Load and cache a lightweight `InferenceContext` with static player profiles for fast lookup."""
    from tennis_analytics.prediction.inference import (
        InferenceContext,
        load_player_profiles,
    )
    from tennis_analytics.prediction.state import PlayerStateTracker

    with get_connection() as conn:
        players_by_id, name_to_ids = load_player_profiles(conn, tour=tour)
    return InferenceContext(
        tour=tour,
        players_by_id=players_by_id,
        name_to_ids=name_to_ids,
        tracker=PlayerStateTracker(),
        latest_tourney_date=date.today(),
    )


@st.cache_resource(show_spinner="Loading trained ML model and player state...")
def get_prediction_resources(
    tour: str,
) -> tuple[TrainedModelArtifact, InferenceContext]:
    """Load and cache the trained model artifact and full PostgreSQL `InferenceContext`."""
    from tennis_analytics.prediction.inference import load_inference_context

    artifact = get_model_artifact(tour)
    with get_connection() as conn:
        context = load_inference_context(
            conn,
            tour=tour,
            feature_config=artifact.feature_config,
        )
    return artifact, context


@st.cache_data(ttl=300, show_spinner=False)
def get_matchup_prediction_as_of(
    tour: str,
    player_a_id: int,
    player_b_id: int,
    as_of_date: date,
    surface: str | None,
    tourney_level: str | None,
    best_of: int,
    indoor: str | None,
    top_k_drivers: int = 15,
) -> HistoricalMatchupPrediction:
    """Run a cached, strictly pre-date matchup prediction for `(player_a_id, player_b_id)`."""
    from tennis_analytics.prediction.historical import predict_match_as_of

    artifact = get_model_artifact(tour)
    profiles_ctx = get_player_profiles_context(tour)
    with get_connection() as conn:
        return predict_match_as_of(
            player_a_id,
            player_b_id,
            as_of_date,
            surface=surface,
            tourney_level=tourney_level,
            best_of=best_of,
            indoor=indoor,
            tour=tour,
            top_k_drivers=top_k_drivers,
            conn=conn,
            players_context=profiles_ctx,
            artifact=artifact,
        )


@st.cache_data(ttl=300, show_spinner=False)
def get_match_replay(
    tour: str,
    match_uid: str,
    perspective_player_id: int | None = None,
    top_k_drivers: int = 15,
) -> MatchReplayResult:
    """Run a cached, strictly pre-match replay for an actual played match."""
    from tennis_analytics.prediction.historical import replay_historical_match

    artifact = get_model_artifact(tour)
    with get_connection() as conn:
        return replay_historical_match(
            match_uid,
            perspective_player=perspective_player_id,
            top_k_drivers=top_k_drivers,
            conn=conn,
            artifact=artifact,
        )
