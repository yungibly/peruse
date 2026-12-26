"""Reflow at terminal cell boundaries, with permanent source coordinates."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby, islice

import regex
from wcwidth import wcswidth

from .model import Block, Book, Position

# Preserve string indices even for terminal commands embedded in documents.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")
_GRAPHEME = regex.compile(r"\X")
_BREAK = regex.compile(r"\p{Han}|\p{Hiragana}|\p{Katakana}|\p{Hangul}")
_OPEN = set("《「『（【〈〔〖")
_CLOSE = set("，。、！？：；》」』）】〉〕〗…")
# Short paragraphs and stanzas stay together in focus mode. A long prose
# paragraph gets smaller stops, without pausing at "Mr. Bennet" or initials.
_SENTENCE_BREAK = regex.compile(
    r"""(?:[!?]|(?<!\b(?:Mr|Mrs|Ms|Dr|St|Prof|[A-Z]))\.)[)"'’”»]*\s+|[。！？][」』】]*\s*|\n+"""
)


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
        elif (
            not pre
            and (char in _OPEN or _BREAK.match(char))
            and (not i or text[i - 1] not in _OPEN)
        ):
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


def _prose(text: str, width: int) -> Iterator[tuple[int, int]]:
    """Carry one word over when the last line would be a very short word."""
    rows = _wrap(text, width, False)
    previous = next(rows, None)
    if previous is None:
        return
    for start, end in rows:
        a, b = previous
        if (
            end == len(text)
            and width >= 24
            and end - start <= width // 4
            and " " not in text[start:]
        ):
            word = text.rfind(" ", a, a + len(text[a:b].rstrip(" "))) + 1
            if word > a and cells(text[word:]) <= width // 2:
                b, start = word - 1, word
        yield a, b
        previous = start, end
    yield previous


def wrap(
    block: Block, section: int, index: int, width: int, *, verse_margin: int = 0
) -> Iterator[Row]:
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
    text = block.text
    start = 0
    if kind.startswith("h") or kind in {"caption", "verse"}:
        # Many EPUBs use decorative <br> tags at the edges of headings.
        # Layout supplies the margin. Keep offsets in the original text.
        start = len(text) - len(text.lstrip("\n"))
        text = text[start:].rstrip("\n")
    measure = max(2, width - cells(prefix))
    # Prefer intact verse lines. Borrow a little of the side margins only
    # if the whole line fits, otherwise use the ordinary hanging indent.
    limit = measure + verse_margin if kind == "verse" else measure
    for logical in text.split("\n"):
        line = clean(logical)
        if kind == "verse" and width >= 12 and cells(line) > limit:
            # A continuation is not a new line of the poem.
            first = next(_prose(line, measure), None)
            if first:
                a, b = first
                yield Row(Position(section, index, start + a), line[a:b].rstrip(" "), prefix)
                for a, end in _prose(line[b:], measure - 3):
                    value = line[b + a : b + end].rstrip(" ")
                    yield Row(Position(section, index, start + b + a), value, prefix + "   ")
            start += len(logical) + 1
            continue
        lines = (
            _prose(line, measure) if kind in {"p", "quote"} else _wrap(line, limit, kind == "pre")
        )
        for a, b in lines:
            value = line[a:b] if kind == "pre" else line[a:b].rstrip(" \t")
            if value or not line or kind == "pre":
                yield Row(Position(section, index, start + a), value, prefix)
        start += len(logical) + 1


@dataclass(slots=True)
class Leaf:
    rows: list[Row | None]
    after: Position | None


@dataclass(slots=True)
class _Wrapped:
    """Keep the iterator for a long paragraph so a first page or resize need
    only reflow as far as the visible text. Earlier rows stay seekable.
    """

    rows: list[Row]
    pending: Iterator[Row] | None

    def through(self, offset: int):
        # Keep one line of lookahead so even the last cached row is safe
        # to use in a binary search and for testing a possible page break.
        while self.pending is not None and (not self.rows or self.rows[-1].pos.offset <= offset):
            before = len(self.rows)
            self.rows.extend(islice(self.pending, 128))
            if len(self.rows) - before < 128:
                self.pending = None


