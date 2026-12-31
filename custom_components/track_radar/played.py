"""Find own tracks in the sets of others. Does not import Home Assistant."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
import re
from typing import Any
import unicodedata

from .api import FoundSet, Track
from .scene import is_edit
from .styles import STYLES, find_styles

TRACKLIST, COMMENT = "tracklist", "comment"

_EDIT_WORD = re.compile(
    r"\b(edit|remix|bootleg|rework|mash-?up|flip|mix|version|vip)s?\b", re.IGNORECASE
)
_FEATURING = re.compile(r"\s+(feat|ft)\b.*", re.IGNORECASE)
_BRACKETS = re.compile(r"[(\[]([^)\]]*)[)\]]")
_CLOCK = re.compile(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")
# So many words may be between the name of the artist and the song.
NEAR = 12
MIN_SONG = 3
# Shorter names have too many neighbours that are other words.
MIN_VARIANT = 6

RETENTION = timedelta(days=90)
MAX_WAITING = 2000
# With this many more comments a set is worth another look.
GROWTH, MORE = 1.5, 5


def _words(text: str) -> list[str]:
    """Return the words without case and accents."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", plain)


def _key(text: str) -> str:
    return "".join(_words(text))


def _places(words: list[str], wanted: str) -> list[int]:
    """Return where words that make up the wanted text start, however they are split."""
    found = []
    for start in range(len(words)):
        joined = ""
        for word in words[start:]:
            joined += word
            if joined == wanted:
                found.append(start)
            if not wanted.startswith(joined):
                break
    return found


def misspellings(name: str) -> list[str]:
    """Return how a name is often written by ear, the closest ones first."""
    if len(name) < MIN_VARIANT:
        return []
    single = re.sub(r"(.)\1", r"\1", name)
    found = [single]
    for wrong, right in (("c", "k"), ("k", "c")):
        found += [name.replace(wrong, right), single.replace(wrong, right)]
    return [word for word in dict.fromkeys(found) if word != name]


def _editor(bracket: str) -> str:
    """Return who made an edit, without the style and the word for an edit."""
    for _, _, pattern in STYLES:
        bracket = pattern.sub(" ", bracket)
    return " ".join(_EDIT_WORD.sub(" ", bracket).split())


def artist_names(titles: Iterable[str], username: str) -> list[str]:
    """Return the names that several titles credit, or else the profile's name."""
    names: Counter[str] = Counter()
    # A search needs the name as it is written.
    written: dict[str, str] = {}
    for title in titles:
        if is_edit(title):
            found = {_editor(b) for b in _BRACKETS.findall(title) if is_edit(b)}
        else:
            head, dash, _ = _BRACKETS.sub("", title).partition(" - ")
            found = {head.strip()} if dash else set()
        keys = {_key(name): name for name in found if _key(name)}
        names.update(keys.keys())
        written = keys | written
    return [written[key] for key, count in names.most_common() if count > 1] or [
        username
    ]


@dataclass(frozen=True, slots=True)
class Mention:
    """An own track, or only the artist, in a text."""

    track: str | None
    sure: bool
    position_ms: int | None = None
    # Where YouTube has it, to see later whether it is still there.
    comment: str | None = None


@dataclass(frozen=True, slots=True)
class _Song:
    urn: str
    title: str
    key: str
    # Only an edit can be told from others of that name without the artist.
    style: str | None


class Matcher:
    """Recognise the own tracks in tracklists and comments."""

    def __init__(self, tracks: Iterable[Track], username: str) -> None:
        """Take the names and songs from the titles."""
        tracks = list(tracks)
        self.written = artist_names((track.title for track in tracks), username)
        self.names = [key for name in self.written if (key := _key(name))]
        self.misspelled = [
            word
            for name in self.names
            for word in misspellings(name)
            if word not in self.names
        ]
        self.songs: list[_Song] = []
        for track in tracks:
            head = _BRACKETS.sub("", track.title)
            title = _FEATURING.sub("", head.rpartition(" - ")[2]).strip()
            key = _key(title)
            styles = find_styles(track.title) if is_edit(track.title) else {}
            if len(key) >= MIN_SONG:
                self.songs.append(
                    _Song(track.urn, title, key, next(iter(styles.values()), None))
                )

    @property
    def searches(self) -> list[str]:
        """Return what to search for."""
        name = self.written[0]
        return [*self.written[:3], *(f"{name} {song.title}" for song in self.songs)]

    @property
    def edits(self) -> list[str]:
        """Return the edits by song and style, as others may write them."""
        return [f"{song.title} {song.style}" for song in self.songs if song.style]

    def names_artist(self, text: str) -> bool:
        """Return whether a text names the artist."""
        words = _words(text)
        return any(_places(words, name) for name in self.names)

    def find(self, text: str) -> list[Mention]:
        """Return the mentions of a text, line by line."""
        # Thousands of descriptions are read, and nearly all name nothing.
        joined = _key(text)
        names = (*self.names, *self.misspelled)
        if not any(name in joined for name in names) and not any(
            song.style and song.key in joined for song in self.songs
        ):
            return []
        return [found for line in text.splitlines() for found in self._in_line(line)]

    def _in_line(self, line: str) -> list[Mention]:
        words = _words(line)
        joined = "".join(words)
        artist = [
            place
            for name in self.names
            if name in joined
            for place in _places(words, name)
        ]
        # A wrong spelling may also be somebody else.
        similar = [
            place
            for name in self.misspelled
            if name in joined
            for place in _places(words, name)
        ]
        found: list[Mention] = []
        clock = find_clock(line)
        for song in self.songs:
            if song.key not in joined or not (places := _places(words, song.key)):
                continue
            if any(abs(a - b) <= NEAR for a in artist for b in places):
                found.append(Mention(song.urn, True, clock))
            elif any(abs(a - b) <= NEAR for a in similar for b in places) or (
                not artist and song.style and _same_edit(line, words, song)
            ):
                found.append(Mention(song.urn, False, clock))
        if (artist or similar) and not found:
            found.append(Mention(None, False, clock))
        return found


