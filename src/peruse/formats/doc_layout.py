"""Fixed pages via MuPDF, with a separate searchable text representation."""
from __future__ import annotations

import re
from collections import Counter
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

import pymupdf as mupdf
from PIL import Image

from ..model import Block, Book, BookError, Entry, Metadata, Position, Section, Span
from .doc_common import Pages, clean, label, page_toc, picture

# MuPDF uses process-wide state. Include metadata and close in the critical section.
_LOCK = RLock()
_FLAGS = mupdf.TEXTFLAGS_DICT & ~(mupdf.TEXT_PRESERVE_IMAGES | mupdf.TEXT_PRESERVE_LIGATURES)
_STYLES = ((mupdf.TEXT_FONT_BOLD, "bold"), (mupdf.TEXT_FONT_ITALIC, "italic"),
           (mupdf.TEXT_FONT_MONOSPACED, "code"), (mupdf.TEXT_FONT_SUPERSCRIPT, "superscript"))
_PAGE_NO = re.compile(r"[-–—· ]*(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?[-–—· ]*", re.IGNORECASE)
_BULLET = re.compile(r"^(?:[•▪‣◦●]|\d+[.)])\s+")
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
    return Metadata(title or path.stem, label(data.get("author")),
                    description=label(data.get("subject")), date=date[:4])


def metadata(path: Path) -> Metadata:
    with _access(), mupdf.open(path) as doc:
        return _meta(doc, path)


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

    def margin(self, height: float) -> str:
        if self.y1 < height * .11:
            return "top"
        if self.y0 > height * .89:
            return "bottom"
        return ""

    def signature(self, height: float) -> tuple[str, str]:
        return self.margin(height), re.sub(r"\d+", "#", label(self.text).casefold())


def _lines(page: mupdf.Page, targets: dict[str, Position] | None = None) -> list[_Line]:
    # Omitting image bytes here is important on scans. Pixels are requested only
    # for the current page, and only when the caller wants to display them.
    data = page.get_text("dict", flags=_FLAGS)
    links = []
    if targets is not None:
        with suppress(ValueError, RuntimeError):
            for link in page.get_links():
                uri = clean(link.get("uri", ""))
                n = link.get("page", -1)
                if link["kind"] == mupdf.LINK_GOTO and 0 <= n < page.parent.page_count:
                    uri = f"#page-{n + 1}"
                    targets[uri] = Position(n)
                elif not uri.startswith(("http://", "https://", "mailto:")):
                    continue
                links.append((link["from"] * page.derotation_matrix, uri))

    lines = []
    for group, block in enumerate(data["blocks"]):
        for raw in block.get("lines", ()):
            words, spans = [], []
            start = 0
            for run in raw["spans"]:
                word = clean(run["text"])
                words.append(word)
                end = start + len(word)
                for mask, kind in _STYLES:
                    if run["flags"] & mask:
                        spans.append(Span(start, end, kind))
                if links:
                    rect = mupdf.Rect(run["bbox"])
                    for box, href in links:
                        if rect.intersects(box):
                            spans.append(Span(start, end, "link", href))
                            break
                start = end
            text = "".join(words).rstrip()
            if text.strip():
                size = max(raw["spans"], key=lambda r: len(r["text"]))["size"]
                lines.append(_Line(group, text, spans, round(size, 1), *raw["bbox"]))
    return lines


def _body_size(lines: list[_Line]) -> float:
    counts = Counter()
    for line in lines:
        counts[line.size] += len(line.text)
    return counts.most_common(1)[0][0] if counts else 11


def _running(doc: mupdf.Document) -> set[tuple[str, str]]:
    """Compare a bounded sample, including alternating verso/recto headings."""
    counts = Counter()
    for i in range(min(doc.page_count, 8)):
        with suppress(ValueError, RuntimeError):
            page = doc[i]
            height = page.cropbox.height
            counts.update({line.signature(height) for line in _lines(page)
                           if line.margin(height) and len(line.text) < 110})
    return {key for key, n in counts.items() if n >= 3}


