from datetime import date, timedelta
import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.track_radar.api import (
    Account,
    CommentMark,
    LikesBudget,
    LikesBudgetError,
    RadarClient,
    TokenManager,
)
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.track_radar.hotspots import find_hotspots
from custom_components.track_radar.supporters import (
    LIKES,
    REPOSTS,
    SeenAccounts,
    is_excluded,
    merge,
    superfans,
    well_known,
)
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml

from .fakes import USER, FakeResponse, account, comment, page, track

ONE = "soundcloud:tracks:1"
TWO = "soundcloud:tracks:2"
TODAY = date(2026, 5, 1)


def acc(number, followers=10, **changes):
    return Account.from_api(account(number, followers, **changes))


# --- evaluation -------------------------------------------------------------


def test_merge_ranks_and_counts_each_track_once():
    found = merge(
        {
            (ONE, LIKES): [acc(1, 9000), acc(2, 20), acc(3, None), acc(9, 99999)],
            (ONE, REPOSTS): [acc(1, 9000), acc(3, 7000)],
            (TWO, LIKES): [acc(2, 20)],
        },
        own_urn="soundcloud:users:109",
        excluded=[],
    )
    assert len(found) == 3
    assert [s.followers for s in well_known(found.values(), 5000)] == [9000, 7000]
    # Liking and reposting the same track is not enough for a superfan.
    assert [s.username for s in superfans(found.values(), 2)] == ["Invented Account 2"]


@pytest.mark.parametrize(
    ("entry", "hit"),
    [
        ("promohub", True),
        ("PromoHub ", True),
        ("promo", False),
        ("https://soundcloud.com/promohub-music", True),
        ("https://soundcloud.com/promohub-music/?utm=1", True),
        ("https://soundcloud.com/promohub", False),
        ("music", True),
        ("", False),
    ],
)
def test_exclusion(entry, hit):
    channel = acc(
        1,
        username="PromoHub",
        permalink_url="https://soundcloud.com/promohub-music",
    )
    assert is_excluded(channel, [entry]) is hit


def run(seen, numbers, *, day=0, kind=LIKES, failed=(), settings="a", urn=ONE):
    lists = {(urn, kind): [acc(n, 9000) for n in numbers]}
    known = well_known(merge(lists, USER, []).values(), 5000)
    new = seen.update(
        known,
        read={(urn, kind)} - set(failed),
        failed=set(failed),
        settings=settings,
        today=TODAY + timedelta(days=day),
        retention_days=90,
    )
    # Every run also has to survive a restart.
    return new, SeenAccounts(json.loads(json.dumps(seen.as_dict())))


def test_first_run_is_silent_then_only_new_accounts_count():
    new, seen = run(SeenAccounts(), [1, 2])
    assert new == 0
    new, seen = run(seen, [1, 2, 3], day=1)
    assert new == 1
    new, seen = run(seen, [1, 2, 3], day=2)
    assert new == 0
    # Taking a like back and giving it again is not new.
    _, seen = run(seen, [1, 2], day=3)
    assert run(seen, [1, 2, 3], day=4)[0] == 0


def test_changed_settings_are_silent():
    _, seen = run(SeenAccounts(), [1])
    new, seen = run(seen, [1, 2, 3], day=1, settings="b")
    assert new == 0
    assert run(seen, [1, 2, 3, 4], day=2, settings="b")[0] == 1


def test_list_that_failed_at_first_is_silent_once():
    _, seen = run(SeenAccounts(), [], failed=[(ONE, LIKES)])
    # Another track is not affected.
    new, seen = run(seen, [5], day=1, urn=TWO)
    assert new == 1
    new, seen = run(seen, [1, 2], day=2)
    assert new == 0
    assert run(seen, [1, 2, 3], day=3)[0] == 1


def test_retention():
    _, seen = run(SeenAccounts(), [1, 2])
    for day in (50, 89):
        _, seen = run(seen, [1], day=day)
    assert len(seen.as_dict()["seen"]) == 2
    _, seen = run(seen, [1], day=90)
    assert len(seen.as_dict()["seen"]) == 1
    # After a long break everything is forgotten and the next run is silent.
    new, seen = run(seen, [1, 2, 3], day=300)
    assert new == 0


