"""Cancel-friendly whole-book search. Keep offsets in the original Unicode text."""

from __future__ import annotations

import re
import threading
import unicodedata
from array import array
from bisect import bisect_left, bisect_right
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
    end: Position

    def context(self, book, before=0, after=0):
        """Return the original passage and the offset at which it starts."""
        blocks = book.sections[self.pos.section].blocks
        first, last = self.pos.block, self.end.block
        start = max(0, self.pos.offset - before)
        stop = self.end.offset + after
        if first == last:
            return blocks[first].text[start:stop], start
        parts = [blocks[first].text[start:]]
        parts.extend(b.text for b in blocks[first + 1 : last])
        parts.append(blocks[last].text[:stop])
        return "\n".join(parts), start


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
        blocks = self.book.sections[pos.section].blocks
        text = blocks[pos.block].text
        start = pos.offset
        block, offset = pos.block, start + length
        # Plain phrases may span paragraphs in a section. Keep the compact
        # record and reconstruct only the endpoints visible on screen.
        while offset > len(blocks[block].text):
            offset -= len(blocks[block].text) + 1
            block += 1
        end = Position(pos.section, block, offset)
        left = max(0, start - 28)
        if left and not text[left - 1].isspace() and (space := text.find(" ", left, start)) != -1:
            left = space + 1
        before = ("…" if left else "") + text[left:start].lstrip()
        visible = text[start : start + min(length + 80, 180)]
        more = start + len(visible) < len(text)
        if block != pos.block:
            for i in range(pos.block + 1, block + 1):
                if len(visible) >= 180:
                    more = True
                    break
                tail = blocks[i].text
                more = len(tail) > 179 - len(visible)
                visible += "\n" + tail[: 179 - len(visible)]
        sample = before + visible.rstrip() + ("…" if more else "")
        return Hit(pos, length, sample, (len(before), len(before) + length), end)


# Fold Latin accents and common typesetting substitutions. Leave meaningful
# marks in other scripts alone. Only allocate an offset map when characters
# disappear, e.g. decomposed accents or discretionary hyphens.
_PUNCTUATION = str.maketrans("‘’ʼ“”‐‑–—", "'''\"\"----")
_LATIN = re.compile(r"[À-ɏḀ-ỿ][\u0300-\u036f]*|[A-Za-z][\u0300-\u036f]+|\xad")


def folded(text):
    if text.isascii():
        return text, None
    normalized = unicodedata.normalize("NFC", text)
    if normalized != text:
        # For instance, が may also be stored as か plus a combining
        # dakuten. Each normalized cluster maps back to its entire source.
        indices = array("I")
        for m in regex.finditer(r"\X", text):
            cluster = unicodedata.normalize("NFC", m[0])
            if cluster == m[0]:
                indices.extend(range(m.start(), m.end()))
            else:
                indices.extend([m.start()] * len(cluster))
        indices.append(len(text))
        source, submap = folded(normalized)
        if submap is not None:
            indices = array("I", (indices[i] for i in submap))
        return source, indices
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


def _runs(blocks, phrase):
    if phrase and len(blocks) > 1:
        # Match whitespace across paragraphs, keeping a map back to source
        # blocks. Regexes retain their per-block anchors and time limits.
        offsets = [0]
        for block in blocks:
            offsets.append(offsets[-1] + len(block.text) + 1)
        yield (
            0,
            "\n".join(b.text if b.kind != "rule" else " " * len(b.text) for b in blocks),
            offsets,
        )
    else:
        for i, block in enumerate(blocks):
            if block.kind != "rule" and block.text:
                yield i, block.text, None


def find(book: Book, query: str, pattern: bool, stop: threading.Event, update=None) -> Hits:
    phrase = not pattern and len(query.split(maxsplit=1)) > 1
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
            for i, text, offsets in _runs(book.sections[s].blocks, phrase):
                if stop.is_set():
                    return results
                source, indices = (text, None) if pattern else folded(text)
                for match in expression.finditer(source, timeout=0.25 if pattern else None):
                    if stop.is_set():
                        return results
                    start, end = match.span()
                    if indices is not None:
                        start, end = indices[start], indices[end]
                    if end == start:
                        continue
                    if len(results) >= 1_000_000:
                        raise BookError("Over a million matches. Try a longer phrase.")
                    if offsets:
                        i = bisect_right(offsets, start) - 1
                    results.data.extend((s, i, start - (offsets[i] if offsets else 0), end - start))
    except TimeoutError as e:
        raise BookError("Search timed out. Try a simpler expression.") from e
    return results
