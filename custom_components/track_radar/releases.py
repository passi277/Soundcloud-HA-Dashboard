"""Compare releases at the same age. Does not import Home Assistant.

Only the user's own uploads are stored: dates and counters.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from .api import Track
from .scene import parse_time

DAY = timedelta(days=1)
LAST_DAY = 30
MILESTONES = (1, 7, 30)
# Do not guess a value across a longer gap, for example while the system was off.
MAX_GAP = timedelta(hours=36)
FORGET_AFTER = timedelta(days=30)


def _counters(track: Track) -> list[int | None]:
    return [track.plays, track.likes, track.reposts]


class ReleaseLog:
    """Remember the counters of every upload on its first 30 days."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        self._checked: str | None = state.get("checked")
        self._uploads: dict[str, dict[str, Any]] = {
            urn: dict(item) for urn, item in state.get("uploads", {}).items()
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {"checked": self._checked, "uploads": self._uploads}

    def record(
        self, tracks: Iterable[Track], now: datetime, *, complete: bool
    ) -> list[tuple[str, int]]:
        """Take note of the current counters. Return the milestones just reached."""
        reached = []
        for track in tracks:
            item = self._uploads.get(track.urn)
            if item is None:
                item = self._uploads[track.urn] = self._start(track, now)
            item["seen"] = now.isoformat()
            before = set(item["days"])
            self._fill(item, track, now)
            reached += [
                (track.urn, day)
                for day in MILESTONES
                if str(day) in item["days"].keys() - before
            ]
        if complete:
            self._checked = now.isoformat()
            self._uploads = {
                urn: item
                for urn, item in self._uploads.items()
                if now - datetime.fromisoformat(item["seen"]) <= FORGET_AFTER
            }
        return reached

    def _start(self, track: Track, now: datetime) -> dict[str, Any]:
        created = parse_time(track.created_at)
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        start = min(created or now, now)
        if self._checked is None:
            return {"start": start.isoformat(), "last": None, "days": {}}
        # An upload can be private at first, so its age counts from when it
        # appeared and not from when the file was uploaded.
        start = max(start, datetime.fromisoformat(self._checked))
        return {
            "start": start.isoformat(),
            "last": [start.isoformat(), [0, 0, 0]],
            "days": {},
        }

    @staticmethod
    def _fill(item: dict[str, Any], track: Track, now: datetime) -> None:
        """Work out the counters at the full days since the last look."""
        start = datetime.fromisoformat(item["start"])
        if now - start > (LAST_DAY + 2) * DAY:
            item["last"] = None
            return
        values = _counters(track)
        if item["last"]:
            before = datetime.fromisoformat(item["last"][0])
            for day in range(1, LAST_DAY + 1):
                at = start + day * DAY
                if not before < at <= now or now - before > MAX_GAP:
                    continue
                part = (at - before) / (now - before)
                item["days"][str(day)] = [
                    None if a is None or b is None else round(a + (b - a) * part)
                    for a, b in zip(item["last"][1], values, strict=True)
                ]
        item["last"] = [now.isoformat(), values]

    def appeared_after(self, urn: str, moment: datetime) -> bool:
        """Return whether an upload became public after a moment."""
        item = self._uploads.get(urn)
        return item is not None and datetime.fromisoformat(item["start"]) > moment

    def _plays(self, urn: str, day: int) -> int | None:
        values = self._uploads[urn]["days"].get(str(day))
        return values[0] if values else None

    def report(self, urns: Collection[str]) -> list[dict[str, Any]]:
        """Compare every release with the earlier ones, latest first."""
        order = sorted(
            (urn for urn in urns if urn in self._uploads),
            key=lambda urn: datetime.fromisoformat(self._uploads[urn]["start"]),
        )
        rows = []
        for index, urn in enumerate(order):
            days = self._uploads[urn]["days"]
            if not days:
                continue
            latest = max(map(int, days))
            usual: list[float | None] = []
            counts: list[int] = []
            for day in range(1, LAST_DAY + 1):
                others = [
                    plays
                    for other in order[:index]
                    if (plays := self._plays(other, day)) is not None
                ]
                usual.append(median(others) if others else None)
                counts.append(len(others))

            def describe(
                day: int,
                days: dict[str, Any] = days,
                usual: list[float | None] = usual,
                counts: list[int] = counts,
            ) -> dict[str, Any]:
                plays, likes, reposts = days.get(str(day)) or (None, None, None)
                base = usual[day - 1]
                return {
                    "day": day,
                    "plays": plays,
                    "likes": likes,
                    "reposts": reposts,
                    "usual": base,
                    "releases": counts[day - 1],
                    "ratio": round(plays / base, 2)
                    if plays is not None and base
                    else None,
                }

            rows.append(
                {
                    "id": urn,
                    "start": self._uploads[urn]["start"],
                    "plays": [self._plays(urn, d) for d in range(1, LAST_DAY + 1)],
                    "usual": usual,
                    "latest": describe(latest),
                    "milestones": [describe(day) for day in MILESTONES],
                }
            )
        return rows[::-1]
