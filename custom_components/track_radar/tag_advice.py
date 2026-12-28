"""Advice for the tags of the user's own tracks. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
from statistics import mean
from typing import Any

from .api import Track, parse_tag_list
from .scene import ABOVE, BELOW, TOO_FEW, tag_key, track_tags

MIN_TAGS = 8
MAX_TAGS = 12
# Room that is kept free for tags that run above average.
ROOM_FOR_NEW = 4
# A new tag must appear together with the present tags this often.
MIN_FIT = 0.1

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


def _suggest(track: Track, known: dict[str, dict[str, Any]]) -> dict[str, Any]:
    present = track_tags(track)
    mistakes = split_tags(track, known)
    split = {tag_key(tag) for mistake in mistakes for tag in mistake["found"]}
    context = [known[key]["with"] for key in present if key in known]

    def fits(key: str) -> float:
        """Return how often the tag appears together with the present ones."""
        if not context:
            return known[key]["share"]
        return mean(tags.get(key, 0.0) for tags in context)

    def score(key: str) -> float:
        row = known[key]
        # An uncertain ratio must not push a tag.
        return fits(key) * (row["ratio"] if row["status"] == ABOVE else 1.0)

    def entry(key: str, tag: str, reason: str) -> dict[str, Any]:
        row = known.get(key)
        return {
            "tag": tag,
            "reason": reason,
            "status": row["status"] if row else TOO_FEW,
            "ratio": row["ratio"] if row else None,
            "tracks": row["tracks"] if row else None,
        }

    tags = [
        entry(tag_key(m["suggestion"]), m["suggestion"], "joined") for m in mistakes
    ]
    taken = {tag_key(item["tag"]) for item in tags} | split

    new = sorted(
        (
            key
            for key, row in known.items()
            if key not in present
            and key not in taken
            and row["status"] != BELOW
            and fits(key) >= MIN_FIT
        ),
        key=score,
        reverse=True,
    )
    # Clearly better tags come first, however rare they are.
    better = [key for key in new if known[key]["status"] == ABOVE][:ROOM_FOR_NEW]
    room = len(better)
    new = better + [key for key in new if key not in better]
    own = [(tag_key(tag), tag) for tag in track.tags if tag_key(tag) not in taken]
    review = [
        entry(key, tag, "below")
        for key, tag in own
        if key in known and known[key]["status"] == BELOW
    ]
    keep = [
        (key, tag)
        for key, tag in own
        if key not in known or known[key]["status"] != BELOW
    ]
    # Tags without data stay behind the others, but in their order.
    keep.sort(key=lambda item: -score(item[0]) if item[0] in known else 1.0)
    tags += [
        entry(key, tag, "keep" if key in known else "keep_unproven")
        for key, tag in keep[: MAX_TAGS - room - len(tags)]
    ]
    for key in new[: MAX_TAGS - len(tags)]:
        row = known[key]
        reason = (
            ABOVE
            if row["status"] == ABOVE
            else "popular"
            if row["good_share"] > row["share"]
            else "fits"
        )
        tags.append(entry(key, row["tag"], reason))
    return {
        "track": track.title,
        "url": track.permalink_url,
        "tags": tags,
        "review": review,
        "mistakes": mistakes,
        "enough": len(tags) >= MIN_TAGS,
    }


def advise(
    report: dict[str, Any] | None, tracks: Iterable[Track]
) -> list[dict[str, Any]]:
    """Return a suggestion for every track, in the order of the titles."""
    known = {row["key"]: row for row in report["tags"]} if report else {}
    return [
        _suggest(track, known)
        for track in sorted(tracks, key=lambda track: track.title.casefold())
    ]


def check_tags(report: dict[str, Any], text: str) -> dict[str, Any]:
    """Judge tags that are only planned.

    The text is a list with commas, or written like in the tag field.
    """
    parts = text.replace("\n", ",")
    planned = (
        [part.strip().strip('"') for part in parts.split(",")]
        if "," in parts
        else parse_tag_list(parts)
    )
    tags = {}
    for tag in planned:
        if key := tag_key(name := tag.strip().lstrip("#").strip()):
            tags.setdefault(key, name)
    track = Track(
        urn="",
        title="",
        permalink_url=None,
        created_at=None,
        duration_ms=None,
        bpm=None,
        genre=None,
        tags=tuple(tags.values()),
        plays=None,
        likes=None,
        reposts=None,
        comments=None,
        downloads=None,
    )
    known = {row["key"]: row for row in report["tags"]}
    advice = _suggest(track, known)
    split = {tag for mistake in advice["mistakes"] for tag in mistake["found"]}
    return {
        "tags": [
            {
                "tag": tag,
                "status": known[key]["status"] if key in known else TOO_FEW,
                "ratio": known[key]["ratio"] if key in known else None,
                "tracks": known[key]["tracks"] if key in known else None,
                "split": tag in split,
            }
            for key, tag in tags.items()
        ],
        "add": [
            {"tag": row["tag"], "ratio": row["ratio"], "status": row["status"]}
            for row in advice["tags"]
            if not row["reason"].startswith("keep")
        ],
        "tip": [row["tag"] for row in advice["tags"]],
        "mistakes": advice["mistakes"],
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


def tag_table(report: dict[str, Any], tracks: Iterable[Track]) -> list[dict[str, Any]]:
    """Return the tags of the scene and how many own tracks use them."""
    own = [track_tags(track) for track in tracks]
    return [
        {
            **{
                k: v for k, v in row.items() if k not in ("key", "with", "single_words")
            },
            "own_tracks": sum(row["key"] in tags for tags in own),
        }
        for row in report["tags"]
    ]
