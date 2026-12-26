"""Select and quote PDF text using positions shared with reflow and search."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .model import SELECTABLE, Position


@dataclass
class PageSelection:
    starts: list[Position]
    ends: list[Position]
    index: int
    anchor: int | None = None

    @classmethod
    def at(cls, book, pos):
        starts, ends = [], []
        for i, block in enumerate(book.sections[pos.section].blocks):
            if block.kind in {"rule", "image"}:
                continue
            for word in SELECTABLE.finditer(block.text):
                if word.group() == "│":
                    continue
                starts.append(Position(pos.section, i, word.start()))
                ends.append(Position(pos.section, i, word.end()))
        if starts:
            return cls(starts, ends, max(0, bisect_right(starts, pos) - 1))
        return None

    def extend(self, pos):
        if self.anchor is None:
            self.anchor = self.index
        self.index = max(0, bisect_right(self.starts, pos) - 1)

    @property
    def span(self):
        other = self.index if self.anchor is None else self.anchor
        return self.starts[min(self.index, other)], self.ends[max(self.index, other)]

    def boxes(self, book):
        return book.page_boxes(self.starts[self.index], self.ends[self.index])

    def move(self, book, key):
        if key == " ":
            self.anchor = self.index if self.anchor is None else None
            return
        delta = -1 if key in {"left", "h", "up", "k"} else 1
        if key in {"up", "k", "down", "j"} and (boxes := self.boxes(book)):
            x, y, right, bottom = boxes[0]
            section = self.starts[self.index].section
            for lines in (1.1, 1.6, 2.5):
                target = book.page_point(
                    section,
                    (x + right) / 2,
                    max(0, min(1, (y + bottom) / 2 + lines * delta * (bottom - y))),
                )
                if target:
                    index = max(0, bisect_right(self.starts, target) - 1)
                    if index != self.index:
                        self.index = index
                        return
        self.index = max(0, min(len(self.starts) - 1, self.index + delta))

    def quote(self, book):
        start, end = self.span
        blocks = book.sections[start.section].blocks
        parts = [
            blocks[i].text[
                start.offset if i == start.block else 0 : end.offset if i == end.block else None
            ]
            for i in range(start.block, end.block + 1)
        ]
        return start, "\n".join(parts)
