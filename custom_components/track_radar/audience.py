"""Where followers and supporters come from. Does not import Home Assistant."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from typing import Any

from .api import Account

# Smaller groups are not named, so that nobody can be picked out.
MIN_PEOPLE = 3


def _table(
    people: Iterable[Account],
    field: Callable[[Account], str | None],
    followers: set[str],
    supporters: set[str],
) -> list[dict[str, Any]]:
    groups: dict[str, list[str]] = defaultdict(list)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for person in people:
        if name := " ".join((field(person) or "").split()):
            groups[name.casefold()].append(person.urn)
            spellings[name.casefold()][name] += 1
    rows = [
        {
            "place": spellings[key].most_common(1)[0][0],
            "people": len(urns),
            "followers": sum(urn in followers for urn in urns),
            "supporters": sum(urn in supporters for urn in urns),
        }
        for key, urns in groups.items()
        if len(urns) >= MIN_PEOPLE
    ]
    return sorted(rows, key=lambda row: (-row["people"], row["place"].casefold()))


def places(
    followers: Iterable[Account], supporters: Iterable[Account]
) -> dict[str, Any]:
    """Count people per city and country, everybody once."""
    following = {account.urn: account for account in followers}
    supporting = {account.urn: account for account in supporters}
    people = (supporting | following).values()
    return {
        "people": len(people),
        "with_city": sum(bool(p.city) for p in people),
        "with_country": sum(bool(p.country) for p in people),
        "cities": _table(people, lambda p: p.city, set(following), set(supporting)),
        "countries": _table(
            people, lambda p: p.country, set(following), set(supporting)
        ),
    }
