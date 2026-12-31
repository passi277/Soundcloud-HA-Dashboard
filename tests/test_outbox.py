"""What was sent, and what there is to do."""

from datetime import date, timedelta

import pytest

from custom_components.track_radar.api import CommentMark
from custom_components.track_radar.api.questions import asks_for_track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.outbox import Outbox, effect
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.todo import open_questions
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, account, page, track
from .test_scene import setup

ONE = "soundcloud:tracks:1"
SOMEBODY = "soundcloud:users:1050"
LIST = "soundcloud:playlists:9"


def stamp(value):
    return value.strftime("%Y/%m/%d %H:%M:%S +0000")


def playlist(now, **changes):
    return {
        "urn": LIST,
        "title": "Demo Playlist",
        "permalink_url": "https://soundcloud.com/demo/sets/demo",
        "user_urn": SOMEBODY,
        "last_modified": stamp(now),
        **changes,
    }


def test_effect():
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(30)]
    plays = [10 * min(i, 15) + 40 * max(0, i - 15) for i in range(30)]
    steady = [5 * i for i in range(30)]
    found = effect(dates, plays, [steady] * 3, dates[15])
    assert found == {"before": 10, "after": 40, "days": 14, "others": 1}
    late = effect(dates, plays, [steady] * 3, dates[28])
    assert (late["after"], late["others"]) == (None, None)
    new = effect(dates, [None] * 12 + plays[12:], [], dates[15])
    assert new["before"] is None
    assert effect(dates, plays, [], "2025-01-01") is None


def test_notes_are_forgotten():
    today = date(2026, 12, 1)
    box = Outbox()
    for days, target in ((400, "a"), (100, "b"), (1, "c")):
        box.add(ONE, target, today - timedelta(days=days), False)
    box.done = {"old": "2026-01-01", "new": "2026-11-01"}
    box.purge(today, {ONE})
    assert [row["target"] for row in box.sent] == ["b", "c"]
    assert [box.state(row, today) for row in box.sent] == ["nothing", "waiting"]
    assert not box.due("b", today)
    assert box.done == {"new": "2026-11-01"}
    box.purge(today, ())
    assert box.sent == []


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        ("Track ID?", True),
        ("id at 12:30 pls", True),
        ("Wie heißt der Track?", True),
        ("what a great set", False),
        ("Ideal", False),
    ],
)
def test_asks(text, asks):
    assert asks_for_track(text) is asks


def test_open_questions():
    now = dt_util.utcnow()

    def mark(number, who, hours, position=1000, asks=True):
        created = stamp(now - timedelta(hours=hours))
        return CommentMark(who, position, f"c{number}", created, asks)

    marks = [
        mark(1, "u5", 9),
        mark(2, USER, 8, asks=False),
        mark(3, "u6", 7),
        mark(4, "u6", 6, position=90_000),
        mark(5, "u6", 24 * 200, position=5000),
        mark(6, "u6", 5, asks=False),
        mark(7, USER, 4, position=60_000),
    ]
    assert [item.key for item in open_questions({ONE: marks}, USER, now)] == [
        "c4",
        "c3",
    ]


async def ask(hass, hass_ws_client, kind, **data):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"track_radar/{kind}", **data})
    answer = await client.receive_json()
    await hass.async_block_till_done(wait_background_tasks=True)
    return answer


def routes(session, now, *inside):
    session.routes[f"/users/{SOMEBODY}"] = FakeResponse(body=account(50, 9000))
    session.routes[f"/users/{SOMEBODY}/playlists"] = page(playlist(now))
    session.routes[f"/playlists/{LIST}"] = FakeResponse(body=playlist(now))
    session.routes[f"/playlists/{LIST}/tracks"] = page(*inside)


def own(number):
    return track(number) | {"user": {"urn": USER, "followers_count": 5}}


async def rows(hass, entry):
    return (await async_page_data(hass, entry))["outbox"]


async def test_finds_a_sent_track(
    hass, hass_storage, hass_ws_client, session, entry, freezer
):
    now = dt_util.utcnow()
    routes(session, now)
    await setup(hass, entry)
    today = dt_util.now().date().isoformat()
    sent = {"track": ONE, "target": SOMEBODY, "day": today}
    assert (await ask(hass, hass_ws_client, "sent", **sent, paid=True))["success"]
    (row,) = await rows(hass, entry)
    assert (row["state"], row["paid"], row["name"]) == (
        "waiting",
        True,
        account(50, 9000)["username"],
    )
    # Names are never stored.
    key = f"{DOMAIN}.{entry.entry_id}.outbox"
    assert row["name"] not in str(hass_storage[key])

    freezer.tick(timedelta(days=1, minutes=1))
    routes(session, dt_util.utcnow(), own(1))
    await entry.runtime_data.outbox.async_refresh()
    (row,) = await rows(hass, entry)
    assert (row["state"], row["where"]["name"]) == ("playlist", "Demo Playlist")
    assert row["effect"]["after"] is None

    # After a restart the names are read again, but not the playlists.
    freezer.tick(timedelta(hours=2))
    count = session.count(f"/playlists/{LIST}/tracks")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    (row,) = await rows(hass, entry)
    assert (row["name"] is not None, row["where"]["name"]) == (True, "Demo Playlist")
    assert session.count(f"/playlists/{LIST}/tracks") == count

    await hass.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage


