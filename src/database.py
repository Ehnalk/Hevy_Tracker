"""SQLite-Persistenzschicht für Hevy-Workouts.

Schema (3 Tabellen, normalisiert):
    workouts(id PK, title, start_time, end_time, created_at, updated_at, …)
    exercises(workout_id FK, exercise_index, title, exercise_template_id, …)
    sets(workout_id, exercise_index, set_index, type, weight_kg, reps, …)

Inserts sind via `ON CONFLICT … DO UPDATE` idempotent — derselbe Sync kann
gefahrlos mehrfach laufen, und nachträglich editierte Workouts werden
korrekt überschrieben.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd

from config import DB_PATH

logger = logging.getLogger(__name__)


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workouts (
    id              TEXT PRIMARY KEY,
    title           TEXT,
    description     TEXT,
    start_time      TEXT NOT NULL,
    end_time        TEXT,
    created_at      TEXT,
    updated_at      TEXT,
    routine_id      TEXT
);

CREATE INDEX IF NOT EXISTS idx_workouts_start_time ON workouts(start_time);

CREATE TABLE IF NOT EXISTS exercises (
    workout_id              TEXT NOT NULL,
    exercise_index          INTEGER NOT NULL,
    title                   TEXT NOT NULL,
    exercise_template_id    TEXT,
    notes                   TEXT,
    superset_id             INTEGER,
    PRIMARY KEY (workout_id, exercise_index),
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_exercises_title ON exercises(title);
CREATE INDEX IF NOT EXISTS idx_exercises_template ON exercises(exercise_template_id);

CREATE TABLE IF NOT EXISTS sets (
    workout_id          TEXT NOT NULL,
    exercise_index      INTEGER NOT NULL,
    set_index           INTEGER NOT NULL,
    type                TEXT,
    weight_kg           REAL,
    reps                INTEGER,
    distance_meters     REAL,
    duration_seconds    REAL,
    rpe                 REAL,
    custom_metric       REAL,
    PRIMARY KEY (workout_id, exercise_index, set_index),
    FOREIGN KEY (workout_id, exercise_index)
        REFERENCES exercises(workout_id, exercise_index) ON DELETE CASCADE
);
"""


