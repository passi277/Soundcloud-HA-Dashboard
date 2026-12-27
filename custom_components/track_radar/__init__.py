"""Track Radar: statistics for your own tracks."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.storage import Store

from .api import RadarClient, TokenManager
from .const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, DOMAIN, STORAGE_VERSION
from .coordinator import CountersCoordinator, TrackRadarConfigEntry, TrackRadarData

PLATFORMS = [Platform.SENSOR]


def _token_store(hass: HomeAssistant, entry_id: str) -> Store[dict]:
    return Store(
        hass,
        STORAGE_VERSION,
        f"{DOMAIN}.{entry_id}.token",
        private=True,
        atomic_writes=True,
    )


async def async_setup_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> bool:
    """Set up Track Radar from a config entry."""
    store = _token_store(hass, entry.entry_id)
    tokens = TokenManager(
        async_get_clientsession(hass),
        entry.data[CONF_CLIENT_ID],
        entry.data[CONF_CLIENT_SECRET],
        state=await store.async_load(),
        save=store.async_save,
    )
    client = RadarClient(async_get_clientsession(hass), tokens)
    counters = CountersCoordinator(hass, entry, client)
    await counters.async_config_entry_first_refresh()
    entry.runtime_data = TrackRadarData(client, counters)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: TrackRadarConfigEntry) -> None:
    """Delete everything that was stored for the entry."""
    await _token_store(hass, entry.entry_id).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TrackRadarConfigEntry, device: DeviceEntry
) -> bool:
    """Allow removing devices of tracks that are no longer listed."""
    data = entry.runtime_data.counters.data
    current = {data.profile.urn, *data.tracks}
    return not any(
        domain == DOMAIN and identifier in current
        for domain, identifier in device.identifiers
    )
