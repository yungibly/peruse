"""Document dispatch. Optional converters are local executables, never shell commands."""

from __future__ import annotations

import re
import shutil
import subprocess
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import RLock
from zipfile import BadZipFile

from lxml import etree
from PIL import Image

from ..model import Block, Book, BookError, Entry, Metadata, Position, Section
from . import doc_images
from .doc_common import MAX_IMAGE, MAX_XML, Pages, clean, label, page_toc, picture
from .ebook_io import read as read_bytes

_LAYOUT = {".pdf", ".xps", ".oxps", ".svg"}
_OFFICE = {".docx", ".docm", ".odt", ".fodt"}
_SLIDES = {".pptx", ".pptm", ".ppsx", ".ppsm", ".odp", ".fodp"}
_PALM = {".mobi", ".azw", ".azw3", ".prc", ".pdb"}
_DJVU = {".djvu", ".djv"}
_CALIBRE = {".chm", ".azw4", ".lit", ".lrf", ".pml", ".pmlz", ".rb", ".snb", ".tcr"}
_PANDOC = {
    ".org": "org",
    ".rst": "rst",
    ".tex": "latex",
    ".latex": "latex",
    ".typ": "typst",
    ".textile": "textile",
    ".mediawiki": "mediawiki",
    ".wiki": "mediawiki",
    ".opml": "opml",
    ".muse": "muse",
    ".t2t": "t2t",
    ".docbook": "docbook",
    ".dbk": "docbook",
    ".ipynb": "ipynb",
}
EXTENSIONS = (
    doc_images.IMAGES
    | doc_images.COMICS
    | _LAYOUT
    | _OFFICE
    | _SLIDES
    | _PALM
    | _DJVU
    | _CALIBRE
    | _PANDOC.keys()
    | {".rtf", ".doc"}
)


