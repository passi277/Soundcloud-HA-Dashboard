"""Daily counters of uploads without entities. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from .api import Track

COUNTERS = ("plays", "likes", "reposts", "comments", "downloads")
KEEP_DAYS = 400


class CounterLog:
    """Keep the last counters of every day."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        # URN -> day -> counters in the order of COUNTERS
        self._days: dict[str, dict[str, list[int | None]]] = {
            urn: dict(days) for urn, days in (state or {}).items()
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return self._days

    def record(self, tracks: Iterable[Track], today: date, *, complete: bool) -> None:
        """Record the counters of today and drop what is too old or gone."""
        current = {track.urn: track for track in tracks}
        for urn, track in current.items():
            self._days.setdefault(urn, {})[today.isoformat()] = [
                getattr(track, name) for name in COUNTERS
            ]
        oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
        self._days = {
            urn: {day: values for day, values in days.items() if day > oldest}
            for urn, days in self._days.items()
            if urn in current or not complete
        }

    def series(self, urn: str, counter: str) -> dict[date, int]:
        """Return the known values of a counter by day."""
        index = COUNTERS.index(counter)
        return {
            date.fromisoformat(day): value
            for day, values in self._days.get(urn, {}).items()
            if (value := values[index]) is not None
        }
