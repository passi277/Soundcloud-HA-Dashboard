"""Advice for the tags of the user's own tracks. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import math
import re
from statistics import mean
from typing import Any

from .api import Track, parse_tag_list
from .scene import (
    ABOVE,
    BELOW,
    EDIT,
    ORIGINAL,
    SET,
    TOO_FEW,
    is_edit,
    tag_key,
    track_tags,
)
from .styles import find_styles, named_styles

# Most tracks of the scene have about this many tags.
BEST_TAGS = 5
MAX_STYLES = 18
# A new tag must appear together with the present tags this often.
MIN_FIT = 0.1
# What an own tag counts at least, with and without data about it.
OWN_FIT = 0.75
UNPROVEN = 0.25
# The style in the title comes first, whatever the numbers say.
TITLE_STYLE = 10.0
# The scene knows little about a style it was not searched for, the artist does.
OWN_FOREIGN = 5.0
# No single number may outweigh everything else.
MAX_RATIO = 2.5
MAX_LIFT = 2.0
TEMPO_SLACK = 2

_EDIT_TAG = re.compile(
    r"(edit|remix|bootleg|rework|mash-?up)(s|es)?\b|\bflips?\b", re.IGNORECASE
)
_ORIGINAL_TAG = re.compile(r"\boriginal\b", re.IGNORECASE)
_SET_TAG = re.compile(
    r"\b((dj|live)[\s-]?)?sets?\b|\b(mixtape|podcast|dj[\s-]?mix)\b", re.IGNORECASE
)
_FREE_TAG = re.compile(r"\bfree\s*-?\s*(dl|downloads?)\b", re.IGNORECASE)
_TEMPO_TAG = re.compile(r"^(1\d\d|2[0-2]\d)\s*(bpm)?$", re.IGNORECASE)
_YEAR = re.compile(r"\b20\d\d\b")

# Split tags that are reported even without any data about the scene.
KNOWN_PHRASES = {"hard techno": "Hard Techno"}


def split_tags(track: Track, known: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Find neighbouring tags that were probably meant to be a single one.

    That is likely when the joined tag is more common than its rarer word alone.
    """
    present = track_tags(track)
    found = []
    for first, second in zip(track.tags, track.tags[1:], strict=False):
        joined = f"{tag_key(first)} {tag_key(second)}"
        if len(joined.split()) != 2 or joined in present:
            continue
        row = known.get(joined)
        if row and row["tracks"] > row["single_words"]:
            found.append({"found": [first, second], "suggestion": row["tag"]})
        elif row is None and joined in KNOWN_PHRASES:
            found.append(
                {"found": [first, second], "suggestion": KNOWN_PHRASES[joined]}
            )
    return found


@dataclass(frozen=True, slots=True)
class Traits:
    """What is known about an upload besides its tags."""

    kind: str
    bpm: float | None = None
    free: bool = False


def traits(track: Track, kind: str | None = None) -> Traits:
    """Read from the title and the tags what an upload is."""
    return Traits(
        kind or (EDIT if is_edit(track.title) else ORIGINAL),
        track.bpm,
        any(_FREE_TAG.search(text) for text in (track.title, *track.tags)),
    )


def _is_true(key: str, what: Traits) -> bool:
    """Return whether a tag can be true for this upload, as far as known."""
    if _FREE_TAG.search(key) and not what.free:
        return False
    if _EDIT_TAG.search(key) and what.kind == ORIGINAL:
        return False
    if _ORIGINAL_TAG.search(key) and what.kind != ORIGINAL:
        return False
    if _SET_TAG.search(key) and what.kind != SET:
        return False
    if (year := _YEAR.search(key)) and int(year[0]) != datetime.now(UTC).year:
        return False
    if tempo := _TEMPO_TAG.search(key):
        return what.bpm is not None and abs(int(tempo[1]) - what.bpm) <= TEMPO_SLACK
    return True


def _may_stay(key: str, what: Traits) -> bool:
    """Return whether a present tag can be true. A set may have several tempos."""
    if what.kind == SET and what.bpm is None and _TEMPO_TAG.search(key):
        return True
    return _is_true(key, what)


def missing_style(report: dict[str, Any] | None, styles: dict[str, str]) -> str | None:
    """Return the style of an upload when the scene was not searched for it."""
    settings = (report or {}).get("settings")
    if not settings or not styles:
        return None
    searched = {family for term in settings[0] for family in find_styles(term)}
    if not searched or searched & styles.keys():
        return None
    return next(iter(styles.values()))


