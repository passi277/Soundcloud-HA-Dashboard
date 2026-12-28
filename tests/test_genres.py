"""Genres of tracks and sets: detected, chosen, stored and evaluated apart."""

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.track_radar.api import FoundTrack, Track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.genres import GENRES, base_genre, detect_genres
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
    assert detect_genres("Hardtrance Set", ["Schranz"]) == ["hard_trance"]
    assert detect_genres("Hardstyle Set", ["Schranz"]) == []
    assert detect_genres("Bochka & Hard Groove Set", []) == ["bochka", "hardgroove"]
    # Techno counts only without a more exact genre, unless the title says so.
    assert detect_genres("Demo", ["Techno"]) == ["techno"]
    assert detect_genres("Demo", ["Techno", "Schranz"]) == ["schranz"]
    assert detect_genres("Hard Techno Set", []) == ["hard_techno"]
    assert detect_genres("Techno & Schranz Set", []) == ["schranz", "techno"]
    # "Bounce" in a title is often just a word.
    assert detect_genres("Demo - Bounce With Me", []) == []
    assert detect_genres("Bounce Set", []) == ["bounce"]
    assert detect_genres("Demo", ["bounce"]) == ["bounce"]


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
        report, title="Demo Hardstyle Set", kind="set", genres=["hard_techno"]
    )
    assert names(plan["best"])[:2] == ["Hard Techno", "Hardstyle"]
    # This one can be chosen too, so leaving it out is a choice.
    plan = plan_tags(report, title="Demo Hardtrance Set", genres=["schranz"])
    assert names(plan["best"])[0] == "Schranz"
    assert "Hard Trance" not in names(plan["best"])


def test_trance_and_techno(report):
    plan = plan_tags(report, genres=["hard_trance"])
    assert names(plan["best"])[0] == "Hard Trance"
    assert not {"Techno", "Schranz", "Hard Techno"} & set(names(plan["best"]))
    plan = plan_tags(report, genres=["schranz", "hard_trance"], tags="Techno")
    assert names(plan["best"])[:2] == ["Schranz", "Hard Trance"]
    assert "Techno" in names(plan["best"])
    # Techno describes the others too, so it does not have to be chosen.
    assert "Techno" in names(plan_tags(report, genres=["schranz"])["best"])
    plan = plan_tags(report, title="Demo Hardtrance Set", kind="set")
    assert plan["genres"] == ["hard_trance"]
    # Nothing is known about it until it has its own evaluation.
    assert plan["style"] == "Hard Trance"
    genres = report["genres"] | {"hard_trance": report["genres"]["hard_techno"]}
    plan = plan_tags(
        report | {"genres": genres}, title="Demo Hardtrance Set", kind="set"
    )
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
    assert report["genres"].keys() == {g.key for g in GENRES} - {"schranz"}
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
    # Shown at once. The missing genres wait, because a scan just started.
    assert entry.runtime_data.scene.data["sample"]["used"] == 240
    assert searches(session) == before
    assert entry.runtime_data.scene.due
    assert (await async_page_data(hass, entry))["genres"] == {}


async def test_kind_is_the_same_everywhere(hass, hass_ws_client, session, entry):
    await setup(hass, entry)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("select", DOMAIN, f"{ONE}_kind")
    assert hass.states.get(entity_id).state == "original"
    assert registry.async_get(entity_id).entity_category == "config"
    # A set is neither of the two.
    assert not registry.async_get_entity_id("select", DOMAIN, f"{A_SET}_kind")

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "edit"},
        blocking=True,
    )
    data = await async_page_data(hass, entry)
    assert data["tracks"][0]["kind"] == "edit"

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "track_radar/kind", "track": ONE, "kind": "original"}
    )
    assert (await client.receive_json())["success"]
    assert hass.states.get(entity_id).state == "original"


async def test_only_missing_genres_are_scanned(
    hass, hass_storage, session, entry, freezer
):
    serve(session, scene(dt_util.utcnow()))
    await setup(hass, entry)
    before = searches(session)
    key = f"{DOMAIN}.{entry.entry_id}.scene"
    await hass.config_entries.async_unload(entry.entry_id)
    # As after an interrupted scan, or an update with a new genre.
    del hass_storage[key]["data"]["genres"]["bochka"]
    freezer.tick(timedelta(hours=2))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == before + 48
    assert "bochka" in hass_storage[key]["data"]["genres"]
    # The next look at everything is still a week after the first one.
    left = entry.runtime_data.scene.update_interval
    assert timedelta(days=6, hours=21) < left < timedelta(days=6, hours=23)

    # Asking for a scan reads everything again.
    await hass.services.async_call(
        DOMAIN, "scan_scene", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == 2 * before + 48
