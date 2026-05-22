"""Plotly-Visualisierungen für das Dashboard."""

from __future__ import annotations

import hashlib
from typing import Iterable, Literal

import pandas as pd
import plotly.graph_objects as go

from config import EXERCISE_COLOR_PALETTE, PLOT_HEIGHT_PX
from src.cleaning import StepChange

CleanMode = Literal["original", "clean", "both"]


def color_for_exercise(
    exercise_title: str,
    ordered_exercises: list[str] | None = None,
) -> str:
    """Mappt Übungsname deterministisch auf eine Farbe der Palette.

    Über Sessions/Filter hinweg konsistent: bekommt der Nutzer "Bench Press"
    heute türkis, ist sie morgen ebenfalls türkis — unabhängig davon,
    welche anderen Übungen gerade aktiv sind.

    Strategie:
        - Wenn `ordered_exercises` übergeben wird, nutzt diese sortierte
          Liste den Index in der Palette → kollisionsfrei, solange
          weniger Übungen als Paletteneinträge.
        - Andernfalls Hash-Fallback (deterministisch, aber Kollisionen möglich).

    Args:
        exercise_title: Übungsname.
        ordered_exercises: Optional: kanonische, sortierte Übungsliste.
            Wenn `exercise_title` darin auftaucht, wird der Listen-Index
            modulo Palettengröße verwendet.

    Returns:
        Hex-Farbcode aus EXERCISE_COLOR_PALETTE.
    """
    if ordered_exercises is not None and exercise_title in ordered_exercises:
        idx = ordered_exercises.index(exercise_title) % len(EXERCISE_COLOR_PALETTE)
        return EXERCISE_COLOR_PALETTE[idx]
    digest = hashlib.md5(exercise_title.encode("utf-8")).hexdigest()
    idx = int(digest, 16) % len(EXERCISE_COLOR_PALETTE)
    return EXERCISE_COLOR_PALETTE[idx]


