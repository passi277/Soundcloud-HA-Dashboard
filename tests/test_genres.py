"""Genres of tracks and sets: detected, chosen, stored and evaluated apart."""

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.track_radar.api import FoundTrack, Track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.genres import base_genre, detect_genres
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.scene import evaluate
from custom_components.track_radar.tag_advice import advise, plan_tags
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, page, track
from .test_scene import (
    NOW,
    SETTINGS,
    report_for,
    result,
    scene,
    searches,
    serve,
    setup,
)

ONE, A_SET = (f"soundcloud:tracks:{n}" for n in (1, 3))


def renamed(items, **words):
    """Turn the invented scene into one of another genre."""
    for item in items:
        for old, new in words.items():
            item["tag_list"] = item["tag_list"].replace(f'"{old}"', f'"{new}"')
        item["genre"] = words.get("Schranz", item["genre"])
    return items


@pytest.fixture(scope="module")
def report():
    main = report_for(scene())
    # Here the good tag of the main search does badly, and there is another one.
    hard = report_for(
        renamed(scene(), Schranz="Schranz Club", Strong="Warehouse", Weak="Strong")
    )
    return main | {
        "settings": SETTINGS.as_list(),
        "genres": {"hard_techno": hard},
    }


def names(rows):
    return [row["tag"] for row in rows]


def test_detection():
    assert detect_genres("Demo Schranz x Hardtechno Set", []) == [
        "schranz",
        "hard_techno",
    ]
    assert detect_genres("Demo", ["Hard-Techno", "industrial"]) == [
        "hard_techno",
        "industrial",
    ]
    # Another style in the title beats the tags.
    assert detect_genres("Hardtrance Set", ["Schranz"]) == []
    assert detect_genres("Demo", ["Techno"]) == []


def test_base_genre():
    assert base_genre(["Schranz"]) == "schranz"
    assert base_genre(["Hardtechno"]) == "hard_techno"
    assert base_genre(["Schranz", "Hard Techno"]) is None
    assert base_genre([]) is None


def test_every_genre_has_its_own_numbers(report):
    schranz = names(plan_tags(report, genres=["schranz"])["best"])
    hard = names(plan_tags(report, genres=["hard_techno"])["best"])
    assert schranz[0] == "Schranz"
    assert "Strong" in schranz
    assert hard[0] == "Hard Techno"
    assert "Warehouse" in hard
    assert not {"Strong", "Schranz", "Schranz Club"} & set(hard)


def test_several_genres_together(report):
    plan = plan_tags(report, genres=["hard_techno", "schranz"])
    assert plan["genres"] == ["schranz", "hard_techno"]
    assert names(plan["best"])[:2] == ["Schranz", "Hard Techno"]
    assert {row["reason"] for row in plan["best"][:2]} == {"genre"}
    # Good in one genre and bad in the other, so it is no safe suggestion.
    assert "Warehouse" in names(plan["best"])
    row = next((r for r in plan["best"] if r["tag"] == "Strong"), None)
    assert row is None or row["status"] == "unclear"


def test_choice_beats_title_and_tags(report):
    upload = Track.from_api(
        track(1, "Demo Schranz Set", genre=None, tag_list="Schranz Techno")
    )
    (advice,) = advise(report, [upload], None, {upload.urn: ["industrial"]})
    assert advice["genres"] == ["industrial"]
    # Without data about the genre at least its own tag comes first.
    assert advice["tags"][0]["tag"] == "Industrial Techno"
    assert "Hard Techno" not in names(advice["tags"])
    (advice,) = advise(report, [upload])
    assert advice["genres"] == ["schranz"]
    # No genre at all is a choice too.
    (advice,) = advise(report, [upload], None, {upload.urn: []})
    assert advice["genres"] == []


def test_choice_keeps_another_style_in_the_title(report):
    plan = plan_tags(
        report, title="Demo Hardtrance Set", kind="set", genres=["hard_techno"]
    )
    assert names(plan["best"])[:2] == ["Hard Techno", "Hard Trance"]
    assert plan["style"] is None


def test_industrial_needs_techno():
    settings = replace(SETTINGS, terms=("Industrial",), also=("techno", "schranz"))
    items = [
        result(1, 1, genre="Industrial", tags=("Techno",)),
        result(2, 2, genre="Industrial", tags=("Metal",)),
        result(3, 3, genre="Industrial Techno", tags=()),
    ]
    found = [FoundTrack.from_api(item) for item in items]
    sample = evaluate(found, settings, USER, NOW, NOW.tzinfo)["sample"]
    assert (sample["used"], sample["other_genre"]) == (2, 1)


# --- Home Assistant ---------------------------------------------------------


