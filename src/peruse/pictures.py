"""On-demand page and illustration display. No temporary files or external viewers."""

from __future__ import annotations

import base64
import io
import os
from dataclasses import dataclass
from functools import lru_cache, partial
from itertools import product

from PIL import Image, ImageOps

from .model import Book, BookError
from .screen import Graphic, Piece, Screen, color_depth

PIXEL_PROTOCOLS = {"kitty", "iterm"}


def protocol() -> str:
    requested = os.getenv("PERUSE_GRAPHICS", "auto").lower()
    if requested in {"ansi", "kitty", "iterm", "mono"}:
        return requested
    if "NO_COLOR" in os.environ:
        return "mono"
    if not (os.getenv("TMUX") or os.getenv("STY")):
        if (
            os.getenv("KITTY_WINDOW_ID")
            or os.getenv("TERM") in {"xterm-kitty", "xterm-ghostty"}
            or os.getenv("TERM_PROGRAM") in {"ghostty", "WezTerm"}
        ):
            return "kitty"
        if os.getenv("TERM_PROGRAM") == "iTerm.app":
            return "iterm"
    return "ansi" if color_depth() else "mono"


def supports_images() -> bool:
    return protocol() in PIXEL_PROTOCOLS


@dataclass
class Picture:
    index: int
    key: str = ""
    zoom: float = 1.0
    x: float = 0.5
    y: float = 0.5
    fits_width: bool = False
    step_x: float = 0.2
    step_y: float = 0.2

    def adjust(self, key: str):
        if key == "w" and not self.fits_width:
            self.fits_width, self.x, self.y = True, 0.5, 0.0
        elif key in {"0", "w"}:
            self.fits_width, self.zoom, self.x, self.y = False, 1, 0.5, 0.5
        elif key in {"+", "=", "-"}:
            if key != "-" and self.zoom >= 8:
                return
            self.fits_width = False
            if key == "-":
                self.zoom = max(1, self.zoom / 1.4)
            else:
                self.zoom = min(8, self.zoom * 1.4)
            if self.zoom <= 1 + 1e-6:
                self.adjust("0")
        elif key in {"left", "h", "right", "l"}:
            delta = -self.step_x if key in {"h", "left"} else self.step_x
            self.x = min(1, max(0, self.x + delta))
        elif key in {"up", "k", "down", "j"}:
            delta = -self.step_y if key in {"k", "up"} else self.step_y
            self.y = min(1, max(0, self.y + delta))


@lru_cache(maxsize=2)
def _palette(depth: int) -> Image.Image:
    """Approximate the terminal's base colors and the fixed xterm color cube."""
    colors = [
        tuple((255 if i & 8 else 170) if i & bit else 0 for bit in (1, 2, 4)) for i in range(16)
    ]
    colors[7], colors[8] = (192,) * 3, (100,) * 3
    if depth == 256:
        colors.extend(product((0, 95, 135, 175, 215, 255), repeat=3))
        colors.extend((v,) * 3 for v in range(8, 239, 10))
    palette = Image.new("P", (1, 1))
    palette.putpalette(bytes(v for color in colors for v in color))
    return palette


