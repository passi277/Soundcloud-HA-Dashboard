from base64 import b64encode
import time
import traceback
from unittest.mock import AsyncMock

import aiohttp
import pytest

from custom_components.track_radar.api import (
    ApiError,
    AuthError,
    NotFoundError,
    RadarClient,
    RateLimitedError,
    TokenManager,
)
from custom_components.track_radar.api.auth import TOKEN_BUDGET, TOKEN_WINDOW

from .fakes import (
    API,
    CLIENT_ID,
    CLIENT_SECRET,
    USER,
    FakeResponse,
    FakeSession,
    page,
    token,
    track,
    user,
)

PROFILE = f"/users/{USER}"
TRACKS = f"/users/{USER}/tracks"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def web():
    return FakeSession()


@pytest.fixture
def save():
    return AsyncMock()


@pytest.fixture
def tokens(web, clock, save):
    return TokenManager(web, CLIENT_ID, CLIENT_SECRET, save=save, now=clock)


@pytest.fixture
def sleep():
    return AsyncMock()


@pytest.fixture
def client(web, tokens, sleep, monkeypatch):
    monkeypatch.setattr("custom_components.track_radar.api.client.MIN_INTERVAL", 0)
    return RadarClient(web, tokens, sleep=sleep)


async def test_first_token_uses_basic_auth_and_is_reused(tokens, web, save):
    assert await tokens.async_get_token() == "access-1"
    assert await tokens.async_get_token() == "access-1"
    assert len(web.posts) == 1
    assert web.posts[0]["data"] == {"grant_type": "client_credentials"}
    expected = b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    assert web.posts[0]["headers"]["Authorization"] == f"Basic {expected}"
    save.assert_awaited_once()


async def test_expired_token_is_refreshed_and_saved(tokens, web, clock, save):
    await tokens.async_get_token()
    clock.now += 3600
    assert await tokens.async_get_token() == "access-2"
    assert web.posts[1]["data"]["grant_type"] == "refresh_token"
    assert web.posts[1]["data"]["refresh_token"] == "refresh-1"
    assert "Authorization" not in web.posts[1]["headers"]
    assert save.await_args.args[0]["refresh_token"] == "refresh-2"


async def test_used_refresh_token_falls_back(tokens, web, clock):
    await tokens.async_get_token()
    clock.now += 3600
    web.token_answers = [FakeResponse(400, {"error": "invalid_grant"})]
    assert await tokens.async_get_token() == "access-3"
    assert web.posts[2]["data"]["grant_type"] == "client_credentials"


async def test_state_survives_restart_but_not_another_app(web, clock, save, tokens):
    await tokens.async_get_token()
    state = save.await_args.args[0]
    same = TokenManager(web, CLIENT_ID, CLIENT_SECRET, state=state, now=clock)
    assert await same.async_get_token() == "access-1"
    other = TokenManager(web, "other-id", CLIENT_SECRET, state=state, now=clock)
    assert await other.async_get_token() == "access-2"


async def test_token_budget(web, clock):
    state = {"client_id": CLIENT_ID, "issued": [clock.now - 100] * TOKEN_BUDGET}
    manager = TokenManager(web, CLIENT_ID, CLIENT_SECRET, state=state, now=clock)
    with pytest.raises(RateLimitedError) as err:
        await manager.async_get_token()
    assert err.value.retry_after == TOKEN_WINDOW - 100
    assert not web.posts


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (FakeResponse(401), AuthError),
        (FakeResponse(429), RateLimitedError),
        (FakeResponse(body={}), ApiError),
        (FakeResponse(body="no json"), ApiError),
        (aiohttp.ClientError(CLIENT_SECRET), ApiError),
    ],
)
async def test_token_errors(tokens, web, answer, error):
    web.token_answers = [answer]
    with pytest.raises(error) as err:
        await tokens.async_get_token()
    assert CLIENT_SECRET not in "".join(traceback.format_exception(err.value))


async def test_blocked_token_request_is_not_an_auth_error(tokens, web):
    web.token_answers = [FakeResponse(403)]
    with pytest.raises(ApiError) as err:
        await tokens.async_get_token()
    assert not isinstance(err.value, AuthError)


