"""The event for own tracks in the sets of others."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.played import Mention, PlayedLog
from custom_components.track_radar.played_coordinator import async_report
from homeassistant.helpers import entity_registry as er

from .fakes import USER
from .test_scene import setup

ONE = "soundcloud:tracks:1"


def test_every_hit_is_told_once():
    log = PlayedLog()
    log.add("set", [Mention(ONE, False)], "comment")
    assert [row["sure"] for row in log.tell(log.hits.items())] == [False]
    assert log.tell(log.hits.items()) == []
    # A certain find is worth another message.
    log.add("set", [Mention(ONE, True)], "comment")
    log = PlayedLog(log.as_dict())
    assert [row["sure"] for row in log.tell(log.hits.items())] == [True]
    assert log.tell(log.hits.items()) == []
    log.forget("set")
    log.tell(())
    assert log.told == set()


def test_old_hits_are_no_news():
    log = PlayedLog()
    log.add("set", [Mention(ONE, True)], "comment")
    state = log.as_dict()
    del state["told"]
    assert PlayedLog(state).tell(log.hits.items()) == []


async def test_event(hass, session, entry, freezer):
    await setup(hass, entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "event", DOMAIN, f"{USER}_played_event"
    )
    hit = {"track": ONE, "sure": True, "source": "comment", "position": None}
    # Automations are not ready right after the start.
    async_report(hass, entry, [hit, {**hit, "track": None, "sure": False}])
    assert hass.states.get(entity_id).state == "unknown"
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    found = hass.states.get(entity_id).attributes
    assert (found["count"], found["sure"], found["titles"]) == (2, 1, ["Demo Track 1"])
    async_report(hass, entry, [{**hit, "sure": False}])
    found = hass.states.get(entity_id).attributes
    assert (found["count"], found["sure"], found["titles"]) == (1, 0, ["Demo Track 1"])
