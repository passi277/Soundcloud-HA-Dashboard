"""Actions that return details, and one that starts a scan of the scene."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service

from .const import DOMAIN
from .coordinator import TrackRadarConfigEntry
from .scene import niches
from .tag_advice import advise, combo_table, tag_table

SERVICE_GET_SUPPORTERS = "get_supporters"
SERVICE_GET_SCENE_REPORT = "get_scene_report"
SERVICE_SCAN_SCENE = "scan_scene"
# Tables that are returned in another form, or only serve the suggestions.
HIDDEN = ("tags", "settings", "combos", "kinds", "sets", "genres", "genre_version")
ATTR_TRACK = "track"
ATTR_MIN_FOLLOWERS = "min_followers"
ATTR_LIMIT = "limit"

SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Optional(ATTR_TRACK): cv.string,
        probatio.Optional(ATTR_MIN_FOLLOWERS, default=0): cv.positive_int,
        probatio.Optional(ATTR_LIMIT, default=50): probatio.All(
            cv.positive_int, probatio.Range(min=1, max=500)
        ),
    }
)

ENTRY_SCHEMA = probatio.Schema({probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string})


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SUPPORTERS,
        _async_get_supporters,
        schema=SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SCENE_REPORT,
        _async_get_scene_report,
        schema=ENTRY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SCAN_SCENE, _async_scan_scene, schema=ENTRY_SCHEMA
    )


async def _async_get_scene_report(call: ServiceCall) -> ServiceResponse:
    """Return the last report and the advice for the user's own tracks."""
    entry: TrackRadarConfigEntry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    if (report := entry.runtime_data.scene.data) is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_scene_report_yet"
        )
    tracks = list(entry.runtime_data.counters.data.tracks.values())
    kinds = entry.runtime_data.kinds
    return {
        "note": "These are correlations, not causes.",
        **{k: v for k, v in report.items() if k not in HIDDEN},
        "tags": tag_table(report, tracks),
        "niches": tag_table({"tags": niches(report)}, tracks),
        "combos": combo_table(report, tracks),
        "suggestions": advise(report, tracks, kinds.chosen, kinds.genres),
    }


async def _async_scan_scene(call: ServiceCall) -> None:
    """Start a scan. It takes minutes, so do not wait for it."""
    entry: TrackRadarConfigEntry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    scene = entry.runtime_data.scene
    if not scene.enabled or scene.scanning:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="scan_running" if scene.enabled else "scene_disabled",
        )
    entry.async_create_background_task(
        call.hass, scene.async_scan_again(), "track_radar scene"
    )


async def _async_get_supporters(call: ServiceCall) -> ServiceResponse:
    """Return accounts, largest first, optionally for one track."""
    entry: TrackRadarConfigEntry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    coordinator = entry.runtime_data.supporters
    if coordinator.data is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_supporters_yet"
        )
    tracks = entry.runtime_data.counters.data.tracks
    wanted: set[str] | None = None
    if title := call.data.get(ATTR_TRACK, "").strip().casefold():
        wanted = {t.urn for t in tracks.values() if title in t.title.casefold()}
        if not wanted:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="track_not_found"
            )

    minimum = call.data[ATTR_MIN_FOLLOWERS]
    found = sorted(
        (
            s
            for s in coordinator.data.all.values()
            if (wanted is None or s.tracks & wanted) and (s.followers or 0) >= minimum
        ),
        key=lambda s: s.sort_key,
    )
    result: dict[str, Any] = {
        "total": len(found),
        "incomplete_lists": coordinator.data.incomplete,
        "supporters": [
            coordinator.as_row(s) for s in found[: int(call.data[ATTR_LIMIT])]
        ],
    }
    return result
