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
from .genres import (
    BY_KEY,
    UMBRELLA,
    detect_genres,
    find_genres,
    genre_reports,
    plain,
    sort_genres,
)
from .scene import (
    ABOVE,
    BELOW,
    EDIT,
    ORIGINAL,
    SET,
    TOO_FEW,
    UNCLEAR,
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
# The genres that the user chose come even before that.
GENRE = 20.0
# The scene knows little about a style it was not searched for, the artist does.
OWN_FOREIGN = 5.0
# People look for an edit by the song, which the scene can say nothing about.
SONG = 7.0
MAX_SONG_TAGS = 3
# No single number may outweigh everything else.
MAX_RATIO = 2.5
MAX_LIFT = 2.0
TEMPO_SLACK = 2

_EDIT_TAG = re.compile(
    r"(edit|remix|bootleg|rework|mash-?up)(s|es)?\b|\bflips?\b", re.IGNORECASE
)
# Says nothing about the style, so it adds nothing to a tag like "schranz edit".
_BARE_EDIT_TAG = re.compile(r"(edit|remix|bootleg|rework|mashup|flip)(s|es)?")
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
    terms = [*settings[0], *(BY_KEY[key].tag for key in genre_reports(report))]
    searched = {family for term in terms for family in find_styles(term)}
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


def _merge(parts: list[dict[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """Combine the tags of several genres. Every genre has the same weight."""
    if len(parts) == 1:
        return parts[0]
    merged = {}
    for key in dict.fromkeys(key for part in parts for key in part):
        rows = [part[key] for part in parts if key in part]
        row = dict(max(rows, key=lambda row: row["tracks"]))
        found = {row["status"] for row in rows} & {ABOVE, BELOW}
        if len(found) == 1:
            row["status"] = found.pop()
            ratios = [r["ratio"] for r in rows if r["status"] == row["status"]]
            row["ratio"] = round(mean(ratios), 2)
        elif found:
            # The genres contradict each other.
            row["status"] = UNCLEAR
        for name in ("share", "good_share"):
            row[name] = sum(r[name] for r in rows) / len(parts)
        row["lift"] = mean(r["lift"] for r in rows)
        row["with"] = {
            other: sum(r["with"].get(other, 0.0) for r in rows) / len(parts)
            for other in {other for r in rows for other in r["with"]}
        }
        merged[key] = row
    return merged


def _known(
    report: dict[str, Any] | None, kind: str, genres: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """Return the tags of the genres, or of the main search without their data."""
    if not report:
        return {}
    reports = genre_reports(report)
    parts = [
        rows for key in genres if key in reports and (rows := _rows(reports[key], kind))
    ]
    return _merge(parts) if parts else _rows(report, kind)


def _names_song(tag: str, title: str) -> bool:
    """Return whether a tag is the artist or the song that the title names."""
    if (
        _EDIT_TAG.search(tag)
        or _FREE_TAG.search(tag)
        or find_styles(tag)
        or find_genres(tag)
    ):
        return False
    # The brackets name the artist and the style of the edit.
    song = re.split(r"[(\[]", title, maxsplit=1)[0]
    words = [plain(word) for word in re.findall(r"\w+", song)]
    wanted = "".join(re.findall(r"\w+", plain(tag)))
    return bool(wanted) and any(
        "".join(words[start:end]) == wanted
        for start in range(len(words))
        for end in range(start + 1, len(words) + 1)
    )


def _without_repeats(
    rows: list[dict[str, Any]], own: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """Return the best tags without an "edit" that another tag makes needless.

    The own tags count even if they are not among the best, so that a general tag
    cannot push out "schranz edit". A new one must not even be another such word.
    """
    rows = list(rows)
    mine = {plain(tag) for tag in own}
    says_edit = any(
        _EDIT_TAG.search(tag) and not _BARE_EDIT_TAG.fullmatch(plain(tag))
        for tag in own
    )
    while True:
        best = rows[:BEST_TAGS]
        names = mine | {plain(row["tag"]) for row in best}
        for row in best:
            name = plain(row["tag"])
            if not (bare := _BARE_EDIT_TAG.fullmatch(name)):
                continue
            if (says_edit and name not in mine) or any(
                bare[1] in other and other != name for other in names
            ):
                rows.remove(row)
                break
        else:
            return best


def _suggest(
    track: Track,
    known: dict[str, dict[str, Any]],
    what: Traits,
    report: dict[str, Any] | None,
    genres: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Pick the best tags. Few tags are usual in the scene, so each must count.

    The genres are those the user chose. They count more than the title.
    """
    present = track_tags(track)
    mistakes = split_tags(track, known)
    split = {tag_key(tag) for mistake in mistakes for tag in mistake["found"]}
    # The scene is found by searching for a style, so that style is next to every
    # other tag there. Only the upload itself can tell whether it fits.
    styles = named_styles(track.title, present.values())
    from_title = {plain(name) for name in find_styles(track.title).values()}
    chosen = sort_genres(genres or ())
    if chosen:
        # Keep a style in the title only if it could not have been chosen.
        styles = {
            family: name
            for family, name in find_styles(track.title).items()
            if not find_genres(name)
        }
        for key in reversed(chosen):
            styles[BY_KEY[key].family] = BY_KEY[key].tag
    chosen_tags = {plain(term): key for key in chosen for term in BY_KEY[key].terms}
    foreign = missing_style(report, styles)
    context = [known[key]["with"] for key in present if key in known]

    def fits(key: str) -> float:
        """Return how often the tag appears together with the present ones."""
        if not context:
            return known[key]["share"]
        return mean(tags.get(key, 0.0) for tags in context)

    def other_style(key: str) -> bool:
        named = {*find_genres(key)} - {UMBRELLA}
        if chosen and named and not named & {*chosen}:
            return True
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
    song_tags = 0
    for tag in track.tags:
        if (key := tag_key(tag)) in taken:
            continue
        taken.add(key)
        runs_badly = known.get(key, {}).get("status") == BELOW
        if plain(key) in chosen_tags:
            found.append((GENRE, entry(key, tag, "keep")))
        elif (
            plain(key) in from_title
            and not other_style(key)
            and (foreign or not runs_badly)
        ):
            found.append((TITLE_STYLE, entry(key, tag, "keep")))
        elif (
            what.kind == EDIT
            and song_tags < MAX_SONG_TAGS
            and _names_song(tag, track.title)
        ):
            song_tags += 1
            reason = "keep" if key in known else "keep_unproven"
            found.append((SONG, entry(key, tag, reason)))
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
    for genre in chosen:
        spellings = {plain(term) for term in BY_KEY[genre].terms}
        if spellings & {plain(tag) for tag in taken}:
            continue
        # Take the spelling that is more common in the scene.
        key = max(
            (k for k in known if plain(k) in spellings),
            key=lambda k: known[k]["tracks"],
            default=tag_key(BY_KEY[genre].tag),
        )
        taken.add(key)
        tag = known[key]["tag"] if key in known else BY_KEY[genre].tag
        found.append((GENRE, entry(key, tag, "genre")))
    for family, name in styles.items():
        if chosen and family in {BY_KEY[key].family for key in chosen}:
            continue
        key = tag_key(name)
        if plain(key) not in from_title or plain(key) in {plain(k) for k in taken}:
            continue
        # Take the spelling that is more common in the scene.
        spellings = [k for k in known if plain(k) == plain(key)]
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
        best.setdefault(plain(row["tag"]), row)
    needless = {row["tag"] for row in review}
    own = [tag for tag in track.tags if tag not in needless and _may_stay(tag, what)]
    tags = _without_repeats(list(best.values()), own)
    return {
        "track": track.title,
        "url": track.permalink_url,
        "kind": what.kind,
        "style": foreign,
        "genres": chosen
        if genres is not None
        else detect_genres(track.title, present.values()),
        "tags": tags,
        "review": review,
        "mistakes": mistakes,
        "enough": len(tags) == BEST_TAGS,
    }


def _genres(track: Track, chosen: Iterable[str] | None) -> list[str]:
    if chosen is not None:
        return sort_genres(chosen)
    return detect_genres(track.title, track_tags(track).values())


def advise(
    report: dict[str, Any] | None,
    tracks: Iterable[Track],
    kinds: Mapping[str, str] | None = None,
    genres: Mapping[str, Iterable[str]] | None = None,
) -> list[dict[str, Any]]:
    """Return a suggestion for every upload, in the order of the titles.

    Kind and genres come from the title and the tags, unless the user chose them.
    """
    result = []
    for track in sorted(tracks, key=lambda track: track.title.casefold()):
        what = traits(track, (kinds or {}).get(track.urn))
        own = (genres or {}).get(track.urn)
        known = _known(report, what.kind, _genres(track, own))
        result.append(_suggest(track, known, what, report, own))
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
    genres: Iterable[str] | None = None,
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
    known = _known(report, what.kind, _genres(track, genres))
    advice = _suggest(track, known, what, report, genres)
    split = {tag for mistake in advice["mistakes"] for tag in mistake["found"]}
    return {
        "kind": what.kind,
        "free": what.free,
        "style": advice["style"],
        "genres": advice["genres"],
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
