"""Coordinates shared by the reflowed text and the printed page."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby

import pymupdf as mupdf

from ..model import SELECTABLE, PageRect, Position
from .doc_common import clean

# One entry per Python character. Keep the line number through reflow so
# the two halves of a printed, hyphenated word get separate highlights.
Glyphs = list[tuple[int, PageRect] | None]


def line_glyphs(raw: dict, number: int) -> Glyphs:
    """Give a rawdict line the text of a dict line and keep its glyph bounds."""
    glyphs = []
    for run in raw["spans"]:
        run["text"] = "".join(char["c"] for char in run["chars"])
        for char in run["chars"]:
            for c in clean(char["c"]):
                glyphs.append(None if c.isspace() else (number, char["bbox"]))
    return glyphs


def normalized(box: mupdf.Rect, bounds: mupdf.Rect) -> PageRect:
    """Convert a clipped rectangle on the rotated page to fractions."""
    return (
        (box.x0 - bounds.x0) / bounds.width,
        (box.y0 - bounds.y0) / bounds.height,
        (box.x1 - bounds.x0) / bounds.width,
        (box.y1 - bounds.y0) / bounds.height,
    )


@dataclass(slots=True)
class PageText:
    text: list[str]
    glyphs: list[Glyphs]
    bounds: mupdf.Rect
    rotation: mupdf.Matrix

    def boxes(self, start: Position, end: Position) -> list[PageRect]:
        """Highlight only glyphs in the match, even for part of a printed word."""
        result = []
        for i in range(max(0, start.block), min(end.block + 1, len(self.glyphs))):
            lo = max(0, start.offset) if i == start.block else 0
            hi = max(0, end.offset) if i == end.block else None
            for line, group in groupby(self.glyphs[i][lo:hi], key=lambda g: g and g[0]):
                if line is None:
                    continue
                left, top, right, bottom = zip(*(g[1] for g in group))
                box = mupdf.Rect(min(left), min(top), max(right), max(bottom))
                clipped = (box * self.rotation) & self.bounds
                if not clipped.is_empty:
                    result.append(normalized(clipped, self.bounds))
        return result

    def point(self, index: int, x: float, y: float) -> Position | None:
        # Compare distances in page units. Normalized coordinates would
        # favour the wrong word near a line break on a tall or wide page.
        point = mupdf.Point(
            self.bounds.x0 + x * self.bounds.width, self.bounds.y0 + y * self.bounds.height
        )
        px, py = point * ~self.rotation
        best = float("inf")
        nearest = None
        for i, glyphs in enumerate(self.glyphs):
            for j, glyph in enumerate(glyphs):
                if glyph is None:
                    continue
                left, top, right, bottom = glyph[1]
                dx, dy = max(0, left - px, px - right), max(0, top - py, py - bottom)
                distance = dx * dx + dy * dy
                if distance < best:
                    best = distance
                    nearest = i, j
        if nearest is None:
            return None
        block, offset = nearest
        for word in SELECTABLE.finditer(self.text[block]):
            if word.end() > offset:
                return Position(index, block, word.start())
        return None
