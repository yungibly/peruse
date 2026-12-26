"""The home shelf and file picker. Direct opens and scans share the same index."""

from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path

from . import formats
from .covers import Covers
from .layout import clean
from .library import Item, natural
from .model import Position
from .ocr import recognized
from .panels import Choice, Field, Panel
from .shelfviews import (
    BookChoice,
    FileChoice,
    FileView,
    LibraryView,
    PathChoice,
    ShelfMenu,
    book_format,
    short_path,
)

# Nuitka keeps the sample beside the executable, whose name is also
# "peruse". A source or wheel install keeps it in the Python package.
_DATA = Path(__file__).parent
if "__compiled__" in globals():
    _DATA = _DATA.parent
DEMO = _DATA / "the-night-ferry.md"
ORDER = ["recent", "title", "author", "series", "progress", "added"]
FILTER = ["all", "reading", "new", "favorites", "finished", "missing"]
GROUPS = {
    "Author": lambda b: b.meta.author,
    "Series": lambda b: b.meta.series,
    "Format": book_format,
    "Folder": lambda b: b.path.parent,
}
EMPTY = {
    "favorites": "No favorites yet. Press Esc, then * on a book to save it here.",
    "finished": "No finished books yet. Press Esc, then F to mark a book finished.",
    "reading": "Nothing in progress. Press Esc and open a book to start reading.",
    "new": "No unread books. Press o to open a new one.",
    "missing": "All books are available.",
}


def as_choice(item: Item, order: str) -> BookChoice:
    status = ""
    if item.missing:
        status = "Missing"
    elif item.status == "finished":
        status = "Read"
    elif item.status == "reading":
        status = "<1%" if 0 < item.progress < 0.01 else f"{min(99, round(item.progress * 100))}%"
    detail = item.meta.author
    if order == "series" and item.meta.series:
        detail = f"{item.meta.series} {item.meta.number}".strip()
    star = "★ " if item.favorite else ""
    return BookChoice(star + item.meta.title, item, detail, status)


def book_choices(items, order):
    choices = [as_choice(item, order) for item in items]
    groups = {}
    for choice in choices:
        key = choice.value.meta.title.casefold(), choice.detail.casefold()
        groups.setdefault(key, []).append(choice)
    for group in groups.values():
        if len(group) < 2:
            continue
        formats = Counter(book_format(e.value) for e in group)
        names = Counter(e.value.path.name for e in group)
        for entry in group:
            fmt = book_format(entry.value)
            path = entry.value.path
            if formats[fmt] == 1:
                entry.edition = fmt
            elif names[path.name] == 1:
                entry.edition = path.name
            else:
                entry.edition = path.parent.name or str(path.parent)
    return choices