def _blocks(image: Image.Image, method: str) -> list[str]:
    w, h = image.size
    if method == "mono":
        # Pull faint linework out of the paper. Where the two halves differ
        # sharply, keep the edge instead of averaging it into a gray square.
        pixels = ImageOps.autocontrast(image.convert("L"), cutoff=2).load()
        rows = []
        for y in range(0, h, 2):
            row = []
            for x in range(w):
                a, b = pixels[x, y], pixels[x, y + 1]
                if abs(a - b) >= 110:
                    row.append("▀" if a < b else "▄")
                else:
                    row.append("█▓▒░ "[(a + b) * 5 // 512])
            rows.append("".join(row))
        return rows
    depth = color_depth()
    if depth in (16, 256):
        image = image.quantize(palette=_palette(depth), dither=Image.Dither.NONE)
    pixels = image.load()
    rows = []
    for y in range(0, h - 1, 2):
        row = []
        last = None
        for x in range(w):
            fg, bg = pixels[x, y], pixels[x, y + 1]
            if (fg, bg) != last:
                if depth == 16:
                    codes = (
                        f"{(90 if fg >= 8 else 30) + fg % 8};{(100 if bg >= 8 else 40) + bg % 8}"
                    )
                elif depth == 256:
                    codes = f"38;5;{fg};48;5;{bg}"
                else:
                    codes = "38;2;{};{};{};48;2;{};{};{}".format(*fg, *bg)
                row.append(f"\033[{codes}m")
                last = fg, bg
            row.append("▀")
        rows.append("".join(row))
    return rows


def _rgb(image: Image.Image) -> Image.Image:
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        result = Image.new("RGB", image.size, "white")
        result.paste(rgba, mask=rgba.getchannel("A"))
        return result
    return image if image.mode == "RGB" else image.convert("RGB")


@dataclass
class _Frame:
    width: int
    height: int
    method: str
    data: str
    rows: list[str]

    def place(self, out: Screen, x: int, y: int):
        if self.data:
            out.place(Graphic(x, y, self.width, self.height, self.method, self.data))
        for i, text in enumerate(self.rows):
            out.lines[y + i].append(Piece(x, text, "", self.width, raw=True))


def _render(image: Image.Image, method: str, width: int, height: int) -> _Frame:
    if method in PIXEL_PROTOCOLS:
        # Do not thumbnail in place. Some loaders reuse the source when the
        # reader opens the same illustration at full size.
        scale = min(width * 14 / image.width, height * 28 / image.height)
        if scale < 1:
            size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
            image = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=2)
        buf = io.BytesIO()
        _rgb(image).save(buf, format="PNG", compress_level=2)
        data = base64.b64encode(buf.getbuffer()).decode("ascii")
        return _Frame(width, height, method, data, [])
    sample = _rgb(image).resize((width, 2 * height), Image.Resampling.LANCZOS)
    return _Frame(width, height, method, "", _blocks(sample, method))


class Viewer:
    """Cache one decoded page, its current viewport and small inline previews."""

    def __init__(self, book: Book):
        self.book = book
        self.key = self.view = None
        self.image: Image.Image | None = None
        self.preview = lru_cache(maxsize=24)(partial(self._preview, book.image))

    @staticmethod
    def _preview(fetch, key: str, w: int, h: int, method: str) -> _Frame | None:
        if not fetch:
            return None
        try:
            image = fetch(key)
            scale = min(w / image.width, h * 2 / image.height)
            if method in PIXEL_PROTOCOLS:
                # Avoid blowing small ornaments up to fill the column.
                scale = min(scale, 1 / 10)
            return _render(
                image,
                method,
                max(1, round(image.width * scale)),
                max(1, round(image.height * scale / 2)),
            )
        except (BookError, OSError, ValueError, KeyError):
            # Opening the illustration gives the full diagnostic.
            return None

    def thumbnail(self, out: Screen, key: str, x: int, y: int, w: int, h: int, action):
        method = protocol()
        frame = self.preview(key, min(w, 54), h, method)
        if not frame:
            return
        left = x + (w - frame.width) // 2
        top = y - frame.height
        frame.place(out, left, top)
        for line in range(top, y):
            out.target(line, left, frame.width, action)

    @property
    def rows(self):
        return self.frame.rows

    def controls(self, picture: Picture, explicit: bool) -> list[tuple[str, str]]:
        pairs = []
        scan = not picture.key and not explicit
        pages = not picture.key and len(self.book.sections) > 1
        if scan and self.frame.method not in PIXEL_PROTOCOLS:
            pairs.append(("O", "read text"))
        if picture.fits_width or picture.zoom > 1:
            pairs.append(("0", "fit"))
            if self.can_pan_y:
                pairs.append(("↑ ↓", "pan"))
            if self.can_pan_x:
                pairs.append(("← →", "pan"))
            elif picture.fits_width and pages:
                pairs.append(("← →", "turn"))
        else:
            if self.can_fit_width:
                pairs.append(("w", "fit width"))
            pairs.append(("+", "zoom"))
            if picture.key:
                pairs.append(("Esc", "back"))
            elif explicit:
                pairs.append(("p", "text"))
            elif pages:
                pairs.append(("← →", "turn"))
        return pairs

    def draw(self, out: Screen, picture: Picture):
        method = protocol()
        w, h = max(1, out.w - 2), max(1, out.h - 1)
        # Render enough detail for the visible crop without repeatedly
        # decoding large scans on every movement or terminal resize.
        zoom = 1 if picture.fits_width else picture.zoom
        if method in PIXEL_PROTOCOLS:
            target = max(1400, int(w * 12 * max(1, zoom / 2)))
        else:
            target = max(384, int(w * zoom * 2))
        key = picture.index, picture.key, min(3600, target) if not picture.key else 0
        if self.key != key:
            if picture.key and self.book.image:
                image = self.book.image(picture.key)
            elif self.book.page:
                image = self.book.page(picture.index, key[2])
            else:
                raise BookError("No image available here.")
            ImageOps.exif_transpose(image, in_place=True)
            self.image = _rgb(image)
            self.key, self.view = key, None

        assert self.image is not None
        image = self.image
        fit = min(w / image.width, 2 * h / image.height)
        if picture.fits_width:
            picture.zoom = (w / image.width) / fit
        scale = fit * picture.zoom
        cw = max(1, min(image.width, round(w / scale)))
        ch = max(1, min(image.height, round(2 * h / scale)))
        self.can_pan_x, self.can_pan_y = cw < image.width, ch < image.height
        self.can_fit_width = fit < w / image.width
        # Proportional steps must never skip whole panels in a tall strip.
        picture.step_x = min(0.2, 0.3 * cw / max(1, image.width - cw))
        picture.step_y = min(0.2, 0.3 * ch / max(1, image.height - ch))
        left = round((image.width - cw) * picture.x)
        top = round((image.height - ch) * picture.y)
        tag = (w, h, method, left, top, cw, ch, scale)
        if tag != self.view:
            crop = image
            if self.can_pan_x or self.can_pan_y:
                crop = image.crop((left, top, left + cw, top + ch))
            width = min(w, max(1, round(cw * scale)))
            height = min(h, max(1, round(ch * scale / 2)))
            self.x, self.y = (out.w - width) // 2, (h - height) // 2
            self.frame = _render(crop, method, width, height)
            self.view = tag
        self.frame.place(out, self.x, self.y)
