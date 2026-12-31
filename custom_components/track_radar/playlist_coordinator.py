"""Coordinator for playlists that may suit the own tracks."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, FoundPlaylist, RadarClient, RateLimitedError
from .const import DOMAIN, LOGGER
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .genres import BY_KEY
from .playlists import PlaylistMatch, candidates, judge
from .progress import Progress, tracked
from .scene import SceneSettings

SCAN_INTERVAL = timedelta(days=7)
RETRY_INTERVAL = timedelta(hours=6)
# Every candidate costs one request.
MAX_CANDIDATES = 60


class PlaylistsCoordinator(DataUpdateCoordinator[list[PlaylistMatch] | None]):
    """Search playlists once a week. Nothing of it is ever stored."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        settings: SceneSettings,
        genres: Mapping[str, SceneSettings],
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar playlists",
            update_interval=SCAN_INTERVAL if settings.terms else None,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._settings = settings
        self.scenes = (
            settings,
            *(genre for key, genre in genres.items() if not BY_KEY[key].broad),
        )
        self.data = None
        # Do not suit, but an own upload is in them. Only the page shows these.
        self.also_in: list[PlaylistMatch] = []

    @tracked
    async def _async_update_data(self) -> list[PlaylistMatch] | None:
        if not self._settings.terms:
            return None
        self.update_interval = RETRY_INTERVAL
        own_urn = self._counters.data.profile.urn
        matches: list[PlaylistMatch] = []
        try:
            found: list[FoundPlaylist] = []
            terms = dict.fromkeys(term for scene in self.scenes for term in scene.terms)
            self.progress.step("search", len(terms))
            for term in terms:
                found += (await self._client.async_search_playlists(term)).items
                self.progress.advance()
            chosen = list(candidates(found, own_urn, dt_util.utcnow(), MAX_CANDIDATES))
            self.progress.step("check", len(chosen))
            for playlist in chosen:
                self.progress.advance()
                try:
                    listing = await self._client.async_get_playlist_tracks(playlist.urn)
                except AuthError, RateLimitedError:
                    raise
                except ApiError:
                    # Deleted or private by now.
                    continue
                if match := judge(
                    playlist, listing.items, listing.complete, self.scenes, own_urn
                ):
                    matches.append(match)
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
        matches.sort(key=lambda m: (-(m.likes or 0), -m.fit))
        self.also_in = [match for match in matches if not match.suits]
        return [match for match in matches if match.suits]
