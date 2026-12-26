"""A reading session. All navigation runs in source coordinates, including history."""

from __future__ import annotations

import itertools
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from time import monotonic

import regex

from .layout import Layout, Row, cells, clean, clusters, geometry
from .library import Annotation, Item, Progress
from .model import SELECTABLE as _SELECTABLE
from .model import UNSPACED as _UNSPACED
from .model import Block, Book, Entry, Position
from .pageview import PageView
from .pagewords import PageSelection
from .panels import hints
from .pictures import Picture, Viewer, supports_images
from .plates import plates
from .screen import Screen

_SUPERSCRIPT = str.maketrans("0123456789+-=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾")
_SUBSCRIPT = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")

_CJK_RUN = regex.compile(rf"{_UNSPACED}+")
_OTHER_WORDS = regex.compile(r"[\p{L}\p{N}][\p{L}\p{N}\p{M}'’]*")


@dataclass(frozen=True, slots=True)
class Link:
    label: str
    href: str
    image: bool = False
    source: Position | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class _Place:
    pos: Position
    picture: Picture | None
    explicit_page: bool
    focus: Position | None
    focus_origin: Position | None
    match: tuple[Position, int] | None
    result: int
    mode: str


@dataclass
class Preferences:
    width: int = 74
    theme: str = "Terminal"
    spread: bool = False
    compact: bool = False
    illustrations: str = "Auto"
    justify: bool = False
    footer: bool = True
    mouse: bool = True
    minutes: bool = False
    chapter_time: bool = False
    pace: int = 220

    @classmethod
    def load(cls, library):
        defaults = cls()
        for key, value in vars(defaults).items():
            saved = library.setting(key, value)
            if key == "illustrations":
                if isinstance(saved, bool):
                    saved = "On" if saved else "Off"
                elif saved not in ("Auto", "On", "Off"):
                    continue
            if type(saved) is type(value):
                setattr(defaults, key, saved)
        defaults.width = min(120, max(30, defaults.width))
        defaults.pace = min(900, max(60, defaults.pace))
        return defaults


