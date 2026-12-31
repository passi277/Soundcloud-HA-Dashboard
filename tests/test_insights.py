"""Tag changes, audience, trends, pairs of tags and playlists."""

from datetime import UTC, datetime, timedelta
import json

import pytest

from custom_components.track_radar.api import Account, FoundPlaylist, FoundTrack
from custom_components.track_radar.api.models import Track
from custom_components.track_radar.audience import places
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.playlists import candidates, judge
from custom_components.track_radar.scene import (
    ABOVE,
    BELOW,
    FALLING,
    RISING,
    TOO_FEW,
    UNCLEAR,
    SceneSettings,
    edit_template,
    evaluate,
    song_key,
)
from custom_components.track_radar.tag_advice import combo_table
from custom_components.track_radar.tag_history import NO_BASELINE, WAITING, TagHistory
from homeassistant.util import dt as dt_util

from .fakes import USER, FakeResponse, account, page, track
from .test_scene import result, state

START = datetime(2026, 6, 1, 12, tzinfo=UTC)
DAY = timedelta(days=1)
SETTINGS = SceneSettings(("Schranz",), 150, 170, 180, ("set",), 15)


# --- before and after -------------------------------------------------------


def own(number, plays, tags="Schranz Hard Techno"):
    return Track.from_api(
        track(number, genre="", tag_list=tags, playback_count=int(plays))
    )


def run(days, *, change_on=30, factor=1.0, everyone=1.0, history=None):
    """Four tracks with 10 plays a day. The first one gets a new tag."""
    history = history or TagHistory()
    plays = [1000.0] * 4
    for day in range(days + 1):
        changed = day >= change_on
        tracks = [
            own(
                i,
                plays[i],
                'Schranz "Hard Techno"'
                if i == 0 and changed
                else "Schranz Hard Techno",
            )
            for i in range(4)
        ]
        now = START + day * DAY
        history.record(tracks, now)
        for i in range(4):
            rate = 10 + i
            if changed:
                rate *= everyone * (factor if i == 0 else 1 + i / 100)
            plays[i] += rate
    return history, tracks, now


def test_change_is_compared_with_the_other_tracks():
    history, tracks, now = run(70, factor=3)
    (row,) = history.report(tracks, now)
    assert row["added"] == ["Hard Techno"]
    assert row["removed"] == ["Hard", "Techno"]
    assert row["before"] == pytest.approx(10, abs=0.2)
    assert row["after"] == pytest.approx(30, abs=0.5)
    assert row["ratio"] == pytest.approx(3, abs=0.1)
    assert (row["controls"], row["status"], row["days"]) == (3, ABOVE, 28)
    assert row["final"]


def test_what_happens_to_all_tracks_is_no_effect():
    history, tracks, now = run(70, everyone=3, factor=1.02)
    (row,) = history.report(tracks, now)
    assert row["ratio"] == pytest.approx(3, abs=0.2)
    assert row["others"] == pytest.approx(3, abs=0.2)
    assert row["status"] == UNCLEAR
    history, tracks, now = run(70, everyone=3, factor=0.3)
    assert history.report(tracks, now)[0]["status"] == BELOW


def test_change_needs_time_on_both_sides():
    history, tracks, now = run(33)
    assert history.report(tracks, now)[0]["status"] == WAITING
    history, tracks, now = run(40, change_on=4)
    assert history.report(tracks, now)[0]["status"] == NO_BASELINE
    assert history.baseline_ready(tracks) == START + 7 * DAY


def test_history_survives_storage_and_forgets():
    history, tracks, now = run(70, factor=3)
    stored = json.loads(json.dumps(history.as_dict()))
    assert TagHistory(stored).report(tracks, now) == history.report(tracks, now)
    # Nothing new within the same day.
    assert not history.record(tracks, now + timedelta(hours=2))
    later = now + 300 * DAY
    history.record(tracks[1:], later)
    assert tracks[0].urn not in history.as_dict()["tracks"]
    assert history.report(tracks, later) == []


def test_correction_within_a_day_is_one_change():
    history = TagHistory()
    history.record([own(1, 10, "One Two")], START)
    history.record([own(1, 10, "One Typo")], START + 9 * DAY)
    history.record([own(1, 10, "One Three")], START + 9.2 * DAY)
    (row,) = history.report([own(1, 10, "One Three")], START + 10 * DAY)
    assert (row["added"], row["removed"]) == (["Three"], ["Two"])
    # Undone on the same day, and case does not matter.
    history.record([own(1, 10, "one TWO")], START + 9.3 * DAY)
    assert history.report([own(1, 10, "one TWO")], START + 10 * DAY) == []


