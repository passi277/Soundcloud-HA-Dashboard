"""The evaluation page in the sidebar, and the data it shows.

The files of the page hold no data. Everything it shows is sent over the
connection of a logged-in user and is never written to disk. Only administrators
get it, unless the page is shared in the settings. Even then only they can change
something.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import CONF_SHARE_PAGE, DOMAIN, LOGGER
from .counter_log import COUNTERS
from .genres import BY_KEY, GENRES, base_genre, is_genre_tag
from .outbox import CHECK_PERIOD, PLAYLIST, REPOST, effect
from .progress import describe
from .scene import DIFFERENT, EDIT, ORIGINAL, SET, edit_template, niches, song_key
from .tag_advice import advise, combo_table, plan_tags, style_choices, tag_table
from .todo import collect, open_questions

if TYPE_CHECKING:
    from .api import Track
    from .coordinator import TrackRadarConfigEntry
    from .hotspots import Hotspot
    from .removals import Addition, Removal

PANEL_PATH = "track-radar"
FILES = Path(__file__).parent / "frontend"
HISTORY = timedelta(days=400)
# The page shows the latest new entries by name, and numbers for all of them.
MAX_NEW = 500
MAX_RANKED = 50


async def async_setup_page(hass: HomeAssistant) -> None:
    """Serve the files and answer the requests of the page."""
    version = (await async_get_integration(hass, DOMAIN)).version
    # The version in the address makes browsers load new files after an update.
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/{DOMAIN}/{version}", str(FILES), True)]
    )
    websocket_api.async_register_command(hass, ws_page)
    websocket_api.async_register_command(hass, ws_progress)
    websocket_api.async_register_command(hass, ws_sent)
    websocket_api.async_register_command(hass, ws_unsent)
    websocket_api.async_register_command(hass, ws_done)
    websocket_api.async_register_command(hass, ws_plan)
    websocket_api.async_register_command(hass, ws_kind)
    websocket_api.async_register_command(hass, ws_genres)


async def async_show_panel(hass: HomeAssistant) -> None:
    """Add the page to the sidebar for those who may see it, once for all profiles."""
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components import frontend, panel_custom

    require_admin = not any(map(_is_shared, hass.config_entries.async_entries(DOMAIN)))
    if panel := hass.data.get(frontend.DATA_PANELS, {}).get(PANEL_PATH):
        if panel.require_admin is require_admin:
            return
        frontend.async_remove_panel(hass, PANEL_PATH)
    version = (await async_get_integration(hass, DOMAIN)).version
    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_PATH,
            webcomponent_name="track-radar-panel",
            sidebar_title="Track Radar",
            sidebar_icon="mdi:radar",
            module_url=f"/{DOMAIN}/{version}/panel.js",
            require_admin=require_admin,
        )
    except ValueError as err:
        # The sensors work without the page.
        LOGGER.warning("The page could not be added to the sidebar: %s", err)


@callback
def async_hide_panel(hass: HomeAssistant, leaving: str) -> None:
    """Remove the page when the last profile is unloaded."""
    if "frontend" not in hass.config.components or any(
        entry.entry_id != leaving for entry in _loaded(hass)
    ):
        return
    from homeassistant.components import frontend

    frontend.async_remove_panel(hass, PANEL_PATH, warn_if_unknown=False)


def _loaded(hass: HomeAssistant) -> list[TrackRadarConfigEntry]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def _is_shared(entry: ConfigEntry) -> bool:
    """Return whether everybody with an account may see the page."""
    return entry.options.get(CONF_SHARE_PAGE, False)


def _visible(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection
) -> list[TrackRadarConfigEntry]:
    """Return the profiles that a user may see."""
    entries = _loaded(hass)
    if connection.user.is_admin:
        return entries
    if not any(map(_is_shared, hass.config_entries.async_entries(DOMAIN))):
        raise Unauthorized
    return [entry for entry in entries if _is_shared(entry)]


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/page", vol.Optional("entry_id"): str}
)
@websocket_api.async_response
async def ws_page(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send everything the page shows."""
    entries = _visible(hass, connection)
    if (entry := _pick(entries, msg)) is None:
        connection.send_error(msg["id"], "not_loaded", "Track Radar is not loaded")
        return
    result = await async_page_data(hass, entry)
    result["profiles"] = [{"id": e.entry_id, "name": e.title} for e in entries]
    result["can_edit"] = connection.user.is_admin
    connection.send_result(msg["id"], result)


