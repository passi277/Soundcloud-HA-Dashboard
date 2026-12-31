"""Read-only client for the public API."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
import time
from typing import Any, Literal

import aiohttp
from yarl import URL

from .auth import TIMEOUT, TokenManager, parse_seconds
from .budget import LikesBudget
from .exceptions import ApiError, AuthError, NotFoundError, RateLimitedError
from .models import (
    Account,
    CommentMark,
    CommentText,
    FoundAccount,
    FoundPlaylist,
    FoundSet,
    FoundTrack,
    Listing,
    Profile,
    Track,
    TrackPage,
    comment_position,
)

BASE_URL = URL("https://api.soundcloud.com")
PAGE_SIZE = 200
MAX_PAGES = 50
# Search windows with more results than this are split by the caller.
MAX_SEARCH_PAGES = 5
MAX_PLAYLIST_TRACK_PAGES = 10
MAX_PLAYLIST_PAGES = 2
MAX_COMMENT_PAGES = 3
ALL_ACCESS = "playable,preview,blocked"
MAX_REDIRECTS = 3
MAX_ATTEMPTS = 4

# The general limit is about 100 requests per minute, and rejected requests
# may count too. One request per second leaves room.
MIN_INTERVAL = 1.0
# Wait for short limits inline, hand longer ones to the caller.
MAX_INLINE_WAIT = 65.0


def is_api_url(url: URL) -> bool:
    """Return whether the token may be sent to this URL."""
    return (
        url.scheme == "https"
        and url.host == BASE_URL.host
        and url.port == 443
        and url.user is None
        and url.password is None
    )


class RadarClient:
    """Fetch public data. Contains no writing calls on purpose."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tokens: TokenManager,
        *,
        likes_budget: LikesBudget | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._tokens = tokens
        self.likes_budget = likes_budget or LikesBudget()
        self._sleep = sleep
        self._throttle = asyncio.Lock()
        self._next_request = 0.0

    async def async_resolve_profile(self, profile_url: str) -> Profile:
        """Find the profile behind a public profile URL."""
        data = await self._async_get(
            BASE_URL.with_path("/resolve").with_query(url=profile_url)
        )
        if data.get("kind") != "user":
            raise NotFoundError("The URL does not belong to a profile")
        return Profile.from_api(data)

    async def async_get_profile(self, user_urn: str) -> Profile:
        """Fetch a profile."""
        return Profile.from_api(await self._async_get(BASE_URL / "users" / user_urn))

    async def async_get_account(self, user_urn: str) -> Account | None:
        """Fetch an account, or None when it no longer exists."""
        try:
            return Account.from_api(
                await self._async_get(BASE_URL / "users" / user_urn)
            )
        except NotFoundError:
            return None

    async def async_track_exists(self, track_urn: str) -> bool:
        """Return whether a track is still public."""
        try:
            await self._async_get(BASE_URL / "tracks" / track_urn)
        except NotFoundError:
            return False
        return True

    async def async_get_tracks(
        self, user_urn: str, *, max_pages: int = MAX_PAGES
    ) -> TrackPage:
        """Fetch the public tracks of a profile."""
        items, complete = await self._async_get_all(
            (BASE_URL / "users" / user_urn / "tracks").with_query(
                # Blocked tracks are left out by default.
                access="playable,preview,blocked",
                limit=str(PAGE_SIZE),
                linked_partitioning="true",
            ),
            max_pages=max_pages,
        )
        tracks: dict[str, Track] = {}
        for item in items:
            try:
                track = Track.from_api(item)
            except ApiError:
                complete = False
                continue
            tracks[track.urn] = track
        return TrackPage(tuple(tracks.values()), complete)

    async def async_get_likers(self, track_urn: str) -> Listing[Account]:
        """Fetch the accounts that like a track."""
        return await self._async_get_accounts(
            (BASE_URL / "tracks" / track_urn / "favoriters").with_query(
                limit=str(PAGE_SIZE), linked_partitioning="true"
            )
        )

    async def async_get_reposters(self, track_urn: str) -> Listing[Account]:
        """Fetch the accounts that reposted a track."""
        # Paging is not documented as a parameter here, only in the response.
        listing = await self._async_get_accounts(
            (BASE_URL / "tracks" / track_urn / "reposters").with_query(
                limit=str(PAGE_SIZE)
            )
        )
        # Exactly one full page probably means that the rest is missing.
        return Listing(
            listing.items, listing.complete and len(listing.items) != PAGE_SIZE
        )

    async def async_get_followers(self, user_urn: str) -> Listing[Account]:
        """Fetch the accounts that follow a profile."""
        # As above, paging is only documented in the response.
        listing = await self._async_get_accounts(
            (BASE_URL / "users" / user_urn / "followers").with_query(
                limit=str(PAGE_SIZE)
            )
        )
        return Listing(
            listing.items, listing.complete and len(listing.items) != PAGE_SIZE
        )

    async def async_search_accounts(self, term: str) -> Listing[FoundAccount]:
        """Search accounts by words. Only the first page is read."""
        items, complete = await self._async_get_all(
            (BASE_URL / "users").with_query(
                q=term, limit=str(PAGE_SIZE), linked_partitioning="true"
            ),
            max_pages=1,
        )
        found: list[FoundAccount] = []
        for item in items:
            try:
                found.append(FoundAccount.from_api(item))
            except ApiError:
                continue
        return Listing(tuple(found), complete)

    async def async_get_found_account(self, user_urn: str) -> FoundAccount:
        """Fetch an account with the text of its profile."""
        return FoundAccount.from_api(
            await self._async_get(BASE_URL / "users" / user_urn)
        )

    async def async_get_links(self, user_urn: str) -> tuple[str, ...]:
        """Fetch title and address of the links in a profile."""
        # The only list that comes without a surrounding object.
        data = await self._async_get_any(
            (BASE_URL / "users" / user_urn / "web-profiles").with_query(
                limit=str(PAGE_SIZE)
            )
        )
        if not isinstance(data, list):
            raise ApiError("API sent an unexpected response")
        return tuple(
            text
            for item in data
            if isinstance(item, dict)
            for key in ("title", "url")
            if isinstance(text := item.get(key), str) and text
        )

    async def async_get_account_playlists(
        self, user_urn: str
    ) -> Listing[FoundPlaylist]:
        """Fetch the latest playlists of an account, without their tracks."""
        return await self._async_get_playlists(
            (BASE_URL / "users" / user_urn / "playlists").with_query(
                show_tracks="false",
                limit=str(PAGE_SIZE),
                linked_partitioning="true",
            ),
            max_pages=1,
        )

    async def async_get_playlist(self, playlist_urn: str) -> FoundPlaylist:
        """Fetch a playlist without its tracks."""
        return FoundPlaylist.from_api(
            await self._async_get(
                (BASE_URL / "playlists" / playlist_urn).with_query(show_tracks="false")
            )
        )

    async def async_search_playlists(self, term: str) -> Listing[FoundPlaylist]:
        """Search playlists by words, without their tracks."""
        return await self._async_get_playlists(
            (BASE_URL / "playlists").with_query(
                q=term,
                show_tracks="false",
                limit=str(PAGE_SIZE),
                linked_partitioning="true",
            ),
            max_pages=MAX_PLAYLIST_PAGES,
        )

    async def _async_get_playlists(
        self, url: URL, *, max_pages: int
    ) -> Listing[FoundPlaylist]:
        items, complete = await self._async_get_all(url, max_pages=max_pages)
        found: list[FoundPlaylist] = []
        for item in items:
            try:
                found.append(FoundPlaylist.from_api(item))
            except ApiError:
                continue
        return Listing(tuple(found), complete)

    async def async_get_playlist_tracks(
        self, playlist_urn: str, *, max_pages: int = MAX_PLAYLIST_TRACK_PAGES
    ) -> Listing[FoundTrack]:
        """Fetch the tracks of a playlist, also to find the own ones in it."""
        items, complete = await self._async_get_all(
            (BASE_URL / "playlists" / playlist_urn / "tracks").with_query(
                access="playable,preview,blocked", linked_partitioning="true"
            ),
            max_pages=max_pages,
        )
        found: list[FoundTrack] = []
        for item in items:
            try:
                found.append(FoundTrack.from_api(item))
            except ApiError:
                complete = False
        return Listing(tuple(found), complete)

    async def async_get_comment_marks(self, track_urn: str) -> Listing[CommentMark]:
        """Fetch the positions of the comments on a track, without their text."""
        items, complete = await self._async_get_all(
            (BASE_URL / "tracks" / track_urn / "comments").with_query(
                limit=str(PAGE_SIZE), linked_partitioning="true"
            )
        )
        marks: list[CommentMark] = []
        for item in items:
            try:
                marks.append(CommentMark.from_api(item))
            except ApiError:
                complete = False
        return Listing(tuple(marks), complete)

    async def async_get_comment_texts(self, track_urn: str) -> tuple[CommentText, ...]:
        """Fetch what the comments on a track say, without who wrote them."""
        items, _ = await self._async_get_all(
            (BASE_URL / "tracks" / track_urn / "comments").with_query(
                limit=str(PAGE_SIZE), linked_partitioning="true"
            ),
            max_pages=MAX_COMMENT_PAGES,
        )
        return tuple(
            CommentText(body, comment_position(item))
            for item in items
            if isinstance(body := item.get("body"), str)
        )

    async def async_search_sets(
        self, term: str, min_duration_ms: int
    ) -> tuple[FoundSet, ...]:
        """Search long uploads by words. Only the first page is read."""
        return await self._async_get_sets(
            (BASE_URL / "tracks").with_query(
                {
                    "q": term,
                    "duration[from]": str(min_duration_ms),
                    "access": ALL_ACCESS,
                    "limit": str(PAGE_SIZE),
                    "linked_partitioning": "true",
                }
            )
        )

    async def async_get_sets(self, user_urn: str) -> tuple[FoundSet, ...]:
        """Fetch the latest uploads of an account with their descriptions."""
        return await self._async_get_sets(
            (BASE_URL / "users" / user_urn / "tracks").with_query(
                access=ALL_ACCESS, limit=str(PAGE_SIZE), linked_partitioning="true"
            )
        )

    async def async_look_up_sets(self, urns: Iterable[str]) -> tuple[FoundSet, ...]:
        """Fetch uploads by their URN, at most one page of them."""
        return await self._async_get_sets(
            (BASE_URL / "tracks").with_query(
                urns=",".join(urns),
                access=ALL_ACCESS,
                limit=str(PAGE_SIZE),
                linked_partitioning="true",
            )
        )

    async def _async_get_sets(self, url: URL) -> tuple[FoundSet, ...]:
        items, _ = await self._async_get_all(url, max_pages=1)
        return tuple(_sets(items))

    async def async_search_tracks(
        self,
        field: Literal["genres", "tags"],
        term: str,
        start: datetime,
        end: datetime,
        max_pages: int = MAX_SEARCH_PAGES,
        inspect: Callable[[FoundSet], None] | None = None,
    ) -> Listing[FoundTrack]:
        """Search tracks by genre or tag that were uploaded in a period.

        The listing is incomplete when there were more results than were read.
        Descriptions are not kept, so whoever needs them has to look at once.
        """
        items, complete = await self._async_get_all(
            (BASE_URL / "tracks").with_query(
                {
                    field: term,
                    "created_at[from]": _search_time(start),
                    "created_at[to]": _search_time(end),
                    "access": "playable,preview,blocked",
                    "limit": str(PAGE_SIZE),
                    "linked_partitioning": "true",
                }
            ),
            max_pages=max_pages,
        )
        if inspect:
            for upload in _sets(items):
                inspect(upload)
        found: dict[str, FoundTrack] = {}
        for item in items:
            try:
                result = FoundTrack.from_api(item)
            except ApiError:
                # Unusable, and searching again would not change that.
                continue
            found[result.track.urn] = result
        return Listing(tuple(found.values()), complete)

    async def _async_get_accounts(self, url: URL) -> Listing[Account]:
        items, complete = await self._async_get_all(url)
        accounts: dict[str, Account] = {}
        for item in items:
            try:
                account = Account.from_api(item)
            except ApiError:
                # A deleted account must not break the whole list.
                complete = False
                continue
            accounts[account.urn] = account
        return Listing(tuple(accounts.values()), complete)

    async def _async_get_all(
        self, url: URL, *, max_pages: int = MAX_PAGES
    ) -> tuple[list[dict[str, Any]], bool]:
        """Follow the pages of a list.

        The second value is False when the list may have gaps, so that callers
        never mistake a missing entry for a deleted one.
        """
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for _ in range(max_pages):
            seen.add(str(url))
            data = await self._async_get(url)
            collection = data.get("collection")
            if not isinstance(collection, list):
                raise ApiError("Response contains no list")
            items.extend(item for item in collection if isinstance(item, dict))
            next_href = data.get("next_href")
            # Some lists offer another page even after the last entry.
            if not next_href or not collection:
                return items, True
            try:
                url = URL(next_href, encoded=True)
            except TypeError, ValueError:
                return items, False
            if not is_api_url(url) or str(url) in seen:
                return items, False
        return items, False

    async def _async_get(self, url: URL) -> dict[str, Any]:
        """Fetch a JSON object."""
        data = await self._async_get_any(url)
        if not isinstance(data, dict):
            raise ApiError("API sent an unexpected response")
        return data

    async def _async_get_any(self, url: URL) -> dict[str, Any] | list[Any]:
        """Fetch JSON data, following redirects inside the API only."""
        for _ in range(MAX_REDIRECTS + 1):
            result = await self._async_request(url)
            if not isinstance(result, URL):
                return result
            url = result
        raise ApiError("Too many redirects")

    async def _async_request(self, url: URL) -> dict[str, Any] | list[Any] | URL:
        """Send one request with retries. Return the data or a redirect target."""
        if not is_api_url(url):
            raise ApiError("Refused to send the token to another host")

        rejected: str | None = None
        problem = "API could not be reached"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            token = await self._tokens.async_get_token(rejected)
            if url.path.endswith("/favoriters"):
                self.likes_budget.take()
            await self._async_wait_for_slot()
            # "from None" keeps request headers out of tracebacks.
            try:
                async with self._session.get(
                    url,
                    headers={
                        "Accept": "application/json; charset=utf-8",
                        "Authorization": f"OAuth {token}",
                    },
                    timeout=TIMEOUT,
                    allow_redirects=False,
                ) as response:
                    status = response.status
                    headers = response.headers
                    data: Any = None
                    if status == 200:
                        try:
                            data = await response.json(content_type=None)
                        except ValueError:
                            raise ApiError("API sent invalid JSON") from None
            except aiohttp.ClientError, TimeoutError:
                if attempt < MAX_ATTEMPTS:
                    await self._sleep(2**attempt)
                continue

            if status == 200:
                if not isinstance(data, dict | list):
                    raise ApiError("API sent an unexpected response")
                return data
            if status in (301, 302, 303, 307, 308):
                try:
                    return url.join(URL(headers["Location"], encoded=True))
                except KeyError, ValueError:
                    raise ApiError("API sent an invalid redirect") from None
            if status == 401:
                if rejected is not None:
                    raise AuthError("API rejected a new token")
                rejected = token
                continue
            if status == 404:
                raise NotFoundError("Not found")
            if status == 429:
                wait = _limit_wait(headers)
                if wait > MAX_INLINE_WAIT or attempt == MAX_ATTEMPTS:
                    raise RateLimitedError("API rate limit reached", wait)
                await self._sleep(wait)
                continue
            problem = f"API answered with status {status}"
            if status < 500:
                raise ApiError(problem)
            if attempt < MAX_ATTEMPTS:
                wait = parse_seconds(headers.get("Retry-After")) or 2**attempt
                await self._sleep(min(wait, MAX_INLINE_WAIT))
        raise ApiError(problem)

    async def _async_wait_for_slot(self) -> None:
        """Space out requests."""
        async with self._throttle:
            delay = self._next_request - time.monotonic()
            if delay > 0:
                await self._sleep(delay)
            self._next_request = time.monotonic() + MIN_INTERVAL


def _sets(items: Iterable[dict[str, Any]]) -> list[FoundSet]:
    found = []
    for item in items:
        try:
            found.append(FoundSet.from_api(item))
        except ApiError:
            continue
    return found


def _search_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _limit_wait(headers: Any) -> float:
    """Return how long a 429 response asks to wait."""
    if (seconds := parse_seconds(headers.get("Retry-After"))) is not None:
        return max(seconds, 1.0)
    if (reset := parse_seconds(headers.get("X-Ratelimit-Reset"))) is not None:
        return min(max(reset - time.time() + 1, 1.0), 86400.0)
    return 60.0
