"""The home shelf and file picker. Direct opens and scans share the same index."""

from __future__ import annotations

import asyncio
from pathlib import Path

from . import formats
from .library import Item
from .model import Position
from .panels import Choice, Field, Panel

DEMO = Path(__file__).with_name("the-night-ferry.md")
ORDER = ["recent", "title", "author", "series", "progress", "added"]
FILTER = ["all", "reading", "new", "favorites", "finished", "missing"]


def description(item: Item) -> str:
    data = item.meta
    series = f"{data.series} {data.number}".strip()
    return "   ·   ".join(filter(None, [data.author, series, item.path.suffix[1:].upper()]))


def as_choice(item: Item) -> Choice:
    status = {"finished": "Read", "reading": f"{round(item.progress * 100)}%", "new": "New"}[
        item.status
    ]
    if item.missing:
        status = "Missing"
    star = "★ " if item.favorite else ""
    return Choice(star + item.meta.title, item, description(item), status, str(item.path))


class Shelf:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.order = self.db.setting("sort", "recent")
        if self.order not in ORDER:
            self.order = "recent"
        self.filter = "all"
        self.collection = None
        self.query = ""
        self.pending = False
        self.errors: list[str] = []
        self.folder = Path(self.db.setting("folder", str(Path.cwd())))
        self.hidden = False

    def show(self, query="", focus=None):
        self.app.save()
        self.query = query
        if query:
            self.filter = "all"
            self.collection = None
        panel = Panel(
            "Library",
            "shelf",
            self.open,
            filtered=False,
            footer=[
                ("Enter", "read"),
                ("/", "find"),
                ("o", "open"),
                ("f", "filter"),
                ("s", "sort"),
                ("?", "more"),
            ],
        )
        if query:
            panel.field = Field(query)
        panel.placeholder = "Title, author, series or file"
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
            "d": lambda: self.app.open(DEMO),
            "r": self.scan,
            "R": self.folders,
            "a": self.add,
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
        p.entries = [as_choice(item) for item in items]
        p.index = min(p.index, max(0, len(items) - 1))
        if focus:
            p.index = next((i for i, b in enumerate(items) if b.id == focus), p.index)
        title = self.collection or ("Library" if self.filter == "all" else self.filter.capitalize())
        p.title = f"{title}   {len(items)}" if items else title
        p.subtitle = "Scanning…" if self.pending else self.order.capitalize()
        if self.query and not p.field:
            p.subtitle = f"“{self.query}”"
        if p.field is not None:
            p.footer = [("Enter", "read"), ("Tab", "keep results"), ("Esc", "clear")]
        else:
            p.footer = [
                ("Enter", "read"),
                ("/", "find"),
                ("o", "open"),
                ("f", "filter"),
                ("s", "sort"),
                ("?", "more"),
            ]
        if self.pending:
            p.message = "Looking for books…"
        elif self.query or self.collection or self.filter != "all":
            p.message = "No books match. Press Esc to reset."
        elif not items and p.field is None:
            self.welcome()

    def welcome(self):
        actions = [
            Choice(
                "Open a book or folder", "o", "Press a inside a folder to add all its books.", "o"
            ),
            Choice("Read The Night Ferry", "d", "A short story included with Peruse.", "d"),
        ]
        if self.errors:
            actions.append(Choice("View import report", "E", right="E"))

        def run(key):
            if key:
                self.app.key(key)

        p = Panel(
            "Peruse",
            "welcome",
            run,
            actions,
            footer=[("Enter", "open"), ("↑ ↓", "choose"), ("q", "quit")],
        )
        p.actions = {
            "o": self.browse,
            "a": self.browse,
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
            self.open(item)
        else:
            self.browse()

    def open(self, item):
        if item is None:
            if not self.query and not self.collection and self.filter == "all":
                self.browse()
            return
        self.app.open(item.path)

    def browse(self, path: Path | None = None, *, replace=False):
        path = path or self.folder
        if not path.is_dir():
            path = Path.cwd()

        def choose(entry):
            if entry is None:
                return
            if entry.is_dir():
                self.browse(entry, replace=True)
            else:
                self.app.open(entry)

        entries = []
        if path.parent != path:
            entries.append(Choice("..", path.parent, right="Parent"))
        try:
            children = [
                (p.is_dir(), p)
                for p in path.iterdir()
                if (self.hidden or not p.name.startswith("."))
                and (p.is_dir() or formats.supported(p) and p.is_file())
            ]
            for folder, child in sorted(children, key=lambda v: (not v[0], v[1].name.casefold())):
                entries.append(
                    Choice(
                        child.name + ("/" if folder else ""),
                        child,
                        right="Folder" if folder else child.suffix[1:].upper(),
                    )
                )
        except OSError as exc:
            self.app.message("Cannot browse", str(exc))
            return
        self.folder = path
        self.db.set_setting("folder", str(path))
        p = Panel(
            path.name or str(path),
            "files",
            choose,
            entries,
            subtitle="Open",
            footer=[
                ("Enter", "open"),
                ("a", "add folder"),
                ("/", "find"),
                (".", "hidden"),
                ("Esc", "back"),
            ],
        )
        p.index = 1 if len(entries) > 1 and entries[0].label == ".." else 0
        p.actions = {
            "left": lambda: self.browse(path.parent, replace=True),
            "backspace": lambda: self.browse(path.parent, replace=True),
            "a": self.add,
            ".": self.toggle_hidden,
            "g": self.location,
            "~": lambda: self.browse(Path.home(), replace=True),
        }
        self.app.present(p, replace=replace)

    def toggle_hidden(self):
        self.hidden = not self.hidden
        self.browse(replace=True)

    def location(self):
        def go(value):
            path = Path(value).expanduser()
            if not path.is_absolute():
                path = self.folder / path
            if path.is_dir():
                self.browse(path.resolve(), replace=True)
            else:
                self.app.open(path)

        self.app.prompt("Open path", go, str(self.folder) + "/", verb="open")

    def add(self):
        if self.app.panel.tag != "files":
            self.browse()
            return
        path = self.folder
        self.app.confirm(
            f"Add all books under {path}?",
            lambda: self.scan([path]),
            "Add folder and track changes",
        )

    def scan(self, paths=(), quiet=False):
        if self.pending:
            self.app.say("A scan is already running")
            return
        self.pending = True
        if not quiet:
            self.filter = "all"
            self.collection = None
            self.show()

        async def work():
            try:
                if not self.app.running:
                    return
                result = await asyncio.to_thread(self.db.scan, paths)
                self.errors = result.errors
                if not quiet or result.added or result.moved:
                    summary = (
                        f"{result.added} added   {result.updated} updated   {result.moved} moved"
                    )
                    if result.missing:
                        summary += f"   {result.missing} missing"
                    if result.errors:
                        summary += f"   {len(result.errors)} skipped · E for details"
                    self.app.say(summary, 5)
            finally:
                self.pending = False
                p = self.app.panel
                if p and p.tag == "shelf":
                    self.refresh(getattr(p.current(), "id", None))
                elif p and p.tag == "welcome":
                    self.show()

        self.app.run_task(work())

    def report(self):
        self.app.message(
            "Import report", "\n\n".join(self.errors) or "No errors in the latest scan."
        )

    def folders(self):
        roots = self.db.roots()

        def choose(path):
            if path:
                self.app.confirm(
                    f"Stop scanning {path}? Books stay in the library.",
                    lambda: self.db.untrack(path),
                    "Stop tracking",
                )

        self.app.present(
            Panel(
                "Tracked folders",
                "folders",
                choose,
                [Choice(str(r), r) for r in roots],
                footer=[("Enter", "stop tracking"), ("Esc", "back")],
                message="Open a folder with o, then press a to track it.",
            )
        )

    def details(self):
        if item := self.app.panel.current():
            self.app.tools.info(item)

    def star(self):
        if item := self.app.panel.current():
            self.db.set_favorite(item.id, not item.favorite)
            self.refresh(item.id)

    def finish(self):
        if item := self.app.panel.current():
            self.app.status(item)
            self.refresh(item.id)

    def remove(self):
        item = self.app.panel.current()
        if not item:
            return

        def forget():
            if self.app.reader and self.app.reader.item.id == item.id:
                self.app.retire()
            self.db.remove(item.id)
            self.refresh()

        self.app.confirm(
            "Forget this book, its progress and all notes? The file stays on disk.",
            forget,
            "Forget " + item.meta.title,
        )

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

    def filters(self):
        def change(key):
            if key:
                self.filter, self.collection = key
                self.show()

        options = [Choice(k.capitalize(), (k, None)) for k in FILTER]
        options.extend(Choice(name, ("all", name), right="Shelf") for name in self.db.shelves())
        index = next(
            (i for i, e in enumerate(options) if e.value == (self.filter, self.collection)), 0
        )
        self.app.present(Panel("Show", "filters", change, options, index=index))

    def organize(self, item=None):
        item = item or self.app.panel.current()
        if not item:
            return

        def save(name):
            if name.strip():
                self.db.set_shelf(item.id, name)
                self.app.dismiss()
                self.app.say("Added to " + name)

        def change(value):
            if value is None:
                return
            if not value:
                self.app.prompt("New shelf", save, placeholder="Shelf name")
                return
            member = value in assigned
            self.db.set_shelf(item.id, value, not member)
            if member and self.collection == value and value not in self.db.shelves():
                self.collection = None
            self.app.dismiss()
            self.app.say(("Removed from " if member else "Added to ") + value)

        assigned = self.db.shelves(item.id)
        options = [
            Choice(name, name, right="✓" if name in assigned else "") for name in self.db.shelves()
        ]
        options.append(Choice("Create a shelf…", ""))
        self.app.present(
            Panel(
                "Shelves",
                "organize",
                change,
                options,
                subtitle=item.meta.title,
                footer=[("Enter", "add or remove"), ("/", "find"), ("Esc", "back")],
            )
        )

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
        r.move_to(Position(), True)
        self.app.panel = None
