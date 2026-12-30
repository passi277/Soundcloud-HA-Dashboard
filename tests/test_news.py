"""The event that reports what an update of the counters brought."""

from datetime import timedelta
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml

from .fakes import USER, FakeResponse, page, track, user
from .test_init import TRACKS
from .test_restarts import PROFILE, restart
from .test_scene import setup
from .test_supporters import state

SET = "Example Live-Set 01"


def event(hass):
    return state(hass, "new_numbers_event", "event")


async def phone(hass, name, key, entity_id):
    """Run a blueprint. There is no phone, so it sends its message as an event."""
    path = Path(__file__).parent.parent / (
        f"blueprints/automation/track_radar/{name}.yaml"
    )
    data = await hass.async_add_executor_job(load_yaml, path)
    blueprint = Blueprint(
        data, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
    assert blueprint.validate() is None
    inputs = {key: entity_id, "notify_device": "device"}
    config = BlueprintInputs(
        blueprint, {"use_blueprint": {"path": "x.yaml", "input": inputs}}
    ).async_substitute()
    (action,) = config["actions"]
    texts = {key: action[key] for key in ("title", "message")}
    config["actions"] = [{"event": "sent", "event_data": texts | action["data"]}]
    sent = async_capture_events(hass, "sent")
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()
    return sent


async def later(hass, freezer, **delta):
    freezer.tick(timedelta(**(delta or {"hours": 6, "minutes": 1})))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def numbers(hass):
    keys = ("plays", "likes", "followers", "new_uploads", "top_title", "top_plays")
    return tuple(event(hass).attributes[key] for key in keys)


async def test_differences(hass, session, entry, freezer):
    await setup(hass, entry)
    assert event(hass).state == "unknown"
    await later(hass, freezer)
    assert event(hass).state == "unknown"

    # Tracks and sets count, and a new upload counts from zero.
    session.routes[PROFILE] = FakeResponse(body=user(followers_count=98))
    session.routes[TRACKS] = page(
        track(1, playback_count=1010, favoritings_count=49),
        track(2, playback_count=500, favoritings_count=None),
        track(3, SET, playback_count=1300, favoritings_count=53),
        track(4, playback_count=7, favoritings_count=1),
    )
    await later(hass, freezer)
    assert numbers(hass) == (317, 3, -2, 1, SET, 300)
    fired = event(hass).state

    # Neither an update without changes nor an outage fires again.
    await later(hass, freezer)
    routes = dict(session.routes)
    session.routes[TRACKS] = FakeResponse(404)
    await later(hass, freezer)
    assert event(hass).state == "unavailable"
    session.routes = routes
    await later(hass, freezer)
    assert event(hass).state == fired


async def test_restarts(hass, session, entry, freezer):
    await setup(hass, entry)
    session.routes[TRACKS] = page(track(1, playback_count=1100), track(2), track(3))
    freezer.tick(timedelta(hours=1))
    await restart(hass, entry)
    await later(hass, freezer, minutes=2)
    assert event(hass).state == "unknown"

    # Numbers read during the start are reported a moment later.
    session.routes[TRACKS] = page(
        track(1, playback_count=1100),
        track(2, playback_count=500, favoritings_count=10),
        track(3),
    )
    freezer.tick(timedelta(hours=7))
    await restart(hass, entry)
    assert event(hass).state == "unknown"
    await later(hass, freezer, minutes=1)
    assert numbers(hass) == (100, 0, 0, 0, "Demo Track 1", 100)
    fired = event(hass).state
    await restart(hass, entry)
    await later(hass, freezer, minutes=2)
    assert event(hass).state == fired


async def test_title_is_not_recorded(hass, session, entry):
    await setup(hass, entry)
    entity = hass.data["entity_components"]["event"].get_entity(event(hass).entity_id)
    assert "top_title" in entity._unrecorded_attributes


@pytest.mark.parametrize(
    ("clock", "channel", "importance"),
    [
        ("2026-05-01 10:00:00", "Track Radar", "default"),
        ("2026-05-01 17:00:00", "Track Radar leise", "low"),
        ("2026-05-01 00:30:00", "Track Radar leise", "low"),
    ],
)
async def test_blueprint(hass, session, entry, freezer, clock, channel, importance):
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(clock)
    await setup(hass, entry)
    sent = await phone(hass, "new_numbers", "numbers_event", event(hass).entity_id)

    session.routes[PROFILE] = FakeResponse(body=user(followers_count=101))
    session.routes[TRACKS] = page(
        track(1, playback_count=2234, favoritings_count=48),
        track(2, playback_count=500, favoritings_count=10),
        track(3, SET),
    )
    await later(hass, freezer)
    (message,) = sent
    assert message.data == {
        "title": f"Track Radar: Neu seit {clock[11:16]} Uhr",
        "message": "+1.234 Plays · −2 Likes · +1 Follower\n"
        "Am meisten: Demo Track 1 (+1.234 Plays)",
        "channel": channel,
        "importance": importance,
        "group": "track-radar",
        "url": "/track-radar",
        "clickAction": "/track-radar",
    }
    assert USER not in str(message.data)

    # An outage must not send the same message again.
    routes = dict(session.routes)
    session.routes[TRACKS] = FakeResponse(404)
    await later(hass, freezer)
    session.routes = routes
    await later(hass, freezer)
    assert event(hass).attributes["plays"] == 1234
    assert len(sent) == 1

    # Neither may an outage swallow what it brought.
    session.routes[TRACKS] = FakeResponse(404)
    await later(hass, freezer)
    session.routes[TRACKS] = page(track(1, playback_count=2235, favoritings_count=48))
    await later(hass, freezer)
    assert sent[1].data["message"] == "+1 Play\nAm meisten: Demo Track 1 (+1 Play)"
