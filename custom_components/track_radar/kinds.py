"""What the user says a track is: an edit or an original."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from homeassistant.helpers.storage import Store


class TrackKinds:
    """Keep the choices for the own tracks. Others are read from the title."""

    def __init__(
        self, store: Store[dict[str, Any]], stored: dict[str, Any] | None
    ) -> None:
        """Load the choices of an earlier run."""
        self._store = store
        self.chosen: dict[str, str] = dict((stored or {}).get("kinds", {}))

    async def async_choose(self, urn: str, kind: str, current: Collection[str]) -> None:
        """Remember a choice and forget those of tracks that are gone."""
        self.chosen = {k: v for k, v in self.chosen.items() if k in current}
        self.chosen[urn] = kind
        await self._store.async_save({"kinds": self.chosen})
