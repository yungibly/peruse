"""The same dispatch rules for the shelf, the file browser and direct opens."""

from __future__ import annotations

from pathlib import Path

from ..model import Book, BookError, Metadata
from . import documents, ebooks

EXTENSIONS = set(documents.EXTENSIONS) | set(ebooks.EXTENSIONS)
_TEXT = tuple(ebooks.EXTENSIONS)
_ALL = tuple(EXTENSIONS)


def supported(path: Path) -> bool:
    return path.name.lower().endswith(_ALL)


def _module(path: Path):
    if path.name.lower().endswith(_TEXT):
        return ebooks
    if not supported(path):
        raise BookError(f"Unsupported file {path.name}. Run peruse --formats for a list.")
    return documents


def open_book(path: Path) -> Book:
    if not path.is_file():
        raise BookError(f"Cannot find {path}. Open its new location or refresh your library.")
    try:
        book = _module(path).open_book(path)
    except BookError:
        raise
    except Exception as e:
        raise BookError(f"Could not open {path.name}. {e}") from e
    if not book.sections:
        if book.close:
            book.close()
        raise BookError(f"No readable pages found in {path.name}.")
    return book


def metadata(path: Path) -> Metadata:
    return _module(path).metadata(path)