class Shelf:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.covers = Covers(app)
        self.order = self.db.setting("sort", "recent")
        if self.order not in ORDER:
            self.order = "recent"
        self.filter = "all"
        self.collection = None
        self.group = None
        self.query = ""
        self.marked: set[int] = set()
        self.pending = False
        self._quiet = False
        self._queued = []
        self.errors: list[str] = []
        self.folder = Path(self.db.setting("folder", str(Path.cwd())))
        self.hidden = False

    def filtered(self):
        return bool(
            self.marked or self.query or self.group or self.collection or self.filter != "all"
        )

    @staticmethod
    def excerpt(reader) -> tuple[str, str] | None:
        """Keep a few lines at the saved position without loading another page."""
        pos, book = reader.resume_pos, reader.book
        if recognized(book, pos.section):
            # Recognition is local to this open book. Never write it to the shelf.
            return None
        if isinstance(book.sections, (list, tuple)):
            blocks = book.sections[pos.section].blocks
            for i in range(pos.block, min(len(blocks), pos.block + 6)):
                block = blocks[i]
                if block.kind not in {"p", "quote", "verse", "list"}:
                    continue
                start = pos.offset if i == pos.block else 0
                text = block.text[start : start + 320].strip()
                if text:
                    break
            else:
                return None
        else:
            # Lazy documents include scans and comics. Only use visible rows,
            # never invoking a PDF renderer or OCR during a save or shelf draw.
            rows = reader.rows
            if not rows or reader.picture:
                return None
            first = rows[0]
            if (first.pos.section, first.pos.block) != (pos.section, pos.block):
                return None
            if pos.offset < first.pos.offset or pos.offset > first.end:
                return None
            text = " ".join(r.text for r in rows[:6] if r.pos.section == pos.section)[:320]
        chapter = (
            f"Page {pos.section + 1}"
            if book.page
            else reader.chapter.removeprefix(book.meta.title + " · ")
        )
        return clean(chapter[:120]), text

    def preview(self, item: Item) -> tuple[str, str] | None:
        if item.status != "reading" or item.missing:
            return None
        reader = self.app.reader
        if reader and reader.item.id == item.id:
            return self.excerpt(reader)
        return self.db.excerpt(item.id)

    def clear_filter(self):
        current = self.app.panel.current()
        if self.marked:
            self.marked.clear()
        elif self.query:
            self.query = ""
        else:
            self.filter, self.collection, self.group = "all", None, None
        self.refresh(getattr(current, "id", None))

    def show(self, query="", focus=None):
        self.app.save()
        self.query = query
        self.marked.clear()
        if query:
            self.filter, self.collection, self.group = "all", None, None
        panel = LibraryView(self)
        if query:
            panel.field = Field(query)
        panel.actions = {
            "o": self.browse,
            "s": self.sort,
            "S": self.organize,
            "I": self.stats,
            "f": self.filters,
            "*": self.star,
            "i": self.details,
            "D": self.remove,
            "F": self.finish,
            "e": self.context,
            "x": self.select,
            "X": self.select_all,
            "d": lambda: self.app.open(DEMO),
            "r": self.scan,
            "R": self.folders,
            "a": self.browse,
            "E": self.report,
            "B": lambda: self.app.tools.marks(True),
            ",": self.app.settings,
            "c": self.continue_reading,
        }
        self.app.present(panel, root=True)
        self.refresh(focus)

    def refresh(self, focus=None):
        p = self.app.panel
        if not p or p.tag != "shelf":
            return
        if p.field is not None:
            self.query = p.field.value
        items = self.db.items(self.query[:512], self.order, self.filter, self.collection)
        p.title = self.collection or (
            "Library" if self.filter == "all" else self.filter.capitalize()
        )
        if self.group:
            key, value = self.group
            if key == "Tracked":
                items = [b for b in items if b.path.is_relative_to(value)]
            else:
                items = [b for b in items if GROUPS[key](b) == value]
            p.title = (value.name or str(value)) if isinstance(value, Path) else value
        if self.marked:
            self.marked.intersection_update(b.id for b in items)
        p.entries = book_choices(items, self.order)
        if self.group and self.group[0] == "Author":
            for entry in p.entries:
                if entry.detail == p.title:
                    entry.detail = ""
        p.index = min(p.index, max(0, len(items) - 1))
        if focus:
            p.index = next((i for i, b in enumerate(items) if b.id == focus), p.index)
        p.subtitle = "Scanning…" if self.pending else self.order.capitalize()
        if self.query and not p.field:
            p.subtitle = f"“{self.query}”"
        if self.query:
            p.message = "No matching books. Press Esc to clear the search."
        elif self.filtered():
            p.message = EMPTY.get(self.filter, "No books here. Press Esc for the full library.")
        elif self.pending:
            p.message = "Looking for books…"
        elif not items and p.field is None:
            self.welcome()

    def welcome(self):
        actions = [
            Choice("Open a book or folder", "o", "Browse files or paste a path.", "o"),
            Choice("Read The Night Ferry", "d", "A short story included with Peruse.", "d"),
        ]
        if self.db.roots():
            actions.append(Choice("Tracked folders", "R", "Refresh with r to find new books.", "R"))
        if self.errors:
            actions.append(Choice("View import report", "E", right="E"))
        p = Panel(
            "Peruse",
            "welcome",
            self.app.key,
            actions,
            footer=[("Enter", "open"), ("g", "path"), ("?", "more"), ("q", "quit")],
        )
        p.actions = {
            "o": self.browse,
            "a": self.browse,
            "g": self.location,
            "d": lambda: self.app.open(DEMO),
            ",": self.app.settings,
            "E": self.report,
            "r": self.scan,
            "R": self.folders,
        }
        self.app.present(p, root=True)

    def continue_reading(self):
        item = self.db.recent()
        if item:
            self.app.open(item.path)
        else:
            self.browse()

    def open(self, item, position=None):
        if item is None:
            if not self.filtered():
                self.browse()
            return
        if self.marked and self.app.panel and self.app.panel.tag == "shelf":
            self.select()
            return
        resolved = self.db.resolve(item.id)
        if resolved is None:
            self.refresh()
            self.app.say("Book removed from the library")
            return
        if not resolved.missing:
            self.app.open(resolved.path, position)
            return

        def locate(value):
            path = self._path(value)
            parent = self.app.panel

            async def reconnect():
                try:
                    await asyncio.to_thread(self.db.relocate, resolved.id, path)
                finally:
                    if self.app.notify == "Checking file…":
                        self.app.say("")
                if self.app.running and self.app.panel is parent:
                    self.refresh(resolved.id)
                    self.app.open(path, position)

            self.app.say("Checking file…")
            self.app.run_task(reconnect())

        self.app.prompt(
            "Locate missing book",
            locate,
            placeholder="Path to the original file",
            body=f"{resolved.meta.title}\n{short_path(resolved.path, 38)}",
            verb="resume",
        )

    def browse(self, path: Path | None = None, *, replace=False, focus=None):
        path = path or self.folder
        if not path.is_dir():
            path = Path.cwd()
        if not focus and path == self.folder.parent:
            focus = self.folder

        def choose(entry):
            if entry.is_dir():
                self.browse(entry, replace=True)
            else:
                self.app.open(entry)

        entries = []
        if path.parent != path:
            entries.append(Choice("..", path.parent, right="Parent"))
        tracked = set(self.db.roots())
        try:
            children = []
            for child in path.iterdir():
                if not self.hidden and child.name.startswith("."):
                    continue
                folder = child.is_dir()
                if folder or formats.supported(child) and child.is_file():
                    children.append((folder, child))
            for folder, child in sorted(children, key=lambda v: (not v[0], natural(v[1].name))):
                entries.append(
                    FileChoice(
                        child.name + ("/" if folder else ""),
                        child,
                        right="Tracked" if child in tracked else "",
                    )
                )
        except OSError as exc:
            self.app.message("Cannot browse", str(exc))
            return
        self.folder = path
        self.db.set_setting("folder", str(path))
        p = FileView(
            str(path),
            "files",
            choose,
            entries,
            subtitle="Find",
            placeholder="Find by name",
            message="No matching files. Press Esc to clear the search.",
            footer=[
                ("Enter", "open"),
                ("/", "find"),
                ("g", "path"),
                ("e", "actions"),
                (".", "hide" if self.hidden else "hidden"),
                ("Esc", "back"),
                ("?", "more"),
            ],
        )
        p.directory = path
        p.tracked = path in tracked
        first = int(len(entries) > 1 and entries[0].label == "..")
        p.index = next((i for i, e in enumerate(entries) if e.value == focus), first)
        p.actions = {
            "left": lambda: self.browse(path.parent, replace=True),
            "backspace": lambda: self.browse(path.parent, replace=True),
            "a": self.add,
            "R": self.folders,
            ".": self.toggle_hidden,
            "e": self.context,
            "g": self.location,
            "~": lambda: self.browse(Path.home(), replace=True),
        }
        self.app.present(p, replace=replace)

    def toggle_hidden(self):
        self.hidden = not self.hidden
        self.browse(replace=True, focus=self.app.panel.current())

    def location(self):
        self.app.prompt(
            "Open path",
            self.go,
            placeholder="File or folder",
            body=f"Relative to {self.folder}",
            verb="open",
        )

    def _path(self, value):
        value = value.strip()
        if not value:
            raise ValueError("Enter a file or folder path.")
        if value[0] in "'\"" and value.endswith(value[0]):
            value = value[1:-1]
        try:
            path = Path(value).expanduser()
        except RuntimeError:
            raise ValueError("Cannot resolve this home directory.") from None
        return path if path.is_absolute() else self.folder / path

    def go(self, value):
        if not value.strip():
            return
        path = self._path(value)
        if path.is_dir():
            self.browse(path.resolve(), replace=self.app.panel.tag == "files")
        else:
            self.app.open(path)

    def paste(self, text):
        text = text.strip()
        if not text:
            return
        panel = self.app.panel
        raw = text.strip("'\"")
        if panel.tag == "shelf" and not (
            Path(raw).is_absolute()
            or raw.startswith(("~", "./", "../"))
            or (len(raw) <= 255 and (self.folder / raw).exists())
        ):
            panel.field = Field()
            self.app.key("paste", text)
        else:
            self.go(text)

    def add(self, path=None):
        path = path or self.folder
        self.app.confirm(
            f"Track {path}? Books in this folder and its subfolders stay in place. "
            "Hidden files and standalone images are skipped.",
            lambda: self.scan([path]),
            "Add folder and track changes",
        )

    def scan(self, paths=(), quiet=False, *, previous=None):
        paths = tuple(paths)
        if self.pending:
            # A background refresh can still be running when a user adds a
            # folder or explicitly asks us to check again. Keep those requests.
            if not quiet:
                request = (paths, previous)
                if request not in self._queued:
                    self._queued.append(request)
                self.app.say("Queued for the next scan")
            return
        self.pending = True
        self._quiet = quiet
        if paths:
            self.filter, self.collection, self.group = "all", None, None
            self.show()
        elif self.app.panel.tag == "shelf":
            self.refresh()
        elif not quiet:
            self.app.say("Looking for books…")

        def progress(checked, added):
            p = self.app.panel
            if not self.pending or not p or p.tag != "shelf" or self.query:
                return
            # Make the first results usable during a long import. Rebuilding
            # the whole list on every progress report would be quadratic.
            if added and not p.entries and not self.filtered():
                self.refresh()
            p.subtitle = f"Scanning…  {checked:,} checked"
            self.app.changed.set()

        async def work():
            try:
                if not self.app.running:
                    return
                loop = asyncio.get_running_loop()

                def report(checked, added):
                    loop.call_soon_threadsafe(progress, checked, added)

                result = await asyncio.to_thread(self.db.scan, paths, progress=report)
                if result.cancelled:
                    return
                if previous and not result.errors and paths[0] in self.db.roots():
                    self.db.untrack(previous)
                self.errors = result.errors
                if not quiet or result.added or result.moved:
                    parts = [
                        f"{n} {name}"
                        for name, n in (
                            ("added", result.added),
                            ("updated", result.updated),
                            ("moved", result.moved),
                            ("missing", result.missing),
                        )
                        if n
                    ]
                    if paths and len(paths) == 1 and Path(paths[0]).is_dir():
                        source = Path(paths[0])
                        parts.insert(0, "Tracking " + (source.name or str(source)))
                    if result.errors:
                        if previous:
                            parts.append("Previous folder kept")
                        parts.append(f"{len(result.errors)} skipped · E for details")
                    self.app.say("   ".join(parts) or "Library up to date", 5)
            finally:
                self.pending = False
                p = self.app.panel
                if p and p.tag == "shelf":
                    self.refresh(getattr(p.current(), "id", None))
                elif p and p.tag == "welcome":
                    self.show()
                elif p and p.tag == "folders":
                    self.folders(replace=True)
                if self._queued and self.app.running:
                    targets, old = self._queued.pop(0)
                    self.scan(targets, previous=old)

        self.app.run_task(work())

    def report(self):
        self.app.message(
            "Import report", "\n\n".join(self.errors) or "No errors in the latest scan."
        )

    def folders(self, *, replace=False):
        roots = self.db.roots()
        items = self.db.items()
        entries = []
        offline = set()
        for root in roots:
            try:
                online = root.is_dir()
            except OSError:
                online = False
            if online:
                state = str(sum(item.path.is_relative_to(root) for item in items))
            else:
                offline.add(root)
                state = "Offline"
            entries.append(PathChoice(short_path(root), root, right=state, keywords=str(root)))

        def relocate():
            old = panel.current()
            if old not in offline:
                self.app.say("Choose an offline folder to relocate")
                return

            def submit(value):
                path = self._path(value).resolve()
                if not path.is_dir():
                    raise ValueError(f"Cannot find folder {path}")
                self.scan([path], previous=old if old != path else None)

            self.app.prompt(
                "Relocate tracked folder",
                submit,
                placeholder="New folder path",
                body=f"Previous folder\n{short_path(old, 38)}",
                verb="track",
            )

        def stop():
            path = panel.current()
            if not path:
                return

            def untrack():
                self.db.untrack(path)
                # A running automatic scan took its snapshot before this
                # change. Avoid importing more files from the removed root.
                if self.pending and self._quiet:
                    self.db.cancel_scan()
                self._queued = [q for q in self._queued if path not in q[0] and path != q[1]]
                if panel.parent and panel.parent.tag == "files" and panel.parent.directory == path:
                    panel.parent.tracked = False
                if not self.db.roots() and panel.parent and panel.parent.tag == "welcome":
                    self.welcome()
                else:
                    self.folders(replace=True)
                self.app.say("Stopped tracking " + (path.name or str(path)))

            self.app.confirm(
                f"Stop scanning {path}? Books stay in the library.", untrack, "Stop tracking"
            )

        footer = [
            ("Enter", "view"),
            ("o", "add"),
            ("r", "refresh"),
            ("D", "stop tracking"),
            ("Esc", "back"),
        ]
        if offline:
            footer = [
                ("Enter", "view"),
                ("m", "relocate"),
                ("D", "stop"),
                ("r", "refresh"),
                ("o", "add"),
                ("Esc", "back"),
            ]
        panel = Panel(
            "Tracked folders",
            "folders",
            lambda path: self.scope(group=("Tracked", path)),
            entries,
            footer=footer if roots else [("o", "add folder"), ("Esc", "back")],
            message="Press o to browse, then a inside the folder to track it.",
            actions={"D": stop, "o": self.browse, "r": self.scan, "m": relocate},
        )
        if replace and (current := self.app.panel.current()) in roots:
            panel.index = roots.index(current)
        self.app.present(panel, replace=replace)

    def select(self):
        p = self.app.panel
        if item := p.current():
            self.marked.symmetric_difference_update({item.id})
            p.move(1)

    def select_all(self):
        ids = {e.value.id for e in self.app.panel.entries}
        self.marked = set() if self.marked == ids else ids

    def selection(self):
        p = self.app.panel
        if self.marked:
            return [e.value for e in p.entries if e.value.id in self.marked]
        item = p.current()
        return [item] if item else []

    def context(self):
        p = self.app.panel
        current = p.current()
        if current is None:
            return
        if p.tag == "files":
            entries = [Choice("Open", lambda: p.choose(current), right="Enter")]
            title = current.name or str(current)
            if current.is_dir():
                entries.append(Choice("Add and track this folder", lambda: self.add(current)))
            else:
                entries.append(
                    Choice("Add to library without reading", lambda: self.scan([current]))
                )
        else:
            items = self.selection()
            title = f"{len(items)} selected" if self.marked else current.meta.title
            favorite = (
                "Remove from favorites" if all(b.favorite for b in items) else "Add to favorites"
            )
            finished = (
                "Return to reading"
                if all(b.status == "finished" for b in items)
                else "Mark finished"
            )
            entries = [
                Choice("Organize on shelves", self.organize, right="S"),
                Choice(favorite, self.star, right="*"),
                Choice(finished, self.finish, right="F"),
            ]
            if any(b.status != "new" for b in items):
                entries.append(Choice("Mark unread…", self.unread))
            if self.marked:
                entries.append(Choice("Clear selection", self.marked.clear))
            else:
                entries[0:0] = [
                    Choice(
                        "Locate missing book…" if current.missing else "Read",
                        lambda: self.open(current),
                        right="Enter",
                    ),
                    Choice("Book details", self.details, right="i"),
                ]
                entries.extend(
                    [
                        Choice(
                            "Show in folder",
                            lambda: self.browse(current.path.parent, focus=current.path),
                        ),
                        Choice("Select for group actions", self.select, right="x"),
                    ]
                )
            entries.append(Choice("Forget from library…", self.remove, right="D"))

        def choose(action):
            self.app.dismiss()
            action()

        shortcuts = {
            e.right: lambda action=e.value: choose(action) for e in entries if len(e.right) == 1
        }
        self.app.present(
            Panel(
                title,
                "actions",
                choose,
                entries,
                actions=shortcuts,
                footer=[("Enter", "choose"), ("Esc", "back")],
            )
        )

    def details(self):
        if item := self.app.panel.current():
            self.app.tools.info(item)

    def updated(self, items, message):
        self.marked.clear()
        reader = self.app.reader
        if reader and any(item.id == reader.item.id for item in items):
            reader.item = self.db.get(reader.item.id) or reader.item
        self.refresh(items[0].id)
        self.app.say(message)

    def star(self):
        if items := self.selection():
            add = not all(b.favorite for b in items)
            self.db.set_favorite([b.id for b in items], add)
            self.updated(items, "Added to favorites" if add else "Removed from favorites")

    def finish(self):
        if items := self.selection():
            status = "reading" if all(b.status == "finished" for b in items) else "finished"
            self.db.set_status([b.id for b in items], status)
            self.updated(items, "Marked as " + status)

    def unread(self):
        items = self.selection()
        if not items:
            return
        ids = {b.id for b in items}

        def reset():
            # Retire an open copy first so a later autosave cannot undo this reset.
            if self.app.reader and self.app.reader.item.id in ids:
                self.app.retire()
            self.db.set_status(ids, "new")
            self.updated(items, "Marked as unread")

        label = "this book" if len(items) == 1 else f"{len(items)} books"
        self.app.confirm(
            f"Reset reading progress for {label}? Notes, bookmarks and reading time stay.",
            reset,
            "Mark unread",
        )

    def remove(self):
        items = self.selection()
        if not items:
            return
        ids = {item.id for item in items}

        def forget():
            if self.app.reader and self.app.reader.item.id in ids:
                self.app.retire()
            self.db.remove(ids)
            self.marked.clear()
            if self.collection and self.collection not in self.db.shelves():
                self.collection = None
            self.refresh()

        if len(items) == 1:
            question = "Forget this book, its progress and all notes? The file stays on disk."
            label = "Forget " + items[0].meta.title
        else:
            question = (
                f"Forget {len(items)} books, their progress and all notes? Files stay on disk."
            )
            label = f"Forget {len(items)} books"
        self.app.confirm(question, forget, label)

    def sort(self):
        def change(order):
            if order:
                self.order = order
                self.db.set_setting("sort", order)
                self.app.dismiss()

        self.app.present(
            Panel(
                "Sort by",
                "sort",
                change,
                [Choice(k.capitalize(), k) for k in ORDER],
                index=ORDER.index(self.order),
            )
        )

    def scope(self, status="all", collection=None, group=None):
        self.filter, self.collection, self.group = status, collection, group
        self.show()

    def filters(self):
        books = self.db.items()
        counts = Counter(b.status for b in books)
        counts.update(
            all=len(books),
            favorites=sum(b.favorite for b in books),
            missing=sum(b.missing for b in books),
        )
        options = [Choice(k.capitalize(), ("status", k), right=str(counts[k])) for k in FILTER]
        for key, field in GROUPS.items():
            if any(field(b) for b in books):
                options.append(Choice(f"By {key.lower()}…", ("group", key)))
        for name, members in self.db.memberships().items():
            options.append(Choice(name, ("shelf", name), right=f"Shelf   {len(members)}"))

        def change(choice):
            kind, value = choice
            if kind == "status":
                self.scope(status=value)
            elif kind == "shelf":
                self.scope(collection=value)
            else:
                values = Counter(filter(None, map(GROUPS[value], books)))
                choice_type = PathChoice if value == "Folder" else Choice
                entries = [
                    choice_type(str(v), v, right=str(values[v]))
                    for v in sorted(values, key=lambda v: natural(str(v)))
                ]

                def choose(v):
                    self.scope(group=(value, v))

                index = next(
                    (i for i, e in enumerate(entries) if self.group == (value, e.value)), 0
                )
                self.app.present(Panel(value, "group", choose, entries, index=index))

        active = ("status", self.filter)
        if self.collection:
            active = ("shelf", self.collection)
        elif self.group:
            active = ("group", self.group[0])
        index = next((i for i, e in enumerate(options) if e.value == active), 0)
        self.app.present(Panel("Show", "filters", change, options, index=index))

    def organize(self, item=None):
        items = [item] if item else self.selection()
        if not items:
            return
        ids = {b.id for b in items}
        memberships = self.db.memberships()

        def save(name, member=True):
            if not name.strip():
                return
            self.db.set_shelf(ids, name, member)
            self.marked.clear()
            if not member and self.collection == name and name not in self.db.shelves():
                self.collection = None
            self.app.dismiss()
            self.app.say(("Added to " if member else "Removed from ") + name)

        def change(name):
            if name:
                save(name, not ids.issubset(memberships[name]))
            else:
                self.app.prompt("New shelf", save, placeholder="Shelf name")

        def rename():
            if name := panel.current():

                def submit(value):
                    new = self.db.rename_shelf(name, value)
                    if self.collection == name:
                        self.collection = new
                    self.app.dismiss()
                    self.app.say("Renamed to " + new)

                self.app.prompt("Rename shelf", submit, value=name, verb="rename")

        def remove_shelf():
            if name := panel.current():

                def remove():
                    self.db.remove_shelf(name)
                    if self.collection == name:
                        self.collection = None
                    self.app.dismiss()
                    self.app.say("Removed shelf " + name)

                self.app.confirm(
                    f"Remove “{name}”? Books, notes and reading progress stay in your library.",
                    remove,
                    "Remove shelf",
                )

        options = []
        for name, members in memberships.items():
            n = len(ids & members)
            state = "✓" if n == len(ids) else f"{n} of {len(ids)}" if n else ""
            options.append(Choice(name, name, right=state))
        options.append(Choice("Create a shelf…", ""))
        index = next((i for i, e in enumerate(options) if e.value == self.collection), 0)
        panel = ShelfMenu(
            "Shelves",
            "organize",
            change,
            options,
            index=index,
            subtitle=items[0].meta.title if len(items) == 1 else f"{len(items)} books",
            actions={"r": rename, "D": remove_shelf},
        )
        self.app.present(panel)

    def stats(self):
        books = self.db.items()
        counts = [sum(b.status == state for b in books) for state in ("new", "reading", "finished")]
        mins = int(sum(item.seconds for item in books) // 60)
        count = len(self.db.shelves())
        marks = len(self.db.annotations())
        text = [
            f"{len(books)} {'book' if len(books) == 1 else 'books'}   ·   {count} {'shelf' if count == 1 else 'shelves'}",
            f"{counts[0]} unread   ·   {counts[1]} in progress   ·   {counts[2]} finished",
            f"{mins // 60}h {mins % 60:02d}m read   ·   {marks} {'mark' if marks == 1 else 'marks'}",
        ]
        recent = [b for b in books if b.status == "reading" and not b.missing][:5]
        if recent:
            text.extend(
                [
                    "In progress",
                    "\n".join(f"{round(100 * b.progress)}%   {b.meta.title}" for b in recent),
                ]
            )
        self.app.message("Reading overview", "\n\n".join(text))

    def completed(self):
        r = self.app.reader
        self.app.save()
        self.db.set_status(r.item.id, "finished")
        r.item = self.db.get(r.item.id)
        options = [
            Choice("Return to library", self.show),
            Choice("Read again", lambda: self.again(r)),
            Choice("Stay here", self.app.dismiss),
        ]

        def visit(pos):
            r.move_to(pos, True)
            self.app.dismiss()

        if r.book.illustrations and r.pos < r.book.illustrations:
            options.insert(1, Choice("View illustrations", lambda: visit(r.book.illustrations)))
        if r.book.backmatter and r.pos < r.book.backmatter:
            options.append(Choice("Read license", lambda: visit(r.book.backmatter)))
        if r.item.meta.series:
            series = [
                b for b in self.db.items(sort="series") if b.meta.series == r.item.meta.series
            ]
            i = next((i for i, b in enumerate(series) if b.id == r.item.id), -1)
            if i >= 0 and i + 1 < len(series) and not series[i + 1].missing:
                nxt = series[i + 1]
                options.insert(
                    0, Choice("Next in series · " + nxt.meta.title, lambda: self.open(nxt))
                )
        self.app.present(
            Panel(
                "Finished",
                "finished",
                lambda action: action(),
                options,
                subtitle=r.book.meta.title,
                footer=[("Enter", "choose"), ("Esc", "back")],
            )
        )

    def again(self, r):
        self.db.set_status(r.item.id, "reading")
        r.item = self.db.get(r.item.id)
        r.beginning(r.book.start or Position())
        self.app.panel = None
