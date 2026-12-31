"""Own tracks in the sets of others."""

from datetime import date, timedelta
import json

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.api import ApiError, FoundSet, Track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.played import (
    COMMENT,
    TRACKLIST,
    Matcher,
    Mention,
    PlayedLog,
    artist_names,
    misspellings,
)
from custom_components.track_radar.played_coordinator import async_read_each

from .fakes import FakeResponse, account, comment, page, track
from .test_init import TRACKS
from .test_scene import setup

ONE, TWO = "soundcloud:tracks:1", "soundcloud:tracks:2"
TITLES = (
    "Muster - Nachtzug (Original Mix)",
    "Beispiel - Lemonade (Muster Schranz Edit)",
)
OWN = [track(number, title) for number, title in enumerate(TITLES, 1)]
SET = "soundcloud:tracks:900"
FAN = "soundcloud:users:101"
DAY = date(2026, 1, 1)


def dj_set(number=900, text="", **changes):
    return track(
        number,
        changes.pop("title", f"Invented Mix {number}"),
        description=text,
        **{"user": account(1), "duration": 3_600_000, **changes},
    )


def matcher():
    return Matcher([Track.from_api(item) for item in OWN], "Example Artist")


def test_names():
    assert artist_names(TITLES, "Example Artist") == ["Muster"]
    assert artist_names(["Demo"], "Example Artist") == ["Example Artist"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12:34 Muster - Nachtzug", [(ONE, True, 754_000)]),
        ("1:02:05 MÜSTER – NACHT ZUG", [(ONE, True, 3_725_000)]),
        ("03. Beispiel - Lemonade (Muster Edit)", [(TWO, True, None)]),
        ("Beispiel - Lemonade (Schranz Edit)", [(TWO, False, None)]),
        ("Beispiel - Lemonade (Other Schranz Edit)", []),
        ("Beispiel - Lemonade", []),
        ("Nachtzug", []),
        ("Musterung - Nachtzug", []),
        ("Muster - Something Else", [(None, False, None)]),
        ("Muster - Something\nOther - Nachtzug", [(None, False, None)]),
        ("Mustter - Nachtzug", []),
        ("Beispiel Lemonade Schranz", [(TWO, False, None)]),
        ("Lemonade in a schranz set", []),
        ("Lemonade Schranz (Other Edit)", []),
        ("Track ID?", []),
        ("", []),
    ],
)
def test_find(text, expected):
    found = matcher().find(text)
    assert [(m.track, m.sure, m.position_ms) for m in found] == expected


def test_misspelled_names():
    assert misspellings("doccumo") == ["documo", "dokkumo", "dokumo"]
    assert misspellings("muster") == []
    assert misspellings("acca") == []
    found = Matcher(
        [
            Track.from_api(track(1, "Doccumo - Nachtzug")),
            Track.from_api(track(2, "Doccumo - Something")),
        ],
        "Example",
    )
    assert found.find("1:00 Dokumo - Nachtzug") == [Mention(ONE, False, 60_000)]
    assert found.find("Documo!") == [Mention(None, False)]
    assert found.find("Doccumo Nachtzug") == [Mention(ONE, True)]
    assert not found.names_artist("Documo")


def noted(comments, number=900):
    return FoundSet.from_api(dj_set(number, comment_count=comments))


def test_log():
    log = PlayedLog()
    assert log.note(noted(4), [Mention(ONE, True, 5_000_000)], 0, DAY)
    # A time behind the end is something else.
    assert log.hits[SET][0]["position"] is None
    assert not log.note(noted(4), [], 0, DAY)
    log.note(noted(50, 901), [], 0, DAY)
    log.note(noted(2, 902), [], 1, DAY)
    log.note(noted(0, 903), [], 1, DAY)
    assert [urn[-3:] for urn in log.next_sets(9)] == ["902", "901", "900"]

    log.done(SET, DAY)
    log.note(noted(10), [], 0, DAY)
    assert SET not in log.waiting
    log.note(noted(12), [], 0, DAY)
    assert SET in log.waiting

    # The better mention stays, and the bare name goes.
    assert log.add(SET, [Mention(ONE, True, 1000), Mention(None, False)], COMMENT)
    assert not log.add(SET, [Mention(ONE, False, 2000)], TRACKLIST)
    assert [(r["track"], r["position"]) for r in log.hits[SET]] == [(ONE, 1000)]

    log = PlayedLog(json.loads(json.dumps(log.as_dict())))
    log.purge(DAY + timedelta(days=90))
    assert log.waiting
    assert log.checked
    log.purge(DAY + timedelta(days=91))
    assert not log.waiting
    assert not log.checked
    assert log.hits


