"""Coordinator that looks for own tracks on YouTube."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, NotFoundError, RateLimitedError
from .api.questions import asks_for_track
from .api.youtube import (
    CommentsDisabledError,
    Video,
    VideoComment,
    YouTubeClient,
)
from .const import (
    CONF_YOUTUBE_CHANNELS,
    CONF_YOUTUBE_KEY,
    DOMAIN,
    LOGGER,
    STORAGE_VERSION,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .genres import GENRES
from .played import COMMENT, TRACKLIST, Matcher, Mention, find_clock
from .played_coordinator import PlayedCoordinator, async_read_each, async_report
from .progress import Progress, tracked
from .scene import SceneSettings, parse_time
from .youtube_log import YouTubeLog

RUN_INTERVAL = timedelta(days=1)
RETRY_INTERVAL = timedelta(hours=6)
NAME_DAYS = 7
MAX_NAMES = 2
MAX_MISSPELLED = 3
MAX_EDITS = 8
# How people ask for a track, and how many of them are followed up in a run.
QUESTIONS = ("track id", "id")
MAX_THREADS = 200
MAX_NAME_SEARCHES = 15
MAX_CHANNELS = 200
MAX_UPLOAD_PAGES = 10


class YouTubeCoordinator(DataUpdateCoordinator[list[dict[str, Any]] | None]):
    """Search once a day. Names and texts are never stored."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: YouTubeClient,
        counters: CountersCoordinator,
        played: PlayedCoordinator,
        settings: SceneSettings,
        store: Store[dict[str, Any]],
        stored: dict[str, Any] | None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar YouTube",
            update_interval=RUN_INTERVAL,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._played = played
        self._settings = settings
        self._store = store
        self.names: list[str] = entry.options.get(CONF_YOUTUBE_CHANNELS, [])
        self.log = YouTubeLog(stored)
        # What the user can do something about: "key" or "limit".
        self.problem: str | None = None
        self.missing: set[str] = set()
        self.data = None
        self.stopped = False
        self._task: asyncio.Task[None] | None = None
        self._remove_listener: Callable[[], None] | None = None

    @callback
    def async_start(self) -> None:
        """Search in the background. It knows itself what is due."""
        # It has no entity, and without a listener it would not run again.
        self._remove_listener = self.async_add_listener(lambda: None)
        self._task = self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), "track_radar youtube"
        )

    async def async_stop(self) -> None:
        """End the search and keep what it has read."""
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self.async_shutdown()
        self.stopped = True

    @property
    def _matcher(self) -> Matcher:
        return self._played.matcher

    async def _async_save(self) -> None:
        # Write nothing once the entry was removed or the search was replaced.
        if not self.stopped and self.hass.config_entries.async_get_entry(
            self.config_entry.entry_id
        ):
            await self._store.async_save(
                self.log.as_dict()
                | {
                    "searches": self._client.searches.used,
                    "requests": self._client.requests.used,
                }
            )

    @tracked
    async def _async_update_data(self) -> list[dict[str, Any]]:
        now = dt_util.utcnow()
        today = dt_util.as_local(now).date()
        self.log.purge(today, self.names)
        left = self._left(now)
        self.update_interval = RETRY_INTERVAL
        self.problem = None
        try:
            if due := left <= timedelta(0):
                await self._async_look(today)
                self.log.last_run = now.isoformat()
                self.log.names = list(self.names)
            rows = await self._async_describe(today, due)
        except ApiError as err:
            if isinstance(err, AuthError):
                self.problem = "key"
            elif isinstance(err, RateLimitedError):
                self.problem = "limit"
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="youtube_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            # Every request counts, and what was read must not be read again.
            await self._async_save()
        self.update_interval = RUN_INTERVAL if due else left
        return rows

    def _left(self, now: datetime) -> timedelta:
        """Return how long to wait. New channels are looked at right away."""
        if self.log.last_run is None or set(self.names) - set(self.log.names):
            return timedelta(0)
        age = now - datetime.fromisoformat(self.log.last_run)
        if age < timedelta(0):
            return timedelta(0)
        return max(RUN_INTERVAL - age, timedelta(0))

    async def _async_look(self, today: date) -> None:
        self._read: set[str] = set()
        self._closed: set[str] = set()
        self._threads_left = MAX_THREADS
        await self._async_look_at_chosen(today)
        await self._async_search(today)
        others = self.log.next_channels(MAX_CHANNELS, today)
        self.progress.step("found", len(others))
        async for channel, comments in async_read_each(
            others, self._async_get_comments
        ):
            self.progress.advance()
            self._inspect_comments(comments)
            self.log.channels[channel][1] = today.isoformat()
        self.log.comments = len(self._read)
        self.log.closed = sorted(self._closed)

    async def _async_look_at_chosen(self, today: date) -> None:
        self.missing = set()
        for name in self.names:
            if name not in self.log.chosen:
                try:
                    found = await self._client.async_get_channel(name)
                except NotFoundError:
                    self.missing.add(name)
                    continue
                self.log.chosen[name] = [found.id, found.uploads, today.isoformat()]
        chosen = {row[0]: row[1] for row in self.log.chosen.values()}
        self.progress.step("chosen", len(chosen))
        async for _, comments in async_read_each(
            list(chosen), self._async_get_all_comments
        ):
            self.progress.advance()
            self._inspect_comments(comments)
        playlists = [uploads for uploads in chosen.values() if uploads]
        self.progress.step("uploads", len(playlists))
        async for _, ids in async_read_each(playlists, self._async_new_uploads):
            self.progress.advance()
            await self._async_inspect_videos(ids, today)

    async def _async_get_comments(self, channel: str) -> tuple[VideoComment, ...]:
        """Search for the name, also with the two most likely mistakes."""
        matcher = self._matcher
        return await self._async_search_comments(
            channel, [*matcher.written[:MAX_NAMES], *matcher.misspelled[:2]]
        )

    async def _async_get_all_comments(self, channel: str) -> tuple[VideoComment, ...]:
        """Search a chosen channel for the edits and the answers to questions too."""
        matcher = self._matcher
        found = await self._async_search_comments(
            channel,
            [
                *matcher.written[:MAX_NAMES],
                *matcher.misspelled[:MAX_MISSPELLED],
                *matcher.edits[:MAX_EDITS],
                *QUESTIONS,
            ],
        )
        today = dt_util.now().date().isoformat()
        for thread in {item.id: item for item in found}.values():
            if (
                self._threads_left <= 0
                or thread.complete
                or not asks_for_track(thread.text)
                or self.log.threads.get(thread.id, [None])[0] == thread.replies
            ):
                continue
            self._threads_left -= 1
            try:
                replies = await self._client.async_get_replies(thread)
            except NotFoundError:
                replies = ()
            self._read |= {item.id for item in replies}
            found += replies
            # What is found is noted here, because a later failure would lose it.
            self._inspect_comments(replies)
            self.log.threads[thread.id] = [thread.replies, today]
        return found

    async def _async_search_comments(
        self, channel: str, terms: list[str]
    ) -> tuple[VideoComment, ...]:
        found: tuple[VideoComment, ...] = ()
        try:
            for term in terms:
                found += await self._client.async_search_comments(channel, term)
        except CommentsDisabledError:
            self._closed.add(channel)
        self._read |= {item.id for item in found}
        return found

    async def _async_new_uploads(self, playlist: str) -> tuple[str, ...]:
        """Read back to the first video that is known."""
        found: tuple[str, ...] = ()
        page = None
        for _ in range(MAX_UPLOAD_PAGES):
            ids, page = await self._client.async_get_uploads(playlist, page)
            found += ids
            if page is None or any(video in self.log.videos for video in ids):
                break
        return found

    async def _async_search(self, today: date) -> None:
        """Search for the names once a week and for new sets every day."""
        # The genres come first, because they also bring the channels.
        own = dict.fromkeys(self._matcher.searches[:MAX_NAME_SEARCHES], False)
        genres = {f"{genre.name} set": True for genre in GENRES}
        week_ago = (today - timedelta(days=NAME_DAYS)).isoformat()
        self.progress.step("search", len(genres | own))
        for term, is_genre in (genres | own).items():
            self.progress.advance()
            last = self.log.searched.get(term, "")
            if last == today.isoformat() or (not is_genre and last > week_ago):
                continue
            ids = await self._client.async_search(
                term, newest=is_genre, sets_only=is_genre
            )
            await self._async_inspect_videos(ids, today, note_channels=is_genre)
            self.log.searched[term] = today.isoformat()

    async def _async_inspect_videos(
        self, ids: tuple[str, ...], today: date, *, note_channels: bool = False
    ) -> None:
        new = [video for video in dict.fromkeys(ids) if video not in self.log.videos]
        for video in await self._client.async_get_videos(new):
            if self._is_wanted(video):
                mentions = self._matcher.find(video.description)
                if self._matcher.names_artist(video.title):
                    # The bare name says nothing where the artist plays.
                    mentions = [item for item in mentions if item.track]
                if mentions:
                    self.log.add(video.id, mentions, TRACKLIST, video.duration_ms)
                    self.log.fresh[video.id] = today.isoformat()
                if note_channels:
                    self.log.note_channel(video.channel_id, today)
        self.log.videos |= dict.fromkeys(new, today.isoformat())

    def _is_wanted(self, video: Video) -> bool:
        """Leave out own videos and those that only show the track itself."""
        if self._matcher.names_artist(video.channel):
            return False
        longest = self._settings.max_minutes * 60_000
        is_short = video.duration_ms is not None and video.duration_ms <= longest
        return not (is_short and self._matcher.names_artist(video.title))

    def _inspect_comments(self, comments: tuple[VideoComment, ...]) -> None:
        today = dt_util.now().date().isoformat()
        for comment in comments:
            mentions = [
                Mention(
                    item.track,
                    item.sure,
                    find_clock(comment.question)
                    if item.position_ms is None
                    else item.position_ms,
                    comment.id,
                )
                for item in self._matcher.find(comment.text)
            ]
            if mentions:
                self.log.add(comment.video_id, mentions, COMMENT)
                self.log.fresh.setdefault(comment.video_id, today)

    async def _async_describe(self, today: date, confirm: bool) -> list[dict[str, Any]]:
        """Fetch the titles of what was found, and drop what is gone."""
        log = self.log
        self.progress.step("titles")
        found = {v.id: v for v in await self._client.async_get_videos(list(log.hits))}
        for key in list(log.hits):
            if key not in found or not self._is_wanted(found[key]):
                log.forget(key)
        if confirm:
            comments = {
                row["comment"]
                for rows in log.hits.values()
                for row in rows
                if "comment" in row
            }
            log.confirm(
                await self._client.async_existing_comments(sorted(comments)), today
            )
        shown = [(key, self._own_hits(found[key], log.hits[key])) for key in log.hits]
        # The state is stored right after this.
        if new := log.tell(shown):
            async_report(self.hass, self.config_entry, new)
        rows = [self._row(found[key], hits) for key, hits in shown if hits]
        rows.sort(key=lambda row: row["created"] or "", reverse=True)
        return sorted(rows, key=lambda row: not row["sure"])

    def _own_hits(
        self, video: Video, hits: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        own = self._counters.data.tracks
        plays_live = self._matcher.names_artist(video.title)
        return [
            hit
            for hit in hits
            if hit["track"] in own or (hit["track"] is None and not plays_live)
        ]

    def _row(self, video: Video, tracks: list[dict[str, Any]]) -> dict[str, Any]:
        published = parse_time(video.published)
        return {
            "title": video.title,
            "url": f"https://www.youtube.com/watch?v={video.id}",
            "artist": video.channel,
            "artist_url": f"https://www.youtube.com/channel/{video.channel_id}",
            "plays": video.views,
            "created": published.date().isoformat() if published else None,
            "sure": any(hit["sure"] for hit in tracks),
            "tracks": [
                {
                    "id": hit["track"],
                    "sure": hit["sure"],
                    "source": hit["source"],
                    "at": None if hit["position"] is None else hit["position"] // 1000,
                    "comment": hit.get("comment"),
                }
                for hit in tracks
            ],
        }

    @property
    def used(self) -> dict[str, int]:
        """Return the requests of the last 24 hours."""
        return {
            "searches_24h": len(self._client.searches.used),
            "requests_24h": len(self._client.requests.used),
        }

    def as_page(self) -> dict[str, Any]:
        """Return everything for the page."""
        closed = set(self.log.closed)
        return {
            "rows": self.data,
            "problem": self.problem,
            "missing": sorted(self.missing),
            "chosen": len(self.log.chosen),
            "comments": self.log.comments,
            "closed": sorted(
                name for name, row in self.log.chosen.items() if row[0] in closed
            ),
            "closed_found": len(closed - {row[0] for row in self.log.chosen.values()}),
            "channels": sum(row[1] is not None for row in self.log.channels.values()),
            "videos": len(self.log.videos),
        }


async def async_restart(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> None:
    """Start the search with the present key and channels, or end it.

    This leaves the searches at SoundCloud alone.
    """
    data = entry.runtime_data
    if data.youtube:
        await data.youtube.async_stop()
        data.youtube = None
    store: Store[dict[str, Any]] = Store(
        hass,
        STORAGE_VERSION,
        f"{DOMAIN}.{entry.entry_id}.youtube",
        private=True,
        atomic_writes=True,
    )
    if not (key := entry.data.get(CONF_YOUTUBE_KEY)):
        await store.async_remove()
        return
    stored = await store.async_load() or {}
    client = YouTubeClient(
        async_get_clientsession(hass),
        key,
        searches=stored.get("searches", ()),
        requests=stored.get("requests", ()),
    )
    data.youtube = YouTubeCoordinator(
        hass,
        entry,
        client,
        data.counters,
        data.played,
        data.scene.settings,
        store,
        stored,
    )
    data.youtube.async_start()
