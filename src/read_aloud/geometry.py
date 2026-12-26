"""Small geometric and text types shared by every part of the program.

Coordinates are PDF points with the origin at the top-left of the displayed page.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import NamedTuple


class Rect(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def touches(self, other: Rect, tol: float = 0.0) -> bool:
        return (
            self.x0 <= other.x1 + tol
            and other.x0 <= self.x1 + tol
            and self.y0 <= other.y1 + tol
            and other.y0 <= self.y1 + tol
        )


def union(rects: Iterable[Rect]) -> Rect:
    rects = list(rects)
    return Rect(
        min(r.x0 for r in rects),
        min(r.y0 for r in rects),
        max(r.x1 for r in rects),
        max(r.y1 for r in rects),
    )


def x_overlap(a: Rect, b: Rect) -> float:
    return min(a.x1, b.x1) - max(a.x0, b.x0)


@dataclass(eq=False)
class Word:
    """A word on the page. A word hyphenated over a line break has two rects."""

    text: str
    rects: list[Rect]
    baseline: float
    mono: bool = False
    page: int = 0

    @property
    def rect(self) -> Rect:
        return self.rects[0]

    @property
    def height(self) -> float:
        return self.rects[0].height


@dataclass(frozen=True)
class Shape:
    """A drawn rectangle, rule or picture that may frame some text."""

    rect: Rect
    is_line: bool = False


def is_cjk(ch: str) -> bool:
    """Scripts written without spaces, where every character is highlighted alone."""
    return "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"


# What a paragraph is. Everything but TEXT and CAPTION can be left unread.
TEXT = "text"
CAPTION = "caption"
NOTE = "note"  # prose in a frame or tinted panel, such as "Did you know?"
FIGURE = "figure"
TABLE = "table"
CODE = "code"
CONTENTS = "contents"
REFERENCES = "references"
PAGE_NUMBER = "page number"


@dataclass(eq=False)
class Region:
    """A part of the page that interrupts the running text."""

    rect: Rect
    kind: str
    words: list[Word] = field(default_factory=list)


@dataclass(eq=False)
class Paragraph:
    words: list[Word]
    kind: str = TEXT


@dataclass
class PageText:
    """Everything the reader needs to know about one page, in reading order."""

    paragraphs: list[Paragraph] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
