"""What the user could do next. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any

from .api import CommentMark
from .scene import parse_time

QUESTION, CONTACT, TAGS, SEND = "question", "contact", "tags", "send"
MAX_AGE = timedelta(days=180)
# A reply on SoundCloud has the position of the comment it belongs to.
SAME_PLACE_MS = 1000
MAX_QUESTIONS, MAX_CONTACTS, MAX_TAGS, MAX_LISTS = 20, 10, 5, 5
MAX_NAMED_TAGS = 4


@dataclass(frozen=True, slots=True)
class Question:
    """An unanswered question below an own upload, without who asked."""

    key: str
    track: str
    position_ms: int | None
    created: datetime


def _key(*parts: str) -> str:
    """Return a name for an entry that says nothing about other people."""
    return sha256("|".join(parts).encode()).hexdigest()[:20]


def open_questions(
    comments: Mapping[str, Iterable[CommentMark]], own_urn: str, now: datetime
) -> list[Question]:
    """Return the questions for a track that the artist did not answer."""
    found = []
    for track, marks in comments.items():
        listed = [(mark, parse_time(mark.created_at)) for mark in marks]
        answers = [
            (mark.position_ms, created)
            for mark, created in listed
            if created and mark.user_urn == own_urn
        ]
        found += [
            Question(mark.urn, track, mark.position_ms, created)
            for mark, created in listed
            if mark.asks
            and mark.urn
            and created
            and mark.user_urn != own_urn
            and now - created <= MAX_AGE
            and not any(
                when >= created and _same_place(place, mark.position_ms)
                for place, when in answers
            )
        ]
    return sorted(found, key=lambda item: item.created, reverse=True)


def _same_place(first: int | None, second: int | None) -> bool:
    if first is None or second is None:
        return first is second
    return abs(first - second) <= SAME_PLACE_MS


def _contacts(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return who played own tracks for certain, each once."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        url = row["artist_url"]
        tracks = [item["id"] for item in row["tracks"] if item["sure"] and item["id"]]
        if not url or not tracks:
            continue
        item = found.setdefault(
            url,
            {
                "kind": CONTACT,
                "key": _key(CONTACT, url),
                "name": row["artist"],
                "url": url,
                "tracks": [],
            },
        )
        item["tracks"] = list(dict.fromkeys([*item["tracks"], *tracks]))
    return sorted(found.values(), key=lambda item: -len(item["tracks"]))


def _tags(uploads: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return uploads with wrong or missing tags, wrong ones first."""
    rows = [
        {
            "kind": TAGS,
            "key": _key(TAGS, item["id"], *sorted([*item["bad"], *item["add"]])),
            "track": item["id"],
            "bad": item["bad"][:MAX_NAMED_TAGS],
            "add": item["add"][:MAX_NAMED_TAGS],
        }
        for item in uploads
        if item["bad"] or item["add"]
    ]
    return sorted(rows, key=lambda row: not row["bad"])


def collect(
    page: Mapping[str, Any], questions: Iterable[Question], done: Collection[str]
) -> list[dict[str, Any]]:
    """Return everything that is open, the most urgent first."""
    asked = [
        {
            "kind": QUESTION,
            "key": _key(QUESTION, item.key),
            "track": item.track,
            "at": None if item.position_ms is None else item.position_ms // 1000,
            "day": item.created.date().isoformat(),
        }
        for item in questions
    ]
    youtube = (page["youtube"] or {}).get("rows") or []
    contacts = _contacts([*(page["played"] or []), *youtube])
    sent = {row["target"] for row in page["outbox"]}
    lists = [
        {
            "kind": SEND,
            "key": _key(SEND, row["urn"]),
            "title": row["title"],
            "url": row["url"],
            "fit": row["fit"],
            "likes": row["likes"],
        }
        for row in page["playlists"] or ()
        if row["suits"] and not row["own"] and row["urn"] not in sent
    ]
    return [
        item
        for group, limit in (
            (asked, MAX_QUESTIONS),
            (contacts, MAX_CONTACTS),
            (_tags([*page["tracks"], *page["sets"]]), MAX_TAGS),
            (lists, MAX_LISTS),
        )
        for item in [item for item in group if item["key"] not in done][:limit]
    ]
