"""Cached PostgreSQL data loaders for the Streamlit app."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import streamlit as st

from tennis_analytics.analytics import (
    TourOverview,
    fetch_available_tours,
    fetch_head_to_head_matches,
    fetch_head_to_head_summary,
    fetch_player_career_stats,
    fetch_player_directory,
    fetch_player_elo_history,
    fetch_tour_overview,
)
from tennis_analytics.db import get_connection

if TYPE_CHECKING:
    from tennis_analytics.prediction.inference import InferenceContext
    from tennis_analytics.prediction.modeling import TrainedModelArtifact


@st.cache_data(ttl=300, show_spinner=False)
def get_available_tours() -> list[str]:
    """Return available tours from PostgreSQL."""
    with get_connection() as conn:
        return fetch_available_tours(conn)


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


def get_model_artifact_path(tour: str) -> Path:
    """Return the expected default path for a tour's trained ML artifact."""
    from tennis_analytics.prediction.modeling import default_artifact_path

    return default_artifact_path(tour)


@st.cache_resource(show_spinner="Loading trained ML model and player state...")
def get_prediction_resources(
    tour: str,
) -> tuple[TrainedModelArtifact, InferenceContext]:
    """Load and cache the trained model artifact and PostgreSQL `InferenceContext`."""
    from tennis_analytics.prediction.inference import load_inference_context
    from tennis_analytics.prediction.modeling import load_model_artifact

    artifact = load_model_artifact(tour=tour)
    with get_connection() as conn:
        context = load_inference_context(
            conn,
            tour=tour,
            feature_config=artifact.feature_config,
        )
    return artifact, context
