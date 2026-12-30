"""What changed between two updates of the own counters."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from .api.models import Profile, Track
from .counter_log import COUNTERS


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The numbers of one update."""

    taken_at: datetime
    profile: Profile
    uploads: Collection[Track]
    complete: bool


@dataclass(frozen=True, slots=True)
class News:
    """Differences since the update before. They can be negative."""

    since: datetime
    followers: int
    counters: dict[str, int]
    new_uploads: int
    # The own upload with the most new plays.
    top_title: str | None
    top_plays: int

    def __bool__(self) -> bool:
        """Return whether anything changed."""
        return bool(self.followers or self.new_uploads or any(self.counters.values()))


def compare(old: Snapshot, new: Snapshot) -> News:
    """Return what changed. A number unknown on either side does not count."""
    before = {track.urn: track for track in old.uploads}
    counters = dict.fromkeys(COUNTERS, 0)
    new_uploads = 0
    top_title, top_plays = None, 0
    for track in new.uploads:
        previous = before.get(track.urn)
        if previous is None:
            if not old.complete:
                # It may have been there all along.
                continue
            new_uploads += 1
        for name in COUNTERS:
            now = getattr(track, name)
            then = 0 if previous is None else getattr(previous, name)
            if now is None or then is None:
                continue
            counters[name] += now - then
            if name == "plays" and now - then > top_plays:
                top_title, top_plays = track.title, now - then
    followers = 0
    if None not in (new.profile.followers, old.profile.followers):
        followers = new.profile.followers - old.profile.followers
    return News(old.taken_at, followers, counters, new_uploads, top_title, top_plays)
