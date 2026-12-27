"""Parser for the ``tag_list`` field."""

import re

# A quoted multi-word tag, or a run of non-space characters.
_TOKEN = re.compile(r'"([^"]*)"|(\S+)')
_MACHINE_TAG = re.compile(r"^[^\s:=]+:[^\s:=]+=.*$")


def parse_tag_list(raw: str | None) -> tuple[str, ...]:
    """Split a tag list into tags, keeping spelling and order.

    Machine tags (``ns:key=value``) are dropped, and so are repeats that differ
    only in case. ``Hard Techno`` and ``Hardtechno`` stay two different tags.
    """
    if not raw:
        return ()
    tags: dict[str, str] = {}
    for quoted, bare in _TOKEN.findall(raw):
        tag = " ".join((quoted or bare).replace('"', "").split())
        if tag and not _MACHINE_TAG.match(tag):
            tags.setdefault(tag.casefold(), tag)
    return tuple(tags.values())
