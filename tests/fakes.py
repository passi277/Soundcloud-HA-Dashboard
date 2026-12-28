"""A fake HTTP session and invented API data."""

from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any

from multidict import CIMultiDict
from yarl import URL

API = "https://api.soundcloud.com"
TOKEN_URL = "https://secure.soundcloud.com/oauth/token"
USER = "soundcloud:users:1"
CLIENT_ID = "fake-id"
CLIENT_SECRET = "fake-very-secret"


class FakeResponse:
    def __init__(self, status=200, body: Any = None, headers=None) -> None:
        self.status = status
        self.body = body
        self.headers = CIMultiDict(headers or {})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def json(self, content_type=None):
        if isinstance(self.body, str):
            return json.loads(self.body)
        return self.body


type Handler = Callable[[URL], FakeResponse | Exception]


class FakeSession:
    """Answers by path. A list is used up one by one, its last item repeats."""

    def __init__(self) -> None:
        self.routes: dict[str, Any] = {}
        self.gets: list[tuple[URL, dict]] = []
        self.posts: list[dict] = []
        self.token_answers: list[FakeResponse | Exception] = []

    def count(self, path: str) -> int:
        return sum(url.path == path for url, _ in self.gets)

    def post(self, url, *, data, headers, timeout, allow_redirects):
        assert url == TOKEN_URL
        self.posts.append({"data": data, "headers": headers})
        if self.token_answers:
            answer = self.token_answers.pop(0)
        else:
            answer = token(len(self.posts))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, url, *, headers, timeout, allow_redirects):
        assert allow_redirects is False
        self.gets.append((url, headers))
        answer = self.routes.get(url.path, FakeResponse(404))
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(url)
        if isinstance(answer, Exception):
            raise answer
        return answer


def token(number: int, expires_in: int = 3600) -> FakeResponse:
    return FakeResponse(
        body={
            "access_token": f"access-{number}",
            "refresh_token": f"refresh-{number}",
            "expires_in": expires_in,
        }
    )


def user(**changes) -> dict[str, Any]:
    return {
        "kind": "user",
        "urn": USER,
        "username": "Example Artist",
        "permalink_url": "https://soundcloud.com/example-artist",
        "followers_count": 100,
        **changes,
    }


def track(number: int, title: str | None = None, **changes) -> dict[str, Any]:
    return {
        "kind": "track",
        "urn": f"soundcloud:tracks:{number}",
        "title": title or f"Demo Track {number}",
        "permalink_url": f"https://soundcloud.com/example-artist/demo-{number}",
        "created_at": "2026/01/15 15:40:49 +0000",
        "duration": 300_000,
        "bpm": None,
        "genre": "Demo",
        "tag_list": 'One "Two Words"',
        "playback_count": 1000,
        "favoritings_count": 50,
        "reposts_count": 5,
        "comment_count": 4,
        "download_count": 3,
        "reveal_stats": True,
        "reveal_comments": True,
        **changes,
    }


def page(*items, next_href: str | None = None) -> FakeResponse:
    return FakeResponse(body={"collection": list(items), "next_href": next_href})


def account(number: int, followers: int | None = 10, **changes) -> dict[str, Any]:
    return {
        "kind": "user",
        "urn": f"soundcloud:users:10{number}",
        "username": f"Invented Account {number}",
        "permalink_url": f"https://soundcloud.com/invented-{number}",
        "followers_count": followers,
        **changes,
    }


def comment(number: int, seconds: float | None, **changes) -> dict[str, Any]:
    return {
        "kind": "comment",
        "urn": "soundcloud:comments:1",
        "body": "Invented comment text",
        "timestamp": None if seconds is None else int(seconds * 1000),
        "user_urn": f"soundcloud:users:10{number}",
        **changes,
    }
