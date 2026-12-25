"""Reflow slide text and speaker notes. Follow the deck's own sequence."""

from __future__ import annotations

import posixpath
import re
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from lxml import etree

from ..model import Book, BookError, Entry, Position
from .doc_common import MAX_XML, label
from .doc_office import _image, _info, _odt, _optional, _put, _tree
from .ebook_io import MAX_IMAGE, image_loader, member, read, resolve
from .ebook_markup import Flow


def _add(flow: Flow, root, source: str, fallback: str = ""):
    heading = root.find(".//h1")
    title = label("".join(heading.itertext())) if heading is not None else ""
    title = title or fallback or f"Slide {len(flow.sections) + 1}"
    if not any(s.strip() for s in root.itertext()) and root.find(".//img") is None:
        etree.SubElement(root, "p").text = title
    flow.add(root, source, title)


def _pptx(archive: ZipFile, flow: Flow):
    remaining = MAX_XML * 2

    def load(name: str):
        nonlocal remaining
        data = member(archive, name, min(MAX_XML, remaining))
        remaining -= len(data)
        return _tree(data)

    def relations(source: str):
        base, file = posixpath.split(source)
        rels = posixpath.join(base, "_rels", file + ".rels")
        targets = {}
        if rels in archive.NameToInfo:
            for rel in load(rels):
                uri = resolve(source, rel.get("Target", ""), external=True)
                if uri and rel.get("Id"):
                    targets[rel.get("Id")] = uri
        return targets

    manifest = "ppt/presentation.xml"
    ids = relations(manifest)
    order = [ids[n.get("id")] for n in load(manifest).iter("sldId") if n.get("id") in ids]
    if not order:
        # Some presentation exporters omit the sequence in a one-slide file.
        names = (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d{1,8}\.xml", n))
        order = sorted(names, key=lambda n: int(n.split("slide")[-1][:-4]))
    if len(order) > 20_000:
        raise BookError("This presentation has too many slides to read safely.")
    for name in order:
        root = etree.Element("body")
        rels = relations(name)
        _shapes(load(name), root, rels)
        for notes in rels.values():
            if notes.startswith("ppt/notesSlides/") and notes in archive.NameToInfo:
                parent = etree.SubElement(root, "blockquote")
                _shapes(load(notes), parent, relations(notes))
        _add(flow, root, name)


def _shapes(tree, out, rels):
    for shape in tree.iter("sp", "pic", "graphicFrame"):
        placeholder = shape.find(".//ph")
        role = placeholder.get("type") if placeholder is not None else ""
        if role in {"dt", "ftr", "sldNum", "sldImg", "hdr"}:
            continue
        if shape.tag == "pic":
            image = shape.find(".//blip")
            desc = shape.find(".//cNvPr")
            alt = desc.get("descr", "") if desc is not None else ""
            if image is not None:
                uri = rels.get(image.get("embed"), "")
                if uri and not uri.startswith(("http:", "https:", "mailto:")):
                    _image(out, "/" + uri, alt)
        elif shape.tag == "graphicFrame":
            for table in shape.iter("tbl"):
                dest = etree.SubElement(out, "table")
                for row in table.iter("tr"):
                    tr = etree.SubElement(dest, "tr")
                    for cell in row.iter("tc"):
                        td = etree.SubElement(tr, "td")
                        for p in cell.iter("p"):
                            if len(td) or td.text:
                                etree.SubElement(td, "br")
                            _paragraph(p, td, rels)
        else:
            for p in shape.findall("txBody/p"):
                if role in {"title", "ctrTitle"}:
                    target = etree.SubElement(out, "h1")
                elif p.find("pPr/buAutoNum") is not None or p.find("pPr/buChar") is not None:
                    container = "ol" if p.find("pPr/buAutoNum") is not None else "ul"
                    parent = (
                        out[-1]
                        if len(out) and out[-1].tag == container
                        else etree.SubElement(out, container)
                    )
                    target = etree.SubElement(parent, "li")
                else:
                    target = etree.SubElement(out, "p")
                _paragraph(p, target, rels)


def _paragraph(p, parent, rels):
    for run in p:
        if run.tag == "br":
            etree.SubElement(parent, "br")
        elif run.tag in {"r", "fld"}:
            dest = parent
            props = run.find("rPr")
            if props is not None:
                for attr in ("b", "i"):
                    if props.get(attr) in {"1", "true"}:
                        dest = etree.SubElement(dest, attr)
                link = props.find("hlinkClick")
                if link is not None and (href := rels.get(link.get("id"))):
                    if not href.startswith(("http:", "https:", "mailto:")):
                        href = "/" + quote(href)
                    dest = etree.SubElement(dest, "a", href=href)
            _put(dest, run.findtext("t"))


def open_book(path: Path) -> Book:
    with ExitStack() as stack:
        ext = path.suffix.lower()
        archive = None
        if ext == ".fodp":
            with path.open("rb") as f:
                data = _tree(read(f, MAX_XML))
            flow = Flow(_info(data, path.stem))
            slides = _odt(data, etree.Element("styles"))
        else:
            archive = stack.enter_context(ZipFile(path))
            key = "meta.xml" if ext == ".odp" else "docProps/core.xml"
            flow = Flow(_info(_optional(archive, key, 2 << 20), path.stem))
            if ext == ".odp":
                slides = _odt(
                    _tree(member(archive, "content.xml")), _optional(archive, "styles.xml")
                )
            else:
                _pptx(archive, flow)
                slides = None
        if slides is not None:
            for i, page in enumerate(slides.findall(".//section[@slide]")):
                _add(flow, page, f"slide-{i + 1}", page.get("slide"))
        book = flow.finish()
        book.toc = [Entry(section.title, Position(i)) for i, section in enumerate(book.sections)]
        if archive is not None:
            book.image = image_loader(lambda key: member(archive, key, MAX_IMAGE))
            book.close = stack.pop_all().close
        return book
