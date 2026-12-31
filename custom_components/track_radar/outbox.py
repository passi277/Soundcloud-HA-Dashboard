"""What was sent to whom, and what came of it. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, timedelta
from statistics import median
from typing import Any

PLAYLIST, REPOST = "playlist", "repost"
WAITING, BEFORE, NOTHING = "waiting", "before", "nothing"

# So long after sending a track the target is still looked at.
CHECK_PERIOD = timedelta(days=90)
KEEP = timedelta(days=365)
KEEP_DONE = timedelta(days=180)
MAX_SENT = 100
# Days to compare before and after, and how many are needed at least.
WINDOW, MIN_BEFORE, MIN_AFTER = 14, 7, 3


class Outbox:
    """The notes of the user, by URN and date only."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        self.sent: list[dict[str, Any]] = [dict(row) for row in state.get("sent", ())]
        # Entries of the list of things to do that are done, by hash.
        self.done: dict[str, str] = dict(state.get("done", {}))

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {"sent": self.sent, "done": self.done}

    def add(self, track: str, target: str, day: date, paid: bool) -> bool:
        """Note that a track was sent. Return whether there was room for it."""
        key = f"{track}|{target}"
        others = [row for row in self.sent if row["id"] != key]
        if len(others) >= MAX_SENT:
            return False
        self.sent = [
            *others,
            {
                "id": key,
                "track": track,
                "target": target,
                "day": day.isoformat(),
                "paid": paid,
                "checked": None,
                "how": None,
                "where": None,
                "found": None,
                # Was there already when it was noted, which is no success.
                "before": False,
            },
        ]
        return True

    def remove(self, key: str) -> None:
        """Forget an entry."""
        self.sent = [row for row in self.sent if row["id"] != key]

    def purge(self, today: date, uploads: Collection[str]) -> None:
        """Forget what is old and what belongs to deleted uploads."""
        oldest = (today - KEEP).isoformat()
        self.sent = [
            row for row in self.sent if row["day"] >= oldest and row["track"] in uploads
        ]
        limit = (today - KEEP_DONE).isoformat()
        self.done = {key: day for key, day in self.done.items() if day >= limit}

    def due(self, target: str, today: date) -> list[dict[str, Any]]:
        """Return the entries of a target to look at today."""
        limit = (today - CHECK_PERIOD).isoformat()
        return [
            row
            for row in self.sent
            if row["target"] == target
            and row["found"] is None
            and row["checked"] != today.isoformat()
            and row["day"] >= limit
        ]

    def state(self, row: Mapping[str, Any], today: date) -> str:
        """Return what became of an entry."""
        if row["found"] is not None:
            return BEFORE if row["before"] else row["how"]
        late = row["day"] < (today - CHECK_PERIOD).isoformat()
        return NOTHING if late else WAITING


def note_found(row: dict[str, Any], how: str, where: str | None, today: date) -> None:
    """Note that a track showed up at the target."""
    # The first look on the day of sending only shows what was there before.
    row["before"] = row["checked"] is None and row["day"] == today.isoformat()
    row |= {"how": how, "where": where, "found": today.isoformat()}


def _rate(plays: Sequence[int | None], start: int, end: int) -> float | None:
    if start < 0 or end <= start or plays[start] is None or plays[end] is None:
        return None
    return (plays[end] - plays[start]) / (end - start)  # type: ignore[operator]


def effect(
    dates: Sequence[str],
    plays: Sequence[int | None],
    others: Iterable[Sequence[int | None]],
    day: str,
) -> dict[str, Any] | None:
    """Compare the plays per day before and after a day.

    The other tracks show what would probably have happened anyway.
    """
    if day not in dates:
        return None
    at = dates.index(day)
    known = next((i for i, value in enumerate(plays) if value is not None), at)
    start, end = max(at - WINDOW, known), min(at + WINDOW, len(dates) - 1)
    before = _rate(plays, start, at) if at - start >= MIN_BEFORE else None
    after = _rate(plays, at, end) if end - at >= MIN_AFTER else None
    ratios = [
        last / first
        for other in others
        if before is not None
        and (first := _rate(other, start, at))
        and (last := _rate(other, at, end)) is not None
        and after is not None
    ]
    return {
        "before": None if before is None else round(before, 1),
        "after": None if after is None else round(after, 1),
        "days": end - at,
        "others": round(median(ratios), 2) if len(ratios) >= 3 else None,
    }
