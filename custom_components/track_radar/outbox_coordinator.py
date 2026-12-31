"""Coordinator that looks for sent tracks at those who got them."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, FoundPlaylist, RadarClient, RateLimitedError
from .const import DOMAIN, LOGGER
from .coordinator import CountersCoordinator, TrackRadarConfigEntry
from .outbox import PLAYLIST, REPOST, Outbox, note_found
from .progress import Progress, tracked
from .scene import parse_time
from .supporter_coordinator import SupportersCoordinator

RUN_INTERVAL = timedelta(days=1)
RETRY_INTERVAL = timedelta(hours=6)
# Requests of one run: two per target, and one or more per changed playlist.
MAX_TARGETS = 40
PLAYLISTS_EACH = 8
ACCOUNT = "soundcloud:users:"


class OutboxCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Look once a day. The names of the targets are only kept in memory."""

    config_entry: TrackRadarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TrackRadarConfigEntry,
        client: RadarClient,
        counters: CountersCoordinator,
        supporters: SupportersCoordinator,
        store: Store[dict[str, Any]],
        stored: dict[str, Any] | None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Track Radar outbox",
            update_interval=RUN_INTERVAL,
            always_update=True,
        )
        self.progress = Progress()
        self._client = client
        self._counters = counters
        self._supporters = supporters
        self._store = store
        self.box = Outbox(stored)
        # Name and address by URN.
        self.data = {}

    async def async_save(self) -> None:
        """Store the notes, but nothing once the entry was removed."""
        if self.hass.config_entries.async_get_entry(self.config_entry.entry_id):
            await self._store.async_save(self.box.as_dict())

    @tracked
    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        today = dt_util.now().date()
        counters = self._counters.data
        if counters.complete:
            self.box.purge(today, counters.tracks.keys() | counters.sets.keys())
        targets = list(dict.fromkeys(row["target"] for row in self.box.sent))
        names = {urn: name for urn, name in self.data.items() if self._is_used(urn)}
        self.update_interval = RETRY_INTERVAL
        try:
            for target in targets[:MAX_TARGETS]:
                try:
                    await self._async_look_at(target, today, names)
                except AuthError, RateLimitedError:
                    raise
                except ApiError:
                    # Deleted, private or out of reach. The others go on.
                    continue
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
        finally:
            await self.async_save()
        self.update_interval = RUN_INTERVAL
        # Notes may have been added while this was running.
        return self.data | names

    def _is_used(self, urn: str) -> bool:
        return any(urn in (row["target"], row["where"]) for row in self.box.sent)

    async def _async_look_at(
        self, target: str, today: date, names: dict[str, dict[str, Any]]
    ) -> None:
        due = self.box.due(target, today)
        if target.startswith(ACCOUNT):
            account = await self._client.async_get_found_account(target)
            names[target] = {"name": account.username, "url": account.permalink_url}
            playlists = await self._async_changed(target, due) if due else []
        else:
            playlist = await self._client.async_get_playlist(target)
            names[target] = _name(playlist)
            playlists = [playlist] if due else []
        for playlist in playlists:
            listing = await self._client.async_get_playlist_tracks(playlist.urn)
            inside = {item.track.urn for item in listing.items}
            for row in due:
                if row["found"] is None and row["track"] in inside:
                    note_found(row, PLAYLIST, playlist.urn, today)
                    names[playlist.urn] = _name(playlist)
        for row in due:
            if row["found"] is None and target in self._supporters.reposters(
                row["track"]
            ):
                note_found(row, REPOST, None, today)
            row["checked"] = today.isoformat()
        for row in self.box.sent:
            where = row["where"]
            if row["target"] == target and where and where not in names:
                names[where] = _name(await self._client.async_get_playlist(where))

    async def _async_changed(
        self, account: str, due: list[dict[str, Any]]
    ) -> list[FoundPlaylist]:
        """Return the playlists that changed since the last look."""
        since = min(row["checked"] or row["day"] for row in due)
        first = date.fromisoformat(since) - timedelta(days=1)
        everything = any(row["checked"] is None for row in due)
        listing = await self._client.async_get_account_playlists(account)
        changed = [
            (when, item)
            for item in listing.items
            if (when := parse_time(item.last_modified)) is None
            or everything
            or when.date() >= first
        ]
        changed.sort(key=lambda pair: _seconds(pair[0]), reverse=True)
        return [item for _, item in changed[:PLAYLISTS_EACH]]


def _seconds(when: datetime | None) -> float:
    return when.timestamp() if when else 0.0


def _name(playlist: FoundPlaylist) -> dict[str, Any]:
    return {"name": playlist.title, "url": playlist.permalink_url}
