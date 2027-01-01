"""Notice likes, reposts, comments and followers that come and go.

Does not import Home Assistant. Stores IDs and dates, never names or texts.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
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
    # Since when it was there, if that was noticed.
    came: str | None = None


@dataclass(frozen=True, slots=True)
class Addition:
    """An entry that is new since the given time."""

    kind: str
    track_urn: str | None
    user_urn: str
    position_ms: int | None
    at: str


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
        self._added: list[dict[str, Any]] = list(state.get("added", ()))

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {
            "since": self.since,
            "lists": self._lists,
            "removed": self._removed,
            "added": self._added,
        }

    def update(
        self,
        kind: str,
        track_urn: str | None,
        entries: Iterable[Entry],
        now: datetime,
        *,
        from_start: bool = False,
    ) -> None:
        """Record a complete list.

        The first one is only the starting point, unless the list is known from
        its start because the track is new.
        """
        self.since = self.since or now.isoformat()
        key = f"{kind} {track_urn or ''}"
        current = {entry.id: entry for entry in entries}
        result: dict[str, list[Any]] = {
            entry.id: [None, entry.user_urn, entry.position_ms]
            for entry in current.values()
        }
        before = self._lists.get(key)
        if before is not None or from_start:
            # Whoever comes back is not new.
            known = (before or {}).keys() | {
                row["id"]
                for row in self._removed
                if (row["kind"], row["track"]) == (kind, track_urn)
            }
            self._added += [
                {
                    "kind": kind,
                    "track": track_urn,
                    "user": entry.user_urn,
                    "position": entry.position_ms,
                    "at": now.isoformat(),
                }
                for entry in current.values()
                if entry.id not in known
            ]
        for entry_id, (missing, user_urn, position) in (before or {}).items():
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
        self._removed, self._added = (
            [
                row
                for row in rows
                if (row["track"] is None or row["track"] in tracks)
                and datetime.fromisoformat(row["at"]) > oldest
            ]
            for rows in (self._removed, self._added)
        )

    def unconfirmed(self) -> dict[tuple[str, str | None], datetime]:
        """Return the lists with missing entries and when to look again."""
        found: dict[tuple[str, str | None], datetime] = {}
        for key, entries in self._lists.items():
            if missing := [value[0] for value in entries.values() if value[0]]:
                kind, urn = key.split(" ", 1)
                found[kind, urn or None] = (
                    datetime.fromisoformat(min(missing)) + CONFIRM_AFTER
                )
        return found

    def additions(self) -> list[Addition]:
        """Return everything that is new and still there, newest first."""
        gone = {_key(row) for row in self.removals()}
        found = [
            Addition(row["kind"], row["track"], row["user"], row["position"], row["at"])
            for row in self._added
        ]
        return sorted(
            (row for row in found if _key(row) not in gone),
            key=lambda row: row.at,
            reverse=True,
        )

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
        came = {
            (row["kind"], row["track"], row["user"], row["position"]): row["at"]
            for row in self._added
        }
        return sorted(
            (replace(row, came=came.get(_key(row))) for row in found),
            key=lambda row: row.at,
            reverse=True,
        )


def _key(row: Addition | Removal) -> tuple[str, str | None, str, int | None]:
    return row.kind, row.track_urn, row.user_urn, row.position_ms
