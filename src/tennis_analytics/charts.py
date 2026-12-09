"""Reusable Plotly chart builders for the Tennis Analytics Streamlit app.

All functions are pure (DataFrames / MatchPrediction in -> plotly Figure out)
so they can be tested cleanly and reused from both Streamlit and notebooks.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import pandas as pd
import plotly.graph_objects as go

from tennis_analytics.analytics import SERVE_RETURN_METRICS, format_feature_label
from tennis_analytics.prediction.inference import MatchPrediction

PLAYER_A_COLOR = "#2563EB"  # Royal blue
PLAYER_B_COLOR = "#EA580C"  # Clay orange

SURFACE_COLORS: dict[str, str] = {
    "Overall": "#1D4ED8",
    "All": "#1D4ED8",
    "Hard": "#0284C7",
    "Clay": "#EA580C",
    "Grass": "#16A34A",
    "Carpet": "#7C3AED",
    "Unknown": "#64748B",
}

SERVE_RETURN_COLORS: dict[str, str] = {
    "Serve": "#2563EB",
    "Return": "#16A34A",
}


def _apply_base_layout(
    fig: go.Figure,
    *,
    title: str,
    height: int = 420,
) -> go.Figure:
    """Apply consistent, theme-friendly layout styling to a Plotly figure."""
    fig.update_layout(
        title=dict(text=title, x=0.0, xanchor="left"),
        height=height,
        margin=dict(l=20, r=20, t=55, b=35),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1.0,
        ),
        hovermode="closest",
    )
    return fig


def _empty_figure(title: str, message: str, *, height: int = 340) -> go.Figure:
    """Return a clean placeholder figure when no plottable data is available."""
    fig = go.Figure()
    fig.add_annotation(
        text=message,
        xref="paper",
        yref="paper",
        x=0.5,
        y=0.5,
        showarrow=False,
        font=dict(size=14, color="#64748B"),
    )
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return _apply_base_layout(fig, title=title, height=height)


def _format_elo_hover_text(df: pd.DataFrame, elo_col: str) -> list[str]:
    """Build concise, informative match hover strings for Elo trajectory points."""
    texts: list[str] = []
    for row in df.itertuples(index=False):
        t_date = getattr(row, "tourney_date", "")
        tourney = getattr(row, "tourney_name", "") or "Unknown"
        surf = getattr(row, "surface", None) or "Unknown"
        rnd = getattr(row, "round", None) or "-"
        res = getattr(row, "result", "")
        opp = getattr(row, "opponent_name", None) or "Unknown"
        score = getattr(row, "score", None) or ""
        elo_val = getattr(row, elo_col, None)
        elo_str = f"{float(elo_val):.1f}" if elo_val is not None and not pd.isna(elo_val) else "—"
        score_part = f" ({score})" if score else ""
        texts.append(
            f"<b>{t_date}</b> · {tourney} ({surf}, {rnd})<br>"
            f"{res} vs {opp}{score_part}<br>"
            f"Post-match Elo: <b>{elo_str}</b>"
        )
    return texts


def build_player_elo_chart(
    history: pd.DataFrame,
    *,
    player_name: str,
    show_surfaces: Sequence[str] = ("Hard", "Clay", "Grass"),
) -> go.Figure:
    """Plot a player's chronological overall Elo curve with optional per-surface overlays."""
    title = f"{player_name} — Historical Elo Trajectory"
    if history.empty or "elo_after" not in history.columns:
        return _empty_figure(title, "No Elo history available for this player.")

    valid = history[history["elo_after"].notna()].copy()
    if valid.empty:
        return _empty_figure(title, "No Elo ratings computed yet. Run scripts/compute_elo.py.")

    fig = go.Figure()

    # Primary Overall Elo curve.
    fig.add_trace(
        go.Scatter(
            x=valid["tourney_date"],
            y=valid["elo_after"],
            mode="lines",
            name="Overall Elo",
            line=dict(color=SURFACE_COLORS["Overall"], width=2.6),
            text=_format_elo_hover_text(valid, "elo_after"),
            hovertemplate="%{text}<extra>Overall Elo</extra>",
        )
    )

    # Highlight career peak Overall Elo.
    peak_idx = valid["elo_after"].idxmax()
    peak_row = valid.loc[peak_idx]
    fig.add_trace(
        go.Scatter(
            x=[peak_row["tourney_date"]],
            y=[peak_row["elo_after"]],
            mode="markers",
            name=f"Peak Overall ({float(peak_row['elo_after']):.1f})",
            marker=dict(
                size=10,
                symbol="diamond",
                color="#F59E0B",
                line=dict(width=1.5, color="#1E293B"),
            ),
            text=_format_elo_hover_text(valid.loc[[peak_idx]], "elo_after"),
            hovertemplate="%{text}<extra>Peak Overall Elo</extra>",
        )
    )

    # Optional per-surface Elo trajectories.
    if "surface_elo_after" in valid.columns and "surface" in valid.columns:
        for surface in show_surfaces:
            surf_df = valid[
                (valid["surface"] == surface) & valid["surface_elo_after"].notna()
            ]
            if surf_df.empty:
                continue
            fig.add_trace(
                go.Scatter(
                    x=surf_df["tourney_date"],
                    y=surf_df["surface_elo_after"],
                    mode="lines",
                    name=f"{surface} Elo",
                    line=dict(
                        color=SURFACE_COLORS.get(surface, "#64748B"),
                        width=1.8,
                        dash="dot",
                    ),
                    text=_format_elo_hover_text(surf_df, "surface_elo_after"),
                    hovertemplate=f"%{{text}}<extra>{surface} Elo</extra>",
                )
            )

    fig.add_hline(
        y=1500.0,
        line_dash="dash",
        line_color="rgba(100, 116, 139, 0.45)",
        annotation_text="Initial Elo (1500)",
        annotation_position="bottom right",
    )
    fig.update_xaxes(title_text="Date", showgrid=True, gridcolor="rgba(148,163,184,0.18)")
    fig.update_yaxes(title_text="Elo Rating", showgrid=True, gridcolor="rgba(148,163,184,0.18)")
    return _apply_base_layout(fig, title=title, height=440)


