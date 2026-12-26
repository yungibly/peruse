"""Negotiate image support without pausing startup or consuming user input."""

from __future__ import annotations

import os
import struct
from contextlib import contextmanager

import regex
from prompt_toolkit.keys import Keys

from .kitty import passthrough
from .screen import color_depth

PIXEL_PROTOCOLS = {"kitty", "iterm"}
_RGB = tuple[int, int, int]
_FALLBACK_CELL = (12, 24)
_PROBE_ID = 392761
# An APC query is never displayed. Its ID keeps replies separate from image IDs.
_QUERY = f"\x1b_Gi={_PROBE_ID},a=q,t=d,f=24,s=1,v=1;AAAA\x1b\\"
_REPLY = regex.compile(
    rf"\x1b_Gi={_PROBE_ID};(?P<result>[ -~]{{1,512}})\x1b\\"
    r"|\x1b\[6;(?P<h>\d{1,4});(?P<w>\d{1,4})t"
    r"|\x1b\](?P<slot>10|11);(?i:rgb:(?P<rgb>[a-f0-9]{1,4}(?:/[a-f0-9]{1,4}){2}))"
    r"(?:\x07|\x1b\\|\x9c)"
)
_active: Graphics | None = None


def protocol() -> str:
    requested = os.getenv("PERUSE_GRAPHICS", "auto").lower()
    if requested in {"ansi", "kitty", "iterm", "mono"}:
        return requested
    if "NO_COLOR" in os.environ:
        return "mono"
    if _active and _active.confirmed:
        return "kitty"
    if not (os.getenv("TMUX") or os.getenv("STY")):
        term = os.getenv("TERM", "").lower()
        program = os.getenv("TERM_PROGRAM", "").lower()
        if (
            os.getenv("KITTY_WINDOW_ID")
            or term in {"xterm-kitty", "xterm-ghostty", "wezterm"}
            or program in {"ghostty", "wezterm", "kitty"}
        ):
            return "kitty"
        if program == "iterm.app":
            return "iterm"
    return "ansi" if color_depth() else "mono"


def supports_images() -> bool:
    return protocol() in PIXEL_PROTOCOLS


def cell_size() -> tuple[int, int]:
    return (_active and _active.cell) or _FALLBACK_CELL


def terminal_colors() -> tuple[_RGB, _RGB] | None:
    """The terminal's foreground and background, or a neutral pair from COLORFGBG."""
    if _active and len(_active.colors) == 2:
        return _active.colors["10"], _active.colors["11"]
    # COLORFGBG may include a middle field. The last index hints at paper
    # brightness, but its exact RGB value depends on the user's palette.
    bg = os.getenv("COLORFGBG", "").rsplit(";", 1)[-1]
    if not regex.fullmatch("[0-9]{1,3}", bg) or int(bg) > 255:
        return None
    index = int(bg)
    if index < 16:
        light = index == 7 or index >= 9
    elif index < 232:
        red, rest = divmod(index - 16, 36)
        green, blue = divmod(rest, 6)
        light = 3 * red + 6 * green + blue >= 25
    else:
        light = index >= 244
    dark_ink, light_ink = (32, 34, 40), (248, 248, 246)
    return (dark_ink, light_ink) if light else (light_ink, dark_ink)


def _channel(digits: str) -> int:
    # X11 rgb: components may have one to four hex digits each.
    return round(255 * int(digits, 16) / (16 ** len(digits) - 1))


def _measured(fd: int) -> tuple[int, int] | None:
    """Use the pty's pixel size whenever available, including after font changes."""
    if os.name == "posix":
        import fcntl
        import termios

        try:
            size = fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8))
            rows, cols, px, py = struct.unpack("HHHH", size)
            if cols and rows:
                return _valid(round(px / cols), round(py / rows))
        except (OSError, ValueError):
            pass
    return None


def _valid(w, h):
    return (w, h) if 1 <= w <= 512 and 1 <= h <= 1024 else None


class Graphics:
    """One session's terminal capabilities, shared with the rendering workers."""

    def __init__(self):
        self.cell = None
        self.confirmed = False
        self.colors: dict[str, _RGB] = {}
        self._asked_colors = False
        self.pending = []
        self.retry_needed = False
        self._image_queries = self._size_queries = 0

    @contextmanager
    def active(self):
        global _active
        previous, _active = _active, self
        try:
            yield
        finally:
            _active = previous

    def probe(self, fd: int, *, first: bool) -> str:
        retry, self.retry_needed = self.retry_needed, False
        requested = os.getenv("PERUSE_GRAPHICS", "auto").lower()
        if requested in {"ansi", "mono"} or not color_depth() and not supports_images():
            return ""
        if os.getenv("STY") or os.getenv("TERM") == "linux":
            return ""
        measured = _measured(fd)
        if measured:
            self.cell = measured
        query = ""
        if (first or retry) and not supports_images():
            query += passthrough(_QUERY)
            self._image_queries += 1
            # A newly attached tmux client can drop passthrough during its
            # first redraw. The terminal loop schedules one nonblocking retry.
            self.retry_needed = first and bool(os.getenv("TMUX"))
        if not measured:
            query += passthrough("\x1b[16t")
            self._size_queries += 1
        return query

    def color_query(self) -> str:
        """Ask once, including when a later Kitty reply enabled graphics."""
        if (
            self._asked_colors
            or not color_depth()
            or not supports_images()
            or os.getenv("STY")
            or os.getenv("TERM") == "linux"
        ):
            return ""
        self._asked_colors = True
        # tmux answers OSC 10/11 itself. DCS passthrough would send the
        # queries to the host, whose replies tmux then consumes.
        return "\x1b]10;?\x1b\\\x1b]11;?\x1b\\"

    def keys(self, presses, *, flush=False):
        """A response may span reads or share one with typing. Paste is opaque."""
        for key in presses:
            waiting = (
                self._image_queries
                or self._size_queries
                or (self._asked_colors and len(self.colors) < 2)
            )
            if not self.pending and (key.key != Keys.Escape or not waiting):
                yield key
                continue
            if key.key == Keys.BracketedPaste:
                yield from self.pending
                self.pending.clear()
                yield key
                continue
            self.pending.append(key)
            data = "".join(k.data for k in self.pending)
            reply = _REPLY.fullmatch(data, partial=True)
            if reply and reply.partial:
                continue
            if reply and reply["result"] and self._image_queries:
                self._image_queries -= 1
                self.retry_needed = False
                self.confirmed |= reply["result"] == "OK"
                self.pending.clear()
                continue
            if reply and reply["w"] and self._size_queries:
                self._size_queries -= 1
                self.cell = _valid(int(reply["w"]), int(reply["h"])) or self.cell
                self.pending.clear()
                continue
            if reply and (slot := reply["slot"]) and self._asked_colors and slot not in self.colors:
                r, g, b = reply["rgb"].split("/")
                self.colors[slot] = _channel(r), _channel(g), _channel(b)
                self.pending.clear()
                continue
            # An ordinary Escape just before a reply belongs to the user.
            keep = key.key == Keys.Escape
            yield from self.pending[:-1] if keep else self.pending
            self.pending = [key] if keep else []
        if flush and self.pending:
            yield from self.pending
            self.pending.clear()
