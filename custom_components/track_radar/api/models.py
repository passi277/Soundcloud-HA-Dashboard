"""Data models built from API responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .exceptions import ApiError
from .questions import asks_for_track
from .tags import parse_tag_list


def _count(value: Any) -> int | None:
    """Return a counter, or None when it is missing or not a valid number."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def comment_position(data: dict[str, Any]) -> int | None:
    """Return where a comment is, or None for one on the whole track."""
    position = data.get("timestamp")
    # The specification says string, its example shows a number.
    if isinstance(position, str) and position.isdecimal():
        position = int(position)
    return _count(position)


def _required(data: dict[str, Any], key: str) -> str:
    if (value := _text(data.get(key))) is None:
        raise ApiError(f"Response is missing the field '{key}'")
    return value


@dataclass(frozen=True, slots=True)
class Profile:
    """The user's own profile."""

    urn: str
    username: str
    permalink_url: str | None
    followers: int | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Profile:
        """Build a profile from a user object."""
        return cls(
            urn=_required(data, "urn"),
            username=_required(data, "username"),
            permalink_url=_text(data.get("permalink_url")),
            followers=_count(data.get("followers_count")),
        )


@dataclass(frozen=True, slots=True)
class Track:
    """A track with its counters. An unknown counter is None, never 0."""

    urn: str
    title: str
    permalink_url: str | None
    created_at: str | None
    duration_ms: int | None
    bpm: float | None
    genre: str | None
    tags: tuple[str, ...]
    plays: int | None
    likes: int | None
    reposts: int | None
    comments: int | None
    downloads: int | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Track:
        """Build a track from a track object."""
        # In quiet mode the uploader hides the numbers. Whatever the API sends
        # then is not a real count, so treat it as unknown.
        stats = data.get("reveal_stats") is not False
        comments = data.get("reveal_comments") is not False
        bpm = data.get("bpm")
        valid_bpm = (
            isinstance(bpm, int | float) and not isinstance(bpm, bool) and bpm > 0
        )
        return cls(
            urn=_required(data, "urn"),
            title=_required(data, "title"),
            permalink_url=_text(data.get("permalink_url")),
            created_at=_text(data.get("created_at")),
            duration_ms=_count(data.get("duration")),
            bpm=float(bpm) if valid_bpm else None,
            genre=_text(data.get("genre")),
            tags=parse_tag_list(_text(data.get("tag_list"))),
            plays=_count(data.get("playback_count")) if stats else None,
            likes=_count(data.get("favoritings_count")) if stats else None,
            reposts=_count(data.get("reposts_count")) if stats else None,
            comments=_count(data.get("comment_count")) if comments else None,
            downloads=_count(data.get("download_count")) if stats else None,
        )

    @property
    def like_rate(self) -> float | None:
        """Return likes per 100 plays."""
        if self.likes is None or not self.plays:
            return None
        return self.likes / self.plays * 100


@dataclass(frozen=True, slots=True)
class FoundTrack:
    """A search result with its uploader, without the uploader's name."""

    track: Track
    artist_urn: str
    artist_followers: int | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> FoundTrack:
        """Build a search result from a track object."""
        artist = data.get("user")
        if not isinstance(artist, dict):
            raise ApiError("Response is missing the field 'user'")
        return cls(
            track=Track.from_api(data),
            artist_urn=_required(artist, "urn"),
            artist_followers=_count(artist.get("followers_count")),
        )


@dataclass(frozen=True, slots=True)
class TrackPage:
    """All tracks that were read, and whether that was the whole list."""

    tracks: tuple[Track, ...]
    complete: bool


@dataclass(frozen=True, slots=True)
class Account:
    """An account that liked or reposted a track. Kept in memory only."""

    urn: str
    username: str
    permalink_url: str | None
    followers: int | None
    city: str | None = None
    country: str | None = None
    tracks: int | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Account:
        """Build an account from a user object."""
        return cls(
            urn=_required(data, "urn"),
            username=_required(data, "username"),
            permalink_url=_text(data.get("permalink_url")),
            followers=_count(data.get("followers_count")),
            city=_text(data.get("city")),
            country=_text(data.get("country")),
            tracks=_count(data.get("track_count")),
        )


