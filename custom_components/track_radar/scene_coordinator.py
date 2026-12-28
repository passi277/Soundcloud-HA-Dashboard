"""Coordinator for the weekly look at the scene."""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, FoundTrack, RadarClient, RateLimitedError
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
from .scene import MIN_AGE_DAYS, SceneSettings, evaluate

SCAN_INTERVAL = timedelta(days=7)
RETRY_INTERVAL = timedelta(hours=6)
WINDOW = timedelta(days=7)
MIN_WINDOW = timedelta(days=1)
# With more gaps than this the old report is better than a new one.
MIN_COVERAGE = 0.8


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
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar scene",
            update_interval=SCAN_INTERVAL if self.settings.terms else None,
            always_update=True,
        )
        self._client = client
        self._counters = counters
        self._store = store
        self.scanning = False
        self.data = None
        if self.enabled and stored and stored["settings"] == self.settings.as_list():
            self.data = stored
            age = dt_util.utcnow() - datetime.fromisoformat(stored["scanned_at"])
            # A restart must not postpone the next scan.
            self.update_interval = max(SCAN_INTERVAL - age, timedelta(minutes=1))

    @property
    def enabled(self) -> bool:
        """Return whether there is anything to search for."""
        return bool(self.settings.terms)

    async def _async_update_data(self) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        self.scanning = True
        self.update_interval = RETRY_INTERVAL
        try:
            report = await self._async_scan()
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
        self.update_interval = SCAN_INTERVAL
        # Write nothing once the entry was removed.
        if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
            await self._store.async_save(report)
        return report

    async def _async_scan(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        end = now - timedelta(days=MIN_AGE_DAYS)
        start = now - timedelta(days=self.settings.days)
        windows = []
        while start < end:
            windows.append((start, min(start + WINDOW, end)))
            start += WINDOW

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
        while searches:
            field, term, first, last = searches.pop()
            try:
                if isinstance(error, RateLimitedError):
                    raise error
                listing = await self._client.async_search_tracks(
                    field, term, first, last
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
        report = await self.hass.async_add_executor_job(
            partial(
                evaluate,
                found.values(),
                self.settings,
                self._counters.data.profile.urn,
                now,
                dt_util.get_default_time_zone(),
            )
        )
        LOGGER.debug("Scene scan used %d tracks", report["sample"]["used"])
        return {
            **report,
            # Share of the period that was read to the end. The search itself may
            # leave out tracks, and nothing in the response would show that.
            "coverage": round(coverage * 100),
            "scanned_at": now.isoformat(),
            "settings": self.settings.as_list(),
        }