def test_stored_state_has_no_ids_or_names():
    _, seen = run(SeenAccounts(), [1, 2])
    text = json.dumps(seen.as_dict())
    assert "soundcloud:users" not in text
    assert "Invented" not in text
    # Another installation gets other hashes.
    _, other = run(SeenAccounts(), [1, 2])
    assert not seen.as_dict()["seen"].keys() & other.as_dict()["seen"].keys()


# --- hotspots ---------------------------------------------------------------


def marks(*items):
    return [CommentMark(f"u{person}", int(s * 1000)) for person, s in items]


def test_hotspots_count_each_person_once():
    assert find_hotspots(marks((1, 60), (1, 61), (1, 62), (2, 63))) == []
    (spot,) = find_hotspots(marks((1, 60), (1, 61), (2, 65), (3, 70), (4, 200)))
    assert (spot.start_ms, spot.end_ms, spot.people) == (60_000, 70_000, 3)


def test_hotspots_ignore_own_comments_and_position_zero():
    items = marks((1, 60), (2, 61), (3, 62))
    assert find_hotspots(items, ignore_urn="u3") == []
    assert find_hotspots(marks((1, 0), (2, 0), (3, 0))) == []


def test_hotspots_are_ranked_and_do_not_overlap():
    items = marks(*((n, 30 + n) for n in range(3)), *((n, 90 + n) for n in range(5)))
    assert [(s.start_ms, s.people) for s in find_hotspots(items)] == [
        (90_000, 5),
        (30_000, 3),
    ]


# --- client -----------------------------------------------------------------


def make_client(session, **kwargs):
    async def sleep(seconds):
        return None

    tokens = TokenManager(session, "id", "secret")
    return RadarClient(session, tokens, sleep=sleep, **kwargs)


async def test_likers_are_paged_and_counted(session):
    path = f"/tracks/{ONE}/favoriters"
    session.routes[path] = [
        page(account(1), next_href=f"https://api.soundcloud.com{path}?cursor=2"),
        page(account(1), account(2)),
    ]
    client = make_client(session)
    listing = await client.async_get_likers(ONE)
    assert [a.urn[-1] for a in listing.items] == ["1", "2"]
    assert listing.complete
    assert len(client.likes_budget.used) == 2


async def test_full_reposter_page_is_marked_incomplete(session):
    path = f"/tracks/{ONE}/reposters"
    session.routes[path] = page(*(account(n) for n in range(200)))
    client = make_client(session)
    assert not (await client.async_get_reposters(ONE)).complete
    assert client.likes_budget.used == []


async def test_comment_marks_accept_both_formats(session):
    session.routes[f"/tracks/{ONE}/comments"] = page(
        comment(1, 5), comment(2, None, timestamp="7000"), comment(3, None)
    )
    listing = await make_client(session).async_get_comment_marks(ONE)
    assert [m.position_ms for m in listing.items] == [5000, 7000, None]
    assert "text" not in repr(listing)


async def test_budget_blocks_and_recovers(session):
    clock = [1_000_000.0]
    budget = LikesBudget(limit=1, now=lambda: clock[0])
    client = make_client(session, likes_budget=budget)
    await client.async_get_likers(ONE)
    with pytest.raises(LikesBudgetError):
        await client.async_get_likers(ONE)
    assert session.count(f"/tracks/{ONE}/favoriters") == 1
    clock[0] += 24 * 3600 + 1
    await client.async_get_likers(ONE)


# --- Home Assistant ---------------------------------------------------------


async def setup(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def refresh(hass, entry):
    await entry.runtime_data.supporters.async_refresh()
    await hass.async_block_till_done()


def state(hass, key, platform="sensor"):
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{USER}_{key}"
    )
    return hass.states.get(entity_id)


def likes(session, number, *accounts):
    session.routes[f"/tracks/soundcloud:tracks:{number}/favoriters"] = page(*accounts)


