"""The genres of an upload: chosen by the user, or read from its words.

Does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from .styles import find_styles


@dataclass(frozen=True, slots=True)
class Genre:
    """A genre, how it is written and what belongs to it."""

    key: str
    name: str
    # The tag to suggest when the scene does not prefer another spelling.
    tag: str
    terms: tuple[str, ...]
    pattern: re.Pattern[str]
    bpm: tuple[int, int] | None = None
    # One of these must be in the tags too, for words that other music uses.
    also: tuple[str, ...] = ()
    family: str = "techno"
    # Too common a word to search playlists with.
    broad: bool = False


GENRES = (
    Genre("schranz", "Schranz", "Schranz", ("Schranz",), re.compile("schranz", re.I)),
    Genre(
        "hard_techno",
        "Hard Techno",
        "Hard Techno",
        ("Hard Techno", "Hardtechno"),
        re.compile(r"\bhard[\s-]*techno\b", re.I),
        bpm=(140, 170),
    ),
    Genre(
        "industrial",
        "Industrial",
        "Industrial Techno",
        ("Industrial Techno", "Industrial"),
        re.compile(r"\bindustrial\b", re.I),
        bpm=(130, 170),
        also=("techno", "schranz"),
    ),
    Genre(
        "bochka",
        "Bochka",
        "Bochka",
        ("Bochka",),
        re.compile("bochka|бочка", re.I),
        bpm=(140, 175),
    ),
    Genre(
        "hard_trance",
        "Hardtrance",
        "Hard Trance",
        ("Hard Trance", "Hardtrance"),
        re.compile(r"\bhard[\s-]*trance\b", re.I),
        bpm=(135, 170),
        family="trance",
    ),
    Genre(
        "bounce",
        "Bounce",
        "Bounce",
        ("Bounce", "Hard Bounce"),
        # Alone it is often just a word in a title.
        re.compile(r"\bhard[\s-]*bounce\b|\bbounce[\s-]*set\b|^#?bounce$", re.I),
        bpm=(140, 170),
        also=("techno", "schranz", "trance", "rave"),
        broad=True,
    ),
    Genre(
        "techno",
        "Techno",
        "Techno",
        ("Techno",),
        # The kinds of techno above have their own genre.
        re.compile(
            r"(?<!hard )(?<!hard-)(?<!industrial )(?<!industrial-)\btechno\b", re.I
        ),
        bpm=(125, 165),
        broad=True,
    ),
    Genre(
        "hardgroove",
        "Hardgroove",
        "Hardgroove",
        ("Hardgroove", "Hard Groove"),
        re.compile(r"\bhard[\s-]*groove\b", re.I),
        bpm=(130, 165),
    ),
)
# It describes all the others too, so it never contradicts them.
UMBRELLA = "techno"
BY_KEY = {genre.key: genre for genre in GENRES}


def plain(tag: str) -> str:
    """Return what the spellings of a tag have in common."""
    return re.sub(r"[\s-]", "", tag.lstrip("#")).casefold()


def find_genres(text: str) -> list[str]:
    """Return the genres that a text names."""
    return [genre.key for genre in GENRES if genre.pattern.search(text)]


def is_genre_tag(tag: str) -> bool:
    """Return whether a tag is nothing but the name of a genre."""
    return any(plain(tag) == plain(term) for g in GENRES for term in g.terms)


def detect_genres(title: str, tags: Iterable[str]) -> list[str]:
    """Return the genres of an upload. A style in the title beats the tags."""
    if (found := find_genres(title)) or find_styles(title).keys() - {"house"}:
        return found
    named = {key for tag in tags for key in find_genres(tag)}
    if len(named) > 1:
        # Nearly everybody adds this tag to the real genre.
        named.discard(UMBRELLA)
    return [key for key in BY_KEY if key in named]


def base_genre(terms: Iterable[str]) -> str | None:
    """Return the genre that the main search is about, if it is a single one."""
    if wanted := {plain(term) for term in terms}:
        for genre in GENRES:
            if wanted <= {plain(term) for term in genre.terms}:
                return genre.key
    return None


def genre_reports(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Return the report about each genre, as far as there is one."""
    reports: dict[str, Mapping[str, Any]] = {}
    if key := base_genre(report.get("settings", [[]])[0]):
        reports[key] = report
    return reports | report.get("genres", {})


def sort_genres(keys: Iterable[str]) -> list[str]:
    """Return known genres once and in a fixed order."""
    wanted = set(keys)
    return [key for key in BY_KEY if key in wanted]
