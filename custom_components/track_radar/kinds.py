"""What the user says about the own uploads: edit or original, and the genres."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store

from .genres import detect_genres, sort_genres
from .scene import EDIT, ORIGINAL, is_edit, track_tags

if TYPE_CHECKING:
    from .api import Track
    from .coordinator import CountersData


class TrackKinds:
    """Keep the choices for the own uploads. Others are read from the title."""

    def __init__(
        self, store: Store[dict[str, Any]], stored: dict[str, Any] | None
    ) -> None:
        """Load the choices of an earlier run."""
        self._store = store
        self.chosen: dict[str, str] = dict((stored or {}).get("kinds", {}))
        self.genres: dict[str, list[str]] = dict((stored or {}).get("genres", {}))

    async def async_choose(self, urn: str, kind: str, current: Collection[str]) -> None:
        """Remember a choice and forget those of tracks that are gone."""
        self.chosen = {k: v for k, v in self.chosen.items() if k in current}
        self.chosen[urn] = kind
        await self._async_save()

    def kind_of(self, track: Track) -> str:
        """Return the chosen kind, or the one the title names."""
        return self.chosen.get(track.urn) or (
            EDIT if is_edit(track.title) else ORIGINAL
        )

    def genres_of(self, track: Track) -> list[str]:
        """Return the chosen genres, or those the title and the tags name."""
        if (chosen := self.genres.get(track.urn)) is not None:
            return sort_genres(chosen)
        return detect_genres(track.title, track_tags(track).values())

    async def async_choose_genres(
        self, urn: str, genres: Iterable[str], data: CountersData
    ) -> None:
        """Remember the genres of a track or set. None at all is a choice too."""
        if data.complete:
            self.genres = {
                k: v
                for k, v in self.genres.items()
                if k in data.tracks or k in data.sets
            }
        self.genres[urn] = sort_genres(genres)
        await self._async_save()

    async def _async_save(self) -> None:
        await self._store.async_save({"kinds": self.chosen, "genres": self.genres})
