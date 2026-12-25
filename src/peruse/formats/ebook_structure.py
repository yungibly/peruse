"""Normalize common publishing conventions before collecting styled blocks."""

from __future__ import annotations

import base64
import re

from lxml import etree
from wcwidth import wcswidth

from .ebook_io import compact, content
from .ebook_math import mathml, tex

_INDENT = re.compile(r"(?:^|\s)i(?:ndent)?(\d{1,2})\b")
_GENERIC = re.compile(
    r"^(?:illustration|image|picture|diagram|figure)(?:\s*\d+)?\.?$", re.IGNORECASE
)


def _roles(node: etree._Element) -> set[str]:
    return set((node.get("class", "") + " " + node.get("epub:type", "")).lower().split())


def _equation(node: etree._Element) -> None:
    notation = node.get("data-tex", "")
    if notation:
        value = tex(notation)
    elif node.tag in {"math", "m:math"}:
        value = mathml(node)
    else:
        value = node.get("alt", "")
    if not value:
        return
    display = notation.startswith(r"\[") or node.get("display") == "block"
    for child in list(node):
        node.remove(child)
    node.tag = "div" if display else "span"
    first, *lines = value.split("\n")
    node.text = first
    for line in lines:
        etree.SubElement(node, "br").tail = line


def _svg(node: etree._Element) -> None:
    """A common cover is one raster inside an SVG page-size wrapper."""
    images = list(node.iter("image", "svg:image"))
    labels = [node.get("aria-label", ""), content(node.find("title")), content(node.find("desc"))]
    caption = " ".join(dict.fromkeys(filter(None, labels)))
    if images:
        if caption and not images[0].get("alt"):
            images[0].set("alt", caption)
        for child in node.findall("desc"):
            node.remove(child)
        return
    # The HTML parser lowercases SVG attributes. Restore the coordinate system.
    if "viewbox" in node.attrib:
        node.set("viewBox", node.attrib.pop("viewbox"))
    raw = etree.tostring(node, encoding="utf-8", with_tail=False)
    node.tag = "img"
    for child in list(node):
        node.remove(child)
    node.text = None
    node.set("src", "data:image/svg+xml;base64," + base64.b64encode(raw).decode())
    node.set("alt", caption)


def _figure(node: etree._Element) -> None:
    caption = node.find("figcaption")
    if caption is None:
        caption = next((child for child in node if "caption" in _roles(child)), None)
    if caption is None or any(el.get("id") or el.get("href") for el in caption.iter()):
        return
    pictures = list(node.iter("img", "image"))
    if len(pictures) != 1:
        return
    label = content(caption)
    if not label:
        return
    image = pictures[0]
    alt = compact(image.get("alt", ""))
    if alt and not _GENERIC.fullmatch(alt) and alt.casefold() not in label.casefold():
        label = alt if label.casefold() in alt.casefold() else label + " " + alt
    image.set("alt", label)
    node.remove(caption)


def _stanza(node: etree._Element) -> None:
    """Keep stanza lines together, whether separated by spans, divs or br."""
    node.tag = "verse"
    after_line = False
    for child in list(node):
        if child.tag == "br":
            after_line = False
            continue
        indent = _INDENT.search(child.get("class", ""))
        if child.tag in {"p", "div"} or "verse" in _roles(child) or indent:
            if after_line:
                child.addprevious(etree.Element("br"))
            child.tag = "span"
            if indent:
                child.text = "\xa0" * min(12, int(indent[1])) + (child.text or "").lstrip()
            after_line = not len(child) or child[-1].tag != "br"
    nxt = node.getnext()
    if after_line and nxt is not None and "stanza" in _roles(nxt):
        etree.SubElement(node, "br")


def prepare(root: etree._Element) -> None:
    # Removing captions or alternate math encodings may detach the next node
    # in lxml's live iterator, so snapshot each pass before mutating the DOM.
    for node in list(root.iter("img", "math", "m:math", "svg", "svg:svg")):
        if node.tag in {"svg", "svg:svg"}:
            _svg(node)
        elif (
            node.tag != "img"
            or node.get("data-tex")
            or _roles(node) & {"math", "mathml", "equation"}
        ):
            _equation(node)
    for node in list(root.iter("figure", "div", "p", "section")):
        roles = _roles(node)
        if node.tag == "figure" or "figcenter" in roles:
            _figure(node)
        elif (
            roles & {"stanza", "z3998:verse"}
            or roles & {"poem", "poetry", "z3998:poem"}
            and not any("stanza" in _roles(child) for child in node)
        ):
            _stanza(node)
        elif roles & {"blockquot", "blockquote", "epigraph"}:
            node.tag = "blockquote"


def table_cells(table: etree._Element) -> dict[etree._Element, tuple[str, str]]:
    """Pad short, regular tables to terminal cell widths. Let wide rows reflow."""
    rows = [[node for node in row if node.tag in {"td", "th"}] for row in table.iter("tr")]
    if not rows or not rows[0] or table.find(".//table") is not None:
        return {}
    widths = [[max(0, wcswidth(content(cell))) for cell in row] for row in rows]
    columns = len(rows[0])
    regular = all(len(row) == columns for row in rows)
    maxima = [max(col) for col in zip(*widths, strict=True)] if regular else []
    delimiter = "  │  " if columns <= 4 else " │ "
    align = regular and sum(maxima) + (columns - 1) * len(delimiter) <= 72
    padding = {}
    for row, sizes in zip(rows, widths, strict=True):
        for i, cell in enumerate(row):
            before = delimiter if i else ""
            after = ""
            if align:
                pad = " " * (maxima[i] - sizes[i])
                if "tdr" in _roles(cell) or cell.get("align") == "right":
                    before += pad
                elif i + 1 < columns:
                    after = pad
            padding[cell] = (before, after)
            for para in cell.findall("p"):
                para.tag = "span"
                para.tail = " " + (para.tail or "")
    return padding
