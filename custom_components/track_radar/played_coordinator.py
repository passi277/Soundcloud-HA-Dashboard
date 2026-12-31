"""Coordinator that looks for own tracks in the sets of others."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ApiError,
    AuthError,
    FoundSet,
    NotFoundError,
    RadarClient,
    RateLimitedError,
)
from .const import DOMAIN, LOGGER, SIGNAL_PLAYED
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .played import COMMENT, Matcher, Mention, PlayedLog
from .progress import Progress, tracked
from .scene import SceneSettings, parse_time
from .selection import is_selected
from .supporter_coordinator import SupportersCoordinator

RUN_INTERVAL = timedelta(days=1)
RETRY_INTERVAL = timedelta(hours=6)
SEARCH_INTERVAL = timedelta(days=7)
# Requests of one run, about two minutes in all.
MAX_PEOPLE = 30
MAX_SETS = 60
MAX_SEARCHES = 15
MAX_FAILURES = 5
LOOKUP = 50
SCENE, SUPPORTER = 0, 1


async def async_read_each[T](
    keys: list[str], fetch: Callable[[str], Awaitable[tuple[T, ...]]]
) -> AsyncIterator[tuple[str, tuple[T, ...]]]:
    """Fetch one after the other, nothing for what cannot be read.

    Several failures in a row are an outage. Those are read again next time.
    """
    failed: list[str] = []
    for key in keys:
        try:
            items = await fetch(key)
        except AuthError, RateLimitedError:
            raise
        except NotFoundError:
            # Whether a set still exists is checked with the titles.
            items = ()
        except ApiError:
            failed.append(key)
            if len(failed) == MAX_FAILURES:
                raise
            continue
        for earlier in failed:
            yield earlier, ()
        failed.clear()
        yield key, items


@callback
def async_report(
    hass: HomeAssistant, entry: TrackRadarConfigEntry, new: list[dict[str, Any]]
) -> None:
    """Tell the event entity about own tracks that were found."""
    async_dispatcher_send(hass, f"{SIGNAL_PLAYED}_{entry.entry_id}", new)


class PlayedCoordinator(DataUpdateCoordinator[list[dict[str, Any]] | None]):
    """Look at a few sets every day. Names and texts are never stored."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        supporters: SupportersCoordinator,
        settings: SceneSettings,
        store: Store[dict[str, Any]],
        stored: dict[str, Any] | None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar played",
            update_interval=RUN_INTERVAL,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._supporters = supporters
        self._settings = settings
        self._store = store
        self.log = PlayedLog(stored)
        self._changed = False
        self._matcher: tuple[object, Matcher] | None = None
        self.data = None

    @property
    def matcher(self) -> Matcher:
        """Return what recognises the present tracks."""
        data = self._counters.data
        if self._matcher is None or self._matcher[0] is not data:
            self._matcher = (
                data,
                Matcher(data.tracks.values(), data.profile.username),
            )
        return self._matcher[1]

    @callback
    def async_inspect(self, item: FoundSet, priority: int = SCENE) -> None:
        """Look at an upload that something found, without another request."""
        matcher = self.matcher
        if (
            item.artist_urn == self._counters.data.profile.urn
            # Another profile of the same artist.
            or matcher.names_artist(item.artist)
            or is_selected(
                item, self._settings.excluded_words, self._settings.max_minutes
            )
        ):
            return
        mentions = self._played(item.title, matcher.find(item.description))
        if self.log.note(item, mentions, priority, dt_util.now().date()):
            self._changed = True

    def _played(self, title: str, mentions: list[Mention]) -> list[Mention]:
        """Drop the bare name where the artist plays, which says nothing."""
        if self.matcher.names_artist(title):
            return [item for item in mentions if item.track]
        return mentions

    @callback
    def async_scene_read(self) -> None:
        """Keep what the scan of the scene brought."""
        if self._changed:
            self.config_entry.async_create_background_task(
                self.hass, self._async_save(), "track_radar played save"
            )

    async def _async_save(self) -> None:
        # Write nothing once the entry was removed.
        if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
            self._changed = False
            await self._store.async_save(self.log.as_dict())

    @tracked
    async def _async_update_data(self) -> list[dict[str, Any]]:
        now = dt_util.utcnow()
        left = _left(self.log.last_run, RUN_INTERVAL, now)
        self.update_interval = RETRY_INTERVAL
        try:
            if due := left <= timedelta(0):
                try:
                    await self._async_look(now)
                finally:
                    # What was read must not be read again after an outage.
                    await self._async_save()
            rows = await self._async_describe(due)
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except ApiError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self.update_interval = RUN_INTERVAL if due else left
        return rows

    async def _async_look(self, now: datetime) -> None:
        log, today = self.log, dt_util.as_local(now).date()
        log.purge(today)
        if _left(log.last_search, SEARCH_INTERVAL, now) <= timedelta(0):
            longer = round(self._settings.max_minutes * 60_000)
            terms = self.matcher.searches[:MAX_SEARCHES]
            self.progress.step("names", len(terms))
            async for _, uploads in async_read_each(
                terms,
                lambda term: self._client.async_search_sets(term, longer),
            ):
                self._inspect_all(uploads, SCENE)
                self.progress.advance()
            log.last_search = now.isoformat()
        people = self._people()
        self.progress.step("people", len(people))
        async for urn, uploads in async_read_each(people, self._client.async_get_sets):
            self.progress.advance()
            self._inspect_all(uploads, SUPPORTER)
            log.people[urn] = today.isoformat()
        sets = log.next_sets(MAX_SETS)
        self.progress.step("comments", len(sets))
        async for urn, comments in async_read_each(
            sets, self._client.async_get_comment_texts
        ):
            self.progress.advance()
            for comment in comments:
                log.add(
                    urn,
                    [
                        Mention(item.track, item.sure, comment.position_ms)
                        for item in self.matcher.find(comment.text)
                    ],
                    COMMENT,
                )
            log.done(urn, today)
        log.last_run = now.isoformat()

    def _inspect_all(self, items: Iterable[FoundSet], priority: int) -> None:
        for item in items:
            self.async_inspect(item, priority)

    def _people(self) -> list[str]:
        """Return who to look at next, those that like the tracks first."""
        data = self._supporters.data
        likes = data.all if data else {}
        own_urn = self._counters.data.profile.urn
        accounts = [
            person.account
            for urn, person in self._supporters.everyone().items()
            if person.account
            and person.account.tracks != 0
            and urn != own_urn
            and urn not in self.log.people
        ]
        accounts.sort(
            key=lambda a: (a.urn not in likes, a.tracks is None, -(a.followers or 0))
        )
        return [account.urn for account in accounts[:MAX_PEOPLE]]

    async def _async_describe(self, look_closer: bool) -> list[dict[str, Any]]:
        """Fetch the titles of the sets that were found."""
        urns = list(self.log.hits)
        self.progress.step("titles")
        found: dict[str, FoundSet] = {}
        for start in range(0, len(urns), LOOKUP):
            for item in await self._client.async_look_up_sets(
                urns[start : start + LOOKUP]
            ):
                found[item.urn] = item
        if look_closer:
            for urn in set(urns) - found.keys():
                if not await self._client.async_track_exists(urn):
                    self.log.forget(urn)
            await self._async_save()
        own = self._counters.data.tracks
        rows = []
        shown = []
        for urn, item in found.items():
            tracks = [
                row
                for row in self.log.hits.get(urn, ())
                if (row["track"] is None and not self.matcher.names_artist(item.title))
                or row["track"] in own
            ]
            if not tracks:
                continue
            shown.append((urn, tracks))
            created = parse_time(item.created_at)
            rows.append(
                {
                    "title": item.title,
                    "url": item.permalink_url,
                    "artist": item.artist,
                    "artist_url": item.artist_url,
                    "followers": item.artist_followers,
                    "plays": item.plays,
                    "created": created.date().isoformat() if created else None,
                    "sure": any(row["sure"] for row in tracks),
                    "tracks": [
                        {
                            "id": row["track"],
                            "sure": row["sure"],
                            "source": row["source"],
                            "at": None
                            if row["position"] is None
                            else row["position"] // 1000,
                        }
                        for row in tracks
                    ],
                }
            )
        if new := self.log.tell(shown):
            await self._async_save()
            async_report(self.hass, self.config_entry, new)
        rows.sort(key=lambda row: row["created"] or "", reverse=True)
        return sorted(rows, key=lambda row: not row["sure"])


def _left(last: str | None, interval: timedelta, now: datetime) -> timedelta:
    """Return how long to wait, nothing if the time lies in the future."""
    if last is None or (age := now - datetime.fromisoformat(last)) < timedelta(0):
        return timedelta(0)
    return max(interval - age, timedelta(0))
