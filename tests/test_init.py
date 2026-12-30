from datetime import timedelta
import json
from pathlib import Path

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fakes import CLIENT_SECRET, USER, FakeResponse, page, track, user

TRACKS = f"/users/{USER}/tracks"


async def setup(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def refresh(hass, entry):
    await entry.runtime_data.counters.async_refresh()
    await hass.async_block_till_done()


def state(hass, unique_id):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    return hass.states.get(entity_id) if entity_id else None


def device(hass, entry, number):
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, f"soundcloud:tracks:{number}"), entry.entry_id
    )


async def test_sensors(hass, session, entry):
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    followers = state(hass, f"{USER}_followers")
    assert followers.state == "100"
    assert followers.attributes["state_class"] == "total"
    assert state(hass, f"{USER}_total_plays").state == "1500"
    tracks = state(hass, f"{USER}_tracks")
    assert tracks.state == "2"
    assert tracks.attributes["excluded_uploads"] == 1

    plays = state(hass, "soundcloud:tracks:1_plays")
    assert plays.state == "1000"
    assert plays.attributes["state_class"] == "total"
    rate = state(hass, "soundcloud:tracks:2_like_rate")
    assert float(rate.state) == 2
    assert rate.attributes["state_class"] == "measurement"

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entries) == 5 + 7 + 7 + 2 * 6 + 3 * 8 + 3
    assert sum(e.disabled_by is None for e in entries) == 5 + 7 + 7 + 2 * 2 + 3 * 8 + 3
    # A set has nothing but its genres.
    assert device(hass, entry, 3).model == "DJ set"
    assert not [e for e in entries if e.domain == "sensor" and ":3_" in e.unique_id]
    assert device(hass, entry, 1).via_device_id


async def test_hidden_counters_are_unknown(hass, session, entry):
    session.routes[TRACKS] = page(track(1), track(2, reveal_stats=False))
    await setup(hass, entry)
    assert state(hass, "soundcloud:tracks:2_plays").state == "unknown"
    assert state(hass, "soundcloud:tracks:2_like_rate").state == "unknown"
    assert state(hass, f"{USER}_total_plays").state == "unknown"


async def test_new_upload_and_rename(hass, session, entry):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1, "New Name"), track(2), track(4))
    await refresh(hass, entry)
    assert state(hass, "soundcloud:tracks:4_plays").state == "1000"
    assert device(hass, entry, 1).name == "New Name"
    assert state(hass, "soundcloud:tracks:1_plays").state == "1000"


async def test_deleted_track_is_removed_after_check(hass, session, entry):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1))

    await refresh(hass, entry)
    assert device(hass, entry, 2)
    assert state(hass, "soundcloud:tracks:2_plays").state == "unavailable"
    assert session.count("/tracks/soundcloud:tracks:2") == 0

    # Still reachable on its own: keep it.
    session.routes["/tracks/soundcloud:tracks:2"] = FakeResponse(body=track(2))
    await refresh(hass, entry)
    assert device(hass, entry, 2)

    del session.routes["/tracks/soundcloud:tracks:2"]
    await refresh(hass, entry)
    assert device(hass, entry, 2) is None
    assert state(hass, "soundcloud:tracks:2_plays") is None

    # A track that comes back gets its sensors again.
    session.routes[TRACKS] = page(track(1), track(2))
    await refresh(hass, entry)
    assert state(hass, "soundcloud:tracks:2_plays").state == "1000"


async def test_incomplete_list_removes_nothing(hass, session, entry):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1), next_href="https://evil.example/")
    for _ in range(4):
        await refresh(hass, entry)
    assert device(hass, entry, 2)
    assert state(hass, f"{USER}_total_plays").state == "unknown"


async def test_track_renamed_to_set_loses_its_sensors(hass, session, entry):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1), track(2, "Example Set"))
    await refresh(hass, entry)
    await hass.async_block_till_done()
    assert device(hass, entry, 2).model == "DJ set"
    assert device(hass, entry, 2).name == "Example Set"
    assert state(hass, "soundcloud:tracks:2_plays") is None
    registry = er.async_get(hass)
    found = er.async_entries_for_device(registry, device(hass, entry, 2).id)
    assert {e.domain for e in found} == {"switch"}
    assert len(found) == 8

    # And back again.
    session.routes[TRACKS] = page(track(1), track(2))
    await refresh(hass, entry)
    await hass.async_block_till_done()
    assert device(hass, entry, 2).model == "Track"
    assert state(hass, "soundcloud:tracks:2_plays").state == "1000"


async def test_polls_every_six_hours(hass, session, entry):
    await setup(hass, entry)
    session.routes[f"/users/{USER}"] = FakeResponse(body=user(followers_count=99))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, f"{USER}_followers").state == "100"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=6, minutes=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, f"{USER}_followers").state == "99"


async def test_restart_reuses_token_and_removal_deletes_it(
    hass, hass_storage, session, entry
):
    key = f"{DOMAIN}.{entry.entry_id}.token"
    await setup(hass, entry)
    assert hass_storage[key]["data"]["access_token"] == "access-1"
    assert CLIENT_SECRET not in json.dumps(hass_storage[key])

    await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    assert len(session.posts) == 1

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_rejected_credentials_start_reauth(hass, session, entry):
    session.token_answers = [FakeResponse(401)]
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_outage_recovers(hass, session, entry):
    session.routes[TRACKS] = [FakeResponse(400), page(track(1))]
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    session.routes[TRACKS] = FakeResponse(429, headers={"Retry-After": "900"})
    await refresh(hass, entry)
    assert state(hass, "soundcloud:tracks:1_plays").state == "unavailable"
    assert entry.runtime_data.counters.last_exception.retry_after == 900


async def test_nothing_private_in_diagnostics_or_log(hass, session, entry, caplog):
    caplog.set_level("DEBUG", logger="custom_components.track_radar")
    await setup(hass, entry)
    diagnostics = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    session.routes[TRACKS] = FakeResponse(400)
    await refresh(hass, entry)
    log = "\n".join(
        r.getMessage() for r in caplog.records if r.name.startswith("custom_components")
    )
    assert "Track Radar" in log
    for private in (CLIENT_SECRET, "access-1", "refresh-1", "Example", "Demo", USER):
        assert private not in diagnostics
        assert private not in log


def test_translations_have_the_same_keys():
    folder = Path(__file__).parent.parent / "custom_components/track_radar"

    def keys(node, prefix=""):
        if not isinstance(node, dict):
            return {prefix}
        return {k for key, v in node.items() for k in keys(v, f"{prefix}.{key}")}

    german, english = (
        json.loads((folder / f"translations/{lang}.json").read_text())
        for lang in ("de", "en")
    )
    assert keys(german) == keys(english)
