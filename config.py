"""Zentrale Konfiguration für die Hevy-Dashboard-App.

Lädt Umgebungsvariablen aus `.env` und stellt typisierte Konstanten bereit.
Alle Tuning-Parameter (Reps-Cap, Rate-Limit, Pfade) sind hier gebündelt,
damit sie nicht über die Module verstreut sind.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

# Projekt-Root als Anker für relative Pfade (auch wenn aus anderem CWD gestartet)
PROJECT_ROOT: Path = Path(__file__).resolve().parent

load_dotenv(PROJECT_ROOT / ".env")


# ---------------------------------------------------------------------------
# Hevy API
# ---------------------------------------------------------------------------
HEVY_API_KEY: str | None = os.getenv("HEVY_API_KEY")
HEVY_API_BASE_URL: str = os.getenv("HEVY_API_BASE_URL", "https://api.hevyapp.com")

# Hevy nutzt Authentifizierung via `api-key`-Header (kein Bearer-Token).
HEVY_AUTH_HEADER: str = "api-key"

# Maximale Seitengröße laut OpenAPI-Spec (10 ist konservativ und API-Default-nah).
API_PAGE_SIZE: int = 10

# Hevy Free-API: konservative Drosselung, um Rate-Limits zu vermeiden.
# Eine kleine Pause zwischen Page-Requests reicht in der Praxis aus.
API_REQUEST_TIMEOUT_SECONDS: int = 30
API_RETRY_MAX_ATTEMPTS: int = 3
API_RETRY_BACKOFF_BASE_SECONDS: float = 2.0  # exponentieller Backoff: 2, 4, 8 s
API_INTER_REQUEST_DELAY_SECONDS: float = 0.5


# ---------------------------------------------------------------------------
# Datenbank
# ---------------------------------------------------------------------------
DB_PATH: Path = PROJECT_ROOT / os.getenv("DB_PATH", "data/workouts.db")


# ---------------------------------------------------------------------------
# Analytics-Parameter (entsprechen den Auftragsentscheidungen)
# ---------------------------------------------------------------------------
# Reps-Cap für die Epley-Formel: Sets mit mehr Reps werden ignoriert,
# weil die Formel jenseits davon stark überschätzt.
EPLEY_MAX_REPS: int = 12

# Set-Typen, die in die 1RM-Berechnung einfließen.
# Wir folgen der Nutzerentscheidung "Alle Sets" → leeres Filter-Set = alles erlaubt.
INCLUDED_SET_TYPES: frozenset[str] = frozenset()  # leer = alle

# Übungen ohne Gewicht/Reps (Cardio, Wrist Roller, Plank, …) werden komplett
# ignoriert. Sie sind nicht 1RM-fähig und nicht Teil des Fortschrittsgraphen.


# ---------------------------------------------------------------------------
# Datenbereinigung
# ---------------------------------------------------------------------------
# Stufensprung-Erkennung (Studio-/Maschinenwechsel)
#   Ein relativer Sprung zwischen zwei aufeinanderfolgenden Workouts gilt als
#   Kandidat, wenn er außerhalb [1 - threshold, 1 + threshold] liegt
#   UND das neue Niveau über mindestens N Workouts stabil bleibt.
#
# Empirisch getuned: ±10% Sprung-Schwelle fängt typische Maschinen-Übersetzungs-
# Unterschiede gut ab, ohne übliche Tages-Schwankungen zu treffen.
# Stabilitätsfenster 1: schon ein Folge-Workout im neuen Niveau reicht;
# Einzelausreißer fängt separat MAD ab.
STEP_CHANGE_REL_THRESHOLD: float = 0.10  # ±10 % Sprung
STEP_CHANGE_STABILITY_WINDOW: int = 1
STEP_CHANGE_STABILITY_TOLERANCE: float = 0.10  # innerhalb ±10 % als "stabil"

# Ausreißer-Erkennung mit Median Absolute Deviation (MAD)
#   Über ein gleitendes Fenster pro Übung; Schwelle in modifizierten Z-Scores.
#   Klassischer Wert ist 3.5 (Iglewicz/Hoaglin 1993); etwas schärfer (3.0)
#   fängt mehr echte Tippfehler-Ausreißer.
MAD_WINDOW_SIZE: int = 5
MAD_THRESHOLD: float = 3.0
# Erst ab dieser Anzahl Trainingstage pro Übung wird Ausreißer-Erkennung aktiv
# (für sehr kurze Historien gibt es keine sinnvolle Baseline).
MAD_MIN_POINTS: int = 5


# ---------------------------------------------------------------------------
# Aktivitäts-Filter (Default-Werte für UI-Slider)
# ---------------------------------------------------------------------------
# Übungen mit weniger Workouts als hier werden ausgeblendet.
# Default 1 = alles zeigen; UI-Slider lässt 1..50 zu.
ACTIVITY_MIN_WORKOUTS_DEFAULT: int = 1
ACTIVITY_MIN_WORKOUTS_MAX: int = 50

# Wenn die letzte Trainingseinheit einer Übung länger her ist als hier,
# wird sie ausgeblendet. Default ein großer Wert = quasi unbegrenzt.
ACTIVITY_MAX_DAYS_SINCE_DEFAULT: int = 3650  # 10 Jahre
ACTIVITY_MAX_DAYS_SINCE_MAX: int = 3650


# ---------------------------------------------------------------------------
# Steigungs-Berechnung (Ableitungs-View)
# ---------------------------------------------------------------------------
# Lineare Regression: gleitendes Fenster von N Trainingstagen pro Übung,
# Steigung in Prozentpunkten pro Woche umgerechnet.
SLOPE_REGRESSION_WINDOW_DAYS: int = 14

# Rollierender Mittelwert: %-Punkt-Differenz über N Tage Fenster.
SLOPE_ROLLING_WINDOW_DAYS: int = 30


# ---------------------------------------------------------------------------
# Ableitungs-Berechnung (Steigung des Fortschritts)
# ---------------------------------------------------------------------------
# Fenstergrößen in Tagen für die beiden wählbaren Methoden.
SLOPE_REGRESSION_WINDOW_DAYS: int = 14   # Lineare Regression über 14 Tage
SLOPE_ROLLING_WINDOW_DAYS: int = 30      # 30-Tage rollierender Mittelwert


# ---------------------------------------------------------------------------
# Aktivitäts-Filter (verwaiste Übungen ausblenden)
# ---------------------------------------------------------------------------
ACTIVITY_MIN_WORKOUTS_DEFAULT: int = 1     # 1 = kein Filter aktiv
ACTIVITY_MAX_INACTIVE_DAYS_DEFAULT: int = 365 * 3  # Quasi unbegrenzt


# ---------------------------------------------------------------------------
# UI / Visualisierung
# ---------------------------------------------------------------------------
APP_TITLE: str = "Hevy Progress Dashboard"
PLOT_HEIGHT_PX: int = 560

# Plotly-Qualitativ-Palette (kollisionsarm, auch farbenblind-freundlich genug).
EXERCISE_COLOR_PALETTE: tuple[str, ...] = (
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
    "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
    "#c49c94", "#f7b6d2", "#c7c7c7", "#dbdb8d", "#9edae5",
)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def setup_logging() -> None:
    """Initialisiert Root-Logger mit einheitlichem Format.

    Wird vom App-Einstiegspunkt einmal aufgerufen; Modul-Logger erben davon.
    """
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Drittlibs leiser stellen
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def validate_config() -> None:
    """Wirft RuntimeError, wenn Pflicht-Konfiguration fehlt.

    Raises:
        RuntimeError: Wenn HEVY_API_KEY nicht in .env gesetzt ist.
    """
    if not HEVY_API_KEY:
        raise RuntimeError(
            "HEVY_API_KEY ist nicht gesetzt. "
            "Kopiere .env.example zu .env und trage deinen API-Key ein."
        )
