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
        if not panel.entries and not self.pending and not query and self.filter == "all":
            panel.footer = [("Enter", "browse"), ("d", "sample"), ("?", "help"), ("q", "quit")]

    def refresh(self, focus=None):
        p = self.app.panel
        if not p or p.tag != "shelf":
            return
        if p.field is not None:
            self.query = p.field.value
        items = self.db.items(self.query[:512], self.order, self.filter)
        p.entries = [as_choice(item) for item in items]
        p.index = min(p.index, max(0, len(items) - 1))
        if focus:
            p.index = next((i for i, b in enumerate(items) if b.id == focus), p.index)
        title = "Library" if self.filter == "all" else self.filter.capitalize()
        p.title = f"{title}   {len(items)}" if items else title
        p.subtitle = "Scanning…" if self.pending else self.order.capitalize()
        if p.field is not None:
            p.footer = [("Enter", "read"), ("↑ ↓", "select"), ("Esc", "clear")]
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
        elif self.query or self.filter != "all":
            p.message = "No books match. Press Esc to reset."
        elif not items:
            p.title = "Peruse"
            p.subtitle = ""
            p.message = "Your library is empty.\n\nOpen a book or add a folder to get started.\nPeruse remembers your place when you come back."
            p.footer = [("Enter", "browse"), ("d", "sample"), ("?", "help"), ("q", "quit")]

    def continue_reading(self):
        item = self.db.recent()
        if item:
            self.open(item)
        else:
            self.browse()

    def open(self, item):
        if item is None:
            if not self.query and self.filter == "all":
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

        self.app.prompt("Open path", go, str(self.folder) + "/")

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
                self.refresh()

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
                self.filter = key
                self.show()

        self.app.present(
            Panel(
                "Show",
                "filters",
                change,
                [Choice(k.capitalize(), k) for k in FILTER],
                index=FILTER.index(self.filter),
            )
        )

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
