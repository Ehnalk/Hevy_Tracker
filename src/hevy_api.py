"""Client für die Hevy Public API (v1).

Kapselt Auth, Pagination, Retries und Fehlerbehandlung. Aufrufer sehen
nur saubere Iteratoren über Workout-Dicts.

Authentifizierung erfolgt via `api-key`-Header (kein Bearer-Token).
Endpoint-Referenz: https://api.hevyapp.com/docs/
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Any

import requests
from requests import Response

from config import (
    API_INTER_REQUEST_DELAY_SECONDS,
    API_PAGE_SIZE,
    API_REQUEST_TIMEOUT_SECONDS,
    API_RETRY_BACKOFF_BASE_SECONDS,
    API_RETRY_MAX_ATTEMPTS,
    HEVY_API_BASE_URL,
    HEVY_API_KEY,
    HEVY_AUTH_HEADER,
)

logger = logging.getLogger(__name__)


class HevyApiError(Exception):
    """Sammel-Exception für alle API-bezogenen Fehler."""


class HevyClient:
    """Synchroner Client für die Hevy-API.

    Attributes:
        base_url: Basis-URL der API (ohne trailing slash).
        session: Wiederverwendete `requests.Session` mit Auth-Header.
    """

    def __init__(
        self,
        api_key: str | None = HEVY_API_KEY,
        base_url: str = HEVY_API_BASE_URL,
    ) -> None:
        """Initialisiert Session mit Auth-Header.

        Args:
            api_key: Hevy-API-Key. Pflicht — None löst RuntimeError aus.
            base_url: Optional überschreibbare Basis-URL (für Tests).

        Raises:
            RuntimeError: Wenn `api_key` leer/None ist.
        """
        if not api_key:
            raise RuntimeError("HevyClient benötigt einen API-Key.")
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                HEVY_AUTH_HEADER: api_key,
                "Accept": "application/json",
                "User-Agent": "hevy-dashboard/1.0",
            }
        )

    # ------------------------------------------------------------------
    # Low-Level: einzelner Request mit Retry
    # ------------------------------------------------------------------
    def _request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Führt einen GET-Request mit Retry-Logik aus.

        Wiederholt bei Netzwerkfehlern, 429 (Rate-Limit) und 5xx.
        Bei 429 wird `Retry-After` respektiert, falls vorhanden.

        Args:
            path: Pfad-Suffix relativ zur Base-URL (mit führendem Slash).
            params: Query-Parameter.

        Returns:
            Geparste JSON-Antwort als Dict.

        Raises:
            HevyApiError: Wenn alle Retry-Versuche scheitern oder ein
                nicht wiederholbarer Status-Code zurückkommt (z.B. 401, 403).
        """
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None

        for attempt in range(1, API_RETRY_MAX_ATTEMPTS + 1):
            try:
                response: Response = self.session.get(
                    url, params=params, timeout=API_REQUEST_TIMEOUT_SECONDS
                )
            except requests.RequestException as exc:
                last_exc = exc
                logger.warning(
                    "Request-Fehler (Versuch %d/%d) auf %s: %s",
                    attempt, API_RETRY_MAX_ATTEMPTS, url, exc,
                )
                self._sleep_backoff(attempt)
                continue

            # Nicht-wiederholbare Auth-/Client-Fehler sofort eskalieren
            if response.status_code in (401, 403):
                raise HevyApiError(
                    f"Authentifizierung fehlgeschlagen ({response.status_code}). "
                    "Prüfe deinen API-Key in .env."
                )
            if response.status_code == 404:
                raise HevyApiError(f"Endpoint nicht gefunden: {url}")

            # 429 / 5xx → Backoff
            if response.status_code == 429 or response.status_code >= 500:
                retry_after = self._parse_retry_after(response)
                logger.warning(
                    "Status %d (Versuch %d/%d). Warte %.1fs.",
                    response.status_code, attempt, API_RETRY_MAX_ATTEMPTS, retry_after,
                )
                time.sleep(retry_after)
                continue

            # Alles andere als 2xx ist unerwartet
            if not response.ok:
                raise HevyApiError(
                    f"Unerwarteter Status {response.status_code} von {url}: "
                    f"{response.text[:200]}"
                )

            try:
                return response.json()
            except ValueError as exc:
                raise HevyApiError(f"Antwort von {url} ist kein gültiges JSON.") from exc

        raise HevyApiError(
            f"Request auf {url} schlug nach {API_RETRY_MAX_ATTEMPTS} Versuchen fehl: {last_exc}"
        )

    def _sleep_backoff(self, attempt: int) -> None:
        """Exponentieller Backoff: 2^attempt Sekunden."""
        time.sleep(API_RETRY_BACKOFF_BASE_SECONDS ** attempt)

    def _parse_retry_after(self, response: Response) -> float:
        """Liest `Retry-After`-Header, sonst Backoff-Default.

        Args:
            response: Response mit potenziellem Retry-After-Header.

        Returns:
            Wartezeit in Sekunden.
        """
        header = response.headers.get("Retry-After")
        if header:
            try:
                return float(header)
            except ValueError:
                pass
        return API_RETRY_BACKOFF_BASE_SECONDS ** 2

    # ------------------------------------------------------------------
    # High-Level: Workouts paginieren
    # ------------------------------------------------------------------
    def get_workout_count(self) -> int | None:
        """Holt die Gesamtzahl aller Workouts via `/v1/workouts/count`.

        Erspart uns die Annahme über `page_count` und liefert eine harte
        Soll-Zahl, mit der wir nach dem Sync gegenchecken können.

        Returns:
            Anzahl Workouts, oder None falls der Endpoint einen Fehler liefert
            (alte API-Version o.ä.). Niemals raise — wir nutzen das nur zur
            Information.
        """
        try:
            payload = self._request("/v1/workouts/count")
            count = payload.get("workout_count")
            if isinstance(count, int):
                return count
            return None
        except HevyApiError as exc:
            logger.warning("Konnte /v1/workouts/count nicht abrufen: %s", exc)
            return None

    def iter_workouts(
        self,
        stop_at_workout_ids: set[str] | None = None,
        page_size: int = API_PAGE_SIZE,
    ) -> Iterator[dict[str, Any]]:
        """Iteriert seitenweise über alle Workouts (neueste zuerst).

        Hevy liefert Workouts in absteigender Reihenfolge nach `start_time`.
        Für inkrementellen Sync übergibt der Aufrufer die bereits bekannten
        Workout-IDs: sobald eines davon auftaucht, brechen wir ab. Dadurch
        sparen wir Requests, wenn nur wenige neue Workouts dazugekommen sind.

        Args:
            stop_at_workout_ids: Optionales Set bekannter Workout-IDs.
                Trifft die Iteration auf eine bekannte ID, wird gestoppt.
                None → vollständiger Sync.
            page_size: Seitengröße (1–10 lt. API).

        Yields:
            Workout-Dicts in API-Rohform.

        Raises:
            HevyApiError: Bei API-Fehlern (s. `_request`).
        """
        known = stop_at_workout_ids or set()
        page = 1
        total_pages: int | None = None

        while True:
            logger.info("Lade Workout-Seite %s%s",
                        page, f"/{total_pages}" if total_pages else "")
            payload = self._request(
                "/v1/workouts", params={"page": page, "pageSize": page_size}
            )

            total_pages = payload.get("page_count", total_pages)
            workouts = payload.get("workouts", [])

            if not workouts:
                logger.info("Keine weiteren Workouts auf Seite %d.", page)
                return

            for workout in workouts:
                workout_id = workout.get("id")
                if workout_id and workout_id in known:
                    logger.info(
                        "Inkrementeller Sync: bekannte Workout-ID %s erreicht, stoppe.",
                        workout_id,
                    )
                    return
                yield workout

            # Letzte Seite erreicht?
            if total_pages is not None and page >= total_pages:
                logger.info("Letzte Seite (%d/%d) verarbeitet.", page, total_pages)
                return

            page += 1
            time.sleep(API_INTER_REQUEST_DELAY_SECONDS)