def _rows(report: dict[str, Any] | None, kind: str) -> dict[str, dict[str, Any]]:
    """Return the tags of the scene by key, as they do for this kind."""
    if not report:
        return {}
    if kind == SET:
        return {row["key"]: row | {"lift": 1.0} for row in report["sets"]["tags"]}
    special = report["kinds"].get(kind, {}).get("tags", {})
    rows = {}
    for row in report["tags"]:
        own = special.get(row["key"])
        rows[row["key"]] = found = row | {"lift": 1.0}
        if own:
            found["lift"] = min(MAX_LIFT, own["share"] / row["share"])
            if own["status"] in (ABOVE, BELOW):
                found |= {"status": own["status"], "ratio": own["ratio"]}
    return rows


def _plain(tag: str) -> str:
    """Return what two spellings of the same tag have in common."""
    return re.sub(r"[\s-]", "", tag_key(tag))


def _suggest(
    track: Track,
    known: dict[str, dict[str, Any]],
    what: Traits,
    report: dict[str, Any] | None,
) -> dict[str, Any]:
    """Pick the best tags. Few tags are usual in the scene, so each must count."""
    present = track_tags(track)
    mistakes = split_tags(track, known)
    split = {tag_key(tag) for mistake in mistakes for tag in mistake["found"]}
    # The scene is found by searching for a style, so that style is next to every
    # other tag there. Only the upload itself can tell whether it fits.
    styles = named_styles(track.title, present.values())
    from_title = {_plain(name) for name in find_styles(track.title).values()}
    foreign = missing_style(report, styles)
    context = [known[key]["with"] for key in present if key in known]

    def fits(key: str) -> float:
        """Return how often the tag appears together with the present ones."""
        if not context:
            return known[key]["share"]
        return mean(tags.get(key, 0.0) for tags in context)

    def other_style(key: str) -> bool:
        families = find_styles(key)
        return bool(styles and families) and not families.keys() & styles.keys()

    def same_style(key: str) -> bool:
        return bool(find_styles(key).keys() & styles.keys())

    def weight(key: str) -> float:
        # A tag that everybody has must not push out one that runs better.
        return math.sqrt(fits(key))

    def quality(key: str) -> float:
        row = known[key]
        # An uncertain ratio must not push a tag.
        value = min(MAX_RATIO, row["ratio"]) if row["status"] == ABOVE else 1.0
        if what.bpm and (usual := row["bpm"]):
            low, high = usual[0] - TEMPO_SLACK, usual[1] + TEMPO_SLACK
            if not low <= what.bpm <= high:
                value /= 2
        return value

    def entry(key: str, tag: str, reason: str) -> dict[str, Any]:
        row = known.get(key)
        return {
            "tag": tag,
            "reason": reason,
            "status": row["status"] if row else TOO_FEW,
            "ratio": row["ratio"] if row else None,
            "tracks": row["tracks"] if row else None,
        }

    found: list[tuple[float, dict[str, Any]]] = []
    review = []
    for mistake in mistakes:
        tag = mistake["suggestion"]
        found.append((math.inf, entry(tag_key(tag), tag, "joined")))
    taken = {tag_key(row["tag"]) for _, row in found} | split
    for tag in track.tags:
        if (key := tag_key(tag)) in taken:
            continue
        taken.add(key)
        runs_badly = known.get(key, {}).get("status") == BELOW
        if _plain(key) in from_title and (foreign or not runs_badly):
            found.append((TITLE_STYLE, entry(key, tag, "keep")))
        elif key not in known:
            if _may_stay(key, what):
                sure = foreign and not other_style(key) and not _TEMPO_TAG.search(key)
                score = OWN_FOREIGN if sure else UNPROVEN
                found.append((score, entry(key, tag, "keep_unproven")))
        elif runs_badly and not (foreign and same_style(key)):
            review.append(entry(key, tag, "below"))
        elif other_style(key):
            found.append((UNPROVEN, entry(key, tag, "keep")))
        elif _may_stay(key, what):
            # The artist knows the track, so the own tags are worth more.
            score = max(OWN_FIT, weight(key)) * quality(key)
            if foreign:
                score += OWN_FOREIGN
            found.append((score, entry(key, tag, "keep")))
    for family, name in styles.items():
        key = tag_key(name)
        if _plain(key) not in from_title or _plain(key) in {_plain(k) for k in taken}:
            continue
        # Take the spelling that is more common in the scene.
        spellings = [k for k in known if _plain(k) == _plain(key)]
        key = max(spellings, key=lambda k: known[k]["tracks"], default=key)
        if known.get(key, {}).get("status") != BELOW or foreign == styles[family]:
            taken.add(key)
            tag = known[key]["tag"] if key in known else name
            found.append((TITLE_STYLE, entry(key, tag, "title")))
    for key, row in known.items():
        if (
            key in taken
            or key in present
            or row["status"] == BELOW
            or not _is_true(key, what)
            or other_style(key)
            or (context and fits(key) < MIN_FIT)
        ):
            continue
        reason = (
            ABOVE
            if row["status"] == ABOVE
            else "popular"
            if row["good_share"] > row["share"]
            else "fits"
        )
        score = weight(key) * quality(key) * row["lift"]
        if score > 0:
            found.append((score, entry(key, row["tag"], reason)))
    # Two spellings of the same tag would waste one of the few places.
    best: dict[str, dict[str, Any]] = {}
    for _, row in sorted(found, key=lambda item: -item[0]):
        best.setdefault(_plain(row["tag"]), row)
    tags = list(best.values())[:BEST_TAGS]
    return {
        "track": track.title,
        "url": track.permalink_url,
        "kind": what.kind,
        "style": foreign,
        "tags": tags,
        "review": review,
        "mistakes": mistakes,
        "enough": len(tags) == BEST_TAGS,
    }


