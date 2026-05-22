"""SQLite-Persistenzschicht für Hevy-Workouts.

Schema (1 Tabelle):
    daily_best(date TEXT, exercise_title TEXT, one_rm REAL)

Die Vorverarbeitung (Epley-1RM-Berechnung, Filterung) geschieht bereits
beim Schreiben in die DB — nicht erst beim Lesen. Damit enthält die DB
nur noch die relevanten aggregierten Daten, die die App tatsächlich braucht.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd

from config import DB_PATH, EPLEY_MAX_REPS

logger = logging.getLogger(__name__)


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS daily_best (
    date            TEXT NOT NULL,   -- ISO 8601 Datum, z.B. "2024-03-15"
    exercise_title  TEXT NOT NULL,
    one_rm          REAL NOT NULL,   -- Tagesbestes Epley-1RM in kg
    PRIMARY KEY (date, exercise_title)
);

CREATE INDEX IF NOT EXISTS idx_daily_best_date ON daily_best(date);
CREATE INDEX IF NOT EXISTS idx_daily_best_exercise ON daily_best(exercise_title);
"""


def _compute_epley(weight_kg: float, reps: int) -> float:
    """Epley-Formel: 1RM = weight * (1 + reps/30)."""
    return weight_kg * (1.0 + reps / 30.0)


def _extract_daily_best(workout: dict[str, Any]) -> dict[tuple[str, str], float]:
    """Berechnet das Tagesbeste Epley-1RM aus einem Workout-Dict.

    Filtert dabei direkt:
    - Übungen ohne Sets
    - Sets ohne weight_kg oder reps
    - Sets mit weight_kg <= 0 oder reps <= 0
    - Sets mit reps > EPLEY_MAX_REPS (Epley unzuverlässig)

    Returns:
        Dict mit (date_iso, exercise_title) → bestes 1RM des Tages.
    """
    start_time = workout.get("start_time", "")
    if not start_time:
        return {}

    # Nur das Datum (YYYY-MM-DD), Uhrzeit irrelevant
    date_iso = start_time[:10]

    best: dict[tuple[str, str], float] = {}

    for exercise in workout.get("exercises", []):
        title = exercise.get("title", "").strip()
        if not title:
            continue

        key = (date_iso, title)
        for s in exercise.get("sets", []):
            weight = s.get("weight_kg")
            reps = s.get("reps")

            # Filterkriterien
            if weight is None or reps is None:
                continue
            if not isinstance(weight, (int, float)) or not isinstance(reps, int):
                continue
            if weight <= 0 or reps <= 0:
                continue
            if reps > EPLEY_MAX_REPS:
                continue

            one_rm = _compute_epley(float(weight), int(reps))
            if key not in best or one_rm > best[key]:
                best[key] = one_rm

    return best


class Database:
    """Schmaler Wrapper um eine SQLite-Datei mit vorverarbeiteten 1RM-Daten.

    Attributes:
        path: Pfad zur DB-Datei.
    """

    def __init__(self, path: Path = DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Any:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
        logger.debug("DB-Schema initialisiert: %s", self.path)

    # ------------------------------------------------------------------
    # Lesen
    # ------------------------------------------------------------------
    def get_known_dates_exercises(self) -> set[tuple[str, str]]:
        """Liefert alle bereits gespeicherten (date, exercise_title)-Paare.

        Wird für den inkrementellen Sync verwendet: ein Workout-Datum,
        das bereits vollständig in der DB ist, muss nicht neu verarbeitet werden.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT date FROM daily_best"
            ).fetchall()
        return {row["date"] for row in rows}

    def get_known_dates(self) -> set[str]:
        """Liefert alle Daten (YYYY-MM-DD), zu denen bereits Einträge existieren."""
        with self._connect() as conn:
            rows = conn.execute("SELECT DISTINCT date FROM daily_best").fetchall()
        return {row["date"] for row in rows}

    def get_entry_count(self) -> int:
        """Anzahl gespeicherter (date, exercise)-Einträge."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM daily_best").fetchone()
        return int(row["c"])

    def load_daily_best_dataframe(self) -> pd.DataFrame:
        """Lädt alle vorverarbeiteten Tagesbest-1RM-Daten als DataFrame.

        Returns:
            DataFrame mit Spalten: date (datetime64), exercise_title, one_rm.
            Leer (mit korrekten Spalten) falls keine Daten vorhanden.
        """
        query = "SELECT date, exercise_title, one_rm FROM daily_best ORDER BY date ASC"
        with self._connect() as conn:
            df = pd.read_sql_query(query, conn, parse_dates=["date"])
        return df

    # ------------------------------------------------------------------
    # Schreiben
    # ------------------------------------------------------------------
    def upsert_workouts(self, workouts: Iterable[dict[str, Any]]) -> int:
        """Verarbeitet Workouts und schreibt nur die aggregierten 1RM-Werte.

        Für jedes Workout wird pro (Datum, Übung) das beste Epley-1RM
        berechnet und in `daily_best` gespeichert. Bei Konflikten
        (selbes Datum + Übung schon vorhanden) wird der höhere Wert behalten.

        Args:
            workouts: Iterable von Workout-Dicts (API-Rohform).

        Returns:
            Anzahl verarbeiteter Workouts.
        """
        count = 0
        with self._connect() as conn:
            for workout in workouts:
                daily = _extract_daily_best(workout)
                for (date_iso, title), one_rm in daily.items():
                    conn.execute(
                        """
                        INSERT INTO daily_best (date, exercise_title, one_rm)
                        VALUES (?, ?, ?)
                        ON CONFLICT(date, exercise_title) DO UPDATE SET
                            one_rm = MAX(one_rm, excluded.one_rm)
                        """,
                        (date_iso, title, one_rm),
                    )
                count += 1
        logger.info("Upsert abgeschlossen: %d Workouts verarbeitet.", count)
        return count
