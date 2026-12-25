"""Standalone images and comics. No archive member is extracted to a path."""

from __future__ import annotations

import re
import tarfile
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path, PurePosixPath
from threading import RLock
from typing import BinaryIO
from zipfile import ZipFile, is_zipfile

from lxml import etree
from PIL import Image, ImageOps

from ..model import Book, BookError, Entry, Metadata, Position
from .doc_common import MAX_IMAGE, MAX_PAGES, Pages, label, page_toc, picture, xml
from .ebook_io import member, read

IMAGES = {
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".tiff",
    ".tif",
    ".jp2",
    ".j2k",
    ".avif",
}
COMICS = {".cbz", ".cbt", ".cbr", ".cb7"}
_FORMATS = ("JPEG", "JPEG2000", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF")


def _open(source: Path | BinaryIO) -> Image.Image:
    try:
        Image.init()
        return Image.open(source, formats=tuple(f for f in _FORMATS if f in Image.OPEN))
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise BookError("Unreadable image. Check the file and Pillow's codec support.") from exc


def decode(source: Path | BinaryIO, width: int = 0, index: int = 0) -> Image.Image:
    """Detach the returned image from its source and honor camera rotation."""
    with _open(source) as im:
        im.seek(index)
        if max(im.size) > 65_535 or im.width * im.height > 64_000_000:
            raise BookError("This image is too large to display safely.")
        width = min(4096, max(1, width or 2400))
        # Let JPEG's decoder subsample before allocating the full pixel buffer.
        if im.format == "JPEG":
            im.draft("RGB", (width, max(1, im.height * width // im.width)))
        ImageOps.exif_transpose(im, in_place=True)
        im.thumbnail((width, 6144), Image.Resampling.LANCZOS, reducing_gap=2.0)
        if "A" in im.getbands() or "transparency" in im.info:
            rgba = im.convert("RGBA")
            page = Image.new("RGB", rgba.size, "white")
            page.paste(rgba, mask=rgba.getchannel("A"))
            return page
        return im.convert("RGB")


def _natural(name: str):
    return tuple(
        (0, int(s)) if s.isdecimal() and len(s) < 32 else (1, s)
        for s in re.split(r"(\d+)", name.casefold())
    )


def _visible(name: str) -> bool:
    return not any(p.startswith(".") or p == "__MACOSX" for p in PurePosixPath(name).parts)


def _info(data: bytes, title: str, count: int) -> tuple[Metadata, dict[int, str]]:
    root = xml(data)

    def field(tag: str) -> str:
        return label(root.findtext(tag))

    series, issue = field("Series"), field("Number")
    if series:
        title = f"{series} #{issue}" if issue else series
    meta = Metadata(
        field("Title") or title,
        field("Writer") or field("Penciller"),
        field("LanguageISO"),
        field("Summary"),
        series,
        issue,
        field("Publisher"),
        field("Year"),
    )
    marks = {}
    for page in root.iter("Page"):
        key, mark = page.get("Image", ""), label(page.get("Bookmark"))
        if mark and key.isdecimal() and len(key) <= 9 and int(key) < count:
            marks[int(key)] = mark
    return meta, marks


class _Archive:
    """ZIP and tar give random access. For RAR/7z keep only a directory in memory."""

    def __init__(self, path: Path, stack: ExitStack):
        self.path = path
        self.lock = RLock()
        self.zip = None
        self.tar = None
        if path.suffix.lower() == ".cbz" or is_zipfile(path):
            self.zip = stack.enter_context(ZipFile(path))
            names = (f.filename for f in self.zip.infolist() if not f.is_dir())
        elif path.suffix.lower() == ".cbt":
            self.tar = stack.enter_context(tarfile.open(path, "r:"))  # noqa: SIM115
            names = (f.name for f in self.tar if f.isfile())
        else:
            names = self._other_names()

        self.pages = []
        self.meta = Metadata(path.stem)
        self.marks = {}
        info = None
        for i, name in enumerate(names):
            if i > MAX_PAGES:
                raise BookError("This archive has too many files to read safely.")
            p = PurePosixPath(name.replace("\\", "/"))
            if not _visible(str(p)):
                continue
            if p.suffix.lower() in IMAGES:
                self.pages.append(name)
            elif p.name.lower() == "comicinfo.xml":
                info = name
        self.pages.sort(key=_natural)
        if info:
            try:
                self.meta, self.marks = _info(self.read(info, 2 << 20), path.stem, len(self.pages))
            except (etree.XMLSyntaxError, OSError, BookError, ValueError):
                pass  # A damaged descriptive file should not hide good pages.

    def _stream(self):
        try:
            import libarchive
        except (ImportError, OSError, TypeError, AttributeError) as exc:
            raise BookError("CBR and CB7 need libarchive and the 'comics' extra.") from exc
        with self.path.open("rb") as f:
            if not f.read(8).startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c")):
                raise BookError("This is not a readable RAR or 7z comic.")
        return libarchive.file_reader(str(self.path), filter_name="none")

    def _other_names(self):
        with self._stream() as archive:
            for item in archive:
                if item.isfile and isinstance(item.pathname, str):
                    yield item.pathname

    def read(self, name: str, limit: int) -> bytes:
        with self.lock:
            if self.zip:
                return member(self.zip, name, limit)
            if self.tar:
                item = self.tar.getmember(name)
                if not item.isfile():
                    raise BookError("This comic page is not a regular file.")
                with self.tar.extractfile(item) as f:
                    return read(f, limit)
            with self._stream() as archive:
                for item in archive:
                    if item.isfile and item.pathname == name:
                        data = BytesIO()
                        for block in item.get_blocks():
                            if data.tell() + len(block) > limit:
                                raise BookError("This comic page is too large to display safely.")
                            data.write(block)
                        return data.getvalue()
        raise BookError("Missing comic page.")


def metadata(path: Path) -> Metadata:
    # Solid archives can require decoding the entire comic to reach ComicInfo.
    if path.suffix.lower() == ".cbz":
        with ZipFile(path) as archive:
            for info in archive.infolist():
                if PurePosixPath(info.filename).name.lower() == "comicinfo.xml":
                    return _info(member(archive, info.filename, 2 << 20), path.stem, 0)[0]
    return Metadata(path.stem)


def open_book(path: Path) -> Book:
    with ExitStack() as resources:
        marks = {}
        archive = None
        if path.suffix.lower() in COMICS:
            archive = _Archive(path, resources)
            count, meta, marks = len(archive.pages), archive.meta, archive.marks
        else:
            with _open(path) as im:
                count = im.n_frames if im.format == "TIFF" else 1
            meta = Metadata(path.stem)

        def page(index: int, width: int) -> Image.Image:
            if not 0 <= index < count:
                raise IndexError(index)
            try:
                if archive is not None:
                    return decode(BytesIO(archive.read(archive.pages[index], MAX_IMAGE)), width)
                return decode(path, width, index)
            except BookError:
                raise
            except Exception as exc:
                raise BookError(f"Cannot decode page {index + 1}.") from exc

        sections = Pages(count, lambda i: picture(i, marks.get(i, "")))
        toc = [Entry(title, Position(i)) for i, title in sorted(marks.items())] or page_toc(count)
        return Book(
            meta,
            sections,
            toc,
            image=lambda key: page(int(key), 2400),
            page=page,
            close=resources.pop_all().close,
        )
