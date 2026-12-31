from datetime import UTC, datetime, timedelta
import json
import math
import random

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.track_radar.api import FoundTrack, RadarClient, TokenManager
from custom_components.track_radar.api.models import Track
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.scene import (
    ABOVE,
    BELOW,
    DIFFERENT,
    UNCLEAR,
    SceneSettings,
    evaluate,
    fit,
    median_interval,
    niches,
    parse_time,
    share_interval,
)
from custom_components.track_radar.sensor import _tag_check
from custom_components.track_radar.tag_advice import advise, split_tags, tag_table
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fakes import CLIENT_ID, CLIENT_SECRET, USER, FakeResponse, page, track

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
SETTINGS = SceneSettings(("Schranz",), 150, 170, 180, ("set",), 15)


def quote(tags):
    return " ".join(f'"{tag}"' for tag in tags)


def result(number, artist, *, tags=("Schranz",), age=60.0, now=NOW, **changes):
    """Build an invented search result."""
    data = track(
        1000 + number,
        genre="Schranz",
        tag_list=quote(tags),
        bpm=160,
        created_at=(now - timedelta(days=age)).strftime("%Y/%m/%d %H:%M:%S +0000"),
        user={
            "urn": f"soundcloud:users:5{artist}",
            "username": "Invented Scene Artist",
            "followers_count": 1000,
        },
    )
    followers = changes.pop("followers", None)
    if "followers" in changes or followers is not None:
        data["user"]["followers_count"] = followers
    return data | changes


def scene(now=NOW, artists=60, per_artist=4):
    """Plays follow a known formula. "Strong" doubles them, "Weak" halves them."""
    rng = random.Random(7)
    items = []
    for artist in range(artists):
        followers = round(100 * 1.07**artist)
        for index in range(per_artist):
            number = artist * per_artist + index
            tags = ["Schranz", "Techno"]
            factor = math.exp(rng.gauss(0, 0.25))
            if artist % 4 == 0:
                tags.append("Strong")
                factor *= 2
            if artist % 4 == 1:
                tags.append("Weak")
                factor /= 2
            if artist % 4 >= 2:
                tags.append("Hard Techno")
            if artist < 5:
                tags.append("Rare Name")
            age = 20 + (number * 37) % 150
            items.append(
                result(
                    number,
                    artist,
                    tags=tags,
                    age=age,
                    now=now,
                    followers=followers,
                    playback_count=round(3 * followers**0.8 * age**0.3 * factor),
                    bpm=None if index == 0 else 160,
                )
            )
    return items


def report_for(items, settings=SETTINGS):
    return evaluate(
        [FoundTrack.from_api(item) for item in items], settings, USER, NOW, UTC
    )


def row(report, tag):
    return next(row for row in report["tags"] if row["tag"] == tag)


# --- statistics -------------------------------------------------------------


def test_fit_finds_known_coefficients():
    rows = [[1.0, x, z] for x in range(5) for z in (1.0, 4.0, 9.0)]
    values = [2 + 0.5 * x - 3 * z for _, x, z in rows]
    assert fit(rows, values, [1.0] * len(rows)) == pytest.approx([2, 0.5, -3])
    # A constant column must not crash.
    assert fit([[1.0, 2.0]] * 3, [4.0] * 3, [1.0] * 3)


def test_median_interval_matches_the_published_table():
    # Ranks from the sign test: n=8 gives 1 and 8, n=10 gives 2 and 9.
    assert median_interval(range(1, 6)) is None
    assert median_interval(range(1, 9)) == (1, 8)
    assert median_interval(range(1, 11)) == (2, 9)
    assert median_interval(range(1, 21)) == (6, 15)
    assert median_interval([]) is None


def test_share_interval():
    assert share_interval(5, 10) == pytest.approx((0.2366, 0.7634), abs=1e-3)
    assert share_interval(0, 10)[0] == 0


def test_parse_time():
    assert parse_time("2026/01/15 15:40:49 +0000") == parse_time("2026-01-15T15:40:49Z")
    assert parse_time(None) is None
    assert parse_time("yesterday") is None


def test_known_result():
    report = report_for(scene())
    strong, weak, common = (row(report, t) for t in ("Strong", "Weak", "Schranz"))
    # The typical track has neither tag. The model is fitted to all of them.
    assert strong["status"] == ABOVE
    assert strong["ratio"] == pytest.approx(2, rel=0.25)
    assert strong["low"] <= strong["ratio"] <= strong["high"]
    assert weak["status"] == BELOW
    assert weak["ratio"] == pytest.approx(0.5, rel=0.25)
    assert common["status"] == UNCLEAR
    assert common["ratio"] == pytest.approx(1, abs=0.1)
    assert (strong["tracks"], strong["artists"], strong["share"]) == (60, 15, 0.25)
    assert strong["good_share"] > strong["share"]
    assert strong["without_bpm"] == 15
    # A quarter of the artists use it, so it is no niche.
    assert niches(report) == []


