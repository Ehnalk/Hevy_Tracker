"""Datenbereinigung: Stufensprünge und Ausreißer in 1RM-Verläufen.

Hintergrund:
    Maschinen unterschiedlicher Studios haben unterschiedliche
    Gewichtsübersetzungen — derselbe Aufkleber "100 kg" bedeutet real
    unterschiedliche Lasten. Wechselt der Nutzer das Studio, springen
    die 1RM-Schätzungen abrupt, ohne dass sich an der Kraft etwas
    geändert hat. Daneben gibt es einzelne Ausreißer (Tippfehler,
    versehentlich als Hauptsatz geloggte Drop-Sets, …).

Diese Modul-Funktionen erkennen beides und bieten Bereinigung an.
Sie sind rein funktional und arbeiten auf dem Tagesbest-1RM-DataFrame
aus `analytics.daily_best_1rm()`.

Algorithmen:
    - Stufensprünge: relative Sprünge zwischen aufeinanderfolgenden
      Trainingstagen + Stabilitätsprüfung über N nachfolgende Workouts.
      Verhindert, dass Einzelausreißer als "Sprung" fehlinterpretiert werden.
    - Ausreißer: Modified Z-Score basierend auf MAD (Median Absolute
      Deviation) in einem gleitenden Fenster. Robuster als IQR oder Z-Score
      bei kleinen Stichproben und nicht-normalen Verteilungen.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from config import (
    MAD_MIN_POINTS,
    MAD_THRESHOLD,
    MAD_WINDOW_SIZE,
    STEP_CHANGE_REL_THRESHOLD,
    STEP_CHANGE_STABILITY_TOLERANCE,
    STEP_CHANGE_STABILITY_WINDOW,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StepChange:
    """Ein erkannter Stufensprung (vermutlich Studio-/Maschinenwechsel).

    Attributes:
        exercise_title: Welche Übung.
        date: Datum des ersten Workouts NACH dem Sprung (also wann das
            neue Niveau zuerst auftritt).
        prev_level: Mittleres 1RM-Niveau VOR dem Sprung (Median der letzten
            drei Trainingstage vor dem Sprung, falls verfügbar).
        new_level: Mittleres 1RM-Niveau NACH dem Sprung (Median der
            Stability-Window-Workouts).
        relative_change: (new_level - prev_level) / prev_level
            (negativ = Drop, positiv = Anstieg).
    """

    exercise_title: str
    date: pd.Timestamp
    prev_level: float
    new_level: float
    relative_change: float


# ---------------------------------------------------------------------------
# Stufensprung-Erkennung
# ---------------------------------------------------------------------------
def detect_step_changes(
    best_per_day: pd.DataFrame,
    rel_threshold: float = STEP_CHANGE_REL_THRESHOLD,
    stability_window: int = STEP_CHANGE_STABILITY_WINDOW,
    stability_tolerance: float = STEP_CHANGE_STABILITY_TOLERANCE,
) -> list[StepChange]:
    """Findet Stufensprünge im Tagesbest-1RM-Verlauf jeder Übung.

    Erkennungslogik pro Übung:
        Für jedes Workout-Paar (i, i+1):
            1. relative_change = (level[i+1] - level[i]) / level[i]
            2. Wenn |relative_change| >= rel_threshold → Sprung-Kandidat.
            3. Verifizieren, dass das NEUE Niveau die nächsten
               `stability_window` Workouts hält (Median in ±tolerance%).
               Damit fallen Einzelpunkt-Ausreißer raus.

    Args:
        best_per_day: DataFrame mit Spalten `date`, `exercise_title`, `one_rm`
            (Output von `analytics.daily_best_1rm`).
        rel_threshold: Mindest-Sprung in Relativwerten (z.B. 0.20 = ±20 %).
        stability_window: Wie viele Workouts NACH dem Sprung das neue
            Niveau halten muss.
        stability_tolerance: Toleranz für "stabil" (Median-Abweichung).

    Returns:
        Liste der erkannten Sprünge, sortiert nach (exercise_title, date).
    """
    if best_per_day.empty:
        return []

    results: list[StepChange] = []
    for exercise, sub in best_per_day.groupby("exercise_title", sort=False):
        sub = sub.sort_values("date").reset_index(drop=True)
        levels = sub["one_rm"].to_numpy()
        dates = sub["date"].to_numpy()
        n = len(levels)

        # Mindestens 1 Sprung + stability_window nachfolgende Workouts nötig
        if n < 2 + stability_window:
            continue

        # Verhindere Mehrfachmeldungen direkt hintereinander —
        # nach erkanntem Sprung darf der nächste Kandidat erst nach
        # dem Stability-Window kommen.
        i = 0
        while i < n - 1:
            prev = levels[i]
            new = levels[i + 1]
            if prev <= 0:
                i += 1
                continue

            rel = (new - prev) / prev
            if abs(rel) < rel_threshold:
                i += 1
                continue

            # Stabilitätsprüfung NACH dem Sprung
            end_idx = min(i + 1 + stability_window, n)
            window_after = levels[i + 1 : end_idx]
            if len(window_after) < stability_window:
                # Nicht genug Daten zur Verifikation — vorsichtshalber überspringen,
                # damit wir nicht am rechten Rand falsche Sprünge melden.
                break

            window_after_median = float(np.median(window_after))
            if abs(window_after_median - new) / max(abs(new), 1e-9) > stability_tolerance:
                # Sprung ist NACH nicht stabil → vermutlich Einzelausreißer.
                i += 1
                continue

            # Stabilitätsprüfung VOR dem Sprung — verhindert, dass die
            # Rückkehr von einem Einzelausreißer auf das Normal-Niveau
            # fälschlich als Studio-Wechsel gewertet wird. Das prev_level
            # muss selbst über stability_window Werte ähnlich stabil sein.
            start_idx = max(0, i - stability_window + 1)
            window_before = levels[start_idx : i + 1]
            if len(window_before) < stability_window:
                i += 1
                continue
            window_before_median = float(np.median(window_before))
            if abs(window_before_median - prev) / max(abs(prev), 1e-9) > stability_tolerance:
                # prev war selbst ein Ausreißer → kein Sprung.
                i += 1
                continue

            # Sauberen prev_level als Median des Vorher-Fensters
            prev_median = window_before_median
            window_median = window_after_median

            results.append(
                StepChange(
                    exercise_title=str(exercise),
                    date=pd.Timestamp(dates[i + 1]),
                    prev_level=prev_median,
                    new_level=window_median,
                    relative_change=(window_median - prev_median) / prev_median,
                )
            )
            logger.info(
                "Stufensprung erkannt: %s am %s (%.1f%% Δ, %.1f → %.1f kg)",
                exercise, pd.Timestamp(dates[i + 1]).date(),
                results[-1].relative_change * 100, prev_median, window_median,
            )

            # Sprungweise weitergehen — danach erst wieder nach dem Stability-Fenster suchen
            i = end_idx
    return results


def apply_step_change_correction(
    best_per_day: pd.DataFrame,
    step_changes: list[StepChange],
) -> pd.DataFrame:
    """Korrigiert das 1RM-Niveau VOR jedem Sprung auf das NACHHER-Niveau.

    Strategie: Für jeden akzeptierten Sprung wird das Verhältnis
    `new_level / prev_level` berechnet und alle 1RM-Werte VOR dem Sprung-
    datum dieser Übung damit multipliziert. Bei mehreren Sprüngen pro
    Übung wird vom neuesten zum ältesten skaliert, sodass am Ende ALLE
    historischen Werte auf dem heutigen Niveau liegen.

    Damit bleibt der RELATIVE Fortschritt innerhalb jeder Studio-Phase
    erhalten, aber Niveau-Sprünge verschwinden.

    Args:
        best_per_day: Original-Tagesbest-DataFrame.
        step_changes: Liste der zu KORRIGIERENDEN Sprünge (vom Nutzer im UI
            akzeptiert). Liste kann leer sein → unveränderte Kopie zurück.

    Returns:
        Neuer DataFrame mit identischen Spalten, aber korrigierten `one_rm`-
        Werten in den Segmenten vor jedem Sprung.
    """
    if best_per_day.empty or not step_changes:
        return best_per_day.copy()

    out = best_per_day.copy()

    # Pro Übung getrennt arbeiten
    by_exercise: dict[str, list[StepChange]] = {}
    for sc in step_changes:
        by_exercise.setdefault(sc.exercise_title, []).append(sc)

    for exercise, sprunge in by_exercise.items():
        # Neueste zuerst, damit wir kumulativ rückwärts skalieren
        sprunge_sorted = sorted(sprunge, key=lambda s: s.date, reverse=True)
        mask_ex = out["exercise_title"] == exercise

        for sc in sprunge_sorted:
            if sc.prev_level <= 0:
                continue
            scale = sc.new_level / sc.prev_level
            mask = mask_ex & (out["date"] < sc.date)
            out.loc[mask, "one_rm"] = out.loc[mask, "one_rm"] * scale

    return out


# ---------------------------------------------------------------------------
# Ausreißer-Erkennung (MAD)
# ---------------------------------------------------------------------------
def detect_outliers_mad(
    best_per_day: pd.DataFrame,
    window: int = MAD_WINDOW_SIZE,
    threshold: float = MAD_THRESHOLD,
    min_points: int = MAD_MIN_POINTS,
) -> pd.DataFrame:
    """Markiert Ausreißer pro Übung über einen MAD-basierten Z-Score.

    Algorithmus (pro Übung):
        Für jeden Punkt wird ein zentriertes Fenster der Größe `window`
        gebildet (Punkt selbst inklusive). Median und MAD werden über das
        Fenster berechnet. Modified Z-Score:

            z = 0.6745 * (x - median) / MAD

        Der Faktor 0.6745 macht z bei normalverteilten Daten vergleichbar
        mit dem klassischen Z-Score (1/Φ⁻¹(0.75)). Punkte mit |z| > threshold
        gelten als Ausreißer.

        MAD = 0 (alle Fenster-Werte identisch) → kein Ausreißer (Spezialfall).

    Args:
        best_per_day: Tagesbest-DataFrame.
        window: Fenstergröße. Sollte ungerade sein für saubere Zentrierung.
        threshold: Modified-Z-Score-Schwelle (3.5 = Iglewicz/Hoaglin-Standard).
        min_points: Mindestanzahl Datenpunkte pro Übung, sonst kein Check.

    Returns:
        Kopie des Eingabe-DataFrames mit zusätzlicher boolescher Spalte
        `is_outlier`.
    """
    if best_per_day.empty:
        out = best_per_day.copy()
        out["is_outlier"] = pd.Series(dtype=bool)
        return out

    out = best_per_day.copy().sort_values(["exercise_title", "date"]).reset_index(drop=True)
    out["is_outlier"] = False

    for exercise, sub in out.groupby("exercise_title", sort=False):
        if len(sub) < min_points:
            continue
        values = sub["one_rm"].to_numpy()
        flags = _flag_outliers_mad(values, window=window, threshold=threshold)
        out.loc[sub.index, "is_outlier"] = flags

    n_outliers = int(out["is_outlier"].sum())
    if n_outliers:
        logger.info("MAD-Ausreißererkennung: %d Punkt(e) markiert.", n_outliers)
    return out


def _flag_outliers_mad(
    values: np.ndarray, window: int, threshold: float
) -> np.ndarray:
    """Modified-Z-Score-Flags für eine 1D-Zeitreihe.

    Verwendet ein zentriertes gleitendes Fenster. An den Rändern wird das
    Fenster verkürzt (statt zu wrappen oder zu padden), damit jeder Punkt
    bewertet werden kann.

    Args:
        values: 1RM-Werte einer Übung in zeitlicher Reihenfolge.
        window: Fenstergröße.
        threshold: Modified-Z-Score-Cutoff.

    Returns:
        Boolean-Array gleicher Länge: True an Ausreißer-Positionen.
    """
    n = len(values)
    flags = np.zeros(n, dtype=bool)
    half = window // 2

    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        win = values[lo:hi]
        med = np.median(win)
        mad = np.median(np.abs(win - med))
        if mad == 0:
            continue  # Konstantes Fenster — kein Ausreißer
        modified_z = 0.6745 * (values[i] - med) / mad
        if abs(modified_z) > threshold:
            flags[i] = True
    return flags


def remove_outliers(best_per_day_with_flags: pd.DataFrame) -> pd.DataFrame:
    """Entfernt Zeilen, die als Ausreißer markiert sind.

    Args:
        best_per_day_with_flags: DataFrame mit `is_outlier`-Spalte
            (Output von `detect_outliers_mad`).

    Returns:
        Gefiltertes DataFrame ohne die markierten Zeilen.
    """
    if "is_outlier" not in best_per_day_with_flags.columns:
        return best_per_day_with_flags.copy()
    return best_per_day_with_flags.loc[~best_per_day_with_flags["is_outlier"]].copy()
