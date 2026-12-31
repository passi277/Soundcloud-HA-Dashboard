"""Decide which uploads count as tracks. Does not import Home Assistant."""

from collections.abc import Iterable
import re

from .api import FoundSet, Track


def contains_word(text: str, word: str) -> bool:
    """Return whether a text contains a whole word, ignoring case."""
    word = word.strip()
    return bool(word) and bool(
        re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE)
    )


def is_selected(
    track: Track | FoundSet, words: Iterable[str], max_minutes: float
) -> bool:
    """Return whether an upload is a track and not a DJ set.

    Words match whole words only, so that "set" hits "DJ-Set" but not "Reset".
    """
    if track.duration_ms is not None and track.duration_ms > max_minutes * 60_000:
        return False
    return not any(contains_word(track.title, word) for word in words)