def test_niches_are_rare_and_clearly_better():
    tags = [
        {"tag": "Rare", "status": ABOVE, "share": 0.02, "low": 1.1},
        {"tag": "Limit", "status": ABOVE, "share": 0.05, "low": 1.3},
        {"tag": "Common", "status": ABOVE, "share": 0.06, "low": 1.5},
        {"tag": "Unsure", "status": UNCLEAR, "share": 0.02, "low": 0.9},
    ]
    assert [r["tag"] for r in niches({"tags": tags})] == ["Limit", "Rare"]
    assert niches({"tags": []}) == []


def test_tag_check_keeps_clear_results_and_own_tags():
    def tag(name, status):
        return {"key": name, "tag": name, "status": status}

    tags = [tag(f"common {i}", UNCLEAR) for i in range(40)]
    tags += [tag("mine", UNCLEAR), tag("weak", BELOW), tag("strong", ABOVE)]
    own = Track.from_api({**scene()[0], "genre": "", "tag_list": "mine"})
    rows = _tag_check({"tags": tags}, [own])
    assert [r["tag"] for r in rows[:4]] == ["weak", "strong", "mine", "common 0"]
    assert len(rows) == 25


def test_bigger_and_older_is_not_better():
    items = scene()
    for item in items:
        # All big artists share a tag, but they only have their usual plays.
        if item["user"]["followers_count"] > 1500:
            item["tag_list"] += ' "Big Room"'
    assert row(report_for(items), "Big Room")["status"] == UNCLEAR


def test_rare_tags_and_names_do_not_appear():
    text = json.dumps(report_for(scene()))
    for private in ("Rare", "rare", "Invented", "soundcloud", "Demo"):
        assert private not in text


def test_one_artist_cannot_dominate():
    items = scene()
    flood = [
        result(5000 + n, 999, tags=["Schranz", "Techno", "Spam"], playback_count=10**7)
        for n in range(300)
    ]
    report = report_for(items + flood)
    assert not [r for r in report["tags"] if r["tag"] == "Spam"]
    assert row(report, "Techno")["ratio"] == pytest.approx(1, abs=0.1)
    assert row(report, "Strong")["status"] == ABOVE


def test_every_track_is_accounted_for():
    extra = [
        result(1, 1),
        result(1, 1),
        result(2, 2, bpm=None),
        result(3, 3, bpm=80),
        result(4, 4, bpm=128),
        result(5, 5, title="Invented Live Set"),
        result(6, 6, duration=3_600_000),
        result(7, 7, age=5),
        result(8, 8, age=400),
        result(9, 9, reveal_stats=False),
        result(10, 10, user={"urn": "soundcloud:users:77"}),
        result(11, 11, genre="House", tags=["Deep House"]),
        result(12, 12, user={"urn": USER, "followers_count": 5}),
        result(13, 13, genre="", tags=["#hard-schranz"]),
    ]
    report = report_for(extra)
    assert report["sample"] == {
        "found": 13,
        "used": 4,
        "with_bpm": 3,
        "without_bpm": 1,
        "other_bpm": 1,
        "sets": 2,
        "hidden_numbers": 2,
        "too_new": 1,
        "other_genre": 1,
        "outside_period": 1,
        "own": 1,
        "artists": 4,
    }
    assert report["enough_data"] is False
    assert report["tags"] == []
    assert report_for([])["sample"]["found"] == 0


def test_comparison_group():
    items = []
    for artist in range(48):
        top = artist % 4 == 0
        for index in range(3):
            number = artist * 3 + index
            items.append(
                result(
                    number,
                    artist,
                    title="Invented [FREE DL]" if top else "Invented",
                    tags=["Schranz"] + [f"T{n}" for n in range(9 if top else 2)],
                    age=30 + number % 60,
                    followers=400 + artist * 20,
                    playback_count=(3000 if top else 1000) + number,
                )
            )
    # Too big for the group.
    items += [result(900 + n, 900 + n, followers=90_000) for n in range(10)]
    peers = report_for(items)["peers"]
    assert (peers["artists"], peers["top_artists"], peers["tracks"]) == (48, 12, 144)
    features = {f["feature"]: f for f in peers["features"]}
    assert features["free_download"]["status"] == DIFFERENT
    assert features["free_download"]["top"]["value"] == 100
    assert features["tag_count"]["top"]["value"] == 10
    assert features["tag_count"]["rest"]["value"] == 3
    assert features["minutes"]["status"] == UNCLEAR
    assert peers["tags"][0]["feature"] in {f"T{n}" for n in range(2, 9)}
    assert len(peers["weekdays"]) == 7


