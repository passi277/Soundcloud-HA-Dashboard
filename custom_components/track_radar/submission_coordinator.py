"""Coordinator for accounts that take tracks of others."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ApiError,
    AuthError,
    FoundAccount,
    RadarClient,
    RateLimitedError,
    Track,
)
from .const import DOMAIN, LOGGER
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .genres import GENRES
from .playlist_coordinator import PlaylistsCoordinator
from .playlists import MIN_FIT, candidates
from .progress import Progress, tracked
from .scene import belongs_to_scene
from .submissions import Submission, asks_for_money, find_hints, names_genre, rank

SCAN_INTERVAL = timedelta(days=7)
RETRY_INTERVAL = timedelta(hours=6)
WORDS = ("submit", "demo", "promo", "premiere")
# Each costs up to two requests, and up to four for those that remain.
MAX_OWNERS = 40
MAX_ACCOUNTS = 30
PLAYLISTS_EACH = 2


class SubmissionsCoordinator(DataUpdateCoordinator[list[Submission] | None]):
    """Search such accounts once a week. Nothing of it is ever stored."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        playlists: PlaylistsCoordinator,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar submissions",
            update_interval=SCAN_INTERVAL,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._playlists = playlists
        self.data = None

    @tracked
    async def _async_update_data(self) -> list[Submission]:
        self.update_interval = RETRY_INTERVAL
        try:
            result = await self._async_find()
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except ApiError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self.update_interval = SCAN_INTERVAL
        return result

    async def _async_find(self) -> list[Submission]:
        own_urn = self._counters.data.profile.urn
        # Who runs a matching playlist is the best bet, and its fit is known.
        fits: dict[str, float] = {}
        for match in self._playlists.data or ():
            if match.owner_urn and match.owner_urn != own_urn:
                fits[match.owner_urn] = max(match.fit, fits.get(match.owner_urn, 0))
        found: dict[str, FoundAccount] = {}
        owners = list(fits)[:MAX_OWNERS]
        self.progress.step("owners", len(owners))
        for urn in owners:
            self.progress.advance()
            if account := await self._async_owner(urn):
                found[urn] = account
        names = (*(genre.name for genre in GENRES), "Rave")
        self.progress.step("search", len(names) * len(WORDS))
        for name in names:
            for word in WORDS:
                self.progress.advance()
                listing = await self._client.async_search_accounts(f"{name} {word}")
                for account in listing.items:
                    if account.urn != own_urn and find_hints(
                        account.username, account.text
                    ):
                        found.setdefault(account.urn, account)

        result: list[Submission] = []
        ranked = rank(found.values(), MAX_ACCOUNTS)
        self.progress.step("check", len(ranked))
        for account in ranked:
            self.progress.advance()
            fit = fits.get(account.urn)
            if fit is None:
                fit = await self._async_fit(account)
            if fit < MIN_FIT if fit is not None else not names_genre(account):
                continue
            result.append(
                Submission(
                    name=account.username,
                    urn=account.urn,
                    url=account.permalink_url,
                    followers=account.followers,
                    hints=find_hints(account.username, account.text),
                    paid=asks_for_money(account.text),
                    fit=fit,
                )
            )
        return sorted(result, key=lambda s: -(s.followers or 0))

    async def _async_owner(self, urn: str) -> FoundAccount | None:
        """Return the owner of a playlist if the profile or its links have a hint."""
        try:
            account = await self._client.async_get_found_account(urn)
            if find_hints(account.username, account.text):
                return account
            links = await self._client.async_get_links(urn)
        except AuthError, RateLimitedError:
            raise
        except ApiError:
            # Deleted by now.
            return None
        account = replace(account, text="\n".join((account.text, *links)))
        return account if find_hints(account.username, account.text) else None

    async def _async_fit(self, account: FoundAccount) -> float | None:
        """Return the share of scene tracks in the playlists, or in the uploads."""
        best: float | None = None
        try:
            if account.playlists != 0:
                listing = await self._client.async_get_account_playlists(account.urn)
                for playlist in candidates(
                    listing.items,
                    self._counters.data.profile.urn,
                    dt_util.utcnow(),
                    PLAYLISTS_EACH,
                ):
                    tracks = await self._client.async_get_playlist_tracks(
                        playlist.urn, max_pages=1
                    )
                    share = self._share([item.track for item in tracks.items])
                    if share is not None:
                        best = max(share, best or 0)
            if best is None and account.tracks != 0:
                uploads = await self._client.async_get_tracks(account.urn, max_pages=1)
                best = self._share(uploads.tracks)
        except AuthError, RateLimitedError:
            raise
        except ApiError:
            # Deleted or private by now.
            pass
        return best

    def _share(self, tracks: list[Track] | tuple[Track, ...]) -> float | None:
        if not tracks:
            return None
        return sum(
            any(belongs_to_scene(track, scene) for scene in self._playlists.scenes)
            for track in tracks
        ) / len(tracks)
