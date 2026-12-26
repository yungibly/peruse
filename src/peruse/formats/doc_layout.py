"""Fixed pages via MuPDF, with a separate searchable text representation."""

from __future__ import annotations

import re
from collections import Counter
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from threading import RLock

import pymupdf as mupdf
from PIL import Image
from wcwidth import wcswidth

from ..model import (
    Block,
    Book,
    BookError,
    Entry,
    Metadata,
    PageInfo,
    PageLink,
    PageRect,
    Position,
    Section,
    Span,
)
from .doc_common import Pages, clean, label, page_toc, picture
from .doc_geometry import Glyphs, PageText, line_glyphs, normalized

# MuPDF uses process-wide state. Include metadata and close in the critical section.
_LOCK = RLock()
_SAMPLE_PAGES = 8
_FLAGS = mupdf.TEXTFLAGS_DICT & ~(
    mupdf.TEXT_PRESERVE_IMAGES | mupdf.TEXT_PRESERVE_LIGATURES | mupdf.TEXT_CID_FOR_UNKNOWN_UNICODE
)
_STYLES = (
    (mupdf.TEXT_FONT_BOLD, "bold"),
    (mupdf.TEXT_FONT_ITALIC, "italic"),
    (mupdf.TEXT_FONT_MONOSPACED, "code"),
    (mupdf.TEXT_FONT_SUPERSCRIPT, "superscript"),
)
_PAGE_NO = re.compile(r"[-–—· ]*(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?[-–—· ]*", re.IGNORECASE)
_BULLET = re.compile(r"^(?:[•▪‣◦●]|\d+[.)])\s+")
_NOTE_ID = re.compile(r"^(\d{1,3}|[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}|[*†‡])[.)]?\s*(.+)$")
_TO_SUPER = str.maketrans("0123456789+-=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾")
_FROM_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_CJK = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff60]")


@contextmanager
def _access():
    with _LOCK:
        show = mupdf.TOOLS.mupdf_display_errors()
        mupdf.TOOLS.mupdf_display_errors(False)
        try:
            yield
        finally:
            # Prevent diagnostics in arbitrary PDF content from reaching the TUI.
            mupdf.TOOLS.mupdf_warnings()
            mupdf.TOOLS.mupdf_display_errors(show)


def _meta(doc: mupdf.Document, path: Path) -> Metadata:
    data = doc.metadata or {}
    title = label(data.get("title"))
    if title.lower() in {"untitled", "untitled document", "microsoft word"}:
        title = ""
    date = label(data.get("creationDate")).removeprefix("D:")
    return Metadata(
        title or path.stem,
        label(data.get("author")),
        description=label(data.get("subject")),
        date=date[:4],
    )


def metadata(path: Path) -> Metadata:
    with _access(), mupdf.open(path) as doc:
        return _meta(doc, path)


def _rotation(page: mupdf.Page) -> mupdf.Matrix:
    # Text and page.rect include PDF /UserUnit. PyMuPDF's rotation_matrix
    # can instead translate by the unscaled CropBox on rotated pages.
    angle = page.rotation
    matrix = mupdf.Matrix(angle)
    if angle in (90, 180):
        matrix.e = page.rect.width
    if angle in (180, 270):
        matrix.f = page.rect.height
    return matrix


@dataclass(slots=True)
class _Line:
    group: int
    text: str
    spans: list[Span]
    size: float
    x0: float
    y0: float
    x1: float
    y1: float
    image: str = ""
    table: bool = False
    glyphs: Glyphs | None = None

    def margin(self, height: float) -> str:
        if self.y1 < height * 0.11:
            return "top"
        if self.y0 > height * 0.89:
            return "bottom"
        return ""

    def signature(self, height: float) -> tuple[str, str]:
        return self.margin(height), re.sub(r"\d+", "#", label(self.text).casefold())


