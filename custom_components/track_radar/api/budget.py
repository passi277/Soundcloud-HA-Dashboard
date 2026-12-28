"""Daily budget for requests that may count as "list likes"."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import time

from .exceptions import ApiError

# The documented limit is 500 per 24 hours. Whether reading the likes of a track
# counts is not documented, so assume that it does and stay well below.
MAX_LIKES_REQUESTS = 400
WINDOW = 24 * 3600


class LikesBudgetError(ApiError):
    """The budget for the last 24 hours is used up."""


class LikesBudget:
    """Count requests over a sliding window."""

    def __init__(
        self,
        used: Iterable[float] = (),
        *,
        limit: int = MAX_LIKES_REQUESTS,
        now: Callable[[], float] = time.time,
    ) -> None:
        """Initialize the budget with the times of earlier requests."""
        self._used = list(used)
        self._limit = limit
        self._now = now

    @property
    def used(self) -> list[float]:
        """Return the times of all requests that still count."""
        now = self._now()
        # A time in the future comes from a wrong clock. Let it count from now.
        self._used = [min(at, now) for at in self._used if at > now - WINDOW]
        return list(self._used)

    @property
    def left(self) -> int:
        """Return how many requests are still possible now."""
        return self._limit - len(self.used)

    def take(self) -> None:
        """Count one request, or refuse it."""
        if len(self.used) >= self._limit:
            raise LikesBudgetError("Daily budget for reading likes is used up")
        self._used.append(int(self._now()))
