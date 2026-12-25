"""Cancel-friendly whole-book search. Keep offsets in the original Unicode text."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import regex

from .model import Book, BookError, Position


@dataclass(frozen=True)
class Hit:
    pos: Position
    length: int
    snippet: str


def find(book: Book, query: str, pattern: bool, stop: threading.Event) -> list[Hit]:
    try:
        expression = regex.compile(
            query if pattern else regex.escape(query), regex.IGNORECASE | regex.FULLCASE
        )
    except regex.error as e:
        raise BookError(f"Invalid expression. {e}") from e
    results = []
    try:
        for s in range(len(book.sections)):
            if stop.is_set():
                break
            for i, block in enumerate(book.sections[s].blocks):
                if stop.is_set():
                    return []
                if block.kind in {"rule", "image"}:
                    continue
                for match in expression.finditer(block.text, timeout=0.15):
                    start, end = match.span()
                    if end == start:
                        continue
                    sample = ("…" if start > 22 else "") + block.text[
                        max(0, start - 22) : end + 55
                    ].strip()
                    results.append(Hit(Position(s, i, start), end - start, sample[:180]))
                    if len(results) >= 2000 or stop.is_set():
                        return results
    except TimeoutError as e:
        raise BookError("Search timed out. Try a simpler expression.") from e
    return results
