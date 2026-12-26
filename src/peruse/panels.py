"""Small reusable views. Nothing floats over text while you're reading."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from dataclasses import field as factory
from typing import Any

from .layout import Row, cells, clean, clusters, cut, wrap
from .model import Block, Position
from .screen import Screen

Hints = list[tuple[str, str]]
SMALL_MENUS = {
    "settings",
    "links",
    "selection",
    "actions",
    "organize",
    "filters",
    "group",
    "sort",
    "folders",
    "finished",
}


def hints(out: Screen, left: int, width: int, pairs: Hints, y: int | None = None):
    y = out.h - 1 if y is None else y
    if not pairs:
        return
    # On small screens reserve the last slot for help or the way back.
    gap = 3 if width >= 46 else 2
    if len(pairs) > 1 and pairs[-1][0] in {"Esc", "?", "q"}:

        def size(pair):
            return cells(pair[0]) + cells(pair[1]) + bool(pair[1])

        last = pairs[-1]
        if size(pairs[0]) + gap + size(last) > width:
            last = last[0], ""
        if size(pairs[0]) + gap + size(last) <= width:
            rest = width - size(last)
            visible = []
            for pair in pairs[:-1]:
                rest -= size(pair) + gap
                if rest < 0:
                    break
                visible.append(pair)
            pairs = visible + [last]
    x = left
    for key, desc in pairs:
        if x != left and x + cells(key) + bool(desc) + cells(desc) > left + width:
            break
        start = x
        x = out.put(y, x, key, "accent bold", left + width - x)
        if desc:
            x = out.put(y, x, " " + desc, "muted", left + width - x)
        out.target(y, start, x - start, ("hint", key))
        if key in {"← →", "↑ ↓"}:
            out.target(y, start, 2, ("key", "left" if key == "← →" else "up"))
        x += gap


@dataclass
class Field:
    value: str = ""
    cursor: int = -1
    initial: str = factory(init=False)
    _width: int = factory(init=False, default=0)
    _goal: tuple[int, int] | None = factory(init=False, default=None)

    def __post_init__(self):
        if self.cursor < 0:
            self.cursor = len(self.value)
        self.initial = self.value

    def wrapped(self, width):
        """Wrap a prompt, preserving offsets even in repeated or trailing spaces."""
        if self._width != width:
            self._width, self._goal = width, None
        text = clean(self.value)
        rows = []
        start = used = 0
        space = -1
        for i, char in clusters(text):
            used += cells(char)
            if char == " ":
                space, consumed = i, used
            if used > width:
                if space > start:
                    end, following = space, space + 1
                    used -= consumed
                else:
                    end = following = i
                    used = cells(char)
                rows.append(Row(Position(offset=start), text[start:end]))
                start = following
        rows.append(Row(Position(offset=start), text[start:]))
        caret = bisect_right(rows, self.cursor, key=lambda row: row.pos.offset) - 1
        return rows, caret

    def move_row(self, distance):
        rows, index = self.wrapped(self._width)
        target = index + distance
        if not 0 <= target < len(rows):
            return
        if self._goal and self._goal[0] == self.cursor:
            column = self._goal[1]
        else:
            row = rows[index]
            column = cells(row.text[: self.cursor - row.pos.offset])
        row = rows[target]
        prefix = cut(row.text, column)
        # On a hard wrap the end offset belongs to the following line.
        if target + 1 < len(rows) and row.end == rows[target + 1].pos.offset and prefix == row.text:
            prefix = prefix[: max((i for i, _ in clusters(prefix)), default=0)]
        self.cursor = row.pos.offset + len(prefix)
        self._goal = self.cursor, column

    def type(self, key: str, paste: str = "") -> bool:
        if self._width and key in {"up", "down", "c-p", "c-n"}:
            self.move_row(-1 if key in {"up", "c-p"} else 1)
            return True
        self._goal = None
        s, i = self.value, self.cursor
        if key in {"home", "c-a"}:
            i = 0
        elif key in {"end", "c-e"}:
            i = len(s)
        elif key in {"left", "backspace"}:
            left = max((j for j, _ in clusters(s[:i])), default=0)
            if key == "backspace":
                s = s[:left] + s[i:]
            i = left
        elif key in {"right", "delete"}:
            end = i + len(next(clusters(s[i:]), (0, ""))[1])
            if key == "delete":
                s = s[:i] + s[end:]
            else:
                i = end
        elif key == "c-u":
            s, i = s[i:], 0
        elif key == "c-k":
            s = s[:i]
        elif key == "c-w":
            tail = s[:i].rstrip().rsplit(" ", 1)
            prefix = tail[0] + " " if len(tail) == 2 else ""
            s, i = prefix + s[i:], len(prefix)
        elif key == "paste" or len(key) == 1 and key.isprintable():
            part = clean(paste if key == "paste" else key)[: max(0, 8000 - len(s))]
            s, i = s[:i] + part + s[i:], i + len(part)
        else:
            return False
        self.value, self.cursor = s, i
        return True

    def draw(self, out: Screen, y: int, x: int, width: int, placeholder: str = ""):
        if width < 1:
            return
        prefix = self.value[: self.cursor]
        if cells(prefix) >= width:
            prefix = tail(prefix, width - 1)
        value = prefix + self.value[self.cursor :]
        out.put(y, x, value or placeholder, "" if value else "muted", width)
        out.cursor = y, x + cells(prefix)
        self.targets(out, y, x, width, self.cursor - len(prefix), value)

    def targets(self, out, y, x, width, offset, text):
        """A click inside a wide glyph lands at its start."""
        for i, char in clusters(text):
            size = cells(char)
            if size > width:
                return
            out.target(y, x, size, ("cursor", offset + i))
            x += size
            width -= size
        if width > 0:
            out.target(y, x, width, ("cursor", offset + len(text)))


def tail(text, width):
    if width < 1:
        return ""
    if text.isascii():
        return text[-width:]
    start = len(text)
    for i, char in reversed(list(clusters(text))):
        width -= cells(char)
        if width < 0:
            break
        start = i
    return text[start:]


def _excerpt_end(text, width):
    """Mark a continuation, preferring a nearby whole word when clipping."""
    part = cut(text, width - 1)
    if len(part) < len(text) and not text[len(part)].isspace():
        boundary = part.rfind(" ", max(0, len(part) - 8))
        if boundary > 0:
            part = part[:boundary]
    return part.rstrip() + "…"


@dataclass
class Choice:
    label: str
    value: Any = None
    detail: str = ""
    right: str = ""
    keywords: str = ""
    level: int = 0
    hit: tuple[int, int] | None = None
    chapter: int | None = None

    def draw_label(self, out, y, x, space, focus):
        if not self.hit:
            out.put(y, x, self.label, "bold accent" if focus else "", space, shorten=True)
            return
        a, b = self.hit
        label = clean(self.label)
        before, word, after = label[:a], label[a:b], label[b:]
        # Leave room for the match even when the preceding text is CJK.
        room = max(0, min(space // 3, space - cells(word) - 1))
        if cells(before) > room:
            fragment = tail(before, room - 1)
            if fragment and not before[-len(fragment) - 1].isspace():
                split = fragment.find(" ", 0, 8)
                if split >= 0:
                    fragment = fragment[split + 1 :]
            before = "…" + fragment.lstrip() if room else ""
        end = x + space
        style = "bold" if focus else ""
        x = out.put(y, x, before, style)
        x = out.put(y, x, word, "hit" if focus else "accent bold underline", end - x)
        if cells(after) > end - x:
            after = _excerpt_end(after, end - x)
        out.put(y, x, after, style, end - x)


@dataclass
class Excerpt:
    title: str
    text: str
    match: tuple[int, int] | None = None

    def draw(self, out, y, x, width, height):
        if self.title:
            out.put(y, x, self.title, "muted", width, shorten=True)
        else:
            y -= 1
            height += 1
        a, b = self.match or (0, 0)
        rows = list(wrap(Block(self.text), 0, 0, width))
        hit = next((i for i, row in enumerate(rows) if row.end > a), 0)
        start = max(0, min(hit - int(height > 1), len(rows) - height))
        for i, row in enumerate(rows[start : start + height], start):
            y += 1
            if b <= row.pos.offset or a >= row.end:
                last = i + 1 == start + height < len(rows)
                out.put(y, x, _excerpt_end(row.text, width) if last else row.text)
                continue
            lo, hi = max(0, a - row.pos.offset), b - row.pos.offset
            stop = out.put(y, x, row.text[:lo])
            stop = out.put(y, stop, row.text[lo:hi], "bold accent")
            out.put(y, stop, row.text[hi:])


def matches(query: str, text: str) -> bool:
    text = text.casefold()
    return all(word in text for word in query.casefold().split())


@dataclass
class Panel:
    title: str
    tag: str
    choose: Callable[[Any], None] | None = None
    entries: Sequence[Choice] = factory(default_factory=list)
    footer: Hints = factory(
        default_factory=lambda: [("Enter", "choose"), ("/", "filter"), ("Esc", "back")]
    )
    index: int = 0
    message: str = "No matches"
    subtitle: str = ""
    field: Field | None = None
    filtered: bool = True
    placeholder: str = "Filter"
    body: str = ""
    prompt: bool = False
    actions: dict[str, Callable] = factory(default_factory=dict)
    selected: int = 0
    page_size: int = 1
    limit: int = 0
    parent: Panel | None = None
    preview: Callable[[Any], Excerpt] | None = None
    reference: Excerpt | None = None
    first: int | None = None
    last_index: int | None = None
    expanded: bool = False
    progress: float | None = None

    def options(self) -> Sequence[Choice]:
        if self.filtered and self.field and self.field.value.strip():
            q = self.field.value
            if (
                self.tag == "toc"
                and (n := re.fullmatch(r"(?:chapter\s*)?(\d{1,8})", q.strip(), re.IGNORECASE))
                and any(e.chapter is not None for e in self.entries)
            ):
                return [e for e in self.entries if e.chapter == int(n[1])]
            options = [
                e
                for e in self.entries
                if matches(
                    q,
                    f"{e.label} {e.detail} {e.keywords} {'' if self.tag == 'toc' and e.right.endswith('%') else e.right}",
                )
            ]
            if self.tag == "commands":
                # "note" should find Add note before notes and footnote.
                query = q.strip().casefold()

                def rank(entry):
                    label = entry.label.casefold()
                    words = re.findall(r"\w+", label)
                    return (
                        query not in words,
                        not any(word.startswith(query) for word in words),
                        not label.startswith(query),
                    )

                options.sort(key=rank)
            return options
        return self.entries

    def current(self) -> Any:
        options = self.options()
        if options:
            return options[max(0, min(len(options) - 1, self.index))].value
        return None

    def move(self, delta: int):
        self.index = min(self.limit, max(0, self.index + delta))

    def draw(self, out: Screen):
        if self.prompt:
            editor = Editor(self, out)
            editor.draw(out, (out.h - editor.height) // 2)
            return
        width = min(78, out.w - (6 if out.w >= 60 else 2))
        if self.tag in SMALL_MENUS or self.tag in {"commands", "confirm", "message"}:
            width = min(width, 64)
        if self.tag == "welcome":
            width = min(width, 52)
        left = (out.w - width) // 2
        top = 2 if out.h >= 24 else 1 if out.h >= 13 else 0
        bottom = out.h - 2 if out.h >= 16 else out.h - 1
        options = self.options()
        if self.tag == "welcome":
            top = max(0, (out.h - 10) // 2)
            bottom = min(bottom, top + len(options) * 3 + 3)
        elif self.tag == "confirm" and out.h > 12:
            height = min(out.h - 2, 8 + len(list(wrap(Block(self.message), 0, 0, width))))
            top = (out.h - height) // 2
            bottom = out.h - top - 1
        elif (
            self.tag in SMALL_MENUS
            and not self.field
            and not any(o.detail for o in options)
            and out.h > len(options) + 7
        ):
            top = (out.h - len(options) - 5) // 2
            bottom = top + len(options) + 3
        y = top
        right = self.subtitle
        if not right and not self.body and options and self.tag != "welcome":
            right = f"{min(len(options), self.index + 1)} / {len(options)}"
        if cells(right) > width // 2:
            right = cut(clean(right), width // 2, "…")
        out.put(y, left, self.title, "bold", width - cells(right) - 1, shorten=True)
        out.put(y, left + width - cells(right), right, "muted")
        y += 2 if out.h >= 16 else 1
        if self.field is not None:
            out.put(y, left, "/ ", "accent")
            self.field.draw(out, y, left + 2, width - 2, self.placeholder)
            y += 2 if out.h >= 16 else 1
        if self.tag == "confirm":
            for line in wrap(Block(self.message), 0, 0, width):
                if y >= bottom - 2:
                    break
                out.put(y, left, line.text)
                y += 1
            if y < bottom - 2:
                y += 1
        if self.body:
            rows = list(wrap(Block(self.body), 0, 0, width))
            self.page_size = max(1, bottom - y)
            self.limit = max(0, len(rows) - self.page_size)
            self.move(0)
            for line in rows[self.index : self.index + self.page_size]:
                out.put(y, left, line.text)
                y += 1
            if self.limit and out.h >= 16 and width > 44:
                indicator = f"{self.index + 1}–{self.index + self.page_size} of {len(rows)}"
                out.put(bottom, left + width - len(indicator), indicator, "muted")
        elif options:
            detail = (
                self.tag not in {"search", "switch"}
                and out.h >= 15
                and any(e.detail for e in options)
            )
            stride = 3 if detail and self.tag == "welcome" else 2 if detail else 1
            preview = self.preview and out.h >= 20
            extra = min(7, out.h // 4) if preview else 0
            gap = int(out.h >= 16 and self.tag not in {"welcome", "confirm"})
            self.page_size = max(1, (bottom - y - extra - gap) // stride)
            self.limit = len(options) - 1
            self.move(0)
            # Start near the current chapter or match. Keep the list still
            # while the focus moves inside the viewport.
            if self.first is None:
                self.first = max(0, self.index - self.page_size // 3)
            start = min(self.first, self.index, max(0, len(options) - self.page_size))
            start = max(start, self.index - self.page_size + 1)
            if self.last_index != self.index:
                self.first, self.last_index = start, self.index
            for i in range(start, min(len(options), start + self.page_size)):
                e = options[i]
                focus = i == self.index
                right = cut(clean(e.right), width // 3, "…")
                origin = left + 2 + min(width // 5, 2 * e.level)
                space = left + width - origin - cells(right) - (2 if right else 0)
                if focus:
                    out.put(y, left, "›", "bold accent")
                e.draw_label(out, y, origin, space, focus)
                if right:
                    out.put(y, left + width - cells(right), right, "accent" if focus else "muted")
                out.target(y, left, width, ("choice", i))
                if detail:
                    out.put(y + 1, origin, e.detail, "muted", left + width - origin, shorten=True)
                    out.target(y + 1, left, width, ("choice", i))
                y += stride
            if preview:
                excerpt = self.preview(options[self.index].value)
                excerpt.draw(out, y + 1, left + 2, width - 2, extra - 2)
        else:
            message = self.message
            if self.field and self.filtered and self.field.value.strip():
                message = "No matches"
            for line in wrap(Block(message), 0, 0, width):
                if y >= bottom:
                    break
                out.put(y, left, line.text, "muted")
                y += 1
        footer = self.footer
        if self.field and self.filtered and self.tag != "commands":
            footer = [("Enter", "choose"), ("↑ ↓", "select"), ("Esc", "clear")]
            if self.tag == "marks":
                footer = [("Enter", "go"), ("Tab", "actions"), ("Esc", "clear")]
                if width < 31:
                    footer = [("Tab", "actions"), ("Esc", "clear")]
        hints(out, left, width, footer, bottom)

    def find_bar(self, out: Screen, measure: int, *, native=False):
        """Edit a query on the page. Tab switches to the complete result list."""
        width = min(max(48, measure), out.w - 4)
        left = (out.w - width) // 2
        count = len(self.entries)
        typed = bool(self.field.value.strip())
        self.limit = max(0, count - 1)
        self.page_size = max(1, out.h // 2)
        self.move(0)
        out.targets.clear()
        y = out.h - 1
        out.clear_row(y)
        if native:
            # Match the one-row page indicator. Changing the field mustn't
            # rescale the page or delete an overlapping Kitty placement.
            status = self.message if typed else "Esc back"
            if count:
                status = f"{self.index + 1} / {count}"
                if width >= 46:
                    status = f"{self.entries[self.index].right}   {status}   Tab list"
            status = cut(status, max(1, width - 14), "…")
        elif count:
            hints(
                out,
                left,
                width,
                [
                    ("Enter", "read"),
                    ("↑ ↓", "match"),
                    ("Tab", "list"),
                    self.footer[2],
                    ("Esc", "back"),
                ],
            )
            status = f"{self.index + 1} / {count}"
            label = self.entries[self.index].right
            if label and cells(label + status) + 18 <= width:
                status = label + "   " + status
            y -= 1
            out.clear_row(y)
        elif typed:
            status = ""
            out.put(y, left, self.message, "muted", width, shorten=True)
            y -= 1
            out.clear_row(y)
        else:
            status = " ".join(self.footer[2]) + "   Esc back" if width >= 48 else ""
        if not native and (count or typed):
            out.clear_row(y - 1)
        marker = "/ " if self.title == "Find in book" else ".* "
        start = out.put(y, left, marker, "bold accent", action=("key", "c-r"))
        space = width - (start - left) - (cells(status) + 2 if status else 0)
        self.field.draw(out, y, start, space, self.placeholder if count else self.title)
        if status:
            x = left + width - cells(status)
            if native and not count:
                out.put(y, x, status, "muted")
            elif count:
                out.put(y, x, status, "muted", action=("key", "tab"))
            else:
                hints(out, x, cells(status), [self.footer[2], ("Esc", "back")])


def _heading(out, y, left, width, title, controls):
    gap = 2 if width >= 35 else 1
    end = left + width - sum(cells(label) for label, _ in controls)
    end -= gap * max(0, len(controls) - 1)
    x = out.put(y, left, title, "bold", end - left - 1, shorten=True)
    if end - x > 5:
        out.put(y, x + 2, "─" * (end - x - 4), "muted")
    for label, key in controls:
        action = ("key", key) if key else None
        end = out.put(y, end, label, "muted", action=action) + gap


class Editor:
    """One word-wrapped prompt for composing and revisiting notes."""

    def __init__(self, panel: Panel, out: Screen, *, inline=False):
        self.panel = panel
        # At the default measure, a selected line and its quote
        # marker fit without pushing the final word onto a line of its own.
        self.width = min(70, out.w - 4)
        self.gap = int(out.h >= 18)
        # Keep a cell for the cursor after a line that fits exactly.
        self.rows, self.caret = panel.field.wrapped(self.width - 3)
        quote = (
            [row.text for row in wrap(Block(panel.body), 0, 0, self.width - 2)]
            if panel.body
            else []
        )
        self.quote = quote[: min(3, out.h // 6)]
        if len(quote) > len(self.quote):
            self.quote[-1] = _excerpt_end(self.quote[-1], self.width - 2)
        self.seek = panel.progress is not None and out.h >= 10
        overhead = 2 + len(self.quote) + self.gap * 2 + self.seek
        available = out.h // 3 if inline else out.h - overhead - self.gap * 2
        self.count = min(len(self.rows), max(1, available))
        self.height = overhead + self.count
        # Stay still while the caret moves within the visible lines.
        panel.first = max(
            self.caret + 1 - self.count,
            min(panel.first or 0, self.caret, len(self.rows) - self.count),
        )

    def draw(self, out, top):
        panel, width = self.panel, self.width
        left = (out.w - width) // 2
        first = panel.first
        controls = []
        if len(self.rows) > self.count:
            controls = [(f"{self.caret + 1}/{len(self.rows)}", None)]
        elif self.seek:
            controls = [(f"{round(panel.progress * 100)}%", None)]
        if self.seek:
            label = controls[0][0]
            out.put(top, left, panel.title, "bold", width - cells(label) - 1)
            out.put(top, left + width - cells(label), label, "muted")
        else:
            _heading(out, top, left, width, panel.title, controls)
        y = top + 1
        if self.seek:
            here = round(panel.progress * (width - 1))
            out.put(y, left, "━" * here + "●", "accent")
            out.put(y, left + here + 1, "─" * (width - here - 1), "muted")
            for index in range(width):
                out.target(y, left + index, 1, ("seek", index / (width - 1)))
            y += 1
        for line in self.quote:
            out.put(y, left, "│", "muted")
            out.put(y, left + 2, line, "italic")
            y += 1
        y += self.gap
        field = panel.field
        for i in range(first, first + self.count):
            row = self.rows[i]
            if i == first:
                out.put(y, left, "›", "accent bold")
            if field.value:
                out.put(y, left + 2, row.text)
            else:
                out.put(y, left + 2, panel.placeholder, "muted", width - 2, shorten=True)
            field.targets(out, y, left + 2, width - 2, row.pos.offset, row.text)
            if i == self.caret:
                out.cursor = y, left + 2 + cells(row.text[: field.cursor - row.pos.offset])
            y += 1
        hints(out, left, width, panel.footer, y + self.gap)


def reading_panel(out: Screen, panel: Panel, measure: int):
    """Keep a slice of the actual page beside transient reading controls.

    Cropping the rendered rows leaves the reader's page, selection and jump
    history untouched. The visible lines always include the note reference.
    """
    width = min(max(44, measure), out.w - 4)
    left = (out.w - width) // 2
    spaced = int(out.h >= 18)
    options = panel.options()
    anchor = next(
        (
            t.y
            for t in out.targets
            if t.action[0] == "link" and t.action[1].href == panel.placeholder
        ),
        None,
    )
    original_footer = out.lines[-1].copy()
    controls = []
    is_note = panel.tag == "footnote"
    is_settings = panel.tag == "settings"
    if is_note:
        lines = list(wrap(Block(panel.body), 0, 0, width))
        count = min(len(lines), max(2, out.h // 2 - 2))
        panel.page_size = count
        panel.limit = len(lines) - count
        panel.move(0)
        if panel.limit:
            span = f"{panel.index + 1}–{panel.index + count}"
            if width >= 35:
                controls.append((f"{span} of {len(lines)}", None))
            elif width >= 24:
                controls.append((f"{span}/{len(lines)}", None))
            controls.extend([("↑", "up"), ("↓", "down")])
        controls.append(("Esc" if width < 35 else "Esc back", "escape"))
        height = 1 + count + spaced
    elif panel.prompt:
        editor = Editor(panel, out, inline=True)
        height = editor.height
    else:
        count = min(len(options), max(2, out.h // 4 - 1))
        height = 2 + count + spaced * 2
        panel.page_size, panel.limit = count, len(options) - 1
        panel.move(0)
        if is_settings or count < len(options):
            controls.append((f"{panel.index + 1} / {len(options)}", None))

    top = out.h - height
    if top < 3:
        for y in range(out.h):
            out.clear_row(y)
        panel.draw(out)
        return

    context_end = top - 1
    if not is_settings and not is_note:
        anchor = next(
            (
                y
                for y, row in enumerate(out.lines)
                if any("selected" in p.style or "hit" in p.style for p in row)
            ),
            0,
        )
    # Scroll the view just enough to keep the active passage visible.
    if is_note and anchor is None and panel.reference:
        # A narrower window can push the link onto a different page. Keep a
        # local excerpt while the note is open without moving the bookmark.
        for y in range(context_end):
            out.clear_row(y)
        panel.reference.draw(out, 0, left, width, context_end - 1)
    shift = max(0, (anchor or 0) + 1 - context_end)
    if shift:
        # Start at a paragraph break if one is nearby. A full page of prose
        # may have no break at all. Keep the last reference in view and never
        # shrink the screen by slicing past the final row.
        limit = min(out.h - context_end, anchor - 3)
        for y in range(shift, limit):
            if not out.lines[y]:
                shift = y + 1
                break
            if not out.lines[y - 1]:
                break
        # clear_row mutates its list, so a shifted row must have its own list.
        out.lines[:context_end] = [row.copy() for row in out.lines[shift : shift + context_end]]
        out.graphics.clear()
    for y in range(context_end, out.h):
        out.clear_row(y)
    out.targets.clear()
    if is_settings and out.h > 15:
        out.clear_row(top - 2)
        out.lines[top - 2] = original_footer
    if not panel.prompt or panel.field.value == panel.field.initial:
        for y in range(top):
            out.target(y, 0, out.w, ("key", "escape"))

    if panel.prompt:
        editor.draw(out, top)
        return

    right = left + width
    _heading(out, top, left, width, panel.title, controls)
    y = top + 1
    if is_note:
        for line in lines[panel.index : panel.index + count]:
            out.put(y, left, line.text, "italic")
            y += 1
        return
    y += spaced
    start = min(len(options) - count, max(0, panel.index - count // 2))
    for i in range(start, start + count):
        e = options[i]
        focus = panel.index == i
        style = "accent bold" if focus else ""
        if focus:
            out.put(y, left, "›", style)
        position = right - cells(e.right)
        out.put(y, left + 2, e.label, style, position - left - 3, shorten=True)
        out.put(y, position, e.right, style or "muted")
        out.target(y, left, width, ("choice", i))
        y += 1
    hints(out, left, width, panel.footer)
