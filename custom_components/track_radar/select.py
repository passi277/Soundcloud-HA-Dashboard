"""Whether an own track is an original or an edit."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MODEL_TRACK
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .scene import EDIT, ORIGINAL

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TrackRadarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the entities, and add some for new tracks later on."""
    coordinator = entry.runtime_data.counters
    profile_device_id = coordinator.async_profile_device_id()
    known: set[str] = set()

    @callback
    def add_new_tracks() -> None:
        current = coordinator.data.tracks.keys()
        # Forget tracks whose device is gone, so that they can come back.
        known.intersection_update(current)
        new = current - known
        known.update(new)
        if new:
            async_add_entities(
                KindSelect(coordinator, urn, profile_device_id) for urn in new
            )

    add_new_tracks()
    entry.async_on_unload(coordinator.async_add_listener(add_new_tracks))


class KindSelect(CoordinatorEntity[CountersCoordinator], SelectEntity):
    """What a track is. The tag suggestions follow it."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "kind"

    def __init__(
        self, coordinator: CountersCoordinator, urn: str, profile_device_id: str
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._urn = urn
        self._attr_options = [ORIGINAL, EDIT]
        track = coordinator.data.tracks[urn]
        self._attr_unique_id = f"{urn}_kind"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, urn)},
            name=track.title,
            manufacturer="SoundCloud",
            model=MODEL_TRACK,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=track.permalink_url,
            via_device_id=profile_device_id,
        )

    @property
    def available(self) -> bool:
        """The choice is stored here, so a failed update does not matter."""
        return self._urn in self.coordinator.data.tracks

    @property
    def current_option(self) -> str | None:
        """Return the chosen kind, or the one the title names."""
        if (track := self.coordinator.data.tracks.get(self._urn)) is None:
            return None
        return self.coordinator.config_entry.runtime_data.kinds.kind_of(track)

    async def async_select_option(self, option: str) -> None:
        """Remember the kind."""
        await self.coordinator.config_entry.runtime_data.kinds.async_choose(
            self._urn, option, self.coordinator.data.tracks
        )
        self.coordinator.async_update_listeners()