def test_texts_stay_out_of_logs():
    assert "secret" not in repr(FoundSet.from_api(dj_set(text="secret")))


@pytest.fixture
def played(session):
    session.routes[TRACKS] = page(*OWN)
    fan = account(1, 500, track_count=3)
    session.routes[f"/tracks/{ONE}/favoriters"] = page(fan)
    sets = [
        dj_set(900, "12:34 Muster - Nachtzug"),
        dj_set(901, comment_count=9),
        dj_set(902, "Muster - Nachtzug", duration=200_000),
        dj_set(903, "Muster - Nachtzug", user=account(3, username="Muster Two")),
        dj_set(904, "Muster", title="Muster live"),
    ]
    session.routes[f"/users/{FAN}/tracks"] = page(*sets)
    session.routes["/tracks/soundcloud:tracks:901/comments"] = page(
        comment(7, 61, body="ID is Muster - Nachtzug"), comment(8, 5)
    )

    def tracks(url):
        if urns := url.query.get("urns"):
            return page(*(s for s in sets if s["urn"] in urns.split(",")))
        return page()

    session.routes["/tracks"] = tracks
    return sets


async def test_page_and_storage(hass, hass_storage, session, entry, played):
    await setup(hass, entry)
    rows = (await async_page_data(hass, entry))["played"]
    assert {row["title"][-3:]: row["tracks"] for row in rows} == {
        "900": [{"id": ONE, "sure": True, "source": TRACKLIST, "at": 754}],
        "901": [{"id": ONE, "sure": True, "source": COMMENT, "at": 61}],
    }
    searched = [u.query["q"] for u, _ in session.gets if "q" in u.query]
    assert "Muster Nachtzug" in searched
    stored = json.dumps(hass_storage[f"{DOMAIN}.{entry.entry_id}.played"])
    for private in ("Invented", "ID is", "Nachtzug", "https"):
        assert private not in stored
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["played"]["found"] == 2
    assert SET not in json.dumps(diagnostics["played"])


async def test_restart_reads_only_the_titles(hass, session, entry, freezer, played):
    await setup(hass, entry)
    uploads = f"/users/{FAN}/tracks"
    comments = "/tracks/soundcloud:tracks:901/comments"
    freezer.tick(timedelta(hours=3))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(entry.runtime_data.played.data) == 2
    assert (session.count(uploads), session.count(comments)) == (1, 1)
    assert entry.runtime_data.played.update_interval == timedelta(hours=21)

    # A set that was deleted is forgotten.
    session.routes["/tracks"] = page()
    freezer.tick(timedelta(hours=21, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.played.data == []
    assert not entry.runtime_data.played.log.hits
    assert (session.count(uploads), session.count(comments)) == (1, 1)


async def read(bad):
    """Read ten things, of which some fail."""

    async def fetch(key):
        if int(key) in bad:
            raise ApiError("API answered with status 403")
        return (key,)

    keys = [str(number) for number in range(10)]
    return [(key, bool(items)) async for key, items in async_read_each(keys, fetch)]


async def test_an_outage_counts_nothing_as_read():
    assert await read({1, 2}) == [
        ("0", True),
        ("1", False),
        ("2", False),
        *((str(number), True) for number in range(3, 10)),
    ]
    assert [key for key, _ in await read({8, 9})] == list("01234567")
    with pytest.raises(ApiError):
        await read(set(range(3, 10)))


async def test_a_limit_leaves_the_rest_alone(hass, session, entry, played):
    session.routes[f"/users/{FAN}/tracks"] = FakeResponse(
        429, headers={"Retry-After": "3600"}
    )
    await setup(hass, entry)
    data = await async_page_data(hass, entry)
    assert data["played"] is None
    assert not entry.runtime_data.played.log.people
    assert entry.runtime_data.supporters.data is not None


async def test_removal_deletes_the_file(hass, hass_storage, entry, played):
    await setup(hass, entry)
    key = f"{DOMAIN}.{entry.entry_id}.played"
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert key not in hass_storage