def build_serve_return_chart(
    career_row: pd.Series,
    *,
    player_name: str,
    surface: str = "All",
) -> go.Figure:
    """Plot weighted serve & return rate percentages for a player on a given surface."""
    surf_label = "All Surfaces" if surface == "All" else surface
    title = f"{player_name} — Serve & Return Profile ({surf_label})"

    rows: list[dict[str, object]] = []
    for col, label, group in SERVE_RETURN_METRICS:
        raw_val = career_row.get(col)
        if raw_val is None or pd.isna(raw_val):
            continue
        rows.append(
            {
                "metric": label,
                "pct": float(raw_val) * 100.0,
                "group": group,
            }
        )

    if not rows:
        return _empty_figure(title, "No serve/return match statistics available for this selection.")

    plot_df = pd.DataFrame(rows)
    # Reverse order so the first metric sits at the top of the horizontal bar chart.
    ordered_metrics = plot_df["metric"].tolist()[::-1]

    fig = go.Figure()
    for group in ("Serve", "Return"):
        sub = plot_df[plot_df["group"] == group]
        if sub.empty:
            continue
        fig.add_trace(
            go.Bar(
                x=sub["pct"],
                y=sub["metric"],
                orientation="h",
                name=group,
                marker_color=SERVE_RETURN_COLORS[group],
                text=[f"{v:.1f}%" for v in sub["pct"]],
                textposition="outside",
                hovertemplate="<b>%{y}</b>: %{x:.2f}%<extra>" + group + "</extra>",
            )
        )

    max_val = float(plot_df["pct"].max())
    fig.update_xaxes(
        title_text="Percentage (%)",
        range=[0.0, min(100.0, max(max_val * 1.18, 20.0))],
        showgrid=True,
        gridcolor="rgba(148,163,184,0.18)",
    )
    fig.update_yaxes(
        categoryorder="array",
        categoryarray=ordered_metrics,
        title_text="",
    )
    return _apply_base_layout(fig, title=title, height=430)


