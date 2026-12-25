"""Common, UI-independent vocabulary for book importers and the reader."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image


class BookError(Exception):
    """A useful diagnostic for the reader, including a remedy when possible."""


@dataclass(frozen=True, order=True, slots=True)
class Position:
    section: int = 0
    block: int = 0
    offset: int = 0  # Python string index within Block.text


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int  # exclusive
    style: str  # bold, italic, code, strike, link, superscript (overlaps allowed)
    href: str = ""  # key in Book.targets / Book.notes, or an external URL


@dataclass(slots=True)
class Block:
    text: str
    kind: str = "p"  # p, h1..h6, quote, pre, list, image, caption, rule, verse
    spans: list[Span] = field(default_factory=list)
    image: str = ""  # key for Book.image, text holds the alternative text


@dataclass(slots=True)
class PageLink:
    href: str
    # Fractional coordinates in the visible, rotated page.
    bounds: tuple[float, float, float, float]


@dataclass(slots=True)
class Section:
    title: str
    blocks: list[Block]
    page_links: list[PageLink] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Entry:
    title: str
    pos: Position
    depth: int = 0


@dataclass(slots=True)
class Metadata:
    title: str
    author: str = ""
    language: str = ""
    description: str = ""
    series: str = ""
    number: str = ""
    publisher: str = ""
    date: str = ""


@dataclass(slots=True)
class Book:
    meta: Metadata
    sections: Sequence[Section]  # nonempty, may load on demand
    toc: list[Entry] = field(default_factory=list)
    targets: dict[str, Position] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    image: Callable[[str], Image] | None = None
    page: Callable[[int, int], Image] | None = None  # section index, desired pixel width
    close: Callable[[], None] | None = None
    start: Position | None = None  # first page of the text, after front matter
    backmatter: Position | None = None  # first block of an identified license
    fixed_layout: bool = False  # a physical page carries information beyond its text
    image_aliases: dict[str, str] = field(default_factory=dict)  # thumbnail key to original
