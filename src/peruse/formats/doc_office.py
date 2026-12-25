"""Read WordprocessingML and OpenDocument directly, without running Office."""

from __future__ import annotations

import re
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from lxml import etree

from ..model import Book, Metadata
from .doc_common import MAX_XML, label, xml
from .ebook_io import MAX_IMAGE, image_loader, member, read, resolve
from .ebook_markup import Flow


def _tree(data: bytes) -> etree._Element:
    """Normalize namespace variants, e.g. strict and transitional OOXML."""
    root = xml(data)
    for node in root.iter():
        node.tag = etree.QName(node).localname
        for key in list(node.attrib):
            if key.startswith("{"):
                node.set(etree.QName(key).localname, node.attrib.pop(key))
    return root


def _optional(archive: ZipFile, path: str, limit: int = MAX_XML) -> etree._Element:
    if path in archive.NameToInfo:
        return _tree(member(archive, path, limit))
    return etree.Element("empty")


def _info(root: etree._Element, fallback: str) -> Metadata:
    def field(name: str) -> str:
        return label(root.findtext(".//" + name))

    return Metadata(
        field("title") or fallback,
        field("creator") or field("initial-creator"),
        field("language"),
        field("description") or field("subject"),
        date=field("created") or field("creation-date") or field("date"),
    )


def metadata(path: Path) -> Metadata:
    ext = path.suffix.lower()
    if ext in {".fodt", ".fodp"}:
        # Flat ODT metadata lives near the start, before styles and the body.
        with path.open("rb") as f:
            data = f.read(128 * 1024)
        if end := re.search(rb"</(?:[\w.-]+:)?meta\s*>", data):
            tag = re.search(rb"<([\w.:-]+document)\b", data)
            if tag:
                return _info(_tree(data[: end.end()] + b"</" + tag[1] + b">"), path.stem)
        return Metadata(path.stem)
    with ZipFile(path) as archive:
        key = "meta.xml" if ext in {".odt", ".odp"} else "docProps/core.xml"
        return _info(_optional(archive, key, 2 << 20), path.stem)


def _put(parent: etree._Element, text: str | None) -> None:
    if not text:
        return
    if len(parent):
        parent[-1].tail = (parent[-1].tail or "") + text
    else:
        parent.text = (parent.text or "") + text


def _value(node: etree._Element, path: str) -> str:
    item = node.find(path)
    return item.get("val", "") if item is not None else ""


def _link(parent: etree._Element, href: str) -> etree._Element:
    if href.startswith(("#", "http://", "https://", "mailto:")):
        return etree.SubElement(parent, "a", href=href)
    return parent


def _note(parent: etree._Element, key: str, mark: str) -> None:
    sup = etree.SubElement(parent, "sup")
    etree.SubElement(sup, "a", role="doc-noteref", href=f"#{key}").text = mark


def _image(parent: etree._Element, src: str, alt: str) -> None:
    if src:
        if not src.startswith("data:image/"):
            src = quote(src)
        etree.SubElement(parent, "img", src=src, alt=alt)


