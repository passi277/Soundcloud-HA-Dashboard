"""Own tracks on YouTube."""

from datetime import date, timedelta
import json

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.api import (
    ApiError,
    AuthError,
    NotFoundError,
    RateLimitedError,
)
from custom_components.track_radar.api.youtube import (
    MAX_SEARCHES,
    CommentsDisabledError,
    QuotaError,
    YouTubeClient,
    normalize_channel,
)
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.page import async_page_data
from custom_components.track_radar.played import TRACKLIST, Mention
from custom_components.track_radar.youtube_log import YouTubeLog
from homeassistant.data_entry_flow import FlowResultType

from .fakes import FakeResponse, FakeSession, page, track
from .test_init import TRACKS
from .test_scene import setup

KEY = "invented-key"
ONE = "soundcloud:tracks:1"
ROOT = "/youtube/v3"
CHANNEL = "UC" + "a" * 22
OTHER = "UC" + "b" * 22
DAY = date(2026, 1, 1)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr("custom_components.track_radar.api.youtube.MIN_INTERVAL", 0)


def answer(*items, **more):
    return FakeResponse(body={"items": list(items), **more})


def failure(status, reason):
    return FakeResponse(status, body={"error": {"errors": [{"reason": reason}]}})


def video(key, description="", **changes):
    return {
        "id": key,
        "snippet": {
            "title": changes.get("title", f"Invented Set {key}"),
            "description": description,
            "channelId": changes.get("channel_id", OTHER),
            "channelTitle": changes.get("channel", "Invented Stage"),
            "publishedAt": "2026-01-02T03:04:05Z",
        },
        "contentDetails": {"duration": changes.get("duration", "PT1H30M5S")},
        "statistics": {"viewCount": "1234"},
    }


def thread(key, video_id, text, *replies, total=None):
    def one(key, text):
        return {"id": key, "snippet": {"textDisplay": text, "authorDisplayName": "X"}}

    return {
        "snippet": {
            "videoId": video_id,
            "topLevelComment": one(key, text),
            "totalReplyCount": len(replies) if total is None else total,
        },
        "replies": {"comments": [one(f"{key}.{i}", r) for i, r in enumerate(replies)]},
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("@demo", "@demo"),
        (" demo ", "@demo"),
        ("https://www.youtube.com/@demo/videos", "@demo"),
        ("youtube.com/@demo", "@demo"),
        (f"https://youtube.com/channel/{CHANNEL}", CHANNEL),
        (CHANNEL, CHANNEL),
        ("https://www.youtube.com/watch?v=1", None),
        ("https://example.com/@demo", None),
        ("https://www.youtube.com/channel", None),
        ("a b", None),
        ("", None),
    ],
)
def test_channel_names(value, expected):
    assert normalize_channel(value) == expected


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (failure(400, "keyInvalid"), AuthError),
        (
            FakeResponse(
                400, body={"error": {"details": [{"reason": "API_KEY_INVALID"}]}}
            ),
            AuthError,
        ),
        (failure(403, "accessNotConfigured"), AuthError),
        (failure(403, "quotaExceeded"), RateLimitedError),
        (failure(403, "commentsDisabled"), CommentsDisabledError),
        (FakeResponse(302, headers={"Location": "https://example.com"}), ApiError),
        (FakeResponse(500), ApiError),
        (answer(), NotFoundError),
    ],
)
async def test_errors(response, error):
    session = FakeSession()
    session.routes[f"{ROOT}/channels"] = response
    with pytest.raises(ApiError) as caught:
        await YouTubeClient(session, KEY).async_get_channel("@demo")
    assert caught.type is error
    assert KEY not in str(caught.value)
    # One try only, and the key is not in the address.
    ((url, headers),) = session.gets
    assert url.host == "youtube.googleapis.com"
    assert KEY not in str(url)
    assert headers["X-Goog-Api-Key"] == KEY


async def test_stays_below_the_free_limit():
    session = FakeSession()
    session.routes[f"{ROOT}/search"] = answer()
    client = YouTubeClient(session, KEY)
    for _ in range(MAX_SEARCHES):
        await client.async_search("demo")
    with pytest.raises(QuotaError):
        await client.async_search("demo")
    assert len(session.gets) == MAX_SEARCHES
    again = YouTubeClient(session, KEY, searches=client.searches.used)
    with pytest.raises(QuotaError):
        await again.async_search("demo")


