"""Evaluate who supports the tracks. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
import hmac
import secrets
from typing import Any

from yarl import URL

from .api import Account
from .selection import contains_word

LIKES = "likes"
REPOSTS = "reposts"

# A single like is not enough for the ranking.
MIN_POINTS = 2

# (track URN, kind) -> accounts
type AccountLists = Mapping[tuple[str, str], Iterable[Account]]


@dataclass(slots=True)
class Supporter:
    """An account with everything it did for the tracks. Kept in memory only."""

    urn: str
    username: str
    permalink_url: str | None
    followers: int | None
    liked: set[str] = field(default_factory=set)
    reposted: set[str] = field(default_factory=set)
    new_since: date | None = None

    @property
    def tracks(self) -> set[str]:
        """Return the tracks that were liked or reposted, each once."""
        return self.liked | self.reposted

    @property
    def sort_key(self) -> tuple[int, str]:
        """Sort by followers, largest first, unknown last."""
        followers = -1 if self.followers is None else self.followers
        return (-followers, self.username.casefold())


def is_excluded(account: Account, excluded: Iterable[str]) -> bool:
    """Return whether an account is a platform or repost channel to skip.

    An entry is either a profile URL or a word in the name or profile address.
    """
    slug = ""
    if account.permalink_url:
        slug = URL(account.permalink_url).path.strip("/").casefold()
    for entry in excluded:
        if "soundcloud.com/" in entry.casefold():
            wanted = entry.casefold().split("soundcloud.com/", 1)[1]
            if slug and slug == wanted.split("?")[0].strip("/"):
                return True
        elif contains_word(account.username, entry) or contains_word(slug, entry):
            return True
    return False


def merge(
    lists: AccountLists, own_urn: str, excluded: Iterable[str]
) -> dict[str, Supporter]:
    """Combine all lists into one entry per account."""
    excluded = tuple(excluded)
    supporters: dict[str, Supporter] = {}
    for (track_urn, kind), accounts in lists.items():
        for account in accounts:
            if account.urn == own_urn or is_excluded(account, excluded):
                continue
            entry = supporters.get(account.urn)
            if entry is None:
                entry = supporters[account.urn] = Supporter(
                    account.urn,
                    account.username,
                    account.permalink_url,
                    account.followers,
                )
            elif entry.followers is None:
                entry.followers = account.followers
            (entry.liked if kind == LIKES else entry.reposted).add(track_urn)
    return supporters


def well_known(supporters: Iterable[Supporter], threshold: int) -> list[Supporter]:
    """Return accounts at or above the threshold, largest first."""
    return sorted(
        (s for s in supporters if s.followers is not None and s.followers >= threshold),
        key=lambda s: s.sort_key,
    )


def superfans(supporters: Iterable[Supporter], min_tracks: int) -> list[Supporter]:
    """Return accounts that support several tracks, most tracks first."""
    return sorted(
        (s for s in supporters if len(s.tracks) >= min_tracks),
        key=lambda s: (-len(s.tracks), *s.sort_key),
    )


@dataclass(frozen=True, slots=True)
class Ranked:
    """What an account did for the tracks, in numbers."""

    account: Supporter
    commented: int
    tracks: int
    points: int


def best_supporters(
    supporters: Iterable[Supporter],
    commented: Mapping[str, Iterable[str]],
    uploads: Collection[str],
) -> list[Ranked]:
    """Rank accounts by what they do, not by how large they are.

    Each counts once per track. A repost is seen by others and costs the most
    commitment, a like the least. The page counts the same way.
    """
    rows = []
    for account in supporters:
        comments = {urn for urn in commented.get(account.urn, ()) if urn in uploads}
        reposted = {urn for urn in account.reposted if urn in uploads}
        liked = {urn for urn in account.liked if urn in uploads}
        points = 3 * len(reposted) + 2 * len(comments) + len(liked)
        if points >= MIN_POINTS:
            tracks = len(reposted | comments | liked)
            rows.append(Ranked(account, len(comments), tracks, points))
    return sorted(
        rows, key=lambda r: (-r.points, -r.tracks, r.account.username.casefold())
    )


class SeenAccounts:
    """Remember which well-known accounts were seen before.

    Stores a keyed hash and dates per account, no names and no IDs. The key
    lies next to the hashes, so this is pseudonymous and not anonymous data.
    """

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        self._key: str = state.get("key") or secrets.token_hex(32)
        self._last_run: str | None = state.get("last_run")
        self._settings: Any = state.get("settings")
        # Lists that were not readable when the starting point was recorded.
        self._pending: set[str] = set(state.get("pending", ()))
        # hash -> [last seen, new since or None]
        self._seen: dict[str, list[str | None]] = {
            key: list(value) for key, value in state.get("seen", {}).items()
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {
            "key": self._key,
            "last_run": self._last_run,
            "settings": self._settings,
            "pending": sorted(self._pending),
            "seen": self._seen,
        }

    def _hash(self, urn: str) -> str:
        return hmac.new(
            bytes.fromhex(self._key), urn.encode(), hashlib.sha256
        ).hexdigest()

    def purge(self, today: date, retention_days: int) -> None:
        """Delete accounts that were not seen for too long."""
        oldest = (today - timedelta(days=retention_days)).isoformat()
        self._seen = {
            key: value for key, value in self._seen.items() if (value[0] or "") > oldest
        }
        if self._last_run is not None and self._last_run <= oldest:
            # Everything is forgotten, so record a new starting point.
            self._last_run = None

    def update(
        self,
        known: Iterable[Supporter],
        *,
        read: set[tuple[str, str]],
        failed: set[tuple[str, str]],
        settings: Any,
        today: date,
        retention_days: int,
    ) -> int:
        """Record the current accounts and return how many are new.

        Nothing is reported on the first run and after a change of settings
        that decides who counts, because everyone would look new then.
        """
        self.purge(today, retention_days)
        silent = self._last_run is None or self._settings != settings
        pending = {tuple(item.split(" ", 1)) for item in self._pending}

        new = 0
        for supporter in known:
            key = self._hash(supporter.urn)
            entry = self._seen.get(key)
            if entry is None:
                sources = {(urn, LIKES) for urn in supporter.liked}
                sources |= {(urn, REPOSTS) for urn in supporter.reposted}
                is_new = not silent and not sources <= pending
                new += is_new
                entry = self._seen[key] = [None, today.isoformat() if is_new else None]
            entry[0] = today.isoformat()
            supporter.new_since = date.fromisoformat(entry[1]) if entry[1] else None

        pending = failed if silent else pending - read
        self._pending = {" ".join(item) for item in pending}
        self._last_run = today.isoformat()
        self._settings = settings
        return new
