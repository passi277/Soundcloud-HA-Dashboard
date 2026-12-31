"""What was found on YouTube and when. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from .played import Hits

# YouTube wants stored data deleted or fetched again after 30 days.
MAX_AGE = timedelta(days=29)
# Raise this when the search changes, to search again at once.
VERSION = 2


class YouTubeLog(Hits):
    """Remember IDs and dates, and nothing that was not confirmed for long."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        super().__init__(state)
        # When a hit was last seen at YouTube.
        self.fresh: dict[str, str] = dict(state.get("fresh", {}))
        self.videos: dict[str, str] = dict(state.get("videos", {}))
        # When a channel was found, and when its comments were searched.
        self.channels: dict[str, list[str | None]] = dict(state.get("channels", {}))
        # The chosen channels: ID, list of uploads and when it was looked up.
        self.chosen: dict[str, list[Any]] = dict(state.get("chosen", {}))
        self.searched: dict[str, str] = dict(state.get("searched", {}))
        # The names that were chosen in the last run.
        self.names: list[str] = list(state.get("names", ()))
        self.last_run: str | None = state.get("last_run")
        # Questions whose replies were read, how many there were, and when.
        self.threads: dict[str, list[Any]] = dict(state.get("threads", {}))
        # What the last run got: how many comments, and channels without them.
        self.comments: int | None = state.get("comments")
        self.closed: list[str] = list(state.get("closed", ()))
        if state.get("version") != VERSION:
            self.last_run = None
            self.channels = {key: [row[0], None] for key, row in self.channels.items()}

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {
            "hits": self.hits,
            "told": sorted(self.told),
            "fresh": self.fresh,
            "videos": self.videos,
            "channels": self.channels,
            "chosen": self.chosen,
            "searched": self.searched,
            "names": self.names,
            "last_run": self.last_run,
            "threads": self.threads,
            "comments": self.comments,
            "closed": self.closed,
            "version": VERSION,
        }

    def purge(self, today: date, chosen: Iterable[str]) -> None:
        """Forget what is too old and channels that are no longer chosen."""
        oldest = (today - MAX_AGE).isoformat()
        chosen = set(chosen)
        self.videos = {key: day for key, day in self.videos.items() if day >= oldest}
        self.channels = {k: row for k, row in self.channels.items() if row[0] >= oldest}
        self.chosen = {
            name: row
            for name, row in self.chosen.items()
            if name in chosen and row[2] >= oldest
        }
        self.threads = {k: row for k, row in self.threads.items() if row[1] >= oldest}
        if self.last_run is not None and self.last_run[:10] < oldest:
            self.comments, self.closed = None, []
        self.searched = {k: day for k, day in self.searched.items() if day >= oldest}
        for video in list(self.hits):
            if self.fresh.get(video, "") < oldest:
                self.forget(video)

    def forget(self, video: str) -> None:
        """Drop a video that is gone or not wanted."""
        self.hits.pop(video, None)
        self.fresh.pop(video, None)

    def note_channel(self, channel: str, today: date) -> None:
        """Remember a channel that belongs to the scene."""
        checked = self.channels.get(channel, [None, None])[1]
        self.channels[channel] = [today.isoformat(), checked]

    def next_channels(self, limit: int, today: date) -> list[str]:
        """Return the channels that were not looked at for the longest time."""
        chosen = {row[0] for row in self.chosen.values()}
        order = sorted(
            (row[1] or "", key)
            for key, row in self.channels.items()
            if key not in chosen and row[1] != today.isoformat()
        )
        return [key for _, key in order[:limit]]

    def confirm(self, comments: set[str], today: date) -> None:
        """Keep the hits that still exist. Comments that are gone are dropped."""
        for video, rows in list(self.hits.items()):
            left = [r for r in rows if "comment" not in r or r["comment"] in comments]
            if left:
                self.hits[video] = left
                self.fresh[video] = today.isoformat()
            else:
                self.forget(video)