def _progress(entry: TrackRadarConfigEntry) -> dict[str, Any]:
    """Return what every search is doing."""
    data = entry.runtime_data
    searches = {
        "supporters": data.supporters,
        "played": data.played,
        "youtube": data.youtube,
    }
    if data.scene.enabled:
        searches |= {
            "scene": data.scene,
            "playlists": data.playlists,
            "submissions": data.submissions,
        }
    return {name: describe(search) for name, search in searches.items() if search}


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/progress", vol.Optional("entry_id"): str}
)
@callback
def ws_progress(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send how far the searches are, for a page that waits for them."""
    if (entry := _pick(_visible(hass, connection), msg)) is None:
        connection.send_error(msg["id"], "not_loaded", "Track Radar is not loaded")
        return
    connection.send_result(msg["id"], _progress(entry))


def _pick(
    entries: list[TrackRadarConfigEntry], msg: dict[str, Any]
) -> TrackRadarConfigEntry | None:
    wanted = msg.get("entry_id")
    return next((e for e in entries if wanted in (None, e.entry_id)), None)


def _wanted(hass: HomeAssistant, msg: dict[str, Any]) -> TrackRadarConfigEntry | None:
    return _pick(_loaded(hass), msg)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/plan",
        vol.Optional("title"): vol.All(str, vol.Length(max=300)),
        vol.Optional("kind"): vol.In((EDIT, ORIGINAL, SET)),
        vol.Optional("bpm"): vol.All(vol.Coerce(float), vol.Range(min=60, max=300)),
        vol.Optional("free"): bool,
        vol.Optional("styles"): vol.All(
            [vol.All(str, vol.Length(max=100))], vol.Length(max=30)
        ),
        vol.Optional("tags"): vol.All(str, vol.Length(max=1000)),
        vol.Optional("genres"): [vol.In(tuple(BY_KEY))],
        vol.Optional("entry_id"): str,
    }
)
@callback
def ws_plan(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Suggest the tags of a track before its upload. Nothing is stored."""
    entry = _pick(_visible(hass, connection), msg)
    if entry is None or not (report := entry.runtime_data.scene.data):
        connection.send_error(msg["id"], "not_loaded", "No scene data yet")
        return
    keys = ("title", "kind", "bpm", "free", "styles", "tags", "genres")
    connection.send_result(
        msg["id"], plan_tags(report, **{key: msg[key] for key in keys if key in msg})
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/kind",
        vol.Required("track"): str,
        vol.Required("kind"): vol.In((EDIT, ORIGINAL)),
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_kind(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remember what a track is and return the tags that follow from it."""
    entry = _wanted(hass, msg)
    tracks = entry.runtime_data.counters.data.tracks if entry else {}
    if entry is None or (track := tracks.get(msg["track"])) is None:
        connection.send_error(msg["id"], "not_found", "Unknown track")
        return
    data = entry.runtime_data
    await data.kinds.async_choose(track.urn, msg["kind"], tracks)
    # Updates the entities and the suggestions.
    data.counters.async_update_listeners()
    connection.send_result(
        msg["id"],
        _advice(data.scene.data, track, msg["kind"], data.kinds.genres.get(track.urn)),
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/genres",
        vol.Required("track"): str,
        vol.Required("genres"): [vol.In(tuple(BY_KEY))],
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_genres(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remember the genres of an upload and return the tags that follow."""
    entry = _wanted(hass, msg)
    data = entry.runtime_data if entry else None
    counters = data.counters.data if data else None
    urn = msg["track"]
    if counters is None or not (
        track := counters.tracks.get(urn) or counters.sets.get(urn)
    ):
        connection.send_error(msg["id"], "not_found", "Unknown upload")
        return
    await data.kinds.async_choose_genres(urn, msg["genres"], counters)
    # Updates the switches and the suggestions.
    data.counters.async_update_listeners()
    kind = SET if urn in counters.sets else data.kinds.chosen.get(urn)
    connection.send_result(
        msg["id"], _advice(data.scene.data, track, kind, data.kinds.genres[urn])
    )


def _uploads(entry: TrackRadarConfigEntry) -> dict[str, Track]:
    counters = entry.runtime_data.counters.data
    return {**counters.tracks, **counters.sets}


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/sent",
        vol.Required("track"): str,
        vol.Required("target"): vol.All(
            str, vol.Match(r"^soundcloud:(users|playlists):\d+$")
        ),
        vol.Required("day"): vol.All(str, vol.Datetime("%Y-%m-%d")),
        vol.Optional("paid", default=False): bool,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_sent(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Note that the user sent a track to somebody. This sends nothing."""
    entry = _wanted(hass, msg)
    if entry is None or msg["track"] not in _uploads(entry):
        connection.send_error(msg["id"], "not_found", "Unknown upload")
        return
    day, today = date.fromisoformat(msg["day"]), dt_util.now().date()
    if not timedelta(0) <= today - day <= CHECK_PERIOD:
        connection.send_error(msg["id"], "invalid_day", "Day out of range")
        return
    data = entry.runtime_data
    if not data.outbox.box.add(msg["track"], msg["target"], day, msg["paid"]):
        connection.send_error(msg["id"], "full", "Too many entries")
        return
    await data.outbox.async_save()
    connection.send_result(msg["id"])
    # The first look shows what is there already.
    entry.async_create_background_task(
        hass, data.outbox.async_request_refresh(), "track_radar outbox"
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/unsent",
        vol.Required("row"): str,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_unsent(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Forget an entry of the list."""
    if (entry := _wanted(hass, msg)) is None:
        connection.send_error(msg["id"], "not_loaded", "Track Radar is not loaded")
        return
    outbox = entry.runtime_data.outbox
    outbox.box.remove(msg["row"])
    await outbox.async_save()
    connection.send_result(msg["id"])


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/done",
        vol.Required("key"): vol.All(str, vol.Match(r"^[0-9a-f]{20}$")),
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_done(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remember that something on the list of things to do is done."""
    if (entry := _wanted(hass, msg)) is None:
        connection.send_error(msg["id"], "not_loaded", "Track Radar is not loaded")
        return
    outbox = entry.runtime_data.outbox
    outbox.box.done[msg["key"]] = dt_util.now().date().isoformat()
    await outbox.async_save()
    connection.send_result(msg["id"])


def _outbox(
    entry: TrackRadarConfigEntry, dates: list[str], uploads: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Describe what was sent, the latest first."""
    data = entry.runtime_data
    today = dt_util.now().date()
    names = {
        **{
            item.urn: {"name": item.name, "url": item.url}
            for item in data.submissions.data or ()
        },
        **{
            item.urn: {"name": item.title, "url": item.url}
            for item in (*(data.playlists.data or ()), *data.playlists.also_in)
        },
        **data.outbox.data,
    }
    plays = {item["id"]: item["series"]["plays"] for item in uploads}
    rows = []
    for row in sorted(data.outbox.box.sent, key=lambda row: row["day"], reverse=True):
        state = data.outbox.box.state(row, today)
        others = [v for urn, v in plays.items() if urn != row["track"]]
        rows.append(
            {
                "id": row["id"],
                "track": row["track"],
                "target": row["target"],
                "day": row["day"],
                "paid": row["paid"],
                "state": state,
                "found": row["found"],
                "name": names.get(row["target"], {}).get("name"),
                "url": names.get(row["target"], {}).get("url"),
                "where": names.get(row["where"]),
                "effect": effect(dates, plays[row["track"]], others, row["found"])
                if state in (PLAYLIST, REPOST) and row["track"] in plays
                else None,
            }
        )
    return rows


async def _async_history(
    hass: HomeAssistant,
    current: dict[str, int | None],
    logged: dict[str, dict[date, int]],
) -> tuple[list[str], dict[str, list[int | None]]]:
    """Return one value per day for every counter, ending with today.

    Counters with an entity come from the statistics, the others from our log.
    """
    registry = er.async_get(hass)
    entities = {
        entity_id: unique_id
        for unique_id in current
        if (entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id))
    }
    now = dt_util.now()
    rows: dict[str, list[Any]] = {}
    if "recorder" in hass.config.components and entities:
        from homeassistant.components.recorder import (
            get_instance,
            statistics,
        )

        rows = await get_instance(hass).async_add_executor_job(
            statistics.statistics_during_period,
            hass,
            dt_util.start_of_local_day(now - HISTORY),
            None,
            set(entities),
            "day",
            None,
            {"state"},
        )
    known: dict[str, dict[date, int]] = logged | {
        entities[entity_id]: {
            dt_util.as_local(
                datetime.fromtimestamp(item["start"], dt_util.UTC)
            ).date(): round(item["state"])
            for item in items
            if item.get("state") is not None
        }
        for entity_id, items in rows.items()
    }
    today = now.date()
    start = min((d for days in known.values() for d in days), default=today)
    dates = [start + timedelta(days=n) for n in range((today - start).days + 1)]
    series: dict[str, list[int | None]] = {}
    for unique_id, value in current.items():
        days = known.get(unique_id, {})
        values: list[int | None] = []
        for day in dates:
            # Days without a value, for example while Home Assistant was off.
            values.append(days.get(day, values[-1] if values else None))
        if value is not None:
            values[-1] = value
        series[unique_id] = values
    return [day.isoformat() for day in dates], series


def _scene(report: dict[str, Any] | None, tracks: list[Any]) -> dict[str, Any]:
    if not report:
        return {"tags": None, "scene": None}
    niche = {row["key"] for row in niches(report)}
    mine = {song_key(song) for track in tracks if (song := edit_template(track.title))}
    trends = report["trends"] or {}
    peers = report["peers"]

    def contrast(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "feature": row["feature"],
            "top": row["top"]["value"],
            "rest": row["rest"]["value"],
            "clear": row["status"] == DIFFERENT,
        }

    return {
        "scene": {
            "tracks": report["sample"]["used"],
            "artists": report["sample"]["artists"],
            "coverage": report.get("coverage"),
            "share": report.get("share"),
            "scanned_at": report.get("scanned_at"),
            "sets": {key: report["sets"][key] for key in ("tracks", "artists")},
        },
        # The genres have their own buttons.
        "styles": [tag for tag in style_choices(report) if not is_genre_tag(tag)],
        "tags": [
            row | {"niche": source["key"] in niche}
            for row, source in zip(
                tag_table(report, tracks), report["tags"], strict=True
            )
        ],
        "combos": combo_table(report, tracks),
        "trends": trends.get("tags", []),
        "recent_days": trends.get("recent_days"),
        "months": [
            row | {"bpm": row["bpm"]["value"]} for row in trends.get("months", [])
        ],
        "templates": [
            row | {"mine": song_key(row["song"]) in mine}
            for row in trends.get("templates", [])
        ],
        "originals": trends.get("originals", []),
        "peers": {
            "artists": peers["artists"],
            "top_artists": peers["top_artists"],
            "features": [contrast(row) for row in peers["features"]],
            "tags": [contrast(row) for row in peers["tags"]],
            "weekdays": peers["weekdays"],
        }
        if peers
        else None,
    }


def _upload(
    track: Track,
    series: dict[str, list[int | None]],
    hotspots: dict[str, list[Hotspot]],
) -> dict[str, Any]:
    """Describe what tracks and sets have in common."""
    return {
        "id": track.urn,
        "title": track.title,
        "url": track.permalink_url,
        "seconds": (track.duration_ms or 0) // 1000,
        "series": {key: series[f"{track.urn}_{key}"] for key in COUNTERS},
        "tags": list(track.tags),
        "hotspots": [
            {"at": spot.start_ms // 1000, "people": spot.people}
            for spot in hotspots.get(track.urn, ())
        ],
    }


def _advice(
    report: dict[str, Any] | None,
    track: Track,
    kind: str | None,
    genres: list[str] | None,
) -> dict[str, Any]:
    """Describe the best tags of an upload and what is wrong with the present ones."""
    (advice,) = advise(
        report,
        [track],
        {track.urn: kind} if kind else None,
        None if genres is None else {track.urn: genres},
    )
    mistakes = advice["mistakes"]
    known = report and (report["sets"]["tags"] if kind == SET else report["tags"])
    return {
        "kind": advice["kind"],
        "style": advice["style"],
        "genres": advice["genres"],
        "bad": [tag for m in mistakes for tag in m["found"]]
        + [row["tag"] for row in advice["review"]],
        "add": [
            row["tag"] for row in advice["tags"] if not row["reason"].startswith("keep")
        ],
        "tip": [row["tag"] for row in advice["tags"]] if known else None,
        "mistake": mistakes[0] if mistakes else None,
    }


def _movement(entry: TrackRadarConfigEntry) -> dict[str, Any]:
    """Describe who came and who left."""
    supporters = entry.runtime_data.supporters
    sets = entry.runtime_data.counters.data.sets
    everyone = supporters.everyone()
    added, removed = supporters.presence.additions(), supporters.presence.removals()

    def describe(item: Addition | Removal) -> dict[str, Any]:
        person = everyone.get(item.user_urn)
        account = person.account if person else None
        return {
            "kind": item.kind,
            "track": item.track_urn,
            "at": item.at,
            "position": None if item.position_ms is None else item.position_ms // 1000,
            "name": account.username if account else None,
            "url": account.permalink_url if account else None,
            "followers": account.followers if account else None,
            "gone": bool(person and person.gone),
        }

    def local(value: str) -> str:
        return dt_util.as_local(datetime.fromisoformat(value)).date().isoformat()

    # What came and left again is one row with both days. The page leaves it out
    # when both are in the period it shows.
    moves = Counter((r.kind, local(r.at), r.track_urn in sets, None) for r in added)
    left = Counter(
        (r.kind, local(r.at), r.track_urn in sets, local(r.came) if r.came else None)
        for r in removed
        if r.confirmed
    )
    return {
        "added": [describe(item) for item in added[:MAX_NEW]],
        "removed": [
            describe(r) | {"confirmed": r.confirmed, "came": r.came} for r in removed
        ],
        "removed_since": supporters.presence.since,
        "moves": [
            {
                "kind": key[0],
                "day": key[1],
                "set": key[2],
                "came": key[3],
                "added": moves[key],
                "removed": left[key],
            }
            for key in sorted(moves.keys() | left.keys(), key=str)
        ],
    }


async def async_page_data(
    hass: HomeAssistant, entry: TrackRadarConfigEntry
) -> dict[str, Any]:
    """Collect everything the page shows. Never store or log the result."""
    data = entry.runtime_data
    counters, supporters = data.counters.data, data.supporters.data
    tracks = list(counters.tracks.values())
    profile = counters.profile

    current = {f"{profile.urn}_followers": profile.followers}
    sets = list(counters.sets.values())
    logged: dict[str, dict[date, int]] = {}
    for track in sets:
        for key in COUNTERS:
            logged[f"{track.urn}_{key}"] = data.counters.sets_log.series(track.urn, key)
    for track in (*tracks, *sets):
        for key in COUNTERS:
            current[f"{track.urn}_{key}"] = getattr(track, key)
    dates, series = await _async_history(hass, current, logged)

    report = data.scene.data
    chosen, genres = data.kinds.chosen, data.kinds.genres
    rows = [
        _upload(track, series, supporters.hotspots if supporters else {})
        | _advice(report, track, chosen.get(track.urn), genres.get(track.urn))
        for track in tracks
    ]

    now = dt_util.utcnow()
    history = data.counters.history
    ready = history.baseline_ready(tracks)
    updated = data.counters.updated_at or now
    result: dict[str, Any] = {
        "entry_id": entry.entry_id,
        "artist": entry.title,
        "updated": updated.isoformat(),
        "limit": data.supporters.threshold,
        "dates": dates,
        "followers_series": series[f"{profile.urn}_followers"],
        "tracks": rows,
        "sets": [
            _upload(track, series, supporters.set_hotspots if supporters else {})
            | _advice(report, track, SET, genres.get(track.urn))
            for track in sets
        ],
        "people": None,
        "sets_loaded": bool(supporters and supporters.sets_loaded),
        "sets_partial": bool(supporters and supporters.sets_partial),
        "sets_expected": data.supporters.sets_expected().isoformat(),
        "releases": data.counters.releases.report(counters.tracks)
        + data.counters.releases.report(counters.sets),
        **_movement(entry),
        "followers_read": None,
        "places": None,
        "scene_enabled": data.scene.enabled,
        "ready_from": ready.isoformat() if ready else None,
        "changes": [
            {
                **{key: row[key] for key in row if key not in ("url", "changed_at")},
                "track": row["urn"],
                "at": dt_util.as_local(
                    datetime.fromisoformat(row["changed_at"])
                ).isoformat(),
            }
            for row in history.report(tracks, now)
        ],
        "playlists": None
        if data.playlists.data is None
        else [
            match.as_row()
            | {
                "urn": match.urn,
                "own": match.own,
                "complete": match.complete,
                "suits": match.suits,
            }
            for match in (*data.playlists.data, *data.playlists.also_in)
        ],
        "progress": _progress(entry),
        "played": data.played.data,
        "played_checked": {
            "sets": len(data.played.log.checked),
            "waiting": len(data.played.log.waiting),
            "people": len(data.played.log.people),
        },
        "youtube": data.youtube.as_page() if data.youtube else None,
        "submissions": None
        if data.submissions.data is None
        else [
            account.as_row() | {"urn": account.urn} for account in data.submissions.data
        ],
        **_scene(report, tracks),
        "genre_names": {genre.key: genre.name for genre in GENRES},
        "base_genre": base_genre(data.scene.settings.terms),
        # The same evaluation again for every other genre.
        "genres": {
            key: _scene(part, tracks) if part["tags"] else None
            for key, part in (report or {}).get("genres", {}).items()
        },
    }
    if supporters:
        result |= {
            "people": data.supporters.audience(MAX_RANKED),
            "places": {"tracks": supporters.places, **supporters.places_with_sets},
        }
        if supporters.known_followers is not None:
            result["followers_read"] = supporters.followers_read
    result["outbox"] = _outbox(entry, dates, [*result["tracks"], *result["sets"]])
    result["todo"] = collect(
        result,
        open_questions(data.supporters.comments, profile.urn, now),
        data.outbox.box.done,
    )
    return result
