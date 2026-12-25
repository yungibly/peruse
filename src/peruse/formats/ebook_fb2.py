"""FictionBook's XML vocabulary, including poems, secondary bodies and artwork."""

from __future__ import annotations

import base64
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from lxml import etree

from ..model import Book, BookError, Metadata
from .ebook_io import compact, content, image_loader, member, read, xml
from .ebook_markup import Flow

_XLINK = "{http://www.w3.org/1999/xlink}href"
_TAGS = {
    "emphasis": "em",
    "strikethrough": "s",
    "cite": "blockquote",
    "epigraph": "blockquote",
    "poem": "div",
    "stanza": "verse",
    "v": "span",
    "text-author": "p",
    "empty-line": "br",
}


def _load(path: Path, *, sample: bool) -> etree._Element:
    if path.name.lower().endswith((".zip", ".fbz")):
        with ZipFile(path) as archive:
            names = [
                name
                for name in archive.namelist()
                if name.lower().endswith(".fb2") and not name.startswith("__MACOSX/")
            ]
            if not names:
                raise BookError("This archive contains no FictionBook (.fb2) document.")
            data = member(archive, names[0], sample=sample)
    else:
        with path.open("rb") as stream:
            data = read(stream, sample=sample)
    root = xml(data, partial=sample)
    if root.tag != "FictionBook":
        raise BookError("This is not a FictionBook document. Try another copy.")
    return root


def _author(node: etree._Element) -> str:
    return compact(
        " ".join(content(node.find(field)) for field in ("first-name", "middle-name", "last-name"))
    ) or content(node.find("nickname"))


def _metadata(root: etree._Element, path: Path) -> Metadata:
    info = root.find("description/title-info")
    fallback = Path(path.stem).stem if path.suffix.lower() == ".zip" else path.stem
    if info is None:
        return Metadata(fallback)
    sequence = info.find("sequence")
    date = info.find("date")
    return Metadata(
        content(info.find("book-title")) or fallback,
        ", ".join(filter(None, map(_author, info.findall("author")))),
        content(info.find("lang")),
        content(info.find("annotation")),
        compact(sequence.get("name", "")) if sequence is not None else "",
        compact(sequence.get("number", "")) if sequence is not None else "",
        content(root.find("description/publish-info/publisher")),
        content(date)
        or (date.get("value", "") if date is not None else "")
        or content(root.find("description/publish-info/year")),
    )


def metadata(path: Path) -> Metadata:
    return _metadata(_load(path, sample=True), path)


def _convert(body: etree._Element) -> None:
    notes = body.get("name", "").lower() in {"notes", "comments", "footnotes"}
    for node in body.iter():
        tag = node.tag
        if tag in {"title", "subtitle"}:
            level = max(1, sum(1 for _ in node.iterancestors("section")))
            if tag == "subtitle":
                level += 1
            node.tag = "p" if notes else f"h{min(6, level)}"
            for index, line in enumerate(node.findall("p")):
                line.tag = "span"
                if index:
                    line.addprevious(etree.Element("br"))
        elif tag == "section" and notes and node.get("id"):
            node.set("role", "doc-footnote")
        elif tag == "stanza":
            for index, line in enumerate(node.findall("v")):
                if index:
                    line.addprevious(etree.Element("br"))
            node.tag = "verse"
        elif tag in {"image", "a"}:
            ref = node.get(_XLINK) or node.get("href", "")
            if tag == "a":
                node.set("href", ref)
                if node.get("type") == "note":
                    node.set("role", "doc-noteref")
            elif ref.startswith("#"):
                node.set("src", "embedded/" + quote(ref[1:], safe=""))
            else:
                node.tag = "span"
                node.text = node.get("alt", "")
        elif tag in _TAGS:
            node.tag = _TAGS[tag]


def open_book(path: Path) -> Book:
    root = _load(path, sample=False)
    flow = Flow(_metadata(root, path))
    images = {
        "embedded/" + node.get("id"): node.text
        for node in root.iter("binary")
        if node.get("id") and node.text
    }
    article = etree.Element("article")
    cover = root.find("description/title-info/coverpage")
    if cover is not None:
        _convert(cover)
        article.append(cover)
    for body in root.findall("body"):
        _convert(body)
        article.append(body)
    flow.add(article)
    book = flow.finish()
    book.image = image_loader(lambda key: base64.b64decode(images[key]))
    return book
