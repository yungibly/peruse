"""Small reusable views. Nothing floats over text while you're reading."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from dataclasses import field as factory
from typing import Any

from .layout import cells, clean, clusters, cut, wrap
from .model import Block
from .screen import Screen

Hints = list[tuple[str, str]]


def hints(out: Screen, left: int, width: int, pairs: Hints, y: int | None = None):
    y = out.h - 1 if y is None else y
    x = left
    for key, desc in pairs:
        if x != left and x + cells(key) + 1 + cells(desc) > left + width:
            break
        start = x
        x = out.put(y, x, key, "accent bold", left + width - x)
        x = out.put(y, x, " " + desc, "muted", left + width - x)
        out.target(y, start, x - start, ("hint", key))
        x += 3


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
        prefix = self.value[: self.cursor]
        if cells(prefix) >= width:
            prefix = prefix[-max(1, width) :]
            while cells(prefix) >= max(1, width):
                prefix = prefix[1:]
        value = prefix + self.value[self.cursor :]
        out.put(y, x, value or placeholder, "" if value else "muted", width)
        out.cursor = y, x + cells(prefix)


@dataclass
class Choice:
    label: str
    value: Any = None
    detail: str = ""
    right: str = ""
    keywords: str = ""
    level: int = 0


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

    def options(self) -> Sequence[Choice]:
        if self.filtered and self.field and self.field.value.strip():
            q = self.field.value
            return [
                e
                for e in self.entries
                if matches(q, f"{e.label} {e.detail} {e.keywords} {e.right}")
            ]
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
        if self.tag == "welcome":
            width = min(width, 52)
        left = (out.w - width) // 2
        top = 2 if out.h >= 24 else 1 if out.h >= 13 else 0
        bottom = out.h - 2 if out.h >= 16 else out.h - 1
        options = self.options()
        if self.tag == "welcome":
            top = max(0, (out.h - 10) // 2)
            bottom = min(bottom, top + len(options) * 3 + 3)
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
            self.page_size = max(1, (bottom - y) // stride)
            self.limit = len(options) - 1
            self.move(0)
            start = min(
                max(0, len(options) - self.page_size), max(0, self.index - self.page_size // 2)
            )
            for i in range(start, min(len(options), start + self.page_size)):
                e = options[i]
                focus = i == self.index
                right = cut(clean(e.right), width // 3, "…")
                origin = left + 2 + min(width // 5, 2 * e.level)
                space = left + width - origin - cells(right) - (2 if right else 0)
                if focus:
                    out.put(y, left, "›", "bold accent")
                out.put(y, origin, e.label, "bold accent" if focus else "", space, shorten=True)
                if right:
                    out.put(y, left + width - cells(right), right, "accent" if focus else "muted")
                out.target(y, left, width, ("choice", i))
                if detail:
                    out.put(y + 1, origin, e.detail, "muted", left + width - origin, shorten=True)
                    out.target(y + 1, left, width, ("choice", i))
                y += stride
        elif not self.prompt:
            for line in wrap(Block(self.message), 0, 0, width):
                if y >= bottom:
                    break
                out.put(y, left, line.text, "muted")
                y += 1
        hints(out, left, width, self.footer, bottom)


def footnote(out: Screen, note: str, measure: int, href: str) -> bool:
    """Place a short note on the opposite edge from its reference."""
    width = min(measure, out.w - 4)
    lines = list(wrap(Block(note), 0, 0, width))
    if len(lines) + 3 > out.h // 2:
        return False
    anchor = next(
        (t.y for t in out.targets if t.action[0] == "link" and t.action[1].href == href), 0
    )
    top = 0 if anchor >= out.h // 2 else out.h - len(lines) - 3
    left = (out.w - width) // 2
    for y in range(top, top + len(lines) + 3):
        out.clear_row(y)
    heading = top + int(top > 0)
    out.put(heading, left, "Footnote", "accent bold")
    out.put(heading, left + width - 8, "Esc back", "muted", action=("key", "escape"))
    for i, line in enumerate(lines):
        out.put(heading + i + 1, left, line.text, "italic")
    out.targets = [t for t in out.targets if t.action == ("key", "escape")]
    return True
