"""SVG book illustrations, restricted to local wrappers or static drawing elements."""

from __future__ import annotations

import math
import re
from collections.abc import Callable

from lxml import etree
from PIL import Image

from ..model import BookError
from .ebook_io import resolve, xml

_SHAPES = {
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "text",
    "tspan",
}
_STATIC = _SHAPES | {
    "svg",
    "g",
    "defs",
    "title",
    "desc",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "use",
}
_XLINK = "{http://www.w3.org/1999/xlink}href"


def picture(data: bytes, key: str, load: Callable[[str], Image.Image]) -> Image.Image:
    if len(data) > 8 << 20:
        raise BookError("This vector image is too large to display.")
    try:
        root = xml(data)
    except etree.LxmlError as error:
        raise BookError("This image is not a valid SVG.") from error
    if root.tag != "svg" or root.getroottree().docinfo.doctype:
        raise BookError("This image is not a supported SVG.")
    # A separate SVG file can be a wrapper just like an inline cover. Resolve
    # its image ourselves through the same archive/directory containment rules.
    wrapper = root.find(".//image")
    if wrapper is not None:
        ref = wrapper.get("href") or wrapper.get(_XLINK, "")
        if ref.startswith("data:image/"):
            return load(ref)
        if ref and not key.startswith("data:") and (target := resolve(key, ref)):
            return load(target)
        raise BookError("This SVG links to an unavailable image.")
    shapes = {node.get("id") for node in root.iter() if node.tag in _SHAPES}
    for count, node in enumerate(root.iter()):
        if count > 50_000 or node.tag not in _STATIC:
            raise BookError("This SVG uses unsupported drawing elements.")
        for name, value in node.attrib.items():
            attr = etree.QName(name).localname.lower()
            if attr == "href" and (
                node.tag != "use" or not value.startswith("#") or value[1:] not in shapes
            ):
                raise BookError("Only references to shapes inside the SVG are supported.")
            if attr.startswith("on") or re.search(
                r"url\s*\(\s*[^#\s]|@import", value, re.IGNORECASE
            ):
                raise BookError("This SVG contains active content or external resources.")

    from .doc_layout import _access, mupdf

    try:
        with _access(), mupdf.open(stream=etree.tostring(root), filetype="svg") as document:
            page = document[0]
            extent = max(page.rect.width, page.rect.height)
            if not math.isfinite(extent) or extent <= 0:
                raise BookError("This SVG has no visible area.")
            scale = 1800 / extent
            pixels = page.get_pixmap(matrix=mupdf.Matrix(scale, scale), alpha=False)
            return Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
    except (RuntimeError, ValueError, IndexError, OverflowError) as error:
        raise BookError("This vector drawing could not be rendered.") from error
