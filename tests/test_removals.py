"""Removed likes, reposts, comments and followers, and the sets."""

from datetime import date, timedelta
import json

from freezegun.api import FrozenDateTimeFactory
import pytest

from custom_components.track_radar.api import Track
from custom_components.track_radar.counter_log import CounterLog
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.removals import Entry, PresenceLog
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, account, comment, page, track, user

ONE = "soundcloud:tracks:1"
SET = "soundcloud:tracks:3"
NOW = dt_util.parse_datetime("2026-05-01T08:00:00+00:00")


def note(log, ids, hours, kind="likes", urn=ONE):
    log.update(kind, urn, [Entry(i, i) for i in ids], NOW + timedelta(hours=hours))
    # Every run also has to survive a restart.
    return PresenceLog(json.loads(json.dumps(log.as_dict())))


def test_removal_is_confirmed_later():
    log = note(PresenceLog(), "abc", 0)
    assert log.removals() == []
    log = note(log, "ab", 24)
    (row,) = log.removals()
    assert (row.user_urn, row.confirmed) == ("c", False)
    # A second look shortly after proves nothing.
    log = note(log, "ab", 25)
    assert not log.removals()[0].confirmed
    log = note(log, "ab", 48)
    (row,) = log.removals()
    assert row.confirmed
    assert row.at == (NOW + timedelta(hours=24)).isoformat()
    # It is reported once, and the date stays.
    assert note(log, "ab", 72).removals() == [row]


@pytest.mark.parametrize("back", [36, 72])
def test_whoever_comes_back_is_not_missing(back):
    log = note(note(PresenceLog(), "ab", 0), "a", 24)
    log = note(log, "a", 30 if back == 36 else 48)
    assert note(log, "ab", back).removals() == []


def test_what_left_again_is_not_new():
    log = note(note(PresenceLog(), "a", 0), "abc", 24)
    assert {row.user_urn for row in log.additions()} == {"b", "c"}
    for hours in (48, 72):
        log = note(log, "ab", hours)
        assert [row.user_urn for row in log.additions()] == ["b"]
    (row,) = log.removals()
    assert row.came == (NOW + timedelta(hours=24)).isoformat()
    # It was there from the start, so nobody knows since when.
    assert note(log, "b", 96).removals()[0].came is None
    # Whoever comes back is there again.
    assert {row.user_urn for row in note(log, "abc", 96).additions()} == {"b", "c"}


def test_lists_are_separate_and_forgotten():
    log = note(PresenceLog(), "a", 0)
    log = note(log, "a", 0, "reposts")
    log = note(log, "a", 0, "followers", None)
    for hours in (24, 48):
        log = note(log, "", hours)
        log = note(log, "", hours, "followers", None)
    assert {(r.kind, r.track_urn) for r in log.removals()} == {
        ("likes", ONE),
        ("followers", None),
    }
    # A deleted track is not a removed like.
    log.forget([], NOW + timedelta(hours=48), 90)
    assert [r.kind for r in log.removals()] == ["followers"]
    log.forget([], NOW + timedelta(days=92), 90)
    assert log.removals() == []


def test_counter_log():
    one, two = (Track.from_api(track(n, playback_count=n)) for n in (1, 2))
    log = CounterLog()
    log.record([one, two], date(2026, 1, 1), complete=True)
    log = CounterLog(json.loads(json.dumps(log.as_dict())))
    log.record([one], date(2026, 1, 2), complete=False)
    assert log.series(two.urn, "plays") == {date(2026, 1, 1): 2}
    log.record([one], date(2027, 3, 1), complete=True)
    assert log.series(two.urn, "plays") == {}
    assert log.series(one.urn, "plays") == {date(2027, 3, 1): 1}


