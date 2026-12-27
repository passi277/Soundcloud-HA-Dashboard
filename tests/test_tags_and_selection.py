import pytest

from custom_components.track_radar.api import Track, parse_tag_list
from custom_components.track_radar.const import DEFAULT_EXCLUDED_WORDS
from custom_components.track_radar.selection import is_selected

from .fakes import track


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ()),
        ("", ()),
        ('Schranz "Hard Techno" Rave', ("Schranz", "Hard Techno", "Rave")),
        ("Hard Techno", ("Hard", "Techno")),
        ('"Hard Techno" Hardtechno', ("Hard Techno", "Hardtechno")),
        ("geo:lat=1.5 Rave soundcloud:source=app", ("Rave",)),
        ("Rave rave RAVE", ("Rave",)),
        ('"  Hard   Techno "', ("Hard Techno",)),
        ('Rave "Hard Techno', ("Rave", "Hard", "Techno")),
        ('"" Rave', ("Rave",)),
        ("Künstler 4/4 a:b", ("Künstler", "4/4", "a:b")),
    ],
)
def test_parse_tag_list(raw, expected):
    assert parse_tag_list(raw) == expected


@pytest.mark.parametrize(
    ("title", "minutes", "selected"),
    [
        ("Demo Track", 5, True),
        ("Reset", 5, True),
        ("Sunset Drive", 5, True),
        ("Example DJ-Set", 5, False),
        ("SET 04", 5, False),
        ("Summer Sets [2026]", 5, False),
        ("Example Liveset", 5, False),
        ("Long Recording", 16, False),
        ("Long Track", 15, True),
    ],
)
def test_selection(title, minutes, selected):
    item = Track.from_api(track(1, title, duration=minutes * 60_000))
    assert is_selected(item, DEFAULT_EXCLUDED_WORDS, 15) is selected


def test_selection_without_words_or_duration():
    item = Track.from_api(track(1, "A Set", duration=None))
    assert is_selected(item, ["", " "], 15)


def test_missing_and_hidden_counters_are_unknown():
    bare = Track.from_api({"urn": "soundcloud:tracks:1", "title": "Demo"})
    hidden = Track.from_api(
        track(
            1,
            playback_count=0,
            favoritings_count=0,
            reveal_stats=False,
            reveal_comments=False,
        )
    )
    for item in (bare, hidden):
        assert (item.plays, item.likes, item.reposts) == (None, None, None)
        assert (item.comments, item.downloads, item.like_rate) == (None, None, None)


def test_like_rate():
    assert Track.from_api(track(1)).like_rate == 5
    assert Track.from_api(track(1, playback_count=0)).like_rate is None
    assert Track.from_api(track(1, favoritings_count=0)).like_rate == 0
