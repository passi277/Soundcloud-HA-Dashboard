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
    }
