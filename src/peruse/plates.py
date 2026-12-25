"""An index of the illustrations already present in a reflowable book."""

from __future__ import annotations

from dataclasses import dataclass

from .formats.ebook_epub import full_image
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

    references = {}
    for section, chapter in enumerate(book.sections):
        blocks = chapter.blocks
        for index, block in enumerate(blocks):
            key = block.image
            if block.kind != "image" or not key or key in references:
                continue
            # A printed caption often says more than alt text like "Figure 2".
            text = block.text
            if index + 1 < len(blocks) and blocks[index + 1].kind == "caption":
                text = blocks[index + 1].text or text
            caption = " ".join(clean(text[:256]).split())
            references[key] = Position(section, index), caption

    result = []
    seen = set()
    for key, (pos, caption) in references.items():
        # A thumbnail can reappear as a full plate. Keep the first block's
        # exact key so the EPUB loader can fall back if its original is damaged.
        full = key if key.startswith("data:") else full_image(key)
        identity = full if full in references else key
        if identity not in seen:
            seen.add(identity)
            result.append(Plate(key, pos, caption or f"Illustration {len(result) + 1}"))
    return result