class Reading:
    def __init__(
        self,
        book: Book,
        item: Item,
        prefs: Preferences,
        marks: list[Annotation],
        view: PageView | None = None,
    ):
        self.modified: int | None = None
        self.book, self.item, self.prefs = book, item, prefs
        self.progress = Progress(book)
        self.layout = Layout(book, prefs.width, prefs.compact)
        self.pos = self.layout.clamp(item.pos)
        if book.start and not item.opened and item.status == "new" and item.pos == Position():
            self.pos = self.layout.clamp(book.start)
        self.height = 1
        self.columns = 1
        self.opening_margin = 0
        self.thumbnail_height = 0
        self.after: Position | None = self.pos
        self.visited: list[tuple[Position, Position]] = []
        self._stops: dict[Position, tuple[Position, ...]] = {}
        self.back: list[_Place] = []
        self.forward: list[_Place] = []
        self.picture: Picture | None = None
        self.explicit_page = False
        self.page_view = view or PageView()
        self._from_page: Position | None = None
        self.page_hints_until: float | None = None
        self._page_size: tuple[int, int, bool] | None = None
        self.try_original = bool(
            book.page
            and self.page_view.mode != "text"
            and (
                self.page_view.mode == "page"
                or (book.fixed_layout and not self.pos.block and not self.pos.offset)
            )
        )
        self.viewer = Viewer(book)
        self.rows: list[Row] = []
        self.text_points: list[tuple[int, int, int, set[int]]] = []
        self.links: list[Link] = []
        self.query = ""
        self.results = []
        self.result = -1
        self.match: tuple[Position, int] | None = None
        self.match_end: Position | None = None
        self.focus: Position | None = None
        self._focus_origin: Position | None = None
        self.select: int | None = None
        self.page_selection: PageSelection | None = None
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
        self.dirty = self.pos != item.pos
        self.active = monotonic()
        self.elapsed = 0.0
        self.automatic = False
        self.next_step = 0.0
        self._auto_page()
        self.prefer_original()

    def set_marks(self, marks: list[Annotation]):
        self.marks = marks
        self.marked = defaultdict(list)
        for mark in marks:
            pos = self.layout.clamp(mark.pos)
            if self.book.page and mark.kind != "bookmark" and self.layout.scan(pos):
                # An OCR layer belongs to this open session. Keep the quotation
                # in B, but wait for recognition before projecting its blocks.
                continue
            # Quote() separates adjacent source blocks by a newline. Preserve
            # that range when a later resize divides the quote differently.
            if mark.kind == "bookmark" or "\n" not in mark.text:
                self.marked[(pos.section, pos.block)].append(
                    (mark, pos.offset, len(mark.text), True)
                )
                continue
            start = 0
            while start < len(mark.text):
                # Verse and code can have literal newlines inside one source
                # block. Only advance for the separators added by quote().
                source = self.layout.block(pos).text
                end = mark.text.find("\n", start)
                while end >= 0 and source.startswith("\n", pos.offset + end - start):
                    end = mark.text.find("\n", end + 1)
                if end < 0:
                    end = len(mark.text)
                self.marked[(pos.section, pos.block)].append(
                    (mark, pos.offset, end - start, start == 0)
                )
                if end == len(mark.text):
                    break
                start = end + 1
                pos = self.layout._adjacent(pos, 1)
                if pos is None or self.layout.scan(pos):
                    break

    def tick(self, active: bool):
        now = monotonic()
        if active:
            self.elapsed += min(1.0, now - self.active)
        self.active = now

    def chapter_at(self, pos: Position) -> int:
        return max(0, bisect_right(self.entries, pos) - 1)

    def chapter_title(self, index):
        """Tidy navigational labels without rewriting the book itself."""
        entry = self.toc[index]
        title = entry.title.strip()
        if match := regex.fullmatch(r"chapter\s*([ivxlcdm]+|\d+)\.?", title, regex.I):
            return "Chapter " + match[1].upper()
        if (
            self.book.start
            and entry.pos < self.book.start
            and regex.sub(r"\W", "", title.casefold())
            == regex.sub(r"\W", "", self.book.meta.title.casefold())
        ):
            return "Front matter"
        if title.upper().startswith("THE FULL PROJECT GUTENBERG") and "LICENSE" in title.upper():
            return "Project Gutenberg license"
        if title.isupper() and title.casefold().rstrip(".") == self.book.meta.title.casefold():
            return self.book.meta.title
        return title

    @property
    def chapter(self) -> str:
        return self.chapter_label(self.pos)

    def chapter_label(self, pos: Position) -> str:
        if pos < self.entries[0] or (self.book.backmatter and pos >= self.book.backmatter):
            return self.book.meta.title
        index = self.chapter_at(pos)
        current = self.toc[index]
        title = self.chapter_title(index) or self.book.meta.title
        if self.book.page and regex.fullmatch(r"Page \d+", title):
            return self.book.sections[pos.section].title
        if current.depth and regex.fullmatch(r"chapter\s+\w+[.:]?", title, regex.I):
            for i in range(index - 1, -1, -1):
                if self.toc[i].depth < current.depth:
                    return f"{self.chapter_title(i)} · {title}"
        return title

    @cached_property
    def plates(self):
        return plates(self.book)

    @property
    def plate_index(self):
        if not self.picture or not self.picture.key or self.book.page:
            return None
        aliases = self.book.image_aliases
        key = aliases.get(self.picture.key, self.picture.key)
        return next(
            (i for i, p in enumerate(self.plates) if aliases.get(p.key, p.key) == key), None
        )

    def show_plate(self, index: int):
        plate = self.plates[index]
        old = self.picture
        self.picture = Picture(plate.pos.section, plate.key, night=bool(old and old.night))
        if old and old.fits_width:
            self.picture.adjust("w")
        self.automatic = False

    def _auto_page(self):
        if self.layout.scan(self.pos):
            self.picture = self.page_view.at(self.pos.section, adaptive=self.book.fixed_layout)

    def prefer_original(self):
        # A terminal's answer can arrive just after the first paint. Only
        # promote an untouched book, never interrupt someone reading text.
        if self.try_original and supports_images():
            self.show_page()

    def show_page(self, *, manual=False):
        self.try_original = False
        if manual:
            self.page_view.mode = "page"
            if self.focus is not None and self.focus.section != self.pos.section:
                self.pos = self.focus
            self.dirty = True
        self.explicit_page = True
        self.picture = self.page_view.at(self.pos.section, adaptive=self.book.fixed_layout)
        if manual and self.native_text:
            pos = self.match[0] if self.match else self.resume_pos
            if pos != self._from_page:
                if not (pos.block or pos.offset) and not self.match:
                    self.picture.y = 0
                else:
                    self.reveal(pos)
        self.automatic = False

    def reveal(self, pos: Position, end: Position | None = None):
        if self.native_text:
            if self.match and self.match[0] == pos:
                end = self.match_end
            end = end or Position(pos.section, pos.block, pos.offset + 24)
            if boxes := self.book.page_boxes(pos, end):
                # A phrase can cross both word and line boundaries. Reveal
                # its first line as a unit so zooming keeps the words together.
                x, y, right, bottom = boxes[0]
                for a, b, c, d in boxes[1:]:
                    if min(bottom, d) - max(y, b) < 0.5 * min(bottom - y, d - b):
                        break
                    x, y, right, bottom = min(x, a), min(y, b), max(right, c), max(bottom, d)
                self.picture.reveal = x, y, right, bottom
                return True
        return False

    def panned(self):
        """Manual reading past a result releases the highlight, but n still works."""
        self.dirty = True
        if self.native_text and self.match and self.match_end and self.viewer.view:
            for x, y, right, bottom in self.book.page_boxes(self.match[0], self.match_end):
                a, b = self.viewer.horizontal.visible_cells(x, right, self.picture.x)
                c, d = self.viewer.vertical.visible_cells(y, bottom, self.picture.y)
                if a < b and c < d:
                    return
            self.match = self.match_end = None
        if self.native_text and not self.match:
            self.pos = Position(self.picture.index)

    def paper_position(self) -> Position:
        """The first words in the viewport, even after panning within a page."""
        if (
            self.native_text
            and not self.match
            and self.viewer.view
            and (
                self.viewer.can_pan_y
                and self.picture.y > 0
                or self.viewer.can_pan_x
                and self.picture.x > 0
            )
        ):
            word = self.viewer.point(self.picture, self.viewer.x, self.viewer.y + 1)
            if word:
                return word
        return self.pos

    def hide_picture(self):
        self.page_selection = None
        if self.picture and not self.picture.key:
            self.pos = self._from_page = self.paper_position()
            self.page_view.remember(self.picture)
            self.page_view.mode = "text"
            self.dirty = True
        self.try_original = self.explicit_page = False
        self.picture = None

    @property
    def resume_pos(self) -> Position:
        """Save the passage being read, even when the page has stayed still."""
        return self.focus or self.pos

    def _place(self) -> _Place:
        return _Place(
            self.pos,
            self.picture,
            self.explicit_page,
            self.focus,
            self._focus_origin,
            self.match,
            self.result,
            self.page_view.mode,
        )

    def move_to(self, pos: Position, jump=False, *, text=False):
        pos = self.layout.clamp(pos)
        # A search at the same position still begins a new excursion.
        # Later matches reuse this origin and may switch out of page view.
        if jump and (pos != self.pos or pos != self.resume_pos or text or self.picture):
            self.back = (self.back + [self._place()])[-100:]
            self.forward.clear()
        if jump or text:
            self._clear_pages()
        self.pos = pos
        self._focus_origin = None
        if self.focus is not None:
            self.focus = pos
        self.select = self.anchor = self.match = None
        self.page_selection = None
        self.try_original = False
        self.page_view.remember(self.picture)
        if self.explicit_page and not text:
            self.picture = self.page_view.at(pos.section, adaptive=self.book.fixed_layout)
            if jump and (pos.block or pos.offset):
                self.reveal(pos)
        else:
            self.picture = None
            self.explicit_page = False
            self._auto_page()
        self.dirty = True

    def jump_history(self, undo: bool) -> bool:
        src, dst = (self.back, self.forward) if undo else (self.forward, self.back)
        if not src:
            return False
        dst.append(self._place())
        place = src.pop()
        self._clear_pages()
        self.move_to(place.pos)
        self.picture, self.explicit_page = place.picture, place.explicit_page
        self.page_view.mode = place.mode
        self.focus, self._focus_origin = place.focus, place.focus_origin
        # Keep the active match after back/forward, without retaining old result sets.
        if place.match and 0 <= place.result < len(self.results):
            hit = self.results[place.result]
            if place.match == (hit.pos, hit.length):
                self.match, self.match_end, self.result = place.match, hit.end, place.result
        return True

    def _clear_pages(self):
        self.visited.clear()
        self._stops.clear()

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
            # After a jump or a resize there is no previous page to replay.
            # Fit each column backwards. Remember its endpoint so the forward
            # turn returns to the same line even across a stanza or heading.
            pos, stops = self.pos, []
            for _ in range(self.columns):
                prev = self.layout.backfill(
                    pos, self.height, self.thumbnail_height, opening_margin=self.opening_margin
                )
                if prev == pos or stops and self.layout.scan(prev):
                    break
                stops.append(pos)
                pos = prev
                if self.layout.scan(pos):
                    break
            if pos == self.pos:
                return False
            self._stops[pos] = tuple(reversed(stops))
            if len(self._stops) > 80:
                self._stops.pop(next(iter(self._stops)))
            self.move_to(pos)
        return True

    def line(self, count: int):
        self._clear_pages()
        self.move_to(self.layout.move(self.pos, count))

    def toggle_focus(self):
        previous = self.resume_pos
        if self.focus is not None:
            self.focus = None
            self._focus_origin = None
        elif self.rows and not self.picture:
            self.automatic = False
            self.focus = self.pos
            self._focused_passage()
        if self.resume_pos != previous:
            self.dirty = True

    def _focused_passage(self) -> tuple[Position, Position] | None:
        if self.focus is None or not self.rows or self.select is not None:
            return None
        anchor = self.match[0] if self.match else self.focus
        passages = self.layout.passages(self.rows)
        passage = next((p for p in passages if p[1] > anchor), passages[-1])
        self.focus = passage[0]
        return passage

    def step_focus(self, direction: int) -> bool:
        """Stay on the current page until the next passage needs a turn."""
        if self.focus is None:
            return False
        self.match = None
        starts = [start for start, _ in self.layout.passages(self.rows)]
        index = bisect_right(starts, self.focus) - 1 + direction
        if 0 <= index < len(starts):
            self.focus = starts[index]
            self.dirty = True
            return True
        previous = self.pos
        if not self.turn(direction):
            return False
        if direction < 0:
            self.focus = self.layout.move(previous, -1)
        return True

    def beginning(self, pos: Position | None = None):
        self.move_to(pos or Position(), jump=True)
        if self.picture and (
            self.picture.fits_width or self.picture.adaptive or self.picture.zoom > 1
        ):
            self.picture.y = 0

    def end(self):
        license_page = self.book.backmatter is not None and self.pos >= self.book.backmatter
        end = (
            Position(len(self.book.sections) - 1)
            if self.picture and not self.picture.key
            else self.layout.end(
                self.height * self.columns,
                self.thumbnail_height,
                include_backmatter=license_page,
                include_illustrations=bool(
                    self.book.illustrations and self.pos >= self.book.illustrations
                ),
            )
        )
        if self.columns == 2 and not self.picture:
            # A heading or stanza may move to the second column. Verify
            # the last line is actually in this spread.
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
        hit = self.match[0] if self.match else self.focus
        if hit is not None:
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
        text = self.rows[i].text
        return [m.span() for m in _SELECTABLE.finditer(text)] or [(0, len(text))]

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

    def word_at(self, y: int, x: int, *, nearest=False):
        """Map the pointer back through layout, including justification gaps."""
        if not self.text_points:
            return None

        def distance(i):
            line, left, right, _ = self.text_points[i]
            return abs(y - line), max(0, left - x, x - right + 1)

        index = min(range(len(self.text_points)), key=distance)
        line, cell, _, gaps = self.text_points[index]
        row = self.rows[index]
        if not nearest and (line != y or x < cell):
            return None
        words = self.words(index)
        for i, char in clusters(row.text):
            cell += cells(char) + (row.pos.offset + i + 1 in gaps)
            if cell > x:
                return index, next(
                    (j for j, (_, end) in enumerate(words) if i < end), len(words) - 1
                )
        return (index, len(words) - 1) if nearest else None

    def select_words(self, start, end):
        self.start_selection()
        self.anchor, self.first_word = start
        self.select, self.word = end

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
        if self.page_selection:
            return self.page_selection.quote(self.book)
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

    @staticmethod
    def reading_units(text: str) -> float:
        """Approximate two Han or kana characters per word at the user's pace.

        Use the same rate for scrolling and time remaining. Count ordinary
        words separately in mixed prose and ignore punctuation between runs.
        """
        if text.isascii():
            return len(text.split())
        other, runs = _CJK_RUN.subn(" ", text)
        if not runs:
            return len(text.split())
        # Each run was replaced by one space. Combining marks remain in
        # 'other' but don't start a new word.
        characters = len(text) - len(other) + runs
        return characters / 2 + len(_OTHER_WORDS.findall(other))

    def estimate(self) -> str:
        if self.book.page:
            count = len(self.book.sections) - self.pos.section
            return f"{count} {'page' if count == 1 else 'pages'} left"
        return self._time_to(1.0)

    def chapter_estimate(self) -> str:
        """Use the next distinct heading as the end of this chapter."""
        index = bisect_right(self.entries, self.pos)
        if self.book.page:
            if index < len(self.entries) and not regex.fullmatch(
                r"Page \d+", self.toc[index].title
            ):
                count = max(1, self.entries[index].section - self.pos.section)
                return f"{count} {'page' if count == 1 else 'pages'} left"
            return self.estimate()
        while index < len(self.entries):
            end = self.entries[index]
            # A part title can immediately precede its first chapter title.
            if (
                index > 0
                and self.toc[index].depth > self.toc[index - 1].depth
                and end.section == self.pos.section
                and end.block == self.pos.block + 1
                and self.layout.block(self.pos).kind.startswith("h")
            ):
                index += 1
                continue
            return self._time_to(self.progress.fraction(end))
        return self.estimate()

    def _time_to(self, fraction: float) -> str:
        if not hasattr(self, "_words"):
            start, stop = (
                self.book.start or Position(),
                self.book.illustrations or self.book.backmatter,
            )
            self._words = 0
            for i, section in enumerate(self.book.sections):
                if i < start.section or stop and i > stop.section:
                    continue
                first = start.block if i == start.section else 0
                last = stop.block if stop and i == stop.section else len(section.blocks)
                for j in range(first, last):
                    offset = start.offset if (i, j) == (start.section, start.block) else 0
                    self._words += self.reading_units(section.blocks[j].text[offset:])
        remaining = fraction - self.progress.fraction(self.pos)
        minutes = max(1, round(self._words * remaining / self.prefs.pace))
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

    @property
    def native_text(self):
        return bool(
            self.picture
            and not self.picture.key
            and self.explicit_page
            and self.book.page_boxes
            and supports_images()
        )

    def begin_page_selection(self, x=None, y=None, *, nearest=False):
        if not self.native_text or not self.book.page_point or not self.viewer.view:
            return False
        if x is None and self.match:
            pos = self.match[0]
        else:
            pos = self.viewer.point(
                self.picture, self.viewer.x if x is None else x, self.viewer.y if y is None else y
            )
        if pos is None or not (selection := PageSelection.at(self.book, pos)):
            return False
        boxes = selection.boxes(self.book)
        if not boxes or (
            x is not None
            and not nearest
            and not any(self.viewer.contains(self.picture, x, y, box) for box in boxes)
        ):
            return False
        self.page_selection = selection
        if self.match and x is None and self.match_end and self.match_end.offset:
            end = self.match_end
            selection.extend(Position(end.section, end.block, end.offset - 1))
        self.match = None
        if x is None:
            self.picture.reveal = boxes[0]
        return True

    def page_marks(self):
        if not self.native_text:
            return ()
        section = self.picture.index
        marks = []
        boxes = self.book.page_boxes
        for (number, index), ranges in self.marked.items():
            if number != section:
                continue
            for mark, start, length, first in ranges:
                if mark.kind == "bookmark" or not length:
                    continue
                block = self.book.sections[section].blocks[index]
                # A whole-page note is a title, not a quote.
                if first and not mark.text.startswith(block.text[start : start + length]):
                    continue
                marks.extend(
                    ("mark", box)
                    for box in boxes(
                        Position(section, index, start), Position(section, index, start + length)
                    )
                )
        if self.match and self.match[0].section == section and self.match_end:
            # Underline nearby results too. A one-letter search in a book
            # with millions of matches must remain cheap to navigate.
            for i in range(max(0, self.result - 32), min(self.result + 33, len(self.results))):
                if i == self.result or self.results.position(i).section != section:
                    continue
                hit = self.results[i]
                marks.extend(("other", box) for box in boxes(hit.pos, hit.end))
            marks.extend(("hit", box) for box in boxes(self.match[0], self.match_end))
        if self.page_selection:
            marks.extend(("selection", box) for box in boxes(*self.page_selection.span))
        return tuple(marks)

    def draw(self, out: Screen, *, restore=None, preview_footer=False, reserve_message=False):
        xs, width, top, height = geometry(out.w, out.h, self.prefs.width, self.prefs.spread)
        if not self.prefs.footer and self.select is None and not (reserve_message and top == 0):
            height += 1
        # Use a small part of either margin for unbroken lines of verse.
        # Never encroach on an adjacent column or on the outermost cells.
        gutter = min(width // 12, max(0, xs[0] - 1)) if len(xs) == 1 else 0
        rewrap = (self.layout.width, self.layout.compact, self.layout.verse_margin) != (
            width,
            self.prefs.compact,
            2 * gutter,
        )
        resized = rewrap or (self.height, self.columns) != (height, len(xs))
        if restore is None and resized and self.select is not None and self.rows:
            restore = self._source_selection()
        self.links, self.rows, self.text_points = [], [], []
        self.prefer_original()
        if self.picture:
            footer = self.prefs.footer or reserve_message or bool(self.page_selection)
            size = (out.w, out.h, footer)
            if self._page_size and self._page_size != size:
                if self.page_selection:
                    self.reveal(self.page_selection.starts[self.page_selection.index])
                elif self.match:
                    self.reveal(self.match[0])
            self._page_size = size
            self.viewer.draw(
                out,
                self.picture,
                footer=footer,
                marks=self.page_marks(),
            )
            if not self.picture.key:
                for region in self.book.sections[self.pos.section].page_links:
                    dest = self.book.targets.get(region.href)
                    link = Link(f"Page {dest.section + 1}" if dest else region.href, region.href)
                    if (
                        self.viewer.link_target(out, self.picture, region.bounds, ("link", link))
                        and link not in self.links
                    ):
                        self.links.append(link)
            if self.page_selection:
                self._selection_hints(out, self.page_selection.anchor is not None)
            elif self.prefs.footer:
                picture = self.picture
                label = (
                    "Illustration"
                    if picture.key
                    else f"{picture.index + 1} / {len(self.book.sections)}"
                )
                plate = self.plate_index
                if plate is not None and len(self.plates) > 1:
                    label = f"{plate + 1} / {len(self.plates)}"
                if (
                    picture.adaptive
                    and self.viewer.paper
                    and self.viewer.paper.em
                    and supports_images()
                ):
                    out.centered(out.h - 1, label, "muted", ("key", "g"))
                    return
                if picture.fits_width or picture.zoom > 1:
                    mode = "Width" if picture.fits_width else f"{picture.zoom:.1f}×"
                    if self.viewer.can_pan_y and out.w >= 54:
                        mode += f"  {picture.y:.0%}"
                    if cells(label + mode) + 7 <= out.w:
                        label += "   " + mode
                    elif picture.key:
                        label = mode
                link = ("key", "P" if picture.key else "g")
                if self.page_hints_until is None:
                    self.page_hints_until = monotonic() + 4
                elif not self.page_hints_until:
                    out.centered(out.h - 1, label, "muted", link)
                    return
                end = out.put(out.h - 1, 1, label, "muted", out.w - 2, link)
                explicit = not picture.key and not self.layout.scan(self.pos)
                pairs = self.viewer.controls(picture, explicit)
                if plate is not None and len(self.plates) > 1 and picture.zoom == 1:
                    pairs[-2:-1] = [("← →", "browse"), ("P", "all")]
                width = min(out.w - end - 4, sum(cells(k + v) + 4 for k, v in pairs) - 3)
                if width >= cells(" ".join(pairs[0])):
                    hints(out, out.w - 1 - width, width, pairs)
                elif width >= 1:
                    hints(out, out.w - 2, 1, [("?", "")])
            return
        if rewrap:
            self.layout = Layout(self.book, width, self.prefs.compact, verse_margin=2 * gutter)
        if resized:
            self._clear_pages()
            if self._focus_origin is not None and self.select is None:
                # A narrow window may have moved the focused paragraph to
                # the top. Restore its context when there is room again.
                self.pos, self._focus_origin = self._focus_origin, None
                self.dirty = True
        self.height, self.columns = height, len(xs)
        self.after = self.pos
        thumbnails = self.prefs.illustrations == "On" or (
            self.prefs.illustrations == "Auto" and supports_images()
        )
        preview = min(10, height // 3) if thumbnails and height >= 12 and self.book.image else 0
        if self.thumbnail_height != preview:
            self._clear_pages()
            self.thumbnail_height = preview
        visible = []
        stops = self._stops.get(self.pos, ())
        # At the opening we can use the space above the normally empty
        # status line. A whole extra stanza may fit with just one more row.
        self.opening_margin = top if self.book.start and len(xs) == 1 else 0
        if self.pos == self.book.start:
            height += self.opening_margin
        for column, x in enumerate(xs):
            if self.after is None or stops and column >= len(stops):
                break
            if x != xs[0] and self.layout.scan(self.after):
                break
            leaf = self.layout.page(
                self.after, height, self.thumbnail_height, stop=stops[column] if stops else None
            )
            self.after = leaf.after
            # Keep the same left edge for every stanza in this column.
            verse = max(
                (
                    cells(row.text) + cells(row.prefix)
                    for row in leaf.rows
                    if row and self.layout.block(row.pos).kind == "verse"
                ),
                default=0,
            )
            shift = (verse - width + 3) // 2 if verse > width else 0
            for i, row in enumerate(leaf.rows):
                if row is not None and row.text:
                    extra = shift if shift and self.layout.block(row.pos).kind == "verse" else 0
                    visible.append((row, top + i, x - extra, width + 2 * extra))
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
                self.draw(out, preview_footer=preview_footer)
                return
        elif (
            self.focus
            and self.pos != self.focus
            and self.select is None
            and self.after
            and self.focus >= self.after
        ):
            # A resize or a jump back can place the focus below the fold.
            self._focus_origin, self.pos = self.pos, self.focus
            self.dirty = True
            self.draw(out, preview_footer=preview_footer)
            return
        cleared = False
        if restore and not self._restore_selection(restore):
            if self.pos != restore[0]:
                self.pos = restore[0]
                self.dirty = True
                self.draw(out, restore=restore, preview_footer=preview_footer)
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
        focus = self._focused_passage()
        for i, (row, y, x, measure) in enumerate(visible):
            selected = None
            if self.select is not None and first <= i <= last:
                selected = (
                    row.pos.offset + (begin if first == i else 0),
                    row.pos.offset + end if last == i else row.end,
                )
            block = self.layout.block(row.pos)
            indent = 0
            if block.kind in {"h1", "h2", "rule", "caption"}:
                indent = max(0, (measure - cells(row.text) - cells(row.prefix)) // 2)
            self._row(out, row, block, y, x + indent, measure - indent, selected, focus)
        if self.select is not None:
            self._selection_hints(out, self.anchor is not None)
        elif cleared:
            out.centered(out.h - 1, "Selection no longer fits", "muted")
        elif self.prefs.footer:
            self._footer(out, xs[0], xs[-1] + width, preview_footer)

    def _selection_hints(self, out, extending):
        width = min(self.prefs.width, out.w - 2)
        compact = width < 52
        actions = [
            ("Enter", "save" if compact else "highlight"),
            ("Space", "release" if extending else "extend"),
        ]
        if not compact:
            actions.extend([("a", "note"), ("y", "copy")])
        actions.extend([("Esc", "" if compact else "back"), ("?", "more")])
        hints(out, (out.w - width) // 2, width, actions)

    def _heading_shown(self, title: str) -> bool:
        def label(text):
            return " ".join(text.split()).casefold().rstrip(".:")

        # Headings can wrap, and some contain a caption above the title.
        key = label(title)
        for row in self.rows:
            block = self.layout.block(row.pos)
            if block.kind.startswith("h") and (key == label(row.text) or key == label(block.text)):
                return True
        return False

    def _footer(self, out, left, right, preview=False):
        # A new chapter can begin halfway through a screen. Never label the
        # page with the previous chapter beneath the new heading.
        chapter = (
            self.chapter_label(self.rows[-1].pos)
            if self.rows and not self.book.page
            else self.chapter
        )
        if self._heading_shown(chapter):
            chapter = ""
        fraction = self.progress.fraction(self.pos)
        status = "<1%" if 0 < fraction < 0.01 else f"{min(99, round(fraction * 100))}%"
        if self.after is None:
            status = "End"
        if self.book.start and self.pos < self.book.start:
            status = "Front matter"
        if self.book.illustrations and self.pos >= self.book.illustrations:
            status = "Illustrations"
            if chapter == status:
                chapter = ""
        if self.book.backmatter and self.pos >= self.book.backmatter:
            section = self.book.sections[self.pos.section].title
            status = section if section == "Illustration captions" else "License"
            if self._heading_shown(status):
                status = ""
        if self.book.page:
            status = f"{self.pos.section + 1} / {len(self.book.sections)}"
        if (
            self.prefs.minutes
            and right - left >= 46
            and status
            not in {
                "Front matter",
                "License",
                "Illustration captions",
                "",
            }
        ):
            if self.prefs.chapter_time and not self.book.page:
                status = self.chapter_estimate().replace(" left", " in chapter") + "   " + status
            else:
                status = self.estimate() + "   " + status
        if self.automatic:
            status = "▶   " + status
        if self.item.status == "finished":
            status = "✓   " + status
        if status == "0%" and not preview and (not chapter or self.pos == self.book.start):
            status = ""
        start = max(left, right - cells(status))
        out.put(out.h - 1, left, chapter, "muted", start - left - 2, ("key", "t"), shorten=True)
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
        focus: tuple[Position, Position] | None,
    ):
        pos = row.pos
        base = {"quote": "italic", "pre": "accent", "rule": "muted", "image": "accent"}.get(
            block.kind, ""
        )
        if block.kind.startswith("h"):
            base = "bold"
        if block.kind == "caption" or any(
            s.style == "caption" and s.start < row.end and s.end > pos.offset for s in block.spans
        ):
            base = "muted italic"
        marks = self.marked.get((pos.section, pos.block), ())
        ranges = [(*selected, "selected", None)] if selected else []
        if focus:
            begin, end = focus
            if (pos.section, pos.block) != (begin.section, begin.block):
                base = "muted"
            else:
                if base == "muted italic":
                    base = "italic"
                if pos.offset < begin.offset:
                    ranges.append((pos.offset, begin.offset, "muted", None))
                if end.offset < row.end:
                    ranges.append((end.offset, row.end, "muted", None))
        for mark, start, length, first in marks:
            if first and pos.offset <= start < max(row.end, pos.offset + 1) and x >= 2:
                out.put(
                    y, x - 2, "◆" if mark.kind == "bookmark" else "•", "accent", action=("key", "B")
                )
            if mark.kind != "bookmark":
                ranges.append((start, start + length, "mark", None))
        if self.match and self.select is None:
            p, length = self.match
            end = self.match_end or Position(p.section, p.block, p.offset + length)
            if pos.section == p.section and p.block <= pos.block <= end.block:
                lo = p.offset if pos.block == p.block else 0
                hi = end.offset if pos.block == end.block else len(block.text)
                ranges.append((lo, hi, "hit", None))
        for span in block.spans:
            if span.end <= pos.offset or span.start >= row.end:
                continue
            if span.style in {"superscript", "subscript"} and not all(
                ord(c) in _SUPERSCRIPT for c in block.text[span.start : span.end]
            ):
                continue  # Keep bracketed references like [1] at the baseline.
            link = None
            if span.href:
                source = Position(pos.section, pos.block, span.start)
                link = Link(block.text[span.start : span.end] or "Link", span.href, source=source)
                if link not in self.links:
                    self.links.append(link)
            ranges.append((span.start, span.end, span.style, link))
        if block.kind == "image" and block.image:
            link = Link(block.text or "Illustration", block.image, True)
            if link not in self.links:
                self.links.append(link)
            # Long alternative text reads like a caption. Keep it clickable
            # without underlining entire paragraphs or repeating the marker.
            multiline = pos.offset or row.end < len(block.text.rstrip())
            if multiline:
                base = "muted italic"
            ranges.append((pos.offset, row.end, "" if multiline else "link", link))
            if self.thumbnail_height and not pos.offset:
                self.viewer.thumbnail(
                    out, block.image, x, y, width, self.thumbnail_height, ("link", link)
                )
                padding = (
                    0 if multiline else max(0, (width - cells(row.text) - cells(row.prefix)) // 2)
                )
                x += padding
                width -= padding
        end = x + width
        if block.kind == "image" and block.image and row.prefix:
            x = out.put(y, x, "   " if pos.offset else row.prefix, "accent", action=("link", link))
        else:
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
        self.text_points.append((y, x, end, gaps))
        bounds = sorted(boundaries)
        for a, b in itertools.pairwise(bounds):
            style, action = base, None
            for lo, hi, attr, link in ranges:
                if lo <= a < hi:
                    style += " " + ("accent" if attr == "code" else attr)
                    if link:
                        action = ("link", link)
            text = row.text[a - pos.offset : b - pos.offset]
            # The source and all pointer/selection offsets stay unchanged.
            if "superscript" in style:
                text = text.translate(_SUPERSCRIPT)
            elif "subscript" in style:
                text = text.translate(_SUBSCRIPT)
            if gaps:
                text = "".join(c + (" " if i + 1 in gaps else "") for i, c in enumerate(text, a))
            x = out.put(y, x, text, style, end - x, action)
