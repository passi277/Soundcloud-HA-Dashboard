"""Recognise the style a title or a tag names. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
import re

# Name, family and how it is written, the more specific ones first.
_STYLES = (
    ("Hard Trance", "trance", r"\bhard[\s-]*trance\b"),
    ("Psytrance", "trance", r"\bpsy[\s-]*trance\b"),
    ("Trance", "trance", r"(?<!en)trance\b"),
    ("Schranz", "techno", r"schranz"),
    ("Hard Techno", "techno", r"\bhard[\s-]*techno\b"),
    ("Industrial Techno", "techno", r"\bindustrial[\s-]*techno\b"),
    ("Hardgroove", "techno", r"\bhard[\s-]*groove\b"),
    ("Techno", "techno", r"techno\b"),
    ("Hardstyle", "hardstyle", r"\b(hard|raw)[\s-]*style\b"),
    ("Hardcore", "hardcore", r"\bhard[\s-]*core\b"),
    ("Gabber", "hardcore", r"\bgabb(er|a)\b"),
    ("Frenchcore", "hardcore", r"\bfrench[\s-]*core\b"),
    ("Uptempo", "hardcore", r"\bup[\s-]*tempo\b"),
    ("Drum & Bass", "drum and bass", r"\b(drum\s*(&|and|n|'n')\s*bass|dnb|d&b)\b"),
    ("Dubstep", "dubstep", r"\bdub[\s-]*step\b"),
    ("House", "house", r"house\b"),
)
STYLES = tuple((n, f, re.compile(p, re.IGNORECASE)) for n, f, p in _STYLES)
# In a title this is often just a word, so a tag has to confirm it.
_AMBIGUOUS = {"house"}


def find_styles(text: str) -> dict[str, str]:
    """Return the families that a text names, each with its most specific style."""
    found: dict[str, str] = {}
    for name, family, pattern in STYLES:
        if pattern.search(text):
            found.setdefault(family, name)
    return found


def named_styles(title: str, tags: Iterable[str]) -> dict[str, str]:
    """Return what the title says about the style, or else the tags."""
    tagged = [find_styles(tag) for tag in tags]
    families = {family for styles in tagged for family in styles}
    if title_styles := {
        family: name
        for family, name in find_styles(title).items()
        if family not in _AMBIGUOUS or family in families
    }:
        return title_styles
    return {family: name for styles in tagged for family, name in styles.items()}
