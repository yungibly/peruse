"""Read white paper against the terminal background, preserving the printed layout."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from math import ceil
from statistics import median

from PIL import Image, ImageChops, ImageOps

from .screen import THEMES

Color = tuple[int, int, int]
Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class Ink:
    text: Color
    paper: Color
    heading: Color

    @property
    def dark(self):
        return sum(self.paper) < sum(self.text)


_NIGHT = Ink((222, 224, 230), (23, 25, 30), (139, 202, 222))


def _rgb(index: int) -> Color:
    # Peruse's named themes use the xterm cube and grayscale ramp.
    if index >= 232:
        return (8 + 10 * (index - 232),) * 3
    cube = (0, 95, 135, 175, 215, 255)
    n = index - 16
    return cube[n // 36], cube[n // 6 % 6], cube[n % 6]


def palette(theme: str, colors: tuple[Color, Color] | None, night: bool) -> Ink | None:
    if theme != "Terminal":
        fg, bg, accent, *_ = THEMES[theme]
        ink = Ink(_rgb(fg), _rgb(bg), _rgb(accent))
    elif colors:
        fg, bg = colors
        accent = (133, 198, 225) if sum(fg) > sum(bg) else (25, 92, 124)
        ink = Ink(fg, bg, accent)
    else:
        return _NIGHT if night else None
    return _NIGHT if night and not ink.dark else ink


def _box(bounds: Rect, width: int, height: int):
    x0, y0, x1, y1 = bounds
    return (
        max(0, int(x0 * width)),
        max(0, int(y0 * height)),
        min(width, round(x1 * width)),
        min(height, round(y1 * height)),
    )


def _scan_em(sample: Image.Image) -> float:
    # Estimate type from the spacing of horizontal ink bands on scanned sheets.
    # Dense photographs and line drawings have few well-separated baselines.
    _, rows = sample.point(lambda x: 255 if x < 183 else 0).getprojection()
    starts = [i for i in range(1, len(rows)) if rows[i] and not rows[i - 1]]
    distances = [b - a for a, b in pairwise(starts) if 4 <= b - a <= sample.width / 12]
    if len(distances) < 6:
        return 0
    spacing = median(distances)
    if sum(abs(d - spacing) < 0.25 * spacing for d in distances) < len(distances) * 0.5:
        return 0
    return 0.83 * spacing / sample.width


@dataclass(frozen=True)
class Paper:
    em: float
    headings: tuple[Rect, ...]
    figures: tuple[Rect, ...]
    density: bytes
    end: float

    @classmethod
    def inspect(cls, image, info):
        # Classify the page outside embedded photographs. An illustration
        # filling the entire page may itself be a monochrome scan of text.
        sample = (
            image.copy()
            if image.width <= 480 and image.height <= 800
            else image.resize(
                (480, max(1, min(800, round(480 * image.height / image.width)))),
                Image.Resampling.BOX,
            )
        )
        large = any((x1 - x0) * (y1 - y0) > 0.66 for x0, y0, x1, y1 in info.figures)
        protected = () if large else info.figures
        for rect in protected:
            sample.paste("white", _box(rect, *sample.size))
        r, g, b = sample.split()
        neutral = ImageChops.darker(r, ImageChops.darker(g, b))
        bright = ImageChops.lighter(r, ImageChops.lighter(g, b))
        chroma = ImageChops.subtract(bright, neutral).histogram()
        area = sample.width * sample.height
        # Leave colored stocks, diagrams and covers in their original palette.
        if sum(neutral.histogram()[226:]) < area * 0.58 or sum(chroma[26:]) > area * 0.09:
            return None
        em = info.em if info.chars else 0
        if large or not em:
            measured = _scan_em(sample.convert("L"))
            if not measured and (large or not info.chars):
                return None
            em = em or measured
        # A sparse title page, slide or large display heading reads best whole.
        if (not large and 0 < info.chars < 85) or not 0.002 < em < 0.06:
            em = 0
        # Exclude empty trailing stock and isolated page numbers from the
        # distance we have to scroll. Keep the original page intact.
        gray = image.convert("L")
        for rect in info.folios:
            gray.paste(255, _box(rect, *gray.size))
        content = gray.point(lambda v: 255 if v < 231 else 0).getbbox()
        end = content[3] / image.height if content else 1.0
        # Average ink at each baseline to favor breaks between lines.
        density = (
            ImageOps.invert(gray.resize((1, image.height), Image.Resampling.BOX)).tobytes()
            if em
            else b""
        )
        return cls(em, info.headings, protected, density, end)

    def last_screen(self, size, visible, line):
        # All ink is already in view. Otherwise leave room for descenders,
        # while keeping the final paragraph above the footer.
        bottom = ceil(self.end * size)
        if bottom <= visible:
            return 0.0
        # Avoid a near-repeat of the first viewport on short final pages.
        # Nudge the top of the last screen into a gap between printed lines.
        travel = size - visible
        start = min(travel, max(round(visible * 0.52), bottom + line - visible))

        def cost(pixel):
            index = round(pixel * len(self.density) / size)
            return sum(self.density[max(0, index - 2) : index + 3]) + abs(pixel - start)

        lo = max(bottom - visible, start - line // 2)
        hi = min(travel, start + line)
        return min(range(lo, hi + 1), key=cost) / travel

    def width(self, available: int, height: int, line: int, aspect: float) -> int:
        # Aim for one terminal line per em. At common laptop sizes a small
        # reduction fits a portrait page in two screens with readable overlap.
        target = min(
            available,
            round(min(1.04 * line / self.em, max(0.8 * available, 0.82 * line / self.em))),
        )
        if target * aspect <= height:
            return target
        if target * aspect * self.end < height * 1.12:
            return min(target, max(1, int((height - line / 4) / (aspect * self.end))))
        overlap = min(height // 5, 2 * line)

        def score(width):
            full = round(width * aspect)
            steps = max(0, ceil((full - height) / (height - overlap)))
            if not steps:
                return 0.0
            # Favor cuts between lines on the way down and on the way back.
            # Bound the work even on exceptionally tall pages.
            penalty = 0
            for i in range(min(steps, 4)):
                pos = height + round((full - height) * i / steps)
                idx = round(len(self.density) * pos / full)
                for at in (idx, len(self.density) - idx):
                    penalty += sum(self.density[max(0, at - 2) : at + 3])
            return 1.4 * steps + penalty / (80 * min(steps, 4)) + 15 * abs(target - width) / target

        return min(
            range(max(1, round(0.92 * target)), min(available, round(1.03 * target)) + 1), key=score
        )

    def color(self, image: Image.Image, ink: Ink, bounds: Rect | None = None) -> Image.Image:
        gray = image.convert("L")
        page = ImageOps.colorize(gray, ink.text, ink.paper)
        for rect in self.headings:
            if area := region(rect, image.size, bounds):
                page.paste(ImageOps.colorize(gray.crop(area), ink.heading, ink.paper), area)
        # Preserve spot colors in charts and text. On dark stock lift dark
        # strokes without reversing the meaning of colors in a diagram.
        r, g, b = image.split()
        chroma = ImageChops.subtract(
            ImageChops.lighter(r, ImageChops.lighter(g, b)),
            ImageChops.darker(r, ImageChops.darker(g, b)),
        )
        if chroma.getextrema()[1] > 24:
            mask = chroma.point(lambda v: max(0, min(255, (v - 12) * 6)))
            colored = image
            if ink.dark:
                lift = gray.point(lambda v: max(0, 148 - v))
                colored = ImageChops.add(image, Image.merge("RGB", (lift, lift, lift)))
            page.paste(colored, mask=mask)
        for rect in self.figures:
            if area := region(rect, image.size, bounds):
                page.paste(image.crop(area), area)
        return page


def region(rect, size, bounds):
    """Map a page-space rectangle into a rendered (possibly clipped) bitmap."""
    if bounds:
        x, y, right, bottom = bounds
        a, b, c, d = rect
        rect = (
            (a - x) / (right - x),
            (b - y) / (bottom - y),
            (c - x) / (right - x),
            (d - y) / (bottom - y),
        )
    a, b, c, d = _box(rect, *size)
    return (a, b, c, d) if a < c and b < d else None


def highlight(image, marks, bounds, dark):
    # The decoded source also serves subsequent pans and unmarked frames.
    result = image.copy()
    for style, rect in marks:
        if not (area := region(rect, image.size, bounds)):
            continue
        if style in {"mark", "other"}:
            # A saved underline stays distinct from the current selection.
            x, y, right, bottom = area
            result.paste(
                (215, 161, 64) if style == "mark" else (94, 173, 192),
                (x, bottom - max(1, (bottom - y) // 11), right, bottom),
            )
            continue
        gray = image.crop(area).convert("L")
        if dark:
            gray = ImageOps.invert(gray)
        fill = (252, 202, 105) if style == "hit" else (150, 207, 238)
        result.paste(
            ImageOps.colorize(gray, (18, 25, 32), fill, blackpoint=38, whitepoint=226), area
        )
    return result
