"""Dash-App-Einstiegspunkt: Layout & Callbacks.

Aufruf:
    python app.py

Optionen via Umgebungsvariablen:
    DEBUG=1          → Hot-Reload-Modus
    HOST=127.0.0.1   → Bind-Adresse
    PORT=8050        → Port
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta

import dash
import dash_bootstrap_components as dbc
import pandas as pd
from dash import Input, Output, State, dcc, html, no_update

from config import APP_TITLE, setup_logging, validate_config
from src.analytics import build_progress_dataframe, compute_stats, daily_best_1rm
from src.cleaning import detect_step_changes
from src.database import Database
from src.hevy_api import HevyApiError, HevyClient
from src.visualizations import build_progress_figure

setup_logging()
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bootstrapping
# ---------------------------------------------------------------------------
db = Database()


def sync_from_api(full: bool = False) -> tuple[int, str]:
    """Holt neue Workouts und schreibt sie in die DB.

    Persistiert in Chunks (alle N Workouts ein Commit), damit ein Fehler
    mitten im Sync nicht den bisherigen Fortschritt verwirft. Verifiziert
    nach dem Sync gegen `/v1/workouts/count`, ob die DB die erwartete
    Anzahl enthält, und meldet sichtbare Diskrepanzen.

    Args:
        full: True → kompletter Re-Sync (bekannte IDs werden ignoriert).
            False → inkrementell (stoppt am ersten bekannten Workout).

    Returns:
        (Anzahl neu/aktualisierter Workouts, Statusmeldung).
    """
    try:
        validate_config()
    except RuntimeError as exc:
        return 0, f"❌ Konfiguration fehlt: {exc}"

    try:
        client = HevyClient()
        known = set() if full else db.get_known_workout_ids()
        expected_total = client.get_workout_count()  # Soll-Zahl vom Server
        if expected_total is not None:
            logger.info("Hevy meldet %d Workouts gesamt.", expected_total)

        # Chunk-weise persistieren — robuster gegen Abbrüche mittendrin
        CHUNK_SIZE = 20
        buffer: list[dict] = []
        total_count = 0
        iterator = client.iter_workouts(stop_at_workout_ids=known)
        try:
            for workout in iterator:
                buffer.append(workout)
                if len(buffer) >= CHUNK_SIZE:
                    db.upsert_workouts(buffer)
                    total_count += len(buffer)
                    buffer.clear()
            # Rest leeren
            if buffer:
                db.upsert_workouts(buffer)
                total_count += len(buffer)
        except HevyApiError as exc:
            # Fehler mitten im Sync — was wir schon haben, sichern.
            if buffer:
                db.upsert_workouts(buffer)
                total_count += len(buffer)
            logger.error("Sync abgebrochen, %d Workouts gesichert: %s", total_count, exc)
            return total_count, (
                f"⚠ Sync abgebrochen nach {total_count} Workouts: {exc}. "
                f"Erneut Refresh klicken, um fortzusetzen."
            )

        # Konsistenzcheck gegen /v1/workouts/count
        db_total = db.get_workout_count()
        if expected_total is not None and db_total < expected_total:
            return total_count, (
                f"⚠ {total_count} Workouts geladen, aber DB hat nur {db_total} "
                f"von {expected_total} laut Hevy. Voll-Sync klicken, um Lücken zu füllen."
            )
        if total_count == 0:
            return 0, "✓ Keine neuen Workouts gefunden."
        suffix = f" (DB: {db_total}/{expected_total})" if expected_total else f" (DB: {db_total})"
        return total_count, f"✓ {total_count} Workout(s) geladen{suffix}."
    except HevyApiError as exc:
        logger.error("API-Fehler: %s", exc)
        return 0, f"❌ API-Fehler: {exc}"
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unerwarteter Fehler beim Sync.")
        return 0, f"❌ Unerwarteter Fehler: {exc}"


# Auto-Sync nur wenn die DB leer ist (komfortabel beim Erststart)
if db.get_workout_count() == 0 and os.getenv("HEVY_API_KEY"):
    logger.info("DB leer → führe initialen Sync durch.")
    sync_from_api(full=True)


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
app = dash.Dash(
    __name__,
    external_stylesheets=[dbc.themes.FLATLY, dbc.icons.BOOTSTRAP],
    title=APP_TITLE,
    suppress_callback_exceptions=True,
)

PRESETS = {
    "30d": ("30 Tage", 30),
    "3m": ("3 Monate", 90),
    "6m": ("6 Monate", 180),
    "1y": ("1 Jahr", 365),
    "all": ("Alles", None),
}


def _sidebar() -> dbc.Card:
    """Linke Spalte: Refresh, Filter, Stats."""
    return dbc.Card(
        dbc.CardBody(
            [
                html.H5([html.I(className="bi bi-bar-chart-fill me-2"), APP_TITLE]),
                html.Hr(),

                # Refresh-Block
                dbc.Button(
                    [html.I(className="bi bi-arrow-clockwise me-2"), "Refresh"],
                    id="refresh-btn",
                    color="primary",
                    className="w-100 mb-2",
                ),
                dbc.Button(
                    "Voll-Sync (alle Workouts neu)",
                    id="full-refresh-btn",
                    color="link",
                    size="sm",
                    className="w-100 mb-2 p-0",
                ),
                html.Div(id="sync-status", className="small text-muted mb-3"),

                # Zeitraum-Presets
                html.Label("Zeitraum:", className="fw-bold small"),
                dbc.RadioItems(
                    id="range-preset",
                    options=[{"label": label, "value": key} for key, (label, _) in PRESETS.items()],
                    value="all",
                    inline=True,
                    className="mb-2",
                ),
                dcc.DatePickerRange(
                    id="date-range",
                    display_format="YYYY-MM-DD",
                    className="mb-3",
                ),

                # Lückenfüll-Modus
                html.Label("Lückenfüllung:", className="fw-bold small"),
                dbc.RadioItems(
                    id="fill-mode",
                    options=[
                        {"label": "Forward-fill (Stufen)", "value": "ffill"},
                        {"label": "Linear interpolieren", "value": "linear"},
                    ],
                    value="ffill",
                    className="mb-3",
                ),

                # Übungsfilter
                html.Label("Übungen:", className="fw-bold small"),
                dcc.Dropdown(
                    id="exercise-filter",
                    multi=True,
                    placeholder="alle anzeigen",
                    className="mb-3",
                ),

                html.Hr(),
                html.H6([html.I(className="bi bi-funnel me-2"), "Bereinigung"]),

                html.Label("Anzeigemodus:", className="fw-bold small mt-2"),
                dbc.RadioItems(
                    id="clean-mode",
                    options=[
                        {"label": "Nur Original", "value": "original"},
                        {"label": "Nur bereinigt", "value": "clean"},
                        {"label": "Beide", "value": "both"},
                    ],
                    value="original",
                    className="mb-2",
                ),

                dbc.Switch(
                    id="remove-outliers-switch",
                    label="MAD-Ausreißer entfernen",
                    value=False,
                    className="mb-2 small",
                ),

                html.Div(
                    [
                        html.Label("Erkannte Stufensprünge:", className="fw-bold small"),
                        html.Div(
                            id="step-change-list",
                            className="small",
                            style={"maxHeight": "180px", "overflowY": "auto"},
                        ),
                    ],
                    className="mb-2",
                ),

                html.Hr(),
                html.H6([html.I(className="bi bi-trophy me-2"), "Statistiken"]),
                html.Div(id="stats-panel"),
            ]
        ),
        className="h-100",
    )


def _main_pane() -> dbc.Card:
    """Rechte Spalte: das Chart."""
    return dbc.Card(
        dbc.CardBody(
            [
                html.H5("Fortschritt pro Übung", className="card-title mb-0"),
                html.P(
                    "Geschätzter 1-Rep-Max (Epley-Formel) in % des ersten Werts. "
                    "Punkte = Trainingstage, Linie = lückenlose Tagesachse.",
                    className="text-muted small",
                ),
                dcc.Loading(
                    dcc.Graph(id="progress-graph", config={"displaylogo": False}),
                    type="circle",
                ),
            ]
        ),
        className="h-100",
    )


app.layout = dbc.Container(
    [
        # Trigger-Store: jeder Sync setzt einen Timestamp,
        # alle Daten-Callbacks hängen daran → Refresh ohne Reload.
        dcc.Store(id="data-refresh-trigger", data=0),
        # Per-Sprung-Override: Liste von Keys (exercise||date) die der Nutzer
        # explizit AUSGESCHLOSSEN hat. Default: leer → alle erkannten Sprünge
        # werden bereinigt. Klick auf Checkbox toggelt einen Override.
        dcc.Store(id="rejected-step-changes", data=[]),
        dbc.Row(
            [
                dbc.Col(_sidebar(), md=3),
                dbc.Col(_main_pane(), md=9),
            ],
            className="g-3",
        ),
    ],
    fluid=True,
    className="py-3",
)


# ---------------------------------------------------------------------------
# Callbacks
# ---------------------------------------------------------------------------
@app.callback(
    Output("sync-status", "children"),
    Output("data-refresh-trigger", "data"),
    Input("refresh-btn", "n_clicks"),
    Input("full-refresh-btn", "n_clicks"),
    State("data-refresh-trigger", "data"),
    prevent_initial_call=True,
)
def on_refresh(_inc_clicks: int | None, _full_clicks: int | None, trigger: int):
    """Reagiert auf beide Refresh-Buttons."""
    ctx = dash.callback_context
    if not ctx.triggered:
        return no_update, no_update
    triggered_id = ctx.triggered[0]["prop_id"].split(".")[0]
    full = triggered_id == "full-refresh-btn"
    count, msg = sync_from_api(full=full)
    return msg, (trigger or 0) + 1


@app.callback(
    Output("date-range", "start_date"),
    Output("date-range", "end_date"),
    Output("date-range", "min_date_allowed"),
    Output("date-range", "max_date_allowed"),
    Input("range-preset", "value"),
    Input("data-refresh-trigger", "data"),
)
def on_preset_change(preset: str, _trigger: int):
    """Setzt den DatePicker basierend auf dem Preset und den vorhandenen Daten."""
    df = db.load_sets_dataframe()
    if df.empty:
        today = date.today()
        return today, today, today, today

    data_min = df["start_time"].min().date()
    data_max = df["start_time"].max().date()
    _, days = PRESETS.get(preset, ("Alles", None))
    if days is None:
        start = data_min
    else:
        start = max(data_min, data_max - timedelta(days=days))
    return start, data_max, data_min, data_max


@app.callback(
    Output("exercise-filter", "options"),
    Output("exercise-filter", "value"),
    Input("data-refresh-trigger", "data"),
    State("exercise-filter", "value"),
)
def on_exercises_load(_trigger: int, current_selection: list[str] | None):
    """Befüllt das Übungs-Dropdown mit allen 1RM-fähigen Übungen."""
    df = db.load_sets_dataframe()
    if df.empty:
        return [], []
    # Nur Übungen mit Gewicht + Reps werden im Chart angezeigt
    strength = df[df["weight_kg"].notna() & df["reps"].notna()]
    exercises = sorted(strength["exercise_title"].unique().tolist())
    options = [{"label": e, "value": e} for e in exercises]
    # Selektion erhalten, falls noch valide
    new_selection = [e for e in (current_selection or []) if e in exercises]
    return options, new_selection


@app.callback(
    Output("progress-graph", "figure"),
    Output("stats-panel", "children"),
    Output("step-change-list", "children"),
    Input("date-range", "start_date"),
    Input("date-range", "end_date"),
    Input("exercise-filter", "value"),
    Input("fill-mode", "value"),
    Input("clean-mode", "value"),
    Input("remove-outliers-switch", "value"),
    Input("rejected-step-changes", "data"),
    Input("data-refresh-trigger", "data"),
)
def on_update(
    start_date: str | None,
    end_date: str | None,
    selected_exercises: list[str] | None,
    fill_mode: str,
    clean_mode: str,
    remove_outliers: bool,
    rejected_keys: list[str],
    _trigger: int,
):
    """Hauptcallback: zeichnet Chart, Stats-Panel und Sprung-Liste neu.

    Bereinigungs-Modell:
        - Erkannte Sprünge werden per Default ALLE als zu korrigieren
          angenommen.
        - Über die Checkliste in der Sidebar kann der Nutzer einzelne
          Sprünge AUSNEHMEN (Häkchen entfernen).
    """
    df = db.load_sets_dataframe()

    # Erkennung auf OUTLIER-BEFREITEM Tagesaggregat: einzelne Tippfehler
    # sollen nicht als "Studio-Wechsel" fehlinterpretiert werden.
    best_per_day = daily_best_1rm(df)
    from src.cleaning import detect_outliers_mad, remove_outliers
    best_clean_for_detect = remove_outliers(detect_outliers_mad(best_per_day))
    detected = detect_step_changes(best_clean_for_detect)

    # Diagnose: was wurde erkannt?
    logger.info("Sprung-Erkennung: %d Kandidaten", len(detected))
    for sc in detected:
        logger.info(
            "  → %s @ %s: %.0f → %.0f kg (%+.0f%%)",
            sc.exercise_title, sc.date.date(),
            sc.prev_level, sc.new_level, sc.relative_change * 100,
        )

    # Default: alle akzeptiert, außer was in `rejected_keys` steht
    rejected_set = set(rejected_keys or [])
    accepted = [
        sc for sc in detected
        if _step_change_key(sc.exercise_title, sc.date.strftime("%Y-%m-%d"))
        not in rejected_set
    ]

    # Progress-DF mit Cleaning bauen
    progress_df = build_progress_dataframe(
        df,
        fill_mode=fill_mode,  # type: ignore[arg-type]
        accepted_step_changes=accepted,
        remove_detected_outliers=bool(remove_outliers),
    )

    # Plot
    date_range = None
    if start_date and end_date:
        date_range = (pd.Timestamp(start_date), pd.Timestamp(end_date))
    fig = build_progress_figure(
        progress_df,
        selected_exercises=selected_exercises or None,
        date_range=date_range,
        clean_mode=clean_mode,  # type: ignore[arg-type]
        detected_step_changes=detected,
    )

    # Stats
    range_start = pd.Timestamp(start_date) if start_date else None
    range_end = pd.Timestamp(end_date) if end_date else None
    stats = compute_stats(df, range_start=range_start, range_end=range_end)
    panel = _render_stats(stats)

    # Sprung-Liste — Häkchen = aktiv, kein Häkchen = ausgenommen
    step_list = _render_step_change_list(detected, rejected_set)
    return fig, panel, step_list


def _step_change_key(exercise: str, date_iso: str) -> str:
    """Eindeutiger Key für (Übung, Datum) — Vergleichsgrundlage."""
    return f"{exercise}||{date_iso}"


def _render_step_change_list(detected: list, rejected_set: set[str]) -> list:
    """Baut die Checklist der erkannten Sprünge.

    Häkchen bedeutet: Sprung wird korrigiert. Häkchen weg = Sprung
    bleibt erhalten (Original-Verlauf für diese Übung).
    """
    if not detected:
        return [
            html.P(
                "Keine Sprünge erkannt.",
                className="text-muted small mb-0",
            ),
            html.P(
                "Schwellen in config.py anpassbar (STEP_CHANGE_REL_THRESHOLD).",
                className="text-muted small mb-0",
                style={"fontSize": "0.7em"},
            ),
        ]

    items = [
        html.P(
            f"{len(detected)} erkannt — alle aktiv, Häkchen entfernen um auszunehmen:",
            className="text-muted small mb-1",
        )
    ]
    for sc in detected:
        date_iso = sc.date.strftime("%Y-%m-%d")
        key = _step_change_key(sc.exercise_title, date_iso)
        is_active = key not in rejected_set
        sign = "↓" if sc.relative_change < 0 else "↑"
        label = (
            f"{date_iso} · {sc.exercise_title} "
            f"({sign} {sc.relative_change * 100:+.0f}%, "
            f"{sc.prev_level:.0f} → {sc.new_level:.0f} kg)"
        )
        items.append(
            dbc.Checkbox(
                id={"type": "step-change-checkbox", "key": key},
                label=label,
                value=is_active,
                className="small",
                persistence=False,
            )
        )
    return items


@app.callback(
    Output("rejected-step-changes", "data"),
    Input({"type": "step-change-checkbox", "key": dash.ALL}, "value"),
    State({"type": "step-change-checkbox", "key": dash.ALL}, "id"),
    State("rejected-step-changes", "data"),
    prevent_initial_call=True,
)
def on_step_change_toggle(
    values: list[bool],
    ids: list[dict],
    current_rejected: list[str],
):
    """Pflegt die Reject-Liste basierend auf Checkboxen.

    Häkchen weg → Sprung wird zur Reject-Liste hinzugefügt → Korrektur
    wird für diesen Sprung unterdrückt.
    """
    rejected = []
    for val, identifier in zip(values, ids):
        if not val:  # nicht gehakt = ausgenommen
            rejected.append(identifier["key"])
    return rejected


def _render_stats(stats) -> list:
    """Rendert das Stats-Panel als Liste von Dash-Komponenten."""
    if stats.total_workouts == 0:
        return [html.P("Noch keine Daten.", className="text-muted small")]

    def metric(label: str, value: str) -> html.Div:
        return html.Div(
            [
                html.Div(label, className="text-muted small"),
                html.Div(value, className="fw-bold"),
            ],
            className="mb-2",
        )

    top_prs = list(stats.personal_records.items())[:5]
    pr_rows = [
        html.Tr([html.Td(e, className="small"), html.Td(f"{v} kg", className="small text-end")])
        for e, v in top_prs
    ]

    return [
        metric("Workouts gesamt", str(stats.total_workouts)),
        metric("Workouts im Zeitraum", str(stats.workouts_in_range)),
        metric("Volumen (Zeitraum)", f"{stats.total_volume_kg:,.0f} kg".replace(",", ".")),
        metric("Workouts/Woche", f"{stats.workouts_per_week:.2f}"),
        metric("Aktuelle Streak", f"{stats.current_streak_days} Tag(e)"),
        html.Div("Top PRs (geschätztes 1RM):", className="text-muted small mt-3"),
        dbc.Table(html.Tbody(pr_rows), borderless=True, size="sm", className="mb-0"),
    ]


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8050"))
    debug = os.getenv("DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug)
