"""A cell-based, diffed screen. Only the terminal adapter writes escape sequences."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from secrets import randbelow
from typing import Any

from . import kitty
from .layout import cells, clean, cut

ESC = "\x1b["
RESET = ESC + "0m"
# Give each Peruse process its own range, including panes sharing a terminal.
_FIRST_IMAGE = 0x1000_0000 + randbelow(0x6000_0000)


def color_depth() -> int:
    term = os.getenv("TERM", "").lower()
    if "NO_COLOR" in os.environ or term in {"dumb", "unknown", "vt100"}:
        return 0
    if os.getenv("COLORTERM", "").lower() in {"truecolor", "24bit"}:
        return 1 << 24
    if not term or term in {"xterm-kitty", "xterm-ghostty", "wezterm"} or "direct" in term:
        return 1 << 24
    return 256 if "256" in term else 16


# foreground, background, accent, muted, selection, marker
THEMES = {
    "Terminal": (None, None, 6, None, None, 179),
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
            # Respect the user's own cyan in the default theme. It follows
            # light/dark changes and also works in a 16-color terminal.
            codes.append(str(30 + fg) if fg < 8 else f"38;5;{fg}")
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


@dataclass(frozen=True, slots=True)
class Graphic:
    x: int
    y: int
    width: int
    height: int
    method: str
    data: str  # Base64 PNG. Kept separate from position for cached illustrations.
    source: tuple[int, int, int, int] | None = None  # x, y, width, height in source pixels

    def render(self, identifier: int) -> str:
        if self.method == "iterm":
            head = f"{ESC}{self.y + 1};{self.x + 1}H"
            size = f"width={self.width};height={self.height}"
            return head + f"\033]1337;File=inline=1;{size}:{self.data}\a"
        return kitty.display(self, identifier)


class Screen:
    def __init__(self, w: int, h: int, theme: str = "Terminal", plain: bool = False):
        self.w, self.h = w, h
        self.theme = theme if theme in THEMES and not plain and color_depth() > 16 else "Terminal"
        self.plain = plain
        self.lines: list[list[Piece]] = [[] for _ in range(h)]
        self.targets: list[Target] = []
        self.graphics: dict[int, Graphic] = {}
        self._next_image = _FIRST_IMAGE
        self.cursor: tuple[int, int] | None = None

    def place(self, graphic: Graphic):
        self.graphics[self._next_image] = graphic
        self._next_image += 1

    @property
    def graphic(self) -> str:
        placements = kitty.Kitty().diff(self.graphics, overlay=False, redraw=True, refresh=True)
        return placements + "".join(
            image.render(i) for i, image in self.graphics.items() if image.method == "iterm"
        )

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
        # A note or prompt can cover only part of an inline illustration.
        for i, image in list(self.graphics.items()):
            if image.y <= y < image.y + image.height:
                del self.graphics[i]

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
        self.graphics: dict[int, Graphic] = {}
        self.kitty = kitty.Kitty()

    def delete_graphics(self, keep: dict[int, Graphic] | None = None) -> str:
        return self.kitty.delete(keep)

    def diff(self, screen: Screen, *, overlay: bool = False) -> str:
        refresh = self.size is None  # initial paint or explicit Ctrl+L
        size = screen.w, screen.h, screen.theme
        redraw = size != self.size
        chunks = [ESC + "?25l"]
        # iTerm2 images are part of the cell grid. Kitty placements can be
        # removed independently, without clearing the whole screen on each pan.
        iterm = any(g.method == "iterm" for g in self.graphics.values())
        if iterm and self.graphics != screen.graphics:
            redraw = True
        self.size = size
        if redraw:
            # CSI 2 J can discard images. On resize repaint all text rows
            # and re-place the existing PNGs instead.
            if refresh or iterm or not self.kitty.images:
                chunks.extend((ansi("", screen.theme, screen.plain), ESC + "2J"))
            self.old = []
        lines = [screen.render(i) for i in range(screen.h)]
        for i, line in enumerate(lines):
            if i >= len(self.old) or line != self.old[i]:
                chunks.extend((f"{ESC}{i + 1};1H", line))
        chunks.append(RESET)
        commands = self.kitty.diff(screen.graphics, overlay=overlay, redraw=redraw, refresh=refresh)
        if commands:
            chunks.insert(0, ESC + "?2026h")
            chunks.append(commands)
        for i, image in screen.graphics.items():
            if image.method != "iterm":
                continue
            rows = slice(image.y, image.y + image.height)
            if redraw or self.graphics.get(i) != image or self.old[rows] != lines[rows]:
                chunks.append(image.render(i))
        self.old = lines
        self.graphics = screen.graphics.copy()
        if screen.cursor:
            y, x = screen.cursor
            chunks.append(f"{ESC}{y + 1};{min(screen.w, x + 1)}H{ESC}?25h")
        if commands:
            chunks.append(ESC + "?2026l")
        return "".join(chunks)