def _lines(
    page: mupdf.Page,
    targets: dict[str, Position] | None = None,
    page_links: list[PageLink] | None = None,
    *,
    locate: bool = False,
) -> list[_Line]:
    # Omitting image bytes here is important on scans. Pixels are requested only
    # for the current page, and only when the caller wants to display them.
    data = page.get_text("rawdict" if locate else "dict", flags=_FLAGS)
    links = []
    if targets is not None:
        with suppress(ValueError, RuntimeError, KeyError, TypeError):
            derotate = ~_rotation(page)
            for link in page.get_links():
                uri = clean(link.get("uri") or "")
                n = link.get("page", -1)
                if link["kind"] == mupdf.LINK_GOTO and 0 <= n < page.parent.page_count:
                    uri = f"#page-{n + 1}"
                    targets[uri] = Position(n)
                elif not uri.startswith(("http://", "https://", "mailto:")):
                    continue
                links.append((link["from"] * derotate, uri))
                if page_links is not None and not (rect := link["from"] & page.rect).is_empty:
                    page_links.append(PageLink(uri, normalized(rect, page.rect)))

    lines = []
    for group, block in enumerate(data["blocks"]):
        for raw in block.get("lines", ()):
            glyphs = line_glyphs(raw, len(lines)) if locate else None
            words, spans = [], []
            start = 0
            for run in raw["spans"]:
                word = clean(run["text"])
                if run["flags"] & mupdf.TEXT_FONT_SUPERSCRIPT:
                    word = word.translate(_TO_SUPER)
                words.append(word)
                end = start + len(word)
                for mask, kind in _STYLES:
                    if run["flags"] & mask:
                        spans.append(Span(start, end, kind))
                if links:
                    rect = mupdf.Rect(run["bbox"])
                    for box, href in links:
                        hit = rect & box
                        if hit.is_empty or hit.height < rect.height * 0.35:
                            continue
                        a, b = start, end
                        if hit.width < rect.width * 0.8:
                            # Link rectangles often cover just one word inside a
                            # long run. Keep adjacent words out of its hit area.
                            selected = page.get_textbox(box).strip()
                            if not selected or selected not in word:
                                continue
                            a += word.index(selected)
                            b = a + len(selected)
                        spans.append(Span(a, b, "link", href))
                start = end
            text = "".join(words).rstrip()
            if text.strip():
                size = max(raw["spans"], key=lambda r: len(r["text"]))["size"]
                if glyphs is not None:
                    del glyphs[len(text) :]
                lines.append(_Line(group, text, spans, round(size, 1), *raw["bbox"], glyphs=glyphs))
    return lines


def _body_size(lines: list[_Line]) -> float:
    counts = Counter()
    for line in lines:
        if not line.image:
            counts[line.size] += len(line.text)
    return counts.most_common(1)[0][0] if counts else 11


def _running(doc: mupdf.Document, headings: dict[int, str] | None = None) -> set[tuple[str, str]]:
    """Find running headers and, for short unoutlined PDFs, likely page titles."""
    counts = Counter()
    candidates = []
    for i in range(min(doc.page_count, _SAMPLE_PAGES)):
        with suppress(ValueError, RuntimeError, OverflowError):
            page = doc[i]
            height = (page.rect * ~_rotation(page)).height
            lines = _lines(page)
            counts.update(
                {
                    line.signature(height)
                    for line in lines
                    if line.margin(height) and len(line.text) < 110
                }
            )
            if headings is not None:
                size = _body_size(lines)
                for line in sorted(lines, key=lambda line: (line.y0, line.x0)):
                    if line.y0 > height / 3:
                        break
                    if line.size < 1.22 * size or len(line.text) > 100:
                        continue
                    title = label(line.text)
                    if any(c.isalpha() for c in title) and not _PAGE_NO.fullmatch(title):
                        candidates.append((i, title, line.signature(height)))
    repeated = {key for key, n in counts.items() if n >= 3}
    if headings is not None:
        names = Counter(title.casefold() for _, title, _ in candidates)
        for i, title, signature in candidates:
            if signature not in repeated and names[title.casefold()] == 1:
                headings.setdefault(i, title)
    return repeated