def switch(hass, urn, genre, a_set=False):
    unique_id = f"{urn}_{'set_' if a_set else ''}genre_{genre}"
    entity_id = er.async_get(hass).async_get_entity_id("switch", DOMAIN, unique_id)
    return hass.states.get(entity_id)


async def flip(hass, entity, service):
    await hass.services.async_call(
        "switch", service, {"entity_id": entity.entity_id}, blocking=True
    )


async def test_switches_and_page_agree(
    hass, hass_ws_client, hass_storage, session, entry
):
    session.routes[f"/users/{USER}/tracks"] = page(
        track(1, "Demo", tag_list="Schranz"), track(3, "Example Hardtechno Set")
    )
    await setup(hass, entry)
    assert switch(hass, ONE, "schranz").state == "on"
    assert switch(hass, ONE, "industrial").state == "off"
    assert switch(hass, A_SET, "hard_techno", True).state == "on"

    await flip(hass, switch(hass, A_SET, "industrial", True), "turn_on")
    await flip(hass, switch(hass, ONE, "schranz"), "turn_off")
    data = await async_page_data(hass, entry)
    assert data["sets"][0]["genres"] == ["hard_techno", "industrial"]
    # The last genre can be turned off, although the tags still name it.
    assert data["tracks"][0]["genres"] == []
    assert switch(hass, ONE, "schranz").state == "off"

    client = await hass_ws_client(hass)

    async def send(**message):
        await client.send_json_auto_id({"type": "track_radar/genres", **message})
        return await client.receive_json()

    answer = await send(track=A_SET, genres=["schranz", "industrial"])
    assert answer["result"]["genres"] == ["schranz", "industrial"]
    assert answer["result"]["kind"] == "set"
    assert switch(hass, A_SET, "schranz", True).state == "on"
    assert switch(hass, A_SET, "hard_techno", True).state == "off"
    assert (await send(track="x", genres=[]))["error"]["code"] == "not_found"
    assert (await send(track=ONE, genres=["x"]))["error"]["code"] == "invalid_format"

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert switch(hass, A_SET, "schranz", True).state == "on"
    assert switch(hass, ONE, "schranz").state == "off"

    # Choosing the kind of a track must not lose the genres of the sets.
    await entry.runtime_data.kinds.async_choose(ONE, "edit", {ONE})
    assert entry.runtime_data.kinds.genres.keys() == {ONE, A_SET}
    await hass.config_entries.async_remove(entry.entry_id)
    assert not [name for name in hass_storage if name.startswith(DOMAIN)]


async def test_genres_are_scanned_apart(hass, session, entry):
    now = dt_util.utcnow()
    hard = renamed(scene(now), Schranz="Hardtechno", Strong="Warehouse")
    for item in hard:
        item["urn"] = f"soundcloud:tracks:8{item['urn'].rsplit(':', 1)[1]}"
    serve(session, scene(now) + hard)
    await setup(hass, entry)
    report = entry.runtime_data.scene.data
    assert report["sample"]["used"] == 240
    assert report["genres"].keys() == {"hard_techno", "industrial"}
    part = report["genres"]["hard_techno"]
    assert "Warehouse" in names(part["tags"])
    assert "Warehouse" not in names(report["tags"])
    assert part["share"] == 100
    data = await async_page_data(hass, entry)
    assert data["base_genre"] == "schranz"
    assert data["genres"]["industrial"] is None
    assert "Warehouse" in names(data["genres"]["hard_techno"]["tags"])
    assert not {"Schranz", "Hard Techno"} & set(data["styles"])


async def test_failed_genre_keeps_the_rest(hass, session, entry):
    serve(session, scene(dt_util.utcnow()))
    good = session.routes["/tracks"]
    session.routes["/tracks"] = lambda url: (
        good(url) if "Schranz" in str(url) else FakeResponse(400)
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data.scene
    assert coordinator.data["sample"]["used"] == 240
    assert coordinator.data["genres"] == {}
    assert coordinator.last_update_success
    assert coordinator.update_interval == timedelta(hours=6)


async def test_report_of_an_older_version_stays(hass, hass_storage, session, entry):
    serve(session, scene(dt_util.utcnow()))
    await setup(hass, entry)
    key = f"{DOMAIN}.{entry.entry_id}.scene"
    await hass.config_entries.async_unload(entry.entry_id)
    for name in ("genres", "genre_version"):
        del hass_storage[key]["data"][name]
    before = searches(session)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # Shown at once, and the genres follow a minute later.
    assert entry.runtime_data.scene.data["sample"]["used"] == 240
    assert searches(session) == before
    assert entry.runtime_data.scene.update_interval == timedelta(minutes=1)
    assert (await async_page_data(hass, entry))["genres"] == {}
