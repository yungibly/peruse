"""Small reusable views. Nothing floats over text while you're reading."""

from __future__ import annotations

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
        x += gap


@dataclass
class Field:
    value: str = ""
    cursor: int = -1

    def __post_init__(self):
        if self.cursor < 0:
            self.cursor = len(self.value)

    def type(self, key: str, paste: str = "") -> bool:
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


@dataclass
class Choice:
    label: str
    value: Any = None
    detail: str = ""
    right: str = ""
    keywords: str = ""
    level: int = 0
    hit: tuple[int, int] | None = None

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
            before = "…" + tail(before, room - 1) if room else ""
        end = x + space
        style = "bold" if focus else ""
        x = out.put(y, x, before, style)
        x = out.put(y, x, word, "hit" if focus else "accent bold underline", end - x)
        out.put(y, x, after, style, end - x, shorten=True)


@dataclass
class Excerpt:
    title: str
    text: str
    match: tuple[int, int] | None = None

    def draw(self, out, y, x, width, height):
        out.put(y, x, self.title, "muted", width, shorten=True)
        a, b = self.match or (0, 0)
        rows = list(wrap(Block(self.text), 0, 0, width))
        hit = next((i for i, row in enumerate(rows) if row.end > a), 0)
        start = max(0, min(hit - 1, len(rows) - height))
        for row in rows[start : start + height]:
            y += 1
            if b <= row.pos.offset or a >= row.end:
                out.put(y, x, row.text)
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
    first: int | None = None
    last_index: int | None = None

    def options(self) -> Sequence[Choice]:
        if self.filtered and self.field and self.field.value.strip():
            q = self.field.value
            options = [
                e
                for e in self.entries
                if matches(q, f"{e.label} {e.detail} {e.keywords} {e.right}")
            ]
            if self.tag == "commands":
                options.sort(
                    key=lambda entry: not entry.label.casefold().startswith(q.strip().casefold())
                )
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
        width = min(78, out.w - (6 if out.w >= 60 else 2))
        if self.tag in SMALL_MENUS or self.tag in {"commands", "confirm", "prompt", "message"}:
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
        elif self.tag in {"confirm", "prompt"} and out.h > 12:
            text = self.message if self.tag == "confirm" else self.body
            height = min(out.h - 2, 8 + len(list(wrap(Block(text), 0, 0, width))))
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
        if not right and not self.prompt and not self.body and options and self.tag != "welcome":
            right = f"{min(len(options), self.index + 1)} / {len(options)}"
        if cells(right) > width // 2:
            right = cut(clean(right), width // 2, "…")
        out.put(y, left, self.title, "bold", width - cells(right) - 1, shorten=True)
        out.put(y, left + width - cells(right), right, "muted")
        y += 2 if out.h >= 16 else 1
        if self.field is not None:
            out.put(y, left, "› ", "accent")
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
            detail = self.tag != "search" and out.h >= 15 and any(e.detail for e in options)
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
        elif not self.prompt:
            for line in wrap(Block(self.message), 0, 0, width):
                if y >= bottom:
                    break
                out.put(y, left, line.text, "muted")
                y += 1
        footer = self.footer
        if self.field and self.filtered and not self.prompt and self.tag != "commands":
            footer = [("Enter", "choose"), ("↑ ↓", "select"), ("Esc", "clear")]
        hints(out, left, width, footer, bottom)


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
        0,
    )
    original_footer = out.lines[-1].copy()
    title_right = ""
    is_note = panel.tag == "footnote"
    is_settings = panel.tag == "settings"
    if is_note:
        lines = list(wrap(Block(panel.body), 0, 0, width))
        count = min(len(lines), max(2, out.h // 2 - 2))
        panel.page_size = count
        panel.limit = len(lines) - count
        panel.move(0)
        title_right = "Esc back"
        if panel.limit and width >= 35:
            title_right = (
                f"{panel.index + 1}–{panel.index + count} of {len(lines)}   ↑ ↓   Esc back"
            )
        height = 1 + count + spaced
    elif panel.prompt:
        rows = list(wrap(Block(panel.field.value or " ", "pre"), 0, 0, width))
        caret = next(
            (i for i, row in enumerate(rows) if panel.field.cursor < row.end), len(rows) - 1
        )
        if rows and cells(rows[caret].text) == width - 2 and panel.field.cursor == rows[caret].end:
            rows.append(Row(Position(0, 0, panel.field.cursor), ""))
            caret += 1
        quote = list(wrap(Block(panel.body), 0, 0, width - 2)) if panel.body else []
        quote = quote[: min(3, out.h // 6)]
        count = min(len(rows), max(1, out.h // 3))
        height = 2 + len(quote) + count + spaced * 2
    else:
        count = min(len(options), max(2, out.h // 4 - 1))
        height = 2 + count + spaced * 2
        panel.page_size, panel.limit = count, len(options) - 1
        panel.move(0)
        if is_settings:
            title_right = f"{panel.index + 1} / {len(options)}"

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
    shift = max(0, anchor + 1 - context_end)
    if shift:
        while shift < min(top, anchor - 3) and out.lines[shift] and out.lines[shift - 1]:
            shift += 1
        # clear_row mutates its list, so a shifted row must have its own list.
        out.lines[:context_end] = [row.copy() for row in out.lines[shift : shift + context_end]]
        out.graphics.clear()
    for y in range(context_end, out.h):
        out.clear_row(y)
    out.targets.clear()
    if is_settings and out.h > 15:
        out.clear_row(top - 2)
        out.lines[top - 2] = original_footer
    for y in range(top):
        out.target(y, 0, out.w, ("key", "escape"))

    right = left + width
    end = right - cells(title_right)
    x = out.put(top, left, panel.title, "bold", end - left - 1, shorten=True)
    if end - x > 5:
        out.put(top, x + 2, "─" * (end - x - 4), "muted")
    out.put(top, end, title_right, "muted", action=("key", "escape") if is_note else None)
    y = top + 1
    if is_note:
        for line in lines[panel.index : panel.index + count]:
            out.put(y, left, line.text, "italic")
            y += 1
        return
    if panel.prompt:
        for row in quote:
            out.put(y, left, "│", "muted")
            out.put(y, left + 2, row.text, "italic", width - 2)
            y += 1
        y += spaced
        start = max(0, caret + 1 - count)
        field = panel.field
        for i in range(start, start + count):
            row = rows[i]
            if i == start:
                out.put(y, left, "›", "accent bold")
            if field.value:
                out.put(y, left + 2, row.text)
            else:
                out.put(y, left + 2, panel.placeholder, "muted", width - 2, shorten=True)
            field.targets(
                out, y, left + 2, width - 2, row.pos.offset, row.text if field.value else ""
            )
            if i == caret:
                out.cursor = y, left + 2 + cells(row.text[: field.cursor - row.pos.offset])
            y += 1
    else:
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