def _table_rows(lines: list[_Line]) -> list[_Line]:
    """Keep repeated, aligned groups of short cells together before finding columns."""
    rows: list[list[_Line]] = []
    for line in lines:
        if not rows or abs(rows[-1][0].y1 - line.y1) > line.size * 0.3:
            rows.append([])
        rows[-1].append(line)
    for row in rows:
        row.sort(key=lambda cell: cell.x0)

    result = []
    start = 0
    while start < len(rows):
        first = rows[start]
        end = start
        if len(first) >= 2:
            while end < len(rows):
                row = rows[end]
                if (
                    len(row) != len(first)
                    or (end > start and row[0].y0 - rows[end - 1][0].y1 > first[0].size * 3)
                    or any(c.image or len(c.text) > 50 for c in row)
                    or any(b.x0 - a.x1 < a.size * 0.6 for a, b in pairwise(row))
                    or any(
                        min(abs(a.x0 - b.x0), abs(a.x1 - b.x1)) > a.size for a, b in zip(first, row)
                    )
                ):
                    break
                end += 1
        # Two columns of text are usually newspaper prose. Require a run of
        # numeric values in the second column before treating them as a table.
        table = rows[start:end]
        if len(table) < 2 or (
            len(first) == 2
            and not all(
                re.fullmatch(r"[-+−(]?\d[\d.,:/ %−-]*(?:\)|[A-Za-z]{1,4})?", row[1].text.strip())
                for row in table[1:]
            )
        ):
            for row in table or [first]:
                result.extend(row)
            start = max(start + 1, end)
            continue
        delimiter = "  │  " if len(first) <= 4 else " │ "
        widths = [max(wcswidth(c.text) for c in col) for col in zip(*table, strict=True)]
        align = sum(widths) + len(delimiter) * (len(first) - 1) <= 68
        for row in table:
            left = row[0]
            text = ""
            spans = []
            glyphs = [] if left.glyphs is not None else None
            for i, cell in enumerate(row):
                offset = len(text)
                if glyphs is not None and cell.glyphs is not None:
                    glyphs.extend([None] * (offset - len(glyphs)))
                    glyphs.extend(cell.glyphs)
                spans.extend(
                    Span(offset + s.start, offset + min(s.end, len(cell.text)), s.style, s.href)
                    for s in cell.spans
                    if s.start < len(cell.text)
                )
                text += cell.text
                if i + 1 < len(row):
                    if align:
                        text += " " * (widths[i] - wcswidth(cell.text))
                    text += delimiter
            result.append(
                replace(left, text=text, spans=spans, x1=row[-1].x1, table=True, glyphs=glyphs)
            )
        start = end
    return result


def _order(lines: list[_Line], width: float) -> list[_Line]:
    """Find a gutter even on asymmetric pages. Spanning lines divide bands."""
    lines.sort(key=lambda line: (line.y0, line.x0))
    lines = _table_rows(lines)
    if len(lines) < 6:
        return lines
    # A paper's gutter needn't coincide with the centre of the paper. Favour
    # positions that cut few lines and have sustained text on both sides.
    gutter = None
    best = (0, 0, 0)
    for percent in range(38, 63):
        x = width * percent / 100
        left = [line for line in lines if line.x1 < x]
        right = [line for line in lines if line.x0 > x]
        if min(len(left), len(right)) < 3:
            continue
        across = len(lines) - len(left) - len(right)
        if across > len(lines) / 2:
            continue
        score = (len(left) + len(right), min(len(left), len(right)), -abs(percent - 50))
        if score > best:
            gutter, best = x, score
    if gutter is None:
        return lines
    result = []

    def emit(band):
        left = [line for line in band if line.x1 < gutter]
        right = [line for line in band if line.x0 > gutter]
        if min(len(left), len(right)) >= 2 and max(left[0].y0, right[0].y0) < min(
            left[-1].y1, right[-1].y1
        ):
            result.extend(left)
            result.extend(right)
        else:
            result.extend(band)

    start = 0
    for i, line in enumerate(lines):
        if line.x0 <= gutter <= line.x1:
            emit(lines[start:i])
            result.append(line)
            start = i + 1
    emit(lines[start:])
    return result


def _kind(line: _Line, size: float) -> str:
    if line.table:
        return "list"
    bold = any(s.style == "bold" for s in line.spans)
    if len(line.text) < 180 and line.size >= (1.12 if bold else 1.22) * size:
        return "h1" if line.size >= 1.6 * size else "h2"
    if _BULLET.match(line.text.lstrip()):
        return "list"
    if any(s.style == "code" and s.end - s.start >= len(line.text) * 0.9 for s in line.spans):
        return "pre"
    return "p"


