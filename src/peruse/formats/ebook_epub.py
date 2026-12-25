"""EPUB 2 and 3 package, reading order, navigation and linked resources."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

from ..model import Book, BookError, Entry, Metadata, Position
from .ebook_io import (
    MAX_IMAGE,
    MAX_TEXT,
    compact,
    content,
    decode,
    html,
    image_loader,
    member,
    resolve,
    xml,
)
from .ebook_markup import Flow, heading_title

_XHTML = {"application/xhtml+xml", "text/html", "application/x-dtbook+xml", "image/svg+xml"}
_NCX = "application/x-dtbncx+xml"
_PART = re.compile(r"^(?:(?:book|part|volume)\s+\w+|(?:first |second )?epilogue)\b", re.IGNORECASE)
_CHAPTER = re.compile(r"^chapter\s+\w+", re.IGNORECASE)


def _package(archive: ZipFile) -> tuple[str, etree._Element]:
    path = ""
    container = "META-INF/container.xml"
    if container in archive.NameToInfo:
        files = xml(member(archive, container, 1024 * 1024)).findall(".//rootfile")
        for item in files:
            path = resolve("", item.get("full-path", ""))
            if path in archive.NameToInfo:
                break
    if not path:
        path = next((name for name in archive.namelist() if name.lower().endswith(".opf")), "")
    if not path:
        raise BookError("This EPUB has no package document. Try another copy.")
    return path, xml(member(archive, path, 8 * 1024 * 1024))


def _metadata(package: etree._Element, fallback: str) -> Metadata:
    info = package.find("metadata")
    if info is None:
        return Metadata(fallback)
    fields = {node.get("name"): node.get("content", "") for node in info.iter("meta")}
    props = {
        (node.get("refines", ""), node.get("property")): content(node)
        for node in info.iter("meta")
        if node.get("property")
    }
    titles = [node for node in info.iter("title") if content(node)]
    main = next(
        (
            content(node)
            for node in titles
            if props.get(("#" + node.get("id", ""), "title-type")) == "main"
        ),
        "",
    )
    authors, creators = [], []
    for node in info.iter("creator"):
        name = content(node)
        if not name:
            continue
        creators.append(name)
        role = (
            node.get("{http://www.idpf.org/2007/opf}role")
            or node.get("role")
            or props.get(("#" + node.get("id", ""), "role"), "aut")
        )
        if role in {"aut", "author"}:
            authors.append(name)
    series = fields.get("calibre:series", "")
    number = fields.get("calibre:series_index", "")
    for node in info.iter("meta"):
        if node.get("property") != "belongs-to-collection":
            continue
        key = "#" + node.get("id", "")
        if props.get((key, "collection-type"), "series") == "series":
            series = content(node)
            number = props.get((key, "group-position"), "")
            break
    description = content(info.find(".//description"))
    if "<" in description and ">" in description:
        description = content(html(description))
    return Metadata(
        main or (content(titles[0]) if titles else fallback),
        ", ".join(dict.fromkeys(authors or creators)),
        content(info.find(".//language")),
        description,
        compact(series),
        compact(number),
        content(info.find(".//publisher")),
        content(info.find(".//date")),
    )


def metadata(path: Path) -> Metadata:
    with ZipFile(path) as archive:
        _, package = _package(archive)
        return _metadata(package, path.stem)


@dataclass(frozen=True, slots=True)
class _Item:
    path: str
    media: str
    properties: list[str]

    @property
    def readable(self) -> bool:
        return self.media in _XHTML or self.path.lower().endswith((".html", ".htm", ".xhtml"))


@dataclass(frozen=True, slots=True)
class _Link:
    label: str
    target: str
    depth: int


def _navigation(archive: ZipFile, item: _Item) -> tuple[list[_Link], str]:
    data = member(archive, item.path, 8 * 1024 * 1024)
    links = []
    start = ""
    if item.media == _NCX or item.path.lower().endswith(".ncx"):
        for point in xml(data).iter("navPoint"):
            target = point.find("content")
            if target is None:
                continue
            href = resolve(item.path, target.get("src", ""))
            label = content(point.find("navLabel"))
            if label and href:
                depth = sum(1 for _ in point.iterancestors("navPoint"))
                links.append(_Link(label, href, depth))
    else:
        root = html(decode(data, markup=True))
        menus = root.findall(".//nav")
        for menu in menus:
            if "landmarks" not in menu.get("epub:type", "").split():
                continue
            for anchor in menu.iter("a"):
                if "bodymatter" in anchor.get("epub:type", "").split() and anchor.get("href"):
                    start = resolve(item.path, anchor.get("href"))
                    break
        toc = next(
            (
                nav
                for nav in menus
                if "toc" in nav.get("epub:type", "").split()
                or nav.get("role") == "doc-toc"
                or nav.get("id") == "toc"
            ),
            None,
        )
        if toc is None:
            # A landmarks or print page list alone is not a table of contents.
            toc = next((menu for menu in menus if not menu.get("epub:type")), None)
            if toc is None:
                if menus:
                    return [], start
                toc = root
        for anchor in toc.iter("a"):
            label = content(anchor) or compact(anchor.get("title", ""))
            href = resolve(item.path, anchor.get("href", ""))
            if label and href:
                depth = max(0, sum(1 for _ in anchor.iterancestors("li")) - 1)
                links.append(_Link(label, href, depth))
    return links, start


def _toc(
    archive: ZipFile, manifest: dict[str, _Item], spine: etree._Element
) -> tuple[list[_Link], str]:
    candidates = [item for item in manifest.values() if "nav" in item.properties]
    if preferred := manifest.get(spine.get("toc", "")):
        candidates.append(preferred)
    candidates.extend(item for item in manifest.values() if item.media == _NCX)
    start = ""
    for item in candidates:
        try:
            links, landmark = _navigation(archive, item)
            start = start or landmark
            if links:
                return links, start
        except (BookError, etree.LxmlError, UnicodeError):
            # An optional damaged index mustn't prevent use of chapter headings.
            continue
    return [], start


def _encrypted(archive: ZipFile) -> set[str]:
    path = "META-INF/encryption.xml"
    if path not in archive.NameToInfo:
        return set()
    root = xml(member(archive, path, 2 * 1024 * 1024))
    return {resolve("", node.get("URI", "")) for node in root.iter("CipherReference")}


def _group_parts(entries: list[Entry]) -> list[Entry]:
    """Recover a missing level in flat indexes where chapter numbers restart."""
    if any(entry.depth for entry in entries):
        return entries
    chapters = [e.title.casefold() for e in entries if _CHAPTER.match(e.title)]
    if len(chapters) == len(set(chapters)):
        return entries
    inside = False
    grouped = []
    for entry in entries:
        if inside and _CHAPTER.match(entry.title):
            entry = Entry(entry.title, entry.pos, 1)
        else:
            inside = bool(_PART.match(entry.title))
        grouped.append(entry)
    return grouped


def _load(archive: ZipFile, fallback: str) -> Book:
    opf, package = _package(archive)
    manifest = {}
    for node in package.findall("manifest/item"):
        href = resolve(opf, node.get("href", "")) if node.get("href") else ""
        if href:
            manifest[node.get("id", "")] = _Item(
                href, node.get("media-type", "").lower(), node.get("properties", "").split()
            )
    spine = package.find("spine")
    if spine is None:
        raise BookError("This EPUB has no reading order. Try another copy.")
    nav, landmark = _toc(archive, manifest, spine)
    labels: dict[str, str] = {}
    for link in nav:
        labels.setdefault(link.target.partition("#")[0], link.label)
    encrypted = _encrypted(archive)
    documents = {item.path: item for item in manifest.values() if item.readable}
    order = []
    for ref in spine.iter("itemref"):
        item = manifest.get(ref.get("idref", ""))
        if item and (item.readable or item.media.startswith("image/")):
            order.append(item)
    if not order:
        raise BookError("This EPUB has no readable chapters. Try a reflowable EPUB.")
    flow = Flow(_metadata(package, fallback))
    # Some books keep their endnotes outside the spine. Append linked documents
    # once, after the declared reading order, even when they link back to the text.
    seen = {item.path for item in order}
    remaining = 2 * MAX_TEXT
    for item in order:
        if item.path in encrypted:
            raise BookError("This EPUB has encrypted chapters. Open a DRM-free copy instead.")
        if item.readable:
            data = member(archive, item.path, min(remaining, MAX_TEXT))
            remaining -= len(data)
            if not data.strip():
                continue
            root = html(decode(data, markup=True))
            for anchor in root.iter("a"):
                target = resolve(item.path, anchor.get("href", "")).partition("#")[0]
                if target in documents and target not in seen:
                    seen.add(target)
                    order.append(documents[target])
        else:
            root = etree.Element("img", src="/" + item.path, alt=labels.get(item.path, ""))
        flow.add(root, item.path, labels.get(item.path, ""))
    book = flow.finish()
    # EPUB 3 reading landmarks supersede the older OPF guide. A broken
    # fragment must never quietly redirect the reader to an arbitrary file.
    starts = [landmark]
    starts.extend(
        resolve(opf, ref.get("href"))
        for ref in package.findall("guide/reference")
        if ref.get("type") == "text" and ref.get("href")
    )
    for target in starts:
        if (
            target
            and (pos := book.targets.get(target)) is not None
            and (book.backmatter is None or pos < book.backmatter)
        ):
            book.start = pos if pos != Position() else None
            break
    entries = []
    for link in nav:
        pos = book.targets.get(link.target) or book.targets.get(link.target.partition("#")[0])
        if pos is not None:
            label = link.label
            block = book.sections[pos.section].blocks[pos.block]
            if block.kind.startswith("h") and compact(block.text) == label:
                label = heading_title(block)
            entries.append(Entry(label, pos, link.depth))
    if entries:
        book.toc = _group_parts(entries)
    book.image = image_loader(lambda key: member(archive, key, MAX_IMAGE))
    book.close = archive.close
    return book


def open_book(path: Path) -> Book:
    archive = ZipFile(path)
    try:
        return _load(archive, path.stem)
    except BaseException:
        archive.close()
        raise