async def test_sensors_and_event(hass, session, entry):
    likes(session, 1, account(1, 9000), account(2, 20))
    likes(session, 2, account(2, 20))
    session.routes[f"/tracks/{ONE}/comments"] = page(
        comment(1, 75), comment(2, 76), comment(3, 80), comment(3, 81)
    )
    await setup(hass, entry)

    known = state(hass, "known_supporters")
    assert known.state == "1"
    assert known.attributes["rows"][0]["name"] == "Invented Account 1"
    assert known.attributes["rows"][0]["liked"] == ["Demo Track 1"]
    assert state(hass, "superfans").state == "1"
    assert state(hass, "new_supporters").state == "0"
    (spot,) = state(hass, "comment_hotspots").attributes["rows"]
    assert (spot["start"], spot["end"], spot["people"]) == ("1:15", "1:21", 3)
    assert state(hass, "new_supporters_event", "event").state == "unknown"

    likes(session, 1, account(1, 9000), account(2, 20), account(3, 8000))
    await refresh(hass, entry)
    event = state(hass, "new_supporters_event", "event")
    assert event.attributes["event_type"] == "new_supporters"
    assert event.attributes["count"] == 1
    assert event.attributes["threshold"] == 5000
    assert "Invented" not in str(event.as_dict())
    assert state(hass, "new_supporters").state == "1"

    await refresh(hass, entry)
    assert state(hass, "new_supporters_event", "event").state == event.state


async def test_tables_are_not_recorded(hass, session, entry):
    await setup(hass, entry)
    for key in ("known_supporters", "new_supporters", "superfans", "comment_hotspots"):
        assert "rows" in state(hass, key).state_info["unrecorded_attributes"]


async def test_restart_stays_silent_and_keeps_budget(
    hass, hass_storage, session, entry, freezer
):
    key = f"{DOMAIN}.{entry.entry_id}.supporters"
    likes(session, 1, account(1, 9000))
    await setup(hass, entry)
    assert len(hass_storage[key]["data"]["likes_requests"]) == 3
    assert "Invented" not in json.dumps(hass_storage[key])
    # The alarm keeps hashes only.
    assert "users" not in json.dumps(hass_storage[key]["data"]["accounts"])

    # Two tracks and the set, whose names are gone after a restart.
    freezer.tick(timedelta(hours=2))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, "new_supporters").state == "0"
    assert len(hass_storage[key]["data"]["likes_requests"]) == 6

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not [name for name in hass_storage if name.startswith(DOMAIN)]


async def test_one_failing_list_does_not_stop_the_rest(hass, session, entry):
    likes(session, 1, account(1, 9000))
    session.routes[f"/tracks/{TWO}/favoriters"] = FakeResponse(400)
    await setup(hass, entry)
    known = state(hass, "known_supporters")
    assert known.state == "1"
    assert known.attributes["incomplete_lists"] == 1


async def test_total_failure_leaves_counters_alone(hass, session, entry):
    for number in (1, 2):
        for kind in ("favoriters", "reposters", "comments"):
            session.routes[f"/tracks/soundcloud:tracks:{number}/{kind}"] = FakeResponse(
                400
            )
    await setup(hass, entry)
    assert state(hass, "followers").state == "100"
    assert state(hass, "known_supporters").state == "unavailable"


async def test_rate_limit_stops_only_this_kind(hass, session, entry):
    limited = FakeResponse(429, headers={"Retry-After": "9000"})
    session.routes[f"/tracks/{ONE}/favoriters"] = limited
    await setup(hass, entry)
    assert session.count(f"/tracks/{ONE}/favoriters") == 1
    assert session.count(f"/tracks/{TWO}/favoriters") == 0
    assert session.count(f"/tracks/{TWO}/reposters") == 1


async def test_zero_counters_need_no_request(hass, session, entry):
    session.routes[f"/users/{USER}/tracks"] = page(
        track(1, favoritings_count=0, reposts_count=0, comment_count=0)
    )
    await setup(hass, entry)
    assert not [u for u, _ in session.gets if u.path.startswith("/tracks/")]
    assert state(hass, "known_supporters").state == "0"


