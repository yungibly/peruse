"""Shared import limits and lazy, indexable books for page-oriented sources."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from functools import lru_cache

from lxml import etree

from ..model import Block, BookError, Entry, Position, Section

MAX_IMAGE = 96 << 20
MAX_XML = 48 << 20
MAX_PAGES = 250_000
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def clean(text: str) -> str:
    return _CONTROLS.sub("", text)


def label(text: str | None) -> str:
    return " ".join(clean(text or "").split())


def xml(data: bytes) -> etree._Element:
    # Do not expand entities, load external DTDs or resolve XIncludes.
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=True,
        remove_pis=True,
    )
    tree = etree.fromstring(data, parser)
    if tree.getroottree().docinfo.doctype:
        raise BookError("Unsupported document type declaration in this archive.")
    return tree


class Pages(Sequence[Section]):
    """Keep recent text pages, never a full volume's worth of decoded images."""

    def __init__(self, count: int, loader: Callable[[int], Section]):
        if count <= 0:
            raise BookError("This book has no readable pages.")
        if count > MAX_PAGES:
            raise BookError("This book has too many pages to read safely.")
        self.count = count
        self.load = lru_cache(maxsize=48)(loader)

    def __len__(self) -> int:
        return self.count

    def __getitem__(self, index: int | slice) -> Section | list[Section]:
        if isinstance(index, slice):
            return [self.load(i) for i in range(*index.indices(self.count))]
        if index < 0:
            index += self.count
        if not 0 <= index < self.count:
            raise IndexError(index)
        return self.load(index)


def page_toc(count: int) -> list[Entry]:
    step = 1 if count <= 500 else 10 ** (len(str(count)) - 2)
    return [Entry(f"Page {i + 1}", Position(i)) for i in range(0, count, step)]


def picture(index: int, title: str = "") -> Section:
    title = title or f"Page {index + 1}"
    return Section(title, [Block(title, "image", image=str(index))])