def test_log_forgets_what_was_not_confirmed():
    log = YouTubeLog()
    for key, comment in (("a", None), ("b", "c1"), ("c", "c2")):
        log.add(key, [Mention(ONE, True, None, comment)], TRACKLIST)
        log.fresh[key] = DAY.isoformat()
    log.confirm({"c1"}, DAY)
    assert set(log.hits) == {"a", "b"}
    log.note_channel(CHANNEL, DAY)
    log.videos["a"] = DAY.isoformat()
    log.chosen["@demo"] = [CHANNEL, None, DAY.isoformat()]
    # What still exists stays as long as it is confirmed.
    log.confirm({"c1"}, DAY + timedelta(days=20))
    log.purge(DAY + timedelta(days=30), ["@demo"])
    assert set(log.hits) == {"a", "b"}
    assert not log.videos
    assert not log.channels
    assert not log.chosen
    log.purge(DAY + timedelta(days=50), [])
    assert not log.hits
    assert not log.fresh


@pytest.fixture
def tube(hass, session, entry):
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, "youtube_key": KEY},
        options={"youtube_channels": ["@demo", "@gone"]},
    )
    session.routes[TRACKS] = page(track(1, "Muster - Nachtzug"), track(2, "Muster - B"))
    videos = {
        item["id"]: item
        for item in (
            video("up1", "00:00 Intro\n12:34 Muster - Nachtzug", channel_id=CHANNEL),
            video("up2", "Muster - Nachtzug", channel="Muster"),
            video("up3", "Muster", title="Muster - Nachtzug", duration="PT5M"),
            video("com", channel_id=CHANNEL),
            video("sea"),
            video("far"),
        )
    }

    def channels(url):
        if url.query.get("forHandle") == "@gone":
            return answer()
        return answer(
            {
                "id": CHANNEL,
                "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}},
            }
        )

    def threads(url):
        if url.query["allThreadsRelatedToChannelId"] == CHANNEL:
            return answer(
                thread("t1", "com", "Track ID 45:20?", "secret: Muster - Nachtzug"),
                thread("t2", "com", "nothing"),
            )
        return answer(thread("t3", "far", "Muster set when"))

    session.routes |= {
        f"{ROOT}/channels": channels,
        f"{ROOT}/commentThreads": threads,
        f"{ROOT}/playlistItems": answer(
            *({"contentDetails": {"videoId": key}} for key in ("up1", "up2", "up3"))
        ),
        f"{ROOT}/search": answer({"id": {"videoId": "sea"}}),
        f"{ROOT}/videos": lambda url: answer(
            *(videos[key] for key in url.query["id"].split(",") if key in videos)
        ),
        f"{ROOT}/comments": lambda url: answer(
            *({"id": key} for key in url.query["id"].split(","))
        ),
    }
    return videos


async def test_finds_and_stores(hass, hass_storage, session, entry, tube):
    await setup(hass, entry)
    found = (await async_page_data(hass, entry))["youtube"]
    assert found["problem"] is None
    assert found["missing"] == ["@gone"]
    rows = {row["url"][-3:]: row for row in found["rows"]}
    assert rows.keys() == {"up1", "com", "far"}
    assert rows["up1"]["tracks"][0] == {
        "id": ONE,
        "sure": True,
        "source": "tracklist",
        "at": 754,
        "comment": None,
    }
    # The time comes from the question that was answered.
    assert rows["com"]["tracks"][0]["at"] == 2720
    assert rows["com"]["tracks"][0]["comment"] == "t1.0"
    assert not rows["far"]["sure"]
    # All of it is told once, and stays told.
    told = set(hass_storage[f"{DOMAIN}.{entry.entry_id}.youtube"]["data"]["told"])
    assert {key.split("|")[0][-3:] for key in told} == {"up1", "com", "far"}
    stored = json.dumps(hass_storage[f"{DOMAIN}.{entry.entry_id}.youtube"])
    for private in ("Invented", "secret", "Track ID", KEY):
        assert private not in stored
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["youtube"]["found"] == 3
    assert KEY not in json.dumps(diagnostics)
    # The token of one service never goes to the other.
    for url, headers in session.gets:
        assert ("Authorization" in headers) == (url.host == "api.soundcloud.com")
        assert ("X-Goog-Api-Key" in headers) == (url.host == "youtube.googleapis.com")


