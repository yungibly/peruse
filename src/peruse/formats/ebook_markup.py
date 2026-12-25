"""Turn HTML-like markup into styled paragraphs with stable reading positions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import etree

from ..model import Block, Book, BookError, Entry, Metadata, Position, Section, Span
from .ebook_io import clean, compact, content, image_loader, resolve
from .ebook_structure import prepare, table_cells

_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_INLINE = {
    "b": "bold",
    "strong": "bold",
    "th": "bold",
    "dt": "bold",
    "i": "italic",
    "em": "italic",
    "cite": "italic",
    "var": "italic",
    "code": "code",
    "kbd": "code",
    "samp": "code",
    "tt": "code",
    "s": "strike",
    "del": "strike",
    "strike": "strike",
    "sup": "superscript",
    "sub": "subscript",
}
_BREAKS = {
    "body",
    "header",
    "footer",
    "main",
    "div",
    "section",
    "article",
    "aside",
    "details",
    "summary",
    "figure",
    "figcaption",
    "p",
    "address",
    "blockquote",
    "li",
    "ol",
    "ul",
    "dl",
    "dt",
    "dd",
    "pre",
    "table",
    "tr",
    "nav",
    "verse",
} | _HEADINGS
_IGNORE = {
    "head",
    "title",
    "style",
    "script",
    "template",
    "noscript",
    "iframe",
    "embed",
    "input",
    "button",
    "select",
    "textarea",
    "canvas",
    "audio",
    "video",
}
_HIDE = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", re.IGNORECASE)
_CSS = {
    "bold": re.compile(r"font-weight\s*:\s*(?:bold(?:er)?|[6-9]00)\b", re.IGNORECASE),
    "italic": re.compile(r"font-style\s*:\s*(?:italic|oblique)\b", re.IGNORECASE),
    "strike": re.compile(r"text-decoration(?:-line)?\s*:\s*line-through\b", re.IGNORECASE),
}
_WS = re.compile(r"[\t\r\n\f ]+")
_NOTE = {"footnote", "endnote", "rearnote", "doc-footnote", "doc-endnote", "footnote-item"}
_NOTE_REF = {"noteref", "doc-noteref", "footnote-ref", "fnanchor"}
_NOTE_ID = re.compile(r"#(?:fn|ftn|note|footnote|endnote)[-_:]?\d", re.IGNORECASE)
_PRINT_MARK = re.compile(r"^(\*{1,3}(?:\(\d+\))?|[†‡]|\[\d+\])\s+")
_BACKLINK = re.compile(r"(?:\s*[↩↵↑⤴]\ufe0f?\ufe0e?)+\s*$")
_FIRST = re.compile(
    r"^(?:prologue\b|(?:chapter|book|part|act|canto)\s+(?:i|1|one|first)\b)", re.IGNORECASE
)


def heading_title(block: Block) -> str:
    """Omit the illustration credit from a heading's navigation label only."""
    text = block.text
    for span in reversed(block.spans):
        if span.style == "caption":
            text = text[: span.start] + text[span.end :]
    return compact(text) or compact(block.text)


def _gutenberg(book: Book) -> None:
    """Recognize the publisher's explicit wrappers without discarding any text."""

    def marker(name: str, prefix: str) -> Position | None:
        for key, pos in book.targets.items():
            if key.endswith("#" + name) and not pos.offset:
                block = book.sections[pos.section].blocks[pos.block]
                if block.text.casefold().startswith(prefix):
                    return pos
        return None

    header = marker("pg-header", "the project gutenberg ebook of ")
    if header is None:
        return
    end = marker("pg-footer", "*** end of the project gutenberg ebook ")
    if end and end > header:
        book.backmatter = end
    if book.start:
        return
    for entry in book.toc:
        pos = entry.pos
        if pos <= header or book.backmatter and pos >= book.backmatter:
            continue
        blocks = book.sections[pos.section].blocks
        if not blocks[pos.block].kind.startswith("h"):
            continue
        # A standalone poem may have the same heading on its title page.
        verse = (
            entry.title.casefold().rstrip(".:") == book.meta.title.casefold().rstrip(".:")
            and pos.block + 1 < len(blocks)
            and blocks[pos.block + 1].kind == "verse"
        )
        if verse or _FIRST.match(entry.title):
            book.start = pos
            break


