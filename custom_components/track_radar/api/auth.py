"""Token handling for the client credentials flow."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Any

import aiohttp

from .exceptions import ApiError, AuthError, RateLimitedError

TOKEN_URL = "https://secure.soundcloud.com/oauth/token"
TIMEOUT = aiohttp.ClientTimeout(total=30)
EXPIRY_MARGIN = 60

# The API allows 50 new tokens per app in 12 hours. Stop a bit earlier.
TOKEN_WINDOW = 12 * 3600
TOKEN_BUDGET = 40

TokenState = dict[str, Any]


class TokenManager:
    """Get, renew and reuse access tokens.

    ``state`` is a JSON-compatible dict. It is handed to ``save`` right after
    each change, because a refresh token can be used only once.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        client_id: str,
        client_secret: str,
        *,
        state: TokenState | None = None,
        save: Callable[[TokenState], Awaitable[None]] | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        """Initialize, ignoring a stored state of another app."""
        self._session = session
        self._client_id = client_id
        self._client_secret = client_secret
        self._save = save
        self._now = now
        self._lock = asyncio.Lock()
        self._state: TokenState = (
            dict(state) if state and state.get("client_id") == client_id else {}
        )

    async def async_get_token(self, rejected: str | None = None) -> str:
        """Return a valid access token.

        Pass the token that was just answered with 401 as ``rejected`` to have
        it replaced. Parallel callers share one renewal.
        """
        async with self._lock:
            token = self._state.get("access_token")
            if (
                token
                and token != rejected
                and self._state.get("expires_at", 0) - EXPIRY_MARGIN > self._now()
            ):
                return token
            return await self._async_renew()

    async def _async_renew(self) -> str:
        if refresh_token := self._state.pop("refresh_token", None):
            try:
                return await self._async_request(
                    {
                        "grant_type": "refresh_token",
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "refresh_token": refresh_token,
                    },
                    None,
                )
            except AuthError:
                # Used up or expired: ask for a fresh token instead.
                pass
        return await self._async_request(
            {"grant_type": "client_credentials"},
            aiohttp.encode_basic_auth(self._client_id, self._client_secret),
        )

    async def _async_request(
        self, data: dict[str, str], authorization: str | None
    ) -> str:
        now = self._now()
        issued = [t for t in self._state.get("issued", []) if t > now - TOKEN_WINDOW]
        if len(issued) >= TOKEN_BUDGET:
            raise RateLimitedError(
                "Token budget for 12 hours is used up",
                max(issued[0] + TOKEN_WINDOW - now, 60),
            )

        headers = {"Accept": "application/json; charset=utf-8"}
        if authorization:
            headers["Authorization"] = authorization

        # Errors are raised "from None": aiohttp exceptions can carry the
        # request headers, which contain the credentials.
        try:
            async with self._session.post(
                TOKEN_URL,
                data=data,
                headers=headers,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                status = response.status
                retry_after = parse_seconds(response.headers.get("Retry-After"))
                try:
                    payload = await response.json(content_type=None)
                except ValueError:
                    payload = None
        except aiohttp.ClientError, TimeoutError:
            raise ApiError("Token server could not be reached") from None

        if status == 429:
            raise RateLimitedError("Token rate limit reached", retry_after or 3600)
        # 403 is not a verdict on the credentials: the CDN in front of the
        # token server also uses it for blocked or overloaded clients.
        if status in (400, 401):
            raise AuthError("Credentials were rejected")
        if status != 200 or not isinstance(payload, dict):
            raise ApiError(f"Token server answered with status {status}")
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise ApiError("Token server sent no access token")

        expires_in = payload.get("expires_in")
        self._state = {
            "client_id": self._client_id,
            "access_token": token,
            "refresh_token": payload.get("refresh_token"),
            "expires_at": now
            + (expires_in if isinstance(expires_in, int | float) else 3600),
            "issued": [*issued, now],
        }
        if self._save:
            await self._save(dict(self._state))
        return token


def parse_seconds(value: str | None) -> float | None:
    """Parse a header that holds a number of seconds."""
    try:
        seconds = float(value) if value else None
    except ValueError:
        return None
    return seconds if seconds is not None and 0 <= seconds < 1e10 else None