def _same_edit(line: str, words: list[str], song: _Song) -> bool:
    """Return whether a line names an edit of a style, but nobody who made it."""
    style = song.style or ""
    if style not in find_styles(line).values():
        return False
    # Without the word for an edit, the style has to follow the song.
    if not is_edit(line) and not _places(words, song.key + _key(style)):
        return False
    return not any(_editor(b) for b in _BRACKETS.findall(line) if is_edit(b))


def find_clock(line: str) -> int | None:
    """Return the first time in a text."""
    if not (match := _CLOCK.search(line)):
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return (hours * 3600 + minutes * 60 + seconds) * 1000


class Hits:
    """Remember which own tracks were found where."""

    def __init__(self, state: Mapping[str, Any]) -> None:
        """Load the state of an earlier run."""
        self.hits: dict[str, list[dict[str, Any]]] = dict(state.get("hits", {}))
        # What was reported. Hits of an older version are not news any more.
        self.told: set[str] = set(
            state["told"]
            if "told" in state
            else (_told(urn, row) for urn, rows in self.hits.items() for row in rows)
        )

    def add(
        self,
        urn: str,
        mentions: Iterable[Mention],
        source: str,
        duration_ms: int | None = None,
    ) -> bool:
        """Keep the best mention of every track in a set."""
        rows = {row["track"]: row for row in self.hits.get(urn, ())}
        before = dict(rows)
        for item in mentions:
            position = item.position_ms
            if duration_ms and position is not None and position > duration_ms:
                position = None
            row = {
                "track": item.track,
                "sure": item.sure,
                "source": source,
                "position": position,
            }
            if item.comment:
                row["comment"] = item.comment
            old = rows.get(item.track)
            if old is None or _worth(row) > _worth(old):
                rows[item.track] = row
        if len(rows) > 1:
            # Just the name adds nothing to a track.
            rows.pop(None, None)
        if rows == before:
            return False
        self.hits[urn] = list(rows.values())
        return True

    def tell(
        self, shown: Iterable[tuple[str, Iterable[Mapping[str, Any]]]]
    ) -> list[dict[str, Any]]:
        """Return what was not reported yet, and remember it as reported."""
        self.told = {key for key in self.told if key.split("|")[0] in self.hits}
        new = []
        for urn, rows in shown:
            for row in rows:
                better = _told(urn, {**row, "sure": True})
                if _told(urn, row) not in self.told and better not in self.told:
                    self.told.add(_told(urn, row))
                    new.append(dict(row))
        return new


def _told(urn: str, row: Mapping[str, Any]) -> str:
    return f"{urn}|{row['track'] or ''}|{int(row['sure'])}"


class PlayedLog(Hits):
    """Remember what was looked at and what was found, by URN and date only."""

    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        """Load the state of an earlier run."""
        state = state or {}
        # When a set was read, and how many comments it had.
        self.checked: dict[str, list[Any]] = dict(state.get("checked", {}))
        self.people: dict[str, str] = dict(state.get("people", {}))
        # Sets to read: how promising they are, their number of comments, since when.
        self.waiting: dict[str, list[Any]] = dict(state.get("waiting", {}))
        super().__init__(state)
        self.last_run: str | None = state.get("last_run")
        self.last_search: str | None = state.get("last_search")

    def as_dict(self) -> dict[str, Any]:
        """Return the state to store."""
        return {
            "checked": self.checked,
            "people": self.people,
            "waiting": self.waiting,
            "hits": self.hits,
            "told": sorted(self.told),
            "last_run": self.last_run,
            "last_search": self.last_search,
        }

    def purge(self, today: date) -> None:
        """Forget what was looked at long ago."""
        oldest = (today - RETENTION).isoformat()
        self.checked = {u: row for u, row in self.checked.items() if row[0] >= oldest}
        self.people = {urn: day for urn, day in self.people.items() if day >= oldest}
        self.waiting = {u: row for u, row in self.waiting.items() if row[2] >= oldest}

    def note(
        self, item: FoundSet, mentions: list[Mention], priority: int, today: date
    ) -> bool:
        """Keep the mentions in a description. Return whether anything changed."""
        changed = self.add(item.urn, mentions, TRACKLIST, item.duration_ms)
        comments = item.comments or 0
        seen = self.checked.get(item.urn)
        if not comments or (seen and comments < seen[1] * GROWTH + MORE):
            return changed
        before = self.waiting.get(item.urn, [0, 0, today.isoformat()])
        now = [max(priority, before[0]), comments, before[2]]
        new = item.urn not in self.waiting
        self.waiting[item.urn] = now
        return changed or new or now != before

    def next_sets(self, limit: int) -> list[str]:
        """Return the most promising sets whose comments were not read."""
        order = sorted(self.waiting.items(), key=lambda i: (-i[1][0], -i[1][1], i[0]))
        self.waiting = dict(order[:MAX_WAITING])
        return [urn for urn, _ in order[:limit]]

    def done(self, urn: str, today: date) -> None:
        """Remember that the comments of a set were read."""
        comments = self.waiting.pop(urn, [0, 0])[1]
        self.checked[urn] = [today.isoformat(), comments]

    def forget(self, urn: str) -> None:
        """Drop a set that no longer exists."""
        for items in (self.hits, self.waiting, self.checked):
            items.pop(urn, None)


def _worth(row: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    return row["sure"], row["position"] is not None, row["source"] == TRACKLIST