def test_hidden_plays_and_few_controls():
    history = TagHistory()
    hidden = Track.from_api(track(1, reveal_stats=False))
    history.record([hidden], START)
    assert history.baseline_ready([hidden]) is None
    history = TagHistory()
    for day in range(40):
        tags = "One" if day < 20 else "Two"
        tracks = [own(1, 1000 + 10 * day, tags)]
        history.record(tracks, START + day * DAY)
    (row,) = history.report(tracks, START + 39 * DAY)
    assert row["status"] == TOO_FEW


# --- audience ---------------------------------------------------------------


def person(number, city, country="Demoland"):
    return Account.from_api(account(number, city=city, country=country))


def test_places_count_everybody_once():
    followers = [person(i, "Musterstadt") for i in range(4)] + [person(9, None)]
    supporters = [person(3, "musterstadt "), person(4, "Kleindorf"), person(5, "")]
    found = places(followers, supporters)
    assert found["people"] == 7
    assert found["cities"] == [
        {"place": "Musterstadt", "people": 4, "followers": 4, "supporters": 1}
    ]
    # Fewer than three people are not named.
    assert "Kleindorf" not in json.dumps(found)
    assert found["countries"][0]["people"] == 7


# --- scene ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "song"),
    [
        ("Demo Act - Demo Song (Invented Edit) [FREE DL]", "Demo Act - Demo Song"),
        ("Demo Act – Demo Song feat. Nobody (Schranz Remix)", "Demo Act - Demo Song"),
        ("Demo Act - Demo Song", None),
        ("Demo Song Edit", None),
        ("One - Two - Three (Edit)", None),
    ],
)
def test_edit_template(title, song):
    assert edit_template(title) == song


def test_trends():
    items = []
    for i in range(80):
        recent = i < 40
        tags = ["Schranz", "New" if recent else "Old"]
        title = "Demo Act - Demo Song (My Edit)" if i % 20 == 0 else f"Own {i}"
        items.append(
            result(i, i, tags=tags, age=30 if recent else 100, title=title, bpm=80)
        )
    report = evaluate([FoundTrack.from_api(i) for i in items], SETTINGS, USER, NOW, UTC)
    trends = report["trends"]
    assert {r["tag"]: r["status"] for r in trends["tags"]} == {
        "New": RISING,
        "Old": FALLING,
    }
    assert trends["tags"][0]["recent"] in (0, 100)
    assert [m["artists"] for m in trends["months"]] == [40, 40]
    # Half the tempo is shown as the full one.
    assert trends["months"][0]["bpm"]["value"] == 160
    (row,) = trends["templates"]
    assert (row["song"], row["artists"], row["recent"], row["status"]) == (
        "Demo Act - Demo Song",
        4,
        2,
        "too_little_data",
    )
    assert [row["song"] for row in trends["originals"]] == ["Demo Act"]


def test_song_key():
    assert song_key("Demo Act - Demo Song") == song_key("démo song - DEMO'ACT")
    assert song_key("Demo Act - Demo Song") != song_key("Demo Act - Other")


NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def test_combos_beat_their_parts():
    items = []
    for i in range(240):
        tags = ["Schranz"]
        tags += ["Left"] if i % 2 else []
        tags += ["Right"] if i % 3 == 0 else []
        both = i % 2 and i % 3 == 0
        plays = (4000 if both else 1000) + i
        items.append(
            result(i, i, tags=tags, playback_count=plays, followers=500 + i % 7)
        )
    report = evaluate([FoundTrack.from_api(i) for i in items], SETTINGS, USER, NOW, UTC)
    (combo,) = report["combos"]
    assert set(combo["tags"]) == {"Left", "Right"}
    assert combo["ratio"] > 2
    (row,) = combo_table(report, [own(1, 1, "Left Right"), own(2, 1, "Left")])
    assert row["own_tracks"] == 1
    assert "keys" not in row


# --- playlists --------------------------------------------------------------


def playlist(number, **changes):
    return {
        "kind": "playlist",
        "urn": f"soundcloud:playlists:{number}",
        "title": f"Invented Playlist {number}",
        "permalink_url": f"https://soundcloud.com/invented/sets/{number}",
        "user_urn": "soundcloud:users:999",
        "track_count": 20,
        "likes_count": number,
        "last_modified": "2026/11/20 10:00:00 +0000",
        **changes,
    }