async def test_what_was_there_before_is_no_success(
    hass, hass_ws_client, session, entry
):
    routes(session, dt_util.utcnow(), own(1), own(2))
    await setup(hass, entry)
    today = dt_util.now().date()
    await ask(
        hass, hass_ws_client, "sent", track=ONE, target=LIST, day=today.isoformat()
    )
    (row,) = await rows(hass, entry)
    assert (row["state"], row["effect"]) == ("before", None)
    # It was sent some days ago, so this may well be the result.
    entry.runtime_data.outbox.box.add(
        "soundcloud:tracks:2", LIST, today - timedelta(days=5), False
    )
    await entry.runtime_data.outbox.async_refresh()
    assert {row["state"] for row in await rows(hass, entry)} == {"before", "playlist"}
    for row in await rows(hass, entry):
        assert (await ask(hass, hass_ws_client, "unsent", row=row["id"]))["success"]
    assert await rows(hass, entry) == []


async def test_finds_a_repost(hass, hass_ws_client, session, entry):
    routes(session, dt_util.utcnow())
    session.routes[f"/tracks/{ONE}/reposters"] = page(account(50, 9000))
    await setup(hass, entry)
    entry.runtime_data.outbox.box.add(
        ONE, SOMEBODY, dt_util.now().date() - timedelta(days=3), False
    )
    await entry.runtime_data.outbox.async_refresh()
    (row,) = await rows(hass, entry)
    assert (row["state"], row["where"]) == ("repost", None)


async def test_one_missing_account_does_not_stop_the_others(hass, session, entry):
    routes(session, dt_util.utcnow(), own(1))
    await setup(hass, entry)
    outbox = entry.runtime_data.outbox
    day = dt_util.now().date() - timedelta(days=3)
    outbox.box.add(ONE, "soundcloud:users:404", day, False)
    outbox.box.add(ONE, LIST, day, False)
    await outbox.async_refresh()
    assert outbox.last_update_success
    states = {row["target"]: row["state"] for row in await rows(hass, entry)}
    assert states == {"soundcloud:users:404": "waiting", LIST: "playlist"}


async def test_refuses_wrong_entries(hass, hass_ws_client, session, entry):
    await setup(hass, entry)
    today = dt_util.now().date()
    good = {"track": ONE, "target": SOMEBODY, "day": today.isoformat()}
    for wrong, code in (
        ({"track": "soundcloud:tracks:99"}, "not_found"),
        ({"target": "https://example.com"}, "invalid_format"),
        ({"day": "yesterday"}, "invalid_format"),
        ({"day": (today + timedelta(days=1)).isoformat()}, "invalid_day"),
        ({"day": (today - timedelta(days=91)).isoformat()}, "invalid_day"),
    ):
        answer = await ask(hass, hass_ws_client, "sent", **(good | wrong))
        assert answer["error"]["code"] == code
    assert await rows(hass, entry) == []


async def test_things_to_do(hass, hass_ws_client, session, entry):
    created = stamp(dt_util.utcnow() - timedelta(days=2))
    session.routes[f"/tracks/{ONE}/comments"] = page(
        {
            "urn": "soundcloud:comments:7",
            "user_urn": "soundcloud:users:8",
            "body": "Track ID please, secret words",
            "timestamp": 61_000,
            "created_at": created,
        }
    )
    await setup(hass, entry)
    entry.runtime_data.played.data = [
        {
            "title": "Demo Set",
            "url": "https://soundcloud.com/demo/set",
            "artist": "Demo DJ",
            "artist_url": "https://soundcloud.com/demo",
            "created": None,
            "sure": sure,
            "tracks": [{"id": ONE, "sure": sure, "source": "comment", "at": None}],
        }
        for sure in (True, True, False)
    ]
    data = await async_page_data(hass, entry)
    assert "secret words" not in str(data)
    asked, contact = [x for x in data["todo"] if x["kind"] in ("question", "contact")]
    assert (asked["track"], asked["at"]) == (ONE, 61)
    assert (contact["name"], contact["tracks"]) == ("Demo DJ", [ONE])

    assert (await ask(hass, hass_ws_client, "done", key=asked["key"]))["success"]
    data = await async_page_data(hass, entry)
    assert asked["key"] not in [item["key"] for item in data["todo"]]
    assert not (await ask(hass, hass_ws_client, "done", key="x"))["success"]