def _word(archive: ZipFile) -> etree._Element:
    document = _tree(member(archive, "word/document.xml"))
    rels = {
        r.get("Id"): r.get("Target", "")
        for r in _optional(archive, "word/_rels/document.xml.rels")
        if r.get("Id")
    }
    styles = {s.get("styleId"): s for s in _optional(archive, "word/styles.xml").iter("style")}
    nums = _optional(archive, "word/numbering.xml")
    numbers = {n.get("numId"): _value(n, "abstractNumId") for n in nums.iter("num")}
    formats = {
        (n.get("abstractNumId"), level.get("ilvl")): _value(level, "numFmt")
        for n in nums.iter("abstractNum")
        for level in n.iter("lvl")
    }
    out = etree.Element("body")

    note_marks = {}

    def run(node, parent):
        style = _value(node, "rPr/rStyle").lower()
        if node.find("rPr/vanish") is not None:
            return
        for prop, tag, aliases in (
            ("b", "b", ("strong", "bold")),
            ("i", "i", ("emphasis",)),
            ("strike", "s", ()),
            ("code", "code", ("code", "verbatimchar")),
        ):
            attr = node.find("rPr/" + prop)
            if style in aliases or (
                attr is not None and attr.get("val") not in {"0", "false", "off"}
            ):
                parent = etree.SubElement(parent, tag)
        if _value(node, "rPr/vertAlign") == "superscript":
            parent = etree.SubElement(parent, "sup")
        for item in node:
            if item.tag == "t":
                _put(parent, item.text)
            elif item.tag in {"cr", "br"}:
                etree.SubElement(parent, "br")
            elif item.tag in {"tab", "noBreakHyphen"}:
                _put(parent, "\t" if item.tag == "tab" else "‑")
            elif item.tag in {"drawing", "pict"}:
                desc = item.find(".//docPr")
                alt = desc.get("descr", "") if desc is not None else ""
                for image in item.iter("blip", "imagedata"):
                    key = image.get("embed") or image.get("id")
                    uri = rels.get(key)
                    if uri:
                        _image(parent, resolve("word/document.xml", uri), alt)
            elif item.tag in {"footnoteReference", "endnoteReference"}:
                index = item.get("id", "")
                key = item.tag[0] + "n" + index
                mark = note_marks.setdefault(key, str(len(note_marks) + 1))
                _note(parent, key, mark)

    def paragraph(node, parent):
        style_id = _value(node, "pPr/pStyle")
        style = styles.get(style_id)
        name = style_id.lower()
        level = _value(node, "pPr/outlineLvl")
        if style is not None:
            name = _value(style, "name").lower() or name
            level = level or _value(style, "pPr/outlineLvl")
        if parent.tag == "td":
            if len(parent):
                etree.SubElement(parent, "br")
            return etree.SubElement(parent, "span")
        tag = "p"
        if level in ("0", "1", "2", "3", "4", "5"):
            tag = f"h{int(level) + 1}"
        elif name == "title":
            tag = "h1"
        elif match := re.fullmatch(r"heading\s*([1-6])", name):
            tag = "h" + match[1]
        elif "quote" in name or name in {"block text", "quotation"}:
            tag = "blockquote"
        elif name in {"code", "source code", "verbatim"}:
            tag = "pre"
        elif node.find("pPr/numPr") is not None or name.startswith("list"):
            num = numbers.get(_value(node, "pPr/numPr/numId"))
            fmt = formats.get((num, _value(node, "pPr/numPr/ilvl") or "0"))
            container = "ol" if (fmt and fmt != "bullet") or "number" in name else "ul"
            if len(parent) and parent[-1].tag == container:
                parent = parent[-1]
            else:
                parent = etree.SubElement(parent, container)
            tag = "li"
        return etree.SubElement(parent, tag)

    def visit(source, target):
        for node in source:
            tag = node.tag
            if tag == "r":
                run(node, target)
            elif tag == "p":
                visit(node, paragraph(node, target))
            elif tag == "bookmarkStart" and node.get("name"):
                etree.SubElement(target, "span", id=node.get("name"))
            elif tag == "hyperlink":
                href = (
                    "#" + node.get("anchor") if node.get("anchor") else rels.get(node.get("id"), "")
                )
                visit(node, _link(target, href))
            elif tag in {"tbl", "tr", "tc"}:
                visit(node, etree.SubElement(target, {"tbl": "table", "tr": "tr", "tc": "td"}[tag]))
            elif tag in {"body", "sdt", "sdtContent", "ins", "moveTo", "fldSimple", "smartTag"}:
                visit(node, target)

    visit(document, out)
    for kind in ("footnote", "endnote"):
        notes = _optional(archive, f"word/{kind}s.xml")
        for item in notes.iter(kind):
            index = item.get("id", "")
            if index.isdecimal() and item.get("type", "normal") == "normal":
                visit(
                    item,
                    etree.SubElement(out, "aside", id=kind[0] + "n" + index, role="doc-footnote"),
                )
    return out


