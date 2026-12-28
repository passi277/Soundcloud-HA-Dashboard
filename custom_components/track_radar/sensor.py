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
from homeassistant.util import dt as dt_util

from .api import Track
from .const import DOMAIN, MODEL_TRACK
from .coordinator import CountersCoordinator, CountersData, TrackRadarConfigEntry
from .playlist_coordinator import PlaylistsCoordinator
from .scene import ABOVE, BELOW, niches
from .scene_coordinator import SceneCoordinator
from .supporter_coordinator import SupportersCoordinator, SupportersData
from .tag_advice import advise, combo_table, tag_table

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

    value_fn: Callable[[SupportersData], int | None]
    rows_fn: Callable[[SupportersCoordinator, SupportersData], list[dict[str, Any]]]
    extra_fn: Callable[[SupportersData], dict[str, Any]] = lambda data: {}


@dataclass(frozen=True, kw_only=True)
class SceneSensorDescription(SensorEntityDescription):
    """Describes a sensor about the scene."""

    # Both get the last report, if there is one, the user's own tracks and what
    # the user chose them to be.
    value_fn: Callable[[dict[str, Any] | None, list[Track], dict[str, str]], int | None]
    attributes_fn: Callable[
        [dict[str, Any] | None, list[Track], dict[str, str]], dict[str, Any]
    ]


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
    SupporterSensorDescription(
        key="known_followers",
        translation_key="known_followers",
        value_fn=lambda data: (
            None if data.known_followers is None else len(data.known_followers)
        ),
        rows_fn=lambda c, data: c.follower_rows()[:MAX_ROWS],
        extra_fn=lambda data: {"read": data.followers_read},
    ),
    SupporterSensorDescription(
        key="places",
        translation_key="places",
        value_fn=lambda data: len(data.places["cities"]),
        rows_fn=lambda c, data: data.places["cities"][:MAX_ROWS],
        extra_fn=lambda data: {
            "countries": data.places["countries"][:MAX_ROWS],
            "sample": {
                key: data.places[key] for key in ("people", "with_city", "with_country")
            },
        },
    ),
)


def _mistakes(report: dict[str, Any] | None, tracks: list[Track]) -> list[dict]:
    return [
        {"track": row["track"], "url": row["url"], **mistake}
        for row in advise(report, tracks)
        for mistake in row["mistakes"]
    ]


def _trends(report: dict[str, Any] | None) -> dict[str, Any]:
    trends = report["trends"] if report else None
    if not trends:
        return {"rows": []}
    return {
        "rows": trends["tags"][:MAX_ROWS],
        "months": trends["months"],
        "templates": trends["templates"],
        "recent_days": trends["recent_days"],
    }


def _tag_check(report: dict[str, Any], tracks: list[Track]) -> list[dict]:
    """Return the most telling tags: clear results, then own tags, then the rest."""
    rows = tag_table(report, tracks)
    # Sorting is stable, so common tags stay in front within each group.
    rows.sort(
        key=lambda row: (row["status"] not in (ABOVE, BELOW), not row["own_tracks"])
    )
    return rows[:MAX_ROWS]


