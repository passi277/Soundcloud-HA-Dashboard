"""Recognise comments that ask for a track."""

import re

_ASKS = re.compile(
    r"\bids?\b|\btrack\s*-?\s*(id|list|name)|\b(what|which|name|welche[rs]?|wie)\b"
    r".*\b(track|song|tune|lied)\b",
    re.IGNORECASE,
)


def asks_for_track(text: str) -> bool:
    """Return whether a comment asks what is playing."""
    return bool(_ASKS.search(text))
