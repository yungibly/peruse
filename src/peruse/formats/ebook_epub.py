"""EPUB 2 and 3 package, reading order, navigation and linked resources."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

from ..model import Block, Book, BookError, Entry, Metadata, Position, Section, Span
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


def full_image(name: str) -> str:
    """Return the conventional sibling name of an EPUB thumbnail."""
    return re.sub(r"(?i)[._-](?:th|thumb(?:nail)?|small)(?=\.[^./]+$)", "", name)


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


def _index_illustrations(book: Book) -> None:
    """Make a closing sequence of plates reachable independently of the text."""
    end = book.backmatter
    if not end:
        return
    section = end.section if end.block else end.section - 1
    if section < 0:
        return
    blocks = book.sections[section].blocks
    start = stop = end.block or len(blocks)
    plates = []
    while start and blocks[start - 1].kind in {"image", "caption", "rule"}:
        start -= 1
        if blocks[start].image:
            plates.append(Position(section, start))
    # A pair of diagrams or an already indexed gallery needs no new entry.
    if len(plates) < 3:
        return
    nearby = Position(section, max(0, start - 1))
    first = plates[-1]
    if not any(nearby <= e.pos < end for e in book.toc):
        book.toc.append(Entry("Illustrations", first))
        book.toc.sort(key=lambda e: e.pos)

    # Require a divider after the text and at least two captioned pictures.
    # Keep picture books and individually indexed scenes in reading order.
    if (
        not start
        or blocks[start - 1].kind not in {"p", "quote", "verse"}
        or (book.start and nearby < book.start)
        or start == first.block
        or any(b.kind != "rule" for b in blocks[start : first.block])
        or sum(p.block + 1 < stop and blocks[p.block + 1].kind == "caption" for p in plates) < 2
        or any(first < e.pos < end for e in book.toc)
    ):
        return
    book.illustrations = Position(section, start)
    # Printed dividers between plates can otherwise occupy a page by
    # themselves. Keep the original block numbers for links and saved places.
    for i in range(start, stop):
        if blocks[i].kind == "rule":
            blocks[i] = Block("", "placeholder")


def _collect_captions(flow: Flow) -> None:
    """Keep omitted plates discoverable without reading their credits as dialogue."""
    book = flow.book
    if not book.backmatter or not flow.plates:
        return
    title = "Illustration captions"
    index = len(flow.sections)
    appendix = [
        Block(title, "h2"),
        Block("These pictures are missing. Follow a caption to the text."),
    ]
    for plate in flow.plates:
        pos = plate.pos
        if pos >= book.backmatter or (book.start and pos < book.start):
            continue
        blocks = flow.sections[pos.section].blocks
        if pos.block >= len(blocks):
            continue
        source = blocks[pos.block]
        if plate.count:
            originals = blocks[pos.block : pos.block + plate.count]
            if any(
                b.kind not in {"caption", "quote"} or any(s.href for s in b.spans)
                for b in originals
            ):
                continue
            label = "\n".join(b.text.strip() for b in originals)
            # Positions, bookmarks and highlights are keyed by source block.
            # Never renumber the paragraphs following an omitted picture.
            blocks[pos.block : pos.block + plate.count] = [
                Block("", "placeholder") for _ in originals
            ]
        else:
            if (
                not source.kind.startswith("h")
                or len(source.spans) != 1
                or source.spans[0].style != "caption"
            ):
                continue
            span = source.spans[0]
            label = source.text[span.start : span.end].strip()
            heading = heading_title(source)
            if heading == compact(source.text):
                continue
            blocks[pos.block] = Block(heading, source.kind)
        for key in plate.anchors:
            book.targets[key] = Position(index, len(appendix))
        link = f"#peruse-plate-{pos.section}-{pos.block}"
        book.targets[link] = pos
        appendix.append(Block(label, spans=[Span(0, len(label.partition("\n")[0]), "link", link)]))
    if len(appendix) > 2:
        flow.sections.append(Section(title, appendix))
        book.toc.append(Entry(title, Position(index)))
        # A print page can start inside a caption. Leave its page marker in
        # the text, with a valid offset in the now empty source block.
        for key, pos in book.targets.items():
            if pos.offset and pos.offset > len(flow.sections[pos.section].blocks[pos.block].text):
                book.targets[key] = Position(pos.section, pos.block)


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
    _index_illustrations(book)
    _collect_captions(flow)
    # Some illustrated editions reference a tiny cover in both the OPF and
    # the text. Prefer its full plate when both images are in the manifest.
    images = {item.path for item in manifest.values() if item.media.startswith("image/")}
    originals = {
        name: full
        for name in images
        if (full := full_image(name)) != name and full in images and full not in encrypted
    }
    load = image_loader(lambda key: member(archive, key, MAX_IMAGE))

    def image(key: str):
        if original := originals.get(key):
            try:
                return load(original)
            except BookError:
                pass  # A missing or damaged original still has a usable thumbnail.
        return load(key)

    book.image = image
    book.image_aliases = originals
    book.close = archive.close
    return book


def open_book(path: Path) -> Book:
    archive = ZipFile(path)
    try:
        return _load(archive, path.stem)
    except BaseException:
        archive.close()
        raise