def _order(lines: list[_Line], width: float) -> list[_Line]:
    """Read down columns when a central gutter separates sustained runs."""
    lines.sort(key=lambda line: (line.y0, line.x0))
    left = [line for line in lines if line.x1 < .5 * width]
    right = [line for line in lines if line.x0 > .5 * width]
    if min(len(left), len(right)) < 3:
        return lines
    top = max(left[0].y0, right[0].y0)
    bottom = min(left[-1].y1, right[-1].y1)
    if bottom <= top:
        return lines
    across = [line for line in lines if line.x0 <= .5 * width <= line.x1]
    if any(top < line.y0 < bottom for line in across):
        return lines
    return ([line for line in across if line.y0 <= top] + left + right +
            [line for line in across if line.y0 > top])


def _kind(line: _Line, size: float) -> str:
    if len(line.text) < 180 and line.size >= 1.22 * size:
        return "h1" if line.size >= 1.6 * size else "h2"
    if _BULLET.match(line.text.lstrip()):
        return "list"
    if any(s.style == "code" and s.end - s.start >= len(line.text) * .9 for s in line.spans):
        return "pre"
    return "p"


def _append(block: Block, line: _Line) -> None:
    """Reflow wraps, joining split words without losing styling at the seam."""
    code = block.kind == "pre"
    part = line.text if code else line.text.lstrip()
    start = len(block.text)
    if start:
        sep = "\n" if code else " "
        if not code and (block.text.endswith("\xad") or
                         (block.text.endswith("-") and len(block.text) >= 2
                          and block.text[-2].isalpha() and part[0].islower())):
            block.text = block.text[:-1]
            block.spans = [Span(s.start, min(s.end, start - 1), s.style, s.href)
                           for s in block.spans if s.start < start - 1]
            sep = ""
        elif not code and _CJK.match(block.text[-1]) and _CJK.match(part[0]):
            sep = ""
        block.text += sep
    base = len(block.text)
    trim = len(line.text) - len(part)
    block.text += part
    for span in line.spans:
        start = max(0, span.start - trim)
        end = min(len(part), span.end - trim)
        if start < end:
            block.spans.append(Span(base + start, base + end, span.style, span.href))


def _reflow(lines: list[_Line], width: float) -> list[Block]:
    size = _body_size(lines)
    blocks = []
    prev = None
    for line in _order(lines, width):
        kind = _kind(line, size)
        if (prev is None or line.group != prev.group or line.y0 < prev.y0 or
                kind != blocks[-1].kind or kind == "list" or
                (kind == "p" and line.x0 - prev.x0 > .9 * size)):
            blocks.append(Block("", kind))
        _append(blocks[-1], line)
        prev = line
    return blocks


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
                toc = [Entry(label(title), Position(n - 1), max(0, depth - 1))
                       for depth, title, n in doc.get_toc()
                       if 1 <= n <= count and label(title)]
            headings = {e.pos.section: e.title for e in reversed(toc)}
            targets = {}
            repeated = None

            def read(index: int) -> Section:
                nonlocal repeated
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    title = headings.get(index, f"Page {index+1}")
                    try:
                        p = doc[index]
                        lines = _lines(p, targets)
                        height = p.cropbox.height
                        if repeated is None and lines and count >= 3 and not mobi:
                            repeated = _running(doc)
                        prose = [line for line in lines if not (line.margin(height) and
                                 (_PAGE_NO.fullmatch(line.text) or
                                  line.signature(height) in (repeated or ())))]
                        if not prose and any(not _PAGE_NO.fullmatch(line.text) for line in lines):
                            prose = lines
                        if prose:
                            return Section(title, _reflow(prose, p.cropbox.width))
                    except (ValueError, RuntimeError, OverflowError):
                        pass  # A damaged text layer can still have a usable page.
                    return picture(index, title)

            def page(index: int, width: int) -> Image.Image:
                with _access():
                    if doc.is_closed:
                        raise BookError("This document has been closed.")
                    if not 0 <= index < count:
                        raise IndexError(index)
                    try:
                        p = doc[index]
                        scale = min(min(4096, max(1, width)) / p.rect.width, 6144 / p.rect.height)
                        pix = p.get_pixmap(matrix=mupdf.Matrix(scale, scale), colorspace=mupdf.csRGB)
                        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples_mv)
                    except Exception as exc:
                        raise BookError(f"Cannot display page {index + 1}.") from exc

            def close() -> None:
                with _access():
                    if not doc.is_closed:
                        doc.close()

            sections = Pages(count, read)
            return Book(meta, sections, toc or page_toc(count), targets,
                        image=lambda key: page(int(key), 1800), page=page, close=close)
        except BaseException:
            doc.close()
            raise