async def test_restart_and_deleted_video(hass, session, entry, freezer, tube):
    await setup(hass, entry)
    searches = session.count(f"{ROOT}/search")
    freezer.tick(timedelta(hours=2))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    youtube = entry.runtime_data.youtube
    assert len(youtube.data) == 3
    assert session.count(f"{ROOT}/search") == searches
    assert youtube.used["searches_24h"] == searches

    del tube["up1"]
    session.routes[f"{ROOT}/comments"] = answer()
    freezer.tick(timedelta(hours=22, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert youtube.data == []
    assert not youtube.log.hits


async def test_limit_is_reported(hass, session, entry, tube):
    session.routes[f"{ROOT}/search"] = failure(403, "quotaExceeded")
    await setup(hass, entry)
    found = (await async_page_data(hass, entry))["youtube"]
    assert (found["rows"], found["problem"]) == (None, "limit")
    assert entry.runtime_data.played.last_update_success
    # What was found before the limit is not lost.
    assert "up1" in entry.runtime_data.youtube.log.hits


async def options(hass, entry, **changes):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    fields = {str(key) for key in flow["data_schema"].schema}
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "update_hours": 6,
            "max_track_minutes": 15,
            "known_followers": 5000,
            "superfan_tracks": 2,
            "retention_days": 90,
            **changes,
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return result, fields


async def test_options(hass, hass_storage, session, entry, tube):
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != "youtube_key"}
    )
    await setup(hass, entry)
    assert entry.runtime_data.youtube is None
    assert (await async_page_data(hass, entry))["youtube"] is None

    result, fields = await options(hass, entry, youtube_channels=["a b"])
    assert result["errors"] == {"youtube_channels": "invalid_channel"}
    assert "youtube_remove" not in fields

    working = session.routes[f"{ROOT}/channels"]
    session.routes[f"{ROOT}/channels"] = failure(400, "keyInvalid")
    result, _ = await options(hass, entry, youtube_key=KEY)
    assert result["errors"] == {"youtube_key": "youtube_key_rejected"}
    assert KEY not in str([key.description for key in result["data_schema"].schema])

    session.routes[f"{ROOT}/channels"] = working
    await options(hass, entry)
    data = entry.runtime_data
    result, _ = await options(
        hass, entry, youtube_key=f" {KEY} ", youtube_channels=["demo", "@demo"]
    )
    # A reload would interrupt the searches at SoundCloud.
    assert entry.runtime_data is data
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data["youtube_key"] == KEY
    assert entry.options["youtube_channels"] == ["@demo"]
    assert KEY not in str(entry.options)
    assert entry.runtime_data.youtube.data
    key = f"{DOMAIN}.{entry.entry_id}.youtube"
    assert key in hass_storage

    # An empty field keeps the key, and removing it deletes what was stored.
    _, fields = await options(hass, entry, youtube_channels=["@demo"])
    assert "youtube_remove" in fields
    assert entry.data["youtube_key"] == KEY
    await options(hass, entry, youtube_channels=["@demo"], youtube_remove=True)
    assert "youtube_key" not in entry.data
    assert entry.runtime_data.youtube is None
    assert key not in hass_storage
    assert entry.runtime_data is data
    # Everything else still needs one.
    await options(hass, entry, retention_days=30)
    assert entry.runtime_data is not data


async def test_follows_questions_once(hass, session, entry, freezer, tube):
    threads = [
        thread("q1", "com", "What track is at 10:00?", "no idea", total=9),
        thread("q2", "com", "great set", "yes", total=9),
    ]
    session.routes[f"{ROOT}/commentThreads"] = lambda url: (
        answer(*threads)
        if url.query["searchTerms"] == "id"
        and url.query["allThreadsRelatedToChannelId"] == CHANNEL
        else answer()
    )
    parents = []

    def comments(url):
        if "parentId" not in url.query:
            return answer(*({"id": key} for key in url.query["id"].split(",")))
        parents.append(url.query["parentId"])
        text = {"textDisplay": "Muster - Nachtzug"}
        return answer({"id": "q1.8", "snippet": text})

    session.routes[f"{ROOT}/comments"] = comments
    await setup(hass, entry)
    assert parents == ["q1"]
    youtube = entry.runtime_data.youtube
    (hit,) = youtube.log.hits["com"]
    assert (hit["position"], hit["comment"]) == (600_000, "q1.8")
    assert (await async_page_data(hass, entry))["youtube"]["comments"] == 5

    async def next_day():
        freezer.tick(timedelta(days=1, minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    await next_day()
    assert parents == ["q1"]
    # New replies are read.
    threads[0]["snippet"]["totalReplyCount"] = 10
    await next_day()
    assert parents == ["q1", "q1"]


async def test_channels_without_comments(hass, session, entry, tube):
    session.routes[f"{ROOT}/commentThreads"] = failure(403, "commentsDisabled")
    await setup(hass, entry)
    found = (await async_page_data(hass, entry))["youtube"]
    assert found["closed"] == ["@demo"]
    assert found["closed_found"] == 1
    assert found["comments"] == 0
    assert found["problem"] is None


def test_a_new_version_searches_again():
    log = YouTubeLog()
    log.last_run = "2026-01-01T00:00:00+00:00"
    log.channels[CHANNEL] = [DAY.isoformat(), DAY.isoformat()]
    state = log.as_dict()
    assert YouTubeLog(state).last_run
    old = YouTubeLog(state | {"version": 1})
    assert old.last_run is None
    assert old.next_channels(9, DAY) == [CHANNEL]
