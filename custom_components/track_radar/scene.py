"""Statistics about the scene. Does not import Home Assistant.

Plays are never compared directly. A regression estimates how many plays a track
of this age by an artist of this size usually has, and every result is the ratio
to that estimate. Each artist counts once per result, so nobody can dominate it.
All results are correlations and say nothing about causes.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
import math
import re
from statistics import median
from typing import Any

from .api import FoundTrack, Track
from .selection import is_selected

MIN_AGE_DAYS = 14
MIN_TRACKS = 15
MIN_ARTISTS = 8
# Below this the regression itself means little.
MIN_SAMPLE = 50
# Size of the artists in the comparison group.
PEER_FOLLOWERS = (300, 2000)
MIN_PEER_TRACKS = 2

ABOVE = "above"
BELOW = "below"
UNCLEAR = "unclear"
TOO_FEW = "too_little_data"

# A niche tag is used by at most this share of the artists.
NICHE_SHARE = 0.05
DIFFERENT = "different"

_FREE = re.compile(r"\bfree\s*-?\s*(dl|download)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SceneSettings:
    """What belongs to the scene."""

    terms: tuple[str, ...]
    bpm_min: int
    bpm_max: int
    days: int
    excluded_words: tuple[str, ...]
    max_minutes: int

    def as_list(self) -> list[Any]:
        """Return a form that survives storage and can be compared."""
        return [
            sorted(term.casefold() for term in self.terms),
            self.bpm_min,
            self.bpm_max,
            self.days,
            sorted(self.excluded_words),
            self.max_minutes,
        ]


@dataclass(frozen=True, slots=True)
class _Sample:
    """A usable track. The score is the logarithm of its plays ratio."""

    artist: str
    followers: int
    tags: dict[str, str]
    tag_count: int
    minutes: float | None
    free: bool
    weekday: int
    has_bpm: bool
    score: float = 0.0


def tag_key(tag: str) -> str:
    """Return what makes two tags equal: case and a leading # do not matter.

    ``Hard Techno`` and ``Hardtechno`` are different tags on purpose.
    """
    return " ".join(tag.lstrip("#").split()).casefold()


def track_tags(track: Track) -> dict[str, str]:
    """Return all tags by key. The genre works like a first tag."""
    tags: dict[str, str] = {}
    for tag in (track.genre or "", *track.tags):
        if key := tag_key(tag):
            tags.setdefault(key, " ".join(tag.lstrip("#").split()))
    return tags


def parse_time(value: str | None) -> datetime | None:
    """Parse the time format of the API."""
    for pattern in ("%Y/%m/%d %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(value or "", pattern)
        except ValueError:
            continue
    return None


# --- statistics -------------------------------------------------------------


def median_interval(values: Iterable[float]) -> tuple[float, float] | None:
    """Return the 95 % confidence interval of the median, or None if impossible.

    Uses order statistics, so it needs no assumption about the distribution.
    """
    ordered = sorted(values)
    n = len(ordered)
    rank, tail = 0, 0.0
    while (tail := tail + math.comb(n, rank) / 2**n) <= 0.025:
        rank += 1
    return (ordered[rank - 1], ordered[n - rank]) if rank else None


def share_interval(hits: int, total: int) -> tuple[float, float]:
    """Return the 95 % confidence interval of a share (Wilson)."""
    z = 1.96
    share = hits / total
    middle = share + z * z / (2 * total)
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def fit(
    rows: Sequence[Sequence[float]], values: Sequence[float], weights: Sequence[float]
) -> list[float]:
    """Return the coefficients of a weighted least squares fit."""
    size = len(rows[0])
    matrix = [
        [
            sum(w * r[i] * r[j] for r, w in zip(rows, weights, strict=True))
            # Keeps the system solvable when a column never changes.
            + (1e-9 if i == j else 0.0)
            for j in range(size)
        ]
        + [sum(w * r[i] * v for r, v, w in zip(rows, values, weights, strict=True))]
        for i in range(size)
    ]
    for i in range(size):
        pivot = max(range(i, size), key=lambda k: abs(matrix[k][i]))
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        for k in range(size):
            if k != i:
                factor = matrix[k][i] / matrix[i][i]
                matrix[k] = [
                    a - factor * b for a, b in zip(matrix[k], matrix[i], strict=True)
                ]
    return [matrix[i][size] / matrix[i][i] for i in range(size)]


def _artist_medians(samples: Iterable[_Sample]) -> dict[str, float]:
    scores: dict[str, list[float]] = defaultdict(list)
    for sample in samples:
        scores[sample.artist].append(sample.score)
    return {artist: median(values) for artist, values in scores.items()}


def _performance(samples: Sequence[_Sample], center: float) -> dict[str, Any]:
    """Compare a group of tracks with the typical track of the scene."""
    medians = _artist_medians(samples).values()
    result: dict[str, Any] = {
        "tracks": len(samples),
        "artists": len(medians),
        "ratio": None,
        "low": None,
        "high": None,
        "status": TOO_FEW,
    }
    interval = median_interval(medians)
    if len(samples) < MIN_TRACKS or len(medians) < MIN_ARTISTS or interval is None:
        return result
    low, high = (math.exp(value - center) for value in interval)
    result |= {
        "ratio": round(math.exp(median(medians) - center), 2),
        "low": round(low, 2),
        "high": round(high, 2),
        "status": ABOVE if low > 1 else BELOW if high < 1 else UNCLEAR,
    }
    return result


# --- sample -----------------------------------------------------------------


def _in_range(bpm: float, settings: SceneSettings) -> bool:
    # Tempo detection often reports half the tempo.
    return any(
        settings.bpm_min <= round(value) <= settings.bpm_max for value in (bpm, bpm * 2)
    )


def _collect(
    found: Iterable[FoundTrack],
    settings: SceneSettings,
    own_urn: str,
    now: datetime,
    tz: tzinfo,
) -> tuple[list[_Sample], dict[str, int]]:
    """Pick the usable tracks and count why the others are not used."""
    terms = [re.sub(r"[\s-]", "", tag_key(term)) for term in settings.terms]
    unique = {item.track.urn: item for item in found}
    counts: Counter[str] = Counter()
    raw: list[tuple[_Sample, list[float], float]] = []
    for item in unique.values():
        track = item.track
        created = parse_time(track.created_at)
        tags = track_tags(track)
        plain = [re.sub(r"[\s-]", "", key) for key in tags]
        age = (now - created) / timedelta(days=1) if created else None
        if item.artist_urn == own_urn:
            counts["own"] += 1
        elif not any(term in key for term in terms for key in plain):
            counts["other_genre"] += 1
        elif age is None or age > settings.days + 1:
            counts["outside_period"] += 1
        elif age < MIN_AGE_DAYS:
            counts["too_new"] += 1
        elif not is_selected(track, settings.excluded_words, settings.max_minutes):
            counts["sets"] += 1
        elif track.plays is None or item.artist_followers is None:
            counts["hidden_numbers"] += 1
        elif track.bpm is not None and not _in_range(track.bpm, settings):
            counts["other_bpm"] += 1
        else:
            counts["without_bpm" if track.bpm is None else "with_bpm"] += 1
            sample = _Sample(
                artist=item.artist_urn,
                followers=item.artist_followers,
                tags=tags,
                tag_count=len(track.tags),
                minutes=track.duration_ms / 60_000 if track.duration_ms else None,
                free=bool(_FREE.search(track.title)),
                weekday=created.astimezone(tz).weekday() if created else 0,
                has_bpm=track.bpm is not None,
            )
            size = math.log(item.artist_followers + 1)
            raw.append((sample, [1.0, size, math.log(age)], math.log(track.plays + 1)))

    names = [
        "with_bpm",
        "without_bpm",
        "other_bpm",
        "sets",
        "hidden_numbers",
        "too_new",
        "other_genre",
        "outside_period",
        "own",
    ]
    summary = {"found": len(unique), "used": len(raw)}
    summary |= {name: counts[name] for name in names}
    if not raw:
        return [], summary
    per_artist = Counter(sample.artist for sample, _, _ in raw)
    model = fit(
        [row for _, row, _ in raw],
        [value for _, _, value in raw],
        [1 / per_artist[sample.artist] for sample, _, _ in raw],
    )
    samples = [
        replace(
            sample, score=value - sum(a * b for a, b in zip(model, row, strict=True))
        )
        for sample, row, value in raw
    ]
    return samples, summary


# --- report -----------------------------------------------------------------


def _tag_rows(samples: Sequence[_Sample], center: float) -> list[dict[str, Any]]:
    """Describe all tags with enough data. Rare tags are not even named."""
    by_tag: dict[str, list[_Sample]] = defaultdict(list)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for sample in samples:
        for key, spelling in sample.tags.items():
            by_tag[key].append(sample)
            spellings[key][spelling] += 1

    limit = sorted((s.score for s in samples), reverse=True)[len(samples) // 4]
    good = [s for s in samples if s.score >= limit]
    good_artists = len({s.artist for s in good})
    all_artists = len({s.artist for s in samples})
    strong = {
        key: result
        for key, group in by_tag.items()
        if (result := _performance(group, center))["status"] != TOO_FEW
    }
    rows = []
    for key, result in strong.items():
        artists = {s.artist for s in by_tag[key]}
        together: dict[str, set[str]] = defaultdict(set)
        for sample in by_tag[key]:
            for other in sample.tags:
                if other != key and other in strong:
                    together[other].add(sample.artist)
        words = key.split()
        rows.append(
            {
                "key": key,
                "tag": spellings[key].most_common(1)[0][0],
                **result,
                "without_bpm": sum(not s.has_bpm for s in by_tag[key]),
                # Shares count artists, not tracks.
                "share": round(len(artists) / all_artists, 3),
                "good_share": round(
                    len({s.artist for s in good if key in s.tags}) / good_artists, 3
                ),
                "with": {
                    other: round(len(users) / len(artists), 2)
                    for other, users in together.items()
                    if len(users) >= 3
                },
                # How often the rarer word stands alone, to find split tags.
                "single_words": min(len(by_tag.get(word, ())) for word in words)
                if len(words) == 2
                else None,
            }
        )
    return sorted(rows, key=lambda row: (-row["good_share"], -row["tracks"]))


def _values(values: list[float]) -> dict[str, Any]:
    interval = median_interval(values) if values else None
    if len(values) < MIN_ARTISTS or interval is None:
        return {"artists": len(values), "value": None, "low": None, "high": None}
    return {
        "artists": len(values),
        "value": round(median(values), 1),
        "low": round(interval[0], 1),
        "high": round(interval[1], 1),
    }


def _shares(hits: int, total: int) -> dict[str, Any]:
    if total < MIN_ARTISTS:
        return {"artists": total, "value": None, "low": None, "high": None}
    low, high = share_interval(hits, total)
    return {
        "artists": total,
        "value": round(hits / total * 100),
        "low": round(low * 100),
        "high": round(high * 100),
    }


def _contrast(name: str, top: dict[str, Any], rest: dict[str, Any]) -> dict[str, Any]:
    if top["value"] is None or rest["value"] is None:
        status = TOO_FEW
    elif top["low"] > rest["high"] or top["high"] < rest["low"]:
        status = DIFFERENT
    else:
        status = UNCLEAR
    return {"feature": name, "top": top, "rest": rest, "status": status}


def _peers(samples: Sequence[_Sample], center: float) -> dict[str, Any]:
    """Compare small artists that do unusually well with the others of their size."""
    groups: dict[str, list[_Sample]] = defaultdict(list)
    for sample in samples:
        if PEER_FOLLOWERS[0] <= sample.followers <= PEER_FOLLOWERS[1]:
            groups[sample.artist].append(sample)
    groups = {a: g for a, g in groups.items() if len(g) >= MIN_PEER_TRACKS}
    ranked = sorted(groups, key=lambda a: -median(s.score for s in groups[a]))
    split = len(ranked) // 4
    top = [groups[artist] for artist in ranked[:split]]
    rest = [groups[artist] for artist in ranked[split:]]
    peers = [sample for group in groups.values() for sample in group]

    def shares(key: str, name: str) -> dict[str, Any]:
        return _contrast(
            name,
            *(
                _shares(sum(any(key in s.tags for s in g) for g in part), len(part))
                for part in (top, rest)
            ),
        )

    features = [
        _contrast(
            "tag_count",
            *(
                _values([median(s.tag_count for s in g) for g in part])
                for part in (top, rest)
            ),
        ),
        _contrast(
            "minutes",
            *(
                _values(
                    [
                        median(lengths)
                        for g in part
                        if (lengths := [s.minutes for s in g if s.minutes is not None])
                    ]
                )
                for part in (top, rest)
            ),
        ),
        _contrast(
            "free_download",
            *(
                _shares(
                    sum(sum(s.free for s in g) * 2 >= len(g) for g in part), len(part)
                )
                for part in (top, rest)
            ),
        ),
    ]
    users: dict[str, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    for sample in peers:
        for key, spelling in sample.tags.items():
            users[key].add(sample.artist)
            names.setdefault(key, spelling)
    tags = [
        row
        for key, artists in users.items()
        if len(artists) >= MIN_ARTISTS
        and (row := shares(key, names[key]))["status"] != TOO_FEW
    ]
    tags.sort(key=lambda row: row["rest"]["value"] - row["top"]["value"])
    return {
        "artists": len(groups),
        "tracks": len(peers),
        "top_artists": len(top),
        "features": features,
        "weekdays": [
            {
                "weekday": day,
                **_performance([s for s in peers if s.weekday == day], center),
            }
            for day in range(7)
        ],
        "tags": tags[:10],
    }


def evaluate(
    found: Iterable[FoundTrack],
    settings: SceneSettings,
    own_urn: str,
    now: datetime,
    tz: tzinfo,
) -> dict[str, Any]:
    """Return the report. It contains totals only, no artists and no tracks."""
    samples, summary = _collect(found, settings, own_urn, now, tz)
    medians = _artist_medians(samples)
    report: dict[str, Any] = {
        "sample": {**summary, "artists": len(medians)},
        "enough_data": len(samples) >= MIN_SAMPLE,
        "bpm_missing": None,
        "tags": [],
        "peers": None,
    }
    if len(samples) < MIN_SAMPLE:
        return report
    center = median(medians.values())
    report["bpm_missing"] = _performance([s for s in samples if not s.has_bpm], center)
    report["tags"] = _tag_rows(samples, center)
    report["peers"] = _peers(samples, center)
    return report


def niches(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Return tags that few artists use and that run clearly above average."""
    found = [
        row
        for row in report["tags"]
        if row["status"] == ABOVE and row["share"] <= NICHE_SHARE
    ]
    return sorted(found, key=lambda row: -row["low"])
