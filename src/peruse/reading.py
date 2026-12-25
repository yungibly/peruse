"""A reading session. All navigation runs in source coordinates, including history."""

from __future__ import annotations

import itertools
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from time import monotonic

import regex

from .layout import Layout, Row, cells, clean, geometry
from .library import Annotation, Item, Progress
from .model import Block, Book, Entry, Position
from .panels import hints
from .pictures import Picture, Viewer
from .screen import Screen


@dataclass(frozen=True, slots=True)
class Link:
    label: str
    href: str
    image: bool = False


@dataclass
class Preferences:
    width: int = 68
    theme: str = "Terminal"
    spread: bool = False
    compact: bool = False
    illustrations: bool = True
    justify: bool = False
    footer: bool = True
    mouse: bool = True
    minutes: bool = False
    pace: int = 220

    @classmethod
    def load(cls, library):
        defaults = cls()
        for key, value in vars(defaults).items():
            saved = library.setting(key, value)
            if type(saved) is type(value):
                setattr(defaults, key, saved)
        defaults.width = min(120, max(30, defaults.width))
        defaults.pace = min(900, max(60, defaults.pace))
        return defaults


class Reading:
    def __init__(self, book: Book, item: Item, prefs: Preferences, marks: list[Annotation]):
        self.book, self.item, self.prefs = book, item, prefs
        self.progress = Progress(book)
        self.layout = Layout(book, prefs.width, prefs.compact)
        self.pos = self.layout.clamp(item.pos)
        self.height = 1
        self.columns = 1
        self.thumbnail_height = 0
        self.after: Position | None = self.pos
        self.visited: list[tuple[Position, Position]] = []
        self.back: list[Position] = []
        self.forward: list[Position] = []
        self.picture: Picture | None = None
        self.explicit_page = False
        self.viewer = Viewer(book)
        self.rows: list[Row] = []
        self.links: list[Link] = []
        self.query = ""
        self.results = []
        self.result = -1
        self.match: tuple[Position, int] | None = None
        self.select: int | None = None
        self.anchor: int | None = None
        self.word: int | None = None
        self.first_word: int | None = None
        self.fixed_selection = None
        self.toc = sorted(book.toc, key=lambda e: e.pos)
        if not self.toc:
            self.toc = [
                Entry(section.title or f"Section {i + 1}", Position(i))
                for i, section in enumerate(book.sections)
            ]
        self.entries = [e.pos for e in self.toc]
        self.set_marks(marks)
        self.dirty = False
        self.active = monotonic()
        self.elapsed = 0.0
        self.automatic = False
        self.next_step = 0.0
        self._auto_page()

    def set_marks(self, marks: list[Annotation]):
        self.marks = marks
        self.marked = defaultdict(list)
        for mark in marks:
            pos = self.layout.clamp(mark.pos)
            # Quote() separates adjacent source blocks by a newline. Preserve
            # that range when a later resize divides the quote differently.
            if mark.kind == "bookmark" or "\n" not in mark.text:
                self.marked[(pos.section, pos.block)].append(
                    (mark, pos.offset, len(mark.text), True)
                )
                continue
            for i, part in enumerate(mark.text.split("\n")):
                self.marked[(pos.section, pos.block)].append((mark, pos.offset, len(part), i == 0))
                pos = self.layout._adjacent(pos, 1)
                if pos is None:
                    break

    def tick(self, active: bool):
        now = monotonic()
        if active:
            self.elapsed += min(1.0, now - self.active)
        self.active = now

    def chapter_at(self, pos: Position) -> int:
        return max(0, bisect_right(self.entries, pos) - 1)

    @property
    def chapter(self) -> str:
        title = self.toc[self.chapter_at(self.pos)].title or self.book.meta.title
        if self.book.page and regex.fullmatch(r"Page \d+", title):
            return self.book.sections[self.pos.section].title
        return title

    def _auto_page(self):
        if self.book.page and not self.picture:
            blocks = self.book.sections[self.pos.section].blocks
            if blocks and all(b.kind == "image" for b in blocks):
                self.picture = Picture(self.pos.section)

    def move_to(self, pos: Position, jump=False, *, text=False):
        pos = self.layout.clamp(pos)
        if jump and pos != self.pos:
            self.back = (self.back + [self.pos])[-100:]
            self.forward.clear()
        if jump:
            self.visited.clear()
        self.pos = pos
        self.select = self.anchor = self.match = None
        if self.explicit_page and not text:
            self.picture = Picture(pos.section)
        else:
            self.picture = None
            self.explicit_page = False
            self._auto_page()
        self.dirty = True

    def jump_history(self, undo: bool) -> bool:
        src, dst = (self.back, self.forward) if undo else (self.forward, self.back)
        if not src:
            return False
        dst.append(self.pos)
        self.visited.clear()
        self.move_to(src.pop())
        return True

    def turn(self, direction: int) -> bool:
        if self.picture and not self.picture.key:
            index = self.pos.section + direction
            if not 0 <= index < len(self.book.sections):
                return False
            self.move_to(Position(index))
        elif direction == 1:
            if self.after is None or self.after == self.pos:
                return False
            self.visited = (self.visited + [(self.pos, self.after)])[-80:]
            self.move_to(self.after)
        elif self.visited and self.visited[-1][1] == self.pos:
            self.move_to(self.visited.pop()[0])
        else:
            pos = self.layout.backfill(self.pos, self.height * self.columns, self.thumbnail_height)
            if pos == self.pos:
                return False
            self.move_to(pos)
        return True

    def line(self, count: int):
        self.visited.clear()
        self.move_to(self.layout.move(self.pos, count))

    def end(self):
        end = (
            Position(len(self.book.sections) - 1)
            if self.picture
            else self.layout.end(self.height * self.columns, self.thumbnail_height)
        )
        if self.columns == 2 and not self.picture:
            # Moving an orphan at the inner column boundary can consume one
            # more row, so verify the last line is actually in this spread.
            for _ in range(self.height):
                second = self.layout.page(end, self.height, self.thumbnail_height).after
                if (
                    second is None
                    or self.layout.page(second, self.height, self.thumbnail_height).after is None
                ):
                    break
                end = self.layout.move(end, 1)
        self.move_to(end, True)

    def match_line(self) -> int:
        if self.match:
            hit = self.match[0]
            for i, row in enumerate(self.rows):
                if row.pos <= hit < Position(row.pos.section, row.pos.block, row.end):
                    return i
        return 0

    def start_selection(self):
        self.automatic = False
        self.select = self.match_line()
        self.fixed_selection = None
        self.match = None
        self.first_word = self.word = self.anchor = None

    def words(self, i: int):
        # Select one ideograph, word or other visible grapheme at a time.
        return [
            m.span()
            for m in regex.finditer(
                r"\p{Han}|[\p{L}\p{M}\p{N}]+(?:['’][-\p{L}\p{M}\p{N}]+)*|(?=\S)\X",
                self.rows[i].text,
            )
        ] or [(0, len(self.rows[i].text))]

    def next_word(self, delta: int):
        if self.select is None or not self.rows:
            return
        words = self.words(self.select)
        if self.word is None:
            self.word = 0 if delta > 0 else len(words) - 1
        elif self.word + delta < 0 and self.select:
            self.select -= 1
            self.word = len(self.words(self.select)) - 1
        elif self.word + delta >= len(words) and self.select + 1 < len(self.rows):
            self.select += 1
            self.word = 0
        else:
            self.word = max(0, min(len(words) - 1, self.word + delta))

    def selection(self) -> tuple[tuple[int, int], tuple[int, int]]:
        if self.fixed_selection and self.select is not None:
            return self.fixed_selection
        i = self.select if self.select is not None else self.match_line()
        j = self.anchor if self.anchor is not None else i

        def span(index, word):
            if word is None:
                return (0, len(self.rows[index].text))
            words = self.words(index)
            return words[min(len(words) - 1, word)]

        a, b = span(i, self.word if self.select is not None else None)
        c, d = span(j, self.first_word) if self.anchor is not None else (a, b)
        return min((i, a), (j, c)), max((i, b), (j, d))

    def quote(self) -> tuple[Position, str]:
        if not self.rows:
            return self.pos, self.chapter
        (first, begin), (last, end) = self.selection()
        origin = self.rows[first].pos
        start = Position(origin.section, origin.block, origin.offset + begin)
        parts: list[str] = []
        prev_end = 0
        previous = None
        for i in range(first, last + 1):
            row = self.rows[i]
            text = row.text[begin if i == first else 0 : end if i == last else None]
            key = row.pos.section, row.pos.block
            if key == previous:
                block = self.layout.block(row.pos)
                parts[-1] += clean(block.text[prev_end : row.pos.offset]) + text
            else:
                parts.append(text)
            previous, prev_end = key, row.end
        return start, "\n".join(parts).strip()

    def estimate(self) -> str:
        if self.book.page:
            count = len(self.book.sections) - self.pos.section
            return f"{count} {'page' if count == 1 else 'pages'} left"
        if not hasattr(self, "_words"):
            self._words = sum(len(b.text.split()) for s in self.book.sections for b in s.blocks)
        minutes = max(
            1, round(self._words * (1 - self.progress.fraction(self.pos)) / self.prefs.pace)
        )
        if minutes < 60:
            return f"{minutes} min left"
        return f"{minutes // 60}h {minutes % 60:02d}m left"

    def _source_selection(self):
        def source(row_index, column):
            row = self.rows[row_index]
            return Position(row.pos.section, row.pos.block, row.pos.offset + column)

        return tuple(source(*point) for point in self.selection())

    def _restore_selection(self, positions):
        def screen_point(pos, end):
            for i, row in enumerate(self.rows):
                if (pos.section, pos.block) != (row.pos.section, row.pos.block):
                    continue
                if (
                    row.pos.offset < pos.offset <= row.end
                    if end
                    else row.pos.offset <= pos.offset < row.end
                ):
                    return i, pos.offset - row.pos.offset
            return None

        start = screen_point(positions[0], False)
        end = screen_point(positions[1], True)
        if start is None or end is None:
            return False
        self.fixed_selection = (start, end)
        backwards = self.anchor is not None and self.select < self.anchor
        focus, anchor = (start, end) if backwards else (end, start)
        self.select = focus[0]
        if self.anchor is not None:
            self.anchor = anchor[0]
        if self.word is not None:

            def word_at(point):
                words = self.words(point[0])
                return next(
                    (
                        i
                        for i, (a, b) in enumerate(words)
                        if (a < point[1] <= b if point == end else a <= point[1] < b)
                    ),
                    0,
                )

            self.word = word_at(focus)
            if self.first_word is not None:
                self.first_word = word_at(anchor)
        return True

    def draw(self, out: Screen, *, restore=None):
        xs, width, top, height = geometry(out.w, out.h, self.prefs.width, self.prefs.spread)
        resized = (self.layout.width, self.height, self.columns) != (width, height, len(xs))
        if restore is None and resized and self.select is not None and self.rows:
            restore = self._source_selection()
        self.links, self.rows = [], []
        if self.picture:
            self.viewer.draw(out, self.picture)
            size = f"{self.picture.zoom:.1f}×"
            label = (
                "Illustration"
                if self.picture.key
                else f"{self.pos.section + 1} / {len(self.book.sections)}"
            )
            if self.prefs.footer:
                out.put(out.h - 1, 1, label + "   " + size, "muted", out.w - 2)
                if out.w > 54:
                    out.put(out.h - 1, out.w - 33, "+ − zoom   arrows pan   Esc back", "muted")
            return
        if (width, self.prefs.compact) != (self.layout.width, self.layout.compact):
            self.layout = Layout(self.book, width, self.prefs.compact)
            self.visited.clear()
        if (self.height, self.columns) != (height, len(xs)):
            self.visited.clear()
        self.height, self.columns = height, len(xs)
        self.after = self.pos
        self.thumbnail_height = (
            min(10, height // 3)
            if self.prefs.illustrations and height >= 12 and self.book.image
            else 0
        )
        visible = []
        for x in xs:
            if self.after is None:
                break
            if x != xs[0] and self.layout.scan(self.after):
                break
            leaf = self.layout.page(self.after, height, self.thumbnail_height)
            self.after = leaf.after
            for i, row in enumerate(leaf.rows):
                if row is not None and row.text:
                    visible.append((row, top + i, x))
                    self.rows.append(row)
        if self.match:
            hit, _ = self.match
            if self.pos != hit and not any(
                row.pos <= hit < Position(row.pos.section, row.pos.block, row.end)
                for row in self.rows
            ):
                # A small resize can move the hit below the surrounding context.
                # No rows have been drawn yet. Retry once at its source offset.
                self.pos = hit
                self.dirty = True
                self.draw(out)
                return
        cleared = False
        if restore and not self._restore_selection(restore):
            if self.pos != restore[0]:
                self.pos = restore[0]
                self.dirty = True
                self.draw(out, restore=restore)
                return
            # The selection itself no longer fits. Don't silently annotate
            # unrelated lines just because the terminal was made smaller.
            self.select = self.anchor = self.fixed_selection = None
            cleared = True
        if self.select is not None:
            self.select = min(self.select, max(0, len(visible) - 1))
            if self.anchor is not None:
                self.anchor = min(self.anchor, max(0, len(visible) - 1))
        if self.select is not None and visible:
            (first, begin), (last, end) = self.selection()
        for i, (row, y, x) in enumerate(visible):
            selected = None
            if self.select is not None and first <= i <= last:
                selected = (
                    row.pos.offset + (begin if first == i else 0),
                    row.pos.offset + end if last == i else row.end,
                )
            block = self.layout.block(row.pos)
            if block.kind == "rule":
                x += max(0, (width - cells(row.text)) // 2)
            self._row(out, row, block, y, x, width, selected)
        if self.select is not None:
            hints(
                out,
                1,
                out.w - 2,
                [
                    ("Enter", "highlight"),
                    ("a", "note"),
                    ("Space", "extend"),
                    ("← →", "word"),
                    ("d", "define"),
                    ("y", "copy"),
                    ("Esc", "back"),
                ],
            )
        elif cleared:
            out.centered(out.h - 1, "Selection no longer fits", "muted")
        elif self.prefs.footer:
            self._footer(out, xs[0], xs[-1] + width)

    def _footer(self, out, left, right):
        percent = round(self.progress.fraction(self.pos) * 100)
        status = "End" if self.after is None else f"{percent}%"
        if self.book.page:
            status = f"{self.pos.section + 1} / {len(self.book.sections)}"
        if self.prefs.minutes and right - left >= 46:
            status = self.estimate() + "   " + status
        if self.automatic:
            status = "▶   " + status
        if self.item.status == "finished":
            status = "✓   " + status
        start = max(left, right - cells(status))
        out.put(
            out.h - 1, left, self.chapter, "muted", start - left - 2, ("key", "t"), shorten=True
        )
        out.put(out.h - 1, start, status, "muted", right - start, ("key", "g"))

    def _row(
        self,
        out: Screen,
        row: Row,
        block: Block,
        y: int,
        x: int,
        width: int,
        selected: tuple[int, int] | None,
    ):
        pos = row.pos
        base = {"quote": "italic", "pre": "accent", "rule": "muted", "image": "accent"}.get(
            block.kind, ""
        )
        if block.kind.startswith("h"):
            base = "bold" if block.kind in {"h1", "h2"} else "bold accent"
        marks = self.marked.get((pos.section, pos.block), ())
        ranges = [(*selected, "selected", None)] if selected else []
        for mark, start, length, first in marks:
            if first and pos.offset <= start < max(row.end, pos.offset + 1) and x >= 2:
                out.put(
                    y, x - 2, "◆" if mark.kind == "bookmark" else "•", "accent", action=("key", "B")
                )
            if mark.kind != "bookmark":
                ranges.append((start, start + length, "mark", None))
        if self.match and self.select is None:
            p, length = self.match
            if (pos.section, pos.block) == (p.section, p.block):
                ranges.append((p.offset, p.offset + length, "hit", None))
        for span in block.spans:
            if span.end <= pos.offset or span.start >= row.end:
                continue
            link = None
            if span.href:
                link = Link(block.text[span.start : span.end] or "Link", span.href)
                if link not in self.links:
                    self.links.append(link)
            ranges.append((span.start, span.end, span.style, link))
        if block.kind == "image" and block.image:
            link = Link(block.text or "Illustration", block.image, True)
            if link not in self.links:
                self.links.append(link)
            ranges.append((pos.offset, row.end, "link", link))
            if self.thumbnail_height and not pos.offset:
                self.viewer.thumbnail(
                    out, block.image, x, y, width, self.thumbnail_height, ("link", link)
                )
                padding = max(0, (width - cells(row.text) - cells(row.prefix)) // 2)
                x += padding
                width -= padding
        end = x + width
        x = out.put(y, x, row.prefix, "muted")
        boundaries = {pos.offset, row.end}
        for a, b, _, _ in ranges:
            if pos.offset < a < row.end:
                boundaries.add(a)
            if pos.offset < b < row.end:
                boundaries.add(b)
        # Only expand ordinary prose. Never stretch the last line of a
        # paragraph or make a gap more than twice its original width.
        gaps = set()
        if (
            self.prefs.justify
            and block.kind == "p"
            and row.end < len(block.text)
            and block.text[row.end] != "\n"
        ):
            deficit = end - x - cells(row.text)
            spaces = [i + pos.offset for i, c in enumerate(row.text) if c == " "]
            n = len(spaces)
            if 0 < deficit <= n:
                gaps = {spaces[int(n * (i + 0.5) / deficit)] + 1 for i in range(deficit)}
        bounds = sorted(boundaries)
        for a, b in itertools.pairwise(bounds):
            style, action = base, None
            for lo, hi, attr, link in ranges:
                if lo <= a < hi:
                    style += " " + ("accent" if attr == "code" else attr)
                    if link:
                        action = ("link", link)
            text = row.text[a - pos.offset : b - pos.offset]
            if gaps:
                text = "".join(c + (" " if i + 1 in gaps else "") for i, c in enumerate(text, a))
            x = out.put(y, x, text, style, end - x, action)
