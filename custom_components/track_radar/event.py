"""Events for the own numbers and for new well-known supporters."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    EVENT_MILESTONE,
    EVENT_NEW_NUMBERS,
    EVENT_NEW_SUPPORTERS,
    EVENT_PLAYED,
    EVENT_WEEKLY,
    SIGNAL_PLAYED,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .news import News
from .supporter_coordinator import SupportersCoordinator, SupportersData
from .weekly import HOUR, tag_tip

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
            MilestoneEvent(data.counters, urn),
            WeeklyReviewEvent(data.counters, urn),
            PlayedEvent(data.counters, urn),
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
        # Triggers ignore an event that comes with the end of an outage.
        super()._handle_coordinator_update()
        data = self.coordinator.data
        if data is not None and data is not self._handled:
            self._handled = data
            if data.new:
                self._trigger_event(
                    EVENT_NEW_SUPPORTERS,
                    {"count": data.new, "threshold": self.coordinator.threshold},
                )
                self.async_write_ha_state()


class CountersEvent(CoordinatorEntity[CountersCoordinator], EventEntity):
    """Base class of the events about the own uploads.

    Titles are left out of the recorder.
    """

    _attr_has_entity_name = True
    _event: str

    def __init__(self, coordinator: CountersCoordinator, urn: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator)
        self._attr_translation_key = self._event
        self._attr_event_types = [self._event]
        self._attr_unique_id = f"{urn}_{self._event}_event"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})

    async def async_added_to_hass(self) -> None:
        """Report later what the update during the start brought."""
        await super().async_added_to_hass()

        @callback
        def report(_: datetime) -> None:
            self._report_start()
            if self._fire():
                self.async_write_ha_state()

        @callback
        def started(hass: HomeAssistant) -> None:
            self.async_on_remove(async_call_later(hass, START_DELAY, report))

        self.async_on_remove(async_at_started(self.hass, started))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire when an update brought something to report."""
        # Triggers ignore an event that comes with the end of an outage.
        super()._handle_coordinator_update()
        if self._fire():
            self.async_write_ha_state()

    @callback
    def _report_start(self) -> None:
        """Note that automations are ready now."""

    @callback
    def _fire(self) -> bool:
        """Trigger the event unless there is nothing new to report."""
        # A failed update makes the entity unavailable, and nobody would notice.
        if not self.coordinator.last_update_success or not (found := self._find()):
            return False
        self._trigger_event(self._event, found)
        return True

    def _find(self) -> dict[str, Any] | None:
        """Return what to report, but only once."""
        raise NotImplementedError


def _describe(news: News) -> dict[str, Any]:
    return {
        **news.counters,
        "followers": news.followers,
        "new_uploads": news.new_uploads,
        "top_title": news.top_title,
        "top_plays": news.top_plays,
        "since": news.since.isoformat(),
    }


class NewNumbersEvent(CountersEvent):
    """Fires after each update that changed the own numbers."""

    _event = EVENT_NEW_NUMBERS
    _unrecorded_attributes = frozenset({"top_title"})
    _handled: News | None = None

    def _find(self) -> dict[str, Any] | None:
        news = self.coordinator.news
        if not news or news is self._handled:
            return None
        self._handled = news
        return _describe(news)


class MilestoneEvent(CountersEvent):
    """Fires when a release is 1, 7 or 30 days old, with the comparison."""

    _event = EVENT_MILESTONE
    _unrecorded_attributes = frozenset({"releases"})
    _handled: list[tuple[str, int]] | None = None

    def _find(self) -> dict[str, Any] | None:
        reached = self.coordinator.reached
        if not reached or reached is self._handled:
            return None
        self._handled = reached
        data = self.coordinator.data
        found = []
        for group in (data.tracks, data.sets):
            rows = {
                (report["id"], row["day"]): row
                for report in self.coordinator.releases.report(group)
                for row in report["milestones"]
            }
            found += [
                {
                    "title": group[urn].title,
                    "set": group is data.sets,
                    **{key: row[key] for key in ("day", "plays", "likes", "reposts")},
                    "percent": None
                    if row["ratio"] is None
                    else round(row["ratio"] * 100) - 100,
                    "compared": row["releases"],
                }
                for urn, day in reached
                if urn in group
                and (row := rows.get((urn, day)))
                and row["plays"] is not None
            ]
        return {"count": len(found), "releases": found} if found else None


class WeeklyReviewEvent(CountersEvent):
    """Fires every Sunday evening, or as soon as possible after it."""

    _event = EVENT_WEEKLY
    _unrecorded_attributes = frozenset({"top_title", "tip_title"})

    async def async_added_to_hass(self) -> None:
        """Watch the clock and remember the first numbers."""
        await super().async_added_to_hass()
        week = self.coordinator.config_entry.runtime_data.week
        if not week.started and (current := self.coordinator.snapshot):
            week.start(current, dt_util.now())
            self._save()

        @callback
        def evening(_: datetime) -> None:
            if self._fire():
                self.async_write_ha_state()

        self.async_on_remove(
            async_track_time_change(self.hass, evening, hour=HOUR, minute=0, second=0)
        )

    @callback
    def _save(self) -> None:
        entry = self.coordinator.config_entry
        entry.async_create_task(
            self.hass,
            entry.runtime_data.week_store.async_save(entry.runtime_data.week.as_dict()),
        )

    def _find(self) -> dict[str, Any] | None:
        now, current = dt_util.now(), self.coordinator.snapshot
        data = self.coordinator.config_entry.runtime_data
        if current is None or not data.week.due(now):
            return None
        news, before = data.week.review(current, now)
        self._save()
        tip = tag_tip(
            data.scene.data,
            self.coordinator.data.tracks.values(),
            data.kinds.chosen,
            data.kinds.genres,
            self.coordinator.history,
            now,
        )
        if not news and not tip:
            return None
        return _describe(news) | {
            "plays_before": before,
            "tip_title": tip["title"] if tip else None,
            "tip_join": tip["join"] if tip else None,
            "tip_add": tip["add"] if tip else [],
        }


class PlayedEvent(CountersEvent):
    """Fires when own tracks were found in the sets of others.

    It says which own tracks, but never who played them.
    """

    _event = EVENT_PLAYED
    _unrecorded_attributes = frozenset({"titles"})

    def __init__(self, coordinator: CountersCoordinator, urn: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator, urn)
        self._waiting: list[dict[str, Any]] = []
        self._ready = False

    async def async_added_to_hass(self) -> None:
        """Listen to the searches."""

        @callback
        def found(new: list[dict[str, Any]]) -> None:
            self._waiting += new
            if self._ready and self._fire():
                self.async_write_ha_state()

        entry_id = self.coordinator.config_entry.entry_id
        self.async_on_remove(
            async_dispatcher_connect(self.hass, f"{SIGNAL_PLAYED}_{entry_id}", found)
        )
        await super().async_added_to_hass()

    @callback
    def _report_start(self) -> None:
        self._ready = True

    def _find(self) -> dict[str, Any] | None:
        if not self._ready or not self._waiting:
            return None
        new, self._waiting = self._waiting, []
        own = self.coordinator.data.tracks
        sure = [row for row in new if row["sure"]]
        titles = [own[row["track"]].title for row in sure or new if row["track"] in own]
        return {
            "count": len(new),
            "sure": len(sure),
            "titles": list(dict.fromkeys(titles)),
        }