async def test_resolve_follows_redirect_inside_api(client, web):
    web.routes["/resolve"] = FakeResponse(302, headers={"Location": f"{API}{PROFILE}"})
    web.routes[PROFILE] = FakeResponse(body=user())
    profile = await client.async_resolve_profile("https://soundcloud.com/example")
    assert profile.urn == USER
    assert all(h["Authorization"] == "OAuth access-1" for _, h in web.gets)


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/users/1",
        "http://api.soundcloud.com/users/1",
        "https://api.soundcloud.com.evil.example/users/1",
        "https://api.soundcloud.com:8443/users/1",
        "https://a@api.soundcloud.com/users/1",
    ],
)
async def test_token_never_leaves_the_api(client, web, target):
    web.routes["/resolve"] = FakeResponse(302, headers={"Location": target})
    with pytest.raises(ApiError):
        await client.async_resolve_profile("https://soundcloud.com/example")
    assert len(web.gets) == 1

    web.routes[TRACKS] = page(track(1), next_href=target)
    result = await client.async_get_tracks(USER)
    assert not result.complete
    assert len(web.gets) == 2


async def test_resolve_rejects_other_resources(client, web):
    web.routes["/resolve"] = FakeResponse(body=track(1))
    with pytest.raises(NotFoundError):
        await client.async_resolve_profile("https://soundcloud.com/example/demo")


async def test_paging(client, web):
    web.routes[TRACKS] = [
        page(track(1), track(2), next_href=f"{API}{TRACKS}?cursor=a%2Bb"),
        page(track(2), track(3)),
    ]
    result = await client.async_get_tracks(USER)
    assert result.complete
    assert [t.urn[-1] for t in result.tracks] == ["1", "2", "3"]
    assert web.gets[0][0].query["access"] == "playable,preview,blocked"
    assert str(web.gets[1][0]).endswith("cursor=a%2Bb")


async def test_paging_stops_at_empty_page_and_loops(client, web):
    following = f"{API}{TRACKS}?cursor=x"
    web.routes[TRACKS] = [page(track(1), next_href=following), page(next_href="x")]
    assert (await client.async_get_tracks(USER)).complete

    web.routes[TRACKS] = page(track(1), next_href=following)
    assert not (await client.async_get_tracks(USER)).complete


async def test_broken_track_marks_list_incomplete(client, web):
    web.routes[TRACKS] = page(track(1), {"title": "no urn"})
    result = await client.async_get_tracks(USER)
    assert len(result.tracks) == 1
    assert not result.complete


async def test_short_429_waits(client, web, sleep):
    web.routes[PROFILE] = [
        FakeResponse(429, headers={"Retry-After": "7"}),
        FakeResponse(body=user()),
    ]
    await client.async_get_profile(USER)
    sleep.assert_awaited_once_with(7)


async def test_long_429_is_raised(client, web, sleep):
    reset = str(int(time.time()) + 5000)
    web.routes[PROFILE] = FakeResponse(429, headers={"X-Ratelimit-Reset": reset})
    with pytest.raises(RateLimitedError) as err:
        await client.async_get_profile(USER)
    assert 4900 < err.value.retry_after < 5100
    assert len(web.gets) == 1
    sleep.assert_not_awaited()


async def test_server_errors_are_retried(client, web, sleep):
    web.routes[PROFILE] = [
        FakeResponse(503),
        aiohttp.ClientError(),
        FakeResponse(body=user()),
    ]
    assert (await client.async_get_profile(USER)).followers == 100
    assert sleep.await_count == 2

    web.routes[PROFILE] = FakeResponse(503)
    with pytest.raises(ApiError):
        await client.async_get_profile(USER)


async def test_401_renews_token_once(client, web):
    web.routes[PROFILE] = [FakeResponse(401), FakeResponse(body=user())]
    await client.async_get_profile(USER)
    assert web.gets[1][1]["Authorization"] == "OAuth access-2"

    web.routes[PROFILE] = FakeResponse(401)
    with pytest.raises(AuthError):
        await client.async_get_profile(USER)


async def test_requests_are_spaced(web, tokens, sleep):
    web.routes[PROFILE] = FakeResponse(body=user())
    client = RadarClient(web, tokens, sleep=sleep)
    await client.async_get_profile(USER)
    await client.async_get_profile(USER)
    assert 0.5 < sleep.await_args.args[0] <= 1


def test_token_helper_is_invented():
    assert token(1).body["access_token"] == "access-1"