def build_progress_figure(
    progress_df: pd.DataFrame,
    selected_exercises: Iterable[str] | None = None,
    date_range: tuple[pd.Timestamp, pd.Timestamp] | None = None,
    clean_mode: CleanMode = "original",
    detected_step_changes: list[StepChange] | None = None,
) -> go.Figure:
    """Erstellt das Fortschritts-Liniendiagramm.

    Args:
        progress_df: Output von `analytics.build_progress_dataframe()`.
        selected_exercises: Nur diese Übungen anzeigen. None → alle.
        date_range: (start, end). Schränkt den sichtbaren Bereich ein,
            BEHÄLT aber die zugrundeliegende Achse lückenlos.
        clean_mode: "original" (nur Roh), "clean" (nur Bereinigt),
            "both" (Roh transparent + Bereinigt deckend).
        detected_step_changes: Erkannte (aber ggf. noch nicht akzeptierte)
            Stufensprünge zur Anzeige als vertikale Annotation.

    Returns:
        Plotly-Figure, fertig zum Rendern in `dcc.Graph`.
    """
    fig = go.Figure()

    if progress_df.empty:
        fig.update_layout(
            template="plotly_white",
            height=PLOT_HEIGHT_PX,
            xaxis_title="Datum",
            yaxis_title="Fortschritt (%)",
            annotations=[
                dict(
                    text="Noch keine Daten — klick auf <b>Refresh</b>, um Workouts zu laden.",
                    showarrow=False,
                    xref="paper",
                    yref="paper",
                    x=0.5,
                    y=0.5,
                    font=dict(size=14, color="#888"),
                )
            ],
        )
        return fig

    df = progress_df.copy()
    if selected_exercises is not None:
        df = df[df["exercise_title"].isin(set(selected_exercises))]
    if date_range is not None:
        start, end = date_range
        df = df[(df["date"] >= start) & (df["date"] <= end)]

    if df.empty:
        fig.update_layout(template="plotly_white", height=PLOT_HEIGHT_PX)
        return fig

    # Kanonische, stabile Reihenfolge ALLER Übungen (auch der ausgefilterten)
    # → Farben bleiben gleich, egal welche Auswahl gerade aktiv ist.
    all_exercises = sorted(progress_df["exercise_title"].unique().tolist())

    has_clean_col = "progress_pct_clean" in df.columns
    show_original = clean_mode in ("original", "both")
    show_clean = clean_mode in ("clean", "both") and has_clean_col

    # Pro Übung Traces anlegen
    for exercise, sub in df.groupby("exercise_title", sort=False):
        color = color_for_exercise(exercise, ordered_exercises=all_exercises)

        # ---- Originallinie ----
        if show_original:
            # Im 'both'-Modus transparent, sonst voll deckend
            opacity = 0.35 if clean_mode == "both" else 1.0
            marker_y = sub["progress_pct"].where(sub["is_workout_day"])
            customdata = list(
                zip(
                    sub["date"].dt.strftime("%Y-%m-%d"),
                    sub["one_rm"].round(1),
                    sub["progress_pct"].round(1),
                    ["Training" if w else "interpoliert" for w in sub["is_workout_day"]],
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=sub["date"],
                    y=sub["progress_pct"],
                    mode="lines",
                    name=exercise + (" (Original)" if clean_mode == "both" else ""),
                    line=dict(color=color, width=2),
                    opacity=opacity,
                    customdata=customdata,
                    hovertemplate=(
                        "<b>%{fullData.name}</b><br>"
                        "Datum: %{customdata[0]}<br>"
                        "1RM: %{customdata[1]} kg<br>"
                        "Fortschritt: %{customdata[2]}%<br>"
                        "Quelle: %{customdata[3]}"
                        "<extra></extra>"
                    ),
                    legendgroup=exercise,
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=sub["date"],
                    y=marker_y,
                    mode="markers",
                    marker=dict(color=color, size=7, opacity=opacity,
                                line=dict(color="white", width=1)),
                    name=exercise,
                    showlegend=False,
                    legendgroup=exercise,
                    hoverinfo="skip",
                )
            )

            # Ausreißer separat als rote Ringe markieren (nur in Original/Both)
            if "is_outlier" in sub.columns:
                outl = sub[sub["is_outlier"] & sub["is_workout_day"]]
                if not outl.empty:
                    fig.add_trace(
                        go.Scatter(
                            x=outl["date"],
                            y=outl["progress_pct"],
                            mode="markers",
                            marker=dict(
                                color="rgba(0,0,0,0)",
                                size=14,
                                line=dict(color="#d62728", width=2),
                                symbol="circle-open",
                            ),
                            name=f"{exercise} — Ausreißer",
                            showlegend=False,
                            legendgroup=exercise,
                            hovertemplate=(
                                f"<b>{exercise} — Ausreißer-Kandidat</b><br>"
                                "Datum: %{x|%Y-%m-%d}<br>"
                                "Fortschritt: %{y:.1f}%"
                                "<extra></extra>"
                            ),
                        )
                    )

        # ---- Bereinigte Linie ----
        # Im "Beide"-Modus gestrichelt, um sie von der Original-Linie zu
        # unterscheiden. Im "Nur bereinigt"-Modus durchgezogen, weil sie
        # die einzige sichtbare Linie ist.
        if show_clean and sub["progress_pct_clean"].notna().any():
            line_dash = "dash" if clean_mode == "both" else "solid"
            sub_c = sub.dropna(subset=["progress_pct_clean"])
            customdata_c = list(
                zip(
                    sub_c["date"].dt.strftime("%Y-%m-%d"),
                    sub_c["one_rm_clean"].round(1),
                    sub_c["progress_pct_clean"].round(1),
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=sub_c["date"],
                    y=sub_c["progress_pct_clean"],
                    mode="lines",
                    name=exercise + (" (bereinigt)" if clean_mode == "both" else ""),
                    line=dict(color=color, width=2.5, dash=line_dash),
                    customdata=customdata_c,
                    hovertemplate=(
                        "<b>%{fullData.name}</b><br>"
                        "Datum: %{customdata[0]}<br>"
                        "1RM (bereinigt): %{customdata[1]} kg<br>"
                        "Fortschritt (bereinigt): %{customdata[2]}%"
                        "<extra></extra>"
                    ),
                    legendgroup=exercise + "_clean",
                )
            )

            # Marker an Workout-Tagen (analog zur Original-Linie)
            workout_mask = sub_c["is_workout_day"].astype(bool) if "is_workout_day" in sub_c.columns else None
            if workout_mask is not None:
                sub_c_marker = sub_c[workout_mask]
                if not sub_c_marker.empty:
                    fig.add_trace(
                        go.Scatter(
                            x=sub_c_marker["date"],
                            y=sub_c_marker["progress_pct_clean"],
                            mode="markers",
                            marker=dict(color=color, size=7,
                                        line=dict(color="white", width=1)),
                            name=exercise + " (bereinigt)",
                            showlegend=False,
                            legendgroup=exercise + "_clean",
                            hoverinfo="skip",
                        )
                    )

    # ---- Stufensprung-Annotationen ----
    if detected_step_changes:
        for sc in detected_step_changes:
            # Nur einzeichnen, wenn die Übung gerade angezeigt wird und im Zeitraum
            if selected_exercises is not None and sc.exercise_title not in selected_exercises:
                continue
            if date_range is not None and not (date_range[0] <= sc.date <= date_range[1]):
                continue
            sign = "↓" if sc.relative_change < 0 else "↑"
            # add_vline mit annotation_text scheitert bei Datums-Achsen
            # (interner mean()-Aufruf auf Datums-Strings). Daher manuell:
            # vertikale Linie via add_shape + separate Annotation.
            fig.add_shape(
                type="line",
                xref="x",
                yref="paper",
                x0=sc.date, x1=sc.date,
                y0=0, y1=1,
                line=dict(color="#888", width=1, dash="dot"),
            )
            fig.add_annotation(
                x=sc.date, y=1.0,
                xref="x", yref="paper",
                text=f"{sign} {sc.relative_change * 100:+.0f}%  {sc.exercise_title}",
                showarrow=False,
                font=dict(size=10, color="#555"),
                yshift=10,
                bgcolor="rgba(255,255,255,0.8)",
            )

    fig.update_layout(
        template="plotly_white",
        height=PLOT_HEIGHT_PX,
        margin=dict(l=60, r=30, t=60, b=60),
        xaxis=dict(title="Datum", showgrid=True, gridcolor="#eee"),
        yaxis=dict(
            title="Fortschritt vs. erster Wert (%)",
            showgrid=True,
            gridcolor="#eee",
            zeroline=False,
        ),
        legend=dict(
            orientation="v",
            yanchor="top",
            y=1.0,
            xanchor="left",
            x=1.02,
            bgcolor="rgba(255,255,255,0.85)",
        ),
        hovermode="closest",
    )
    fig.add_hline(
        y=100, line_dash="dot", line_color="#aaa",
        annotation_text="Start (100 %)", annotation_position="bottom right",
    )
    return fig