async def test_runs_once_a_day(hass, session, entry):
    path = f"/tracks/{ONE}/favoriters"
    await setup(hass, entry)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=23))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == 1
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=24, minutes=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.count(path) == 2


async def call(hass, entry, **data):
    return await hass.services.async_call(
        DOMAIN,
        "get_supporters",
        {"config_entry_id": entry.entry_id, **data},
        blocking=True,
        return_response=True,
    )


async def test_action(hass, session, entry):
    likes(session, 1, account(1, 9000), account(2, 3500))
    likes(session, 2, account(3, 40))
    await setup(hass, entry)
    result = await call(hass, entry, track="demo track 1")
    assert [row["followers"] for row in result["supporters"]] == [9000, 3500]
    assert (await call(hass, entry, limit=1))["total"] == 3
    assert (await call(hass, entry, min_followers=5000))["total"] == 1
    with pytest.raises(ServiceValidationError):
        await call(hass, entry, track="does not exist")


async def test_options(hass, session, entry):
    likes(session, 1, account(1, 9000), account(2, 3500), account(4, 8000))
    await setup(hass, entry)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "update_hours": 6,
            "max_track_minutes": 15,
            "excluded_words": ["set"],
            "known_followers": 3000,
            "superfan_tracks": 2,
            "excluded_accounts": [" invented-4 ", ""],
            "retention_days": 30,
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["excluded_accounts"] == ["invented-4"]
    assert state(hass, "known_supporters").state == "2"
    # Lowering the threshold must not cause an alert.
    assert state(hass, "new_supporters_event", "event").state == "unknown"


async def test_nothing_private_in_diagnostics_or_log(hass, session, entry, caplog):
    caplog.set_level("DEBUG", logger="custom_components.track_radar")
    likes(session, 1, account(1, 9000))
    session.routes[f"/tracks/{TWO}/comments"] = FakeResponse(400)
    await setup(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["supporters"]["known"] == 1
    log = "\n".join(
        r.getMessage() for r in caplog.records if r.name.startswith("custom_components")
    )
    for text in (json.dumps(diagnostics), log):
        for private in ("Invented", "invented", "soundcloud:users", "Demo Track"):
            assert private not in text


async def test_blueprint(hass, session, entry):
    path = Path(__file__).parent.parent / (
        "blueprints/automation/track_radar/new_supporter.yaml"
    )
    data = await hass.async_add_executor_job(load_yaml, path)
    blueprint = Blueprint(
        data, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
    assert blueprint.validate() is None

    await setup(hass, entry)
    event = state(hass, "new_supporters_event", "event")
    config = BlueprintInputs(
        blueprint,
        {
            "use_blueprint": {
                "path": "x.yaml",
                "input": {
                    "supporter_event": event.entity_id,
                    "notify_device": "device",
                    "dashboard_path": "/music",
                },
            }
        },
    ).async_substitute()
    # There is no phone in the test, so send the message as an event instead.
    (action,) = config["actions"]
    config["actions"] = [
        {
            "event": "sent",
            "event_data": {"message": action["message"], **action["data"]},
        }
    ]
    sent = async_capture_events(hass, "sent")
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()

    likes(session, 1, account(1, 9000), account(2, 6000))
    await refresh(hass, entry)
    likes(session, 1, account(1, 9000), account(2, 6000), account(3, 7000))
    await refresh(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [event.data for event in sent] == [
        {"message": text, "url": "/music", "clickAction": "/music"}
        for text in (
            "2 neue Unterstützer ab 5.000 Followern",
            "1 neuer Unterstützer ab 5.000 Followern",
        )
    ]


def test_budget_knows_when_enough_is_free():
    budget = LikesBudget([100, 200, 300], limit=4, now=lambda: 1000)
    assert budget.free_at(1) == 1000
    assert budget.free_at(2) == 100 + 24 * 3600
    assert budget.free_at(4) == 300 + 24 * 3600
    assert LikesBudget(limit=4, now=lambda: 1000).free_at(4) == 1000
