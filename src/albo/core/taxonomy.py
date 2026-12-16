"""Document taxonomy (Gantt task 7)."""
from __future__ import annotations

from enum import Enum


class DocType(str, Enum):
    DELIBERATION = "DELIBERATION"
    DETERMINATION = "DETERMINATION"
    ORDINANCE = "ORDINANCE"
    OTHER = "OTHER"
    UNCERTAIN = "UNCERTAIN"


# Keywords found in the type label declared by the notice board.
_DECLARED_KEYWORDS = (
    ("deliber", DocType.DELIBERATION),
    ("determin", DocType.DETERMINATION),
    ("ordinanz", DocType.ORDINANCE),
    # labels of documents outside the three core types
    ("avvis", DocType.OTHER),
    ("bando", DocType.OTHER),
    ("bandi", DocType.OTHER),
    ("decret", DocType.OTHER),
    ("graduator", DocType.OTHER),
)


def map_declared_type(label: str | None) -> DocType | None:
    """Map the free-text type declared by the board to the taxonomy (None if unknown)."""
    if not label:
        return None
    low = label.casefold()
    for keyword, doc_type in _DECLARED_KEYWORDS:
        if keyword in low:
            return doc_type
    return None