def _append(block: Block, line: _Line, same_row: bool, glyphs: Glyphs | None = None) -> None:
    """Reflow wraps, joining split words without losing styling at the seam."""
    code = block.kind == "pre"
    part = line.text if code else line.text.lstrip()
    start = len(block.text)
    if start:
        sep = "\n" if code and not same_row else " "
        if not code and (
            block.text.endswith("\xad")
            or (
                block.text.endswith("-")
                and len(block.text) >= 2
                and block.text[-2].isalpha()
                and part[0].islower()
            )
        ):
            block.text = block.text[:-1]
            block.spans = [
                Span(s.start, min(s.end, start - 1), s.style, s.href)
                for s in block.spans
                if s.start < start - 1
            ]
            sep = ""
        elif not code and _CJK.match(block.text[-1]) and _CJK.match(part[0]):
            sep = ""
        block.text += sep
    base = len(block.text)
    trim = len(line.text) - len(part)
    block.text += part
    if glyphs is not None and line.glyphs is not None:
        # Adding a space grows the prefix. Dropping a hyphen shortens it.
        del glyphs[base:]
        glyphs.extend([None] * (base - len(glyphs)))
        glyphs.extend(line.glyphs[trim:])
    for span in line.spans:
        start = max(0, span.start - trim)
        end = min(len(part), span.end - trim)
        if start < end:
            block.spans.append(Span(base + start, base + end, span.style, span.href))


def _footnotes(blocks, starts, size, height, index, notes, targets):
    """Link only markers corroborated by small print lower down the same page."""
    refs = {}
    for i, (block, line) in enumerate(zip(blocks, starts)):
        if line.table:
            continue
        if line.size < 0.94 * size and line.y0 > height * 0.57:
            match = _NOTE_ID.match(block.text)
            if match:
                marker = match[1].translate(_FROM_SUPER)
                if marker in refs:
                    href = f"#note-{index + 1}-{marker}"
                    notes[href] = match[2]
                    targets[href] = Position(index, i)
                    for src, a, b in refs.pop(marker):
                        src.spans.append(Span(a, b, "link", href))
            continue
        if block.kind == "pre" or "=" in block.text:
            continue
        for match in re.finditer(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}|[*†‡]", block.text):
            marker = match[0].translate(_FROM_SUPER)
            refs.setdefault(marker, []).append((block, *match.span()))


def _reflow(
    lines: list[_Line], width, height, index, notes, targets, layout: list[Glyphs] | None = None
) -> list[Block]:
    size = _body_size(lines)
    blocks, starts = [], []
    prev = None
    for line in _order(lines, width):
        if line.image:
            starts.append(line)
            blocks.append(Block(line.text, "image", image=line.image))
            if layout is not None:
                layout.append([])
            prev = None
            continue
        kind = _kind(line, size)
        # Typesetters frequently put the section number, equation number or
        # final word of a justified line into its own text object.
        same_row = (
            prev is not None
            and line.group == prev.group
            and abs(line.y1 - prev.y1) < size * 0.45
            and -0.5 <= line.x0 - prev.x1 <= width * 0.22
        )
        if not same_row and (
            prev is None
            or line.group != prev.group
            or line.y0 < prev.y0
            or kind != blocks[-1].kind
            or kind == "list"
            or (kind == "p" and line.x0 - prev.x0 > 0.9 * size)
        ):
            starts.append(line)
            blocks.append(Block("", kind))
            if layout is not None:
                layout.append([])
        _append(blocks[-1], line, same_row, layout[-1] if layout is not None else None)
        prev = line
    if layout is None:
        _footnotes(blocks, starts, size, height, index, notes, targets)
    return blocks


