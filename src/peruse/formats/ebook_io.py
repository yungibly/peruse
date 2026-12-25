"""Bounded, offline input for reflowable books."""

from __future__ import annotations

import base64
import codecs
import io
import posixpath
import re
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, unquote_to_bytes, urlsplit
from zipfile import BadZipFile, ZipFile

from lxml import etree
from PIL import Image, ImageOps

from ..model import BookError

SAMPLE = 128 * 1024
MAX_TEXT = 64 * 1024 * 1024
MAX_IMAGE = 32 * 1024 * 1024
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_ENCODING = re.compile(rb"""(?:encoding|charset)\s*=\s*["']?([a-zA-Z0-9_.-]+)""", re.IGNORECASE)


def clean(value: str) -> str:
    return _CONTROLS.sub("", value)


def compact(value: str) -> str:
    return " ".join(clean(value).split())


def content(node: etree._Element | None) -> str:
    if node is None:
        return ""
    if not len(node):
        return compact(node.text or "")
    parts = []
    for event, child in etree.iterwalk(node, events=("start", "end")):
        if event == "start":
            parts.append(child.text or "")
        elif child is not node:
            if child.tag in {"br", "p", "div", "li"}:
                parts.append(" ")
            parts.append(child.tail or "")
    return compact("".join(parts))


def _decode_legacy(data: bytes) -> str:
    from charset_normalizer import from_bytes

    sample = data[:SAMPLE]
    # Statistical detectors often mistake short Western strings for UTF-16
    # or Cyrillic. Prefer Windows punctuation when most bytes are ASCII.
    high = sum(byte > 127 for byte in sample)
    if high <= max(1, len(sample) // 8) or (
        high <= len(sample) // 2 and re.search(rb"[\x80-\x9f]", sample)
    ):
        return data.decode("cp1252", "replace")
    matches = from_bytes(sample)
    guess = matches.best()
    encoding = guess.encoding if guess else "cp1252"
    if (
        encoding.startswith("utf_16")
        or encoding in {"cp037", "cp1006"}
        or encoding == "cp1250"
        and any(match.encoding == "cp1252" for match in matches)
    ):
        encoding = "cp1252"
    return data.decode(encoding, "replace")


def decode(data: bytes, *, markup: bool = False, sample_only: bool = False) -> str:
    """Prefer a BOM or declared charset, then UTF-8 and legacy text encodings."""
    for bom, encoding in (
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
        (codecs.BOM_UTF8, "utf-8-sig"),
    ):
        if data.startswith(bom):
            return clean(data.decode(encoding, "replace"))
    sample = data[:4096]
    if b"\x00" in sample:
        for offset, encoding in ((1, "utf-16-le"), (0, "utf-16-be")):
            if sample[offset::2].count(b"\x00") > len(sample) // 5:
                return clean(data.decode(encoding, "replace"))
        if sample.count(b"\x00") > len(sample) / 50:
            raise BookError("This looks like a binary file. Open a plain-text copy instead.")
    if markup and (match := _ENCODING.search(sample)):
        name = match.group(1).decode("ascii").lower()
        if name in {"latin1", "iso-8859-1"}:
            name = "cp1252"
        try:
            return clean(data.decode(name, "replace"))
        except (LookupError, UnicodeError, ValueError):
            pass
    try:
        return clean(data.decode("utf-8"))
    except UnicodeDecodeError as error:
        if sample_only and len(data) == SAMPLE and error.reason == "unexpected end of data":
            return clean(data[: error.start].decode("utf-8"))
        return clean(_decode_legacy(data))


def xml(data: bytes, *, partial: bool = False) -> etree._Element:
    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        recover=partial,
        remove_comments=True,
        remove_pis=True,
    )
    root = etree.fromstring(data, parser)
    if root is None:
        raise BookError("This book has no readable XML content.")
    # OPF, NCX and FB2 files in the wild use a mixture of default and named namespaces.
    for node in root.iter():
        if isinstance(node.tag, str):
            node.tag = etree.QName(node).localname
    return root


def html(markup: str) -> etree._Element:
    markup = re.sub(r"^\s*<\?xml[^>]*\?>", "", clean(markup), count=1, flags=re.IGNORECASE)
    parser = etree.HTMLParser(no_network=True, remove_comments=True, remove_pis=True)
    root = etree.HTML(markup, parser)
    if root is None:
        raise BookError("This document has no readable HTML content.")
    return root


def read(stream: BinaryIO, limit: int = MAX_TEXT, *, sample: bool = False) -> bytes:
    data = stream.read(SAMPLE if sample else limit + 1)
    if len(data) > limit:
        raise BookError("This book contains an unusually large file. Try splitting it into parts.")
    return data


def member(archive: ZipFile, name: str, limit: int = MAX_TEXT, *, sample: bool = False) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise BookError(f"The book is missing {compact(name)[:120]}. Try another copy.") from None
    if info.flag_bits & 1:
        raise BookError("This book is encrypted. Open a DRM-free copy instead.")
    if not sample and info.file_size > limit:
        raise BookError("This book contains an unusually large file. Try splitting it into parts.")
    with archive.open(info) as stream:
        return read(stream, limit, sample=sample)


def resolve(source: str, uri: str, *, external: bool = False) -> str:
    """Resolve a book link inside a virtual root. Never resolve a filesystem URL."""
    try:
        url = urlsplit(clean(uri.strip()))
    except ValueError:
        return ""
    if url.scheme or url.netloc:
        if external and url.scheme in {"http", "https", "mailto"}:
            return clean(uri.strip())
        return ""
    path = unquote(url.path).replace("\\", "/")
    path = posixpath.join(posixpath.dirname(source), path) if path else source
    path = posixpath.normpath(path.lstrip("/")) if path else ""
    if path == ".." or path.startswith("../") or "\x00" in path:
        return ""
    fragment = clean(unquote(url.fragment))
    return path + ("#" + fragment if fragment else "")


def local_image(base: Path, key: str) -> bytes:
    base = base.resolve()
    path = (base / key).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise BookError("This image is outside the book folder or no longer available.")
    with path.open("rb") as stream:
        return read(stream, MAX_IMAGE)


def image_loader(fetch: Callable[[str], bytes] | None = None) -> Callable[[str], Image.Image]:
    """Decode raster images on demand, without invoking external programs."""

    def load(key: str, depth: int = 0) -> Image.Image:
        if depth > 2:
            raise BookError("This image contains a cycle of nested references.")
        try:
            if key.lower().startswith("data:image/"):
                header, payload = key.split(",", 1)
                if len(payload) > MAX_IMAGE * 2:
                    raise BookError("This embedded image is too large to display.")
                data = unquote_to_bytes(payload)
                if ";base64" in header.lower():
                    data = base64.b64decode(data)
            elif fetch:
                data = fetch(key)
            else:
                raise BookError("The image is unavailable.")
            if len(data) > MAX_IMAGE:
                raise BookError("This image is too large to display.")
            if data[:1024].lstrip(codecs.BOM_UTF8 + b" \t\n\r").startswith(b"<"):
                from .ebook_svg import picture

                return picture(data, key, lambda ref: load(ref, depth + 1))
            with Image.open(
                io.BytesIO(data), formats=("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF", "AVIF")
            ) as source:
                if source.width * source.height > 36_000_000:
                    raise BookError("This image is too large to display.")
                return ImageOps.exif_transpose(source)
        except (
            ValueError,
            OSError,
            SyntaxError,
            KeyError,
            BadZipFile,
            Image.DecompressionBombError,
        ) as error:
            raise BookError(
                "This image is missing, damaged, or in an unsupported format."
            ) from error

    return load
