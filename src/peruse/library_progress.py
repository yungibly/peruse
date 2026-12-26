"""Convert between stable text positions and fractions of a book."""

from __future__ import annotations

from bisect import bisect_right

from .model import Book, Position


class Progress:
    """Count characters in loaded text and pages in paginated or lazy books.

    Each block has one separator, so a blank line or a picture still occupies a
    distinct location. The last block has no trailing separator. Starting the
    reader on a PDF or comic must never cause every page to be fetched.
    """

    def __init__(self, book: Book):
        self._pages = max(1, len(book.sections))
        self._sections: list[int] = []
        self._blocks: list[int] = []
        self._origin = 0
        if book.page is not None or not isinstance(book.sections, (list, tuple)):
            self._length = max(1, self._pages - 1)
            return

        offset = 0
        for section in book.sections:
            self._sections.append(len(self._blocks))
            for block in section.blocks:
                self._blocks.append(offset)
                offset += len(block.text) + 1
            if not section.blocks:
                self._blocks.append(offset)
                offset += 1
        self._length = max(0, offset - 1)
        # Keep all source coordinates intact. A publisher's front matter
        # precedes 0%, and closing plates and licenses follow the final text.
        start = self._offset(book.start) if book.start else 0
        end = book.illustrations or book.backmatter
        stop = self._offset(end) - 1 if end else self._length
        if start < stop:
            self._origin = start
            self._length = stop - start

    def _offset(self, pos: Position) -> int:
        """Clamp stale positions when a book has changed on disk."""
        section = min(max(pos.section, 0), self._pages - 1)
        if not self._sections:
            return section
        first = self._sections[section]
        limit = self._sections[section + 1] if section + 1 < self._pages else len(self._blocks)
        index = min(first + max(0, pos.block), limit - 1)
        start = self._blocks[index]
        end = (
            self._blocks[index + 1] - 1
            if index + 1 < len(self._blocks)
            else self._origin + self._length
        )
        return min(start + max(pos.offset, 0), end)

    def fraction(self, pos: Position) -> float:
        value = (self._offset(pos) - self._origin) / max(1, self._length)
        return min(1.0, max(0.0, value))

    def position(self, fraction: float) -> Position:
        """Find the closest position to a requested fraction in logarithmic time."""
        offset = self._origin + round(self._length * min(1.0, max(0.0, fraction)))
        if not self._sections:
            return Position(min(offset, self._pages - 1))
        index = bisect_right(self._blocks, offset) - 1
        section = bisect_right(self._sections, index) - 1
        return Position(section, index - self._sections[section], offset - self._blocks[index])
