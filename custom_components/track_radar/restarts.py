"""Keep restarts from causing many requests."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

# However often Home Assistant restarts, what is only kept in memory is not
# read more often than this.
START_INTERVAL = timedelta(hours=1)


class StartGuard:
    """Remember when something was last read because of a start."""

    def __init__(
        self,
        store: Store[dict[str, Any]],
        stored: dict[str, Any] | None,
        options: dict[str, Any],
    ) -> None:
        """Load the times. Changed settings need the data at once."""
        self._store = store
        self._options = options
        same = bool(stored) and stored["options"] == options
        self._times: dict[str, str] = dict(stored["times"]) if same else {}

    def wait(self, name: str) -> timedelta:
        """Return how long to wait before reading this again."""
        if name not in self._times:
            return timedelta(0)
        age = dt_util.utcnow() - datetime.fromisoformat(self._times[name])
        # A time in the future comes from a wrong clock.
        if age < timedelta(0):
            return timedelta(0)
        return max(START_INTERVAL - age, timedelta(0))

    async def async_note(self, name: str) -> None:
        """Remember a start before its requests, in case it is interrupted."""
        self._times[name] = dt_util.utcnow().isoformat()
        await self._store.async_save({"times": self._times, "options": self._options})