# ---------------------------------------------------------------------------
# Ableitungs-Visualisierungen
# ---------------------------------------------------------------------------
def build_slopes_line_figure(
    slopes_df: pd.DataFrame,
    selected_exercises: Iterable[str] | None = None,
    date_range: tuple[pd.Timestamp, pd.Timestamp] | None = None,
    method_label: str = "",
) -> go.Figure:
    """Linien-Diagramm: Steigung pro Übung über die Zeit.

    Args:
        slopes_df: Output von `analytics.compute_slopes()`.
        selected_exercises: Filter.
        date_range: Filter.
        method_label: Optionaler Text für den Titel ("Regression 14T", "Rolling 30T").

    Returns:
        Plotly-Figure.
    """
    fig = go.Figure()
    if slopes_df.empty:
        return _empty_figure(fig, "Keine Steigungsdaten.")

    df = slopes_df.copy()
    if selected_exercises is not None:
        df = df[df["exercise_title"].isin(set(selected_exercises))]
    if date_range is not None:
        start, end = date_range
        df = df[(df["date"] >= start) & (df["date"] <= end)]
    if df.empty:
        return _empty_figure(fig, "Im gewählten Zeitraum keine Steigungsdaten.")

    all_exercises = sorted(slopes_df["exercise_title"].unique().tolist())

    for exercise, sub in df.groupby("exercise_title", sort=False):
        color = color_for_exercise(exercise, ordered_exercises=all_exercises)
        sub = sub.dropna(subset=["slope_pp_per_week"]).sort_values("date")
        if sub.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sub["date"],
                y=sub["slope_pp_per_week"],
                mode="lines",
                name=exercise,
                line=dict(color=color, width=2),
                hovertemplate=(
                    f"<b>{exercise}</b><br>"
                    "Datum: %{x|%Y-%m-%d}<br>"
                    "Steigung: %{y:+.2f} pp/Woche"
                    "<extra></extra>"
                ),
            )
        )

    fig.add_hline(
        y=0, line_dash="dot", line_color="#aaa",
        annotation_text="Stagnation", annotation_position="bottom right",
    )
    title = "Steigung über die Zeit"
    if method_label:
        title += f"  ({method_label})"
    _apply_common_layout(
        fig, y_title="Steigung (Prozentpunkte / Woche)", title=title
    )
    return fig


def build_slopes_bar_figure(
    summary_df: pd.DataFrame,
    method_label: str = "",
) -> go.Figure:
    """Balkenranking: durchschnittliche Steigung pro Übung im Zeitraum.

    Args:
        summary_df: Output von `analytics.slope_summary_per_exercise()`.
        method_label: Titel-Suffix.

    Returns:
        Plotly-Figure mit horizontalen Balken, sortiert nach Slope.
    """
    fig = go.Figure()
    if summary_df.empty:
        return _empty_figure(fig, "Keine Steigungsdaten.")

    all_exercises = sorted(summary_df["exercise_title"].unique().tolist())
    colors = [
        color_for_exercise(e, ordered_exercises=all_exercises)
        for e in summary_df["exercise_title"]
    ]

    fig.add_trace(
        go.Bar(
            x=summary_df["mean_slope_pp_per_week"],
            y=summary_df["exercise_title"],
            orientation="h",
            marker=dict(color=colors),
            hovertemplate=(
                "<b>%{y}</b><br>"
                "⌀ Steigung: %{x:+.2f} pp/Woche"
                "<extra></extra>"
            ),
        )
    )
    fig.add_vline(x=0, line_dash="dot", line_color="#aaa")
    title = "⌀ Steigung pro Übung im Zeitraum"
    if method_label:
        title += f"  ({method_label})"
    _apply_common_layout(
        fig,
        x_title="Steigung (pp/Woche)",
        y_title="",
        title=title,
        showlegend=False,
    )
    # Balken-Plot wächst mit Anzahl Übungen — passt Höhe dynamisch an
    fig.update_layout(height=max(PLOT_HEIGHT_PX, 35 * len(summary_df) + 100))
    return fig


