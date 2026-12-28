"""Track Radar: statistics for your own tracks."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import LikesBudget, RadarClient, TokenManager
from .const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, DOMAIN, STORAGE_VERSION
from .coordinator import CountersCoordinator, TrackRadarConfigEntry, TrackRadarData
from .kinds import TrackKinds
from .page import async_hide_panel, async_setup_page, async_show_panel
from .playlist_coordinator import PlaylistsCoordinator
from .scene_coordinator import SceneCoordinator
from .services import async_setup_services
from .supporter_coordinator import SupportersCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
STORES = ("token", "supporters", "scene", "history", "sets", "releases", "kinds")
PLATFORMS = [Platform.EVENT, Platform.SENSOR, Platform.SWITCH]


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
    )
    await counters.async_config_entry_first_refresh()
    supporters = SupportersCoordinator(
        hass, entry, client, counters, supporter_store, stored
    )
    scene_store = _store(hass, entry.entry_id, "scene")
    scene = SceneCoordinator(
        hass, entry, client, counters, scene_store, await scene_store.async_load()
    )
    playlists = PlaylistsCoordinator(
        hass, entry, client, counters, scene.settings, scene.genre_settings
    )
    kinds_store = _store(hass, entry.entry_id, "kinds")
    kinds = TrackKinds(kinds_store, await kinds_store.async_load())
    entry.runtime_data = TrackRadarData(
        client, counters, supporters, scene, playlists, kinds
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_show_panel(hass)
    entry.async_on_unload(supporters.async_close)
    # Reading all lists takes a while and must not delay or break the counters.
    entry.async_create_background_task(
        hass, supporters.async_refresh(), "track_radar supporters"
    )
    if scene.enabled and scene.data is None:
        entry.async_create_background_task(
            hass, scene.async_refresh(), "track_radar scene"
        )
    if scene.enabled:
        entry.async_create_background_task(
            hass, playlists.async_refresh(), "track_radar playlists"
        )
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
