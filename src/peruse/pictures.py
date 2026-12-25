"""On-demand page and illustration display. No temporary files or external viewers."""

from __future__ import annotations

import base64
import io
import os
from dataclasses import dataclass
from functools import lru_cache, partial

from PIL import Image, ImageOps

from .model import Book, BookError
from .screen import Piece, Screen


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
    return "ansi"


@dataclass
class Picture:
    index: int
    key: str = ""
    zoom: float = 1.0
    x: float = 0.5
    y: float = 0.5

    def adjust(self, key: str):
        if key in {"+", "=", "-"}:
            self.zoom = min(8.0, max(1.0, self.zoom * (1.4 if key != "-" else 1 / 1.4)))
        elif key == "0":
            self.zoom, self.x, self.y = 1, 0.5, 0.5
        elif key in {"left", "h", "right", "l"}:
            self.x = min(1, max(0, self.x + (-0.13 if key in {"h", "left"} else 0.13)))
        elif key in {"up", "k", "down", "j"}:
            self.y = min(1, max(0, self.y + (-0.13 if key in {"k", "up"} else 0.13)))


def _graphics(image: Image.Image, method: str, x: int, y: int, width: int, height: int) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG", compress_level=2)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    head = f"\033[{y + 1};{x + 1}H"
    if method == "iterm":
        return head + f"\033]1337;File=inline=1;width={width};height={height}:{data}\a"
    parts = [head]
    for start in range(0, len(data), 4096):
        params = f"a=T,f=100,i=96371,c={width},r={height},C=1,q=2," if not start else ""
        more = int(start + 4096 < len(data))
        parts.append(f"\033_G{params}m={more};{data[start : start + 4096]}\033\\")
    return "".join(parts)


def _blocks(image: Image.Image, method: str) -> list[str]:
    w, h = image.size
    if method == "mono":
        ramp = "@%#*+=-:. "
        gray = image.resize((w, max(1, h // 2))).convert("L")
        return [
            "".join(ramp[gray.getpixel((x, y)) * len(ramp) // 256] for x in range(w))
            for y in range(gray.height)
        ]
    pixels = image.load()
    rows = []
    for y in range(0, h - 1, 2):
        row = []
        last = None
        for x in range(w):
            color = pixels[x, y] + pixels[x, y + 1]
            if color != last:
                r, g, b, u, v, w2 = color
                row.append(f"\033[38;2;{r};{g};{b};48;2;{u};{v};{w2}m")
                last = color
            row.append("▀")
        rows.append("".join(row))
    return rows


class Viewer:
    """Cache a decoded page and one fitted rendering, including its pixel protocol."""

    def __init__(self, book: Book):
        self.book = book
        self.key = self.view = None
        self.image: Image.Image | None = None
        self.preview = lru_cache(maxsize=24)(partial(self._preview, book.image))

    @staticmethod
    def _preview(fetch, key: str, w: int, h: int, mono: bool) -> tuple[int, list[str]]:
        """Bound cache memory by retaining only cell art, never the decoded original."""
        if not fetch:
            return 0, []
        try:
            image = fetch(key)
            image = image.convert("RGBA")
            image.thumbnail((w, h * 2), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (image.width, image.height + image.height % 2), "white")
            canvas.paste(image, mask=image.getchannel("A"))
            return image.width, _blocks(canvas, "mono" if mono else "ansi")
        except (BookError, OSError, ValueError, KeyError):
            # The actionable diagnostic is available by opening the illustration.
            return 0, []

    def thumbnail(self, out: Screen, key: str, x: int, y: int, w: int, h: int, action):
        width, rows = self.preview(key, min(w, 54), h, out.plain or protocol() == "mono")
        left = x + (w - width) // 2
        for i, text in enumerate(rows):
            line = y - len(rows) + i
            out.lines[line].append(Piece(left, text, "", width, raw=True))
            out.target(line, left, width, action)

    def draw(self, out: Screen, picture: Picture):
        method = protocol()
        w, h = max(1, out.w - 2), max(1, out.h - 2)
        # Character art needs only two vertical samples per cell. Re-render
        # more detail for deep zoom or when using a pixel graphics protocol.
        target = (
            max(384, int(w * picture.zoom * 2)) if method in {"ansi", "mono"} else max(1400, w * 12)
        )
        key = picture.index, picture.key, min(3600, target) if not picture.key else 0
        if self.key != key:
            if picture.key and self.book.image:
                image = self.book.image(picture.key)
            elif self.book.page:
                image = self.book.page(picture.index, key[2])
            else:
                raise BookError("No image available here.")
            image = ImageOps.exif_transpose(image)
            if image.mode in {"RGBA", "LA", "P"}:
                alpha = image.convert("RGBA")
                image = Image.new("RGB", image.size, "white")
                image.paste(alpha, mask=alpha.getchannel("A"))
            self.image = image.convert("RGB")
            self.key, self.view = key, None

        tag = (w, h, method, picture.zoom, picture.x, picture.y)
        if tag != self.view:
            assert self.image is not None
            image = self.image
            scale = min(w / image.width, 2 * h / image.height) * picture.zoom
            cw, ch = (
                max(1, min(image.width, int(w / scale))),
                max(1, min(image.height, int(2 * h / scale))),
            )
            left = int((image.width - cw) * picture.x)
            top = int((image.height - ch) * picture.y)
            crop = image.crop((left, top, left + cw, top + ch))
            width = min(w, max(1, round(cw * scale)))
            height = min(h, max(1, round(ch * scale / 2)))
            self.x, self.y, self.width = (out.w - width) // 2, (out.h - height - 1) // 2, width
            self.graphic = ""
            self.rows = []
            if method in {"kitty", "iterm"}:
                crop.thumbnail((width * 14, height * 28))
                self.graphic = _graphics(crop, method, self.x, self.y, width, height)
            else:
                sample = crop.resize((width, 2 * height), Image.Resampling.LANCZOS)
                self.rows = _blocks(sample, method)
            self.view = tag
        out.graphic = self.graphic
        for i, text in enumerate(self.rows):
            out.lines[self.y + i].append(Piece(self.x, text, "", self.width, raw=True))
