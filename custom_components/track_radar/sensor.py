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