def _number(value: str, fallback: int) -> int:
    try:
        return int(value) if len(value) < 12 else fallback
    except ValueError:
        return fallback


def _note_text(blocks: list[Block]) -> str:
    value = "\n".join(block.text for block in blocks if block.kind not in {"image", "rule"})
    return _BACKLINK.sub("", value).strip()


@dataclass(frozen=True, slots=True)
class OmittedPlate:
    """A Gutenberg conversion left a caption beside an empty image anchor."""

    pos: Position
    count: int  # Zero for a caption embedded in a chapter heading.
    anchors: tuple[str, ...]


def _empty_plate(caption: etree._Element) -> str:
    parent = caption.getparent()
    if parent is None or (
        parent.tag not in _HEADINGS and parent.tag != "figure" and parent.get("role") != "figure"
    ):
        return ""
    if next(parent.iter("img", "image", "svg"), None) is not None:
        return ""
    for child in parent.iterchildren("span"):
        key = child.get("id", "")
        if key.startswith("img_") and not len(child) and not (child.text or "").strip():
            return key
    return ""


class _Blocks:
    """Walk one DOM, buffering inline runs until each block is complete."""

    def __init__(self, source: str, index: int):
        self.source = source
        self.index = index
        self.blocks: list[Block] = []
        self.targets: dict[str, Position] = {source: Position(index)}
        self.notes: dict[str, str] = {}
        self.references: set[str] = set()
        self.headings: list[Entry] = []
        self.plates: list[OmittedPlate] = []
        self.start: Position | None = None
        self._slugs: dict[str, int] = {}
        self._parts: list[str] = []
        self._spans: list[Span] = []
        self._styles: list[tuple[str, str]] = []
        self._active: list[int] = []
        self._length = 0
        self._space = False
        self._kind = "p"
        self._counters: list[int | None] = []
        self._marker = ""
        self._padding: dict[etree._Element, tuple[str, str]] = {}
        self._in_cell = False

    def _put(self, text: str, *, styled: bool = True) -> None:
        start = self._length
        self._parts.append(text)
        self._length += len(text)
        if styled:
            # A link with inline emphasis remains a single selectable range.
            for depth, (style, target) in enumerate(self._styles):
                if depth == len(self._active):
                    self._active.append(len(self._spans))
                    self._spans.append(Span(start, self._length, style, target))
                else:
                    i = self._active[depth]
                    self._spans[i] = Span(self._spans[i].start, self._length, style, target)

    def _text(self, raw: str | None) -> None:
        if not raw:
            return
        if self._kind == "pre":
            self._put(raw)
            return
        if self._in_cell:
            raw = raw.replace("\xa0", " ")
        text = _WS.sub(" ", raw)
        word = text.strip(" ")
        if not word:
            self._space = True
            return
        if self._marker:
            self._put(self._marker, styled=False)
            self._marker = ""
        if (
            self._parts
            and (self._space or text.startswith(" "))
            and not self._parts[-1].endswith((" ", "\n"))
        ):
            self._put(" ", styled=False)
        self._put(word)
        self._space = text.endswith(" ")

    def _flush(self) -> None:
        text = "".join(self._parts)
        if text.strip() and (self._kind != "list" or text.replace("│", "").strip()):
            pos = Position(self.index, len(self.blocks))
            self.blocks.append(Block(text, self._kind, self._spans))
            if self._kind in _HEADINGS:
                label = heading_title(self.blocks[-1])
                self.headings.append(Entry(label, pos, int(self._kind[1]) - 1))
                # Common Markdown renderers slugify headings and number duplicates.
                slug = re.sub(r"[^\w -]", "", label.lower()).replace(" ", "-")
                if slug:
                    n = self._slugs.get(slug, 0)
                    self._slugs[slug] = n + 1
                    self.targets.setdefault(f"{self.source}#{slug}" + (f"-{n}" if n else ""), pos)
        self._parts = []
        self._spans = []
        self._active.clear()
        self._space = False
        self._length = 0

    def _image(self, node: etree._Element) -> None:
        uri = (
            node.get("src")
            or node.get("xlink:href")
            or node.get("href")
            or node.get("data-src", "")
        )
        caption = compact(node.get("alt") or node.get("title") or node.get("aria-label", ""))
        if caption.casefold() == "decorative" or node.get("role") in {"presentation", "none"}:
            return
        if not caption and re.search(r"(?:^|[_/.-])cover(?:[._-]|$)", uri, re.IGNORECASE):
            caption = "Cover"
        if not uri or uri.startswith("#") and not self.source:
            self._text(caption)
            return
        key = uri if uri.lower().startswith("data:image/") else resolve(self.source, uri)
        if not key:
            self._text(caption)
            return
        self._flush()
        self.blocks.append(Block(caption, "image", image=key))

    def _list_item(self, node: etree._Element) -> None:
        current = self._counters[-1] if self._counters else None
        if current is None:
            marker = "• "
        else:
            current = _number(node.get("value", ""), current)
            marker = f"{current}. "
            self._counters[-1] = current + 1
        self._marker = "  " * max(0, len(self._counters) - 1) + marker

    def _link(self, node: etree._Element, roles: set[str]) -> None:
        key = resolve(self.source, node.get("href", ""), external=True)
        if not key:
            return
        self._styles.append(("link", key))
        if roles & {"doc-backlink", "footnote-backref", "backlink", "label"}:
            return
        if (
            roles & _NOTE_REF
            or ("superscript", "") in self._styles
            or node.find("sup") is not None
            or _NOTE_ID.search(key)
        ):
            self.references.add(key)

    def _printed_note(self, start: int, text: str) -> None:
        """Older editions sometimes print an asterisk in place of a hyperlink."""
        match = _PRINT_MARK.match(text)
        if not match or not start:
            return
        # Only connect an unambiguous marker in the immediately preceding prose.
        previous = self.blocks[start - 1]
        marker = match[1]
        if previous.kind not in {"p", "quote", "verse"} or previous.text.count(marker) != 1:
            return
        offset = previous.text.index(marker)
        end = offset + len(marker)
        if not offset or any(s.href and s.start < end and s.end > offset for s in previous.spans):
            return
        key = f"{self.source}#peruse-printed-note-{start}"
        previous.spans.append(Span(offset, end, "link", key))
        self.targets[key] = Position(self.index, start)
        self.notes[key] = text

    def _visit(self, node: etree._Element) -> None:
        if not isinstance(node.tag, str):
            return
        tag = node.tag.rsplit(":", 1)[-1]
        if tag in _IGNORE:
            return
        roles = set(
            (node.get("epub:type", "") + " " + node.get("role", "") + " " + node.get("class", ""))
            .lower()
            .split()
        )
        if roles & {"doc-pagebreak", "pagebreak", "pagenum", "x-ebookmaker-pageno"}:
            # Suppress running folios, retaining their print-edition anchors.
            for marker in node.iter():
                if label := marker.get("id") or marker.get("name"):
                    self.targets[f"{self.source}#{clean(label)}"] = Position(
                        self.index, len(self.blocks), self._length
                    )
            return
        note = tag != "a" and bool(roles & _NOTE)
        if not note and (
            "hidden" in node.attrib
            or node.get("aria-hidden") == "true"
            or _HIDE.search(node.get("style", ""))
        ):
            return
        boundary = (tag in _BREAKS or note) and self._kind != "pre"
        previous_kind = self._kind
        caption = tag == "figcaption" or "caption" in roles
        if boundary:
            self._flush()
            if tag in _HEADINGS or tag in {"pre", "verse"}:
                self._kind = tag
            elif caption:
                self._kind = "caption"
            elif tag == "blockquote":
                self._kind = "quote"
            elif tag == "table":
                self._padding.update(table_cells(node))
                # Some illustrated editions typeset the plate legend in a
                # separate, explicitly labeled one-cell table under the art.
                summary = node.get("data-summary") or node.get("summary", "")
                if summary.strip().casefold() == "caption":
                    self._kind = "caption"
            elif tag == "tr" and self._kind != "caption":
                self._kind = "list"
            elif tag == "li":
                self._kind = "list"
                self._list_item(node)
            elif tag in {"ol", "ul"}:
                self._counters.append(_number(node.get("start", ""), 1) if tag == "ol" else None)
        in_cell = self._in_cell
        if tag in {"td", "th"}:
            self._in_cell = True
            before, after = self._padding.get(node, ("  │  " if self._parts else "", ""))
            if before:
                self._put(before, styled=False)
        start = len(self.blocks)
        anchor = node.get("id") or node.get("xml:id") or node.get("name")
        if anchor:
            key = f"{self.source}#{clean(anchor)}"
            offset = self._length + int(bool(self._space and self._length))
            self.targets[key] = Position(self.index, start, offset)
        style_depth = len(self._styles)
        if caption and not boundary and self._kind in _HEADINGS:
            self._styles.append(("caption", ""))
        if tag in _INLINE:
            self._styles.append((_INLINE[tag], ""))
        if css := node.get("style"):
            for style, pattern in _CSS.items():
                if pattern.search(css) and (style, "") not in self._styles:
                    self._styles.append((style, ""))
        if tag == "a" and node.get("href"):
            self._link(node, roles)
        if tag == "br":
            self._put("\n")
            self._space = False
        elif tag == "hr":
            self._flush()
            self.blocks.append(Block("―", "rule"))
        elif tag in {"img", "image"}:
            self._image(node)
        else:
            if tag == "q":
                self._text("“")
            self._text(node.text)
            for child in node:
                self._visit(child)
                self._text(child.tail)
            if tag == "q":
                self._text("”")
        del self._styles[style_depth:]
        del self._active[style_depth:]
        if tag in {"td", "th"}:
            if after:
                self._put(after, styled=False)
            self._in_cell = in_cell
        if boundary:
            self._flush()
            if (
                "bodymatter" in node.get("epub:type", "").split()
                and start < len(self.blocks)
                and (self.start is None or start < self.start.block)
            ):
                self.start = Position(self.index, start)
            if note and (text := _note_text(self.blocks[start:])):
                if anchor:
                    self.notes[key] = text
                elif (inner := node.find(".//*[@id]")) is not None:
                    self.notes[f"{self.source}#{clean(inner.get('id'))}"] = text
                elif tag == "p":
                    self._printed_note(start, text)
            if tag in {"ol", "ul"}:
                self._counters.pop()
            if tag == "li":
                self._marker = ""
            self._kind = previous_kind
        if caption and (marker := _empty_plate(node)):
            count = len(self.blocks) - start
            if count or self._kind in _HEADINGS:
                keys = tuple(f"{self.source}#{clean(k)}" for k in (marker, anchor) if k)
                self.plates.append(OmittedPlate(Position(self.index, start), count, keys))

    def render(self, root: etree._Element) -> None:
        prepare(root)
        self._visit(root)
        self._flush()
        # An empty anchor at a paragraph boundary or EOF still needs a valid position.
        for key, pos in self.targets.items():
            if self.blocks and pos.block >= len(self.blocks):
                last = self.blocks[-1]
                self.targets[key] = Position(self.index, len(self.blocks) - 1, len(last.text))
            elif self.blocks and pos.offset > len(self.blocks[pos.block].text):
                self.targets[key] = Position(
                    self.index, pos.block, len(self.blocks[pos.block].text)
                )


