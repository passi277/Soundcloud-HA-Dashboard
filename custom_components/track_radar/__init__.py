"""Track Radar: statistics for your own tracks."""

from datetime import datetime
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import LikesBudget, RadarClient, TokenManager
from .api.youtube import YouTubeClient
from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_YOUTUBE_CHANNELS,
    CONF_YOUTUBE_KEY,
    DOMAIN,
    STORAGE_VERSION,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry, TrackRadarData
from .kinds import TrackKinds
from .page import async_hide_panel, async_setup_page, async_show_panel
from .played_coordinator import PlayedCoordinator
from .playlist_coordinator import PlaylistsCoordinator
from .restarts import StartGuard
from .scene_coordinator import SceneCoordinator
from .services import async_setup_services
from .submission_coordinator import SubmissionsCoordinator
from .supporter_coordinator import SupportersCoordinator
from .weekly import WeekLog
from .youtube_coordinator import YouTubeCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
STORES = (
    "token",
    "supporters",
    "scene",
    "history",
    "sets",
    "releases",
    "kinds",
    "counters",
    "starts",
    "week",
    "played",
    "youtube",
)
PLATFORMS = [Platform.EVENT, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions and the files of the page."""
    async_setup_services(hass)
    await async_setup_page(hass)
    return True


def _store(hass: HomeAssistant, entry_id: str, name: str) -> Store[dict]:
    return Store(
        hass,
        STORAGE_VERSION,
        f"{DOMAIN}.{entry_id}.{name}",
        private=True,
        atomic_writes=True,
    )


async def async_setup_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> bool:
    """Set up Track Radar from a config entry."""
    store = _store(hass, entry.entry_id, "token")
    supporter_store = _store(hass, entry.entry_id, "supporters")
    stored = await supporter_store.async_load() or {}
    tokens = TokenManager(
        async_get_clientsession(hass),
        entry.data[CONF_CLIENT_ID],
        entry.data[CONF_CLIENT_SECRET],
        state=await store.async_load(),
        save=store.async_save,
    )
    client = RadarClient(
        async_get_clientsession(hass),
        tokens,
        likes_budget=LikesBudget(stored.get("likes_requests", ())),
    )
    history_store = _store(hass, entry.entry_id, "history")
    sets_store = _store(hass, entry.entry_id, "sets")
    releases_store = _store(hass, entry.entry_id, "releases")
    counters_store = _store(hass, entry.entry_id, "counters")
    counters = CountersCoordinator(
        hass,
        entry,
        client,
        history_store,
        await history_store.async_load(),
        sets_store,
        await sets_store.async_load(),
        releases_store,
        await releases_store.async_load(),
        counters_store,
        await counters_store.async_load(),
    )
    await counters.async_config_entry_first_refresh()
    supporters = SupportersCoordinator(
        hass, entry, client, counters, supporter_store, stored
    )
    scene_store = _store(hass, entry.entry_id, "scene")
    scene = SceneCoordinator(
        hass, entry, client, counters, scene_store, await scene_store.async_load()
    )
    played_store = _store(hass, entry.entry_id, "played")
    played = PlayedCoordinator(
        hass,
        entry,
        client,
        counters,
        supporters,
        scene.settings,
        played_store,
        await played_store.async_load(),
    )
    scene.inspect = played.async_inspect
    youtube_store = _store(hass, entry.entry_id, "youtube")
    youtube = None
    if key := entry.data.get(CONF_YOUTUBE_KEY):
        found = await youtube_store.async_load() or {}
        youtube = YouTubeCoordinator(
            hass,
            entry,
            YouTubeClient(
                async_get_clientsession(hass),
                key,
                searches=found.get("searches", ()),
                requests=found.get("requests", ()),
            ),
            counters,
            played,
            scene.settings,
            youtube_store,
            found,
        )
    else:
        await youtube_store.async_remove()
    playlists = PlaylistsCoordinator(
        hass, entry, client, counters, scene.settings, scene.genre_settings
    )
    submissions = SubmissionsCoordinator(hass, entry, client, counters, playlists)
    kinds_store = _store(hass, entry.entry_id, "kinds")
    kinds = TrackKinds(kinds_store, await kinds_store.async_load())
    week_store = _store(hass, entry.entry_id, "week")
    week = WeekLog(await week_store.async_load())
    entry.runtime_data = TrackRadarData(
        client,
        counters,
        supporters,
        scene,
        playlists,
        submissions,
        played,
        youtube,
        kinds,
        week,
        week_store,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_show_panel(hass)
    entry.async_on_unload(supporters.async_close)
    starts_store = _store(hass, entry.entry_id, "starts")
    guard = StartGuard(
        starts_store,
        await starts_store.async_load(),
        # Another channel is no reason to read everything at SoundCloud again.
        {k: v for k, v in entry.options.items() if k != CONF_YOUTUBE_CHANNELS},
    )

    @callback
    def load(name: str, *coordinators: DataUpdateCoordinator[Any]) -> None:
        """Read what is not stored, but not again after every restart.

        This takes a while and must not delay or break the counters.
        """

        async def run() -> None:
            await guard.async_note(name)
            for coordinator in coordinators:
                await coordinator.async_refresh()

        @callback
        def start(_now: datetime | None = None) -> None:
            entry.async_create_background_task(hass, run(), f"track_radar {name}")

        if wait := guard.wait(name):
            entry.async_on_unload(async_call_later(hass, wait, start))
        else:
            start()

    # They have no entity, and without a listener they would not run again.
    entry.async_on_unload(played.async_add_listener(lambda: None))
    entry.async_on_unload(scene.async_add_listener(played.async_scene_read))
    # The sets of the supporters are looked at first.
    load("supporters", supporters, played)
    if youtube:
        entry.async_on_unload(youtube.async_add_listener(lambda: None))
        # It knows itself what is due, and new channels should not wait.
        entry.async_create_background_task(
            hass, youtube.async_refresh(), "track_radar youtube"
        )
    if scene.enabled:
        if scene.due:
            load("scene", scene)
        # It has no entity, and without a listener it would not run again.
        entry.async_on_unload(submissions.async_add_listener(lambda: None))
        # The owners of the playlists are looked at first.
        load("playlists", playlists, submissions)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> bool:
    """Unload a config entry."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    async_hide_panel(hass, entry.entry_id)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> None:
    """Delete everything that was stored for the entry."""
    for name in STORES:
        await _store(hass, entry.entry_id, name).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TrackRadarConfigEntry, device: DeviceEntry
) -> bool:
    """Allow removing devices of tracks that are no longer listed."""
    data = entry.runtime_data.counters.data
    current = {data.profile.urn, *data.tracks, *data.sets}
    return not any(
        domain == DOMAIN and identifier in current
        for domain, identifier in device.identifiers
    )
