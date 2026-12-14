"""Departure tracking via the Transitous MOTIS API.

The network lookup runs in a background thread. The display only reads the
cached next departure, so it never blocks.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone

import httpx

from core import settings

BASE_URL = "https://api.transitous.org/api"
USER_AGENT = "RPIDashMatrix/1.0 (+https://github.com/Toby406/RPIDashMatrix)"


def _parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class DepartureTracker:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.departure_url or BASE_URL).rstrip("/")
        self.station_name = settings.departure_station_name
        self.station_id = settings.departure_station_id or None
        self.line = settings.departure_line
        self.direction = settings.departure_direction
        self.walk_minutes = max(0, settings.departure_walk_minutes)
        self.refresh_seconds = max(10, settings.departure_refresh_seconds)

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.next_when = None
        self.error = None
        self.updated_at = 0.0

        self._client = httpx.Client(
            timeout=10.0,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="departures"
        )
        self._thread.start()

    # ------------------------------------------------------------------ loop

    def _run(self):
        try:
            while not self._stop.is_set():
                try:
                    self._refresh()
                except Exception as e:
                    with self._lock:
                        self.error = str(e)
                        self.updated_at = time.monotonic()
                self._stop.wait(self.refresh_seconds)
        finally:
            self._client.close()

    def _get(self, path: str, params: dict):
        response = self._client.get(f"{self.base_url}{path}", params=params)
        response.raise_for_status()
        return response.json()

    def _resolve_station(self):
        if self.station_id:
            return self.station_id

        locations = self._get(
            "/v1/geocode",
            {
                "text": self.station_name,
                "numResults": 5,
                "language": "de",
            },
        )
        if isinstance(locations, dict):
            locations = locations.get("locations", [])
        if not isinstance(locations, list):
            locations = []

        wanted = self.station_name.lower()
        tokens = [token for token in wanted.split() if token]
        chosen = None
        for location in locations:
            if location.get("type") not in (None, "STOP"):
                continue
            name = (location.get("name") or "").lower()
            if wanted in name or (tokens and all(t in name for t in tokens)):
                chosen = location
                break
        if not chosen:
            raise RuntimeError(f"Station not found: {self.station_name}")

        self.station_id = str(chosen["id"])
        return self.station_id

    def _refresh(self):
        station_id = self._resolve_station()
        data = self._get(
            "/v1/stoptimes",
            {"stopId": station_id, "n": 20},
        )
        events = data.get("stopTimes", []) if isinstance(data, dict) else []

        line_pattern = re.compile(
            rf"\b{re.escape(self.line)}\b", re.IGNORECASE
        )
        direction = self.direction.lower()
        now = datetime.now(timezone.utc)
        matches = []

        for event in events:
            if event.get("cancelled") or event.get("tripCancelled"):
                continue

            line = event.get("routeShortName") or event.get("displayName") or ""
            if not line_pattern.search(str(line)):
                continue
            headsign = event.get("headsign") or ""
            if direction not in headsign.lower():
                continue

            place = event.get("place") or {}
            when = _parse_time(
                place.get("departure") or place.get("scheduledDeparture")
            )
            if when is None:
                continue
            if when >= now:
                matches.append(when)

        matches.sort()
        with self._lock:
            self.next_when = matches[0] if matches else None
            self.error = None if matches else "No departure"
            self.updated_at = time.monotonic()

    # --------------------------------------------------------------- reading

    def snapshot(self):
        with self._lock:
            return self.next_when, self.error, self.updated_at

    def minutes_left(self):
        when, _, _ = self.snapshot()
        if when is None:
            return None
        return max(
            0,
            int((when - datetime.now(timezone.utc)).total_seconds() // 60),
        )

    def status(self):
        minutes = self.minutes_left()
        if minutes is None:
            return "unknown"
        if minutes >= self.walk_minutes + 3:
            return "green"
        if minutes >= self.walk_minutes:
            return "yellow"
        return "red"

    def stop(self):
        self._stop.set()
