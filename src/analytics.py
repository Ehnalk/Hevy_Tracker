"""Analytics-Layer: Fortschrittsberechnung, Statistiken, Steigungen.

Reine Funktionen über `pandas.DataFrame` — kein I/O, kein globaler State.
Eingabe ist das DataFrame aus `Database.load_daily_best_dataframe()`,
das bereits vorverarbeitete Tagesbest-1RM-Werte enthält.

Die Epley-Berechnung und Set-Filterung erfolgt jetzt in database.py
vor dem Speichern — analytics.py arbeitet ausschließlich auf den
aggregierten Daten.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from src.cleaning import (
    StepChange,
    apply_step_change_correction,
    detect_outliers_mad,
    remove_outliers,
)

logger = logging.getLogger(__name__)

FillMode = Literal["ffill", "linear"]


# ---------------------------------------------------------------------------
# Fortschritt in % mit lückenloser Tagesachse
# ---------------------------------------------------------------------------
def build_progress_dataframe(
    best_df: pd.DataFrame,
    fill_mode: FillMode = "linear",
    accepted_step_changes: list[StepChange] | None = None,
    remove_detected_outliers: bool = True,
    extend_after_last: bool = False,
) -> pd.DataFrame:
    """Erzeugt das Plot-Ready-DataFrame mit lückenloser X-Achse.

    Args:
        best_df: DataFrame aus `Database.load_daily_best_dataframe()` mit
            Spalten date (datetime64), exercise_title, one_rm.
        fill_mode: "ffill" oder "linear".
        accepted_step_changes: Vom Nutzer akzeptierte Sprünge für Korrektur.
        remove_detected_outliers: Wenn True, werden MAD-Ausreißer aus der
            bereinigten Variante entfernt.
        extend_after_last: Linie nach letztem Workout weiterführen.

    Returns:
        DataFrame mit Spalten:
            date, exercise_title,
            one_rm, progress_pct, is_workout_day,
            one_rm_clean, progress_pct_clean, is_outlier
    """
    if best_df.empty:
        return pd.DataFrame(
            columns=[
                "date", "exercise_title", "one_rm", "progress_pct", "is_workout_day",
                "one_rm_clean", "progress_pct_clean", "is_outlier",
            ]
        )

    # Ausreißer-Flags auf dem Original berechnen
    best_flagged = detect_outliers_mad(best_df)

    # Bereinigte Variante aufbauen
    best_clean = best_flagged.copy()
    if remove_detected_outliers:
        best_clean = remove_outliers(best_clean)
    if accepted_step_changes:
        best_clean = apply_step_change_correction(best_clean, accepted_step_changes)

    # Globale Tagesachse (aus Original, damit Bereinigung die Achse nicht verkürzt)
    full_range = pd.date_range(
        start=best_df["date"].min(), end=best_df["date"].max(), freq="D"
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

        if not extend_after_last and not first_orig.empty:
            last_workout_date = first_orig.index.max()
            mask_after = sub_orig_idx.index > last_workout_date
            filled_orig = filled_orig.mask(mask_after)
            progress_orig = progress_orig.mask(mask_after)

        # ---- Bereinigt: reindex, fill, % ----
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
                filled_clean = filled_clean.mask(sub_clean_idx.index > last_clean_date)
                progress_clean = progress_clean.mask(sub_clean_idx.index > last_clean_date)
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

    total_exercises: int           # Anzahl unique Übungen gesamt
    exercises_in_range: int        # Übungen im gewählten Zeitraum
    unique_training_days: int      # Trainingstage im Zeitraum
    training_days_per_week: float  # Frequenz im Zeitraum
    current_streak_days: int
    personal_records: dict[str, float]  # exercise_title -> bestes 1RM


def compute_stats(
    best_df: pd.DataFrame,
    range_start: pd.Timestamp | None = None,
    range_end: pd.Timestamp | None = None,
) -> WorkoutStats:
    """Berechnet Panel-Kennzahlen aus dem daily_best DataFrame.

    Args:
        best_df: DataFrame aus `Database.load_daily_best_dataframe()`.
        range_start: Untergrenze (inklusive).
        range_end: Obergrenze (inklusive).

    Returns:
        WorkoutStats. Bei leerer Datenbasis sind alle Zahlen 0/leer.
    """
    if best_df.empty:
        return WorkoutStats(0, 0, 0, 0.0, 0, {})

    total_exercises = best_df["exercise_title"].nunique()

    in_range = best_df
    if range_start is not None:
        in_range = in_range[in_range["date"] >= range_start]
    if range_end is not None:
        in_range = in_range[in_range["date"] <= range_end]

    exercises_in_range = in_range["exercise_title"].nunique()
    unique_training_days = in_range["date"].nunique()

    training_days_per_week = _days_per_week(in_range, range_start, range_end)
    current_streak_days = _current_streak(best_df)

    prs = (
        best_df.groupby("exercise_title")["one_rm"]
        .max()
        .round(1)
        .sort_values(ascending=False)
        .to_dict()
    )

    return WorkoutStats(
        total_exercises=total_exercises,
        exercises_in_range=exercises_in_range,
        unique_training_days=unique_training_days,
        training_days_per_week=round(training_days_per_week, 2),
        current_streak_days=current_streak_days,
        personal_records=prs,
    )


def _days_per_week(
    best_df: pd.DataFrame,
    range_start: pd.Timestamp | None,
    range_end: pd.Timestamp | None,
) -> float:
    if best_df.empty:
        return 0.0
    unique_days = best_df["date"].nunique()
    start = range_start if range_start is not None else best_df["date"].min()
    end = range_end if range_end is not None else best_df["date"].max()
    span_days = max((end - start).days, 7)
    return unique_days / (span_days / 7.0)


def _current_streak(best_df: pd.DataFrame) -> int:
    """Aktuelle Streak in Trainingstagen (max. bis gestern/heute)."""
    if best_df.empty:
        return 0
    train_days = sorted(best_df["date"].unique(), reverse=True)
    today = pd.Timestamp.now().normalize()
    yesterday = today - pd.Timedelta(days=1)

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
# Aktivitäts-Filter
# ---------------------------------------------------------------------------
def filter_active_exercises(
    best_df: pd.DataFrame,
    min_workouts: int = 1,
    max_inactive_days: int = 365 * 5,
    today: pd.Timestamp | None = None,
) -> set[str]:
    """Bestimmt aktive Übungen anhand Häufigkeit und Aktualität.

    Args:
        best_df: DataFrame aus `Database.load_daily_best_dataframe()`.
        min_workouts: Mindestanzahl Trainingstage.
        max_inactive_days: Max. Tage seit letztem Eintrag.
        today: Referenzdatum (Default: heute).

    Returns:
        Set der aktiven Übungs-Titel.
    """
    if best_df.empty:
        return set()

    today = today or pd.Timestamp.now().normalize()

    per_ex = (
        best_df.groupby("exercise_title")["date"]
        .agg(["nunique", "max"])
        .rename(columns={"nunique": "n_days", "max": "last_day"})
    )

    days_since = (today - per_ex["last_day"]).dt.days
    mask = (per_ex["n_days"] >= min_workouts) & (days_since <= max_inactive_days)
    return set(per_ex[mask].index.tolist())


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

    Args:
        progress_df: Output von `build_progress_dataframe()`.
        method: "regression" oder "rolling".
        window_days: Fenstergröße in Tagen. None → Default aus config.py.
        use_clean: Wenn True, `progress_pct_clean` verwenden.

    Returns:
        DataFrame: date, exercise_title, slope_pp_per_week.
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

    value_col = "progress_pct_clean" if use_clean and "progress_pct_clean" in progress_df.columns else "progress_pct"

    pieces: list[pd.DataFrame] = []
    for exercise, sub in progress_df.groupby("exercise_title", sort=False):
        sub = sub.sort_values("date").reset_index(drop=True)
        values = sub[value_col].to_numpy()

        if method == "regression":
            slopes = _rolling_regression_slope(values, window=window_days)
        elif method == "rolling":
            slopes = _rolling_diff_slope(values, window=window_days)
        else:
            raise ValueError(f"Unbekannte Slope-Methode: {method}")

        pieces.append(
            pd.DataFrame(
                {
                    "date": sub["date"].values,
                    "exercise_title": exercise,
                    "slope_pp_per_week": slopes * 7.0,
                }
            )
        )

    return pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(
        columns=["date", "exercise_title", "slope_pp_per_week"]
    )


def _rolling_regression_slope(values: np.ndarray, window: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    if window < 2:
        return out
    for i in range(n):
        lo = max(0, i - window + 1)
        y = values[lo: i + 1]
        valid = ~np.isnan(y)
        if valid.sum() < 2:
            continue
        x = np.arange(len(y))[valid]
        slope, _ = np.polyfit(x, y[valid], 1)
        out[i] = float(slope)
    return out


def _rolling_diff_slope(values: np.ndarray, window: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    for i in range(n):
        if i < window:
            continue
        prev, curr = values[i - window], values[i]
        if not (np.isnan(prev) or np.isnan(curr)):
            out[i] = (curr - prev) / window
    return out


def slope_summary_per_exercise(
    slopes_df: pd.DataFrame,
    date_range: tuple[pd.Timestamp, pd.Timestamp] | None = None,
) -> pd.DataFrame:
    """Aggregiert Slopes auf einen Wert pro Übung (für Balkendiagramm)."""
    if slopes_df.empty:
        return pd.DataFrame(columns=["exercise_title", "mean_slope_pp_per_week"])

    df = slopes_df.dropna(subset=["slope_pp_per_week"]).copy()
    if date_range is not None:
        start, end = date_range
        df = df[(df["date"] >= start) & (df["date"] <= end)]
    if df.empty:
        return pd.DataFrame(columns=["exercise_title", "mean_slope_pp_per_week"])

    return (
        df.groupby("exercise_title", as_index=False)["slope_pp_per_week"]
        .mean()
        .rename(columns={"slope_pp_per_week": "mean_slope_pp_per_week"})
        .sort_values("mean_slope_pp_per_week", ascending=False)
        .reset_index(drop=True)
    )
