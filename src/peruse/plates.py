"""An index of the illustrations already present in a reflowable book."""

from __future__ import annotations

from dataclasses import dataclass

from .layout import clean
from .model import Book, Position


@dataclass(frozen=True, slots=True)
class Plate:
    key: str
    pos: Position
    caption: str


def plates(book: Book) -> list[Plate]:
    """Keep first appearances, including the cover and any closing plates.

    A paged document can decode or reflow a page just by indexing its sections.
    Only inspect blocks that the importer has already materialized.
    """
    if book.page or not book.image or not isinstance(book.sections, (list, tuple)):
        return []

    result = []
    seen = set()
    for section, chapter in enumerate(book.sections):
        blocks = chapter.blocks
        for index, block in enumerate(blocks):
            key = block.image
            if block.kind != "image" or not key:
                continue
            # Preserve the first source key so a damaged original can still
            # fall back to its thumbnail. Only the importer knows the aliases.
            identity = book.image_aliases.get(key, key)
            if identity in seen:
                continue
            seen.add(identity)
            # A printed caption often says more than alt text like "Figure 2".
            text = block.text
            if index + 1 < len(blocks) and blocks[index + 1].kind == "caption":
                text = blocks[index + 1].text or text
            caption = " ".join(clean(text[:256]).split()) or f"Illustration {len(result) + 1}"
            result.append(Plate(key, Position(section, index), caption))
    return result
