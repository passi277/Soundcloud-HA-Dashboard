"""Events for new numbers and new well-known supporters."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, EVENT_NEW_NUMBERS, EVENT_NEW_SUPPORTERS
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .news import News
from .supporter_coordinator import SupportersCoordinator, SupportersData

PARALLEL_UPDATES = 0

# Automations need a moment after the start before they notice events.
START_DELAY = 30


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TrackRadarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the event."""
    data = entry.runtime_data
    urn = data.counters.data.profile.urn
    async_add_entities(
        [
            NewSupportersEvent(data.supporters, urn),
            NewNumbersEvent(data.counters, urn),
        ]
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


class NewNumbersEvent(CoordinatorEntity[CountersCoordinator], EventEntity):
    """Fires after each update that changed the own numbers."""

    _attr_has_entity_name = True
    _attr_translation_key = "new_numbers"
    _attr_event_types = [EVENT_NEW_NUMBERS]  # noqa: RUF012
    _unrecorded_attributes = frozenset({"top_title"})

    def __init__(self, coordinator: CountersCoordinator, urn: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{urn}_new_numbers_event"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})
        self._handled: News | None = None

    async def async_added_to_hass(self) -> None:
        """Report later what the update during the start brought."""
        await super().async_added_to_hass()
        if self.coordinator.news is None:
            return

        @callback
        def report(_: datetime) -> None:
            if self._fire():
                self.async_write_ha_state()

        @callback
        def started(hass: HomeAssistant) -> None:
            self.async_on_remove(async_call_later(hass, START_DELAY, report))

        self.async_on_remove(async_at_started(self.hass, started))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire when an update brought new numbers, but only once."""
        self._fire()
        super()._handle_coordinator_update()

    @callback
    def _fire(self) -> bool:
        """Trigger the event unless there is nothing new to report."""
        news = self.coordinator.news
        if not news or news is self._handled:
            return False
        self._handled = news
        self._trigger_event(
            EVENT_NEW_NUMBERS,
            {
                **news.counters,
                "followers": news.followers,
                "new_uploads": news.new_uploads,
                "top_title": news.top_title,
                "top_plays": news.top_plays,
                "since": news.since.isoformat(),
            },
        )
        return True
