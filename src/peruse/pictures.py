"""On-demand page and illustration display. No temporary files or external viewers."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from functools import lru_cache, partial
from itertools import product
from math import ceil, floor, sqrt

from PIL import Image, ImageOps

from . import graphics
from .graphics import PIXEL_PROTOCOLS, cell_size, protocol, supports_images
from .model import Book, BookError
from .paper import Paper, Rect, highlight, palette
from .screen import Graphic, Piece, Screen, color_depth

__all__ = [
    "MAX_ZOOM",
    "PIXEL_PROTOCOLS",
    "Picture",
    "Viewer",
    "prepare_thumbnail",
    "protocol",
    "supports_images",
]

MAX_ZOOM = 12
# Limit both memory on the terminal and the cost of transmitting an image.
_MAX_PIXELS = 4_000_000
_MAX_SIDE = 8192


def _unit(value: float) -> float:
    return min(1.0, max(0.0, value))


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
    night: bool = False
    page_step: float = 0
    width_zoom: float = 1
    adaptive: bool = False
    original: bool = False
    reveal: Rect | None = None
    last_y: float = 1

    @property
    def zoom_limit(self):
        return max(MAX_ZOOM, 2 * self.width_zoom)

    def pan_page(self, direction: int) -> bool:
        """Move one screenful, retaining a few lines of context."""
        before = self.y
        self.y = min(self.last_y, _unit(self.y + direction * self.page_step))
        return abs(self.y - before) > 1e-9

    def adjust(self, key: str):
        if key == "I":
            self.original = not self.original
            self.night = False
        elif key == "D":
            self.night = not self.night
            self.original = False
        elif key == "W":
            self.fits_width, self.adaptive, self.x, self.y = False, True, 0.5, 0.0
        elif key == "w" and not self.fits_width:
            self.adaptive = False
            self.fits_width, self.x, self.y = True, 0.5, 0.0
            self.zoom = self.width_zoom
        elif key in {"0", "w"}:
            self.adaptive = False
            self.fits_width, self.zoom, self.x, self.y = False, 1, 0.5, 0.5
        elif key in {"+", "=", "-"}:
            limit = self.zoom_limit
            if key != "-" and self.zoom >= limit:
                return
            self.adaptive = self.fits_width = False
            if key == "-":
                self.zoom = max(1, self.zoom / 1.25)
            else:
                self.zoom = min(limit, self.zoom * 1.25)
            if self.zoom <= 1 + 1e-6:
                self.adjust("0")
        elif key in {"left", "h", "right", "l"}:
            delta = -self.step_x if key in {"h", "left"} else self.step_x
            self.x = _unit(self.x + delta)
        elif key in {"up", "k", "down", "j"}:
            delta = -self.step_y if key in {"k", "up"} else self.step_y
            self.y = min(self.last_y, _unit(self.y + delta))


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

    def place(self, out: Screen, x: int, y: int, source=None):
        if self.data:
            out.place(Graphic(x, y, self.width, self.height, self.method, self.data, source))
        for i, text in enumerate(self.rows):
            out.lines[y + i].append(Piece(x, text, "", self.width, raw=True))


@dataclass(frozen=True, slots=True)
class _Axis:
    """One dimension of a page in display pixels, before viewport clipping."""

    size: int
    cells: int
    cell: int

    @property
    def span(self) -> int:
        return min(self.cells, ceil(self.size / self.cell))

    @property
    def visible(self) -> int:
        return min(self.size, self.cells * self.cell)

    @property
    def overflow(self) -> int:
        return self.size - self.visible

    @property
    def step(self) -> float:
        return min(1, 0.15 * self.visible / self.overflow) if self.overflow else 0.2

    def drag(self, position: float, delta: int) -> float:
        if not self.overflow:
            return position
        return _unit((round(position * self.overflow) - delta * self.cell) / self.overflow)

    def reveal(self, position: float, start: float, end: float) -> float:
        if not self.overflow:
            return position
        left = round(position * self.overflow)
        pad = min(self.cell, self.visible / 8)
        if left + pad <= start * self.size and end * self.size <= left + self.visible - pad:
            return position
        center = min((start + end) / 2 * self.size, start * self.size + self.visible / 2 - pad)
        return _unit((center - self.visible / 2) / self.overflow)

    def point(self, position: float, cell: int) -> float:
        padding = (self.span * self.cell - self.visible) // 2
        return ((cell + 0.5) * self.cell - padding + round(position * self.overflow)) / self.size

    def visible_cells(self, start: float, end: float, position: float) -> tuple[int, int]:
        padding = (self.span * self.cell - self.visible) // 2
        offset = padding - round(position * self.overflow)
        first = floor((self.size * start + offset) / self.cell)
        after = ceil((self.size * end + offset) / self.cell)
        return max(0, first), min(self.span, after)

    def anchored(self, position: float, pointer: int, ratio: float) -> float:
        """Keep the same page point under the cursor as magnification changes."""
        extent = round(self.size * ratio) - self.cells * self.cell
        if extent <= 0:
            return 0.5
        offset = (pointer + 0.5 - self.span / 2) * self.cell
        point = round(position * self.overflow) + self.visible / 2 + offset
        return _unit((point * ratio - self.cells * self.cell / 2 - offset) / extent)


def _night(image: Image.Image) -> Image.Image:
    # Reverse luminance from charcoal to off-white while retaining chroma.
    y = [round(234 - 0.84 * value) for value in range(256)]
    return image.convert("YCbCr").point(y + list(range(256)) * 2).convert("RGB")


def _render(
    image: Image.Image,
    method: str,
    x: _Axis,
    y: _Axis,
    *,
    night=False,
    box=None,
    paper=None,
    ink=None,
    marks=(),
) -> _Frame:
    width, height = x.span, y.span
    if method not in PIXEL_PROTOCOLS:
        sample = image.resize((width, 2 * height), Image.Resampling.LANCZOS, box=box)
        return _Frame(
            width, height, method, "", _blocks(_night(sample) if night else sample, method)
        )

    # A Kitty source rectangle can move across a single cached page. iTerm,
    # very large pages and extreme zooms only need the visible pixels.
    w, h = (x.visible, y.visible) if box else (x.size, y.size)
    pw, ph = max(w, width * x.cell), max(h, height * y.cell)
    scale = min(1, sqrt(_MAX_PIXELS / (pw * ph)), _MAX_SIDE / max(pw, ph))
    size = max(1, int(w * scale)), max(1, int(h * scale))
    bounds = (
        None
        if box is None
        else (
            box[0] / image.width,
            box[1] / image.height,
            box[2] / image.width,
            box[3] / image.height,
        )
    )
    if box or size != image.size:
        image = image.resize(size, Image.Resampling.LANCZOS, box=box, reducing_gap=2)
    if ink:
        image = paper.color(image, ink, bounds)
    elif night:
        image = _night(image)
    if marks:
        image = highlight(image, marks, bounds, ink.dark if ink else night)
    # A partial terminal cell needs transparent padding instead of stretching
    # a narrow plate or shrinking the page by a whole row.
    canvas = max(1, int(pw * scale)), max(1, int(ph * scale))
    if size != canvas:
        padded = Image.new("RGBA", canvas)
        padded.paste(image, ((canvas[0] - size[0]) // 2, (canvas[1] - size[1]) // 2))
        image = padded
    buf = io.BytesIO()
    image.save(buf, format="PNG", compress_level=2)
    data = base64.b64encode(buf.getbuffer()).decode("ascii")
    return _Frame(width, height, method, data, [])


def prepare_thumbnail(
    image: Image.Image, width: int, height: int, method: str, *, enlarge=True, night=False
) -> _Frame:
    """Prepare a reusable image for a box measured in terminal cells."""
    cw, ch = cell_size()
    scale = min(width * cw / image.width, height * ch / image.height)
    if not enlarge:
        # Keep small inline ornaments at their intrinsic size.
        scale = min(scale, 1)
    x = _Axis(max(1, round(image.width * scale)), width, cw)
    y = _Axis(max(1, round(image.height * scale)), height, ch)
    return _render(_rgb(image), method, x, y, night=night)


class Viewer:
    """Cache one decoded page, its current viewport and small inline previews."""

    def __init__(self, book: Book):
        self.book = book
        self.key = self.view = None
        self.can_pan_x = self.can_pan_y = self.can_fit_width = False
        self.image: Image.Image | None = None
        self.paper: Paper | None = None
        self.dark_paper = False
        self.ink = None
        self.preview = lru_cache(maxsize=24)(partial(self._preview, book.image))

    @staticmethod
    def _preview(
        fetch, key: str, w: int, h: int, method: str, _cell: tuple[int, int]
    ) -> _Frame | None:
        if not fetch:
            return None
        try:
            return prepare_thumbnail(fetch(key), w, h, method, enlarge=False)
        except (BookError, OSError, ValueError, KeyError):
            # Opening the illustration gives the full diagnostic.
            return None

    def thumbnail(self, out: Screen, key: str, x: int, y: int, w: int, h: int, action):
        if min(y, w, h) <= 0:
            return
        method = protocol()
        frame = self.preview(key, w, min(y, h), method, cell_size())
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
            elif self.can_pan_y:
                pairs.append(("Space", "next"))
        else:
            if self.can_fit_width:
                pairs.append(("w", "fit width"))
            if not self.can_fit_width or picture.key:
                pairs.append(("+", "zoom"))
            if explicit:
                pairs.append(("p", "text"))
            elif pages:
                pairs.append(("← →", "turn"))
            if pages:
                pairs.append(("P", "pages"))
        pairs.append(("Esc", "back") if picture.key else ("?", "keys"))
        return pairs

    def link_target(self, out, picture, bounds, action):
        x0, y0, x1, y1 = bounds
        left, right = self.horizontal.visible_cells(x0, x1, picture.x)
        top, bottom = self.vertical.visible_cells(y0, y1, picture.y)
        if left >= right or top >= bottom:
            return False
        for row in range(top, bottom):
            out.target(self.y + row, self.x + left, right - left, action)
        return True

    def point(self, picture, x, y):
        if not self.view or not self.book.page_point:
            return None
        return self.book.page_point(
            picture.index,
            _unit(self.horizontal.point(picture.x, x - self.x)),
            _unit(self.vertical.point(picture.y, y - self.y)),
        )

    def contains(self, picture, x, y, bounds):
        x0, y0, x1, y1 = bounds
        left, right = self.horizontal.visible_cells(x0, x1, picture.x)
        top, bottom = self.vertical.visible_cells(y0, y1, picture.y)
        return left <= x - self.x < right and top <= y - self.y < bottom

    def drag(self, picture: Picture, dx: int, dy: int):
        """Move the paper by the pointer's signed displacement in cells."""
        if self.view:
            picture.x = self.horizontal.drag(picture.x, dx)
            picture.y = self.vertical.drag(picture.y, dy)

    def zoom_at(self, picture: Picture, key: str, x: int, y: int):
        before = picture.zoom
        picture.adjust(key)
        if self.view and picture.zoom > 1 and before != picture.zoom:
            ratio = picture.zoom / before
            picture.x = self.horizontal.anchored(picture.x, x - self.x, ratio)
            picture.y = self.vertical.anchored(picture.y, y - self.y, ratio)

    def _load(self, picture: Picture, target: int) -> Image.Image:
        key = picture.index, picture.key, target if not picture.key else 0
        if self.key != key:
            if picture.key and self.book.image:
                image = self.book.image(picture.key)
            elif self.book.page:
                image = self.book.page(picture.index, target)
            else:
                raise BookError("No image available here.")
            ImageOps.exif_transpose(image, in_place=True)
            self.image = _rgb(image)
            self.paper = None
            if not picture.key and self.book.fixed_layout:
                info = self.book.sections[picture.index].paper
                if info:
                    self.paper = Paper.inspect(self.image, info)
            self.key, self.view = key, None
        assert self.image is not None
        return self.image

    def _resolution(self, picture: Picture, width: int, height: int) -> int:
        # Supersample vector pages in a few resolution bands. Zoom is relative
        # to the whole page, which can be much narrower than the screen.
        zoom = 1 if picture.fits_width or picture.adaptive else picture.zoom
        fit_width = width
        cached = 0
        if self.image is not None and self.key[:2] == (picture.index, picture.key):
            cached = self.key[2]
            if self.image.width < cached:
                return cached  # A raster page already at its intrinsic size.
            fit_width = min(width, height * self.image.width / self.image.height)
        wanted = 1.25 * max(width, fit_width * zoom)
        target = next((n for n in (1536, 2048, 3072) if n >= wanted), 4096)
        return max(target, cached) if zoom > 1 else target

    def draw(self, out: Screen, picture: Picture, *, footer=True, marks=()):
        method = protocol()
        w, h = max(1, out.w - 2), max(1, out.h - int(footer))
        cw, ch = cell_size()
        if method in PIXEL_PROTOCOLS:
            target = self._resolution(picture, w * cw, h * ch)
        else:
            zoom = 1 if picture.fits_width else picture.zoom
            target = max(384, int(min(4096, w * zoom * 2)))
        image = self._load(picture, target)
        if (
            picture.adaptive
            and method in PIXEL_PROTOCOLS
            and self.paper
            and self.paper.em
            and h >= 16
            and footer
        ):
            h -= 1  # Separate the last baseline from the counter or search field.
        fit = min(w * cw / image.width, h * ch / image.height)
        picture.width_zoom = (w * cw / image.width) / fit
        self.ink = None
        self.dark_paper = False
        if method in PIXEL_PROTOCOLS and self.paper:
            colors = graphics.terminal_colors()
            base = palette(out.theme, colors, False)
            self.dark_paper = bool(base and base.dark)
            if not picture.original:
                self.ink = palette(out.theme, colors, picture.night)
        if picture.fits_width:
            picture.zoom = picture.width_zoom
        elif picture.adaptive:
            picture.zoom = 1.0
            if method in PIXEL_PROTOCOLS and self.paper and self.paper.em:
                target_width = self.paper.width(w * cw, h * ch, ch, image.height / image.width)
                picture.zoom = max(1, min(target_width / (image.width * fit), picture.width_zoom))
        else:
            # Restored zoom depends on the new page aspect ratio. A long
            # strip can have a perfectly readable fit width well over 12×.
            picture.zoom = min(picture.zoom, picture.zoom_limit)
        scale = fit * picture.zoom
        x = self.horizontal = _Axis(max(1, round(image.width * scale)), w, cw)
        y = self.vertical = _Axis(max(1, round(image.height * scale)), h, ch)
        self.can_pan_x, self.can_pan_y = x.overflow > 0, y.overflow > 0
        self.can_fit_width = picture.width_zoom > 1
        picture.last_y = 1
        if picture.adaptive and y.overflow and self.paper and self.paper.em:
            picture.last_y = self.paper.last_screen(y.size, y.visible, ch)
            picture.y = min(picture.y, picture.last_y)
            self.can_pan_y = bool(picture.last_y)
        if picture.reveal:
            x0, y0, x1, y1 = picture.reveal
            picture.x = x.reveal(picture.x, x0, x1)
            picture.y = min(picture.last_y, y.reveal(picture.y, y0, y1))
            picture.reveal = None
        picture.step_x, picture.step_y = x.step, y.step
        if picture.adaptive and y.overflow:
            picture.step_y = min(1, ch * 1.3 / y.overflow)
        picture.page_step = min(1, 0.85 * y.visible / y.overflow) if y.overflow else 0
        if picture.adaptive and y.overflow:
            steps = ceil(picture.last_y * y.overflow / (y.visible - min(y.visible // 5, 2 * ch)))
            picture.page_step = picture.last_y / max(1, steps)

        box = source = None
        if x.overflow or y.overflow:
            left, top = round(x.overflow * picture.x), round(y.overflow * picture.y)
            pw, ph = max(x.size, x.span * cw), max(y.size, y.span * ch)
            if method == "kitty" and pw * ph <= _MAX_PIXELS and max(pw, ph) <= _MAX_SIDE:
                source = (left, top, x.span * cw, y.span * ch)
            else:
                # Sample directly from the decoded original. A webcomic at
                # fit width may be hundreds of screens tall.
                box = (
                    left * image.width / x.size,
                    top * image.height / y.size,
                    (left + x.visible) * image.width / x.size,
                    (top + y.visible) * image.height / y.size,
                )
        tag = (method, x, y, picture.night, box, self.ink, marks)
        if tag != self.view:
            self.x, self.y = (out.w - x.span) // 2, (h - y.span) // 2
            self.frame = _render(
                image,
                method,
                x,
                y,
                night=picture.night,
                box=box,
                paper=self.paper,
                ink=self.ink,
                marks=marks,
            )
            self.view = tag
        self.frame.place(out, self.x, self.y, source)
