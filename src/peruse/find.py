"""Cancel-friendly whole-book search. Keep offsets in the original Unicode text."""

from __future__ import annotations

import re
import threading
import unicodedata
from array import array
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic

import regex

from .model import Book, BookError, Position


@dataclass(frozen=True, slots=True)
class Hit:
    pos: Position
    length: int
    snippet: str
    highlight: tuple[int, int]


class Hits(Sequence[Hit]):
    """Sixteen bytes per match. Extract snippets only for the visible results."""

    def __init__(self, book):
        self.book = book
        self.data = array("I")

    def __len__(self):
        return len(self.data) // 4

    def position(self, i):
        return Position(*self.data[4 * i : 4 * i + 3])

    def nearest(self, origin):
        i = bisect_left(range(len(self)), origin, key=self.position)
        return i if i < len(self) else 0

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if index < 0 or index >= len(self):
            raise IndexError(index)
        pos = self.position(index)
        length = self.data[4 * index + 3]
        text = self.book.sections[pos.section].blocks[pos.block].text
        start = pos.offset
        left = max(0, start - 28)
        if left and (space := text.find(" ", left, start - 12)) != -1:
            left = space + 1
        right = min(len(text), start + min(length + 80, 180))
        before = ("…" if left else "") + text[left:start].lstrip()
        sample = before + text[start:right].rstrip() + ("…" if right < len(text) else "")
        return Hit(pos, length, sample, (len(before), len(before) + length))


# Fold Latin accents and common typesetting substitutions. Leave meaningful
# marks in other scripts alone. Only allocate an offset map when characters
# disappear, e.g. decomposed accents or discretionary hyphens.
_PUNCTUATION = str.maketrans("‘’ʼ“”‐‑–—", "'''\"\"----")
_LATIN = re.compile(r"[À-ɏḀ-ỿ][\u0300-\u036f]*|[A-Za-z][\u0300-\u036f]+|\xad")


def folded(text):
    if text.isascii():
        return text, None
    text = text.translate(_PUNCTUATION)
    indices = None
    pieces = []
    cursor = 0
    for m in _LATIN.finditer(text):
        start, end = m.span()
        if start > cursor:
            pieces.append(text[cursor:start])
        if m[0] != "\xad":
            pieces.append(unicodedata.normalize("NFD", m[0])[0])
            start += 1
        if end != start and indices is None:
            indices = array("I", range(start))
        elif indices is not None:
            indices.extend(range(cursor, start))
        cursor = end
    if not pieces and not cursor:
        return text, None
    if indices is not None:
        indices.extend(range(cursor, len(text) + 1))
    return "".join(pieces) + text[cursor:], indices


def find(book: Book, query: str, pattern: bool, stop: threading.Event, update=None) -> Hits:
    if not pattern:
        query = r"\s+".join(regex.escape(part) for part in folded(query)[0].split())
        if not query:
            return Hits(book)
    try:
        expression = regex.compile(query, regex.IGNORECASE | regex.FULLCASE)
    except (regex.error, RecursionError, OverflowError) as e:
        raise BookError(f"Invalid expression. {e}") from e
    results = Hits(book)
    reported = monotonic()
    try:
        for s in range(len(book.sections)):
            if stop.is_set():
                break
            if update and monotonic() - reported > 0.25:
                update(s, len(results))
                reported = monotonic()
            for i, block in enumerate(book.sections[s].blocks):
                if stop.is_set():
                    return results
                if block.kind == "rule" or not block.text:
                    continue
                source, indices = (block.text, None) if pattern else folded(block.text)
                for match in expression.finditer(source, timeout=0.25 if pattern else None):
                    if stop.is_set():
                        return results
                    start, end = match.span()
                    if end == start:
                        continue
                    if indices is not None:
                        start, end = indices[start], indices[end]
                    if len(results) >= 1_000_000:
                        raise BookError("Over a million matches. Try a longer phrase.")
                    results.data.extend((s, i, start, end - start))
    except TimeoutError as e:
        raise BookError("Search timed out. Try a simpler expression.") from e
    return results