@dataclass(frozen=True, slots=True)
class FoundAccount:
    """An account that may take tracks. The text is only searched for hints."""

    urn: str
    username: str
    permalink_url: str | None
    followers: int | None
    tracks: int | None
    playlists: int | None
    text: str = field(repr=False)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> FoundAccount:
        """Build an account from a user object."""
        texts = (_text(data.get(key)) for key in ("description", "website_title"))
        return cls(
            urn=_required(data, "urn"),
            username=_required(data, "username"),
            permalink_url=_text(data.get("permalink_url")),
            followers=_count(data.get("followers_count")),
            tracks=_count(data.get("track_count")),
            playlists=_count(data.get("playlist_count")),
            text="\n".join(text for text in texts if text),
        )


@dataclass(frozen=True, slots=True)
class FoundPlaylist:
    """A playlist from the search, without the name of its owner."""

    urn: str
    title: str
    permalink_url: str | None
    owner_urn: str | None
    kind: str | None
    track_count: int | None
    likes: int | None
    last_modified: str | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> FoundPlaylist:
        """Build a playlist from a playlist object."""
        owner = data.get("user")
        return cls(
            urn=_required(data, "urn"),
            title=_required(data, "title"),
            permalink_url=_text(data.get("permalink_url")),
            owner_urn=_text(data.get("user_urn"))
            or (_text(owner.get("urn")) if isinstance(owner, dict) else None),
            kind=_text(data.get("playlist_type")),
            track_count=_count(data.get("track_count")),
            likes=_count(data.get("likes_count")),
            last_modified=_text(data.get("last_modified")),
        )


@dataclass(frozen=True, slots=True)
class FoundSet:
    """An upload of somebody else that may be a set. Kept in memory only."""

    urn: str
    title: str
    permalink_url: str | None
    created_at: str | None
    duration_ms: int | None
    plays: int | None
    comments: int | None
    artist_urn: str
    artist: str
    artist_url: str | None
    artist_followers: int | None
    # Only searched for the own tracks.
    description: str = field(repr=False)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> FoundSet:
        """Build it from a track object."""
        artist = data.get("user")
        if not isinstance(artist, dict):
            raise ApiError("Response is missing the field 'user'")
        return cls(
            urn=_required(data, "urn"),
            title=_required(data, "title"),
            permalink_url=_text(data.get("permalink_url")),
            created_at=_text(data.get("created_at")),
            duration_ms=_count(data.get("duration")),
            plays=_count(data.get("playback_count"))
            if data.get("reveal_stats") is not False
            else None,
            comments=_count(data.get("comment_count")),
            artist_urn=_required(artist, "urn"),
            artist=_text(artist.get("username")) or "",
            artist_url=_text(artist.get("permalink_url")),
            artist_followers=_count(artist.get("followers_count")),
            description=_text(data.get("description")) or "",
        )


@dataclass(frozen=True, slots=True)
class CommentText:
    """What a comment says and where, without who wrote it. Never kept."""

    text: str = field(repr=False)
    position_ms: int | None


@dataclass(frozen=True, slots=True)
class CommentMark:
    """Who commented at which position. The text is dropped on purpose."""

    user_urn: str
    # None for a comment on the whole track.
    position_ms: int | None
    urn: str | None = None
    created_at: str | None = None
    # Whether it asks for a track, which is all that is kept of the text.
    asks: bool = False

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> CommentMark:
        """Build a mark from a comment object."""
        return cls(
            user_urn=_required(data, "user_urn"),
            position_ms=comment_position(data),
            urn=_text(data.get("urn")),
            created_at=_text(data.get("created_at")),
            asks=asks_for_track(_text(data.get("body")) or ""),
        )


@dataclass(frozen=True, slots=True)
class Listing[T]:
    """Entries of a list, and whether that was the whole list."""

    items: tuple[T, ...]
    complete: bool
