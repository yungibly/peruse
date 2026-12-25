"""A cell-based, diffed screen. Only the terminal adapter writes escape sequences."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .layout import cells, clean, cut

ESC = "\x1b["
RESET = ESC + "0m"
# foreground, background, accent, muted, selection, marker
THEMES = {
    "Terminal": (None, None, 30, None, None, 179),
    "Dusk": (253, 235, 115, 245, 23, 222),
    "Paper": (237, 230, 24, 243, 152, 130),
    "Midnight": (252, 233, 110, 245, 24, 222),
}


@lru_cache(maxsize=512)
def ansi(style: str, theme: str, plain: bool) -> str:
    fg, bg, accent, muted, selection, marker = THEMES[theme]
    flags = style.split()
    codes = ["0"]
    if "muted" in flags:
        if muted is None or plain:
            codes.append("2")
        else:
            fg = muted
    if "accent" in flags or "link" in flags:
        fg = accent
    if "mark" in flags:
        fg = marker if bg is not None else accent
        codes.append("4")
    if "selected" in flags or "hit" in flags:
        if selection is None or plain:
            codes.append("7")
            fg = None
        else:
            fg, bg = THEMES[theme][0], selection
    for token, code in (
        ("bold", "1"),
        ("italic", "3"),
        ("link", "4"),
        ("strike", "9"),
        ("underline", "4"),
    ):
        if token in flags:
            codes.append(code)
    if not plain:
        if fg is not None:
            codes.append(f"38;5;{fg}")
        if bg is not None:
            codes.append(f"48;5;{bg}")
    return ESC + ";".join(codes) + "m"


@dataclass(slots=True)
class Piece:
    x: int
    text: str
    style: str
    width: int
    raw: bool = False


@dataclass(slots=True)
class Target:
    y: int
    x: int
    width: int
    action: Any


class Screen:
    def __init__(self, w: int, h: int, theme: str = "Terminal", plain: bool = False):
        self.w, self.h = w, h
        self.theme = theme if theme in THEMES and not plain else "Terminal"
        self.plain = plain
        self.lines: list[list[Piece]] = [[] for _ in range(h)]
        self.targets: list[Target] = []
        self.graphic: str = ""
        self.cursor: tuple[int, int] | None = None

    def put(
        self,
        y: int,
        x: int,
        text: str,
        style: str = "",
        limit: int | None = None,
        action=None,
        *,
        shorten=False,
    ) -> int:
        if y < 0 or y >= self.h or x < 0 or x >= self.w:
            return x
        available = self.w - x
        if limit is not None:
            available = min(limit, available)
        text = cut(clean(text), available, "…" if shorten else "")
        size = cells(text)
        if size > 0:
            self.lines[y].append(Piece(x, text, style, size))
            if action is not None:
                self.target(y, x, size, action)
        return x + size

    def centered(self, y: int, text: str, style: str = "", action=None):
        self.put(y, max(0, (self.w - cells(clean(text))) // 2), text, style, action=action)

    def target(self, y: int, x: int, width: int, action):
        self.targets.append(Target(y, x, width, action))

    def clicked(self, y: int, x: int):
        return next(
            (t.action for t in reversed(self.targets) if t.y == y and t.x <= x < t.x + t.width),
            None,
        )

    def clear_row(self, y: int):
        self.lines[y].clear()
        self.targets = [t for t in self.targets if t.y != y]

    def render(self, y: int) -> str:
        base = ansi("", self.theme, self.plain)
        parts = [base]
        pos = 0
        for p in sorted(self.lines[y], key=lambda p: p.x):
            if p.x < pos:
                continue
            if p.x > pos:
                parts.extend((base, " " * (p.x - pos)))
            if p.raw:
                parts.extend((p.text, base))
            else:
                parts.extend((ansi(p.style, self.theme, self.plain), p.text))
            pos = p.x + p.width
        parts.extend((base, ESC + "K" if pos < self.w else ""))
        return "".join(parts)

    def text(self) -> str:
        result = []
        for line in self.lines:
            s = ""
            for p in sorted(line, key=lambda p: p.x):
                s += " " * max(0, p.x - cells(s))
                s += "░" * p.width if p.raw else p.text
            result.append(s.rstrip())
        return "\n".join(result)


class Renderer:
    def __init__(self):
        self.old: list[str] = []
        self.size = None
        self.graphic = ""

    def diff(self, screen: Screen) -> str:
        clear = (screen.w, screen.h, screen.theme) != self.size
        graphic_changed = self.graphic != screen.graphic or clear
        chunks = [ESC + "?25l"]
        if self.graphic and graphic_changed:
            chunks.append(delete_graphic(self.graphic))
            clear = True
        self.size = (screen.w, screen.h, screen.theme)
        if clear:
            chunks.extend((ansi("", screen.theme, screen.plain), ESC + "2J"))
            self.old = []
        lines = [screen.render(i) for i in range(screen.h)]
        for i, line in enumerate(lines):
            if i >= len(self.old) or line != self.old[i]:
                chunks.extend((f"{ESC}{i + 1};1H", line))
        self.old = lines
        chunks.append(RESET)
        if screen.graphic and graphic_changed:
            chunks.append(screen.graphic)
        self.graphic = screen.graphic
        if screen.cursor:
            y, x = screen.cursor
            chunks.append(f"{ESC}{y + 1};{min(screen.w, x + 1)}H{ESC}?25h")
        return "".join(chunks)


def delete_graphic(graphic: str) -> str:
    return "\033_Ga=d,d=I,i=96371,q=2\033\\" if "\033_G" in graphic else ""
