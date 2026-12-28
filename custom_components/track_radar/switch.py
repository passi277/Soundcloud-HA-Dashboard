"""Switches for the genres of the own tracks and sets.

An upload can have several genres, which a select entity could not express.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Track
from .const import DOMAIN, MODEL_SET, MODEL_TRACK
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .genres import GENRES

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TrackRadarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches, and add some for new uploads later on."""
    coordinator = entry.runtime_data.counters
    profile_device_id = coordinator.async_profile_device_id()
    known: set[tuple[str, bool]] = set()

    @callback
    def add_new_uploads() -> None:
        data = coordinator.data
        current = {(urn, False) for urn in data.tracks}
        current |= {(urn, True) for urn in data.sets}
        # Forget uploads whose device is gone, so that they can come back.
        known.intersection_update(current)
        new = current - known
        known.update(new)
        if new:
            async_add_entities(
                GenreSwitch(coordinator, urn, is_set, genre.key, profile_device_id)
                for urn, is_set in new
                for genre in GENRES
            )

    add_new_uploads()
    entry.async_on_unload(coordinator.async_add_listener(add_new_uploads))


class GenreSwitch(CoordinatorEntity[CountersCoordinator], SwitchEntity):
    """Whether an upload belongs to a genre. The tag suggestions follow it."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: CountersCoordinator,
        urn: str,
        is_set: bool,
        genre: str,
        profile_device_id: str,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._urn = urn
        self._is_set = is_set
        self._genre = genre
        self._attr_translation_key = f"genre_{genre}"
        self._attr_unique_id = f"{urn}_{'set_' if is_set else ''}genre_{genre}"
        track = self._uploads[urn]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, urn)},
            name=track.title,
            manufacturer="SoundCloud",
            model=MODEL_SET if is_set else MODEL_TRACK,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=track.permalink_url,
            via_device_id=profile_device_id,
        )

    @property
    def _uploads(self) -> dict[str, Track]:
        data = self.coordinator.data
        return data.sets if self._is_set else data.tracks

    @property
    def available(self) -> bool:
        """The choice is stored here, so a failed update does not matter."""
        return self._urn in self._uploads

    @property
    def is_on(self) -> bool | None:
        """Return whether the genre was chosen, or is named by title or tags."""
        if (track := self._uploads.get(self._urn)) is None:
            return None
        kinds = self.coordinator.config_entry.runtime_data.kinds
        return self._genre in kinds.genres_of(track)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Add the genre."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Remove the genre."""
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        if (track := self._uploads.get(self._urn)) is None:
            return
        kinds = self.coordinator.config_entry.runtime_data.kinds
        genres = {*kinds.genres_of(track)} - {self._genre}
        if on:
            genres.add(self._genre)
        await kinds.async_choose_genres(self._urn, genres, self.coordinator.data)
        self.coordinator.async_update_listeners()
