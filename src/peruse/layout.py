"""Reflow at terminal cell boundaries, with permanent source coordinates."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

import regex
from wcwidth import wcswidth

from .model import Block, Book, Position

# Preserve string indices even for terminal commands embedded in documents.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")
_GRAPHEME = regex.compile(r"\X")
_BREAK = regex.compile(r"\p{Han}|\p{Hiragana}|\p{Katakana}|\p{Hangul}")
_CLOSE = set("，。、！？：；》」』）】…")


def clean(text: str) -> str:
    return _UNSAFE.sub(" ", text)


def cells(text: str) -> int:
    return len(text) if text.isascii() else max(0, wcswidth(text))


def clusters(text: str) -> Iterator[tuple[int, str]]:
    for match in _GRAPHEME.finditer(text):
        yield match.start(), match.group()


def cut(text: str, width: int, ellipsis: str = "") -> str:
    """Fit already sanitized text, leaving emoji and combining sequences whole."""
    if width < 1:
        return ""
    if cells(text) <= width:
        return text
    width -= cells(ellipsis)
    if text.isascii():
        return text[: max(0, width)] + ellipsis
    for i, char in clusters(text):
        width -= cells(char)
        if width < 0:
            return text[:i] + ellipsis
    return text


def _wrap(text: str, width: int, pre: bool) -> Iterator[tuple[int, int]]:
    """Yield start and end offsets in a single logical line."""
    if not text:
        yield 0, 0
        return
    first = 0
    if text.isascii():
        while first < len(text):
            if not pre:
                while first < len(text) and text[first] == " ":
                    first += 1
            if first == len(text):
                break
            end = first + width
            if end >= len(text):
                yield first, len(text)
                break
            if not pre and (last := text.rfind(" ", first + 1, end + 1)) > first:
                end = last
            yield first, end
            first = end
        return

    used = 0
    last = 0
    used_at_break = 0
    for i, char in clusters(text):
        if not pre and char.isspace() and char != "\xa0":
            if i == first:
                first += len(char)
                continue
            last, used_at_break = i + len(char), used + cells(char)
        elif not pre and _BREAK.match(char):
            last, used_at_break = i, used
        cw = cells(char)
        if used + cw > width and i > first:
            if last <= first or used - used_at_break + cw > width or pre:
                last, used_at_break = i, used
            if char in _CLOSE and last == i and i > first + 1 and _BREAK.match(text[i - 1]):
                last -= 1
                used_at_break -= cells(text[last])
            if used - used_at_break + cw > width:
                last, used_at_break = i, used
            yield first, last
            first, used = last, used - used_at_break
        used += cw
    if first < len(text):
        yield first, len(text)


@dataclass(frozen=True, slots=True)
class Row:
    pos: Position
    text: str
    prefix: str = ""

    @property
    def end(self) -> int:
        return self.pos.offset + len(self.text)


def wrap(block: Block, section: int, index: int, width: int) -> Iterator[Row]:
    kind = block.kind
    prefix = {"quote": "│  ", "pre": "  ", "verse": "  ", "image": "◇  "}.get(kind, "")
    if width < 10:
        prefix = ""
    if kind == "rule":
        yield Row(Position(section, index), "·   ·   ·")
        return
    if kind == "image" and not block.text.strip():
        yield Row(Position(section, index), "Illustration", prefix)
        return
    start = 0
    for logical in block.text.split("\n"):
        line = clean(logical)
        for a, b in _wrap(line, max(2, width - cells(prefix)), kind == "pre"):
            value = line[a:b] if kind == "pre" else line[a:b].rstrip(" \t")
            if value or not line or kind == "pre":
                yield Row(Position(section, index, start + a), value, prefix)
        start += len(logical) + 1


@dataclass(slots=True)
class Leaf:
    rows: list[Row | None]
    after: Position | None


class Layout:
    """An LRU of wrapped blocks. A cursor is a source location, never a screen y."""

    def __init__(self, book: Book, width: int, compact: bool = False):
        self.book, self.width, self.compact = book, width, compact
        self._cache: OrderedDict[tuple[int, int], list[Row]] = OrderedDict()

    def clamp(self, pos: Position) -> Position:
        s = min(max(0, pos.section), len(self.book.sections) - 1)
        blocks = self.book.sections[s].blocks
        b = min(max(0, pos.block), max(0, len(blocks) - 1))
        return Position(s, b, min(max(0, pos.offset), len(blocks[b].text) if blocks else 0))

    def block(self, pos: Position) -> Block:
        blocks = self.book.sections[pos.section].blocks
        return blocks[pos.block] if blocks else Block("")

    def _lines(self, pos: Position) -> list[Row]:
        key = pos.section, pos.block
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        rows = list(wrap(self.block(pos), *key, self.width)) or [Row(Position(*key), "")]
        self._cache[key] = rows
        if len(self._cache) > 256:
            self._cache.popitem(last=False)
        return rows

    def _adjacent(self, pos: Position, direction: int) -> Position | None:
        s, b = pos.section, pos.block + direction
        if b < 0:
            if s == 0:
                return None
            s -= 1
            b = max(0, len(self.book.sections[s].blocks) - 1)
        elif b >= len(self.book.sections[s].blocks):
            if s + 1 >= len(self.book.sections):
                return None
            s, b = s + 1, 0
        return Position(s, b)

    def _gap(self, before: Position, after: Position) -> int:
        if before.section != after.section:
            return 1 if self.compact or self.book.page else 2
        first, second = self.block(before).kind, self.block(after).kind
        if first == second and first in {"verse", "list", "pre"}:
            return 0
        if second.startswith("h"):
            return 1 if self.compact else 2
        return int(not self.compact or first.startswith("h"))

    def _walk(self, pos: Position, direction: int) -> Iterator[Row | None]:
        pos = self.clamp(pos)
        rows = self._lines(pos)
        i = max(0, bisect_right(rows, pos.offset, key=lambda r: r.pos.offset) - 1)
        while True:
            while 0 <= i < len(rows):
                yield rows[i]
                i += direction
            other = self._adjacent(pos, direction)
            if other is None:
                break
            gap = self._gap(pos, other) if direction > 0 else self._gap(other, pos)
            for _ in range(gap):
                yield None
            pos = other
            rows = self._lines(pos)
            i = 0 if direction == 1 else len(rows) - 1

    def move(self, pos: Position, count: int, *, blanks: bool = False) -> Position:
        last = pos
        remaining = abs(count)
        for row in self._walk(pos, 1 if count >= 0 else -1):
            if row is not None:
                last = row.pos
                if remaining <= 0:
                    break
            if row is not None or blanks:
                remaining -= 1
        return last

    def scan(self, pos: Position) -> bool:
        if not self.book.page:
            return False
        blocks = self.book.sections[pos.section].blocks
        return len(blocks) == 1 and blocks[0].kind == "image"

    def backfill(
        self, pos: Position, height: int, thumbnails: int = 0, *, include=False
    ) -> Position:
        """Fit preceding lines into a column, without spilling past its bottom.

        Blank paragraph spacing counts between lines, never below the last
        visible line. A full-page scan is always its own stop.
        """
        stream = self._walk(pos, -1)
        if not include:
            next(stream, None)
        result = None
        space = height
        for row in stream:
            if row is None:
                if result is not None:
                    space -= 1
                continue
            if self.scan(row.pos):
                return result or row.pos
            space -= 1
            if thumbnails and not row.pos.offset and self.block(row.pos).image:
                space -= thumbnails
            if space < 0:
                break
            result = row.pos
        return result or pos

    def end(self, height: int, thumbnails: int = 0) -> Position:
        final = self.clamp(Position(len(self.book.sections), 1 << 30, 1 << 30))
        return self.backfill(final, height, thumbnails, include=True)

    def _soft_break(self, rows, following):
        # Avoid leaving a heading at the bottom, even when its paragraph's
        # first line also needs to move. Always make at least one line of progress.
        i = len(rows) - 1
        while i > 0 and rows[i] is None:
            i -= 1
        last = rows[i]
        if i <= 0 or not last or last.pos.offset or self.block(last.pos).image:
            return None
        if self.block(last.pos).kind.startswith("h"):
            return i
        if (last.pos.section, last.pos.block) != (following.pos.section, following.pos.block):
            return None
        j = i - 1
        while j > 0 and rows[j] is None:
            j -= 1
        if j > 0 and rows[j] and self.block(rows[j].pos).kind.startswith("h"):
            return j
        return i

    def page(self, pos: Position, height: int, thumbnails: int = 0) -> Leaf:
        rows: list[Row | None] = []
        for row in self._walk(pos, 1):
            if len(rows) >= height:
                if row is None:
                    continue
                if height >= 6 and (tail := self._soft_break(rows, row)) is not None:
                    return Leaf(rows[:tail], rows[tail].pos)
                return Leaf(rows, row.pos)
            if row and rows and self.scan(row.pos):
                return Leaf(rows, row.pos)
            if thumbnails and row and row.pos.offset == 0 and self.block(row.pos).image:
                if len(rows) + thumbnails + 1 > height:
                    return Leaf(rows, row.pos)
                rows.extend([None] * thumbnails)
            rows.append(row)
        return Leaf(rows, None)


@lru_cache(maxsize=64)
def geometry(cols: int, rows: int, width: int, spread: bool) -> tuple[list[int], int, int, int]:
    """Column origins, measure, top margin, and rows per column."""
    margin = 0 if cols < 32 else 1 if cols < 72 else 3
    top = 0 if rows < 15 else 1 if rows < 32 else 2
    height = max(1, rows - top - (1 if rows < 14 else top + 1))
    if spread and cols >= 100:
        measure = min(width, (cols - 2 * margin - 6) // 2)
        left = (cols - 2 * measure - 6) // 2
        return [left, left + measure + 6], measure, top, height
    measure = max(2, min(width, cols - 2 * margin))
    return [(cols - measure) // 2], measure, top, height
