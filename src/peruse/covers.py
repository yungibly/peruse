"""Offline shelf artwork. Only the selected book needs a thumbnail."""

from __future__ import annotations

import asyncio
import base64
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from PIL import Image

from .formats import doc_images, ebook_epub
from .formats.ebook_io import MAX_IMAGE, decode, html, image_loader, member, read, resolve, xml
from .graphics import cell_size, protocol
from .library import Item
from .model import BookError
from .screen import Graphic

_EPUB = {".epub", ".epub3", ".kepub"}
_FORMATS = _EPUB | doc_images.COMICS | doc_images.IMAGES | {".pdf", ".svg"}
# Enough for the largest preview at typical terminal cell sizes. Keeping
# one PNG per book also lets Kitty resize it without another upload.
_SIZE = (400, 480)


def _epub(archive: ZipFile) -> Image.Image:
    """Read the package and its cover, without reflowing any chapters."""
    opf, package = ebook_epub._package(archive)
    encrypted = ebook_epub._encrypted(archive)
    manifest = package.findall("manifest/item")
    legacy = {
        node.get("content")
        for node in package.findall("metadata/meta")
        if node.get("name", "").lower() == "cover" and node.get("content")
    }
    candidates = [n for n in manifest if "cover-image" in n.get("properties", "").split()]
    candidates.extend(n for n in manifest if n.get("id") in legacy)
    candidates.extend(n for n in package.findall("guide/reference") if n.get("type") == "cover")
    candidates.extend(
        n
        for n in manifest
        if n.get("id", "").lower() in {"cover", "cover-image", "coverpage"}
        or PurePosixPath(n.get("href", "")).stem.lower() in {"cover", "frontcover"}
    )

    def fetch(key):
        if key in encrypted:
            raise BookError("Encrypted cover")
        return member(archive, key, MAX_IMAGE)

    # Publishers sometimes designate a tiny thumbnail, but include the
    # corresponding full-size image for the actual cover page.
    def names():
        for node in candidates:
            if href := node.get("href"):
                name = resolve(opf, href).partition("#")[0]
                full = ebook_epub.full_image(name)
                if full != name:
                    yield full
                yield name

    seen = set()
    for name in names():
        if not name or name in seen or name not in archive.NameToInfo:
            continue
        if len(seen) >= 4:
            break
        seen.add(name)
        try:
            if name.lower().endswith((".xhtml", ".html", ".htm")):
                if name in encrypted:
                    continue
                root = html(decode(member(archive, name, 2 << 20), markup=True))
                image = next(root.iter("img", "image"), None)
                if image is None:
                    continue
                ref = image.get("src") or image.get("xlink:href") or image.get("href")
                if ref and ref.startswith("data:image/"):
                    return image_loader(fetch)(ref)
                if not ref or not (name := resolve(name, ref).partition("#")[0]):
                    continue
            if PurePosixPath(name).suffix.lower() in doc_images.IMAGES:
                return doc_images.decode(BytesIO(fetch(name)), _SIZE[0])
            return image_loader(fetch)(name)
        except (BookError, OSError, ValueError):
            continue
    raise BookError("No cover")


def _comic(path: Path) -> Image.Image:
    with ExitStack() as stack:
        comic = doc_images._Archive(path, stack)
        index = 0
        if comic.zip:
            # ComicInfo can identify a front cover after a bonus page.
            for name in comic.zip.namelist():
                if PurePosixPath(name).name.lower() != "comicinfo.xml":
                    continue
                try:
                    info = xml(comic.read(name, 2 << 20))
                    for page in info.iter("Page"):
                        if "FrontCover" in page.get("Type", ""):
                            number = int(page.get("Image", ""))
                            if 0 <= number < len(comic.pages):
                                index = number
                                break
                except (SyntaxError, BookError, OSError, ValueError):
                    pass
                break
        return doc_images.decode(BytesIO(comic.read(comic.pages[index], MAX_IMAGE)), _SIZE[0])


def _first_page(path: Path) -> Image.Image:
    # Share the reader's MuPDF lock. No text extraction, outline or OCR.
    from .formats import doc_layout

    pdf = doc_layout.mupdf
    with doc_layout._access(), pdf.open(path, filetype="pdf") as doc:
        page = doc[0]
        scale = min(_SIZE[0] / page.rect.width, _SIZE[1] / page.rect.height)
        try:
            pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples_mv)
        finally:
            pdf.TOOLS.store_shrink(100)


def _image(path: Path) -> Image.Image:
    suffix = path.suffix.lower()
    if suffix in _EPUB:
        with ZipFile(path) as archive:
            return _epub(archive)
    if suffix in doc_images.COMICS:
        return _comic(path)
    if suffix == ".pdf":
        return _first_page(path)
    if suffix == ".svg":
        with path.open("rb") as source:
            data = read(source, 8 << 20)
        return image_loader(lambda key: data if key == path.name else b"")(path.name)
    return doc_images.decode(path, _SIZE[0])


@dataclass(frozen=True, slots=True)
class Cover:
    width: int
    height: int
    data: str

    def fit(self, x, y, width, height) -> Graphic:
        cw, ch = cell_size()
        scale = min(width * cw / self.width, height * ch / self.height)
        w = max(1, round(self.width * scale / cw))
        h = max(1, round(self.height * scale / ch))
        return Graphic(x + (width - w) // 2, y + (height - h) // 2, w, h, protocol(), self.data)


def _thumbnail(path: Path, _stamp: tuple[int, ...]) -> Cover | None:
    try:
        with _image(path) as image, BytesIO() as buffer:
            image.thumbnail(_SIZE, Image.Resampling.LANCZOS, reducing_gap=2)
            image.info.clear()
            image.save(buffer, "PNG", compress_level=2)
            return Cover(*image.size, base64.b64encode(buffer.getbuffer()).decode("ascii"))
    except Exception:  # noqa: BLE001 - optional artwork must never interrupt library navigation
        return None


class Covers:
    """One worker and one pending selection, even during key repeat."""

    def __init__(self, app):
        self.app = app
        self.item: Item | None = None
        self.cover: Cover | None = None
        self.loading = False
        # Cache only the small encoded images, never decoded pages or open books.
        self._cached = lru_cache(maxsize=8)(_thumbnail)

    def clear(self):
        self.item = self.cover = None
        self._cached.cache_clear()

    def select(self, item: Item | None):
        if item and (item.missing or item.path.suffix.lower() not in _FORMATS):
            item = None
        if item is self.item:
            return
        self.cover = None
        self.item = item
        if item and not self.loading and self.app.running:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                self.item = None
                return
            self.loading = True
            self.app.run_task(self._work())

    def _load(self, path):
        try:
            info = path.stat()
            if path.suffix.lower() in doc_images.IMAGES and info.st_size > MAX_IMAGE:
                return None
            if stat.S_ISREG(info.st_mode):
                stamp = info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
                return self._cached(path, stamp)
        except OSError:
            pass
        return None

    def _visible(self, item):
        panel = self.app.panel
        return self.app.running and panel and panel.tag == "shelf" and panel.current() is item

    async def _work(self):
        try:
            while self.app.running and self.item:
                item = self.item
                # Skip intermediate rows. Let a running decode close its own
                # file before starting another, even when the user moves on.
                await asyncio.sleep(0.035)
                if item is not self.item:
                    continue
                if not self._visible(item):
                    self.item = None
                    return
                cover = await asyncio.to_thread(self._load, item.path)
                if self.item is item:
                    if self._visible(item):
                        self.cover = cover
                    else:
                        self.item = None
                    return
        finally:
            self.loading = False