def advise(
    report: dict[str, Any] | None,
    tracks: Iterable[Track],
    kinds: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return a suggestion for every upload, in the order of the titles.

    What an upload is comes from its title, unless the user chose it.
    """
    result = []
    for track in sorted(tracks, key=lambda track: track.title.casefold()):
        what = traits(track, (kinds or {}).get(track.urn))
        result.append(_suggest(track, _rows(report, what.kind), what, report))
    return result


def style_choices(report: dict[str, Any]) -> list[str]:
    """Return the common tags that describe how a track sounds."""
    anything = Traits(ORIGINAL)
    rows = [row for row in report["tags"] if _is_true(row["key"], anything)]
    return [row["tag"] for row in sorted(rows, key=lambda r: -r["tracks"])[:MAX_STYLES]]


def plan_tags(
    report: dict[str, Any],
    *,
    title: str = "",
    kind: str | None = None,
    bpm: float | None = None,
    free: bool | None = None,
    styles: Iterable[str] = (),
    tags: str = "",
) -> dict[str, Any]:
    """Suggest the tags of a track that is not uploaded yet.

    The own tags are a list with commas, or written like in the tag field.
    """
    parts = tags.replace("\n", ",")
    planned = (
        [part.strip().strip('"') for part in parts.split(",")]
        if "," in parts
        else parse_tag_list(parts)
    )
    typed: dict[str, str] = {}
    for tag in planned:
        if key := tag_key(name := tag.strip().lstrip("#").strip()):
            typed.setdefault(key, name)
    wanted = typed | {
        key: tag for tag in styles if (key := tag_key(tag)) and key not in typed
    }
    track = Track(
        urn="",
        title=title,
        permalink_url=None,
        created_at=None,
        duration_ms=None,
        bpm=bpm,
        genre=None,
        tags=tuple(wanted.values()),
        plays=None,
        likes=None,
        reposts=None,
        comments=None,
        downloads=None,
    )
    what = traits(track, kind)
    if free is not None:
        what = replace(what, free=free)
    known = _rows(report, what.kind)
    advice = _suggest(track, known, what, report)
    split = {tag for mistake in advice["mistakes"] for tag in mistake["found"]}
    return {
        "kind": what.kind,
        "free": what.free,
        "style": advice["style"],
        "enough_data": bool(known),
        "best": advice["tags"],
        "tags": [
            {
                "tag": tag,
                "status": known[key]["status"] if key in known else TOO_FEW,
                "ratio": known[key]["ratio"] if key in known else None,
                "tracks": known[key]["tracks"] if key in known else None,
                "split": tag in split,
                "wrong": not _may_stay(key, what),
            }
            for key, tag in typed.items()
        ],
    }


def combo_table(
    report: dict[str, Any], tracks: Iterable[Track]
) -> list[dict[str, Any]]:
    """Return the pairs of tags and how many own tracks use both."""
    own = [track_tags(track).keys() for track in tracks]
    return [
        {
            **{k: v for k, v in row.items() if k != "keys"},
            "own_tracks": sum(set(row["keys"]) <= tags for tags in own),
        }
        for row in report["combos"]
    ]


# Only needed for the suggestions.
HIDDEN = ("key", "with", "single_words", "bpm")


def tag_table(report: dict[str, Any], tracks: Iterable[Track]) -> list[dict[str, Any]]:
    """Return the tags of the scene and how many own tracks use them."""
    own = [track_tags(track) for track in tracks]
    return [
        {
            **{k: v for k, v in row.items() if k not in HIDDEN},
            "own_tracks": sum(row["key"] in tags for tags in own),
        }
        for row in report["tags"]
    ]
