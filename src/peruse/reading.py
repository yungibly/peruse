"""A reading session. All navigation runs in source coordinates, including history."""

from __future__ import annotations

import itertools
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from time import monotonic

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
            self.marked[(mark.pos.section, mark.pos.block)].append(mark)

    def tick(self, active: bool):
        now = monotonic()
        if active:
            self.elapsed += min(1.0, now - self.active)
        self.active = now

    def chapter_at(self, pos: Position) -> int:
        return max(0, bisect_right(self.entries, pos) - 1)

    @property
    def chapter(self) -> str:
        return self.toc[self.chapter_at(self.pos)].title or self.book.meta.title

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
            pos = self.layout.move(self.pos, -self.height * self.columns, blanks=True)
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
            else self.layout.end(self.height * self.columns)
        )
        self.move_to(end, True)

    def quote(self) -> tuple[Position, str]:
        if not self.rows:
            return self.pos, self.chapter
        first = self.select or 0
        last = self.anchor if self.anchor is not None else first
        start = self.rows[min(first, last)].pos
        parts: list[str] = []
        prev_end = 0
        previous = None
        for row in self.rows[min(first, last) : max(first, last) + 1]:
            key = row.pos.section, row.pos.block
            if key == previous:
                block = self.layout.block(row.pos)
                parts[-1] += clean(block.text[prev_end : row.pos.offset]) + row.text
            else:
                parts.append(row.text)
            previous, prev_end = key, row.end
        return start, "\n".join(parts).strip()

    def estimate(self) -> str:
        if self.book.page:
            return f"{len(self.book.sections) - self.pos.section} pages left"
        if not hasattr(self, "_words"):
            self._words = sum(len(b.text.split()) for s in self.book.sections for b in s.blocks)
        minutes = max(
            1, round(self._words * (1 - self.progress.fraction(self.pos)) / self.prefs.pace)
        )
        if minutes < 60:
            return f"{minutes} min left"
        return f"{minutes // 60}h {minutes % 60:02d}m left"

    def draw(self, out: Screen):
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
        xs, width, top, height = geometry(out.w, out.h, self.prefs.width, self.prefs.spread)
        if (width, self.prefs.compact) != (self.layout.width, self.layout.compact):
            self.layout = Layout(self.book, width, self.prefs.compact)
            self.visited.clear()
        if (self.height, self.columns) != (height, len(xs)):
            self.visited.clear()
        self.height, self.columns = height, len(xs)
        self.after = self.pos
        visible = []
        for x in xs:
            if self.after is None:
                break
            leaf = self.layout.page(self.after, height)
            self.after = leaf.after
            for i, row in enumerate(leaf.rows):
                if row is not None and row.text:
                    visible.append((row, top + i, x))
                    self.rows.append(row)
        if self.select is not None:
            self.select = min(self.select, max(0, len(visible) - 1))
            if self.anchor is not None:
                self.anchor = min(self.anchor, max(0, len(visible) - 1))
        for i, (row, y, x) in enumerate(visible):
            selected = self.select is not None and (
                self.select == i
                or self.anchor is not None
                and min(self.select, self.anchor) <= i <= max(self.select, self.anchor)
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
                    ("y", "copy"),
                    ("Esc", "back"),
                ],
            )
        elif self.prefs.footer:
            self._footer(out, xs[0], xs[-1] + width)

    def _footer(self, out, left, right):
        percent = int(self.progress.fraction(self.pos) * 100)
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

    def _row(self, out: Screen, row: Row, block: Block, y: int, x: int, width: int, selected: bool):
        pos = row.pos
        base = {"quote": "italic", "pre": "accent", "rule": "muted", "image": "accent"}.get(
            block.kind, ""
        )
        if block.kind.startswith("h"):
            base = "bold" if block.kind in {"h1", "h2"} else "bold accent"
        if selected:
            base += " selected"
        marks = self.marked.get((pos.section, pos.block), ())
        ranges = []
        for mark in marks:
            if pos.offset <= mark.pos.offset < max(row.end, pos.offset + 1) and x >= 2:
                out.put(
                    y, x - 2, "◆" if mark.kind == "bookmark" else "•", "accent", action=("key", "B")
                )
            if mark.kind != "bookmark":
                ranges.append((mark.pos.offset, mark.pos.offset + len(mark.text), "mark", None))
        if self.match:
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
        end = x + width
        x = out.put(y, x, row.prefix, "muted")
        boundaries = {pos.offset, row.end}
        for a, b, _, _ in ranges:
            if pos.offset < a < row.end:
                boundaries.add(a)
            if pos.offset < b < row.end:
                boundaries.add(b)
        bounds = sorted(boundaries)
        for a, b in itertools.pairwise(bounds):
            style, action = base, None
            for lo, hi, attr, link in ranges:
                if lo <= a < hi:
                    style += " " + ("accent" if attr == "code" else attr)
                    if link:
                        action = ("link", link)
            text = row.text[a - pos.offset : b - pos.offset]
            x = out.put(y, x, text, style, end - x, action)