# --- advice -----------------------------------------------------------------


def own(tags, genre="Schranz"):
    return Track.from_api(track(1, tag_list=quote(tags), genre=genre))


def test_split_tags():
    known = {r["key"]: r for r in report_for(scene())["tags"]}
    (mistake,) = split_tags(own(["Schranz", "Hard", "Techno"]), known)
    assert mistake == {"found": ["Hard", "Techno"], "suggestion": "Hard Techno"}
    # Two different spellings on purpose, and nothing to join.
    assert not split_tags(own(["Hard Techno", "Hardtechno"]), known)
    assert not split_tags(own(["Hard Techno", "Hard", "Techno"]), known)
    assert not split_tags(own(["Techno", "Hard"]), known)
    # Also without a report.
    assert split_tags(own(["Hard", "Techno"]), {})


def test_split_tags_ignores_words_that_work_alone():
    known = {"schranz techno": {"tracks": 20, "single_words": 90, "tag": "x"}}
    assert not split_tags(own(["Schranz", "Techno"]), known)


def test_suggestions():
    report = report_for(scene())
    (advice,) = advise(report, [own(["Weak", "Hard", "Techno", "My Own Tag"])])
    tags = {tag["tag"]: tag for tag in advice["tags"]}
    assert advice["tags"][0]["tag"] == "Hard Techno"
    assert tags["Hard Techno"]["reason"] == "joined"
    assert tags["Strong"]["reason"] == ABOVE
    assert tags["My Own Tag"]["reason"] == "keep_unproven"
    assert "Hard" not in tags
    assert "Weak" not in tags
    # The genre counts as present.
    assert "Schranz" not in tags
    assert [tag["tag"] for tag in advice["review"]] == ["Weak"]
    # Honest instead of padded: the invented scene has too few tags.
    assert advice["enough"] is False


def test_suggestions_are_the_five_best():
    items = scene()
    for index, item in enumerate(items):
        if index // 4 % 5 < 3:
            item["tag_list"] += " " + quote(f"Extra {n}" for n in range(12))
    report = report_for(items)
    (advice,) = advise(report, [own([f"Mine {n}" for n in range(20)])])
    assert len(advice["tags"]) == 5
    assert "Strong" in [tag["tag"] for tag in advice["tags"]]
    assert advice["enough"] is True
    assert row({"tags": tag_table(report, [own(["strong"])])}, "Strong")["own_tracks"]


# --- search -----------------------------------------------------------------


async def test_search_request(session):
    session.routes["/tracks"] = page(result(1, 1), {"kind": "track"})
    client = RadarClient(
        session, TokenManager(session, CLIENT_ID, CLIENT_SECRET, state=None)
    )
    listing = await client.async_search_tracks(
        "tags", "Hard Techno", NOW - timedelta(days=7), NOW
    )
    assert listing.complete
    assert len(listing.items) == 1
    query = session.gets[0][0].query
    assert query["tags"] == "Hard Techno"
    assert query["created_at[from]"] == "2026-11-24 12:00:00"
    assert query["created_at[to]"] == "2026-12-01 12:00:00"
    # A filter in the request would silently drop tracks without a value.
    assert not [key for key in query if key.startswith("bpm")]


# --- Home Assistant ---------------------------------------------------------