class Database:
    """Schmaler Wrapper um eine SQLite-Datei.

    Attributes:
        path: Pfad zur DB-Datei.
    """

    def __init__(self, path: Path = DB_PATH) -> None:
        """Stellt sicher, dass Verzeichnis & Schema existieren.

        Args:
            path: Pfad zur SQLite-Datei. Übergeordnetes Verzeichnis wird
                bei Bedarf angelegt.
        """
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------
    # Verbindungsmanagement
    # ------------------------------------------------------------------
    @contextmanager
    def _connect(self) -> Any:
        """Context-Manager: liefert eine Connection mit Foreign Keys aktiviert."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Legt Tabellen idempotent an."""
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
        logger.debug("DB-Schema initialisiert: %s", self.path)

    # ------------------------------------------------------------------
    # Lesen
    # ------------------------------------------------------------------
    def get_known_workout_ids(self) -> set[str]:
        """Liefert alle bereits gespeicherten Workout-IDs.

        Returns:
            Set von Workout-IDs (Strings).
        """
        with self._connect() as conn:
            rows = conn.execute("SELECT id FROM workouts").fetchall()
        return {row["id"] for row in rows}

    def get_workout_count(self) -> int:
        """Anzahl gespeicherter Workouts."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM workouts").fetchone()
        return int(row["c"])

    def load_sets_dataframe(self) -> pd.DataFrame:
        """Lädt alle Sets samt Übungs- und Workout-Metadaten als DataFrame.

        Returns:
            DataFrame mit Spalten:
                workout_id, start_time (datetime64), title (Workout-Titel),
                exercise_title, exercise_template_id,
                set_index, set_type, weight_kg, reps, rpe.
            Leerer DataFrame mit korrekten Spalten, falls keine Daten da sind.
        """
        query = """
            SELECT
                w.id            AS workout_id,
                w.start_time    AS start_time,
                w.title         AS workout_title,
                e.title         AS exercise_title,
                e.exercise_template_id,
                s.set_index,
                s.type          AS set_type,
                s.weight_kg,
                s.reps,
                s.rpe
            FROM sets s
            JOIN exercises e USING (workout_id, exercise_index)
            JOIN workouts w ON w.id = s.workout_id
            ORDER BY w.start_time ASC, e.exercise_index, s.set_index
        """
        with self._connect() as conn:
            df = pd.read_sql_query(query, conn, parse_dates=["start_time"])

        # Hevy liefert Timestamps mit Timezone-Suffix (z.B. "+00:00").
        # Wir konvertieren alles auf tz-naiv (in UTC), damit Vergleiche mit
        # tz-naiven Timestamps aus dem DatePicker problemlos funktionieren.
        if not df.empty and df["start_time"].dt.tz is not None:
            df["start_time"] = df["start_time"].dt.tz_convert("UTC").dt.tz_localize(None)
        return df

    # ------------------------------------------------------------------
    # Schreiben (Upsert)
    # ------------------------------------------------------------------
    def upsert_workouts(self, workouts: Iterable[dict[str, Any]]) -> int:
        """Schreibt Workouts samt Exercises und Sets in die DB.

        Idempotent: bestehende Datensätze werden via ON CONFLICT überschrieben.
        Beim Update eines Workouts werden alle zugehörigen Exercises und Sets
        zuerst gelöscht und neu geschrieben — so können sich Set-Zahlen
        ändern, ohne dass alte Sets als Karteileichen zurückbleiben.

        Args:
            workouts: Iterable von Workout-Dicts (API-Rohform).

        Returns:
            Anzahl tatsächlich verarbeiteter Workouts.
        """
        count = 0
        with self._connect() as conn:
            for w in workouts:
                workout_id = w["id"]

                # Workout-Zeile selbst (UPSERT)
                conn.execute(
                    """
                    INSERT INTO workouts
                        (id, title, description, start_time, end_time,
                         created_at, updated_at, routine_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        description = excluded.description,
                        start_time = excluded.start_time,
                        end_time = excluded.end_time,
                        created_at = excluded.created_at,
                        updated_at = excluded.updated_at,
                        routine_id = excluded.routine_id
                    """,
                    (
                        workout_id,
                        w.get("title"),
                        w.get("description"),
                        w.get("start_time"),
                        w.get("end_time"),
                        w.get("created_at"),
                        w.get("updated_at"),
                        w.get("routine_id"),
                    ),
                )

                # Kinder neu schreiben (CASCADE löscht auch sets)
                conn.execute("DELETE FROM exercises WHERE workout_id = ?", (workout_id,))

                for ex in w.get("exercises", []):
                    ex_index = ex["index"]
                    conn.execute(
                        """
                        INSERT INTO exercises
                            (workout_id, exercise_index, title,
                             exercise_template_id, notes, superset_id)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            workout_id,
                            ex_index,
                            ex.get("title", ""),
                            ex.get("exercise_template_id"),
                            ex.get("notes"),
                            ex.get("superset_id"),
                        ),
                    )

                    for s in ex.get("sets", []):
                        conn.execute(
                            """
                            INSERT INTO sets
                                (workout_id, exercise_index, set_index, type,
                                 weight_kg, reps, distance_meters,
                                 duration_seconds, rpe, custom_metric)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                workout_id,
                                ex_index,
                                s.get("index"),
                                s.get("type"),
                                s.get("weight_kg"),
                                s.get("reps"),
                                s.get("distance_meters"),
                                s.get("duration_seconds"),
                                s.get("rpe"),
                                s.get("custom_metric"),
                            ),
                        )
                count += 1
        logger.info("Upsert abgeschlossen: %d Workouts geschrieben.", count)
        return count