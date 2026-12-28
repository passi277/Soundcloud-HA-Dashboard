"""Release comparison, new entries and the second look."""

from datetime import timedelta
import json

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.api import Track
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.releases import ReleaseLog
from custom_components.track_radar.removals import Entry, PresenceLog
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, account, page, track

NOW = dt_util.parse_datetime("2026-05-01T08:00:00+00:00")
DAY = timedelta(days=1)


def upload(number, plays, created="2026/01/01 08:00:00 +0000"):
    return Track.from_api(track(number, playback_count=plays, created_at=created))


def run(log, number, per_day, start, days):
    """Release a track that gains the same plays every day, seen every 6 hours."""
    created = (start - timedelta(hours=1)).strftime("%Y/%m/%d %H:%M:%S +0000")
    for step in range(days * 4 + 1):
        now = start + step * timedelta(hours=6)
        log.record([upload(number, per_day * step // 4, created)], now, complete=False)
        log = ReleaseLog(json.loads(json.dumps(log.as_dict())))
    return log


def test_releases_are_compared_at_the_same_age():
    log = ReleaseLog()
    log.record([upload(1, 5000)], NOW, complete=True)
    for number, pace in ((2, 100), (3, 200), (4, 400), (5, 600)):
        start = NOW + number * timedelta(hours=1)
        log = run(log, number, pace, start, 8 if number == 5 else 31)
    urns = [f"soundcloud:tracks:{n}" for n in range(1, 6)]
    rows = log.report(urns)
    # The old track has no first days, so it is neither listed nor compared.
    assert [row["id"][-1] for row in rows] == ["5", "4", "3", "2"]
    newest = rows[0]
    assert newest["latest"]["day"] == 8
    assert newest["latest"]["releases"] == 3
    assert newest["latest"]["usual"] == pytest.approx(1600, abs=60)
    assert newest["latest"]["ratio"] == pytest.approx(3, abs=0.1)
    assert newest["milestones"][2]["plays"] is None
    assert rows[1]["milestones"][2]["plays"] == pytest.approx(12000, abs=120)
    assert rows[3]["latest"]["ratio"] is None


def test_private_uploads_start_when_they_appear():
    log = ReleaseLog()
    log.record([], NOW, complete=True)
    log.record([upload(1, 10)], NOW + timedelta(hours=6), complete=True)
    assert log.appeared_after("soundcloud:tracks:1", NOW - DAY)
    assert log.as_dict()["uploads"]["soundcloud:tracks:1"]["start"] == NOW.isoformat()


def test_long_gaps_are_not_filled():
    log = ReleaseLog()
    log.record([], NOW, complete=True)
    log.record([upload(1, 10)], NOW + timedelta(hours=6), complete=True)
    log.record([upload(1, 900)], NOW + 5 * DAY, complete=True)
    assert log.report(["soundcloud:tracks:1"]) == []
    log.record([], NOW + 40 * DAY, complete=True)
    assert log.as_dict()["uploads"] == {}


def note(log, ids, hours, urn="t", **options):
    at = NOW + timedelta(hours=hours)
    log.update("likes", urn, [Entry(i, i) for i in ids], at, **options)
    return PresenceLog(json.loads(json.dumps(log.as_dict())))


def test_additions():
    log = note(PresenceLog(), "ab", 0)
    assert log.additions() == []
    log = note(log, "abc", 24)
    assert [row.user_urn for row in log.additions()] == ["c"]
    # Leaving and coming back is not new, even after it was confirmed.
    for hours, ids in ((48, "bc"), (72, "bc"), (96, "abc")):
        log = note(log, ids, hours)
    assert [row.user_urn for row in log.additions()] == ["c"]
    # Everything on a new track is new.
    log = note(log, "xy", 96, urn="new", from_start=True)
    assert len(log.additions()) == 3
    log.forget(["t", "new"], NOW + 92 * DAY, 90)
    assert len(log.additions()) == 2


def test_unconfirmed_lists():
    log = note(note(PresenceLog(), "ab", 0), "a", 24)
    due = NOW + timedelta(hours=36)
    assert log.unconfirmed() == {("likes", "t"): due}
    assert note(log, "a", 36).unconfirmed() == {}


async def start(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_second_look_reads_only_what_is_missing(hass, session, entry, freezer):
    freezer.move_to(NOW)
    base = "/tracks/soundcloud:tracks"
    session.routes[f"{base}:1/favoriters"] = page(account(1), account(2))
    session.routes[f"{base}:2/favoriters"] = page(account(1))
    await start(hass, entry)
    supporters = entry.runtime_data.supporters

    session.routes[f"{base}:1/favoriters"] = page(account(1), account(3))
    session.routes["/users/soundcloud:users:102"] = FakeResponse(404)
    freezer.tick(DAY)
    await supporters.async_refresh()
    before = {
        path: session.count(f"{base}:{path}")
        for path in ("1/favoriters", "1/reposters", "2/favoriters", "3/favoriters")
    }
    new = supporters.data.new
    freezer.tick(timedelta(hours=12, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    after = {path: session.count(f"{base}:{path}") for path in before}
    assert after == before | {"1/favoriters": before["1/favoriters"] + 1}
    assert supporters.data.new == new

    data = await async_page_data(hass, entry)
    (gone,) = data["removed"]
    assert gone["confirmed"]
    assert gone["gone"]
    (came,) = data["added"]
    assert came["name"] == "Invented Account 3"
    assert {(m["added"], m["removed"]) for m in data["moves"]} == {(1, 1)}


async def test_sets_are_read_once_a_day(hass, session, entry, freezer):
    freezer.move_to(NOW)
    path = "/tracks/soundcloud:tracks:3/favoriters"
    session.routes[path] = page(account(5, 8000))
    await start(hass, entry)
    assert session.count(path) == 1
    assert (await async_page_data(hass, entry))["sets_loaded"]

    # After a restart they are only read early when enough requests are left.
    freezer.tick(timedelta(hours=6))
    budget = entry.runtime_data.client.likes_budget
    while budget.left >= 150:
        budget.take()
    await entry.runtime_data.supporters.async_refresh()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == 1
    assert not (await async_page_data(hass, entry))["sets_loaded"]

    # A day after the last time, and not a day after the restart.
    freezer.tick(timedelta(hours=18, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == 2
    assert (await async_page_data(hass, entry))["sets_loaded"]

    # When nothing arrives, it tries again after hours and not after a day.
    freezer.tick(timedelta(hours=19))
    await entry.runtime_data.supporters.async_refresh()
    kinds = ("favoriters", "reposters", "comments")
    base = "/tracks/soundcloud:tracks:3"
    good = {k: session.routes.get(f"{base}/{k}") for k in kinds}
    for kind in kinds:
        session.routes[f"{base}/{kind}"] = FakeResponse(404)
    freezer.tick(timedelta(hours=5, minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    for kind, route in good.items():
        session.routes[f"{base}/{kind}"] = route or page()
    count = session.count(path)
    freezer.tick(timedelta(hours=3, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == count + 1


async def test_restart_without_budget_reads_all_but_likes(
    hass, session, entry, freezer
):
    freezer.move_to(NOW)
    base = "/tracks/soundcloud:tracks:3"
    session.routes[f"{base}/favoriters"] = page(account(5, 8000))
    session.routes[f"{base}/reposters"] = page(account(6, 9000))
    await start(hass, entry)
    freezer.tick(timedelta(hours=2))
    budget = entry.runtime_data.client.likes_budget
    while budget.left >= 150:
        budget.take()
    await entry.runtime_data.supporters.async_refresh()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(f"{base}/favoriters") == 1
    data = await async_page_data(hass, entry)
    assert (data["sets_loaded"], data["sets_partial"]) == (False, True)
    (person,) = data["people"]
    assert (person["followers"], person["reposted"]) == (9000, ["soundcloud:tracks:3"])
    assert person["liked"] == []
    assert data["sets_expected"] == (NOW + DAY).isoformat()

    # The likes follow as soon as enough old requests no longer count.
    supporters = entry.runtime_data.supporters
    budget = entry.runtime_data.client.likes_budget
    budget._now = lambda: dt_util.utcnow().timestamp()
    old = (NOW - timedelta(hours=20)).timestamp()
    budget._used = [old] * 100 + [NOW.timestamp()] * 200
    supporters._schedule_recheck()
    assert supporters.sets_expected() == NOW + timedelta(hours=4)
    freezer.move_to(NOW + timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(f"{base}/favoriters") == 1
    freezer.move_to(NOW + timedelta(hours=4, minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(f"{base}/favoriters") == 2
    data = await async_page_data(hass, entry)
    assert data["sets_loaded"]
    assert {p["followers"] for p in data["people"]} == {8000, 9000}


async def test_restart_reads_the_sets_again(hass, session, entry, freezer):
    freezer.move_to(NOW)
    path = "/tracks/soundcloud:tracks:3/favoriters"
    session.routes[path] = page(account(5, 8000))
    await start(hass, entry)
    freezer.tick(timedelta(hours=1))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == 2
    data = await async_page_data(hass, entry)
    assert data["sets_loaded"]
    assert [person["followers"] for person in data["people"]] == [8000]


async def test_new_release_reaches_the_page(hass, session, entry, freezer):
    freezer.move_to(NOW)
    session.routes["/tracks/soundcloud:tracks:1/favoriters"] = page(account(1))
    await start(hass, entry)
    counters = entry.runtime_data.counters
    tracks = [track(1), track(2, playback_count=500, favoritings_count=10)]
    path = "/tracks/soundcloud:tracks:4/favoriters"
    session.routes[path] = page(account(1), account(2))
    for step in range(1, 7):
        freezer.tick(timedelta(hours=6))
        new = track(4, playback_count=step * 25, created_at="2026/05/01 09:00:00 +0000")
        session.routes[f"/users/{USER}/tracks"] = page(*tracks, new)
        await counters.async_refresh()
    await entry.runtime_data.supporters.async_refresh()
    data = await async_page_data(hass, entry)
    (release,) = data["releases"]
    assert release["latest"]["day"] == 1
    assert release["latest"]["plays"] == pytest.approx(100, abs=6)
    # The first list of a new track counts, unlike that of an old one.
    assert [row["track"][-1] for row in data["added"]] == ["4", "4"]