def build_h2h_elo_chart(
    history_a: pd.DataFrame,
    history_b: pd.DataFrame,
    *,
    player_a_name: str,
    player_b_name: str,
    h2h_matches: pd.DataFrame | None = None,
    surface: str | None = None,
) -> go.Figure:
    """Compare two players' Elo trajectories over time with head-to-head meeting markers."""
    use_surface = surface is not None and surface != "All"
    elo_col = "surface_elo_after" if use_surface else "elo_after"
    scope_label = f"{surface} Elo" if use_surface else "Overall Elo"
    title = f"{player_a_name} vs {player_b_name} — {scope_label} Comparison"

    def _filter_history(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or elo_col not in df.columns:
            return pd.DataFrame()
        filtered = df
        if use_surface and "surface" in filtered.columns:
            filtered = filtered[filtered["surface"] == surface]
        return filtered[filtered[elo_col].notna()].copy()

    hist_a = _filter_history(history_a)
    hist_b = _filter_history(history_b)

    if hist_a.empty and hist_b.empty:
        return _empty_figure(title, f"No {scope_label.lower()} data available for either player.")

    fig = go.Figure()

    if not hist_a.empty:
        fig.add_trace(
            go.Scatter(
                x=hist_a["tourney_date"],
                y=hist_a[elo_col],
                mode="lines",
                name=player_a_name,
                line=dict(color=PLAYER_A_COLOR, width=2.4),
                text=_format_elo_hover_text(hist_a, elo_col),
                hovertemplate=f"%{{text}}<extra>{player_a_name}</extra>",
            )
        )

    if not hist_b.empty:
        fig.add_trace(
            go.Scatter(
                x=hist_b["tourney_date"],
                y=hist_b[elo_col],
                mode="lines",
                name=player_b_name,
                line=dict(color=PLAYER_B_COLOR, width=2.4),
                text=_format_elo_hover_text(hist_b, elo_col),
                hovertemplate=f"%{{text}}<extra>{player_b_name}</extra>",
            )
        )

    # Overlay head-to-head meeting markers colored by winner.
    if h2h_matches is not None and not h2h_matches.empty:
        meetings = h2h_matches.copy()
        if use_surface and "surface" in meetings.columns:
            meetings = meetings[meetings["surface"] == surface]

        a_y_col = "player_a_surface_elo_before" if use_surface else "player_a_elo_before"
        b_y_col = "player_b_surface_elo_before" if use_surface else "player_b_elo_before"
        if a_y_col in meetings.columns and b_y_col in meetings.columns:
            for a_won, label, color, y_col in (
                (True, f"H2H: {player_a_name} win", PLAYER_A_COLOR, a_y_col),
                (False, f"H2H: {player_b_name} win", PLAYER_B_COLOR, b_y_col),
            ):
                sub = meetings[(meetings["player_a_won"] == a_won) & meetings[y_col].notna()]
                if sub.empty:
                    continue
                hover_texts = [
                    f"<b>{row.tourney_date}</b> · {row.tourney_name} ({row.surface or 'Unknown'}, {row.round or '-'})<br>"
                    f"Winner: <b>{row.winner_name}</b> ({row.score or row.completion_status})"
                    for row in sub.itertuples(index=False)
                ]
                fig.add_trace(
                    go.Scatter(
                        x=sub["tourney_date"],
                        y=sub[y_col],
                        mode="markers",
                        name=label,
                        marker=dict(
                            size=9,
                            color=color,
                            symbol="circle",
                            line=dict(width=1.5, color="#FFFFFF"),
                        ),
                        text=hover_texts,
                        hovertemplate="%{text}<extra>" + label + "</extra>",
                    )
                )

    fig.add_hline(
        y=1500.0,
        line_dash="dash",
        line_color="rgba(100, 116, 139, 0.4)",
    )
    fig.update_xaxes(title_text="Date", showgrid=True, gridcolor="rgba(148,163,184,0.18)")
    fig.update_yaxes(title_text=scope_label, showgrid=True, gridcolor="rgba(148,163,184,0.18)")
    return _apply_base_layout(fig, title=title, height=450)


_MODEL_DISPLAY_NAMES: dict[str, str] = {
    "lightgbm": "LightGBM",
    "logistic_regression": "Logistic Regression",
}


def format_model_name(model_name: str) -> str:
    """Return a properly cased display name for a trained model identifier."""
    return _MODEL_DISPLAY_NAMES.get(
        model_name.strip().lower(),
        model_name.replace("_", " ").title(),
    )


def build_probability_comparison_chart(prediction: MatchPrediction) -> go.Figure:
    """Build a 100% stacked horizontal bar chart comparing ML vs. Elo win probabilities."""
    surf_label = prediction.surface or "Overall"
    model_label = f"ML ({format_model_name(prediction.model_name)})"
    rows = [
        (f"Surface Elo ({surf_label})", prediction.surface_elo_prob_a),
        ("Overall Elo", prediction.overall_elo_prob_a),
        ("Blended Elo (50/50)", prediction.blended_elo_prob_a),
        (model_label, prediction.p_player_a_win),
    ]

    labels = [r[0] for r in rows]
    p_a_pct = [r[1] * 100.0 for r in rows]
    p_b_pct = [(1.0 - r[1]) * 100.0 for r in rows]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            y=labels,
            x=p_a_pct,
            orientation="h",
            name=prediction.player_a_name,
            marker_color=PLAYER_A_COLOR,
            text=[f"{v:.1f}%" for v in p_a_pct],
            textposition="inside",
            insidetextanchor="middle",
            hovertemplate=(
                f"<b>{prediction.player_a_name}</b> (%{{y}}): %{{x:.1f}}%<extra></extra>"
            ),
        )
    )
    fig.add_trace(
        go.Bar(
            y=labels,
            x=p_b_pct,
            orientation="h",
            name=prediction.player_b_name,
            marker_color=PLAYER_B_COLOR,
            text=[f"{v:.1f}%" for v in p_b_pct],
            textposition="inside",
            insidetextanchor="middle",
            hovertemplate=(
                f"<b>{prediction.player_b_name}</b> (%{{y}}): %{{x:.1f}}%<extra></extra>"
            ),
        )
    )

    fig.add_vline(
        x=50.0,
        line_dash="dash",
        line_color="rgba(15, 23, 42, 0.5)",
        line_width=1.5,
    )
    fig.update_xaxes(
        title_text="Win Probability (%)",
        range=[0.0, 100.0],
        ticksuffix="%",
        showgrid=False,
    )
    fig.update_yaxes(title_text="")
    fig = _apply_base_layout(
        fig,
        title="Win Probability Comparison — ML Model vs. Elo Baselines",
        height=310,
    )
    fig.update_layout(barmode="stack", legend_traceorder="normal")
    return fig


