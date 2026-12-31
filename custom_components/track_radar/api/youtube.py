"""Read-only client for public data of YouTube. Does not import Home Assistant."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import re
import time
from typing import Any

import aiohttp
from yarl import URL

from .budget import LikesBudget
from .exceptions import ApiError, AuthError, NotFoundError, RateLimitedError

BASE = URL("https://youtube.googleapis.com/youtube/v3")
TIMEOUT = aiohttp.ClientTimeout(total=30)
MIN_INTERVAL = 0.25
PAGE = 50
COMMENTS_PAGE = 100
COMMENT_PAGES = 2
# Google allows 100 searches and 10,000 other requests a day for free.
MAX_SEARCHES = 60
MAX_REQUESTS = 5000

_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
_HANDLE = re.compile(r"@?[\w.\-·]{3,30}")
_CHANNEL_ID = re.compile(r"UC[\w-]{22}")
_KEY_REASONS = {
    "keyInvalid",
    "keyExpired",
    "accessNotConfigured",
    "ipRefererBlocked",
    "API_KEY_INVALID",
    "API_KEY_EXPIRED",
    "SERVICE_DISABLED",
    "API_KEY_SERVICE_BLOCKED",
    "API_KEY_IP_ADDRESS_BLOCKED",
    "API_KEY_HTTP_REFERRER_BLOCKED",
}
_LIMIT_REASONS = {
    "quotaExceeded",
    "dailyLimitExceeded",
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "RATE_LIMIT_EXCEEDED",
}


class CommentsDisabledError(NotFoundError):
    """There are no comments to search."""


class QuotaError(RateLimitedError):
    """The own limit, which is below the free one, is reached."""


@dataclass(frozen=True, slots=True)
class Channel:
    """A channel and the list of its uploads."""

    id: str
    uploads: str | None


@dataclass(frozen=True, slots=True)
class Video:
    """A public video. Kept in memory only."""

    id: str
    title: str
    channel_id: str
    channel: str
    published: str | None
    duration_ms: int | None
    views: int | None
    description: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class VideoComment:
    """What a comment says, without who wrote it. Never kept."""

    id: str
    video_id: str
    text: str = field(repr=False)
    # What a reply answers, because the time is often in the question.
    question: str = field(default="", repr=False)
    # All replies, and whether some of them were left out.
    replies: int = 0
    complete: bool = True


def normalize_channel(value: str) -> str | None:
    """Return the handle or the ID of a channel, or None when it cannot be one."""
    value = value.strip()
    if "/" in value:
        try:
            url = URL(value if "://" in value else f"https://{value}")
        except ValueError:
            return None
        if url.host not in ("youtube.com", "www.youtube.com", "m.youtube.com"):
            return None
        parts = [part for part in url.path.split("/") if part]
        if parts[:1] == ["channel"]:
            parts = parts[1:]
        elif not parts or not parts[0].startswith("@"):
            return None
        value = parts[0] if parts else ""
    if _CHANNEL_ID.fullmatch(value):
        return value
    if _HANDLE.fullmatch(value):
        return f"@{value.removeprefix('@')}"
    return None


class YouTubeClient:
    """Fetch public data with an API key and stay below the free limit."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        key: str,
        *,
        searches: Iterable[float] = (),
        requests: Iterable[float] = (),
    ) -> None:
        """Initialize the client with the times of earlier requests."""
        self._session = session
        self._key = key
        self.searches = LikesBudget(searches, limit=MAX_SEARCHES)
        self.requests = LikesBudget(requests, limit=MAX_REQUESTS)
        self._throttle = asyncio.Lock()
        self._next_request = 0.0

    async def async_get_channel(self, channel: str) -> Channel:
        """Look up a handle or an ID. This also proves that the key works."""
        name = "id" if _CHANNEL_ID.fullmatch(channel) else "forHandle"
        params = {"part": "contentDetails", name: channel}
        data = await self._async_get("channels", **params)
        for item in _items(data):
            if isinstance(found := item.get("id"), str):
                uploads = _dig(item, "contentDetails", "relatedPlaylists", "uploads")
                return Channel(found, uploads if isinstance(uploads, str) else None)
        raise NotFoundError("Not found")

    async def async_search(
        self, term: str, *, newest: bool = False, sets_only: bool = False
    ) -> tuple[str, ...]:
        """Search videos by words and return the IDs of the first page."""
        params = {"part": "snippet", "type": "video", "q": term}
        if newest:
            params["order"] = "date"
        if sets_only:
            params["videoDuration"] = "long"
        data = await self._async_get("search", maxResults=str(PAGE), **params)
        ids = (_dig(item, "id", "videoId") for item in _items(data))
        return tuple(dict.fromkeys(i for i in ids if isinstance(i, str)))

    async def async_get_uploads(
        self, playlist: str, page: str | None = None
    ) -> tuple[tuple[str, ...], str | None]:
        """Return the IDs on a page of a playlist and the next page."""
        params = {"pageToken": page} if page else {}
        data = await self._async_get(
            "playlistItems",
            part="contentDetails",
            playlistId=playlist,
            maxResults=str(PAGE),
            **params,
        )
        ids = (_dig(item, "contentDetails", "videoId") for item in _items(data))
        following = data.get("nextPageToken")
        return (
            tuple(i for i in ids if isinstance(i, str)),
            following if isinstance(following, str) else None,
        )

    async def async_get_videos(self, ids: Iterable[str]) -> tuple[Video, ...]:
        """Fetch videos. Those that are gone are left out."""
        ids = list(ids)
        found: list[Video] = []
        for start in range(0, len(ids), PAGE):
            data = await self._async_get(
                "videos",
                part="snippet,contentDetails,statistics",
                id=",".join(ids[start : start + PAGE]),
                maxResults=str(PAGE),
            )
            found += [video for item in _items(data) if (video := _video(item))]
        return tuple(found)

    async def async_search_comments(
        self, channel: str, term: str
    ) -> tuple[VideoComment, ...]:
        """Search the comments on all videos of a channel."""
        found: list[VideoComment] = []
        params: dict[str, str] = {}
        for _ in range(COMMENT_PAGES):
            data = await self._async_get(
                "commentThreads",
                part="snippet,replies",
                allThreadsRelatedToChannelId=channel,
                searchTerms=term,
                textFormat="plainText",
                maxResults=str(COMMENTS_PAGE),
                **params,
            )
            for item in _items(data):
                found += _comments(item)
            if not isinstance(following := data.get("nextPageToken"), str):
                break
            params = {"pageToken": following}
        return tuple(found)

    async def async_get_replies(self, thread: VideoComment) -> tuple[VideoComment, ...]:
        """Fetch the replies to a comment."""
        found: list[VideoComment] = []
        params: dict[str, str] = {}
        for _ in range(COMMENT_PAGES):
            data = await self._async_get(
                "comments",
                part="snippet",
                parentId=thread.id,
                textFormat="plainText",
                maxResults=str(COMMENTS_PAGE),
                **params,
            )
            for item in _items(data):
                key, text = item.get("id"), _dig(item, "snippet", "textDisplay")
                if isinstance(key, str) and isinstance(text, str):
                    found.append(VideoComment(key, thread.video_id, text, thread.text))
            if not isinstance(following := data.get("nextPageToken"), str):
                break
            params = {"pageToken": following}
        return tuple(found)

    async def async_existing_comments(self, ids: Iterable[str]) -> set[str]:
        """Return which comments are still there."""
        ids = list(ids)
        found: set[str] = set()
        for start in range(0, len(ids), PAGE):
            data = await self._async_get(
                "comments", part="id", id=",".join(ids[start : start + PAGE])
            )
            keys = (item.get("id") for item in _items(data))
            found |= {key for key in keys if isinstance(key, str)}
        return found

    async def _async_get(self, path: str, **params: str) -> dict[str, Any]:
        budget = self.searches if path == "search" else self.requests
        if budget.left <= 0:
            raise QuotaError("Own daily limit for YouTube is reached", 3600)
        budget.take()
        async with self._throttle:
            delay = self._next_request - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_request = time.monotonic() + MIN_INTERVAL
        # The key goes in a header, so that it is in no address and no log.
        try:
            async with self._session.get(
                (BASE / path).with_query(params),
                headers={"Accept": "application/json", "X-Goog-Api-Key": self._key},
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                status = response.status
                try:
                    data = await response.json(content_type=None)
                except ValueError:
                    data = None
        except aiohttp.ClientError, TimeoutError:
            raise ApiError("YouTube could not be reached") from None
        if status == 200 and isinstance(data, dict):
            return data
        reasons = _reasons(data)
        if status == 401 or reasons & _KEY_REASONS:
            raise AuthError("YouTube rejected the key")
        if status == 429 or reasons & _LIMIT_REASONS:
            raise RateLimitedError("YouTube limit reached", 3600)
        if "commentsDisabled" in reasons:
            raise CommentsDisabledError("Comments are turned off")
        if status == 404:
            raise NotFoundError("Not found")
        raise ApiError(f"YouTube answered with status {status}")


def _dig(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def _items(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    items = data.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _reasons(data: Any) -> set[str]:
    """Return why a request failed, in the old and the new form."""
    found: set[str] = set()
    for name in ("errors", "details"):
        rows = _dig(data, "error", name)
        if isinstance(rows, list):
            found |= {r for row in rows if isinstance(r := _dig(row, "reason"), str)}
    return found


def _number(value: Any) -> int | None:
    return int(value) if isinstance(value, str) and value.isdecimal() else None


def _duration(value: Any) -> int | None:
    if not isinstance(value, str) or not (match := _DURATION.fullmatch(value)):
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    total = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    # A live stream that runs or is planned has no length yet.
    return total * 1000 or None


def _video(item: dict[str, Any]) -> Video | None:
    snippet = item.get("snippet")
    texts = [item.get("id")] + [
        _dig(snippet, name) for name in ("title", "channelId", "channelTitle")
    ]
    if not all(isinstance(text, str) for text in texts):
        return None
    published, description = _dig(snippet, "publishedAt"), _dig(snippet, "description")
    return Video(
        *texts,
        published=published if isinstance(published, str) else None,
        duration_ms=_duration(_dig(item, "contentDetails", "duration")),
        views=_number(_dig(item, "statistics", "viewCount")),
        description=description if isinstance(description, str) else "",
    )


def _comments(thread: dict[str, Any]) -> list[VideoComment]:
    video = _dig(thread, "snippet", "videoId")
    top = _dig(thread, "snippet", "topLevelComment")
    replies = _dig(thread, "replies", "comments")
    if not isinstance(video, str):
        return []
    replies = replies if isinstance(replies, list) else []
    question = _dig(top, "snippet", "textDisplay")
    total = _dig(thread, "snippet", "totalReplyCount")
    total = total if isinstance(total, int) else len(replies)
    found = []
    for item in (top, *replies):
        key, text = _dig(item, "id"), _dig(item, "snippet", "textDisplay")
        if isinstance(key, str) and isinstance(text, str):
            if item is top:
                complete = total <= len(replies)
                found.append(VideoComment(key, video, text, "", total, complete))
            else:
                asked = question if isinstance(question, str) else ""
                found.append(VideoComment(key, video, text, asked))
    return found
