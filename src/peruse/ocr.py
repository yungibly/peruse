"""An in-memory text layer for pages the reader explicitly recognized."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from .layout import clean
from .model import SELECTABLE, Block, Book, PageRect, Position, Section


@dataclass(slots=True)
class Scan:
    blocks: list[Block] = field(default_factory=list)
    words: list[tuple[Position, Position, PageRect]] = field(default_factory=list)
    aspect: float = 1

    @property
    def text(self):
        return "\n\n".join(block.text for block in self.blocks)

    def point(self, x: float, y: float) -> Position | None:
        if not self.words or not (0 <= x <= 1 and 0 <= y <= 1):
            return None

        def distance(word):
            left, top, right, bottom = word[2]
            dx = max(0, left - x, x - right) * self.aspect
            dy = max(0, top - y, y - bottom)
            return dx * dx + dy * dy

        return min(self.words, key=distance)[0]


def parse(output: str, index: int) -> Scan:
    """Keep Tesseract's reading order and word rectangles from a single pass."""
    scan = Scan()
    if not output.startswith("level\t"):
        # Some installations omit the TSV config and produce plain text.
        for para in output.split("\n\n"):
            if text := clean(para).strip():
                scan.blocks.append(Block(text))
        return scan
    width = height = 0
    previous = None
    for row in output.splitlines():
        fields = row.split("\t", 11)
        if len(fields) < 10 or fields[0] not in {"1", "5"}:
            continue
        try:
            x, y, w, h = map(int, fields[6:10])
        except ValueError:
            continue
        if fields[0] == "1":
            if w > 0 and h > 0:
                width, height = w, h
                scan.aspect = width / height
            continue
        text = clean(fields[11]).strip() if len(fields) == 12 else ""
        if not text or not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            continue
        paragraph = fields[2:4]
        # A new Tesseract paragraph sometimes starts mid-sentence, e.g.
        # "a quarter" and "hour later" on adjacent lines of the same block.
        if (
            previous is None
            or paragraph[0] != previous[0]
            or (paragraph != previous and not text[0].islower())
        ):
            scan.blocks.append(Block(""))
        previous = paragraph
        block = scan.blocks[-1]
        if block.text:
            block.text += " "
        offset = len(block.text)
        block.text += text
        # Each TSV rectangle covers one whole word, including punctuation.
        # Partition it for the reader's finer-grained selection boundaries.
        for token in SELECTABLE.finditer(text):
            start = Position(index, len(scan.blocks) - 1, offset + token.start())
            end = Position(index, start.block, offset + token.end())
            left = x + w * token.start() / len(text)
            right = x + w * token.end() / len(text)
            scan.words.append(
                (start, end, (left / width, y / height, right / width, (y + h) / height))
            )
    return scan


class _Pages(Sequence[Section]):
    """Keep scans across lazy page evictions and delegate untouched pages."""

    def __init__(self, book: Book):
        self.source, self._close = book.sections, book.close
        self._boxes, self._point = book.page_boxes, book.page_point
        self.layers: dict[int, tuple[Section, Scan]] = {}
        book.sections, book.close = self, self.close
        book.page_boxes, book.page_point = self.boxes, self.point

    def __len__(self):
        return len(self.source)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        if page := self.layers.get(index):
            return page[0]
        return self.source[index]

    def boxes(self, start: Position, end: Position) -> list[PageRect]:
        if start.section != end.section or start >= end:
            return []
        if page := self.layers.get(start.section):
            return [box for a, b, box in page[1].words if a < end and start < b]
        return self._boxes(start, end) if self._boxes else []

    def point(self, index: int, x: float, y: float) -> Position | None:
        if page := self.layers.get(index):
            return page[1].point(x, y)
        return self._point(index, x, y) if self._point else None

    def close(self):
        self.layers.clear()
        if self._close:
            self._close()


def recognized(book: Book, index: int) -> Scan | None:
    pages = book.sections
    if isinstance(pages, _Pages) and index in pages.layers:
        return pages.layers[index][1]
    return None


def attach(book: Book, index: int, scan: Scan):
    original = book.sections[index]
    pages = book.sections if isinstance(book.sections, _Pages) else _Pages(book)
    pages.layers[index] = replace(original, blocks=scan.blocks), scan