def _run(tool: str, *args: str, limit: int = MAX_XML, timeout: int = 30) -> bytes:
    exe = shutil.which(tool)
    if not exe:
        raise BookError(f"Install {tool} to open this file.")
    with TemporaryFile() as out:
        try:
            subprocess.run(
                [exe, *args],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise BookError(f"{tool} took too long. Try a smaller document.") from exc
        except subprocess.CalledProcessError as exc:
            raise BookError(f"{tool} could not read this file. Try another copy.") from exc
        out.seek(0)
        return read_bytes(out, limit)


def _calibre(path: Path) -> Book:
    from . import ebooks

    if not shutil.which("ebook-convert"):
        raise BookError("Install Calibre (ebook-convert) for this format, or open an EPUB copy.")
    with ExitStack() as stack:
        folder = stack.enter_context(TemporaryDirectory(prefix="peruse-"))
        out = Path(folder) / "converted.epub"
        _run("ebook-convert", str(path.resolve()), str(out), timeout=120)
        book = ebooks.open_book(out)
        if book.meta.title in {"converted", "Unknown"}:
            book.meta.title = path.stem
        # Keep the converted EPUB available to its lazy image loader.
        if book.close:
            stack.callback(book.close)
        book.close = stack.pop_all().close
        return book


def _palm_header(path: Path) -> tuple[Metadata, bool, bool]:
    """Read the Palm database directory and, if present, MOBI/EXTH metadata."""
    with path.open("rb") as f:
        head = f.read(86)
        if head[60:68] not in {b"BOOKMOBI", b"TEXtREAd"} or len(head) < 86:
            raise ValueError("Not a PalmDOC or MOBI database")
        f.seek(int.from_bytes(head[78:82], "big"))
        record = f.read(128 * 1024)

    def integer(offset: int) -> int:
        return int.from_bytes(record[offset : offset + 4], "big")

    def text(data: bytes) -> str:
        encoding = "utf8" if integer(28) == 65001 else "cp1252"
        return label(data.split(b"\0", 1)[0].decode(encoding, "replace"))

    meta = Metadata(text(head[:32]) or path.stem)
    encrypted = head[60:68] == b"BOOKMOBI" and bool(int.from_bytes(record[12:14], "big"))
    if record[16:20] != b"MOBI":
        return meta, encrypted, False
    offset, length = integer(84), integer(88)
    meta.title = text(record[offset : offset + length]) or meta.title
    exth = 16 + integer(20)
    if record[exth : exth + 4] == b"EXTH":
        pos = exth + 12
        fields = {
            100: "author",
            101: "publisher",
            103: "description",
            106: "date",
            503: "title",
            524: "language",
        }
        for _ in range(min(1024, integer(exth + 8))):
            key, size = integer(pos), integer(pos + 4)
            if size < 8 or pos + size > len(record):
                break
            if key in fields and (value := text(record[pos + 8 : pos + size])):
                if key == 100 and meta.author:
                    value = f"{meta.author}, {value}"
                setattr(meta, fields[key], value)
            pos += size
    return meta, encrypted, integer(36) >= 8


def _palm(path: Path) -> Book:
    from . import doc_layout

    try:
        meta, encrypted, kf8 = _palm_header(path)
    except ValueError:
        return _calibre(path)
    if encrypted:
        raise BookError("This Kindle book is encrypted. Open a DRM-free copy instead.")
    if kf8 and shutil.which("ebook-convert"):
        return _calibre(path)
    try:
        return doc_layout.open_book(path, mobi=meta)
    except (RuntimeError, ValueError, BookError):
        return _calibre(path)


def _rtf_text(raw: bytes) -> str:
    from striprtf.striprtf import rtf_to_text

    charset = re.search(rb"\\ansicpg(\d{1,5})", raw[:4096])
    codec = "cp" + charset[1].decode() if charset else "cp1252"
    try:
        value = raw.decode(codec, "replace")
    except LookupError:
        value = raw.decode("cp1252", "replace")
    text = rtf_to_text(value, errors="replace")
    # RTF encodes astral characters as two signed UTF-16 code units.
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _rtf_meta(path: Path) -> Metadata:
    with path.open("rb") as f:
        header = f.read(64 * 1024)

    def field(name: bytes) -> str:
        match = re.search(rb"\{\\" + name + rb"\b\s*([^{}]*)\}", header)
        return label(_rtf_text(b"{" + match[1] + b"}")) if match else ""

    return Metadata(field(b"title") or path.stem, field(b"author"), description=field(b"subject"))


def _paragraphs(text: str) -> list[Block]:
    return [Block(s) for value in text.splitlines() if (s := label(value))]


def _text_book(text: str, meta: Metadata) -> Book:
    blocks = _paragraphs(text)
    if not blocks:
        raise BookError("This document contains no readable text.")
    return Book(meta, [Section(meta.title, blocks)], [Entry(meta.title, Position())])


def _djvu(path: Path) -> Book:
    if not all(shutil.which(cmd) for cmd in ("djvused", "ddjvu")):
        raise BookError("Install DjVuLibre (djvused and ddjvu) to read DjVu files.")
    source = str(path.resolve())
    count = int(_run("djvused", "-e", "n", source, limit=128))
    text = shutil.which("djvutxt")
    lock = RLock()

    def read(i: int) -> Section:
        if text:
            try:
                with lock:
                    data = _run("djvutxt", f"-page={i + 1}", source)
            except BookError:
                return picture(i)
            if blocks := _paragraphs(data.decode("utf-8", "replace")):
                return Section(f"Page {i + 1}", blocks)
        return picture(i)

    def page(i: int, width: int) -> Image.Image:
        if not 0 <= i < count:
            raise IndexError(i)
        size = f"-size={min(4096, max(1, width))}x6144"
        with lock:
            data = _run(
                "ddjvu", "-format=ppm", f"-page={i + 1}", size, source, "-", limit=MAX_IMAGE
            )
        with Image.open(BytesIO(data), formats=("PPM",)) as im:
            return im.convert("RGB")

    return Book(
        Metadata(path.stem),
        Pages(count, read),
        page_toc(count),
        image=lambda key: page(int(key), 1800),
        page=page,
        fixed_layout=True,
    )


def metadata(path: Path) -> Metadata:
    """Library scans never start converters or decode a volume's worth of pages."""
    ext = path.suffix.lower()
    try:
        if ext in _LAYOUT:
            from . import doc_layout

            return doc_layout.metadata(path)
        if ext in _PALM:
            return _palm_header(path)[0]
        if ext in _OFFICE or ext in _SLIDES:
            from . import doc_office

            return doc_office.metadata(path)
        if ext == ".rtf":
            return _rtf_meta(path)
        if ext in doc_images.COMICS:
            return doc_images.metadata(path)
    except (
        BookError,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        BadZipFile,
        etree.XMLSyntaxError,
    ):
        return Metadata(path.stem)  # Damaged files should remain discoverable.
    return Metadata(path.stem)


def open_book(path: Path) -> Book:
    ext = path.suffix.lower()
    if ext in _LAYOUT:
        from . import doc_layout

        return doc_layout.open_book(path)
    if ext in _SLIDES:
        from . import doc_slides

        return doc_slides.open_book(path)
    if ext in _OFFICE:
        from . import doc_office

        return doc_office.open_book(path)
    if ext in doc_images.COMICS or ext in doc_images.IMAGES:
        return doc_images.open_book(path)
    if ext in _PALM:
        return _palm(path)
    if ext in _DJVU:
        return _djvu(path)
    if ext in _CALIBRE:
        return _calibre(path)
    if ext in _PANDOC:
        from . import ebooks

        markup = _run(
            "pandoc",
            "--sandbox",
            "--wrap=none",
            "-f",
            _PANDOC[ext],
            "-t",
            "html5",
            str(path.resolve()),
        )
        return ebooks.html_book(clean(markup.decode("utf-8", "replace")), path.stem)
    if ext == ".doc":
        data = _run("antiword", "-m", "UTF-8.txt", "-w", "0", str(path.resolve()))
        return _text_book(data.decode("utf-8", "replace"), Metadata(path.stem))
    if ext == ".rtf":
        with path.open("rb") as f:
            return _text_book(_rtf_text(read_bytes(f, MAX_XML)), metadata(path))
    raise BookError(f"Unsupported document format {ext}.")