def test_candidates():
    items = [
        playlist(1),
        playlist(2),
        playlist(3, user_urn=USER),
        playlist(4, playlist_type="album"),
        playlist(5, track_count=3),
        playlist(6, last_modified="2025/01/20 10:00:00 +0000"),
        playlist(7, last_modified=None, user_urn=None),
    ]
    found = candidates([FoundPlaylist.from_api(i) for i in items], USER, NOW, 2)
    assert [p.title[-1] for p in found] == ["7", "2"]


def test_judge():
    listed = FoundPlaylist.from_api(playlist(1))

    def match(items, complete=True):
        found = [FoundTrack.from_api(i) for i in items]
        return judge(listed, found, complete, [SETTINGS], USER)

    good = [result(i, i) for i in range(6)]
    other = [result(10 + i, 10 + i, genre="Jazz", tags=("Jazz",)) for i in range(6)]
    assert match(good + other).as_row() == {
        "title": "Invented Playlist 1",
        "url": "https://soundcloud.com/invented/sets/1",
        "likes": 1,
        "tracks": 20,
        "fit": 50,
        "updated": "2026-11-20",
        "own_tracks": 0,
    }
    assert match(other) is None
    assert match([result(i, 1) for i in range(6)]) is None
    assert match([]) is None

    # An own upload counts once, and makes any playlist worth showing.
    own = result(50, 50, user={"urn": USER, "username": "x", "followers_count": 1})
    found = match([*good, own, own], complete=False)
    assert found.own == ("soundcloud:tracks:1050",)
    assert found.suits
    assert not found.complete
    assert not match([*other, own]).suits


# --- in Home Assistant ------------------------------------------------------


async def test_sensors(hass, hass_storage, session, entry):
    session.routes[f"/users/{USER}/followers"] = page(
        account(1, 9000, city="Musterstadt", country="Demoland"),
        account(2, 10, city="Musterstadt", country="Demoland"),
        account(3, 10, city="Musterstadt"),
    )
    session.routes["/playlists"] = page(
        *(playlist(n, last_modified=None) for n in (1, 2, 3))
    )
    session.routes["/playlists/soundcloud:playlists:1/tracks"] = page(
        *(result(i, i) for i in range(6))
    )
    session.routes["/playlists/soundcloud:playlists:2/tracks"] = FakeResponse(404)
    # The own track is only on the second page of this one.
    third = "/playlists/soundcloud:playlists:3/tracks"
    mine = result(1, 1, user={"urn": USER, "username": "x", "followers_count": 1})
    session.routes[third] = page(
        result(2, 2), next_href=f"https://api.soundcloud.com{third}/more"
    )
    session.routes[f"{third}/more"] = page(mine)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    # Playlists that do not suit are on the page only when an own track is in them.
    data = await async_page_data(hass, entry)
    assert [(p["own_tracks"], p["suits"]) for p in data["playlists"]] == [
        (0, True),
        (1, False),
    ]

    known = state(hass, "known_followers")
    assert known.state == "1"
    assert known.attributes["rows"][0]["name"] == "Invented Account 1"
    assert state(hass, "places").attributes["rows"][0]["people"] == 3
    assert state(hass, "playlists").state == "1"
    changes = state(hass, "tag_changes")
    assert changes.state == "0"
    ready = datetime.fromisoformat(changes.attributes["ready_from"])
    assert timedelta(days=6) < ready - dt_util.utcnow() <= timedelta(days=7)
    for key in ("known_followers", "places", "playlists", "tag_changes"):
        assert "rows" in state(hass, key).state_info["unrecorded_attributes"]

    # Names of others are nowhere in the storage and not in the diagnostics.
    ours = {k: v for k, v in hass_storage.items() if k.startswith(DOMAIN)}
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    for text in (json.dumps(ours), json.dumps(diagnostics)):
        for private in ("Invented", "Musterstadt", "Demoland"):
            assert private not in text
    assert diagnostics["playlists"]["found"] == 1

    history = f"{DOMAIN}.{entry.entry_id}.history"
    assert history in hass_storage
    session.routes[f"/users/{USER}/tracks"] = page(track(1, tag_list="Changed"))
    await entry.runtime_data.counters.async_refresh()
    await hass.async_block_till_done()
    (row,) = state(hass, "tag_changes").attributes["rows"]
    assert row["added"] == ["Changed"]
    assert row["status"] == NO_BASELINE

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert history not in hass_storage


async def test_failing_extras_do_not_stop_the_rest(hass, session, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, "known_followers").state == "unknown"
    assert state(hass, "playlists").state == "unavailable"
    assert state(hass, "known_supporters").state == "0"
