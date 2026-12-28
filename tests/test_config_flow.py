import aiohttp
import pytest

from custom_components.track_radar.config_flow import normalize_profile_url
from custom_components.track_radar.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from .fakes import CLIENT_ID, CLIENT_SECRET, USER, FakeResponse, track

INPUT = {
    "client_id": f" {CLIENT_ID} ",
    "client_secret": CLIENT_SECRET,
    "profile_url": "soundcloud.com/example-artist?utm_source=x",
}


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_setup(hass, session):
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Example Artist"
    assert result["data"] == {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "user_urn": USER,
    }
    assert result["result"].unique_id == USER
    query = session.gets[0][0].query
    assert query["url"] == "https://soundcloud.com/example-artist"


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (FakeResponse(401), {"base": "invalid_auth"}),
        (FakeResponse(429), {"base": "rate_limited"}),
        (aiohttp.ClientError(), {"base": "cannot_connect"}),
    ],
)
async def test_errors_can_be_corrected(hass, session, answer, error):
    session.token_answers = [answer]
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    assert result["errors"] == error
    assert CLIENT_SECRET not in str(
        [key.description for key in result["data_schema"].schema]
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("answer", [FakeResponse(404), FakeResponse(body=track(1))])
async def test_profile_not_found(hass, session, answer):
    session.routes["/resolve"] = answer
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    assert result["errors"] == {"profile_url": "profile_not_found"}


async def test_invalid_url_sends_nothing(hass, session):
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**INPUT, "profile_url": "https://evil.example/x"}
    )
    assert result["errors"] == {"profile_url": "invalid_url"}
    assert not session.posts


async def test_same_profile_only_once(hass, session, entry):
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("kind", ["reauth", "reconfigure"])
async def test_new_credentials(hass, session, entry, kind):
    result = await getattr(entry, f"start_{kind}_flow")(hass)
    assert result["type"] is FlowResultType.FORM
    new = {"client_id": "new-id", "client_secret": "new-secret"}

    session.token_answers = [FakeResponse(401)]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == f"{kind}_successful"
    assert dict(entry.data) == {**new, "user_urn": USER}


async def test_options_change_selection(hass, session, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.runtime_data.counters.data.tracks) == 2

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "update_hours": 12,
            "max_track_minutes": 20,
            "excluded_words": [],
            "known_followers": 5000,
            "superfan_tracks": 2,
            "retention_days": 90,
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    counters = entry.runtime_data.counters
    assert len(counters.data.tracks) == 3
    assert counters.update_interval.total_seconds() == pytest.approx(12 * 3600, abs=60)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://soundcloud.com/example", "https://soundcloud.com/example"),
        (" m.soundcloud.com/example/ ", "https://soundcloud.com/example"),
        ("https://soundcloud.com/example/track", None),
        ("https://soundcloud.com", None),
        ("ftp://soundcloud.com/example", None),
        ("https://soundcloud.com.evil.example/x", None),
        ("http://[", None),
        ("", None),
    ],
)
def test_normalize_profile_url(value, expected):
    assert normalize_profile_url(value) == expected
