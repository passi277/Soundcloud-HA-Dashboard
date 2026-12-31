"""Find accounts that take tracks of others. Does not import Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
from typing import Any

from .api import FoundAccount
from .genres import find_genres
from .styles import find_styles

SUBMIT, DEMO, PROMO, PREMIERE = "submit", "demo", "promo", "premiere"

# "Demos & promos: mail" and the like. A demo alone is just a word.
_CONTACT = r"\b[^\n]{0,30}[:@→➜➡]"
_IN_TEXT = {
    SUBMIT: re.compile(
        r"submit|\bsubmissions?\b|\beinsend|\beinreich"
        r"|\bsend\s+(us\s+|me\s+)?(your\s+)?(tracks?|music|sounds?|mix(es)?)\b"
        r"|\bschickt?\b[^\n]{0,20}\b(tracks?|musik)\b",
        re.IGNORECASE,
    ),
    DEMO: re.compile(
        rf"\bdemos?{_CONTACT}|\bdemo[\s-]?drop\b"
        r"|\b(send|schickt?)\b[^\n]{0,20}\bdemos?\b",
        re.IGNORECASE,
    ),
    PROMO: re.compile(
        rf"\bpromos?{_CONTACT}|\bsend\b[^\n]{{0,20}}\bpromos?\b", re.IGNORECASE
    ),
    PREMIERE: re.compile(
        rf"\bpremieres?{_CONTACT}|\bpremiere\s+requests?\b", re.IGNORECASE
    ),
}
_IN_NAME = {
    PROMO: re.compile(r"\bpromo(tion)?s?\b", re.IGNORECASE),
    PREMIERE: re.compile(r"\bpremieres?\b", re.IGNORECASE),
}
_CLOSED = re.compile(
    r"\b(no|not|don['’]?t|keine?|nicht)\b[^.\n]{0,25}\b(demos?|promos?|submi\w+)\b"
    r"|\b(demos?|promos?|submissions?)\b[^.\n]{0,15}\b(closed|paused|geschlossen)\b",
    re.IGNORECASE,
)
_PAID = re.compile(
    r"\bpaid\b|\bpric(es?|ing)\b|\bfees?\b|\bpaypal\b|\bpreise?\b|\bkostenpflichtig"
    r"|\bpackages?\b|\d\s?([€$£]|eur\b|euros?\b|usd\b)|[€$£]\s?\d",
    re.IGNORECASE,
)
_NOT_PAID = re.compile(
    r"\b(no|not|never|without|keine?|ohne)\s+(\w+\s+)?(paid|fees?|preise?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Submission:
    """An account that probably takes tracks. Kept in memory only."""

    name: str
    url: str | None
    followers: int | None
    hints: tuple[str, ...]
    paid: bool
    # Unknown when there was nothing to read, then the profile names a genre.
    fit: float | None
    urn: str | None = None

    def as_row(self) -> dict[str, Any]:
        """Describe the account for the page."""
        return {
            "name": self.name,
            "url": self.url,
            "followers": self.followers,
            "hints": list(self.hints),
            "paid": self.paid,
            "fit": None if self.fit is None else round(self.fit * 100),
        }


def find_hints(name: str, text: str) -> tuple[str, ...]:
    """Return what an account seems to take, as far as its profile says so."""
    left = _CLOSED.sub(" ", text)
    if left != text and not any(p.search(left) for p in _IN_TEXT.values()):
        return ()
    return tuple(
        hint
        for hint, pattern in _IN_TEXT.items()
        if pattern.search(left) or (hint in _IN_NAME and _IN_NAME[hint].search(name))
    )


def asks_for_money(text: str) -> bool:
    """Return whether a profile mentions prices."""
    return bool(_PAID.search(_NOT_PAID.sub(" ", text)))


def names_genre(account: FoundAccount) -> bool:
    """Return whether a profile names one of the genres or a related style."""
    text = f"{account.username}\n{account.text}"
    return bool(find_genres(text) or find_styles(text).keys() & {"techno"})


def rank(accounts: Iterable[FoundAccount], limit: int) -> list[FoundAccount]:
    """Pick the accounts worth a closer look, those that name a genre first."""
    return sorted(
        accounts, key=lambda a: (not names_genre(a), -(a.followers or 0), a.urn)
    )[:limit]
