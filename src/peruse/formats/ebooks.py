"""Public importers for reflowable books and stand-alone text documents."""

from __future__ import annotations

import bz2
import gzip
import re
import zlib
from contextlib import contextmanager
from pathlib import Path
from zipfile import BadZipFile

from lxml import etree

from ..model import Block, Book, BookError, Entry, Metadata, Position, Section
from . import ebook_epub
from .ebook_io import compact, content, decode, html, image_loader, local_image, read
from .ebook_markup import Flow

_EPUB = (".epub", ".epub3")
_FB2 = (".fb2", ".fb2.zip")
_HTML = (".htm", ".html", ".xhtml")
_MD = (".md", ".markdown", ".mdown")
_TXT = (".txt", ".text", ".txt.gz", ".txt.bz2")
EXTENSIONS = {*_EPUB, *_FB2, *_HTML, *_MD, *_TXT}


def _markup_meta(root: etree._Element, fallback: str) -> Metadata:
    fields = {}
    for node in root.iter("meta"):
        name = node.get("name", "").lower().removeprefix("dc.")
        fields[name] = compact(node.get("content", ""))
    return Metadata(
        content(root.find("head/title"))
        or fields.get("title")
        or content(root.find(".//h1"))
        or fallback,
        fields.get("author") or fields.get("creator", ""),
        root.get("lang") or root.get("xml:lang") or fields.get("language", ""),
        fields.get("description", ""),
        publisher=fields.get("publisher", ""),
        date=fields.get("date", ""),
    )


def _markup(root: etree._Element, meta: Metadata) -> Book:
    flow = Flow(meta)
    flow.add(root)
    return flow.finish()


def html_book(markup: str, title: str) -> Book:
    """Convert a string without fetching local files or following links."""
    root = html(markup)
    meta = _markup_meta(root, title)
    if title:
        meta.title = title
    return _markup(root, meta)


def _markdown_meta(text: str, fallback: str) -> tuple[Metadata, str]:
    fields = {}
    # Keep an ordinary horizontal rule unless there is a metadata header.
    if header := re.match(r"^---[ \t]*\n(.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|$)", text, re.DOTALL):
        for line in header[1].splitlines():
            name, sep, value = line.partition(":")
            if sep and name.isidentifier():
                fields[name.lower()] = compact(value).strip("\"'")
        if fields:
            text = text[header.end() :]
    heading = re.search(r"^ {0,3}#[ \t]+([^\n]+)|^([^\n]+)\n=+[ \t]*$", text, re.MULTILINE)
    label = compact(heading[1] or heading[2]).rstrip("# ") if heading else fallback
    return Metadata(
        fields.get("title") or label,
        fields.get("author", ""),
        fields.get("lang") or fields.get("language", ""),
        fields.get("description", ""),
        fields.get("series", ""),
        fields.get("number", ""),
        fields.get("publisher", ""),
        fields.get("date", ""),
    ), text


def _markdown(text: str, meta: Metadata) -> Book:
    from markdown_it import MarkdownIt
    from mdit_py_plugins.footnote import footnote_plugin

    parser = MarkdownIt("commonmark").enable(["table", "strikethrough"]).use(footnote_plugin)
    return _markup(html(parser.render(text)), meta)


def _text_meta(text: str, fallback: str) -> Metadata:
    header = text[:8192]
    fields = {
        name.lower(): compact(value)
        for name, value in re.findall(
            r"^(Title|Author|Language|Release date):[ \t]*(.+)$",
            header,
            re.IGNORECASE | re.MULTILINE,
        )
    }
    title = fields.get("title", "")
    if not title and (
        gutenberg := re.search(
            r"^The Project Gutenberg eBook of (.+)$", header, re.IGNORECASE | re.MULTILINE
        )
    ):
        title = compact(gutenberg[1])
    return Metadata(
        title or fallback,
        fields.get("author", ""),
        fields.get("language", ""),
        date=fields.get("release date", ""),
    )