def _illustrations(page: mupdf.Page, index: int) -> tuple[list[_Line], bool, tuple[PageRect, ...]]:
    """Retain substantial inline figures as lazy crops, without decoding pixels."""
    bounds, rotation = page.rect, _rotation(page)
    crop = bounds * ~rotation
    area = bounds.get_area()
    figures = []
    regions = {}
    scan = False
    with suppress(ValueError, RuntimeError):
        for info in page.get_image_info():
            box = mupdf.Rect(info["bbox"]) & crop
            if box.is_empty or box.get_area() < 0.015 * area:
                continue
            clip = (box * rotation) & bounds
            region = normalized(clip, bounds)
            if region in regions:
                continue
            regions[region] = None
            if box.get_area() > 0.66 * area:
                scan = True
            # Small photographs still need to retain their colors on the page,
            # even when too small to deserve an entry in the reflowed text.
            if box.get_area() < 0.025 * area or min(box.width, box.height) < 24:
                continue
            key = str(index) + "@" + ",".join(map(str, clip))
            figures.append(_Line(-1, f"Figure {len(figures) + 1}", [], 0, *box, image=key))
    return ([] if scan else figures), scan, tuple(regions)


def _paper(
    page: mupdf.Page, lines: list[_Line], figures: tuple[PageRect, ...], margins: list[_Line]
) -> PageInfo:
    """Measure the physical page using the same text that survived header removal."""
    bounds, rotation = page.rect, _rotation(page)
    size = _body_size(lines)
    # On title pages the display title can have more characters than the
    # remaining text combined. Compare it against the smaller print below it.
    first = min(lines, key=lambda line: line.y0)
    if (
        len(lines) > 1
        and first.size == size
        and all(first.size >= 1.6 * line.size for line in lines if line is not first)
    ):
        size = _body_size([line for line in lines if line is not first])
    headings = []
    for line in lines:
        if _kind(line, size).startswith("h") or (
            len(lines) == 1 and line.size > (bounds * ~rotation).width * 0.05
        ):
            box = mupdf.Rect(line.x0, line.y0, line.x1, line.y1) * rotation
            if not (box := box & bounds).is_empty:
                headings.append(normalized(box, bounds))
    folios = []
    for line in margins:
        if _PAGE_NO.fullmatch(line.text):
            box = mupdf.Rect(line.x0, line.y0, line.x1, line.y1) * rotation & bounds
            if not box.is_empty and box.y0 > bounds.height * 0.78:
                folios.append(normalized(box, bounds))
    return PageInfo(
        size / bounds.width,
        tuple(headings),
        figures,
        sum(len(line.text) for line in lines),
        tuple(folios),
    )


def _filter(lines, width, height, repeated, index):
    # Keep discarded lines in the same pass. Comparing every numeric cell
    # against all body lines is quadratic on large tables.
    prose, margins = [], []
    for line in lines:
        if line.margin(height) and (
            _PAGE_NO.fullmatch(line.text) or line.signature(height) in repeated
        ):
            margins.append(line)
            continue
        # Some scientific templates centre the folio well above the trim edge.
        if (
            line.y0 > height * 0.78
            and abs((line.x0 + line.x1) / 2 - width / 2) < width * 0.08
            and line.text.strip() == str(index + 1)
        ):
            margins.append(line)
            continue
        prose.append(line)
    return prose, margins