def build_drivers_chart(
    prediction: MatchPrediction,
    *,
    max_drivers: int = 8,
) -> go.Figure:
    """Build a diverging horizontal bar chart of top pre-match log-odds feature drivers."""
    title = (
        f"Top Pre-Match Drivers (Log-Odds: +{prediction.player_a_name} / "
        f"-{prediction.player_b_name})"
    )
    drivers = list(prediction.top_drivers[: max(0, max_drivers)])
    if not drivers:
        return _empty_figure(title, "No non-zero feature drivers available for this matchup.")

    # Display largest absolute driver at the top.
    ordered = list(reversed(drivers))
    labels = [format_feature_label(d.feature) for d in ordered]
    contribs = [float(d.contribution) for d in ordered]
    colors = [PLAYER_A_COLOR if c >= 0.0 else PLAYER_B_COLOR for c in contribs]
    favors = [
        prediction.player_a_name if c >= 0.0 else prediction.player_b_name
        for c in contribs
    ]
    hover_texts = [
        (
            f"<b>{format_feature_label(d.feature)}</b> (<code>{d.feature}</code>)<br>"
            f"Feature diff (A − B): {'NaN' if math.isnan(d.value) else f'{d.value:+.3f}'}<br>"
            f"Log-odds impact: <b>{d.contribution:+.4f}</b> (favors {fav})"
        )
        for d, fav in zip(ordered, favors, strict=True)
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=contribs,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=[f"{c:+.3f}" for c in contribs],
            textposition="outside",
            hovertext=hover_texts,
            hovertemplate="%{hovertext}<extra></extra>",
            showlegend=False,
        )
    )

    max_abs = max(abs(c) for c in contribs)
    pad = max(max_abs * 1.28, 0.15)
    fig.add_vline(x=0.0, line_color="rgba(100, 116, 139, 0.65)", line_width=1.5)
    fig.update_xaxes(
        title_text=f"← Favors {prediction.player_b_name}   |   Log-Odds Contribution   |   Favors {prediction.player_a_name} →",
        range=[-pad, pad],
        showgrid=True,
        gridcolor="rgba(148,163,184,0.18)",
    )
    fig.update_yaxes(title_text="")
    return _apply_base_layout(fig, title=title, height=max(320, 44 * len(ordered) + 110))
