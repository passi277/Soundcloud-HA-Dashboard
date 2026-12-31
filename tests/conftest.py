from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.track_radar.const import DOMAIN

from .fakes import CLIENT_ID, CLIENT_SECRET, USER, FakeResponse, FakeSession, page
from .fakes import track as make_track
from .fakes import user as make_user


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    return


@pytest.fixture
def session():
    """Replace all network access of the integration."""
    fake = FakeSession()
    fake.routes = {
        "/resolve": FakeResponse(
            302, headers={"Location": f"https://api.soundcloud.com/users/{USER}"}
        ),
        f"/users/{USER}": FakeResponse(body=make_user()),
        "/tracks": page(),
        f"/users/{USER}/tracks": page(
            make_track(1),
            make_track(2, playback_count=500, favoritings_count=10),
            make_track(3, "Example Live-Set 01"),
        ),
    }
    for number in (1, 2, 3, 4):
        for kind in ("favoriters", "reposters", "comments"):
            fake.routes[f"/tracks/soundcloud:tracks:{number}/{kind}"] = page()
    base = "custom_components.track_radar"
    with (
        patch(f"{base}.async_get_clientsession", return_value=fake),
        patch(f"{base}.config_flow.async_get_clientsession", return_value=fake),
        patch(f"{base}.youtube_coordinator.async_get_clientsession", return_value=fake),
        patch(f"{base}.api.client.MIN_INTERVAL", 0),
    ):
        yield fake


@pytest.fixture
def entry(hass):
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Example Artist",
        unique_id=USER,
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "user_urn": USER,
        },
    )
    config_entry.add_to_hass(hass)
    return config_entry