async def setup(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def state(hass, key):
    return hass.states.get(
        er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{USER}_{key}")
    )


def serve(session, items):
    """Answer searches like the API, filtered by the requested period."""

    def answer(url):
        if "created_at[from]" not in url.query:
            return page()
        start, end = (
            datetime.strptime(url.query[f"created_at[{key}]"], "%Y-%m-%d %H:%M:%S")
            for key in ("from", "to")
        )
        return page(
            *(
                item
                for item in items
                if start <= parse_time(item["created_at"]).replace(tzinfo=None) <= end
            )
        )

    session.routes["/tracks"] = answer


def searches(session):
    """Count the searches for the scene, not those for the own name."""
    return sum(
        url.path == "/tracks" and "created_at[from]" in url.query
        for url, _ in session.gets
    )


async def call(hass, entry, name, **kwargs):
    return await hass.services.async_call(
        DOMAIN, name, {"config_entry_id": entry.entry_id}, blocking=True, **kwargs
    )


async def test_scan(hass, hass_storage, session, entry):
    serve(session, scene(dt_util.utcnow()))
    session.routes[f"/users/{USER}/tracks"] = page(
        track(1, tag_list="Schranz Hard Techno")
    )
    await setup(hass, entry)
    tracks = state(hass, "scene_tracks")
    assert tracks.state == "240"
    assert tracks.attributes["coverage"] == 100
    # 166 days in weeks, once as genre and once as tag, for 13 words.
    assert searches(session) == 48 * 13
    assert int(state(hass, "scene_tags").state) >= 4
    assert state(hass, "niche_tags").state == "0"
    (row_,) = state(hass, "tag_suggestions").attributes["rows"]
    assert row_["track"] == "Demo Track 1"
    (mistake,) = state(hass, "tag_mistakes").attributes["rows"]
    assert mistake["suggestion"] == "Hard Techno"
    for key in ("scene_tracks", "scene_tags", "niche_tags", "tag_suggestions"):
        found = state(hass, key)
        assert set(found.attributes) & {"rows", "peers"}
        assert {"rows", "peers", "sample"} <= set(
            found.state_info["unrecorded_attributes"]
        )

    report = await call(hass, entry, "get_scene_report", return_response=True)
    assert report["sample"]["used"] == 240
    assert report["suggestions"][0]["mistakes"]

    key = f"{DOMAIN}.{entry.entry_id}.scene"
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    for text in (
        json.dumps(hass_storage[key]),
        json.dumps(report["tags"]),
        json.dumps(diagnostics),
    ):
        for private in ("Invented", "soundcloud:", "Rare Name"):
            assert private not in text
    assert "Schranz" not in json.dumps(diagnostics)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert key not in hass_storage


async def test_restart_keeps_report_and_schedule(
    hass, session, entry, freezer: FrozenDateTimeFactory
):
    serve(session, scene(dt_util.utcnow()))
    await setup(hass, entry)
    before = searches(session)
    freezer.tick(timedelta(days=6))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == before
    assert state(hass, "scene_tracks").state == "240"
    freezer.tick(timedelta(days=1, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == 2 * before


async def test_changed_settings_scan_again(hass, session, entry):
    await setup(hass, entry)
    before = searches(session)
    hass.config_entries.async_update_entry(entry, options={"bpm_max": 180})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert searches(session) == 2 * before


async def test_failure_keeps_old_report_and_other_sensors(hass, session, entry):
    serve(session, scene(dt_util.utcnow()))
    await setup(hass, entry)
    session.routes["/tracks"] = FakeResponse(400)
    await call(hass, entry, "scan_scene")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, "scene_tracks").state == "240"
    assert state(hass, "followers").state == "100"
    assert entry.runtime_data.scene.update_interval == timedelta(hours=6)


async def test_first_failure(hass, session, entry):
    session.routes["/tracks"] = FakeResponse(429, headers={"Retry-After": "9000"})
    await setup(hass, entry)
    # A long limit stops the scan at once.
    assert searches(session) == 1
    assert state(hass, "scene_tracks").state == "unavailable"
    assert state(hass, "followers").state == "100"
    with pytest.raises(ServiceValidationError):
        await call(hass, entry, "get_scene_report", return_response=True)


async def test_full_windows_are_split(hass, session, entry):
    def answer(url):
        start, end = (
            datetime.strptime(url.query[f"created_at[{key}]"], "%Y-%m-%d %H:%M:%S")
            for key in ("from", "to")
        )
        endless = end - start > timedelta(days=4)
        return page(
            result(1, 1),
            next_href=str(url.update_query(offset=random.random()))
            if endless
            else None,
        )

    session.routes["/tracks"] = answer
    await setup(hass, entry)
    # Every full week needs 5 pages and then 2 halves.
    main = 2 * (23 * 7 + 5 + 2)
    # The other genres read only half of every week, after one try of 2 pages.
    assert searches(session) == main + 7 * 2 + 12 * 48
    for part in entry.runtime_data.scene.data["genres"].values():
        assert part["coverage"] == 100
        assert 50 <= part["share"] < 55
    assert state(hass, "scene_tracks").attributes["coverage"] == 100


async def test_disabled(hass, session, entry):
    hass.config_entries.async_update_entry(entry, options={"scene_terms": []})
    await setup(hass, entry)
    assert searches(session) == 0
    assert state(hass, "scene_tracks").state == "unknown"
    with pytest.raises(ServiceValidationError):
        await call(hass, entry, "scan_scene")


async def test_options_reject_reversed_bpm(hass, session, entry):
    await setup(hass, entry)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    data = {
        "update_hours": 6,
        "max_track_minutes": 15,
        "known_followers": 5000,
        "superfan_tracks": 2,
        "retention_days": 90,
        "scene_terms": ["Schranz", " "],
        "bpm_min": 170,
        "bpm_max": 150,
        "scene_days": 90,
    }
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], data)
    assert flow["errors"] == {"bpm_max": "invalid_bpm_range"}
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], data | {"bpm_min": 145}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["scene_terms"] == ["Schranz"]
    assert entry.runtime_data.scene.settings.bpm_min == 145