def open_book(path: Path, mobi: Metadata | None = None) -> Book:
    with _access():
        doc = mupdf.open(path, filetype="mobi" if mobi else None)
        try:
            if doc.is_encrypted:
                raise BookError("This document is encrypted. Open a decrypted copy instead.")
            meta = mobi or _meta(doc, path)
            count = doc.page_count
            toc = []
            with suppress(RuntimeError, ValueError, RecursionError):
                toc = [
                    Entry(label(title), Position(n - 1), max(0, depth - 1))
                    for depth, title, n in doc.get_toc()
                    if 1 <= n <= count and label(title)
                ]
            headings = {e.pos.section: e.title for e in reversed(toc)}
            targets = {}
            notes = {}
            repeated = None
            physical = not mobi and path.suffix.casefold() in {".pdf", ".xps", ".oxps"}
            # Use the existing header sample only when it can cover the whole
            # document. Keep real outlines and lazy loading for larger books.
            if (
                not toc
                and not mobi
                and path.suffix.casefold() == ".pdf"
                and 1 < count <= _SAMPLE_PAGES
            ):
                repeated = _running(doc, headings)
                toc = [Entry(headings.get(i, f"Page {i + 1}"), Position(i)) for i in range(count)]

            def extract(
                p: mupdf.Page, index: int, section: Section, layout: list[Glyphs] | None = None
            ) -> None:
                nonlocal repeated
                locating = layout is not None
                lines = (
                    _lines(p, locate=True) if locating else _lines(p, targets, section.page_links)
                )
                figures, scan, regions = _illustrations(p, index)
                if physical and not locating:
                    section.paper = PageInfo(figures=regions)
                if not lines:
                    return
                crop = p.rect * ~_rotation(p)
                width, height = crop.width, crop.height
                if (
                    repeated is None
                    and count >= 3
                    and not mobi
                    and any(line.margin(height) for line in lines)
                ):
                    repeated = _running(doc)
                prose, margins = _filter(lines, width, height, repeated or (), index)
                text = "".join(line.text for line in prose)
                if scan and (len(text.strip()) < 8 or all(line.margin(height) for line in prose)):
                    return
                if not prose and any(not _PAGE_NO.fullmatch(line.text) for line in lines):
                    prose, margins = lines, []
                if prose and text.count("\ufffd") <= len(text) * 0.25:
                    if physical and not locating:
                        section.paper = _paper(p, prose, regions, margins)
                    section.blocks = _reflow(
                        prose + figures, width, height, index, notes, targets, layout
                    )

            def read(index: int) -> Section:
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    section = picture(index, headings.get(index, f"Page {index + 1}"))
                    # A damaged text layer can still have a usable page.
                    with suppress(ValueError, RuntimeError, OverflowError):
                        extract(doc[index], index, section)
                    return section

            @lru_cache(maxsize=4)
            def locate(index: int) -> PageText | None:
                # Raw glyph positions are substantially larger than the text.
                # Only reconstruct them on a page the reader is interacting with.
                with suppress(ValueError, RuntimeError, OverflowError):
                    p = doc[index]
                    section = Section("", [])
                    layout = []
                    extract(p, index, section, layout)
                    if layout:
                        return PageText(
                            [b.text for b in section.blocks], layout, p.rect, _rotation(p)
                        )
                return None

            def page_boxes(start: Position, end: Position) -> list[PageRect]:
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    if (
                        start.section != end.section
                        or start >= end
                        or not 0 <= start.section < count
                    ):
                        return []
                    mapping = locate(start.section)
                    return mapping.boxes(start, end) if mapping else []

            def page_point(index: int, x: float, y: float) -> Position | None:
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    if not 0 <= index < count or not (0 <= x <= 1 and 0 <= y <= 1):
                        return None
                    mapping = locate(index)
                    return mapping.point(index, x, y) if mapping else None

            def page(index: int, width: int, clip=None) -> Image.Image:
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    if not 0 <= index < count:
                        raise IndexError(index)
                    try:
                        p = doc[index]
                        area = p.rect if clip is None else p.rect & clip
                        scale = min(min(4096, max(1, width)) / area.width, 6144 / area.height)
                        pix = p.get_pixmap(
                            matrix=mupdf.Matrix(scale, scale), colorspace=mupdf.csRGB, clip=area
                        )
                        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples_mv)
                        # The viewer caches the current decoded page. Release
                        # MuPDF's additional cached rasters as we turn pages.
                        mupdf.TOOLS.store_shrink(100)
                        return image
                    except Exception as exc:
                        raise BookError(f"Cannot display page {index + 1}.") from exc

            def image(key: str) -> Image.Image:
                index, _, clip = key.partition("@")
                return page(int(index), 1800, tuple(map(float, clip.split(","))) if clip else None)

            def close() -> None:
                with _access():
                    if not doc.is_closed:
                        locate.cache_clear()
                        doc.close()

            sections = Pages(count, read)
            return Book(
                meta,
                sections,
                toc or page_toc(count),
                targets,
                notes,
                image=image,
                page=page,
                close=close,
                fixed_layout=not mobi,
                page_boxes=page_boxes if physical else None,
                page_point=page_point if physical else None,
            )
        except BaseException:
            doc.close()
            raise