async def test_page_shows_removals_and_sets(
    hass, session, entry, hass_storage, freezer: FrozenDateTimeFactory
):
    freezer.move_to(NOW)
    base = "/tracks/soundcloud:tracks"
    likers = [account(1, 9000), account(2, 20), account(3, 30)]
    session.routes[f"{base}:1/favoriters"] = page(*likers)
    session.routes[f"{base}:3/reposters"] = page()
    session.routes[f"{base}:3/favoriters"] = page(account(5, 8000))
    session.routes[f"{base}:3/comments"] = page(
        comment(1, 5, urn="soundcloud:comments:7"),
        comment(1, 9, urn="soundcloud:comments:8"),
    )
    session.routes[f"/users/{USER}/followers"] = page(account(2, 20), account(4, 40))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    data = await async_page_data(hass, entry)
    assert data["removed"] == []
    assert [(s["id"], s["series"]["plays"]) for s in data["sets"]] == [(SET, [1000])]
    liked = {p["followers"]: p["liked"] for p in data["people"] if p["liked"]}
    assert liked[8000] == [SET]
    assert liked[9000] == [ONE]
    # Sets stay out of the sensors.
    known = entry.runtime_data.supporters.data.known
    assert [s.followers for s in known] == [9000]
    assert not any(
        SET in entity.unique_id and entity.domain == "sensor"
        for entity in er.async_get(hass).entities.values()
    )

    # 2 no longer follows and 3 has deleted the account.
    session.routes[f"{base}:1/favoriters"] = page(*likers[:2])
    session.routes[f"{base}:3/comments"] = page(
        comment(1, 9, urn="soundcloud:comments:8")
    )
    session.routes[f"/users/{USER}/followers"] = page(account(4, 40))
    session.routes["/users/soundcloud:users:103"] = FakeResponse(404)
    supporters = entry.runtime_data.supporters
    for _ in range(2):
        freezer.tick(timedelta(days=1))
        await supporters.async_refresh()
    rows = {r["kind"]: r for r in (await async_page_data(hass, entry))["removed"]}
    assert len(rows) == 3
    assert all(row["confirmed"] for row in rows.values())
    assert rows["likes"]["track"] == ONE
    assert rows["likes"]["gone"]
    assert rows["likes"]["name"] == "Invented Account 3"
    assert rows["comments"]["track"] == SET
    assert rows["comments"]["position"] == 5
    assert rows["comments"]["name"] == "Invented Account 1"
    assert rows["followers"]["track"] is None
    assert not rows["followers"]["gone"]

    # A repost that only stayed for a moment.
    stays = account(7, 50)
    for body in (
        page(stays),
        page(stays, account(6, 7000)),
        page(stays),
        page(stays),
    ):
        session.routes[f"{base}:1/reposters"] = body
        freezer.tick(timedelta(days=1))
        await supporters.async_refresh()
    data = await async_page_data(hass, entry)
    added = [row["followers"] for row in data["added"] if row["kind"] == "reposts"]
    assert 7000 not in added
    (row,) = [row for row in data["removed"] if row["kind"] == "reposts"]
    assert row["came"] < row["at"]
    (move,) = [row for row in data["moves"] if row["came"]]
    assert (move["added"], move["removed"]) == (0, 1)
    assert move["came"] == row["came"][:10]

    # Names are never stored.
    stored = json.dumps(
        hass_storage[f"track_radar.{entry.entry_id}.supporters"]["data"]
    )
    assert "soundcloud:users:103" in stored
    assert "Invented" not in stored


async def test_gaps_are_not_removals(hass, session, entry, freezer):
    freezer.move_to(NOW)
    path = "/tracks/soundcloud:tracks:1/favoriters"
    session.routes[path] = page(account(1), account(2))
    session.routes[f"/users/{USER}/followers"] = page(account(1))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    supporters = entry.runtime_data.supporters
    # An unreadable account, an empty list against the counter, and an error.
    for likers in (page(account(1), {"kind": "user"}), page(), FakeResponse(400)):
        session.routes[path] = likers
        session.routes[f"/users/{USER}/followers"] = page()
        freezer.tick(timedelta(days=1))
        await supporters.async_refresh()
        assert supporters.presence.removals() == []
    # The counter agrees that nobody is left.
    session.routes[f"/users/{USER}"] = FakeResponse(body=user(followers_count=0))
    await entry.runtime_data.counters.async_refresh()
    await supporters.async_refresh()
    assert [r.kind for r in supporters.presence.removals()] == ["followers"]
