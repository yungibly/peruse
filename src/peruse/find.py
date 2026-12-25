"""Cancel-friendly whole-book search. Keep offsets in the original Unicode text."""

from __future__ import annotations

import threading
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
        sample = ("…" if start > 22 else "") + text[
            max(0, start - 22) : start + min(length + 55, 150)
        ].strip()
        return Hit(pos, length, sample)


def find(book: Book, query: str, pattern: bool, stop: threading.Event, update=None) -> Hits:
    try:
        expression = regex.compile(
            query if pattern else regex.escape(query), regex.IGNORECASE | regex.FULLCASE
        )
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
                for match in expression.finditer(block.text, timeout=0.25 if pattern else None):
                    if stop.is_set():
                        return results
                    start, end = match.span()
                    if end == start:
                        continue
                    if len(results) >= 1_000_000:
                        raise BookError("Over a million matches. Try a longer phrase.")
                    results.data.extend((s, i, start, end - start))
    except TimeoutError as e:
        raise BookError("Search timed out. Try a simpler expression.") from e
    return results