SCENE_SENSORS = (
    SceneSensorDescription(
        key="scene_tracks",
        translation_key="scene_tracks",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda report, tracks, kinds: (
            report["sample"]["used"] if report else None
        ),
        attributes_fn=lambda report, tracks, kinds: (
            {
                key: report[key]
                for key in ("scanned_at", "coverage", "sample", "bpm_missing", "peers")
            }
            if report
            else {}
        ),
    ),
    SceneSensorDescription(
        key="scene_tags",
        translation_key="scene_tags",
        value_fn=lambda report, tracks, kinds: len(report["tags"]) if report else None,
        attributes_fn=lambda report, tracks, kinds: {
            "rows": _tag_check(report, tracks) if report else []
        },
    ),
    SceneSensorDescription(
        key="niche_tags",
        translation_key="niche_tags",
        value_fn=lambda report, tracks, kinds: len(niches(report)) if report else None,
        attributes_fn=lambda report, tracks, kinds: {
            "rows": tag_table({"tags": niches(report)}, tracks)[:MAX_ROWS]
            if report
            else []
        },
    ),
    SceneSensorDescription(
        key="tag_suggestions",
        translation_key="tag_suggestions",
        value_fn=lambda report, tracks, kinds: (
            sum(
                any(not tag["reason"].startswith("keep") for tag in row["tags"])
                for row in advise(report, tracks, kinds.chosen, kinds.genres)
            )
            if report
            else None
        ),
        attributes_fn=lambda report, tracks, kinds: {
            "rows": advise(report, tracks, kinds.chosen, kinds.genres)[:MAX_ROWS]
            if report
            else []
        },
    ),
    SceneSensorDescription(
        key="tag_trends",
        translation_key="tag_trends",
        value_fn=lambda report, tracks, kinds: (
            len(report["trends"]["tags"]) if report and report["trends"] else None
        ),
        attributes_fn=lambda report, tracks, kinds: _trends(report),
    ),
    SceneSensorDescription(
        key="tag_combos",
        translation_key="tag_combos",
        value_fn=lambda report, tracks, kinds: (
            len(report["combos"]) if report else None
        ),
        attributes_fn=lambda report, tracks, kinds: {
            "rows": combo_table(report, tracks) if report else []
        },
    ),
    # Split tags can be found without a report too.
    SceneSensorDescription(
        key="tag_mistakes",
        translation_key="tag_mistakes",
        value_fn=lambda report, tracks, kinds: len(_mistakes(report, tracks)),
        attributes_fn=lambda report, tracks, kinds: {
            "rows": _mistakes(report, tracks)[:MAX_ROWS]
        },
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

    async_add_entities(
        SceneSensor(entry.runtime_data.scene, coordinator, d) for d in SCENE_SENSORS
    )

    async_add_entities(
        [
            TagChangesSensor(coordinator),
            PlaylistsSensor(entry.runtime_data.playlists, coordinator),
        ]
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
    _unrecorded_attributes = frozenset({"rows", "countries", "read", "sample"})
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
            **self.entity_description.extra_fn(data),
        }


class SceneSensor(CoordinatorEntity[SceneCoordinator], SensorEntity):
    """A number about the scene, with details that are not recorded."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset(
        {
            "rows",
            "scanned_at",
            "coverage",
            "sample",
            "bpm_missing",
            "peers",
            "months",
            "templates",
            "recent_days",
        }
    )
    entity_description: SceneSensorDescription

    def __init__(
        self,
        coordinator: SceneCoordinator,
        counters: CountersCoordinator,
        description: SceneSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._counters = counters
        urn = counters.data.profile.urn
        self._attr_unique_id = f"{urn}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})
        self._update()

    async def async_added_to_hass(self) -> None:
        """Also follow the own tracks, whose tags may change."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._counters.async_add_listener(self._handle_coordinator_update)
        )

    @property
    def available(self) -> bool:
        """Keep showing the last report when a scan failed."""
        return self.coordinator.data is not None or super().available

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update()
        super()._handle_coordinator_update()

    def _update(self) -> None:
        report = self.coordinator.data
        tracks = list(self._counters.data.tracks.values())
        kinds = self.coordinator.config_entry.runtime_data.kinds
        self._attr_native_value = self.entity_description.value_fn(
            report, tracks, kinds
        )
        self._attr_extra_state_attributes = self.entity_description.attributes_fn(
            report, tracks, kinds
        )


class TagChangesSensor(CoordinatorEntity[CountersCoordinator], SensorEntity):
    """Changes of the tags, with the plays before and after."""

    _attr_has_entity_name = True
    _attr_translation_key = "tag_changes"
    _unrecorded_attributes = frozenset({"rows", "ready_from"})

    def __init__(self, coordinator: CountersCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        urn = coordinator.data.profile.urn
        self._attr_unique_id = f"{urn}_tag_changes"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})
        self._update()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update()
        super()._handle_coordinator_update()

    def _update(self) -> None:
        tracks = list(self.coordinator.data.tracks.values())
        history = self.coordinator.history
        rows = history.report(tracks, dt_util.utcnow())
        ready = history.baseline_ready(tracks)
        self._attr_native_value = len(rows)
        self._attr_extra_state_attributes = {
            "rows": rows[:MAX_ROWS],
            "ready_from": ready.isoformat() if ready else None,
        }


class PlaylistsSensor(CoordinatorEntity[PlaylistsCoordinator], SensorEntity):
    """Playlists that may suit the own tracks."""

    _attr_has_entity_name = True
    _attr_translation_key = "playlists"
    _unrecorded_attributes = frozenset({"rows"})

    def __init__(
        self, coordinator: PlaylistsCoordinator, counters: CountersCoordinator
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        urn = counters.data.profile.urn
        self._attr_unique_id = f"{urn}_playlists"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, urn)})

    @property
    def native_value(self) -> int | None:
        """Return the number, unknown until the first search is done."""
        return None if self.coordinator.data is None else len(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the table."""
        return {"rows": [m.as_row() for m in (self.coordinator.data or [])[:MAX_ROWS]]}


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
            model=MODEL_TRACK,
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
