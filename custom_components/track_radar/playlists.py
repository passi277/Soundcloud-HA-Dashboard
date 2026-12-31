"""Judge playlists that may suit the own tracks. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .api import FoundPlaylist, FoundTrack
from .scene import SceneSettings, belongs_to_scene, parse_time

MIN_PLAYLIST_TRACKS = 10
MIN_PLAYLIST_ARTISTS = 5
# A playlist nobody touched for this long will hardly take new tracks.
MAX_IDLE = timedelta(days=180)
MIN_FIT = 0.3
NO_PLAYLISTS = ("album", "ep", "single", "compilation")


@dataclass(frozen=True, slots=True)
class PlaylistMatch:
    """A playlist with its share of scene tracks. Kept in memory only."""

    title: str
    url: str | None
    likes: int | None
    tracks: int
    fit: float
    updated: datetime | None
    # The own uploads in it. More may follow when it was not read to the end.
    own: tuple[str, ...]
    complete: bool
    # Others are only of interest because an own upload is in them.
    suits: bool
    owner_urn: str | None = None
    urn: str | None = None

    def as_row(self) -> dict[str, Any]:
        """Describe the playlist for a table."""
        return {
            "title": self.title,
            "url": self.url,
            "likes": self.likes,
            "tracks": self.tracks,
            "fit": round(self.fit * 100),
            "updated": self.updated.date().isoformat() if self.updated else None,
            "own_tracks": len(self.own),
        }


def candidates(
    found: Iterable[FoundPlaylist], own_urn: str, now: datetime, limit: int
) -> list[FoundPlaylist]:
    """Pick the playlists that are worth reading, most liked first."""
    unique = {item.urn: item for item in found}
    usable = [
        item
        for item in unique.values()
        if item.owner_urn != own_urn
        and (item.kind or "").casefold() not in NO_PLAYLISTS
        and (item.track_count or 0) >= MIN_PLAYLIST_TRACKS
        and (
            (changed := parse_time(item.last_modified)) is None
            or now - changed <= MAX_IDLE
        )
    ]
    return sorted(usable, key=lambda item: -(item.likes or 0))[:limit]


def judge(
    playlist: FoundPlaylist,
    tracks: Iterable[FoundTrack],
    complete: bool,
    scenes: Iterable[SceneSettings],
    own_urn: str,
) -> PlaylistMatch | None:
    """Return the match, or None when it neither suits nor has an own upload."""
    tracks = list(tracks)
    if not tracks:
        return None
    own = dict.fromkeys(i.track.urn for i in tracks if i.artist_urn == own_urn)
    scenes = list(scenes)
    fit = sum(
        any(belongs_to_scene(item.track, scene) for scene in scenes) for item in tracks
    ) / len(tracks)
    # Many playlists only collect the tracks of a single artist.
    artists = {item.artist_urn for item in tracks}
    suits = len(artists) >= MIN_PLAYLIST_ARTISTS and fit >= MIN_FIT
    if not suits and not own:
        return None
    return PlaylistMatch(
        title=playlist.title,
        url=playlist.permalink_url,
        likes=playlist.likes,
        tracks=playlist.track_count or len(tracks),
        fit=fit,
        updated=parse_time(playlist.last_modified),
        own=tuple(own),
        complete=complete,
        suits=suits,
        owner_urn=playlist.owner_urn,
        urn=playlist.urn,
    )
