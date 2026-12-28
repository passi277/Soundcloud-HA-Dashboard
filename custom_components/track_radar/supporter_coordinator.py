"""Coordinator for likes, reposts and comments of other accounts."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Account,
    ApiError,
    AuthError,
    CommentMark,
    LikesBudgetError,
    Listing,
    RadarClient,
    RateLimitedError,
    Track,
)
from .audience import places
from .const import (
    CONF_EXCLUDED_ACCOUNTS,
    CONF_EXCLUDED_WORDS,
    CONF_KNOWN_FOLLOWERS,
    CONF_MAX_TRACK_MINUTES,
    CONF_RETENTION_DAYS,
    CONF_SUPERFAN_TRACKS,
    DEFAULT_EXCLUDED_WORDS,
    DEFAULT_KNOWN_FOLLOWERS,
    DEFAULT_MAX_TRACK_MINUTES,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_SUPERFAN_TRACKS,
    DOMAIN,
    LOGGER,
    NEW_DAYS,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .hotspots import Hotspot, find_hotspots
from .removals import Entry, PresenceLog
from .supporters import (
    LIKES,
    REPOSTS,
    Ranked,
    SeenAccounts,
    Supporter,
    best_supporters,
    is_excluded,
    merge,
    superfans,
    well_known,
)

COMMENTS = "comments"
FOLLOWERS = "followers"
# Accounts to look up per update, because their names are not stored.
MAX_LOOKUPS = 100

# The sets are read once a day, however often Home Assistant restarts.
SETS_EVERY = timedelta(days=1)
# Read them together with the tracks when they are due soon anyway.
SETS_EARLY = timedelta(hours=4)
# Wait this long when a second look did not help.
RETRY_RECHECK = timedelta(hours=3)
KINDS = (LIKES, REPOSTS, COMMENTS)


@dataclass(frozen=True, slots=True)
class SupportersData:
    """Result of one update. Names stay in memory and are never stored."""

    all: dict[str, Supporter]
    known: list[Supporter]
    superfans: list[Supporter]
    recent: list[Supporter]
    new: int
    hotspots: dict[str, list[Hotspot]]
    # Lists that are missing or have gaps.
    incomplete: int
    # Unknown until the list of followers was read once.
    known_followers: list[Account] | None
    followers_read: int
    places: dict[str, Any]
    # The same for the sets, which only the page shows.
    # Unknown until the sets were read once since the start.
    set_supporters: list[Supporter] | None
    set_hotspots: dict[str, list[Hotspot]]


@dataclass(frozen=True, slots=True)
class Person:
    """Who removed something. Kept in memory only."""

    account: Account | None
    gone: bool


class SupportersCoordinator(DataUpdateCoordinator[SupportersData | None]):
    """Fetch once a day who supports the tracks."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        store: Store[dict[str, Any]],
        stored: dict[str, Any],
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar supporters",
            update_interval=timedelta(days=1),
            always_update=True,
        )
        self._client = client
        self._counters = counters
        self._store = store
        self._seen = SeenAccounts(stored.get("accounts"))
        self.presence = PresenceLog(stored.get("presence"))
        self.people: dict[str, Person] = {}
        read_at = stored.get("sets_read")
        self._sets_read = datetime.fromisoformat(read_at) if read_at else None
        self._sets_loaded = False
        # Positions and numbers only, so that they survive a restart.
        self._set_hotspots: dict[str, list[Hotspot]] = {
            urn: [Hotspot(**spot) for spot in spots]
            for urn, spots in stored.get("set_hotspots", {}).items()
        }
        self._lock = asyncio.Lock()
        self._cancel_recheck: CALLBACK_TYPE | None = None
        self._closed = False
        self._accounts: dict[tuple[str, str], Listing[Account]] = {}
        self._comments: dict[str, Listing[CommentMark]] = {}
        self._followers: Listing[Account] | None = None
        options = entry.options
        self.threshold: int = options.get(CONF_KNOWN_FOLLOWERS, DEFAULT_KNOWN_FOLLOWERS)
        self._superfan_tracks: int = options.get(
            CONF_SUPERFAN_TRACKS, DEFAULT_SUPERFAN_TRACKS
        )
        self._excluded: list[str] = options.get(CONF_EXCLUDED_ACCOUNTS, [])
        self._retention: int = options.get(CONF_RETENTION_DAYS, DEFAULT_RETENTION_DAYS)

    async def _async_update_data(self) -> SupportersData:
        async with self._lock:
            return await self._async_update_lists()

    def _sets_due(self) -> datetime:
        """Return when to read the sets again."""
        now = dt_util.utcnow()
        # A time in the future comes from a wrong clock.
        if self._sets_read is None or self._sets_read > now:
            return now
        return self._sets_read + SETS_EVERY

    async def _async_update_lists(self) -> SupportersData:
        sets = self._counters.data.sets
        with_sets = self._sets_due() - dt_util.utcnow() <= SETS_EARLY
        # The tracks come first in case the budget for likes runs out.
        uploads = {**self._counters.data.tracks, **sets}
        wanted = [t for urn, t in uploads.items() if with_sets or urn not in sets]
        before = self._known_accounts()
        # Forget accounts of tracks that are gone.
        self._accounts = {k: v for k, v in self._accounts.items() if k[0] in uploads}
        self._comments = {k: v for k, v in self._comments.items() if k in uploads}
        self.presence.forget(uploads, dt_util.utcnow(), self._retention)
        try:
            read, failed = await self._async_read_lists(wanted)
            await self._async_read_followers()
            await self._async_look_up_people(before)
            if with_sets:
                self._note_sets_read(read)
            return self._evaluate(read, failed)
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        finally:
            # Also keep the used budget when the update failed, but write nothing
            # once the entry was removed.
            if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
                await self._store.async_save(self._as_dict())
                self._schedule_recheck()

    def _note_sets_read(self, read: set[tuple[str, str]]) -> None:
        sets = self._counters.data.sets
        if sets and not any(urn in sets for urn, _ in read):
            # Nothing arrived, so try again soon and not only tomorrow.
            return
        self._sets_read = dt_util.utcnow()
        self._sets_loaded = True
        own_urn = self._counters.data.profile.urn
        self._set_hotspots = {
            urn: spots
            for urn in self._counters.data.sets
            if (listing := self._comments.get(urn))
            and (spots := find_hotspots(listing.items, ignore_urn=own_urn))
        }

    def _set_supporters(self) -> list[Supporter] | None:
        if not self._sets_loaded:
            return None
        sets = self._counters.data.sets
        found = merge(
            {k: v.items for k, v in self._accounts.items() if k[0] in sets},
            self._counters.data.profile.urn,
            self._excluded,
        )
        return well_known(found.values(), self.threshold)

    @callback
    def async_close(self) -> None:
        """Stop looking between two updates."""
        self._closed = True
        self._stop_timer()

    @callback
    def _stop_timer(self) -> None:
        if self._cancel_recheck:
            self._cancel_recheck()
            self._cancel_recheck = None

    def _schedule_recheck(self, at_least: timedelta = timedelta(minutes=1)) -> None:
        """Look again when missing entries can be confirmed or the sets are due."""
        self._stop_timer()
        if self._closed:
            return
        due = [*self.presence.unconfirmed().values()]
        if self._counters.data.sets:
            due.append(self._sets_due())
        if due:
            delay = max(min(due) - dt_util.utcnow(), at_least)
            self._cancel_recheck = async_call_later(
                self.hass, delay, self._async_recheck
            )

    async def _async_recheck(self, _now: datetime) -> None:
        """Read only the sets and the lists with missing entries.

        This does not touch the numbers of the sensors, which follow the daily
        update.
        """
        self._cancel_recheck = None
        async with self._lock:
            now = dt_util.utcnow()
            sets = self._counters.data.sets
            uploads = {**self._counters.data.tracks, **sets}
            before = self._known_accounts()
            with_sets = self._sets_due() <= now
            missing = self.presence.unconfirmed()
            suspects = [key for key, due in missing.items() if due <= now]
            keys = [
                (uploads[urn], kind)
                for kind, urn in suspects
                if urn in uploads and not (with_sets and urn in sets)
            ]
            if with_sets:
                keys += [(track, kind) for track in sets.values() for kind in KINDS]
            try:
                if (FOLLOWERS, None) in suspects:
                    await self._async_read_followers()
                read, _, _ = await self._async_read_keys(keys)
                await self._async_look_up_people(before)
            except AuthError:
                # The next update of the counters asks for new credentials.
                LOGGER.debug("Second look failed: credentials rejected")
            else:
                if with_sets:
                    self._note_sets_read(read)
            if self.data:
                self.data = replace(
                    self.data,
                    set_supporters=self._set_supporters(),
                    set_hotspots=self._set_hotspots,
                )
            # Write nothing once the entry was removed.
            if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
                await self._store.async_save(self._as_dict())
                self._schedule_recheck(RETRY_RECHECK)

    def _as_dict(self) -> dict[str, Any]:
        return {
            "accounts": self._seen.as_dict(),
            "likes_requests": self._client.likes_budget.used,
            "presence": self.presence.as_dict(),
            "sets_read": self._sets_read.isoformat() if self._sets_read else None,
            "set_hotspots": {
                urn: [asdict(spot) for spot in spots]
                for urn, spots in self._set_hotspots.items()
            },
        }

    async def _async_read_lists(
        self, tracks: list[Track]
    ) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
        """Read all lists of some uploads."""
        read, failed, error = await self._async_read_keys(
            [(track, kind) for track in tracks for kind in KINDS]
        )
        # The sensors only know the tracks, so a set alone is not enough for them.
        own = self._counters.data.tracks or self._counters.data.sets
        if error is not None and not any(urn in own for urn, _ in read):
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(error)},
                retry_after=getattr(error, "retry_after", None),
            ) from error
        return read, failed

    async def _async_read_keys(
        self, keys: list[tuple[Track, str]]
    ) -> tuple[set[tuple[str, str]], set[tuple[str, str]], ApiError | None]:
        """Read some lists. One failing list does not stop the others."""
        read: set[tuple[str, str]] = set()
        failed: set[tuple[str, str]] = set()
        stopped: dict[str, ApiError] = {}
        error: ApiError | None = None
        for track, kind in keys:
            key = (track.urn, kind)
            if kind in stopped:
                failed.add(key)
                continue
            try:
                await self._async_read_list(track, kind)
            except AuthError:
                raise
            except (LikesBudgetError, RateLimitedError) as err:
                # No point in asking for more lists of this kind now.
                stopped[kind] = error = err
                failed.add(key)
            except ApiError as err:
                error = err
                failed.add(key)
            else:
                read.add(key)
        if error is not None:
            LOGGER.debug("%d of %d lists failed", len(failed), len(failed) + len(read))
        return read, failed, error

    async def _async_read_followers(self) -> None:
        """Read the followers, or keep the last list when that fails."""
        try:
            self._followers = await self._client.async_get_followers(
                self._counters.data.profile.urn
            )
        except AuthError:
            raise
        except ApiError as err:
            LOGGER.debug("List of followers failed: %s", err)
        else:
            self._note_accounts(
                FOLLOWERS, None, self._followers, self._counters.data.profile.followers
            )

    def _note_accounts(
        self,
        kind: str,
        track_urn: str | None,
        listing: Listing[Account],
        count: int | None,
    ) -> None:
        self._note(
            kind,
            track_urn,
            [Entry(account.urn, account.urn) for account in listing.items],
            listing.complete,
            count,
        )

    def _note(
        self,
        kind: str,
        track_urn: str | None,
        entries: list[Entry],
        complete: bool,
        count: int | None,
    ) -> None:
        """Look for removed entries, but only in lists that can be trusted."""
        # An empty list that contradicts the counter is a gap, not a removal.
        if complete and (entries or count == 0):
            own_urn = self._counters.data.profile.urn
            self.presence.update(
                kind,
                track_urn,
                [entry for entry in entries if entry.user_urn != own_urn],
                dt_util.utcnow(),
                # All entries of a track that was just released are new.
                from_start=track_urn is not None
                and self.presence.since is not None
                and self._counters.releases.appeared_after(
                    track_urn, datetime.fromisoformat(self.presence.since)
                ),
            )

    def everyone(self) -> dict[str, Person]:
        """Return all accounts that are known right now, by their URN."""
        return {
            urn: Person(account, False)
            for urn, account in self._known_accounts().items()
        } | self.people

    def ranking(self, limit: int) -> list[tuple[Ranked, bool]]:
        """Return the accounts that do the most and whether they follow."""
        if self.data is None:
            return []
        own_urn = self._counters.data.profile.urn
        commented: dict[str, set[str]] = {}
        for urn in self._counters.data.tracks:
            if listing := self._comments.get(urn):
                for mark in listing.items:
                    commented.setdefault(mark.user_urn, set()).add(urn)
        accounts = dict(self.data.all)
        # Comments come without a name, which only the other lists can tell.
        for urn, account in self._known_accounts().items():
            if (
                urn in commented
                and urn not in accounts
                and urn != own_urn
                and not is_excluded(account, self._excluded)
            ):
                accounts[urn] = Supporter(
                    urn, account.username, account.permalink_url, account.followers
                )
        follow = {a.urn for a in self._followers.items} if self._followers else set()
        ranked = best_supporters(accounts.values(), commented)[:limit]
        return [(row, row.account.urn in follow) for row in ranked]

    def _known_accounts(self) -> dict[str, Account]:
        lists = [*self._accounts.values()]
        if self._followers:
            lists.append(self._followers)
        return {account.urn: account for listing in lists for account in listing.items}

    async def _async_look_up_people(self, before: dict[str, Account]) -> None:
        """Find out who removed something and whether the account still exists."""
        present = self._known_accounts()
        people: dict[str, Person] = {}
        lookups = 0
        for removal in self.presence.removals():
            urn = removal.user_urn
            if urn in people:
                continue
            if urn in present:
                people[urn] = Person(present[urn], False)
                continue
            old = self.people.get(urn) or Person(before.get(urn), False)
            people[urn] = old
            if lookups >= MAX_LOOKUPS:
                continue
            lookups += 1
            try:
                account = await self._client.async_get_account(urn)
            except AuthError:
                raise
            except RateLimitedError:
                lookups = MAX_LOOKUPS
            except ApiError as err:
                LOGGER.debug("Account could not be read: %s", err)
            else:
                people[urn] = Person(account or old.account, account is None)
        self.people = people

    async def _async_read_list(self, track: Track, kind: str) -> None:
        """Read one list. A counter of 0 needs no request."""
        if kind == COMMENTS:
            marks = self._comments[track.urn] = (
                Listing((), True)
                if track.comments == 0
                else await self._client.async_get_comment_marks(track.urn)
            )
            self._note(
                kind,
                track.urn,
                [
                    Entry(mark.urn, mark.user_urn, mark.position_ms)
                    for mark in marks.items
                    if mark.urn
                ],
                marks.complete and all(mark.urn for mark in marks.items),
                track.comments,
            )
            return
        count = track.likes if kind == LIKES else track.reposts
        if count == 0:
            listing: Listing[Account] = Listing((), True)
        elif kind == LIKES:
            listing = await self._client.async_get_likers(track.urn)
        else:
            listing = await self._client.async_get_reposters(track.urn)
        self._accounts[track.urn, kind] = listing
        self._note_accounts(kind, track.urn, listing, count)

    def _evaluate(
        self, read: set[tuple[str, str]], failed: set[tuple[str, str]]
    ) -> SupportersData:
        own_urn = self._counters.data.profile.urn
        # The sensors and events only know the tracks.
        tracks = self._counters.data.tracks
        read = {key for key in read if key[0] in tracks}
        failed = {key for key in failed if key[0] in tracks}
        accounts = {k: v for k, v in self._accounts.items() if k[0] in tracks}
        comments = {k: v for k, v in self._comments.items() if k in tracks}
        supporters = merge(
            {key: listing.items for key, listing in accounts.items()},
            own_urn,
            self._excluded,
        )
        hotspots = {
            urn: spots
            for urn, listing in comments.items()
            if (spots := find_hotspots(listing.items, ignore_urn=own_urn))
        }
        known = well_known(supporters.values(), self.threshold)
        today = dt_util.utcnow().date()
        options = self.config_entry.options
        new = self._seen.update(
            known,
            read={key for key in read if key[1] != COMMENTS},
            failed={key for key in failed if key[1] != COMMENTS},
            settings=[
                self.threshold,
                sorted(self._excluded),
                sorted(options.get(CONF_EXCLUDED_WORDS, DEFAULT_EXCLUDED_WORDS)),
                options.get(CONF_MAX_TRACK_MINUTES, DEFAULT_MAX_TRACK_MINUTES),
            ],
            today=today,
            retention_days=self._retention,
        )
        gaps = sum(
            not listing.complete
            for lists in (accounts, comments)
            for listing in lists.values()
        )
        return SupportersData(
            all=supporters,
            known=known,
            superfans=superfans(supporters.values(), self._superfan_tracks),
            recent=[
                s
                for s in known
                if s.new_since and (today - s.new_since).days < NEW_DAYS
            ],
            new=new,
            hotspots=hotspots,
            set_supporters=self._set_supporters(),
            set_hotspots=self._set_hotspots,
            incomplete=gaps + len(failed),
            known_followers=None
            if self._followers is None
            else sorted(
                (
                    a
                    for a in self._followers.items
                    if (a.followers or 0) >= self.threshold
                    and a.urn != own_urn
                    and not is_excluded(a, self._excluded)
                ),
                key=lambda a: (-(a.followers or 0), a.username.casefold()),
            ),
            followers_read=len(self._followers.items) if self._followers else 0,
            places=places(
                self._followers.items if self._followers else (),
                (
                    account
                    for listing in accounts.values()
                    for account in listing.items
                    if account.urn != own_urn
                ),
            ),
        )

    def follower_rows(self) -> list[dict[str, Any]]:
        """Describe the well-known followers. Never store or log the result."""
        data = self.data
        return [
            {
                "name": account.username,
                "url": account.permalink_url,
                "followers": account.followers,
                "tracks": len(data.all[account.urn].tracks)
                if account.urn in data.all
                else 0,
            }
            for account in (data.known_followers if data else None) or ()
        ]

    def titles(self, urns: set[str]) -> list[str]:
        """Return the titles of the user's own tracks."""
        tracks = self._counters.data.tracks
        return sorted(tracks[urn].title for urn in urns if urn in tracks)

    def as_row(self, supporter: Supporter) -> dict[str, Any]:
        """Describe an account for a table. Never store or log the result."""
        return {
            "name": supporter.username,
            "url": supporter.permalink_url,
            "followers": supporter.followers,
            "liked": self.titles(supporter.liked),
            "reposted": self.titles(supporter.reposted),
            "new_since": supporter.new_since.isoformat()
            if supporter.new_since
            else None,
        }

    def hotspot_rows(self) -> list[dict[str, Any]]:
        """Describe the hotspots, the one with the most people first."""
        tracks = self._counters.data.tracks
        rows = [
            {
                "track": tracks[urn].title,
                "url": tracks[urn].permalink_url,
                "start": format_position(spot.start_ms),
                "end": format_position(spot.end_ms),
                "people": spot.people,
            }
            for urn, spots in (self.data.hotspots if self.data else {}).items()
            if urn in tracks
            for spot in spots
        ]
        return sorted(rows, key=lambda row: -row["people"])


def format_position(position_ms: int) -> str:
    """Return a position as minutes and seconds."""
    return f"{position_ms // 60_000}:{position_ms // 1000 % 60:02}"