def _odt(document: etree._Element, styles: etree._Element) -> etree._Element:
    tags = {}
    ordered = set()
    for source in (styles, document):
        for style in source.iter("list-style"):
            if style.find("list-level-style-number") is not None:
                ordered.add(style.get("name"))
        for style in source.iter("style"):
            props = style.find("text-properties")
            if props is None:
                continue
            tags[style.get("name")] = [
                tag
                for attr, key, tag in (
                    ("font-weight", "bold", "b"),
                    ("font-style", "italic", "i"),
                    ("text-line-through-style", "solid", "s"),
                )
                if props.get(attr) == key
            ]
    out = etree.Element("body")
    notes = []
    containers = {
        "list": "ul",
        "list-item": "li",
        "table": "table",
        "table-row": "tr",
        "table-cell": "td",
        "section": "section",
    }
    skip = {"annotation", "tracked-changes", "deletion", "forms", "scripts", "title", "desc"}

    def visit(node, parent):
        tag = node.tag
        if tag in skip:
            return
        if tag == "page":
            parent = etree.SubElement(parent, "section", slide=node.get("name", ""))
        elif tag == "frame" and node.get("class") == "title":
            parent = etree.SubElement(parent, "h1")
        elif tag == "notes":
            parent = etree.SubElement(parent, "blockquote")
        elif tag in {"h", "p"}:
            style = node.get("style-name", "").lower()
            if tag == "h":
                depth = node.get("outline-level", "1")
                tag = f"h{depth}" if depth in ("1", "2", "3", "4", "5", "6") else "h1"
            elif parent.tag == "td":
                tag = "span"
            elif style == "title":
                tag = "h1"
            elif "quotation" in style:
                tag = "blockquote"
            parent = etree.SubElement(parent, tag)
        elif tag == "list" and node.get("style-name") in ordered:
            parent = etree.SubElement(parent, "ol")
        elif tag in containers:
            parent = etree.SubElement(parent, containers[tag])
        elif tag == "span":
            for wrapper in tags.get(node.get("style-name"), ()):
                parent = etree.SubElement(parent, wrapper)
        elif tag == "a":
            parent = _link(parent, node.get("href", ""))
        elif tag in {"bookmark-start", "bookmark"}:
            etree.SubElement(parent, "span", id=node.get("name", ""))
        elif tag in {"tab", "s"}:
            _put(parent, " " if tag == "s" else "\t")
        elif tag == "line-break":
            etree.SubElement(parent, "br")
        elif tag == "image":
            uri = node.get("href", "")
            data = node.findtext("binary-data")
            key = "data:image/png;base64," + data if data else resolve("", uri)
            _image(parent, key, node.get("name", ""))
            return
        elif tag == "note":
            key = node.get("id") or f"note-{len(notes) + 1}"
            _note(parent, key, node.findtext("note-citation") or str(len(notes) + 1))
            aside = etree.Element("aside", role="doc-footnote", id=key)
            notes.append(aside)
            if (body := node.find("note-body")) is not None:
                visit(body, aside)
            return
        _put(parent, node.text)
        for child in node:
            visit(child, parent)
            _put(parent, child.tail)

    body = document.find(".//body")
    if body is not None:
        visit(body, out)
    out.extend(notes)
    return out


def open_book(path: Path) -> Book:
    with ExitStack() as resources:
        archive = None
        ext = path.suffix.lower()
        if ext == ".fodt":
            with path.open("rb") as f:
                data = _tree(read(f, MAX_XML))
            meta = _info(data, path.stem)
            root = _odt(data, etree.Element("styles"))
        else:
            archive = resources.enter_context(ZipFile(path))
            if ext == ".odt":
                meta = _info(_optional(archive, "meta.xml", 2 << 20), path.stem)
                root = _odt(_tree(member(archive, "content.xml")), _optional(archive, "styles.xml"))
            else:
                meta = _info(_optional(archive, "docProps/core.xml", 2 << 20), path.stem)
                root = _word(archive)
        flow = Flow(meta)
        flow.add(root)
        book = flow.finish()
        if archive:
            book.image = image_loader(lambda key: member(archive, key, MAX_IMAGE))
            book.close = resources.pop_all().close
        return book
