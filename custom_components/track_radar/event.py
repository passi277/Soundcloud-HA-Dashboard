"""Event for new well-known supporters."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, EVENT_NEW_SUPPORTERS
from .coordinator import TrackRadarConfigEntry
from .supporter_coordinator import SupportersCoordinator, SupportersData

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TrackRadarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the event."""
    data = entry.runtime_data
    async_add_entities(
        [NewSupportersEvent(data.supporters, data.counters.data.profile.urn)]
    )


class NewSupportersEvent(CoordinatorEntity[SupportersCoordinator], EventEntity):
    """Fires once per update that found new accounts.

    Events are recorded and restored, so they contain numbers only.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "new_supporters"
    _attr_event_types = [EVENT_NEW_SUPPORTERS]  # noqa: RUF012

    def __init__(self, coordinator: SupportersCoordinator, urn: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{urn}_new_supporters_event"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})
        self._handled: SupportersData | None = coordinator.data

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire when an update brought new accounts, but only once."""
        data = self.coordinator.data
        if data is not None and data is not self._handled:
            self._handled = data
            if data.new:
                self._trigger_event(
                    EVENT_NEW_SUPPORTERS,
                    {"count": data.new, "threshold": self.coordinator.threshold},
                )
        super()._handle_coordinator_update()
