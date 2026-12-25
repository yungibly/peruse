"""A visual index for paged books. Browsing never advances the saved position."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from itertools import islice

from .graphics import PIXEL_PROTOCOLS, cell_size, protocol
from .layout import cells, wrap
from .model import Block, BookError, Position
from .panels import Panel, hints
from .pictures import prepare_thumbnail


class PageGrid(Panel):
    def __init__(self, app):
        super().__init__("Pages", "pages")
        self.app = app
        self.reader = app.reader
        self.plates = [] if self.reader.book.page else self.reader.plates
        if self.plates:
            self.title = "Illustrations"
            self.count = len(self.plates)
            index = self.reader.plate_index
            self.index = (
                index
                if index is not None
                else next(
                    (i for i, plate in enumerate(self.plates) if plate.pos >= self.reader.pos),
                    self.count - 1,
                )
            )
        else:
            self.index = self.reader.pos.section
            self.count = len(self.reader.book.sections)
        self.origin = self.index
        marks = {mark.pos for mark in self.reader.marks if mark.kind == "bookmark"}
        self.marked = (
            {i for i, plate in enumerate(self.plates) if plate.pos in marks}
            if self.plates
            else {pos.section for pos in marks}
        )
        self.columns = self.capacity = 1
        self.digits = ""
        self.frames = OrderedDict()
        self.wanted = []
        self.loading = False

    def handle(self, key):
        if key in {"escape", "P", "q"}:
            self.app.dismiss()
            return
        if key in {"enter", " "}:
            if self.digits and not 1 <= int(self.digits) <= self.count:
                self.app.say(f"Choose a number from 1 to {self.count}")
                self.digits = ""
                return
            self.app.dismiss()
            if self.plates:
                self.reader.show_plate(self.index)
            elif self.index != self.reader.pos.section:
                self.reader.move_to(Position(self.index), jump=True)
            return
        if key in {"g", "0–9"}:

            def go(value):
                number = value.strip()
                if (
                    number.isdecimal()
                    and len(number) <= len(str(self.count))
                    and 1 <= int(number) <= self.count
                ):
                    self.index = int(number) - 1
                    self.digits = ""
                elif number:
                    self.app.say(f"Choose a number from 1 to {self.count}")

            self.app.prompt(
                "Find illustration" if self.plates else "Find page",
                go,
                placeholder=f"1–{self.count}",
                verb="select",
            )
            return
        if key == "/":
            self.app.dismiss()
            self.app.key(key)
            return
        if (len(key) == 1 and key in "0123456789") or key == "backspace":
            # Enter a page number without first opening a prompt.
            if key == "backspace":
                self.digits = self.digits[:-1]
            elif len(self.digits) <= len(str(self.count)):
                self.digits += key
            if self.digits and not 1 <= int(self.digits) <= self.count:
                self.app.say(f"Choose a number from 1 to {self.count}")
                return
            self.index = int(self.digits) - 1 if self.digits else self.origin
        else:
            self.digits = ""
            if key in {"right", "l"}:
                self.index += 1
            elif key in {"left", "h"}:
                self.index -= 1
            elif key in {"up", "k"}:
                self.index -= self.columns
            elif key in {"down", "j"}:
                self.index += self.columns
            elif key in {"pageup", "c-u", "c-b"}:
                self.index -= self.capacity
            elif key in {"pagedown", "c-d", "c-f"}:
                self.index += self.capacity
            elif key == "home":
                self.index = 0
            elif key in {"end", "G"}:
                self.index = self.count - 1
        self.index = max(0, min(self.count - 1, self.index))

    def _prepare(self, key):
        index, width, height, method, (cw, _), night = key
        book = self.reader.book
        if self.plates:
            image = book.image(self.plates[index].key)
            return prepare_thumbnail(image, width, height, method, night=night)
        if method not in PIXEL_PROTOCOLS:
            blocks = book.sections[index].blocks
            passage = " ".join(b.text[:600] for b in blocks[:12] if b.kind != "image").strip()
            if passage:
                return [row.text for row in islice(wrap(Block(passage), index, 0, width), height)]
        image = book.page(index, min(720, max(128, width * cw)))
        return prepare_thumbnail(image, width, height, method, night=night)

    async def _load(self):
        # Only one page in flight. Every redraw replaces the work list, including
        # on resize, so a long jump never has to wait for obsolete rows.
        try:
            async with self.app.grid_lock:
                while self.app.running and self.app.panel is self and self.wanted:
                    key = self.wanted[0]
                    try:
                        frame = await asyncio.to_thread(self._prepare, key)
                    except (BookError, ValueError, OSError, LookupError):
                        frame = None
                    if key in self.wanted:
                        self.wanted.remove(key)
                        self.frames[key] = frame
                        while len(self.frames) > 36:
                            self.frames.popitem(last=False)
                        self.app.changed.set()
        finally:
            self.loading = False

    def draw(self, out):
        method = protocol()
        margin = min(6, max(1, out.w // 24))
        span = out.w - margin * 2
        header = 2 if out.h >= 12 else 1
        available = out.h - header - (2 if out.h >= 10 else 1)
        cols = min(self.count, 7, max(1, span // 18))
        rows = min(4, (self.count + cols - 1) // cols, max(1, available // 11))
        cols = self.columns = min(cols, (self.count + rows - 1) // rows)
        self.capacity = cols * rows
        start = self.index // self.capacity * self.capacity
        stop = min(self.count, start + self.capacity)
        slot = min(40, span // cols)
        cw, ch = cell_size()
        width = slot - 2
        height = min(24, available // rows - 2, max(4, round(1.6 * width * cw / ch)))
        top = header + (available - rows * (height + 2)) // 2
        left = (out.w - slot * cols) // 2
        counter = f"{self.index + 1} / {self.count}"
        end = out.w - margin - len(counter)
        head = self.title if end - margin > len(self.title) else "Art" if self.plates else "Pages"
        out.put(0, margin, head, "bold")
        out.put(0, end, counter, "accent" if self.digits else "muted")
        title_x = margin + len(head) + 3
        if end - title_x > 7:
            title = self.plates[self.index].caption if self.plates else ""
            if title.removeprefix("Illustration ").isdecimal():
                title = ""
            out.put(
                0,
                title_x,
                title or self.reader.book.meta.title,
                "muted",
                end - title_x - 2,
                shorten=True,
            )
        hints(
            out,
            margin,
            span,
            [
                ("Enter", "view" if self.plates else "read"),
                ("← →", "select"),
                ("0–9", "jump"),
                ("Esc", "back"),
            ],
        )
        self.wanted = []
        night = bool(self.reader.picture and self.reader.picture.night)
        for index in range(start, stop):
            row, col = divmod(index - start, cols)
            inset = (cols - min(cols, stop - start - row * cols)) * slot // 2
            x, y = left + slot * col + 1 + inset, top + row * (height + 2)
            key = index, width, height, method, cell_size(), night
            if key in self.frames:
                self.frames.move_to_end(key)
                frame = self.frames[key]
                if isinstance(frame, list):
                    for i, line in enumerate(frame):
                        out.put(y + i, x, line, "" if index == self.index else "muted", width)
                elif frame:
                    frame.place(
                        out, x + (width - frame.width) // 2, y + (height - frame.height) // 2
                    )
                else:
                    out.put(y + height // 2, x + (width - 1) // 2, "–", "muted")
            else:
                self.wanted.append(key)
            label = str(index + 1)
            if index in self.marked:
                label += "  ◆"
            selected = index == self.index
            label = f"  {label}  " if selected else label
            style = "selected bold" if selected else "accent" if index == self.origin else "muted"
            out.put(y + height, x + max(0, (width - cells(label)) // 2), label, style, width)
            for line in range(y, y + height + 1):
                out.target(line, x, width, ("choice", index))
        self.wanted.sort(key=lambda key: abs(key[0] - self.index))
        if self.wanted and not self.loading:
            self.loading = True
            self.app.run_task(self._load())
