"""The five best tags by kind, for planned uploads and for sets."""

import json

import pytest

from custom_components.track_radar.api import Account, Track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.styles import find_styles, named_styles
from custom_components.track_radar.supporters import best_supporters, merge
from custom_components.track_radar.tag_advice import (
    _names_song,
    _without_repeats,
    advise,
    plan_tags,
    style_choices,
)
from homeassistant.util import dt as dt_util

from .fakes import USER, account, comment, page, track
from .test_scene import own, quote, report_for, scene, serve, setup, state


def mixed(**options):
    """Half of the artists make edits, and each kind has its own tags."""
    items = scene(artists=80, **options)
    for index, item in enumerate(items):
        artist = index // 4
        edit = artist % 2 == 0
        if edit:
            item["title"] = "Invented Song (Invented Edit)"
        extra = ["Schranz Edit", "Bootleg"] if edit else ["Original Mix", "Deep Cut"]
        extra += ["Free Download", "160 BPM", "DJ Set", "Schranz 2019"]
        item["tag_list"] += " " + quote(extra)
    return items


@pytest.fixture(scope="module")
def report():
    items = mixed()
    # The same again as sets, with a tag that only sets use.
    for item in scene(artists=70):
        item["urn"] = f"soundcloud:tracks:9{item['urn'].rsplit(':', 1)[1]}"
        item["title"] = "Invented Live Set"
        item["tag_list"] += " " + quote(["DJ Set", "Podcast"])
        items.append(item)
    return report_for(items)


def names(plan):
    return [row["tag"] for row in plan["best"]]


def test_sets_do_not_change_the_numbers_of_tracks(report):
    assert report["sample"]["used"] == 320
    assert report["sample"]["sets"] == 280
    assert report["sets"]["tracks"] == 280
    assert "Podcast" not in [row["tag"] for row in report["tags"]]
    assert "Podcast" in [row["tag"] for row in report["sets"]["tags"]]
    assert json.dumps(report)


def test_kind_decides_the_tags(report):
    edit = plan_tags(report, title="Demo (Edit)")
    assert edit["kind"] == "edit"
    assert len(edit["best"]) == 5
    assert "Schranz Edit" in names(edit)
    assert not {"Original Mix", "Deep Cut"} & set(names(edit))

    original = plan_tags(report, title="Demo")
    assert original["kind"] == "original"
    assert not {"Schranz Edit", "Bootleg"} & set(names(original))

    # The choice of the user counts more than the title.
    assert plan_tags(report, title="Demo (Edit)", kind="original")["kind"] == "original"


def test_only_tags_that_can_be_true(report):
    everything = ["Free Download", "160 BPM", "DJ Set", "Schranz 2019", "Bootleg"]
    text = ", ".join(everything)
    plan = plan_tags(report, tags=text, free=False)
    assert all(tag["wrong"] for tag in plan["tags"])
    assert not set(everything) & set(names(plan))

    fits = plan_tags(report, tags=text, free=True, bpm=160, kind="edit")
    wrong = {tag["tag"] for tag in fits["tags"] if tag["wrong"]}
    assert wrong == {"DJ Set", "Schranz 2019"}
    assert plan_tags(report, title="Demo [Free DL]")["free"]
    assert not plan_tags(report, title="Demo [Free DL]", free=False)["free"]
    assert "160 BPM" not in names(plan_tags(report, bpm=150))


def test_own_choice_and_bad_tags(report):
    plan = plan_tags(report, styles=["Schranz", "Weak"], kind="edit")
    assert "Schranz" in names(plan)
    assert "Weak" not in names(plan)
    assert "Strong" in names(plan)
    # Two spellings of the same tag take only one place.
    both = names(plan_tags(report, tags="Hard Techno, Hardtechno"))
    assert len({"Hard Techno", "Hardtechno"} & set(both)) == 1


def test_styles_describe_the_sound(report):
    styles = style_choices(report)
    assert {"Schranz", "Techno", "Hard Techno"} <= set(styles)
    assert not {"Free Download", "160 BPM", "DJ Set", "Bootleg"} & set(styles)


def test_sets_have_their_own_tags(report):
    (advice,) = advise(report, [own(["Schranz"])], {own([]).urn: "set"})
    assert advice["kind"] == "set"
    assert {"DJ Set", "Podcast"} & {tag["tag"] for tag in advice["tags"]}


