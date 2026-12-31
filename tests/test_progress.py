"""How far the searches are, for the page that waits for them."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.track_radar.progress import Progress, describe, tracked
from homeassistant.util import dt as dt_util

from .fakes import USER, account, page
from .test_scene import scene, serve, setup


def search(**values):
    found = SimpleNamespace(
        progress=Progress(),
        data=None,
        last_update_success=True,
        last_exception=None,
        update_interval=timedelta(minutes=30),
    )
    vars(found).update(values)
    return found


def test_states(freezer):
    found = search()
    progress = found.progress
    progress.after = "supporters"
    assert describe(found) == {"state": "queued", "after": "supporters"}
    progress.starts_at = dt_util.utcnow() + timedelta(minutes=20)
    assert describe(found) == {
        "state": "waiting",
        "at": progress.starts_at.isoformat(),
    }

    progress.start()
    assert describe(found)["step"] is None
    progress.step("check", 10)
    freezer.tick(8)
    progress.advance(2)
    assert describe(found)["left"] is None
    progress.advance(2)
    assert describe(found) == {
        "state": "running",
        "step": "check",
        "done": 4,
        "total": 10,
        "left": 12,
    }
    progress.advance(20)
    row = describe(found)
    assert (row["done"], row["left"]) == (10, 0)
    progress.step("followers")
    row = describe(found)
    assert (row["done"], row["total"], row["left"]) == (0, None, None)

    progress.end()
    found.last_update_success = False
    assert describe(found) == {
        "state": "failed",
        "at": (dt_util.utcnow() + timedelta(minutes=30)).isoformat(),
    }
    found.last_exception = SimpleNamespace(retry_after=60)
    assert (
        describe(found)["at"] == (dt_util.utcnow() + timedelta(minutes=1)).isoformat()
    )
    found.last_update_success, found.data = True, []
    assert describe(found) == {"state": "done"}


async def test_ends_after_an_error():
    class Broken:
        progress = Progress()

        @tracked
        async def update(self):
            assert self.progress.running
            raise ValueError("broken")

    broken = Broken()
    with pytest.raises(ValueError, match="broken"):
        await broken.update()
    assert not broken.progress.running


async def ask(hass, hass_ws_client):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "track_radar/progress"})
    return await client.receive_json()


async def test_page_asks(hass, hass_ws_client, session, entry):
    serve(session, scene(dt_util.utcnow()))
    session.routes["/playlists"] = page()
    session.routes[f"/users/{USER}/followers"] = page(account(7, 8000))
    await setup(hass, entry)
    found = (await ask(hass, hass_ws_client))["result"]
    assert found["supporters"] == found["scene"] == {"state": "done"}
    assert "youtube" not in found

    # After a restart within the hour the searches have to wait.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    found = (await ask(hass, hass_ws_client))["result"]
    assert found["supporters"]["state"] == "waiting"
    assert found["played"] == {"state": "queued", "after": "supporters"}
    assert found["submissions"] == {"state": "queued", "after": "playlists"}
    left = dt_util.parse_datetime(found["supporters"]["at"]) - dt_util.utcnow()
    assert timedelta(minutes=55) < left <= timedelta(hours=1)
    assert "Example" not in str(found)


async def test_not_loaded(hass, hass_ws_client, entry, session):
    await setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert (await ask(hass, hass_ws_client))["error"]["code"] == "not_loaded"
