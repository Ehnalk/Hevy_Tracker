"""Analytics-Layer: 1RM-Berechnung, Tagesaggregat, Statistiken.

Reine Funktionen über `pandas.DataFrame` — kein I/O, kein State.
Eingabe ist immer das DataFrame aus `Database.load_sets_dataframe()`,
Ausgabe sind weitere DataFrames bzw. typisierte Dataclasses.

Designentscheidungen (laut Auftragsabstimmung):
- Set-Typen: ALLE einbezogen (kein Filter).
- Übungen ohne Gewicht/Reps werden ignoriert (Cardio etc.).
- Epley-Cap bei 12 Reps; Sets darüber fließen NICHT ein.
- Tagesaggregat: bester (= höchster) 1RM pro Übung und Tag.
- Lückenlose Achse: täglicher Re-Index zwischen min und max Datum.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from config import EPLEY_MAX_REPS
from src.cleaning import (
    StepChange,
    apply_step_change_correction,
    detect_outliers_mad,
    detect_step_changes,
    remove_outliers,
)

logger = logging.getLogger(__name__)

FillMode = Literal["ffill", "linear"]


# ---------------------------------------------------------------------------
# Epley-1RM und Tagesaggregat
# ---------------------------------------------------------------------------
def compute_epley_1rm(weight_kg: pd.Series, reps: pd.Series) -> pd.Series:
    """Epley-Formel: 1RM = weight * (1 + reps/30).

    Args:
        weight_kg: Gewichte in kg.
        reps: Wiederholungen.

    Returns:
        Series mit geschätzten 1RM-Werten in kg.
    """
    return weight_kg * (1.0 + reps / 30.0)


def filter_strength_sets(sets_df: pd.DataFrame) -> pd.DataFrame:
    """Filtert auf 1RM-fähige Kraft-Sets.

    Schließt aus:
    - Sets ohne `weight_kg` (Cardio, Plank etc.)
    - Sets ohne `reps`
    - Sets mit `weight_kg <= 0` oder `reps <= 0`
    - Sets mit `reps > EPLEY_MAX_REPS` (Cap-Regel: Epley unzuverlässig)

    Args:
        sets_df: DataFrame aus `Database.load_sets_dataframe()`.

    Returns:
        Gefiltertes DataFrame (Kopie). Leer falls keine Daten da sind.
    """
    if sets_df.empty:
        return sets_df.copy()

    mask = (
        sets_df["weight_kg"].notna()
        & sets_df["reps"].notna()
        & (sets_df["weight_kg"] > 0)
        & (sets_df["reps"] > 0)
        & (sets_df["reps"] <= EPLEY_MAX_REPS)
    )
    filtered = sets_df.loc[mask].copy()
    logger.debug(
        "Strength-Filter: %d von %d Sets behalten.", len(filtered), len(sets_df)
    )
    return filtered


def daily_best_1rm(sets_df: pd.DataFrame) -> pd.DataFrame:
    """Berechnet pro (Tag, Übung) das maximale 1RM aller Sets.

    Args:
        sets_df: Roh-Sets-DataFrame mit `start_time`, `exercise_title`,
            `weight_kg`, `reps`.

    Returns:
        DataFrame mit Spalten: date (datetime64, normiert auf 00:00),
        exercise_title, one_rm. Eine Zeile pro (Tag, Übung).
    """
    strength = filter_strength_sets(sets_df)
    if strength.empty:
        return pd.DataFrame(columns=["date", "exercise_title", "one_rm"])

    strength = strength.assign(
        one_rm=compute_epley_1rm(strength["weight_kg"], strength["reps"]),
        date=strength["start_time"].dt.normalize(),
    )
    best = (
        strength.groupby(["date", "exercise_title"], as_index=False)["one_rm"]
        .max()
        .sort_values(["exercise_title", "date"])
        .reset_index(drop=True)
    )
    return best


# ---------------------------------------------------------------------------
# Fortschritt in % mit lückenloser Tagesachse
# ---------------------------------------------------------------------------
def build_progress_dataframe(
    sets_df: pd.DataFrame,
    fill_mode: FillMode = "linear",
    accepted_step_changes: list[StepChange] | None = None,
    remove_detected_outliers: bool = True,
    extend_after_last: bool = False,
) -> pd.DataFrame:
    """Erzeugt das Plot-Ready-DataFrame mit lückenloser X-Achse.

    Für jede Übung:
        1. Tagesbestes 1RM bestimmen (Original).
        2. Optional: Ausreißer per MAD aus der bereinigten Variante entfernen.
        3. Optional: Akzeptierte Stufensprünge in der bereinigten Variante korrigieren.
        4. Auf vollen Datumsbereich (min..max aller Workouts) reindexieren.
        5. Lücken füllen — Modus per Argument.
        6. Fortschritt-% gegen ersten gemessenen 1RM-Wert der Übung berechnen.

    Wird `accepted_step_changes` bzw. `remove_detected_outliers` benutzt,
    enthält der DataFrame zusätzlich `progress_pct_clean` und `one_rm_clean`
    mit der bereinigten Variante. Die Originalspalten bleiben unverändert.

    Args:
        sets_df: Roh-Sets-DataFrame aus der DB.
        fill_mode: "ffill" oder "linear".
        accepted_step_changes: Vom Nutzer akzeptierte Sprünge. None oder leer →
            keine Stufenkorrektur.
        remove_detected_outliers: Wenn True, werden per MAD erkannte Ausreißer
            aus der bereinigten Variante entfernt.
        extend_after_last: Wenn True, wird die Linie nach dem letzten Workout
            der Übung weiter auf dem letzten Niveau gehalten (Default-pandas-
            Verhalten von ffill). Wenn False (Default), endet die Linie am
            letzten echten Trainingstag der jeweiligen Übung.

    Returns:
        DataFrame mit Spalten:
            date, exercise_title,
            one_rm, progress_pct, is_workout_day,
            one_rm_clean, progress_pct_clean, is_outlier
        Leer, wenn keine Trainingsdaten vorhanden sind.
    """
    best = daily_best_1rm(sets_df)
    if best.empty:
        return pd.DataFrame(
            columns=[
                "date", "exercise_title", "one_rm", "progress_pct", "is_workout_day",
                "one_rm_clean", "progress_pct_clean", "is_outlier",
            ]
        )

    # Ausreißer-Flags am Original-Best berechnen (für Markierung im UI).
    # WICHTIG: Wenn Sprung-Erkennung läuft (gleicher Aufruf weiter unten),
    # wird sie auf der OUTLIER-BEFREITEN Variante laufen, damit einzelne
    # Tippfehler nicht als "Studio-Wechsel" fehlinterpretiert werden.
    best_flagged = detect_outliers_mad(best)

    # Cleaned-Variante aufbauen
    best_clean = best_flagged.copy()
    if remove_detected_outliers:
        best_clean = remove_outliers(best_clean)
    if accepted_step_changes:
        best_clean = apply_step_change_correction(best_clean, accepted_step_changes)

    # Globale Tagesachse über alle Workouts (aus ORIGINAL, damit Bereinigung
    # die Achse nicht verkürzt, wenn Punkte entfernt werden)
    full_range = pd.date_range(
        start=best["date"].min(), end=best["date"].max(), freq="D"
    )

    pieces: list[pd.DataFrame] = []
    for exercise, sub_orig in best_flagged.groupby("exercise_title", sort=False):
        sub_clean = best_clean[best_clean["exercise_title"] == exercise]

        # ---- Original: reindex, fill, % ----
        sub_orig_idx = sub_orig.set_index("date").reindex(full_range)
        sub_orig_idx.index.name = "date"
        is_workout_day = sub_orig_idx["one_rm"].notna()
        is_outlier = sub_orig_idx["is_outlier"].astype("boolean").fillna(False).astype(bool)

        filled_orig = _fill(sub_orig_idx["one_rm"], fill_mode)
        first_orig = sub_orig_idx["one_rm"].dropna()
        progress_orig = (filled_orig / first_orig.iloc[0]) * 100.0 if not first_orig.empty else filled_orig

        # Trailing-Verhalten: nach dem letzten echten Workout NaN setzen
        if not extend_after_last and not first_orig.empty:
            last_workout_date = first_orig.index.max()
            mask_after = sub_orig_idx.index > last_workout_date
            filled_orig = filled_orig.mask(mask_after)
            progress_orig = progress_orig.mask(mask_after)

        # ---- Bereinigt: reindex, fill, % (eigener Anker!) ----
        if not sub_clean.empty:
            sub_clean_idx = sub_clean.set_index("date").reindex(full_range)
            sub_clean_idx.index.name = "date"
            filled_clean = _fill(sub_clean_idx["one_rm"], fill_mode)
            first_clean = sub_clean_idx["one_rm"].dropna()
            progress_clean = (
                (filled_clean / first_clean.iloc[0]) * 100.0
                if not first_clean.empty
                else filled_clean
            )
            if not extend_after_last and not first_clean.empty:
                last_clean_date = first_clean.index.max()
                mask_after_c = sub_clean_idx.index > last_clean_date
                filled_clean = filled_clean.mask(mask_after_c)
                progress_clean = progress_clean.mask(mask_after_c)
        else:
            filled_clean = pd.Series([float("nan")] * len(full_range), index=full_range)
            progress_clean = filled_clean

        piece = pd.DataFrame(
            {
                "date": sub_orig_idx.index,
                "exercise_title": exercise,
                "one_rm": filled_orig.values,
                "progress_pct": progress_orig.values,
                "is_workout_day": is_workout_day.values,
                "is_outlier": is_outlier.values,
                "one_rm_clean": filled_clean.values,
                "progress_pct_clean": progress_clean.values,
            }
        )
        pieces.append(piece)

    return pd.concat(pieces, ignore_index=True)


def _fill(series: pd.Series, fill_mode: FillMode) -> pd.Series:
    """Helfer: Lücken auf einer reindexierten Series schließen."""
    if fill_mode == "ffill":
        return series.ffill()
    if fill_mode == "linear":
        return series.interpolate(method="linear")
    raise ValueError(f"Unbekannter fill_mode: {fill_mode}")


# ---------------------------------------------------------------------------
# Statistik-Kennzahlen
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class WorkoutStats:
    """Bündel von Kennzahlen für das Statistik-Panel."""

    total_workouts: int
    workouts_in_range: int
    total_volume_kg: float
    workouts_per_week: float
    current_streak_days: int
    personal_records: dict[str, float]  # exercise_title -> bestes 1RM


def compute_stats(
    sets_df: pd.DataFrame,
    range_start: pd.Timestamp | None = None,
    range_end: pd.Timestamp | None = None,
) -> WorkoutStats:
    """Berechnet alle Panel-Kennzahlen.

    Args:
        sets_df: Roh-Sets-DataFrame.
        range_start: Untergrenze des Zeitraumfilters (inklusive).
        range_end: Obergrenze (inklusive).

    Returns:
        WorkoutStats. Bei leerer Datenbasis sind alle Zahlen 0/leer.
    """
    if sets_df.empty:
        return WorkoutStats(0, 0, 0.0, 0.0, 0, {})

    total_workouts = sets_df["workout_id"].nunique()

    # Im Zeitraum-Filter
    in_range = sets_df
    if range_start is not None:
        in_range = in_range[in_range["start_time"] >= range_start]
    if range_end is not None:
        in_range = in_range[in_range["start_time"] <= range_end]

    workouts_in_range = in_range["workout_id"].nunique()

    # Gesamtvolumen = Σ (weight * reps) über echte Kraft-Sets im Zeitraum
    strength_in_range = filter_strength_sets(in_range)
    total_volume_kg = float(
        (strength_in_range["weight_kg"] * strength_in_range["reps"]).sum()
    )

    # Trainingsfrequenz: Workouts/Woche im Zeitraum
    workouts_per_week = _workouts_per_week(in_range, range_start, range_end)

    # Streak: Trainingstage in Folge, endend heute oder gestern
    current_streak_days = _current_streak(sets_df)

    # PRs über GESAMTE Historie (nicht zeitraumbeschränkt)
    pr_df = filter_strength_sets(sets_df).assign(
        one_rm=lambda d: compute_epley_1rm(d["weight_kg"], d["reps"])
    )
    prs = (
        pr_df.groupby("exercise_title")["one_rm"]
        .max()
        .round(1)
        .sort_values(ascending=False)
        .to_dict()
    )

    return WorkoutStats(
        total_workouts=total_workouts,
        workouts_in_range=workouts_in_range,
        total_volume_kg=round(total_volume_kg, 1),
        workouts_per_week=round(workouts_per_week, 2),
        current_streak_days=current_streak_days,
        personal_records=prs,
    )


def _workouts_per_week(
    sets_df: pd.DataFrame,
    range_start: pd.Timestamp | None,
    range_end: pd.Timestamp | None,
) -> float:
    """Workouts pro Woche im Zeitraum.

    Falls kein Range angegeben ist, wird der tatsächliche Daten-Range
    verwendet. Bei <7 Tagen Zeitraum normalisieren wir trotzdem auf 7,
    um zu vermeiden, dass eine einzelne Session als "7/Woche" erscheint.
    """
    if sets_df.empty:
        return 0.0
    unique_dates = sets_df["start_time"].dt.normalize().unique()
    n_workouts = len(unique_dates)

    start = range_start if range_start is not None else sets_df["start_time"].min()
    end = range_end if range_end is not None else sets_df["start_time"].max()
    span_days = max((end - start).days, 7)
    return n_workouts / (span_days / 7.0)


def _current_streak(sets_df: pd.DataFrame) -> int:
    """Aktuelle Streak: aufeinanderfolgende Trainingstage, endend max. gestern.

    "Endend max. gestern" heißt: wer heute noch nicht trainiert hat, aber
    gestern, ist trotzdem auf Streak. Lücke ab vorgestern bricht ab.
    """
    if sets_df.empty:
        return 0
    train_days = sorted(set(sets_df["start_time"].dt.normalize()), reverse=True)
    today = pd.Timestamp.now().normalize()
    yesterday = today - pd.Timedelta(days=1)

    # Erlaubter Startpunkt: heute oder gestern
    if train_days[0] not in (today, yesterday):
        return 0

    streak = 1
    for prev, curr in zip(train_days, train_days[1:]):
        if (prev - curr).days == 1:
            streak += 1
        else:
            break
    return streak


# ---------------------------------------------------------------------------
# Ableitung / Steigung
# ---------------------------------------------------------------------------
SlopeMethod = Literal["regression", "rolling"]


def compute_slopes(
    progress_df: pd.DataFrame,
    method: SlopeMethod = "regression",
    window_days: int | None = None,
    use_clean: bool = False,
) -> pd.DataFrame:
    """Berechnet die Steigung des Fortschritts pro Übung über die Zeit.

    Zwei Methoden zur Wahl:
        - "regression": Lineare Regression über ein gleitendes Fenster
          (default 14 Tage). Jeder Punkt bekommt die Steigung der Regression
          über die letzten N Tage. Robuster gegen einzelne Sprünge.
        - "rolling": Differenz zwischen aktuellem und um N Tage
          zurückliegenden Wert, geteilt durch N Tage und auf Wochen normiert.
          Default 30 Tage. Einfacher, glatter.

    Beide Methoden liefern die Steigung in **Prozentpunkten pro Woche**.

    Args:
        progress_df: Output von `build_progress_dataframe()`.
        method: Berechnungsmethode.
        window_days: Fenstergröße in Tagen. None → Default aus config.py.
        use_clean: Wenn True, wird `progress_pct_clean` verwendet, sonst
            `progress_pct`. Bei Cleaning-Modus "bereinigt" aktiv setzen.

    Returns:
        DataFrame mit Spalten: date, exercise_title, slope_pp_per_week.
        Eine Zeile pro (Tag, Übung). NaN an Tagen, an denen die Methode
        keine Steigung berechnen kann (z.B. Anfang der Reihe, oder
        Übungen mit nur einem Datenpunkt).
    """
    from config import SLOPE_REGRESSION_WINDOW_DAYS, SLOPE_ROLLING_WINDOW_DAYS

    if progress_df.empty:
        return pd.DataFrame(columns=["date", "exercise_title", "slope_pp_per_week"])

    if window_days is None:
        window_days = (
            SLOPE_REGRESSION_WINDOW_DAYS
            if method == "regression"
            else SLOPE_ROLLING_WINDOW_DAYS
        )

    value_col = "progress_pct_clean" if use_clean else "progress_pct"
    if value_col not in progress_df.columns:
        value_col = "progress_pct"

    pieces: list[pd.DataFrame] = []
    for exercise, sub in progress_df.groupby("exercise_title", sort=False):
        sub = sub.sort_values("date").reset_index(drop=True)
        values = sub[value_col].to_numpy()
        n = len(sub)

        if method == "regression":
            slopes = _rolling_regression_slope(values, window=window_days)
        elif method == "rolling":
            slopes = _rolling_diff_slope(values, window=window_days)
        else:
            raise ValueError(f"Unbekannte Slope-Methode: {method}")

        # Steigung in Prozentpunkten pro Tag → mal 7 = pro Woche
        slopes_per_week = slopes * 7.0

        pieces.append(
            pd.DataFrame(
                {
                    "date": sub["date"].values,
                    "exercise_title": exercise,
                    "slope_pp_per_week": slopes_per_week,
                }
            )
        )

    return pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(
        columns=["date", "exercise_title", "slope_pp_per_week"]
    )


def _rolling_regression_slope(values: np.ndarray, window: int) -> np.ndarray:
    """Steigung einer linearen Regression über ein gleitendes Fenster.

    Pro Index i wird der lineare Fit über `values[i-window+1 .. i]` gebildet
    (mit x=0..window-1, also Tagesschritte). Rückgabe ist die Steigung
    in Y-Einheiten pro Tag. NaN, wenn das Fenster zu wenig gültige Werte hat.

    Args:
        values: 1D-Array, kann NaN enthalten.
        window: Fenstergröße in Tagen (= Index-Schritten, da die Reihe
            täglich reindiziert ist).

    Returns:
        Array gleicher Länge mit Slopes.
    """
    import numpy as np  # noqa: I001 — innerhalb Funktion für Klarheit
    n = len(values)
    out = np.full(n, np.nan)
    if window < 2:
        return out
    for i in range(n):
        lo = max(0, i - window + 1)
        y = values[lo : i + 1]
        # Mit NaN-Werten umgehen: rauswerfen
        valid = ~np.isnan(y)
        if valid.sum() < 2:
            continue
        x = np.arange(len(y))[valid]
        y_valid = y[valid]
        # polyfit: Steigung = coeffs[0]
        # Numerisch ok für kleine n; degree=1
        slope, _intercept = np.polyfit(x, y_valid, 1)
        out[i] = float(slope)
    return out


def _rolling_diff_slope(values: np.ndarray, window: int) -> np.ndarray:
    """Steigung als Differenz (aktueller Wert − Wert vor `window` Tagen) / window.

    Args:
        values: 1D-Array, kann NaN enthalten.
        window: Anzahl Tage zurück.

    Returns:
        Array gleicher Länge.
    """
    import numpy as np
    n = len(values)
    out = np.full(n, np.nan)
    for i in range(n):
        if i < window:
            continue
        prev = values[i - window]
        curr = values[i]
        if np.isnan(prev) or np.isnan(curr):
            continue
        out[i] = (curr - prev) / window
    return out


def slope_summary_per_exercise(
    slopes_df: pd.DataFrame,
    date_range: tuple[pd.Timestamp, pd.Timestamp] | None = None,
) -> pd.DataFrame:
    """Aggregiert Slopes auf einen Wert pro Übung (für Balkendiagramm).

    Args:
        slopes_df: Output von `compute_slopes()`.
        date_range: Optionaler Zeitraum (inklusive). None → komplette
            Historie.

    Returns:
        DataFrame mit Spalten: exercise_title, mean_slope_pp_per_week,
        nach Slope absteigend sortiert.
    """
    if slopes_df.empty:
        return pd.DataFrame(columns=["exercise_title", "mean_slope_pp_per_week"])

    df = slopes_df.dropna(subset=["slope_pp_per_week"]).copy()
    if date_range is not None:
        start, end = date_range
        df = df[(df["date"] >= start) & (df["date"] <= end)]

    if df.empty:
        return pd.DataFrame(columns=["exercise_title", "mean_slope_pp_per_week"])

    summary = (
        df.groupby("exercise_title", as_index=False)["slope_pp_per_week"]
        .mean()
        .rename(columns={"slope_pp_per_week": "mean_slope_pp_per_week"})
        .sort_values("mean_slope_pp_per_week", ascending=False)
        .reset_index(drop=True)
    )
    return summary


# ---------------------------------------------------------------------------
# Aktivitäts-Filter (verwaiste Übungen)
# ---------------------------------------------------------------------------
def filter_active_exercises(
    sets_df: pd.DataFrame,
    min_workouts: int = 1,
    max_inactive_days: int = 365 * 5,
    today: pd.Timestamp | None = None,
) -> set[str]:
    """Bestimmt, welche Übungen "aktiv" sind.

    Eine Übung gilt als aktiv, wenn:
        - sie mindestens `min_workouts` Mal trainiert wurde, UND
        - das letzte Training nicht länger als `max_inactive_days` Tage
          zurückliegt.

    Args:
        sets_df: Roh-Sets-DataFrame.
        min_workouts: Mindestanzahl verschiedener Trainingstage.
        max_inactive_days: Maximal erlaubte Tage seit letztem Workout.
        today: Referenzdatum (Default: heute). Für Tests injizierbar.

    Returns:
        Set der Übungs-Titel, die beide Bedingungen erfüllen.
    """
    if sets_df.empty:
        return set()

    today = today or pd.Timestamp.now().normalize()

    # Pro Übung: Anzahl unique Trainingstage + letztes Trainingsdatum
    per_ex = (
        sets_df.assign(date=sets_df["start_time"].dt.normalize())
        .groupby("exercise_title")["date"]
        .agg(["nunique", "max"])
        .rename(columns={"nunique": "n_days", "max": "last_day"})
    )

    days_since = (today - per_ex["last_day"]).dt.days
    mask = (per_ex["n_days"] >= min_workouts) & (days_since <= max_inactive_days)
    return set(per_ex[mask].index.tolist())
