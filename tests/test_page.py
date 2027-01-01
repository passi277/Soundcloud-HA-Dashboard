"""The page in the sidebar and the data behind it."""

from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.track_radar import page as page_module
from custom_components.track_radar.const import DOMAIN
from custom_components.track_radar.page import async_page_data
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fakes import CLIENT_SECRET, USER, account, page, track
from .test_scene import scene, serve, setup
from .test_youtube import options as change_options


async def request(hass, hass_ws_client, token=None, **data):
    client = await hass_ws_client(hass, token) if token else await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "track_radar/page", **data})
    return await client.receive_json()


@pytest.fixture
def full(session):
    """Fill every part of the page."""
    now = dt_util.utcnow()
    serve(session, scene(now))
    session.routes[f"/users/{USER}/tracks"] = page(track(1, tag_list="Hard Techno"))
    base = "/tracks/soundcloud:tracks:1"
    session.routes[f"{base}/favoriters"] = page(account(5, 9000), account(6, 10))
    session.routes[f"/users/{USER}/followers"] = page(account(7, 8000))
    session.routes["/playlists"] = page()


async def test_page(hass, hass_ws_client, hass_client_no_auth, full, entry):
    await setup(hass, entry)
    answer = await request(hass, hass_ws_client)
    data = answer["result"]
    assert data["profiles"] == [{"id": entry.entry_id, "name": "Example Artist"}]
    (row,) = data["tracks"]
    assert row["bad"] == ["Hard", "Techno"]
    assert "Hard Techno" in row["add"]
    assert "Hard Techno" in row["tip"]
    assert len(data["dates"]) == 1
    assert all(len(values) == 1 for values in row["series"].values())
    liker, follower = data["people"]
    assert (liker["followers"], liker["liked"]) == (9000, [row["id"]])
    assert not liker["follows"]
    assert (follower["followers"], follower["follows"]) == (8000, True)
    assert data["followers_read"] == 1
    assert data["places"].keys() == {"tracks", "sets", "both"}
    assert data["playlists"] == []
    assert {"status", "low", "high", "niche", "own_tracks"} <= data["tags"][0].keys()
    assert "key" not in data["tags"][0]
    assert data["scene"]["tracks"] > 0
    assert len(data["peers"]["weekdays"]) == 7
    assert CLIENT_SECRET not in json.dumps(data)

    # The files are public and must therefore hold no data.
    client = await hass_client_no_auth()
    version = (await page_module.async_get_integration(hass, DOMAIN)).version
    for name in ("panel.js", "app.js", "style.css"):
        response = await client.get(f"/{DOMAIN}/{version}/{name}")
        assert response.status == 200
        assert "Example Artist" not in await response.text()


async def test_only_for_administrators(
    hass, hass_ws_client, hass_read_only_access_token, session, entry
):
    await setup(hass, entry)
    answer = await request(hass, hass_ws_client, hass_read_only_access_token)
    assert answer["error"]["code"] == "unauthorized"


async def test_shared_page_is_read_only(
    hass, hass_ws_client, hass_read_only_access_token, session, entry
):
    await setup(hass, entry)
    hass.config.components.add("frontend")
    await change_options(hass, entry)
    data = entry.runtime_data
    for shared in (True, False):
        await change_options(hass, entry, share_page=shared)
        # A reload would interrupt the searches.
        assert entry.runtime_data is data
        panel = hass.data[DATA_PANELS][page_module.PANEL_PATH]
        assert panel.require_admin is not shared
        client = await hass_ws_client(hass, hass_read_only_access_token)
        codes = {}
        for kind, more in (
            ("page", {}),
            ("progress", {}),
            ("done", {"key": "0" * 20}),
            ("unsent", {"row": "x"}),
            ("genres", {"track": "soundcloud:tracks:1", "genres": []}),
            ("kind", {"track": "soundcloud:tracks:1", "kind": "edit"}),
        ):
            await client.send_json_auto_id({"type": f"{DOMAIN}/{kind}", **more})
            answer = await client.receive_json()
            codes[kind] = answer["success"] or answer["error"]["code"]
            if kind == "page" and shared:
                assert answer["result"]["can_edit"] is False
        refused = "unauthorized"
        assert codes == {
            "page": shared or refused,
            "progress": shared or refused,
            "done": refused,
            "unsent": refused,
            "genres": refused,
            "kind": refused,
        }
    assert (await request(hass, hass_ws_client))["result"]["can_edit"] is True


async def test_before_anything_was_collected(hass, session, entry):
    await setup(hass, entry)
    entry.runtime_data.supporters.data = None
    entry.runtime_data.scene.data = None
    data = await async_page_data(hass, entry)
    assert data["tags"] is None
    assert data["people"] is None
    assert data["tracks"][0]["tip"] is None


async def test_not_loaded(hass, hass_ws_client, session, entry):
    await setup(hass, entry)
    answer = await request(hass, hass_ws_client, entry_id="unknown")
    assert answer["error"]["code"] == "not_loaded"
    assert await hass.config_entries.async_unload(entry.entry_id)
    answer = await request(hass, hass_ws_client)
    assert answer["error"]["code"] == "not_loaded"


async def test_history(hass, session, entry):
    """Days without a value keep the last one, and today is the live number."""
    await setup(hass, entry)
    plays = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "soundcloud:tracks:1_plays"
    )
    today = dt_util.start_of_local_day()
    days = {
        plays: [
            {"start": (today - timedelta(days=n)).timestamp(), "state": state}
            for n, state in ((4, 100.0), (2, 140.0), (0, 1.0))
        ]
    }
    hass.config.components.add("recorder")
    instance = SimpleNamespace(async_add_executor_job=AsyncMock(return_value=days))
    with patch("homeassistant.components.recorder.get_instance", return_value=instance):
        data = await async_page_data(hass, entry)
    live = entry.runtime_data.counters.data.tracks["soundcloud:tracks:1"].plays
    first, second = data["tracks"]
    assert len(data["dates"]) == 5
    assert first["series"]["plays"] == [100, 100, 140, 140, live]
    assert second["series"]["plays"][:4] == [None] * 4