_CHAPTER = re.compile(
    r"^(?:(?:chapter|part|book|act|scene|volume|section|canto|chapitre|capítulo|kapitel|глава)\b"
    r"(?=$|\s+[^\W_]+|[:.])"
    r"|(?:preface|foreword|introduction|prologue|epilogue|afterword|acknowledg(?:e)?ments|appendix|contents)\b"
    r"|第[一二三四五六七八九十百千〇零0-9]+[章节回節巻卷部])",
    re.IGNORECASE,
)
_SEPARATOR = re.compile(r"^(?:[-_*~•·][ \t]*){3,}$")


def _plain(text: str, meta: Metadata) -> Book:
    blocks: list[Block] = []
    toc: list[Entry] = []
    lines: list[str] = []

    def flush() -> None:
        if not lines:
            return
        if len(lines) > 1 and all(line.startswith(("    ", "\t")) for line in lines):
            blocks.append(Block("\n".join(lines).expandtabs(4), "pre"))
        elif len(lines) > 1 and max(len(line) for line in lines) < 48:
            blocks.append(Block("\n".join(line.strip() for line in lines), "verse"))
        else:
            blocks.append(Block(" ".join(line.strip() for line in lines)))
        lines.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
        elif len(line) < 120 and _CHAPTER.match(line):
            flush()
            toc.append(Entry(line, Position(0, len(blocks))))
            blocks.append(Block(line, "h1"))
        elif _SEPARATOR.fullmatch(line):
            flush()
            blocks.append(Block("―", "rule"))
        elif re.match(r"^(?:[•*-]|[0-9]+\.)\s+\S", line):
            flush()
            blocks.append(Block(line, "list"))
        else:
            lines.append(raw.rstrip())
    flush()
    if not blocks:
        raise BookError("This text file is empty.")
    return Book(meta, [Section(meta.title, blocks)], toc or [Entry(meta.title, Position())])


def _standalone(path: Path, *, sample: bool) -> Metadata | Book:
    name = path.name.lower()
    opener = gzip.open if name.endswith(".gz") else bz2.open if name.endswith(".bz2") else open
    with opener(path, "rb") as stream:
        text = decode(read(stream, sample=sample), markup=name.endswith(_HTML), sample_only=sample)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if name.endswith(_HTML):
        root = html(text)
        meta = _markup_meta(root, path.stem)
        if sample:
            return meta
        book = _markup(root, meta)
    elif name.endswith(_MD):
        meta, body = _markdown_meta(text, path.stem)
        if sample:
            return meta
        book = _markdown(body, meta)
    elif name.endswith(_TXT):
        fallback = Path(path.stem).stem if name.endswith((".gz", ".bz2")) else path.stem
        meta = _text_meta(text, fallback)
        return meta if sample else _plain(text, meta)
    else:
        raise BookError(f"Unsupported book format for {path.name}.")
    book.image = image_loader(lambda key: local_image(path.parent, key))
    return book


@contextmanager
def _diagnostics(path: Path):
    try:
        yield
    except (BadZipFile, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise BookError(f"{path.name} is not a complete archive. Try another copy.") from error
    except (etree.LxmlError, UnicodeError, ValueError) as error:
        raise BookError(f"{path.name} has invalid markup or encoding. Try another copy.") from error
    except NotImplementedError as error:
        raise BookError("Unsupported archive compression. Try a standard ZIP copy.") from error
    except OSError as error:
        raise BookError(f"Could not read {path.name}. {error.strerror or error}") from error


def metadata(path: Path) -> Metadata:
    """Read just the package, description or first 128 KiB for library scans."""
    with _diagnostics(path):
        if path.name.lower().endswith(_EPUB):
            return ebook_epub.metadata(path)
        if path.name.lower().endswith(_FB2):
            from . import ebook_fb2

            return ebook_fb2.metadata(path)
        return _standalone(path, sample=True)


def open_book(path: Path) -> Book:
    with _diagnostics(path):
        if path.name.lower().endswith(_EPUB):
            return ebook_epub.open_book(path)
        if path.name.lower().endswith(_FB2):
            from . import ebook_fb2

            return ebook_fb2.open_book(path)
        return _standalone(path, sample=False)