def build_slopes_heatmap_figure(
    slopes_df: pd.DataFrame,
    selected_exercises: Iterable[str] | None = None,
    date_range: tuple[pd.Timestamp, pd.Timestamp] | None = None,
    method_label: str = "",
) -> go.Figure:
    """Heatmap: Übung × Zeit, Farbe = momentane Steigung.

    Args:
        slopes_df: Output von `compute_slopes()`.
        selected_exercises: Filter.
        date_range: Filter.
        method_label: Titel-Suffix.

    Returns:
        Plotly-Heatmap mit divergierender Farbskala (rot = Abstieg, grün = Anstieg).
    """
    fig = go.Figure()
    if slopes_df.empty:
        return _empty_figure(fig, "Keine Steigungsdaten.")

    df = slopes_df.copy()
    if selected_exercises is not None:
        df = df[df["exercise_title"].isin(set(selected_exercises))]
    if date_range is not None:
        start, end = date_range
        df = df[(df["date"] >= start) & (df["date"] <= end)]
    if df.empty:
        return _empty_figure(fig, "Im gewählten Zeitraum keine Steigungsdaten.")

    # Wide-Format pivotieren für Heatmap
    pivot = df.pivot_table(
        index="exercise_title",
        columns="date",
        values="slope_pp_per_week",
        aggfunc="mean",
    )
    # Übungen nach durchschnittlicher Steigung sortieren (höchste oben)
    pivot = pivot.assign(_avg=pivot.mean(axis=1)).sort_values("_avg", ascending=False).drop(columns="_avg")

    # Symmetrische Farbskala um 0 — divergierend
    max_abs = max(abs(pivot.min().min() or 0), abs(pivot.max().max() or 0), 0.1)

    fig.add_trace(
        go.Heatmap(
            z=pivot.values,
            x=pivot.columns,
            y=pivot.index,
            colorscale="RdYlGn",
            zmid=0,
            zmin=-max_abs,
            zmax=max_abs,
            colorbar=dict(title="pp/Woche"),
            hovertemplate=(
                "<b>%{y}</b><br>"
                "Datum: %{x|%Y-%m-%d}<br>"
                "Steigung: %{z:+.2f} pp/Woche"
                "<extra></extra>"
            ),
        )
    )
    title = "Steigungs-Heatmap"
    if method_label:
        title += f"  ({method_label})"
    _apply_common_layout(fig, x_title="Datum", y_title="", title=title, showlegend=False)
    fig.update_layout(height=max(PLOT_HEIGHT_PX, 25 * len(pivot) + 100))
    return fig


# ---------------------------------------------------------------------------
# Helfer
# ---------------------------------------------------------------------------
def _empty_figure(fig: go.Figure, message: str) -> go.Figure:
    """Fügt der Figure eine zentrierte Hinweisnachricht hinzu."""
    fig.update_layout(
        template="plotly_white",
        height=PLOT_HEIGHT_PX,
        annotations=[
            dict(
                text=message,
                showarrow=False,
                xref="paper", yref="paper",
                x=0.5, y=0.5,
                font=dict(size=14, color="#888"),
            )
        ],
    )
    return fig


def _apply_common_layout(
    fig: go.Figure,
    *,
    x_title: str = "Datum",
    y_title: str = "",
    title: str = "",
    showlegend: bool = True,
) -> None:
    """Einheitliches Layout für die Slope-Plots."""
    fig.update_layout(
        template="plotly_white",
        height=PLOT_HEIGHT_PX,
        margin=dict(l=60, r=30, t=60, b=60),
        title=dict(text=title, font=dict(size=14)) if title else None,
        xaxis=dict(title=x_title, showgrid=True, gridcolor="#eee"),
        yaxis=dict(title=y_title, showgrid=True, gridcolor="#eee", zeroline=False),
        legend=dict(
            orientation="v",
            yanchor="top", y=1.0,
            xanchor="left", x=1.02,
            bgcolor="rgba(255,255,255,0.85)",
        ) if showlegend else dict(),
        showlegend=showlegend,
        hovermode="closest",
    )
