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
    playlists = entry.runtime_data.playlists
    youtube = entry.runtime_data.youtube
    played = entry.runtime_data.played
    submissions = entry.runtime_data.submissions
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
        "playlists": {
            "last_update_success": playlists.last_update_success,
            "found": None if playlists.data is None else len(playlists.data),
        },
        "submissions": {
            "last_update_success": submissions.last_update_success,
            "found": None if submissions.data is None else len(submissions.data),
        },
        "outbox": {
            "last_update_success": entry.runtime_data.outbox.last_update_success,
            "sent": len(entry.runtime_data.outbox.box.sent),
            "found": sum(
                row["found"] is not None and not row["before"]
                for row in entry.runtime_data.outbox.box.sent
            ),
        },
        "played": {
            "last_update_success": played.last_update_success,
            "found": None if played.data is None else len(played.data),
            "sure": sum(row["sure"] for row in played.data or ()),
            "sets_checked": len(played.log.checked),
            "sets_waiting": len(played.log.waiting),
            "accounts_checked": len(played.log.people),
            "last_run": played.log.last_run,
        },
        "youtube": None
        if youtube is None
        else {
            "last_update_success": youtube.last_update_success,
            "problem": youtube.problem,
            "found": None if youtube.data is None else len(youtube.data),
            "channels_chosen": len(youtube.log.chosen),
            "channels_missing": len(youtube.missing),
            "channels_found": len(youtube.log.channels),
            "videos": len(youtube.log.videos),
            "comments_last_run": youtube.log.comments,
            "channels_without_comments": len(youtube.log.closed),
            "questions_followed": len(youtube.log.threads),
            **youtube.used,
            "last_run": youtube.log.last_run,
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
                    "removals": len(supporters.presence.removals()),
                    "additions": len(supporters.presence.additions()),
                    "sets_loaded": found.sets_loaded,
                    "sets_partial": found.sets_partial,
                    "superfans": len(found.superfans),
                    "hotspots": sum(len(h) for h in found.hotspots.values()),
                    "incomplete_lists": found.incomplete,
                    "followers_read": found.followers_read,
                    "known_followers": len(found.known_followers or ()),
                    "places": {
                        key: found.places[key]
                        for key in ("people", "with_city", "with_country")
                    },
                    "cities": len(found.places["cities"]),
                    "countries": len(found.places["countries"]),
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
                    "set_tags": len(scene.data["sets"]["tags"]),
                    "sets_used": scene.data["sets"]["tracks"],
                    "kinds": {k: v["tracks"] for k, v in scene.data["kinds"].items()},
                    "genres": {
                        key: {
                            "coverage": part["coverage"],
                            "share": part["share"],
                            "sample": part["sample"],
                            "tags": len(part["tags"]),
                            "sets_used": part["sets"]["tracks"],
                            "set_tags": len(part["sets"]["tags"]),
                        }
                        for key, part in scene.data.get("genres", {}).items()
                    },
                    "combos": len(scene.data["combos"]),
                    "trends": len((scene.data["trends"] or {}).get("tags", ())),
                    "templates": len((scene.data["trends"] or {}).get("templates", ())),
                }
            ),
        },
    }
