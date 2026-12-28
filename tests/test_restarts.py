"""Restarts must not cause requests for what is stored, nor too many others."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, page, track
from .test_init import TRACKS, device, state
from .test_scene import scene, searches, serve, setup

PROFILE = f"/users/{USER}"
LIKERS = "/tracks/soundcloud:tracks:1/favoriters"


async def restart(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_counters_come_from_the_store(hass, session, entry, freezer):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1, playback_count=1100), track(2))
    freezer.tick(timedelta(hours=4))
    await restart(hass, entry)
    assert (session.count(PROFILE), session.count(TRACKS)) == (1, 1)
    assert state(hass, "soundcloud:tracks:1_plays").state == "1000"
    assert state(hass, f"{USER}_followers").state == "100"
    assert device(hass, entry, 3).model == "DJ set"

    # The restart does not postpone the next update.
    freezer.tick(timedelta(hours=2, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(TRACKS) == 2
    assert state(hass, "soundcloud:tracks:1_plays").state == "1100"
    assert entry.runtime_data.counters.update_interval == timedelta(hours=6)


async def test_old_or_unusable_counters_are_read_again(
    hass, hass_storage, session, entry, freezer
):
    await setup(hass, entry)
    freezer.tick(timedelta(hours=7))
    await restart(hass, entry)
    assert session.count(TRACKS) == 2

    key = f"{DOMAIN}.{entry.entry_id}.counters"
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[key]["data"]["tracks"][0]["unknown"] = 1
    await restart(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert session.count(TRACKS) == 3


async def test_an_outage_at_the_start_does_not_matter(hass, session, entry):
    await setup(hass, entry)
    session.routes[TRACKS] = session.routes[PROFILE] = FakeResponse(429)
    await restart(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "soundcloud:tracks:1_plays").state == "1000"


async def test_many_restarts_read_the_lists_once_an_hour(hass, session, entry, freezer):
    serve(session, scene(dt_util.utcnow()))
    session.routes["/playlists"] = page()
    await setup(hass, entry)
    assert (session.count(LIKERS), session.count("/playlists")) == (1, 10)
    total = len(session.gets)
    for _ in range(5):
        freezer.tick(timedelta(minutes=5))
        await restart(hass, entry)
    assert len(session.gets) == total
    assert entry.runtime_data.scene.data

    freezer.tick(timedelta(minutes=36))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (session.count(LIKERS), session.count("/playlists")) == (2, 20)
    assert entry.runtime_data.supporters.data is not None


async def test_interrupted_scan_does_not_start_at_once(
    hass, hass_storage, session, entry, freezer
):
    await setup(hass, entry)
    before = searches(session)
    await hass.config_entries.async_unload(entry.entry_id)
    del hass_storage[f"{DOMAIN}.{entry.entry_id}.scene"]
    await restart(hass, entry)
    assert searches(session) == before
    freezer.tick(timedelta(hours=1, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == 2 * before


async def test_changed_settings_need_no_waiting(hass, session, entry):
    await setup(hass, entry)
    hass.config_entries.async_update_entry(entry, options={"known_followers": 10})
    await restart(hass, entry)
    assert session.count(LIKERS) == 2
    assert session.count(TRACKS) == 1
