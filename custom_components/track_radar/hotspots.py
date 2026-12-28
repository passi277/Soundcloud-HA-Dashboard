"""Find positions where comments pile up. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .api import CommentMark

# About the length of a short clip.
WINDOW_MS = 15_000
MIN_PEOPLE = 3
MAX_HOTSPOTS = 3


@dataclass(frozen=True, slots=True)
class Hotspot:
    """A part of a track on which several people commented."""

    start_ms: int
    end_ms: int
    people: int


def find_hotspots(
    marks: Iterable[CommentMark],
    *,
    ignore_urn: str | None = None,
    window_ms: int = WINDOW_MS,
    min_people: int = MIN_PEOPLE,
) -> list[Hotspot]:
    """Return the strongest parts that do not overlap, best first.

    Each person counts once per part, however often they commented there.
    Comments at 0 say nothing about a position and are ignored.
    """
    left = sorted(
        (mark.position_ms, mark.user_urn)
        for mark in marks
        if mark.position_ms > 0 and mark.user_urn != ignore_urn
    )
    hotspots: list[Hotspot] = []
    while len(hotspots) < MAX_HOTSPOTS:
        best: Hotspot | None = None
        for index, (start, _) in enumerate(left):
            people: set[str] = set()
            end = start
            for position, urn in left[index:]:
                if position >= start + window_ms:
                    break
                people.add(urn)
                end = position
            if best is None or len(people) > best.people:
                best = Hotspot(start, end, len(people))
        if best is None or best.people < min_people:
            break
        hotspots.append(best)
        # Keep a full window of distance, so that one long pile of comments
        # is not reported several times.
        left = [
            item
            for item in left
            if not best.start_ms - window_ms < item[0] < best.end_ms + window_ms
        ]
    return hotspots
