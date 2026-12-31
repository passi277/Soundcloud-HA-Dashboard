"""Coordinator for the weekly look at the scene."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ApiError,
    AuthError,
    FoundSet,
    FoundTrack,
    RadarClient,
    RateLimitedError,
)
from .const import (
    CONF_BPM_MAX,
    CONF_BPM_MIN,
    CONF_EXCLUDED_WORDS,
    CONF_MAX_TRACK_MINUTES,
    CONF_SCENE_DAYS,
    CONF_SCENE_TERMS,
    DEFAULT_BPM_MAX,
    DEFAULT_BPM_MIN,
    DEFAULT_EXCLUDED_WORDS,
    DEFAULT_MAX_TRACK_MINUTES,
    DEFAULT_SCENE_DAYS,
    DEFAULT_SCENE_TERMS,
    DOMAIN,
    LOGGER,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .genres import GENRES, base_genre
from .progress import Progress, tracked
from .scene import MIN_AGE_DAYS, SceneSettings, evaluate

SCAN_INTERVAL = timedelta(days=7)
RETRY_INTERVAL = timedelta(hours=6)
WINDOW = timedelta(days=7)
MIN_WINDOW = timedelta(days=1)
MIN_PART = timedelta(hours=1)
# With more gaps than this the old report is better than a new one.
MIN_COVERAGE = 0.8
# The other genres are much bigger, so only a part of every week is read.
GENRE_PAGES = 2
# Raise this when the reports about the genres change.
GENRE_VERSION = 1
# A report that is newer than this does not have to be made again.
FRESH = timedelta(days=6)


def _age(report: dict[str, Any]) -> timedelta:
    return dt_util.utcnow() - datetime.fromisoformat(report["scanned_at"])


class SceneCoordinator(DataUpdateCoordinator[dict[str, Any] | None]):
    """Search the scene once a week and keep nothing but totals."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        store: Store[dict[str, Any]],
        stored: dict[str, Any] | None,
    ) -> None:
        """Initialize the coordinator with the last report, if it still fits."""
        options = entry.options
        self.settings = SceneSettings(
            terms=tuple(options.get(CONF_SCENE_TERMS, DEFAULT_SCENE_TERMS)),
            bpm_min=options.get(CONF_BPM_MIN, DEFAULT_BPM_MIN),
            bpm_max=options.get(CONF_BPM_MAX, DEFAULT_BPM_MAX),
            days=options.get(CONF_SCENE_DAYS, DEFAULT_SCENE_DAYS),
            excluded_words=tuple(
                options.get(CONF_EXCLUDED_WORDS, DEFAULT_EXCLUDED_WORDS)
            ),
            max_minutes=options.get(CONF_MAX_TRACK_MINUTES, DEFAULT_MAX_TRACK_MINUTES),
        )
        main = base_genre(self.settings.terms)
        self.genre_settings = {
            genre.key: replace(
                self.settings,
                terms=genre.terms,
                also=genre.also,
                bpm_min=genre.bpm[0] if genre.bpm else self.settings.bpm_min,
                bpm_max=genre.bpm[1] if genre.bpm else self.settings.bpm_max,
            )
            for genre in GENRES
            if self.settings.terms and genre.key != main
        }
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar scene",
            update_interval=SCAN_INTERVAL if self.settings.terms else None,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._store = store
        # Sees every upload that a scan finds.
        self.inspect: Callable[[FoundSet], None] | None = None
        self.scanning = False
        self._again = False
        # Whether a scan is needed right after the start.
        self.due = True
        self.data = None
        if self.enabled and stored and stored["settings"] == self.settings.as_list():
            self.data = stored
            self.due = False
            if stored.get("genre_version") != GENRE_VERSION:
                self.data = stored | {"genres": {}}
            # A restart must not postpone the next scan.
            left = SCAN_INTERVAL - _age(stored)
            if (
                left <= timedelta(0)
                or self.genre_settings.keys() - self.data["genres"].keys()
            ):
                self.due = True
            else:
                self.update_interval = left

    @property
    def enabled(self) -> bool:
        """Return whether there is anything to search for."""
        return bool(self.settings.terms)

    @tracked
    async def _async_update_data(self) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        self.scanning = True
        self.update_interval = RETRY_INTERVAL
        try:
            report, all_read = await self._async_scan_missing()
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
        finally:
            self.scanning = False
            self._again = False
        if all_read:
            self.update_interval = max(
                SCAN_INTERVAL - _age(report), timedelta(minutes=1)
            )
        return report

    async def async_scan_again(self) -> None:
        """Scan everything, even what is still fresh."""
        self._again = True
        await self.async_refresh()

    def _is_fresh(self, report: dict[str, Any] | None) -> bool:
        return (
            not self._again
            and report is not None
            and timedelta(0) <= _age(report) < FRESH
        )

    async def _async_scan_missing(self) -> tuple[dict[str, Any], bool]:
        """Scan one genre after the other, and keep each result at once.

        After a restart only what is missing or old is scanned. The main report
        must not depend on the genres. When one fails, its last report stays.
        """
        now = dt_util.utcnow()
        genres = {
            key: part
            for key, part in (self.data or {}).get("genres", {}).items()
            if key in self.genre_settings
        }
        report = self.data
        if report is None or not self._is_fresh(report):
            report = await self._async_scan(now)
            report = await self._async_keep(report, genres)
        all_read = True
        due = {
            key: settings
            for key, settings in self.genre_settings.items()
            if not self._is_fresh(genres.get(key))
        }
        self.progress.step("genres", len(due) * len(self._windows(now)))
        for key, settings in due.items():
            try:
                genres[key] = await self._async_scan_genre(settings, now)
            except AuthError:
                raise
            except ApiError as err:
                LOGGER.debug("Genre %s could not be read: %s", key, err)
                all_read = False
            else:
                report = await self._async_keep(report, genres)
        return report, all_read

    async def _async_keep(
        self, report: dict[str, Any], genres: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        """Store and show what is known so far."""
        report = report | {"genres": dict(genres), "genre_version": GENRE_VERSION}
        # Write nothing once the entry was removed.
        if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
            await self._store.async_save(report)
        self.data = report
        self.async_update_listeners()
        return report

    def _windows(self, now: datetime) -> list[tuple[datetime, datetime]]:
        end = now - timedelta(days=MIN_AGE_DAYS)
        start = now - timedelta(days=self.settings.days)
        windows = []
        while start < end:
            windows.append((start, min(start + WINDOW, end)))
            start += WINDOW
        return windows

    async def _async_evaluate(
        self, found: dict[str, FoundTrack], settings: SceneSettings, now: datetime
    ) -> dict[str, Any]:
        return await self.hass.async_add_executor_job(
            partial(
                evaluate,
                found.values(),
                settings,
                self._counters.data.profile.urn,
                now,
                dt_util.get_default_time_zone(),
            )
        )

    async def _async_scan_genre(
        self, settings: SceneSettings, now: datetime
    ) -> dict[str, Any]:
        """Read a part of every week, as long as two pages can hold.

        All searches cover the same part, and it is always read to the end.
        Otherwise the unknown order of the results would decide what counts.
        """
        found: dict[str, FoundTrack] = {}
        part = WINDOW
        total = read = missing = timedelta(0)
        error: ApiError | None = None
        for index, (start, end) in enumerate(self._windows(now)):
            week = end - start
            self.progress.advance()
            while True:
                length = min(part, week)
                # Another part of the week every time, so all weekdays count.
                first = start + (week - length) * (index % 7) / 6
                items: dict[str, FoundTrack] = {}
                complete = failed = False
                for term in settings.terms:
                    for field in ("genres", "tags"):
                        try:
                            if isinstance(error, RateLimitedError):
                                raise error
                            listing = await self._client.async_search_tracks(
                                field,
                                term,
                                first,
                                first + length,
                                GENRE_PAGES,
                                self.inspect,
                            )
                        except AuthError:
                            raise
                        except ApiError as err:
                            error, failed = err, True
                            break
                        items |= {item.track.urn: item for item in listing.items}
                        complete = listing.complete
                        if not complete and length > MIN_PART:
                            break
                    if failed or (not complete and length > MIN_PART):
                        break
                if failed or complete or length <= MIN_PART:
                    break
                part = length / 2
            total += week
            if failed:
                missing += week
                continue
            read += length
            found |= items
        if error is not None and missing / total > 1 - MIN_COVERAGE:
            raise error
        report = await self._async_evaluate(found, settings, now)
        return {
            **report,
            "coverage": round((1 - missing / total) * 100),
            # How much of the period was looked at.
            "share": round(read / total * 100),
            "scanned_at": now.isoformat(),
        }

    async def _async_scan(self, now: datetime) -> dict[str, Any]:
        windows = self._windows(now)

        found: dict[str, FoundTrack] = {}
        searches = [
            (field, term, *window)
            for term in self.settings.terms
            for field in ("genres", "tags")
            for window in windows
        ]
        total = timedelta(0)
        missing = timedelta(0)
        error: ApiError | None = None
        # A search may be split, so the days count and not the searches.
        self.progress.step(
            "scene", sum((last - first).days for _, _, first, last in searches)
        )
        noted = 0
        while searches:
            self.progress.advance(total.days - noted)
            noted = total.days
            field, term, first, last = searches.pop()
            try:
                if isinstance(error, RateLimitedError):
                    raise error
                listing = await self._client.async_search_tracks(
                    field, term, first, last, inspect=self.inspect
                )
            except AuthError:
                raise
            except ApiError as err:
                error = err
                total += last - first
                missing += last - first
                continue
            found |= {item.track.urn: item for item in listing.items}
            if not listing.complete and last - first > MIN_WINDOW:
                # More results than can be read, so look closer.
                middle = first + (last - first) / 2
                searches += [(field, term, first, middle), (field, term, middle, last)]
                continue
            total += last - first
            if not listing.complete:
                missing += last - first

        coverage = 1 - missing / total
        if error is not None and coverage < MIN_COVERAGE:
            raise error
        report = await self._async_evaluate(found, self.settings, now)
        LOGGER.debug("Scene scan used %d tracks", report["sample"]["used"])
        return {
            **report,
            # Share of the period that was read to the end. The search itself may
            # leave out tracks, and nothing in the response would show that.
            "coverage": round(coverage * 100),
            "scanned_at": now.isoformat(),
            "settings": self.settings.as_list(),
        }
