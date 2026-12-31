"""How far a search is. Kept in memory only, without names."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import wraps
import time
from typing import Any, Protocol

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

# With fewer steps the time that is left cannot be told.
MIN_STEPS = 3


class Progress:
    """The step a search is at."""

    def __init__(self) -> None:
        """Start with a search that did not run yet."""
        self.running = False
        # When a search that has to wait begins, or the one it comes after.
        self.starts_at: datetime | None = None
        self.after: str | None = None
        self.ended_at: datetime | None = None
        self._step: str | None = None
        self._done = 0
        self._total: int | None = None
        self._since = 0.0

    def start(self) -> None:
        """Begin a run."""
        self.running, self.starts_at, self.after = True, None, None
        self._step = None

    def end(self) -> None:
        """Finish a run, however it went."""
        self.running, self.ended_at = False, dt_util.utcnow()

    def step(self, name: str, total: int | None = None) -> None:
        """Begin a step of the run, with its size if that is known."""
        self._step, self._done, self._total = name, 0, total
        self._since = time.monotonic()

    def advance(self, by: int = 1) -> None:
        """Note that a part of the step is done."""
        self._done += by

    def as_row(self) -> dict[str, Any]:
        """Describe the step."""
        done, left = self._done, None
        if self._total is not None:
            done = min(done, self._total)
            if done >= MIN_STEPS:
                spent = time.monotonic() - self._since
                left = round(spent / done * (self._total - done))
        return {"step": self._step, "done": done, "total": self._total, "left": left}


class _Tracked(Protocol):
    progress: Progress


def tracked[C: _Tracked, T](
    update: Callable[[C], Awaitable[T]],
) -> Callable[[C], Awaitable[T]]:
    """Note when an update runs."""

    @wraps(update)
    async def run(self: C) -> T:
        self.progress.start()
        try:
            return await update(self)
        finally:
            self.progress.end()

    return run


def describe(coordinator: DataUpdateCoordinator[Any]) -> dict[str, Any]:
    """Return what a search is doing right now."""
    progress: Progress = coordinator.progress  # type: ignore[attr-defined]
    if progress.running:
        return {"state": "running", **progress.as_row()}
    if progress.starts_at:
        return {"state": "waiting", "at": progress.starts_at.isoformat()}
    if not coordinator.last_update_success:
        wait = getattr(coordinator.last_exception, "retry_after", None)
        interval = coordinator.update_interval
        at = None
        if progress.ended_at and (wait or interval):
            seconds = wait or interval.total_seconds()
            at = dt_util.utc_from_timestamp(progress.ended_at.timestamp() + seconds)
        return {"state": "failed", "at": at.isoformat() if at else None}
    if coordinator.data is None:
        return {"state": "queued", "after": progress.after}
    return {"state": "done"}
