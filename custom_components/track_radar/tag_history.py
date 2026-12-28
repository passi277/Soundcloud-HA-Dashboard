"""Compare plays before and after a change of tags. Does not import Home Assistant.

Only the user's own tracks are stored: tags, dates and play counts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

from .api import Track
from .scene import ABOVE, BELOW, TOO_FEW, UNCLEAR, track_tags

# How long to look before and after a change, and the least that is needed.
WINDOW = timedelta(days=28)
MIN_WINDOW = timedelta(days=7)
MIN_CONTROLS = 3
# Fewer plays than this in both periods together say nothing.
MIN_PLAYS = 30

SAMPLE_EVERY = timedelta(hours=20)
KEEP_CHANGES = timedelta(days=180)
KEEP_SAMPLES = KEEP_CHANGES + WINDOW

WAITING = "waiting"
NO_BASELINE = "no_baseline"

type Sample = tuple[datetime, int]


def _rate(samples: list[Sample], start: datetime, end: datetime) -> float | None:
    """Return the plays per day between two moments."""
    inside = [s for s in samples if start <= s[0] <= end]
    if len(inside) < 2 or inside[-1][0] - inside[0][0] < MIN_WINDOW:
        return None
    days = (inside[-1][0] - inside[0][0]) / timedelta(days=1)
    # Plays can drop when SoundCloud corrects them.
    return max(0.0, (inside[-1][1] - inside[0][1]) / days)


class TagHistory:
    """Remember tags and plays of the own tracks, and find changed tags."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        self._tracks: dict[str, dict[str, Any]] = {
            urn: dict(item) for urn, item in (state or {}).get("tracks", {}).items()
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {"tracks": self._tracks}

    def record(self, tracks: Iterable[Track], now: datetime) -> bool:
        """Take note of the current numbers. Return whether anything changed."""
        dirty = False
        for track in tracks:
            tags = track_tags(track)
            item = self._tracks.get(track.urn)
            changed = item is not None and set(item["tags"]) != tags.keys()
            if item is None:
                item = {"tags": tags, "samples": [], "changes": []}
                self._tracks[track.urn] = item
            if item.get("seen") != now.date().isoformat():
                item["seen"] = now.date().isoformat()
                dirty = True
            if changed:
                self._add_change(item, tags, now)
                item["tags"] = tags
                dirty = True
            samples = item["samples"]
            due = (
                not samples
                or now - datetime.fromisoformat(samples[-1][0]) >= SAMPLE_EVERY
            )
            if track.plays is not None and (due or changed):
                samples.append([now.isoformat(), track.plays])
                dirty = True
        return self._purge(now) or dirty

    @staticmethod
    def _add_change(item: dict[str, Any], tags: dict[str, str], now: datetime) -> None:
        """Add a change. Corrections within a day belong to the same change."""
        before = item["tags"]
        changes = item["changes"]
        if changes and now - datetime.fromisoformat(changes[-1]["at"]) < timedelta(
            days=1
        ):
            before = changes.pop()["before"]
        if before.keys() != tags.keys():
            changes.append({"at": now.isoformat(), "before": before, "after": tags})

    def _purge(self, now: datetime) -> bool:
        """Delete what is too old, and tracks that are gone for long."""
        dirty = False
        for urn, item in list(self._tracks.items()):
            samples = [
                s
                for s in item["samples"]
                if now - datetime.fromisoformat(s[0]) <= KEEP_SAMPLES
            ]
            changes = [
                c
                for c in item["changes"]
                if now - datetime.fromisoformat(c["at"]) <= KEEP_CHANGES
            ]
            if len(samples) != len(item["samples"]) or len(changes) != len(
                item["changes"]
            ):
                dirty = True
                item["samples"], item["changes"] = samples, changes
            if (now.date() - date.fromisoformat(item["seen"])) > KEEP_SAMPLES:
                dirty = True
                del self._tracks[urn]
        return dirty

    def _samples(self, urn: str) -> list[Sample]:
        return [
            (datetime.fromisoformat(at), plays)
            for at, plays in self._tracks[urn]["samples"]
        ]

    def _change_times(self, urn: str) -> list[datetime]:
        return [datetime.fromisoformat(c["at"]) for c in self._tracks[urn]["changes"]]

    def baseline_ready(self, tracks: Iterable[Track]) -> datetime | None:
        """Return from when on a change of any current track can be measured."""
        starts = [
            datetime.fromisoformat(item["samples"][0][0])
            for track in tracks
            if (item := self._tracks.get(track.urn)) and item["samples"]
        ]
        return max(starts) + MIN_WINDOW if starts else None

    def report(self, tracks: Iterable[Track], now: datetime) -> list[dict[str, Any]]:
        """Return all changes of the current tracks, latest first."""
        current = {t.urn: t for t in tracks if t.urn in self._tracks}
        found = [
            (at, self._describe(urn, change, at, current, now))
            for urn in current
            for change in self._tracks[urn]["changes"]
            for at in [datetime.fromisoformat(change["at"])]
        ]
        return [row for _, row in sorted(found, key=lambda x: x[0], reverse=True)]

    def _describe(
        self,
        urn: str,
        change: dict[str, Any],
        at: datetime,
        current: dict[str, Track],
        now: datetime,
    ) -> dict[str, Any]:
        before, after = change["before"], change["after"]
        # Another change of the same track ends the period.
        others = [t for t in self._change_times(urn) if t != at]
        start = max([at - WINDOW, *(t for t in others if t < at)])
        end = min([at + WINDOW, now, *(t for t in others if t > at)])
        row: dict[str, Any] = {
            "urn": urn,
            "track": current[urn].title,
            "url": current[urn].permalink_url,
            "changed_at": change["at"],
            "added": [tag for key, tag in after.items() if key not in before],
            "removed": [tag for key, tag in before.items() if key not in after],
            "days": (end - at).days,
            "final": end < now,
            "before": None,
            "after": None,
            "ratio": None,
            "others": None,
            "controls": 0,
            "status": WAITING,
        }
        old = self._rate_of(urn, start, at)
        new = self._rate_of(urn, at, end)
        if old is None:
            return row | {"status": NO_BASELINE}
        row["before"] = round(old, 1)
        if new is None:
            return row | {"status": TOO_FEW if row["final"] else WAITING}
        row["after"] = round(new, 1)
        plays = old * ((at - start) / timedelta(days=1)) + new * row["days"]
        if old == 0 or plays < MIN_PLAYS:
            return row | {"status": TOO_FEW}
        row["ratio"] = round(new / old, 2)

        # The same periods of tracks whose tags stayed the same show what would
        # probably have happened anyway.
        controls = []
        for other in current:
            if other == urn or any(
                start <= t <= end for t in self._change_times(other)
            ):
                continue
            base = self._rate_of(other, start, at)
            later = self._rate_of(other, at, end)
            if base and later is not None:
                controls.append(later / base)
        row["controls"] = len(controls)
        if len(controls) < MIN_CONTROLS:
            return row | {"status": TOO_FEW}
        row["others"] = round(median(controls), 2)
        ratio = new / old
        return row | {
            "status": ABOVE
            if ratio > max(controls)
            else BELOW
            if ratio < min(controls)
            else UNCLEAR
        }

    def _rate_of(self, urn: str, start: datetime, end: datetime) -> float | None:
        return _rate(self._samples(urn), start, end)
