"""Coordinator for the counters of the user's own tracks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ApiError,
    AuthError,
    Profile,
    RadarClient,
    RateLimitedError,
    Track,
)
from .const import (
    CONF_EXCLUDED_WORDS,
    CONF_MAX_TRACK_MINUTES,
    CONF_UPDATE_HOURS,
    CONF_USER_URN,
    DEFAULT_EXCLUDED_WORDS,
    DEFAULT_MAX_TRACK_MINUTES,
    DEFAULT_UPDATE_HOURS,
    DOMAIN,
    LOGGER,
    MODEL_SET,
)
from .counter_log import CounterLog
from .releases import ReleaseLog
from .selection import is_selected
from .tag_history import TagHistory

if TYPE_CHECKING:
    from .kinds import TrackKinds
    from .playlist_coordinator import PlaylistsCoordinator
    from .scene_coordinator import SceneCoordinator
    from .supporter_coordinator import SupportersCoordinator

# A track must be missing from this many complete lists in a row before the
# integration asks whether it is gone.
MISSES_BEFORE_CHECK = 2


@dataclass(slots=True)
class TrackRadarData:
    """Runtime data of a config entry."""

    client: RadarClient
    counters: CountersCoordinator
    supporters: SupportersCoordinator
    scene: SceneCoordinator
    playlists: PlaylistsCoordinator
    kinds: TrackKinds


type TrackRadarConfigEntry = ConfigEntry[TrackRadarData]


@dataclass(frozen=True, slots=True)
class CountersData:
    """Result of one update."""

    profile: Profile
    tracks: dict[str, Track]
    # Uploads that do not count as tracks, mostly DJ sets.
    sets: dict[str, Track]
    complete: bool

    @property
    def excluded(self) -> int:
        """Return how many uploads do not count as tracks."""
        return len(self.sets)

    @property
    def total_plays(self) -> int | None:
        """Return the sum of all plays, or None when a part is unknown."""
        plays = [track.plays for track in self.tracks.values()]
        if not self.complete or None in plays:
            return None
        return sum(count for count in plays if count is not None)


class CountersCoordinator(DataUpdateCoordinator[CountersData]):
    """Fetch the profile and the counters of all tracks."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        history_store: Store[dict[str, Any]],
        history: dict[str, Any] | None,
        sets_store: Store[dict[str, Any]],
        sets: dict[str, Any] | None,
        releases_store: Store[dict[str, Any]],
        releases: dict[str, Any] | None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar counters",
            update_interval=timedelta(
                hours=entry.options.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS)
            ),
            # Keep writing unchanged values so that statistics have no gaps.
            always_update=True,
        )
        self._client = client
        self._misses: dict[str, int] = {}
        self._history_store = history_store
        self.history = TagHistory(history)
        self._sets_store = sets_store
        self.sets_log = CounterLog(sets)
        self._releases_store = releases_store
        self.releases = ReleaseLog(releases)
        self.updated_at: datetime | None = None

    async def _async_update_data(self) -> CountersData:
        user_urn = self.config_entry.data[CONF_USER_URN]
        try:
            profile = await self._client.async_get_profile(user_urn)
            page = await self._client.async_get_tracks(user_urn)
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except RateLimitedError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="rate_limited",
                retry_after=err.retry_after,
            ) from err
        except ApiError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        options = self.config_entry.options
        words = options.get(CONF_EXCLUDED_WORDS, DEFAULT_EXCLUDED_WORDS)
        minutes = options.get(CONF_MAX_TRACK_MINUTES, DEFAULT_MAX_TRACK_MINUTES)
        tracks = {
            track.urn: track
            for track in page.tracks
            if is_selected(track, words, minutes)
        }
        sets = {t.urn: t for t in page.tracks if t.urn not in tracks}
        await self._async_sync_devices(profile, tracks, sets, page.complete)
        changed = self.history.record(tracks.values(), dt_util.utcnow())
        self.sets_log.record(
            sets.values(), dt_util.now().date(), complete=page.complete
        )
        self.releases.record(page.tracks, dt_util.utcnow(), complete=page.complete)
        # Write nothing once the entry was removed.
        if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
            if changed:
                await self._history_store.async_save(self.history.as_dict())
            await self._sets_store.async_save(self.sets_log.as_dict())
            await self._releases_store.async_save(self.releases.as_dict())
        self.updated_at = dt_util.utcnow()
        return CountersData(profile, tracks, sets, page.complete)

    async def _async_sync_devices(
        self,
        profile: Profile,
        tracks: dict[str, Track],
        sets: dict[str, Track],
        complete: bool,
    ) -> None:
        """Follow renames and remove devices of deleted uploads."""
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            urn = next((i for d, i in device.identifiers if d == DOMAIN), None)
            if urn is None or urn == profile.urn:
                continue
            if urn in tracks and device.model == MODEL_SET:
                # It counts as something else now and gets a new device.
                registry.async_remove_device(device.id)
            elif urn in sets and device.model != MODEL_SET:
                registry.async_remove_device(device.id)
            elif track := tracks.get(urn) or sets.get(urn):
                self._misses.pop(urn, None)
                if device.name != track.title:
                    registry.async_update_device(device.id, name=track.title)
            elif complete and await self._async_is_gone(urn):
                self._misses.pop(urn, None)
                registry.async_remove_device(device.id)

    async def _async_is_gone(self, urn: str) -> bool:
        """Return whether a track missing from the list was really deleted."""
        self._misses[urn] = self._misses.get(urn, 0) + 1
        if self._misses[urn] < MISSES_BEFORE_CHECK:
            return False
        try:
            return not await self._client.async_track_exists(urn)
        except ApiError:
            return False

    @callback
    def async_profile_device_id(self) -> str:
        """Create or update the profile device and return its ID."""
        profile = self.data.profile
        return (
            dr.async_get(self.hass)
            .async_get_or_create(
                config_entry_id=self.config_entry.entry_id,
                identifiers={(DOMAIN, profile.urn)},
                name=profile.username,
                manufacturer="SoundCloud",
                model="Profile",
                entry_type=dr.DeviceEntryType.SERVICE,
                configuration_url=profile.permalink_url,
            )
            .id
        )
