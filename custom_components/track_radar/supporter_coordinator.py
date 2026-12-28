"""Coordinator for likes, reposts and comments of other accounts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Account,
    ApiError,
    AuthError,
    CommentMark,
    LikesBudgetError,
    Listing,
    RadarClient,
    RateLimitedError,
    Track,
)
from .audience import places
from .const import (
    CONF_EXCLUDED_ACCOUNTS,
    CONF_EXCLUDED_WORDS,
    CONF_KNOWN_FOLLOWERS,
    CONF_MAX_TRACK_MINUTES,
    CONF_RETENTION_DAYS,
    CONF_SUPERFAN_TRACKS,
    DEFAULT_EXCLUDED_WORDS,
    DEFAULT_KNOWN_FOLLOWERS,
    DEFAULT_MAX_TRACK_MINUTES,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_SUPERFAN_TRACKS,
    DOMAIN,
    LOGGER,
    NEW_DAYS,
)
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .hotspots import Hotspot, find_hotspots
from .supporters import (
    LIKES,
    REPOSTS,
    SeenAccounts,
    Supporter,
    is_excluded,
    merge,
    superfans,
    well_known,
)

COMMENTS = "comments"
KINDS = (LIKES, REPOSTS, COMMENTS)


@dataclass(frozen=True, slots=True)
class SupportersData:
    """Result of one update. Names stay in memory and are never stored."""

    all: dict[str, Supporter]
    known: list[Supporter]
    superfans: list[Supporter]
    recent: list[Supporter]
    new: int
    hotspots: dict[str, list[Hotspot]]
    # Lists that are missing or have gaps.
    incomplete: int
    # Unknown until the list of followers was read once.
    known_followers: list[Account] | None
    followers_read: int
    places: dict[str, Any]


class SupportersCoordinator(DataUpdateCoordinator[SupportersData | None]):
    """Fetch once a day who supports the tracks."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        store: Store[dict[str, Any]],
        stored: dict[str, Any],
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar supporters",
            update_interval=timedelta(days=1),
            always_update=True,
        )
        self._client = client
        self._counters = counters
        self._store = store
        self._seen = SeenAccounts(stored.get("accounts"))
        self._accounts: dict[tuple[str, str], Listing[Account]] = {}
        self._comments: dict[str, Listing[CommentMark]] = {}
        self._followers: Listing[Account] | None = None
        options = entry.options
        self.threshold: int = options.get(CONF_KNOWN_FOLLOWERS, DEFAULT_KNOWN_FOLLOWERS)
        self._superfan_tracks: int = options.get(
            CONF_SUPERFAN_TRACKS, DEFAULT_SUPERFAN_TRACKS
        )
        self._excluded: list[str] = options.get(CONF_EXCLUDED_ACCOUNTS, [])
        self._retention: int = options.get(CONF_RETENTION_DAYS, DEFAULT_RETENTION_DAYS)

    async def _async_update_data(self) -> SupportersData:
        tracks = self._counters.data.tracks
        # Forget accounts of tracks that are gone.
        self._accounts = {k: v for k, v in self._accounts.items() if k[0] in tracks}
        self._comments = {k: v for k, v in self._comments.items() if k in tracks}
        try:
            read, failed = await self._async_read_lists(list(tracks.values()))
            await self._async_read_followers()
            return self._evaluate(read, failed)
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        finally:
            # Also keep the used budget when the update failed, but write nothing
            # once the entry was removed.
            if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
                await self._store.async_save(self._as_dict())

    def _as_dict(self) -> dict[str, Any]:
        return {
            "accounts": self._seen.as_dict(),
            "likes_requests": self._client.likes_budget.used,
        }

    async def _async_read_lists(
        self, tracks: list[Track]
    ) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
        """Read all lists. One failing list does not stop the others."""
        read: set[tuple[str, str]] = set()
        failed: set[tuple[str, str]] = set()
        stopped: dict[str, ApiError] = {}
        error: ApiError | None = None
        for track in tracks:
            for kind in KINDS:
                key = (track.urn, kind)
                if kind in stopped:
                    failed.add(key)
                    continue
                try:
                    await self._async_read_list(track, kind)
                except AuthError:
                    raise
                except (LikesBudgetError, RateLimitedError) as err:
                    # No point in asking for more lists of this kind now.
                    stopped[kind] = error = err
                    failed.add(key)
                except ApiError as err:
                    error = err
                    failed.add(key)
                else:
                    read.add(key)
        if error is not None:
            LOGGER.debug("%d of %d lists failed", len(failed), len(failed) + len(read))
            if not read:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={"error": str(error)},
                    retry_after=getattr(error, "retry_after", None),
                ) from error
        return read, failed

    async def _async_read_followers(self) -> None:
        """Read the followers, or keep the last list when that fails."""
        try:
            self._followers = await self._client.async_get_followers(
                self._counters.data.profile.urn
            )
        except AuthError:
            raise
        except ApiError as err:
            LOGGER.debug("List of followers failed: %s", err)

    async def _async_read_list(self, track: Track, kind: str) -> None:
        """Read one list. A counter of 0 needs no request."""
        if kind == COMMENTS:
            self._comments[track.urn] = (
                Listing((), True)
                if track.comments == 0
                else await self._client.async_get_comment_marks(track.urn)
            )
            return
        if (track.likes if kind == LIKES else track.reposts) == 0:
            listing: Listing[Account] = Listing((), True)
        elif kind == LIKES:
            listing = await self._client.async_get_likers(track.urn)
        else:
            listing = await self._client.async_get_reposters(track.urn)
        self._accounts[track.urn, kind] = listing

    def _evaluate(
        self, read: set[tuple[str, str]], failed: set[tuple[str, str]]
    ) -> SupportersData:
        own_urn = self._counters.data.profile.urn
        supporters = merge(
            {key: listing.items for key, listing in self._accounts.items()},
            own_urn,
            self._excluded,
        )
        known = well_known(supporters.values(), self.threshold)
        today = dt_util.utcnow().date()
        options = self.config_entry.options
        new = self._seen.update(
            known,
            read={key for key in read if key[1] != COMMENTS},
            failed={key for key in failed if key[1] != COMMENTS},
            settings=[
                self.threshold,
                sorted(self._excluded),
                sorted(options.get(CONF_EXCLUDED_WORDS, DEFAULT_EXCLUDED_WORDS)),
                options.get(CONF_MAX_TRACK_MINUTES, DEFAULT_MAX_TRACK_MINUTES),
            ],
            today=today,
            retention_days=self._retention,
        )
        gaps = sum(
            not listing.complete
            for lists in (self._accounts, self._comments)
            for listing in lists.values()
        )
        return SupportersData(
            all=supporters,
            known=known,
            superfans=superfans(supporters.values(), self._superfan_tracks),
            recent=[
                s
                for s in known
                if s.new_since and (today - s.new_since).days < NEW_DAYS
            ],
            new=new,
            hotspots={
                urn: spots
                for urn, listing in self._comments.items()
                if (spots := find_hotspots(listing.items, ignore_urn=own_urn))
            },
            incomplete=gaps + len(failed),
            known_followers=None
            if self._followers is None
            else sorted(
                (
                    a
                    for a in self._followers.items
                    if (a.followers or 0) >= self.threshold
                    and a.urn != own_urn
                    and not is_excluded(a, self._excluded)
                ),
                key=lambda a: (-(a.followers or 0), a.username.casefold()),
            ),
            followers_read=len(self._followers.items) if self._followers else 0,
            places=places(
                self._followers.items if self._followers else (),
                (
                    account
                    for listing in self._accounts.values()
                    for account in listing.items
                    if account.urn != own_urn
                ),
            ),
        )

    def follower_rows(self) -> list[dict[str, Any]]:
        """Describe the well-known followers. Never store or log the result."""
        data = self.data
        return [
            {
                "name": account.username,
                "url": account.permalink_url,
                "followers": account.followers,
                "tracks": len(data.all[account.urn].tracks)
                if account.urn in data.all
                else 0,
            }
            for account in (data.known_followers if data else None) or ()
        ]

    def titles(self, urns: set[str]) -> list[str]:
        """Return the titles of the user's own tracks."""
        tracks = self._counters.data.tracks
        return sorted(tracks[urn].title for urn in urns if urn in tracks)

    def as_row(self, supporter: Supporter) -> dict[str, Any]:
        """Describe an account for a table. Never store or log the result."""
        return {
            "name": supporter.username,
            "url": supporter.permalink_url,
            "followers": supporter.followers,
            "liked": self.titles(supporter.liked),
            "reposted": self.titles(supporter.reposted),
            "new_since": supporter.new_since.isoformat()
            if supporter.new_since
            else None,
        }

    def hotspot_rows(self) -> list[dict[str, Any]]:
        """Describe the hotspots, the one with the most people first."""
        tracks = self._counters.data.tracks
        rows = [
            {
                "track": tracks[urn].title,
                "url": tracks[urn].permalink_url,
                "start": format_position(spot.start_ms),
                "end": format_position(spot.end_ms),
                "people": spot.people,
            }
            for urn, spots in (self.data.hotspots if self.data else {}).items()
            if urn in tracks
            for spot in spots
        ]
        return sorted(rows, key=lambda row: -row["people"])


def format_position(position_ms: int) -> str:
    """Return a position as minutes and seconds."""
    return f"{position_ms // 60_000}:{position_ms // 1000 % 60:02}"