def test_the_title_decides_the_style(report):
    """The scene was found by searching for Schranz, so Schranz is everywhere."""
    settings = {"settings": [["schranz"]]}
    present = track(1, title="HARDTRANCE SET | Demo", bpm=None)
    present["tag_list"] = "Trance hardtrance bounce 155bpm 170bpm"
    present["genre"] = None
    upload = Track.from_api(present)
    (advice,) = advise(report | settings, [upload], {upload.urn: "set"})
    tags = [tag["tag"] for tag in advice["tags"]]
    assert tags[0] == "hardtrance"
    assert {"Trance", "bounce"} <= set(tags)
    assert not any("schranz" in tag.casefold() for tag in tags)
    assert not any("techno" in tag.casefold() for tag in tags)
    assert advice["style"] == "Hard Trance"

    # A planned upload gets the style as a tag.
    plan = plan_tags(report | settings, title="Demo Hardtrance Set", kind="set")
    assert plan["best"][0]["tag"] == "Hard Trance"
    assert plan["best"][0]["reason"] == "title"
    assert not any("Techno" in tag for tag in names(plan))
    # Without a style in the title the tags decide, and Schranz is no gap.
    plan = plan_tags(report | settings, title="Demo", tags="Psytrance")
    assert not {"Schranz", "Techno", "Hard Techno"} & set(names(plan))
    plan = plan_tags(report | settings, title="Demo Schranz Set", kind="set")
    assert "Schranz" in names(plan)
    assert plan["style"] is None


def test_styles_in_words():
    assert find_styles("Hardtechno & Trance") == {
        "techno": "Hard Techno",
        "trance": "Trance",
    }
    assert find_styles("The Entrance") == {}
    assert find_styles("Warehouse") == {}
    # "House" in a title is often no style.
    assert named_styles("House Party", ["Schranz"]) == {"techno": "Schranz"}
    assert named_styles("House Party", ["Tech House"]) == {"house": "House"}


def test_too_little_data():
    report = report_for(scene(artists=20))
    assert report["sets"]["tags"] == []
    assert not plan_tags(report, kind="set")["enough_data"]
    # Without enough edits the numbers of all tracks count.
    assert plan_tags(report, kind="edit")["best"]


def test_ranking_ignores_the_size():
    def person(number, followers):
        return Account.from_api(account(number, followers))

    big, small, single = person(1, 90000), person(2, 3), person(3, 10)
    supporters = merge(
        {
            ("a", "likes"): [big, small, single],
            ("b", "likes"): [small],
            ("a", "reposts"): [small],
        },
        "own",
        [],
    )
    commented = {big.urn: {"a"}, small.urn: {"a"}}
    rows = best_supporters(supporters.values(), commented, {"a", "b"})
    assert [(row.account.urn, row.points, row.tracks) for row in rows] == [
        (small.urn, 7, 2),
        (big.urn, 3, 1),
    ]
    # Only the chosen uploads count.
    assert best_supporters(supporters.values(), commented, {"b"}) == []


# --- Home Assistant ---------------------------------------------------------


async def test_kind_is_kept(hass, hass_ws_client, hass_storage, session, entry):
    serve(session, mixed(now=dt_util.utcnow()))
    session.routes[f"/users/{USER}/tracks"] = page(track(1, tag_list="Schranz"))
    await setup(hass, entry)
    client = await hass_ws_client(hass)

    async def send(command, **data):
        await client.send_json_auto_id({"type": f"track_radar/{command}", **data})
        return await client.receive_json()

    (row,) = (await async_page_data(hass, entry))["tracks"]
    assert row["kind"] == "original"
    answer = await send("kind", track=row["id"], kind="edit")
    assert "Schranz Edit" in answer["result"]["tip"]
    (shown,) = state(hass, "tag_suggestions").attributes["rows"]
    assert "Schranz Edit" in [tag["tag"] for tag in shown["tags"]]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    data = await async_page_data(hass, entry)
    assert data["tracks"][0]["kind"] == "edit"
    assert data["scene"]["sets"] == {"tracks": 0, "artists": 0}

    assert (await send("kind", track="x", kind="edit"))["error"]["code"] == "not_found"
    plan = await send("plan", title="Demo", styles=["Schranz"], bpm=160)
    # Only these can be true and do not run worse, so there is no fifth one.
    assert {tag["tag"] for tag in plan["result"]["best"]} == {
        "Schranz",
        "Techno",
        "Hard Techno",
        "160 BPM",
    }
    assert (await send("plan", bpm=5))["error"]["code"] == "invalid_format"
    entry.runtime_data.scene.data = None
    assert (await send("plan"))["error"]["code"] == "not_loaded"

    await hass.config_entries.async_remove(entry.entry_id)
    assert not [name for name in hass_storage if name.startswith(DOMAIN)]


