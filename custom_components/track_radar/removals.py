"""Notice likes, reposts, comments and followers that disappear.

Does not import Home Assistant. Stores IDs and dates, never names or texts.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

# A list may have a gap for a moment. An entry only counts as removed when it is
# still missing after this time.
CONFIRM_AFTER = timedelta(hours=12)


@dataclass(frozen=True, slots=True)
class Entry:
    """One entry of a list. The ID is the account, or the comment."""

    id: str
    user_urn: str
    position_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Removal:
    """An entry that is missing since the given time."""

    kind: str
    # None for followers.
    track_urn: str | None
    user_urn: str
    position_ms: int | None
    at: str
    confirmed: bool


class PresenceLog:
    """Compare every list with the one before."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        self.since: str | None = state.get("since")
        # "kind track" -> entry ID -> [missing since, account, position]
        self._lists: dict[str, dict[str, list[Any]]] = {
            key: dict(entries) for key, entries in state.get("lists", {}).items()
        }
        self._removed: list[dict[str, Any]] = list(state.get("removed", ()))

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {"since": self.since, "lists": self._lists, "removed": self._removed}

    def update(
        self,
        kind: str,
        track_urn: str | None,
        entries: Iterable[Entry],
        now: datetime,
    ) -> None:
        """Record a complete list. The first one is only the starting point."""
        self.since = self.since or now.isoformat()
        key = f"{kind} {track_urn or ''}"
        current = {entry.id: entry for entry in entries}
        result: dict[str, list[Any]] = {
            entry.id: [None, entry.user_urn, entry.position_ms]
            for entry in current.values()
        }
        for entry_id, (missing, user_urn, position) in self._lists.get(key, {}).items():
            if entry_id in current:
                continue
            missing = missing or now.isoformat()
            if now - datetime.fromisoformat(missing) < CONFIRM_AFTER:
                result[entry_id] = [missing, user_urn, position]
                continue
            self._removed.append(
                {
                    "kind": kind,
                    "track": track_urn,
                    "id": entry_id,
                    "user": user_urn,
                    "position": position,
                    "at": missing,
                }
            )
        # Whoever came back is no longer missing.
        self._removed = [
            row
            for row in self._removed
            if (row["kind"], row["track"]) != (kind, track_urn)
            or row["id"] not in current
        ]
        self._lists[key] = result

    def forget(
        self, tracks: Collection[str], now: datetime, retention_days: int
    ) -> None:
        """Drop the lists of tracks that are gone, and old removals."""
        self._lists = {
            key: entries
            for key, entries in self._lists.items()
            if not (urn := key.split(" ", 1)[1]) or urn in tracks
        }
        oldest = now - timedelta(days=retention_days)
        self._removed = [
            row
            for row in self._removed
            if (row["track"] is None or row["track"] in tracks)
            and datetime.fromisoformat(row["at"]) > oldest
        ]

    def removals(self) -> list[Removal]:
        """Return everything that is missing, newest first."""
        found = [
            Removal(
                row["kind"],
                row["track"],
                row["user"],
                row["position"],
                row["at"],
                True,
            )
            for row in self._removed
        ]
        for key, entries in self._lists.items():
            kind, urn = key.split(" ", 1)
            found += [
                Removal(kind, urn or None, user, position, missing, False)
                for missing, user, position in entries.values()
                if missing
            ]
        return sorted(found, key=lambda row: row.at, reverse=True)
