"""Accounts that take tracks of others."""

from datetime import timedelta
import json

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.api import FoundAccount
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.submissions import (
    asks_for_money,
    find_hints,
    names_genre,
    rank,
)

from .fakes import USER, FakeResponse, account, page
from .test_insights import playlist
from .test_scene import result, setup

NAME = "Invented Account"


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        (NAME, "Submit your track: example.com", ("submit",)),
        (NAME, "Submissions via form", ("submit",)),
        (NAME, "Links\nhttps://example.com/submit-track", ("submit",)),
        (NAME, "Send us your music", ("submit",)),
        (NAME, "Schickt uns eure Tracks", ("submit",)),
        (NAME, "Demos & Promos: mail@example.com", ("demo", "promo")),
        (NAME, "Premiere requests by mail", ("premiere",)),
        ("Invented Techno Promotion", "", ("promo",)),
        ("Invented Premieres", "", ("premiere",)),
        (NAME, "My first demo is out now", ()),
        (NAME, "Booking: mail@example.com", ()),
        (NAME, "No demos please", ()),
        (NAME, "Please do not send promos: thanks", ()),
        (NAME, "Submissions are closed", ()),
        ("Invented Promo", "Submissions closed", ()),
        (NAME, "No demos. Submit your track in the form", ("submit",)),
        (NAME, "", ()),
    ],
)
def test_hints(name, text, expected):
    assert find_hints(name, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Repost 10€", True),
        ("$ 5 per track", True),
        ("Paid promotion", True),
        ("Price list by mail", True),
        ("Preise auf Anfrage", True),
        ("20 tracks per week", False),
        ("No fees, unpaid work of fans", False),
        ("We do not take paid reposts, no paid placement", False),
        ("", False),
    ],
)
def test_money(text, expected):
    assert asks_for_money(text) is expected


def found(number, followers, text=""):
    return FoundAccount.from_api(account(number, followers, description=text))


def test_rank():
    accounts = [found(1, 900), found(2, 10, "Schranz"), found(3, None), found(4, 950)]
    assert [a.urn[-1] for a in rank(accounts, 3)] == ["2", "4", "1"]
    assert names_genre(accounts[1])
    assert not names_genre(accounts[0])
    # The text of a profile must not end up in a log.
    assert "Schranz" not in repr(accounts[1])


def good(count=6, start=0):
    return [result(start + i, start + i) for i in range(count)]


def other(count=6, start=50):
    return [
        result(start + i, start + i, genre="Jazz", tags=("Jazz",)) for i in range(count)
    ]


@pytest.fixture
def offers(session):
    """Fill the search with accounts of every kind."""
    base = "/users/soundcloud:users:10"
    session.routes["/users"] = page(
        account(1, 500, description="Submit here", playlist_count=1, track_count=9),
        account(2, 400, description="Demos: mail. 5€", playlist_count=0, track_count=9),
        account(3, 300, description="Submit here", playlist_count=0, track_count=9),
        account(4, 200, description="Schranz. Submit", playlist_count=0, track_count=0),
        account(5, 100, description="Submit", playlist_count=0, track_count=0),
        account(6, 9000, description="Just a fan"),
        account(8, 50, description="Submit here"),
        {"kind": "user"},
        {**account(9, 1, description="Submit"), "urn": USER},
    )
    session.routes[f"{base}1/playlists"] = page(playlist(11, last_modified=None))
    session.routes["/playlists/soundcloud:playlists:11/tracks"] = page(
        *good(), *other(2)
    )
    session.routes[f"{base}2/tracks"] = page(*good(3), *other(3))
    session.routes[f"{base}3/tracks"] = page(*other())
    # Found through its playlist, and only a link says that it takes tracks.
    session.routes["/playlists"] = page(
        playlist(21, last_modified=None, user_urn="soundcloud:users:107"),
        playlist(22, last_modified=None, user_urn="soundcloud:users:106"),
    )
    for number in (21, 22):
        session.routes[f"/playlists/soundcloud:playlists:{number}/tracks"] = page(
            *good()
        )
    session.routes[f"{base}7"] = FakeResponse(body=account(7, 700, description=None))
    session.routes[f"{base}7/web-profiles"] = FakeResponse(
        body=[{"title": "Submit your track", "url": "https://example.com"}, "x"]
    )
    session.routes[f"{base}6"] = FakeResponse(body=account(6, 9000))
    session.routes[f"{base}6/web-profiles"] = FakeResponse(body=[])


async def rows(hass, entry):
    return (await async_page_data(hass, entry))["submissions"]


async def test_page(hass, hass_storage, session, entry, offers):
    await setup(hass, entry)
    assert [
        (row["name"][-1], row["hints"], row["paid"], row["fit"])
        for row in await rows(hass, entry)
    ] == [
        ("7", ["submit"], False, 100),
        ("1", ["submit"], False, 75),
        ("2", ["demo"], True, 50),
        ("4", ["submit"], False, None),
    ]
    # Every account is looked at once, however often it is found.
    assert session.count("/users/soundcloud:users:102/tracks") == 1
    assert session.count("/users") == 36

    # Nothing of it is stored, and the diagnostics only count.
    stored = {k: v for k, v in hass_storage.items() if k.startswith(DOMAIN)}
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["submissions"] == {"last_update_success": True, "found": 4}
    for text in (json.dumps(stored), json.dumps(diagnostics)):
        assert "Invented Account" not in text


async def test_outage_does_not_stop_the_rest(hass, session, entry, offers, freezer):
    working = session.routes["/users"]
    session.routes["/users"] = FakeResponse(404)
    await setup(hass, entry)
    assert await rows(hass, entry) is None
    assert entry.runtime_data.playlists.data

    # It is tried again without anybody opening the page, then once a week.
    session.routes["/users"] = working
    freezer.tick(timedelta(hours=6, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(await rows(hass, entry)) == 4
    count = session.count("/users")
    for days, times in ((3, 1), (5, 2)):
        freezer.tick(timedelta(days=days))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert session.count("/users") == count * times - (times - 1)


async def test_works_without_playlists(hass, session, entry, offers):
    session.routes["/playlists"] = FakeResponse(404)
    await setup(hass, entry)
    assert entry.runtime_data.playlists.data is None
    assert [row["name"][-1] for row in await rows(hass, entry)] == ["1", "2", "4"]