async def test_people_on_the_page(hass, session, entry):
    one, a_set = (f"soundcloud:tracks:{n}" for n in (1, 3))
    session.routes[f"/tracks/{one}/favoriters"] = page(account(1, 9000), account(2, 5))
    session.routes[f"/tracks/{one}/reposters"] = page(account(2, 5))
    session.routes[f"/tracks/{a_set}/favoriters"] = page(account(2, 5), account(3, 5))
    session.routes[f"/tracks/{a_set}/comments"] = page(comment(2, 75), comment(9, 5))
    session.routes[f"/users/{USER}/followers"] = page(account(2, 5), account(4, 8000))
    await setup(hass, entry)
    data = await async_page_data(hass, entry)
    people = {person["name"][-1]: person for person in data["people"]}
    # A single like of a small account is not enough, and 9 has no name.
    assert set(people) == {"1", "2", "4"}
    best = people["2"]
    assert best["follows"]
    assert best["liked"] == [one, a_set]
    assert best["reposted"] == [one]
    assert best["commented"] == {a_set: [75]}
    assert people["4"]["liked"] == []
    # The sensors still know the tracks only.
    assert entry.runtime_data.supporters.data.all.keys() == {
        "soundcloud:users:101",
        "soundcloud:users:102",
    }


def edits_report():
    """In this scene the edits also have the general tags."""
    items = mixed()
    for item in items:
        if "Edit" in item["title"]:
            item["tag_list"] += " " + quote(["Edit", "Remix"])
    return report_for(items)


def test_no_general_tag_that_repeats_another():
    report = edits_report()
    title = "Demo Artist - Invented (Schranz Edit)"
    best = names(plan_tags(report, title=title, tags="Schranz, Schranz Edit"))
    assert "Schranz Edit" in best
    assert not {"Edit", "Remix", "Bootleg"} & set(best)
    best = names(
        plan_tags(report, title=title, tags="Schranz, Schranz Edit, Schranz Remix")
    )
    assert not {"Edit", "Remix"} & set(best)


def test_repeats_make_room_for_the_next():
    rows = [{"tag": tag} for tag in ("Remix", "Schranz Edits", "A", "edit", "B")]
    more = [{"tag": "C"}, {"tag": "Bootleg"}]
    picked = [row["tag"] for row in _without_repeats(rows + more)]
    assert picked == ["Remix", "Schranz Edits", "A", "B", "C"]
    # The own tags count too, even without a place among the best.
    order = ("Schranz", "Song", "Artist", "Schranz Edit", "Remix", "Bootleg", "Z")
    rows = [{"tag": tag} for tag in (*order, "Schranz Remix")]
    own = ["Schranz", "Song", "Artist", "Schranz Edit", "Schranz Remix"]
    picked = [row["tag"] for row in _without_repeats(rows, own)]
    assert picked == ["Schranz", "Song", "Artist", "Schranz Edit", "Z"]
    # Only words for an edit are general, a style stays.
    rows = [{"tag": tag} for tag in ("Techno", "Hard Techno", "Remix", "Remixes")]
    assert len(_without_repeats(rows)) == 3


def test_general_tags_without_a_better_one():
    best = names(plan_tags(edits_report(), title="Demo (Edit)", tags="Schranz"))
    assert {"Edit", "Remix", "Bootleg", "Schranz Edit"} & set(best)


def test_an_edit_keeps_the_song():
    report = edits_report()
    tags = "Schranz, Schranzedit, invented, demo artist, Schranz Edit, Schranz Remix"
    title = "Demo Artist - Invented (Other Schranz Edit) [FREE DL]"
    best = names(plan_tags(report, title=title, tags=tags))
    assert best[0] == "Schranz"
    assert {"invented", "demo artist"} < set(best)
    assert not {"Edit", "Remix"} & set(best)
    # In an original they only fill free places, and the brackets do not name the song.
    original = names(plan_tags(report, title="Demo Artist - Invented", tags=tags))
    assert "invented" not in original[:3]
    assert "invented" in best[:3]
    assert _names_song("#DemoArtist", title)
    assert not _names_song("Other", title)
    assert not _names_song("vent", title)
    assert not _names_song("Techno", "Techno Song (Edit)")
    # Many names leave room for the others.
    many = "One, Two, Three, Four, Schranz"
    best = names(
        plan_tags(report, title="One Two Three Four (Schranz Edit)", tags=many)
    )
    assert len({"One", "Two", "Three", "Four"} & set(best)) == 3
    assert "Schranz" in best