class Flow:
    """Join spine documents, retaining separately addressable notes and anchors."""

    def __init__(self, meta: Metadata):
        self.sections: list[Section] = []
        self.book = Book(meta, self.sections, image=image_loader())
        self.plates: list[OmittedPlate] = []
        self._references: set[str] = set()

    def add(self, root: etree._Element, source: str = "", title: str = "") -> None:
        index = len(self.sections)
        result = _Blocks(source, index)
        result.render(root)
        if not result.blocks:
            return
        heading = result.headings[0].title if result.headings else ""
        fallback = f"Section {index + 1}" if source else self.book.meta.title
        label = title or heading or content(root.find("head/title")) or fallback
        self.sections.append(Section(label, result.blocks))
        self.book.start = self.book.start or result.start
        self.book.targets.update(result.targets)
        self.book.notes.update(result.notes)
        self.plates.extend(result.plates)
        self._references.update(result.references)
        self.book.toc.extend(result.headings or [Entry(label, Position(index))])

    def finish(self) -> Book:
        if not self.sections:
            raise BookError("This document contains no readable text or images.")
        _gutenberg(self.book)
        if self.book.start == Position():
            self.book.start = None  # No front matter to navigate.
        for key in self._references - self.book.notes.keys():
            pos = self.book.targets.get(key)
            if not pos:
                continue
            blocks = self.sections[pos.section].blocks
            index = pos.block
            if blocks[index].kind in _HEADINGS and index + 1 < len(blocks):
                index += 1
            if text := _note_text([blocks[index]]):
                self.book.notes[key] = text
        return self.book
