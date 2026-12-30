"""The comparison of a new release and the look back at the week."""

from datetime import timedelta

from custom_components.track_radar import weekly
from custom_components.track_radar.api import Track
from custom_components.track_radar.tag_history import TagHistory
from homeassistant.util import dt as dt_util

from .fakes import FakeResponse, page, track
from .test_init import TRACKS
from .test_news import later, phone
from .test_restarts import restart
from .test_scene import setup
from .test_supporters import state

SET = "Example Live-Set 01"


def serve(session, *tracks):
    session.routes[TRACKS] = page(*tracks)


def old(plays=1000):
    return (track(1, playback_count=plays), track(3, SET))


async def berlin(hass, freezer, clock):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(clock)


async def test_release(hass, session, entry, freezer):
    await berlin(hass, freezer, "2026-05-04 08:00:00+02:00")
    serve(session, *old())
    await setup(hass, entry)
    event = state(hass, "release_milestone_event", "event").entity_id
    sent = await phone(hass, "release_milestone", "milestone_event", event)

    def release(number, plays):
        created = dt_util.utcnow().strftime("%Y/%m/%d %H:%M:%S +0000")
        return track(
            number,
            created_at=created,
            playback_count=plays,
            favoritings_count=1,
            reposts_count=0,
        )

    first = release(4, 0)
    serve(session, *old(), first)
    for plays in (40, 80, 120, 160, 200):
        await later(hass, freezer)
        first["playback_count"] = plays
        serve(session, *old(), first)
    await later(hass, freezer)
    (message,) = sent
    title, verdict = message.data["message"].split("\n")
    assert title.startswith("Demo Track 4 nach 1 Tag: 1")
    assert title.endswith(" Plays · 1 Like · 0 Reposts")
    assert verdict == "Noch kein Vergleich mit einem früheren Track möglich."
    fired = hass.states.get(event).state

    second = release(5, 0)
    serve(session, *old(), first, second)
    for plays in (80, 160, 240, 320, 400):
        await later(hass, freezer)
        second["playback_count"] = plays
        serve(session, *old(), first, second)
    await later(hass, freezer)
    assert len(sent) == 2
    verdict = sent[1].data["message"].split("\n")[1]
    assert verdict.endswith(" % mehr Plays als bei deinem früheren Track.")
    assert 80 <= int(verdict.split()[0]) <= 120
    assert hass.states.get(event).state != fired

    # A restart repeats nothing.
    await restart(hass, entry)
    await later(hass, freezer, minutes=2)
    assert len(sent) == 2


async def test_week(hass, session, entry, freezer):
    # Friday, so the first Sunday comes too early.
    await berlin(hass, freezer, "2026-05-01 12:00:00+02:00")
    serve(session, *old())
    await setup(hass, entry)
    event = state(hass, "weekly_review_event", "event").entity_id
    sent = await phone(hass, "weekly_review", "week_event", event)
    serve(session, *old(1100))
    freezer.move_to("2026-05-03 18:00:01+02:00")
    await later(hass, freezer, seconds=0)
    assert not sent

    freezer.move_to("2026-05-10 17:50:00+02:00")
    await later(hass, freezer, seconds=0)
    assert not sent
    freezer.move_to("2026-05-10 18:00:01+02:00")
    await later(hass, freezer, seconds=0)
    (message,) = sent
    assert message.data["title"] == "Track Radar: Rückblick seit 01.05."
    assert message.data["message"] == "+100 Plays\nAm meisten: Demo Track 1 (+100)"

    # The next one is missed because of an outage and follows after a restart.
    serve(session, *old(1130))
    await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to("2026-05-18 09:00:00+02:00")
    await restart(hass, entry)
    assert len(sent) == 1
    await later(hass, freezer, minutes=1)
    assert sent[1].data["message"] == (
        "+30 Plays\nNeue Plays davor: 100\nAm meisten: Demo Track 1 (+30)"
    )
    await restart(hass, entry)
    await later(hass, freezer, minutes=2)
    assert len(sent) == 2


async def test_week_waits_for_an_outage(hass, session, entry, freezer):
    await berlin(hass, freezer, "2026-05-04 12:00:00+02:00")
    serve(session, *old())
    await setup(hass, entry)
    event = state(hass, "weekly_review_event", "event").entity_id
    sent = await phone(hass, "weekly_review", "week_event", event)
    session.routes[TRACKS] = FakeResponse(404)
    freezer.move_to("2026-05-10 17:50:00+02:00")
    await later(hass, freezer, seconds=0)
    freezer.move_to("2026-05-10 18:00:01+02:00")
    await later(hass, freezer, seconds=0)
    assert not sent
    serve(session, *old(1007))
    # The trigger ignores a change from unavailable, so the event must come later.
    await later(hass, freezer)
    await later(hass, freezer)
    assert [m.data["message"].split("\n")[0] for m in sent] == ["+7 Plays"]


def test_tip(monkeypatch):
    now = dt_util.utcnow()
    uploads = []
    for number, plays in ((1, 10), (2, 30), (3, 20)):
        uploads.append(Track.from_api(track(number, playback_count=plays)))
    urns = [upload.urn for upload in uploads]

    def row(tag, status="above", reason="above"):
        return {"tag": tag, "status": status, "reason": reason}

    advice = {
        urns[0]: {"mistakes": [], "tags": [row("A"), row("B")]},
        urns[1]: {
            "mistakes": [],
            "tags": [row("A"), row("C", "unclear"), row("D", reason="keep_above")],
        },
        urns[2]: {
            "mistakes": [{"found": ["Hard", "Techno"], "suggestion": "Hard Techno"}],
            "tags": [],
        },
    }
    monkeypatch.setattr(weekly, "advise", lambda _r, t, *_: [advice[t[0].urn]])
    history = TagHistory()

    def tip():
        return weekly.tag_tip({}, uploads, {}, {}, history, now)

    assert tip() == {"title": "Demo Track 3", "join": "Hard Techno", "add": []}
    advice[urns[2]]["mistakes"] = []
    assert tip() == {"title": "Demo Track 1", "join": None, "add": ["A", "B"]}
    # A track whose tags changed lately must stay as it is.
    history.record(uploads, now - timedelta(days=9))
    changed = track(1, playback_count=10, tag_list="Other")
    history.record([Track.from_api(changed)], now - timedelta(days=5))
    assert tip()["title"] == "Demo Track 2"
    assert weekly.tag_tip(None, uploads, {}, {}, history, now) is None
