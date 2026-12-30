"""The look back at the week: when it is due, since when, and the best tag tip."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from .api import Track
from .news import News, Snapshot, compare, load_snapshot
from .scene import ABOVE
from .tag_advice import advise
from .tag_history import WINDOW, TagHistory

SUNDAY = 6
HOUR = 18
# A shorter period says too little, so the first review may wait a week longer.
MIN_PERIOD = timedelta(days=3)
MAX_TIP_TAGS = 3


class WeekLog:
    """Remember the numbers at the last review. Does not import Home Assistant."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        self._reported: datetime | None = None
        self._base: Snapshot | None = None
        self._plays: int | None = state.get("plays")
        if state and (base := load_snapshot(state["base"])):
            self._base = base
            self._reported = datetime.fromisoformat(state["reported"])

    @property
    def started(self) -> bool:
        """Return whether there is something to compare with."""
        return self._base is not None

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        if self._base is None or self._reported is None:
            return {}
        return {
            "reported": self._reported.isoformat(),
            "plays": self._plays,
            "base": self._base.as_dict(),
        }

    def start(self, current: Snapshot, now: datetime) -> None:
        """Compare with these numbers from now on."""
        self._base, self._reported = current, now

    def due(self, now: datetime) -> bool:
        """Return whether a Sunday evening passed since the last review.

        The time must be local.
        """
        if self._reported is None:
            return False
        evening = now.replace(hour=HOUR, minute=0, second=0, microsecond=0)
        evening -= timedelta(days=(now.weekday() - SUNDAY) % 7)
        if evening > now:
            evening -= timedelta(days=7)
        return evening - self._reported >= MIN_PERIOD

    def review(self, current: Snapshot, now: datetime) -> tuple[News, int | None]:
        """Return what changed and the new plays of the week before."""
        assert self._base is not None  # noqa: S101
        news, before = compare(self._base, current), self._plays
        self._plays = news.counters["plays"]
        self.start(current, now)
        return news, before


def tag_tip(
    report: dict[str, Any] | None,
    tracks: Iterable[Track],
    kinds: Mapping[str, str],
    genres: Mapping[str, Iterable[str]],
    history: TagHistory,
    now: datetime,
) -> dict[str, Any] | None:
    """Return the most useful change of tags, or None.

    A mistake comes first, then the track that lacks the most proven tags. A track
    whose tags changed lately is still being measured and must stay as it is.
    """
    if report is None:
        return None
    tracks = list(tracks)
    measured = {
        row["urn"]
        for row in history.report(tracks, now)
        if now - datetime.fromisoformat(row["changed_at"]) < WINDOW
    }
    best: dict[str, Any] | None = None
    for track in sorted(tracks, key=lambda track: -(track.plays or 0)):
        if track.urn in measured:
            continue
        (advice,) = advise(report, [track], kinds, genres)
        if advice["mistakes"]:
            mistake = advice["mistakes"][0]
            return {"title": track.title, "join": mistake["suggestion"], "add": []}
        add = [
            row["tag"]
            for row in advice["tags"]
            if row["status"] == ABOVE and not row["reason"].startswith("keep")
        ][:MAX_TIP_TAGS]
        if add and (best is None or len(add) > len(best["add"])):
            best = {"title": track.title, "join": None, "add": add}
    return best
