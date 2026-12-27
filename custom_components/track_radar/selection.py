"""Decide which uploads count as tracks. Does not import Home Assistant."""

from collections.abc import Iterable
import re

from .api import Track


def is_selected(track: Track, words: Iterable[str], max_minutes: float) -> bool:
    """Return whether an upload is a track and not a DJ set.

    Words match whole words only, so that "set" hits "DJ-Set" but not "Reset".
    """
    if track.duration_ms is not None and track.duration_ms > max_minutes * 60_000:
        return False
    return not any(
        re.search(rf"(?<!\w){re.escape(word.strip())}(?!\w)", track.title, re.I)
        for word in words
        if word.strip()
    )