class Layout:
    """An LRU of wrapped blocks. A cursor is a source location, never a screen y."""

    def __init__(self, book: Book, width: int, compact: bool = False, *, verse_margin: int = 0):
        self.book, self.width, self.compact = book, width, compact
        self.verse_margin = verse_margin
        self._cache: OrderedDict[tuple[int, int], _Wrapped] = OrderedDict()

    def clamp(self, pos: Position) -> Position:
        s = min(max(0, pos.section), len(self.book.sections) - 1)
        blocks = self.book.sections[s].blocks
        b = min(max(0, pos.block), max(0, len(blocks) - 1))
        if blocks and blocks[b].kind == "placeholder":
            # When a caption moves to the back of a book, saved places in
            # the surrounding text must keep their original block numbers.
            here = Position(s, b)
            following = self._adjacent(here, 1)
            if not following or (self.book.backmatter and here < self.book.backmatter <= following):
                return self._adjacent(here, -1) or here
            return following
        return Position(s, b, min(max(0, pos.offset), len(blocks[b].text) if blocks else 0))

    def block(self, pos: Position) -> Block:
        blocks = self.book.sections[pos.section].blocks
        return blocks[pos.block] if blocks else Block("")

    def _lines(self, pos: Position, *, end=False) -> _Wrapped:
        key = pos.section, pos.block
        if key in self._cache:
            self._cache.move_to_end(key)
        else:
            rows = wrap(self.block(pos), *key, self.width, verse_margin=self.verse_margin)
            self._cache[key] = _Wrapped([], rows)
            if len(self._cache) > 256:
                self._cache.popitem(last=False)
        lines = self._cache[key]
        lines.through(len(self.block(pos).text) if end else pos.offset)
        if not lines.rows:
            lines.rows.append(Row(Position(*key), ""))
        return lines

    def _adjacent(self, pos: Position, direction: int) -> Position | None:
        s, b = pos.section, pos.block
        while True:
            b += direction
            if b < 0:
                if s == 0:
                    return None
                s -= 1
                b = max(0, len(self.book.sections[s].blocks) - 1)
            elif b >= len(self.book.sections[s].blocks):
                if s + 1 >= len(self.book.sections):
                    return None
                s, b = s + 1, 0
            blocks = self.book.sections[s].blocks
            if not blocks or blocks[b].kind != "placeholder":
                return Position(s, b)

    def _gap(self, before: Position, after: Position) -> int:
        if before.section != after.section:
            return 1 if self.compact or self.book.page else 2
        first, second = self.block(before).kind, self.block(after).kind
        if first == "image" and second == "caption":
            return 0
        # A removed plate can interrupt a single sentence. Keep the source
        # blocks for highlights, without inserting a paragraph break between them.
        if (
            first == second == "p"
            and after.block > before.block + 1
            and self.block(before).text[-1:].isalnum()
            and self.block(after).text[:1].islower()
        ):
            return 0
        if first == second == "verse":
            return int("\n" in self.block(before).text)
        if first == second and first in {"list", "pre", "caption"}:
            return 0
        if second.startswith("h"):
            return 1 if self.compact or first.startswith("h") else 2
        return int(not self.compact or first.startswith("h"))

    def _walk(self, pos: Position, direction: int) -> Iterator[Row | None]:
        pos = self.clamp(pos)
        lines = self._lines(pos)
        rows = lines.rows
        i = max(0, bisect_right(rows, pos.offset, key=lambda r: r.pos.offset) - 1)
        while True:
            while 0 <= i < len(rows):
                yield rows[i]
                i += direction
                if i == len(rows) and lines.pending is not None:
                    lines.through(rows[-1].pos.offset)
            other = self._adjacent(pos, direction)
            if other is None:
                break
            gap = self._gap(pos, other) if direction > 0 else self._gap(other, pos)
            for _ in range(gap):
                yield None
            pos = other
            lines = self._lines(pos, end=direction < 0)
            rows = lines.rows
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

    def passages(self, rows: list[Row]) -> list[tuple[Position, Position]]:
        """Return visible reading units as half-open source ranges."""
        text = [
            row
            for row in rows
            if self.block(row.pos).kind in {"p", "quote", "verse", "list", "pre"}
        ]
        result = []
        for key, group in groupby(text or rows, lambda r: (r.pos.section, r.pos.block)):
            lines = list(group)
            start, end = lines[0].pos, lines[-1].end
            block = self.block(start)
            if block.kind in {"p", "quote"} and len(lines) > 6:
                for match in _SENTENCE_BREAK.finditer(block.text, start.offset, end):
                    boundary = Position(*key, match.end())
                    result.append((start, boundary))
                    start = boundary
            if start.offset < end:
                result.append((start, Position(*key, end)))
        return result

    def scan(self, pos: Position) -> bool:
        if not self.book.page:
            return False
        blocks = self.book.sections[pos.section].blocks
        return len(blocks) == 1 and blocks[0].kind == "image"

    def backfill(
        self, pos: Position, height: int, thumbnails: int = 0, *, include=False, opening_margin=0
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
        boundary = self.book.backmatter
        if not boundary or pos <= boundary:
            boundary = self.book.illustrations
        for row in stream:
            if row is None:
                if result is not None:
                    space -= 1
                continue
            if self.scan(row.pos):
                return result or row.pos
            if result and boundary and row.pos < boundary <= result:
                break
            space -= 1
            if thumbnails and not row.pos.offset and self.block(row.pos).image:
                space -= thumbnails
            if space < -opening_margin:
                break
            if space < 0:
                # The title page can occupy its lower margin. Preserve
                # that same page break on the first Back after a restart.
                if self.book.start and row.pos == self.move(self.book.start, 0):
                    return self.book.start
                continue
            result = row.pos
        # On a backwards turn through the plates, a caption can fit where
        # its picture cannot. Start at the next whole figure if one fits.
        if (
            result
            and self.book.illustrations
            and result >= self.book.illustrations
            and self.block(result).kind == "caption"
        ):
            following = self._adjacent(result, 1)
            if following and following < pos and self.block(following).image:
                return following
        return result or pos

    def end(
        self,
        height: int,
        thumbnails: int = 0,
        *,
        include_backmatter=False,
        include_illustrations=False,
    ) -> Position:
        boundary = self.book.backmatter
        if self.book.illustrations and not include_illustrations:
            boundary = self.book.illustrations
        if boundary and not include_backmatter:
            start = self.backfill(boundary, height, thumbnails)
        else:
            final = self.clamp(Position(len(self.book.sections), 1 << 30, 1 << 30))
            start = self.backfill(final, height, thumbnails, include=True)
        return max(start, self.book.start or Position())

    def _soft_break(self, rows: list[Row | None], following: Row) -> int | None:
        """Keep a heading with its text and avoid single lines over a page turn."""

        def first(index: int) -> int:
            pos = rows[index].pos
            while index > 0 and (prev := rows[index - 1]) is not None:
                if (prev.pos.section, prev.pos.block) != (pos.section, pos.block):
                    break
                index -= 1
            return index

        i = len(rows) - 1
        while i > 0 and rows[i] is None:
            i -= 1
        last = rows[i]
        if self.block(following.pos).kind == "caption":
            # The thumbnail reserves blank rows above its label. Move the
            # whole figure if possible, but always let a tall figure advance.
            j = i
            while j >= 0 and rows[j] and self.block(rows[j].pos).kind == "caption":
                j -= 1
            if j >= 0 and rows[j] and self.block(rows[j].pos).kind == "image":
                j = first(j)
                return j if any(rows[:j]) else None
        if i <= 0 or not last or self.block(last.pos).image:
            return None
        kind = self.block(last.pos).kind
        cut = first(i)
        if not cut:
            return None
        if not kind.startswith("h"):
            if (last.pos.section, last.pos.block) != (following.pos.section, following.pos.block):
                if kind != "caption" or self.block(following.pos).kind != "caption":
                    return None
            elif i > cut:
                lines = self._lines(following.pos)
                short_stanza = (
                    kind == "verse" and lines.pending is None and len(lines.rows) <= len(rows) // 2
                )
                if not short_stanza:
                    if following.pos != lines.rows[-1].pos or kind not in {"p", "quote", "verse"}:
                        return None
                    if i - cut >= 2:
                        return i  # Leave at least two lines on each page.
        # If the next page starts with this paragraph, move its heading too.
        while cut > 0:
            j = cut - 1
            while j >= 0 and rows[j] is None:
                j -= 1
            if j < 0 or not self.block(rows[j].pos).kind.startswith("h"):
                break
            cut = first(j)
        return cut or None

    def page(
        self, pos: Position, height: int, thumbnails: int = 0, *, stop: Position | None = None
    ) -> Leaf:
        rows: list[Row | None] = []
        # A jump can land in the middle of a wrapped line. The preceding
        # page ends before that line but must return to the exact jump target.
        boundary = self.move(stop, 0) if stop is not None else None
        end = self.book.backmatter
        if self.book.illustrations and pos < self.book.illustrations:
            end = self.book.illustrations
        for row in self._walk(pos, 1):
            if row and boundary is not None and row.pos >= boundary:
                return Leaf(rows, stop)
            if row and end and pos < end <= row.pos:
                return Leaf(rows, None)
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
