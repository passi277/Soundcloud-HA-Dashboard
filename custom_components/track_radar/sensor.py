"""Sensors for the profile and its tracks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Track
from .const import DOMAIN
from .coordinator import CountersCoordinator, CountersData, TrackRadarConfigEntry
from .supporter_coordinator import SupportersCoordinator, SupportersData

# Rows in an attribute. The action returns more.
MAX_ROWS = 25

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ProfileSensorDescription(SensorEntityDescription):
    """Describes a profile sensor."""

    value_fn: Callable[[CountersData], int | None]
    attributes_fn: Callable[[CountersData], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class TrackSensorDescription(SensorEntityDescription):
    """Describes a track sensor."""

    value_fn: Callable[[Track], float | None]


@dataclass(frozen=True, kw_only=True)
class SupporterSensorDescription(SensorEntityDescription):
    """Describes a sensor about supporters, with a table as attribute."""

    value_fn: Callable[[SupportersData], int]
    rows_fn: Callable[[SupportersCoordinator, SupportersData], list[dict[str, Any]]]


# Counters use TOTAL and not TOTAL_INCREASING: they can drop, for example when
# plays are cleaned up or a like is taken back. That must not look like a reset.
PROFILE_SENSORS = (
    ProfileSensorDescription(
        key="followers",
        translation_key="followers",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda data: data.profile.followers,
    ),
    ProfileSensorDescription(
        key="tracks",
        translation_key="tracks",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.tracks) if data.complete else None,
        attributes_fn=lambda data: {"excluded_uploads": data.excluded},
    ),
    ProfileSensorDescription(
        key="total_plays",
        translation_key="total_plays",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda data: data.total_plays,
    ),
)

SUPPORTER_SENSORS = (
    SupporterSensorDescription(
        key="known_supporters",
        translation_key="known_supporters",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.known),
        rows_fn=lambda c, data: [c.as_row(s) for s in data.known[:MAX_ROWS]],
    ),
    SupporterSensorDescription(
        key="new_supporters",
        translation_key="new_supporters",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.recent),
        rows_fn=lambda c, data: [c.as_row(s) for s in data.recent[:MAX_ROWS]],
    ),
    SupporterSensorDescription(
        key="superfans",
        translation_key="superfans",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.superfans),
        rows_fn=lambda c, data: [c.as_row(s) for s in data.superfans[:MAX_ROWS]],
    ),
    SupporterSensorDescription(
        key="comment_hotspots",
        translation_key="comment_hotspots",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: sum(len(spots) for spots in data.hotspots.values()),
        rows_fn=lambda c, data: c.hotspot_rows()[:MAX_ROWS],
    ),
)

TRACK_SENSORS = (
    TrackSensorDescription(
        key="plays",
        translation_key="plays",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda track: track.plays,
    ),
    TrackSensorDescription(
        key="like_rate",
        translation_key="like_rate",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=lambda track: track.like_rate,
    ),
    TrackSensorDescription(
        key="likes",
        translation_key="likes",
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda track: track.likes,
    ),
    TrackSensorDescription(
        key="reposts",
        translation_key="reposts",
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda track: track.reposts,
    ),
    TrackSensorDescription(
        key="comments",
        translation_key="comments",
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda track: track.comments,
    ),
    TrackSensorDescription(
        key="downloads",
        translation_key="downloads",
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda track: track.downloads,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TrackRadarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors, and add sensors for new uploads later on."""
    coordinator = entry.runtime_data.counters
    profile_device_id = coordinator.async_profile_device_id()
    async_add_entities(ProfileSensor(coordinator, d) for d in PROFILE_SENSORS)
    async_add_entities(
        SupporterSensor(entry.runtime_data.supporters, d, coordinator.data.profile.urn)
        for d in SUPPORTER_SENSORS
    )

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
                TrackSensor(coordinator, description, urn, profile_device_id)
                for urn in new
                for description in TRACK_SENSORS
            )

    add_new_tracks()
    entry.async_on_unload(coordinator.async_add_listener(add_new_tracks))


class ProfileSensor(CoordinatorEntity[CountersCoordinator], SensorEntity):
    """A number about the whole profile."""

    _attr_has_entity_name = True
    entity_description: ProfileSensorDescription

    def __init__(
        self, coordinator: CountersCoordinator, description: ProfileSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        urn = coordinator.data.profile.urn
        self._attr_unique_id = f"{urn}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})

    @property
    def native_value(self) -> int | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional numbers."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class SupporterSensor(CoordinatorEntity[SupportersCoordinator], SensorEntity):
    """A number about supporters. The table must never reach the recorder."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"rows"})
    entity_description: SupporterSensorDescription

    def __init__(
        self,
        coordinator: SupportersCoordinator,
        description: SupporterSensorDescription,
        urn: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{urn}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})

    @property
    def native_value(self) -> int | None:
        """Return the value, unknown until the first update is done."""
        if (data := self.coordinator.data) is None:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the table."""
        if (data := self.coordinator.data) is None:
            return None
        return {
            "incomplete_lists": data.incomplete,
            "rows": self.entity_description.rows_fn(self.coordinator, data),
        }


class TrackSensor(CoordinatorEntity[CountersCoordinator], SensorEntity):
    """A number about one track."""

    _attr_has_entity_name = True
    entity_description: TrackSensorDescription

    def __init__(
        self,
        coordinator: CountersCoordinator,
        description: TrackSensorDescription,
        urn: str,
        profile_device_id: str,
    ) -> None:
        """Initialize the sensor. The URN identifies the track, not its title."""
        super().__init__(coordinator)
        self.entity_description = description
        self._urn = urn
        track = coordinator.data.tracks[urn]
        self._attr_unique_id = f"{urn}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, urn)},
            name=track.title,
            manufacturer="SoundCloud",
            model="Track",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=track.permalink_url,
            via_device_id=profile_device_id,
        )

    @property
    def available(self) -> bool:
        """Return whether the track was part of the last update."""
        return super().available and self._urn in self.coordinator.data.tracks

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        if (track := self.coordinator.data.tracks.get(self._urn)) is None:
            return None
        return self.entity_description.value_fn(track)
