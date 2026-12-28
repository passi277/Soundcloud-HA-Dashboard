"""Diagnostics without credentials, names, titles or IDs."""

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import TrackRadarConfigEntry

COUNTERS = ("plays", "likes", "reposts", "comments", "downloads", "bpm")


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TrackRadarConfigEntry
) -> dict[str, Any]:
    """Return numbers only. An allow list cannot forget to redact a field."""
    coordinator = entry.runtime_data.counters
    data = coordinator.data
    interval = coordinator.update_interval
    supporters = entry.runtime_data.supporters
    found = supporters.data
    scene = entry.runtime_data.scene
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval_hours": interval.total_seconds() / 3600 if interval else None,
        "track_list_complete": data.complete,
        "tracks": len(data.tracks),
        "excluded_uploads": data.excluded,
        "followers_known": data.profile.followers is not None,
        "tracks_with_unknown": {
            name: sum(getattr(t, name) is None for t in data.tracks.values())
            for name in COUNTERS
        },
        "supporters": {
            "last_update_success": supporters.last_update_success,
            "likes_requests_24h": len(entry.runtime_data.client.likes_budget.used),
            **(
                {}
                if found is None
                else {
                    "accounts": len(found.all),
                    "without_followers": sum(
                        s.followers is None for s in found.all.values()
                    ),
                    "known": len(found.known),
                    "superfans": len(found.superfans),
                    "hotspots": sum(len(h) for h in found.hotspots.values()),
                    "incomplete_lists": found.incomplete,
                }
            ),
        },
        "scene": {
            "last_update_success": scene.last_update_success,
            **(
                {}
                if scene.data is None
                else {
                    "coverage": scene.data["coverage"],
                    "sample": scene.data["sample"],
                    "tags": len(scene.data["tags"]),
                }
            ),
        },
    }
