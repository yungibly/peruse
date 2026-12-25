"""Responsive, borderless views for the library and the file picker."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .graphics import supports_images
from .layout import cells, clean, cut, wrap
from .library import Item
from .model import Block
from .panels import Choice, Excerpt, Hints, Panel, hints, tail
from .screen import Screen


def short_path(path: Path, width: int = 64) -> str:
    """Keep the path's most informative components in a narrow column."""
    text = clean(str(path))
    if cells(text) <= width:
        return text
    return "…" + tail(text, width - 1)


def book_format(item: Item) -> str:
    path = item.path
    if path.suffix.lower() in {".gz", ".bz2", ".xz", ".zip"} and path.with_suffix("").suffix:
        path = path.with_suffix("")
    return path.suffix[1:].upper()


@dataclass
class BookChoice(Choice):
    edition: str = ""

    def draw_label(self, out, y, x, space, focus, *, marked=False, byline=None, margin=9):
        # Both the shelf and switcher use one row per book. Keep author names
        # in the same column regardless of the length of the progress label.
        width = space + (cells(self.right) + 2 if self.right else 0)
        if byline is None:
            byline = min((width + 2) // 3, 26) if width >= 51 else 0
        if byline and self.detail:
            column = x + width - byline - margin
            # On a short row, keep a useful title and the edition that sets
            # it apart. The author is still visible in the preview.
            if (
                not self.edition
                or column - x >= min(16, cells(self.label)) + cells(self.edition) + 4
            ):
                out.put(y, column, self.detail, "muted", byline, shorten=True)
                space = column - 2 - x
        style = "bold accent" if focus else "accent" if marked else ""
        # Reserve room for a distinguishing suffix even when the title is
        # longer than the column. Ordinary shelves carry no extra labels.
        tag = cut(clean(self.edition), max(0, min(space // 2, space - 4)), "…")
        room = space - cells(tag) - 2 if tag else space
        end = out.put(y, x, self.label, style, room, shorten=True)
        if tag:
            out.put(y, end + 2, tag, "muted")


class PathChoice(Choice):
    def draw_label(self, out, y, x, space, focus):
        label = short_path(self.value, space)
        out.put(y, x, label, "bold accent" if focus else "", space)


class FileChoice(Choice):
    def draw_label(self, out, y, x, space, focus):
        suffix = "/" if self.label.endswith("/") else self.value.suffix
        label = clean(self.label)
        if cells(label) > space > cells(suffix) + 3:
            label = cut(label, space - cells(suffix), "…") + suffix
        out.put(y, x, label, "bold accent" if focus else "", space, shorten=True)


class FileView(Panel):
    directory: Path
    tracked: bool

    def draw(self, out: Screen):
        super().draw(out)
        # Place the action on the directory itself, away from the selected row.
        width = min(78, out.w - (6 if out.w >= 60 else 2))
        left = (out.w - width) // 2
        y = 2 if out.h >= 24 else 1 if out.h >= 13 else 0
        if self.field is None:
            out.clear_row(y)
            command = (
                ("R", "tracked") if self.tracked else ("a", "add folder" if width >= 30 else "add")
            )
            size = cells(" ".join(command))
            out.put(
                y, left, short_path(self.directory, width - size - 2), "bold", action=("key", "g")
            )
            hints(out, left + width - size, size, [command], y)


class ShelfMenu(Panel):
    def draw(self, out: Screen):
        self.footer = (
            [
                ("Enter", "toggle"),
                ("r", "rename"),
                ("D", "remove shelf"),
                ("/", "find"),
                ("Esc", "back"),
            ]
            if self.current()
            else [("Enter", "create"), ("Esc", "back")]
        )
        super().draw(out)


class LibraryView(Panel):
    def __init__(self, shelf):
        super().__init__(
            "Library",
            "shelf",
            shelf.open,
            filtered=False,
            placeholder="Title, author, series or file",
        )
        self.shelf = shelf
        self.start = 0
        self.anchor = 0
        self.last_index = None

    def _hints(self, width: int) -> Hints:
        current = self.current()
        verb = "locate" if current and current.missing else "read"
        if current and not current.missing and current.status == "reading":
            verb = "resume"
        if self.field is not None:
            if not self.entries:
                return [("Esc", "clear")]
            return [
                ("Enter", "select" if self.shelf.marked else verb),
                ("Tab", "keep results"),
                ("Esc", "clear"),
            ]
        if self.shelf.marked:
            return [
                ("e", "actions"),
                ("S", "shelf"),
                ("*", "favorite"),
                ("F", "finished"),
                ("x", "select"),
                ("X", "all"),
                ("Esc", "clear"),
            ]
        if not self.entries and self.shelf.filtered():
            return [("Esc", "reset"), ("f", "filter"), ("/", "find"), ("o", "open"), ("?", "more")]
        if not self.entries:
            return [("o", "open"), ("R", "folders"), ("?", "more"), ("q", "quit")]
        options = [
            ("Enter", verb),
            ("/", "find"),
            ("o", "open"),
            ("f", "filter"),
            ("e", "actions"),
            ("s", "sort"),
        ]
        if self.shelf.filtered():
            options.insert(2, ("Esc", "reset"))
        elif self.shelf.app.reader and width >= 90:
            options.insert(1, ("Tab", "back"))
        elif width >= 80:
            options.append(("x", "select"))
        return options + [("?", "more")]

    def _heading(self, out, y, left, width):
        n = len(self.entries)
        if self.shelf.marked:
            count = f"{len(self.shelf.marked)} selected"
        elif n > self.page_size:
            count = f"{self.start + 1}–{self.start + self.page_size} of {n}"
        else:
            count = ("1 book" if n == 1 else f"{n} books") if n else ""
        sort = cut(clean(self.subtitle), width // 2, "…") if width >= 27 else ""
        space = width - cells(sort) - 2
        if cells(count) + 10 > space:
            count = str(n) if n and space > 10 else ""
        clickable = self.field is None
        x = out.put(
            y,
            left,
            self.title,
            "bold",
            space - cells(count) - 2,
            ("key", "f") if clickable else None,
            shorten=True,
        )
        if count:
            out.put(y, x + 2, count, "accent" if self.shelf.marked else "muted")
        target = ("key", "/" if self.shelf.query else "s") if clickable else None
        out.put(y, left + width - cells(sort), sort, "muted", action=target)

    def _row(self, out, y, left, width, index, byline, margin):
        entry = self.entries[index]
        item = entry.value
        focus = index == self.index
        marked = item.id in self.shelf.marked
        if focus:
            out.put(y, left, "›", "bold accent")
        x = left + 2
        if self.shelf.marked:
            if marked:
                out.put(y, x, "✓", "accent")
            x += 2
        status = entry.right
        if status:
            out.put(y, left + width - cells(status), status, "accent" if focus else "muted")
        end = left + width - (cells(status) + 2 if status else 0)
        entry.draw_label(out, y, x, end - x, focus, marked=marked, byline=byline, margin=margin)
        out.target(y, left, width, ("choice", index))

    def _summary(self, out, y, left, width, byline, bottom):
        item = self.current()
        m = item.meta
        parts = [book_format(item)]
        visible = self.entries[self.index].detail if byline else ""
        series = f"{m.series} {m.number}".strip()
        for detail in [m.author, series]:
            if detail and (visible != detail or cells(clean(detail)) > byline):
                parts.append(detail)
        parts.extend(self.shelf.db.shelves(item.id))
        if item.seconds >= 60:
            parts.append(f"{int(item.seconds // 60)} min read")
        if item.missing:
            parts.append("File missing")
        elif item.status == "new":
            parts.append("Unread")
        parts = [part for part in parts if part and part != self.title]
        # Keep the shelf's page size stable. Only use rows left after every
        # book fits, with one line of breathing room above the shortcuts.
        room = min(3, bottom - y - 2)
        preview = self.shelf.preview(item) if width >= 32 and room >= 2 else None
        if preview:
            chapter, text = preview
            if chapter.casefold().rstrip(".") != m.title.casefold().rstrip("."):
                parts.insert(0, chapter)
            rows = list(wrap(Block(text), 0, 0, width - 2))
            for i, row in enumerate(rows[:room], 1):
                line = row.text
                if i == room and i < len(rows) and not text.startswith("\n", row.end):
                    line = cut(line, width - 3).rstrip() + "…"
                out.put(y + i, left + 2, line, "", width - 2, ("choice", self.index))
        if not preview or self.entries[self.index].edition:
            parent = item.path.parent.name
            parts.append(
                item.path.name if parent == self.title else str(Path(parent, item.path.name))
            )
        out.put(y, left + 2, "  ·  ".join(filter(None, parts)), "muted", width - 2, shorten=True)
        if self.field is None:
            out.target(y, left, width, ("key", "i"))

    def _preview(self, out, top, left, width, bottom):
        item = self.current()
        m = item.meta
        entry = self.entries[self.index]
        covers = self.shelf.covers
        choice = ("choice", self.index)
        details = choice if self.field else ("key", "i")
        titles = [row.text for row in wrap(Block(clean(m.title[:512])), 0, 0, width)]
        if len(titles) > 2:
            titles = [titles[0], cut(titles[1], width - 1).rstrip() + "…"]
        lines = [(line, "bold") for line in titles]
        if m.author:
            lines.append((m.author, ""))
        status = entry.right or "Unread"
        fmt = book_format(item)
        parts = [fmt, status]
        if item.status == "reading" and fmt in {"PDF", "CBZ", "CBT", "CBR", "CB7"}:
            parts.insert(1, f"Page {item.pos.section + 1}")
        if item.seconds >= 60:
            parts.append(f"{int(item.seconds // 60)} min read")
        lines.append((" · ".join(parts), "muted"))
        series = f"{m.series} {m.number}".strip()
        groups = [series, *self.shelf.db.shelves(item.id)]
        if any(groups):
            lines.append((" · ".join(filter(None, groups)), "muted"))

        saved = self.shelf.preview(item)
        chapter, passage = saved or ("", m.description[:512])
        if chapter.casefold().rstrip(".") == m.title.casefold().rstrip(".") or chapter in parts:
            chapter = ""
        if not saved and passage.strip().casefold() in {"unspecified", "none"}:
            passage = ""
        artwork = covers.cover or (covers.item and covers.loading)
        if item.missing or (entry.edition and entry.edition != fmt) or not (passage or artwork):
            path = Path(item.path.parent.name, item.path.name)
            if not item.missing and cells(clean(str(path))) > width:
                path = Path(item.path.name)
            lines.append((short_path(path, width), "muted"))

        # The list never shifts when an image arrives. Reserve enough space
        # for a passage even if the left column is full of books.
        room = bottom - top - len(lines) - 2
        extra = min(7, max(0, room - 7)) if passage else 0
        height = min(23, room - extra)
        y = top + (height + 1 if artwork else 2)
        if covers.cover:
            art = covers.cover.fit(left, top, width, height)
            out.place(art)
            for row in range(art.y, art.y + art.height):
                out.target(row, art.x, art.width, choice)
        for text, style in lines:
            text = cut(clean(text), width, "…")
            out.put(y, left + (width - cells(text)) // 2, text, style, action=details)
            y += 1
        rows = min(7, bottom - y - 2)
        if passage and rows >= 2:
            Excerpt(chapter, passage).draw(out, y + 1, left, width, rows - bool(chapter))
            for row in range(y + 1, y + 1 + rows):
                out.target(row, left, width, choice)

    def draw(self, out: Screen):
        preview = (
            out.w >= 80
            and out.h >= 18
            and (self.entries or self.field is not None)
            and not self.shelf.marked
            and self.shelf.app.prefs.illustrations != "Off"
            and supports_images()
        )
        total = min(128 if preview else 86, out.w - (6 if out.w >= 60 else 2))
        left = (out.w - total) // 2
        side = min(40, total // 3) if preview else 0
        width = total - side - 5 if side else total
        top = 2 if out.h >= 24 else 1 if out.h >= 13 else 0
        bottom = out.h - 2 if out.h >= 16 else out.h - 1
        gap = int(out.h >= 16)
        y = top + 1 + gap
        if self.field is not None:
            out.put(y, left, "/", "accent")
            self.field.draw(out, y, left + 2, width - 2, self.placeholder)
            y += 1 + gap
        summary = not side and out.h >= 12 and self.entries and not self.shelf.marked
        remaining = bottom - y - gap - (1 + gap if summary else 0)
        self.page_size = max(1, remaining)
        self.limit = max(0, len(self.entries) - 1)
        self.move(0)
        # A resize can force the viewport to move. Keep its original position
        # until the selection changes, so growing the window restores the view.
        if self.index != self.last_index:
            self.anchor = self.start
            self.last_index = self.index
        self.start = max(0, min(self.anchor, self.index, len(self.entries) - self.page_size))
        self.start = max(self.start, self.index + 1 - self.page_size)
        self.shelf.covers.select(self.current() if side else None)
        self._heading(out, top, left, width)
        self.footer = self._hints(total)
        hints(out, left, total, self.footer, bottom)
        if not self.entries:
            for line in wrap(Block(self.message), 0, 0, width):
                if y >= bottom:
                    break
                out.put(y, left, line.text, "muted")
                y += 1
            return
        end = min(len(self.entries), self.start + self.page_size)
        visible = self.entries[self.start : end]
        margin = max((cells(e.right) + 2 for e in visible if e.right), default=0)
        byline = 0
        if width >= 45:
            byline = min(width // 3, 26, max(cells(clean(e.detail)) for e in visible))
        for index in range(self.start, end):
            self._row(out, y, left, width, index, byline, margin)
            y += 1
        if side:
            self._preview(out, top, left + total - side, side, bottom)
        elif summary:
            self._summary(out, y + gap, left, width, byline, bottom)
