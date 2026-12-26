"""Peruse's event-driven application controller."""

from __future__ import annotations

import asyncio
import base64
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path

from . import formats
from .commands import DISPLAY, Command, commands
from .layout import cells, clean, cut
from .library import Library
from .model import BookError, Position
from .pagegrid import PageGrid
from .pageview import PageView
from .panels import Choice, Field, Panel, hints, reading_panel
from .reading import Preferences, Reading
from .readtools import ReadTools
from .screen import THEMES, Screen, color_depth
from .shelf import Shelf, book_choices

ERRORS = (OSError, BookError, ValueError, sqlite3.Error)


class App:
    def __init__(self, db: Library):
        self.db = db
        self.prefs = Preferences.load(db)
        if self.prefs.theme not in THEMES:
            self.prefs.theme = "Terminal"
        self.reader: Reading | None = None
        self.panel: Panel | None = None
        self.shelf = Shelf(self)
        self.tools = ReadTools(self)
        self.running = True
        self.notify = ""
        self.tips = []
        self.expiry = 0.0
        self.jobs: set[asyncio.Task] = set()
        self.grid_lock = asyncio.Lock()
        self.retired = []
        self.changed = asyncio.Event()
        self.output = ""
        self.last_input = self.last_save = time.monotonic()
        self.loading = 0
        self.size = (0, 0)

    def run_task(self, coro):
        async def safe():
            try:
                await coro
            except ERRORS as exc:
                self.message("Could not finish", str(exc))
            except Exception as exc:  # noqa: BLE001 - surface a background task failure in the TUI
                self.message("Unexpected problem", f"{type(exc).__name__} · {exc}")
            finally:
                self.changed.set()

        job = asyncio.create_task(safe())
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    def start(self, path: Path | None = None, query="", paths=()):
        if path:
            self.open(path)
        else:
            self.shelf.show(query)
            if paths:
                self.shelf.scan(paths)
            elif self.db.has_sources():
                self.shelf.scan(quiet=True)

    def open(self, path: Path, position: Position | None = None, *, reload=False):
        # A rescan can move the current book and put a different title at
        # the cached path. Reuse only the same, unchanged library entry.
        if (
            self.reader
            and not reload
            and self.reader.item.path == path.resolve()
            and (item := self.db.resolve(self.reader.item.id))
            and not item.missing
            and item.path == path.resolve()
            and item.meta == self.reader.book.meta
            and self.reader.modified == path.stat().st_mtime_ns
        ):
            if position is not None:
                self.reader.move_to(position, True)
            self.panel = None
            self.db.mark_opened(item.id)
            self.reader.item = item
            return
        self.save()
        self.loading += 1
        ticket = self.loading
        waiting = Panel("Opening…", "loading", body=path.name, footer=[("Esc", "cancel")])
        self.present(waiting)

        def load():
            modified = path.stat().st_mtime_ns
            book = formats.open_book(path)
            try:
                item = self.db.add(path, book.meta)
                view = PageView.load(self.db.page_view(item.id)) if book.page else None
                reader = Reading(book, item, self.prefs, self.db.annotations(item.id), view)
                reader.modified = modified
                if position is not None:
                    reader.move_to(position)
                    reader.reveal(reader.pos)
                return reader
            except BaseException:
                if book.close:
                    book.close()
                raise

        async def run():
            try:
                reader = await asyncio.to_thread(load)
            except ERRORS as exc:
                if self.panel is waiting:
                    self.dismiss()
                    self.message("Cannot open book", str(exc))
                return
            if ticket != self.loading or self.panel is not waiting or not self.running:
                if reader.book.close:
                    reader.book.close()
                return
            self.retire()
            self.reader = reader
            self.panel = None
            fresh = not reader.item.opened
            self.db.mark_opened(reader.item.id)
            reader.item = self.db.get(reader.item.id)
            if reader.pos != reader.item.pos:
                reader.dirty = True
            if reader.picture:
                self.notify = ""
            elif self.prefs.footer and not self.db.setting("introduced", False):
                intro = (
                    ("Home", "front matter") if fresh and reader.book.start else ("Tab", "library")
                )
                self.suggest([("Space", "next"), intro, ("?", "controls"), ("q", "quit")], 5)
                self.db.set_setting("introduced", True)
            elif (
                self.prefs.footer
                and fresh
                and reader.book.start
                and reader.pos == reader.book.start
            ):
                self.suggest(
                    [("Home", "front matter"), ("J", "start of text"), ("t", "contents")], 4
                )

        self.run_task(run())

    def retire(self):
        self.tools.stop.set()
        if self.reader:
            self.save()
            if self.reader.book.close:
                self.retired.append(self.reader.book.close)
            self.reader = None

    def save(self):
        r = self.reader
        if r and (r.dirty or r.elapsed > 0.1):
            self.db.save(
                r.item.id,
                r.resume_pos,
                min(0.999, r.progress.fraction(r.resume_pos)),
                r.elapsed,
                excerpt=self.shelf.excerpt(r),
                page_view=r.page_view.state(r.picture) if r.book.page else None,
            )
            r.dirty = False
            r.elapsed = 0
            r.item = self.db.get(r.item.id) or r.item
        self.last_save = time.monotonic()

    async def shutdown(self):
        self.running = False
        self.tools.stop.set()
        self.db.cancel_scan()
        if self.jobs:
            await asyncio.gather(*self.jobs, return_exceptions=True)
        self.retire()
        for close in self.retired:
            close()
        self.retired.clear()
        self.shelf.covers.clear()

    def tick(self):
        now = time.monotonic()
        if not self.jobs and self.retired:
            for close in self.retired:
                close()
            self.retired.clear()
        if self.notify and now >= self.expiry:
            self.notify = ""
            self.changed.set()
        r = self.reader
        if r:
            r.tick(not self.panel and (r.automatic or now - self.last_input < 180))
            if r.page_hints_until and now >= r.page_hints_until:
                r.page_hints_until = 0
                self.changed.set()
            if r.automatic and not self.panel and now >= r.next_step:
                if r.after is None:
                    r.automatic = False
                    self.say("End of book")
                elif r.rows:
                    words = r.reading_units(r.rows[0].text)
                    r.line(1)
                    r.next_step = now + max(0.45, 60 * words / self.prefs.pace)
                self.changed.set()
            if now - self.last_save >= 4:
                self.save()

    def say(self, text, seconds=2.8):
        self.tips = []
        self.notify, self.expiry = text, time.monotonic() + seconds
        self.changed.set()

    def suggest(self, pairs, seconds=2.8):
        self.say("   ".join(f"{key} {name}" for key, name in pairs), seconds)
        self.tips = pairs

    def present(self, panel, *, root=False, replace=False):
        if self.reader:
            self.reader.automatic = False
        if not root:
            panel.parent = self.panel.parent if replace and self.panel else self.panel
        self.panel = panel
        self.changed.set()

    def dismiss(self):
        if not self.panel:
            return
        old = self.panel
        if old.tag == "search":
            self.tools.stop.set()
        self.panel = old.parent
        if self.panel is None and self.reader is None:
            self.shelf.show()
        if self.panel and self.panel.tag == "welcome" and self.db.items():
            self.shelf.show()
        elif self.panel and self.panel.tag == "shelf":
            self.shelf.refresh(getattr(self.panel.current(), "id", None))

    def message(self, title, body):
        self.present(
            Panel(
                title,
                "message",
                body=body or "No details available.",
                footer=[("Esc", "back"), ("↑ ↓", "scroll")],
            )
        )

    def confirm(self, title, callback, label):
        def answer(value):
            self.dismiss()
            if value:
                callback()

        panel = Panel(
            "Confirm",
            "confirm",
            answer,
            [Choice("Cancel", False), Choice(label, True)],
            footer=[("Enter", "choose"), ("Esc", "cancel")],
        )
        panel.message = title
        self.present(panel)

    def prompt(self, title, callback, value="", placeholder="", body="", verb="save"):
        def submit(text):
            self.dismiss()
            callback(text)

        self.present(
            Panel(
                title,
                "prompt",
                submit,
                field=Field(value),
                prompt=True,
                body=body,
                placeholder=placeholder,
                footer=[("Enter", verb), ("Esc", "cancel")],
            )
        )

    def status(self, item):
        status = "reading" if item.status == "finished" else "finished"
        self.db.set_status(item.id, status)
        if self.reader and self.reader.item.id == item.id:
            self.reader.item = self.db.get(item.id)
            self.reader.dirty = True
        self.say("Marked as " + status)

    def preference(self, key, value, announce=True):
        setattr(self.prefs, key, value)
        self.db.set_setting(key, value)
        if announce:
            self.say(
                f"{key.capitalize()}   {('on' if value else 'off') if isinstance(value, bool) else value}"
            )

    def settings(self, replace=False, index=0):
        p = self.prefs
        choices = [
            ("theme", "Colors"),
            ("width", "Column width"),
            ("compact", "Compact paragraphs"),
            ("justify", "Justify prose"),
            ("spread", "Two columns at 100+ cells"),
            ("illustrations", "Inline illustrations"),
            ("footer", "Show progress"),
            ("minutes", "Estimate time left"),
            ("pace", "Reading speed · words/min"),
            ("mouse", "Mouse & wheel"),
            ("reset", "Restore defaults"),
        ]

        def option(key, label):
            value = getattr(p, key, "")
            if key == "theme" and color_depth() <= 16:
                value = "Terminal" if color_depth() else "Monochrome"
            if key == "minutes" and p.minutes:
                value = "Chapter" if p.chapter_time else "Book"
            if isinstance(value, bool):
                value = "On" if value else "Off"
            return Choice(label, key, right=str(value))

        def restore():
            for k, v in asdict(Preferences()).items():
                self.preference(k, v, False)
            self.settings(True, 0)
            self.say("Reading defaults restored")

        def change(key, step=None):
            if not key:
                return
            if key == "theme" and color_depth() <= 16:
                self.say("Themes need 256 colors" if color_depth() else "Color is disabled")
                return
            if key == "reset":
                if step is None:
                    self.confirm("Restore all reading preferences?", restore, "Restore defaults")
                else:
                    self.say("Press Enter to restore defaults")
                return
            step = step or 1
            if key == "minutes":
                current = 1 + int(p.chapter_time) if p.minutes else 0
                mode = (current + step) % 3
                self.preference("minutes", mode != 0, False)
                self.preference("chapter_time", mode == 2, False)
            else:
                value = getattr(p, key)
                if key in {"theme", "illustrations"}:
                    values = list(THEMES) if key == "theme" else ["Auto", "On", "Off"]
                    value = values[(values.index(value) + step) % len(values)]
                elif key == "width":
                    value = min(120, max(30, p.width + step * 2))
                elif key == "pace":
                    value = min(900, max(60, p.pace + step * 20))
                else:
                    value = not value
                self.preference(key, value, False)
            self.settings(True, panel.index)

        panel = Panel(
            "Reading preferences",
            "settings",
            change,
            [option(*entry) for entry in choices],
            index=index,
            footer=[("← →", "change"), ("↑ ↓", "select"), ("Esc", "done")],
        )
        panel.actions = {
            "left": lambda: change(panel.current(), -1),
            "right": lambda: change(panel.current(), 1),
        }
        self.present(panel, replace=replace)

    def help(self, context):
        entries = commands(context)
        r = self.reader
        if context == "reader":
            if not r.book.start:
                entries = [c for c in entries if c.key != "J"]
            if not r.book.page and not r.book.image:
                entries = [c for c in entries if c.key not in {"O", "p"}]
            if not r.book.page:
                entries = [c for c in entries if c.key != "P"]
                if r.plates:
                    entries.insert(
                        3,
                        Command(
                            "P", "Browse illustrations", keywords="gallery pictures plates images"
                        ),
                    )
        elif context == "picture":
            image = r.picture
            if image.key:
                entries = [
                    c
                    for c in entries
                    if c.key not in {" ", "backspace", "pageup", "pagedown", "down"}
                ]
                if r.plate_index is not None:
                    entries += [
                        Command("P", "Browse illustrations", keywords="gallery plates"),
                        Command("enter", "Read at this illustration"),
                    ]
                    if len(r.plates) > 1:
                        entries += [
                            Command("pagedown", "Next illustration"),
                            Command("pageup", "Previous illustration"),
                        ]
            elif r.layout.scan(r.pos):
                entries = [
                    Command("p", "Read scanned text", keywords="ocr tesseract")
                    if c.key == "p"
                    else c
                    for c in entries
                ]
            if not image.key and r.book.fixed_layout:
                entries[4:4] = [
                    Command("W", "Automatic reading size", keywords="zoom paper smart fit"),
                    Command("I", "Original or themed paper", keywords="ink colors printed PDF"),
                ]
                if r.native_text and not r.layout.scan(r.pos):
                    entries.append(
                        Command("v", "Select printed text", keywords="drag copy highlight")
                    )
            entries.append(Command("tab", "Library"))
            entries += [
                c
                for c in commands("reader")
                if c.key in {"t", "g", "i", "q", "s", "b", "B", ",", "/", "u", "U", "c-p"}
                or (c.key in {"n", "N"} and r.results)
                or (c.key == "P" and r.book.page)
                or (c.key == "enter" and r.links)
            ]

        def select(key):
            if key:
                self.dismiss()
                self.key(key)

        self.present(
            Panel(
                "Commands",
                "commands",
                select,
                [
                    Choice(
                        c.label,
                        c.key,
                        right=c.display,
                        keywords=c.keywords + " " + " ".join(c.aliases),
                    )
                    for c in entries
                ],
                field=Field(),
                placeholder="Type to find an action",
                footer=[("Enter", "run"), ("↑ ↓", "select"), ("Esc", "back")],
            )
        )

    def draw(self, w, h, plain=False):
        self.size = w, h
        out = Screen(w, h, self.prefs.theme, plain)
        if w < 20 or h < 6:
            out.centered(h // 2, "Enlarge terminal", "muted")
        elif (
            self.panel
            and self.panel.tag == "search"
            and not self.panel.expanded
            and self.can_preview_search()
        ):
            try:
                self.tools.draw_search(out)
            except ERRORS as exc:
                self.message("Cannot display match", str(exc))
                out = Screen(w, h, self.prefs.theme, plain)
                self.panel.draw(out)
        elif self.panel and (
            not self.reader
            or self.reader.picture
            or self.panel.parent
            or self.panel.tag not in {"settings", "footnote", "prompt", "selection"}
        ):
            if self.panel.tag == "search":
                self.panel.footer[1] = (
                    ("Tab", "page") if self.can_preview_search() else ("↑ ↓", "match")
                )
            self.panel.draw(out)
        elif self.reader:
            try:
                self.reader.draw(
                    out,
                    preview_footer=bool(self.panel and self.panel.tag == "settings"),
                    reserve_message=bool(self.notify and not self.tips),
                )
                if self.panel and self.panel.tag == "selection" and self.reader.select is None:
                    self.dismiss()
                if self.panel:
                    reading_panel(out, self.panel, self.prefs.width)
            except ERRORS as exc:
                self.reader.picture = None
                self.message("Cannot display page", str(exc))
                out = Screen(w, h, self.prefs.theme, plain)
                self.panel.draw(out)
        if self.reader and self.reader.picture and self.tips:
            self.notify = ""
        if self.notify and w >= 20 and h >= 6:
            out.clear_row(h - 1)
            if self.tips:
                pairs = self.tips
                if w < cells(self.notify) and pairs[0][0] == "Space":
                    pairs = (
                        [("Space", "next"), ("?", "help"), ("q", "quit")]
                        if w >= 28
                        else [("Space", "next"), ("?", "help")]
                    )
                gap = 3 if w >= 46 else 2
                width = min(w, sum(cells(k + " " + v) + gap for k, v in pairs) - gap)
                hints(out, (w - width) // 2, width, pairs)
            else:
                out.centered(h - 1, cut(clean(self.notify), w, "…"), "accent")
        return out

    def can_preview_search(self):
        return (
            self.reader
            and (not self.reader.picture or self.reader.native_text)
            and self.size[1] >= 10
        )

    def handle(self, key, paste=""):
        try:
            self.key(key, paste)
        except ERRORS as exc:
            self.message("Cannot complete action", str(exc))
        self.changed.set()

    def key(self, key, paste=""):
        self.last_input = time.monotonic()
        self.notify = ""
        if key in {"c-c", "c-q"}:
            self.running = False
        elif self.panel:
            self.panel_key(key, paste)
        elif self.reader:
            self.reader_key(key)

    def panel_key(self, key, paste):
        p = self.panel
        tag = p.tag
        if isinstance(p, PageGrid):
            p.handle(key)
            return
        if key == "paste" and p.field is None and tag in {"shelf", "welcome", "files"}:
            self.shelf.paste(paste)
            return
        if tag == "loading":
            if key == "escape":
                self.dismiss()
            elif key == "q":
                self.running = False
            return
        if p.field is not None:
            if key in {"escape", "tab"} and tag == "marks":
                # Leave typing mode on the result, so edit, view and delete
                # act on the passage the reader just found.
                mark = p.current()
                p.field = None
                p.index = next((i for i, e in enumerate(p.entries) if e.value == mark), 0)
                p.first = None
                return
            if key == "escape":
                if tag in {"commands", "search", "prompt", "switch"}:
                    self.dismiss()
                else:
                    p.field = None
                    p.index = 0
                    if tag == "shelf":
                        self.shelf.query = ""
                        self.shelf.refresh()
                return
            if key == "tab" and tag == "shelf":
                p.field = None
                self.shelf.refresh()
                return
            if key == "tab" and tag == "search" and self.can_preview_search():
                p.expanded = not p.expanded
                return
            if key == "c-r" and tag == "search":
                self.tools.pattern = not self.tools.pattern
                self.tools.search_changed()
                return
            if key == "enter" and p.prompt:
                p.choose(p.field.value)
                return
            before = p.field.value
            if p.field.type(key, paste):
                if before == p.field.value:
                    return
                p.index = 0
                if tag == "search":
                    self.tools.search_changed()
                elif tag == "switch":
                    self.switch_results()
                elif tag == "shelf":
                    self.shelf.refresh()
                return
        if key == "q" and tag in {"shelf", "welcome"}:
            self.running = False
        elif key == "," and tag == "settings":
            self.dismiss()
        elif key == "tab" and tag not in {"shelf", "welcome", "files"} and p.choose:
            p.index = (p.index + 1) % (p.limit + 1)
        elif key == "escape" and tag == "shelf" and self.shelf.filtered():
            self.shelf.clear_filter()
        elif key in {"escape", "q"} or key == "tab" and tag == "shelf":
            self.dismiss()
        elif key in p.actions:
            p.actions[key]()
        elif key in {"?", ":", "f1"} and tag in {"shelf", "files", "welcome"}:
            self.help(tag)
        elif key in {"down", "j", "c-n"}:
            p.move(1)
        elif key in {"up", "k", "c-p"}:
            p.move(-1)
        elif key in {"pageup", "c-u"}:
            p.move(-p.page_size)
        elif key in {"pagedown", "c-d", " "}:
            p.move(p.page_size)
        elif key in {"home", "g"}:
            p.index = 0
        elif key in {"end", "G"}:
            p.index = p.limit
        elif key in {"enter", "right"}:
            if p.choose and (p.current() is not None or tag in {"search", "shelf"}):
                p.choose(p.current())
            elif p.body:
                self.dismiss()
        elif key == "/" and tag not in {"message", "footnote", "confirm", "settings", "welcome"}:
            p.field = Field(self.shelf.query if tag == "shelf" else "")
            p.index = 0
            if tag == "shelf":
                self.shelf.refresh()
        elif key == "left":
            self.dismiss()

    def click(self, action, right=False):
        if not action:
            return
        self.notify = ""
        self.last_input = time.monotonic()
        kind, value = action
        if kind == "choice" and self.panel:
            self.panel.index = value
            if isinstance(self.panel, PageGrid):
                self.panel.digits = ""
            if right and self.panel.tag in {"shelf", "files"}:
                self.shelf.context()
            elif not right:
                self.key("enter")
        elif right:
            return
        elif kind == "cursor" and self.panel and self.panel.field:
            self.panel.field.cursor = value
        elif kind == "seek" and self.panel and self.panel.progress is not None:
            self.panel.choose(f"{value * 100}%")
        elif kind == "key":
            self.key(value)
        elif kind == "link":
            self.tools.follow(value)
        elif kind == "hint":
            mapping = {v: k for k, v in DISPLAY.items()} | {
                "Ctrl+R": "c-r",
                "↑ ↓": "down",
                "← →": "right",
            }
            self.key(mapping.get(value, value))
        self.changed.set()

    def switcher(self):
        def switch(item):
            self.shelf.open(item)

        panel = Panel(
            "Switch books",
            "switch",
            switch,
            field=Field(),
            filtered=False,
            placeholder="Title, author or path",
            footer=[("Enter", "read"), ("↑ ↓", "select"), ("Esc", "back")],
        )
        self.present(panel)
        self.switch_results()

    def switch_results(self):
        panel = self.panel
        query = panel.field.value.strip()
        # Keep the current book out of the way. Ctrl+P Enter returns to the
        # previous book even if the library is sorted by author or series.
        items = [
            i for i in self.db.items(query[:512]) if not i.missing and i.id != self.reader.item.id
        ]
        panel.entries = book_choices(items, "recent")
        panel.index = 0
        panel.message = (
            "No matches" if query else "No other books yet. Press Esc, then o to browse."
        )
        panel.subtitle = "Recent" if not query else f"{len(items)} found"

    def selection_actions(self):
        def choose(key):
            self.dismiss()
            if self.reader and (self.reader.select is not None or self.reader.page_selection):
                self.key(key)
            else:
                self.say("Selection no longer fits. Select the passage again.")

        entries = [
            Choice("Highlight", "enter", right="Enter"),
            Choice("Add note", "a", right="a"),
            Choice("Copy", "y", right="y"),
            Choice("Look up", "d", right="d"),
            Choice("Find in book", "/", right="/"),
        ]
        panel = Panel(
            "Selection", "selection", choose, entries, footer=[("Enter", "choose"), ("Esc", "back")]
        )
        panel.actions = {
            e.value: lambda k=e.value: choose(k) for e in entries if e.value != "enter"
        }
        self.present(panel)

    def reader_key(self, key):
        r, t = self.reader, self.tools
        if r.select is not None or r.page_selection:
            if key in {"up", "down", "j", "k", "left", "right", "h", "l", "w", " "}:
                r.fixed_selection = None
            if key in {"escape", "v", "q"}:
                r.select = r.anchor = None
                r.page_selection = None
            elif r.page_selection and key in {
                "up",
                "k",
                "down",
                "j",
                "left",
                "h",
                "right",
                "l",
                "w",
                " ",
            }:
                r.page_selection.move(r.book, key)
                if boxes := r.page_selection.boxes(r.book):
                    r.picture.reveal = boxes[0]
            elif key in {"up", "k", "down", "j"}:
                r.select = min(
                    len(r.rows) - 1, max(0, r.select + (1 if key in {"down", "j"} else -1))
                )
            elif key in {"left", "h", "right", "l", "w"}:
                r.next_word(-1 if key in {"left", "h"} else 1)
            elif key == "d":
                t.lookup(r.quote()[1])
            elif key in {"?", "f1"}:
                self.selection_actions()
            elif key == "/":
                t.pattern = False
                t.search(clean(r.quote()[1]))
            elif key == " ":
                r.anchor = r.select if r.anchor is None else None
                r.first_word = r.word if r.anchor is not None else None
            elif key == "enter":
                t.annotate("highlight")
            elif key == "a":
                t.annotate("note")
            elif key == "y":
                encoded = base64.b64encode(r.quote()[1].encode()).decode()
                self.output += "\033]52;c;" + encoded + "\a"
                r.select = r.anchor = None
                r.page_selection = None
                self.say("Sent selection to terminal clipboard")
            return
        r.try_original = False
        if key == "escape" and r.match:
            r.match = None
            return
        if r.picture and self.picture_key(key):
            return
        if (key == "V" or (key == "escape" and r.focus is not None)) and not r.picture:
            r.toggle_focus()
            if r.focus is not None:
                self.say("↑ ↓ move focus   V leave focus", 2)
            return
        if key in {"?", ":", "f1"}:
            self.help("picture" if r.picture else "reader")
            return
        key = next((c.key for c in commands("reader") if key in c.aliases), key)
        if key == "q":
            self.running = False
        elif key == "tab":
            self.shelf.show(focus=r.item.id)
            if self.db.has_sources() and not self.shelf.pending:
                self.shelf.scan(quiet=True)
        elif key == "o":
            self.shelf.browse()
        elif key == ".":
            self.shelf.browse(r.item.path.parent, focus=r.item.path)
        elif key == "c-p":
            self.switcher()
        elif key == "r":
            self.open(r.item.path, r.resume_pos, reload=True)
        elif key in {" ", "left"}:
            self.turn(1 if key == " " else -1)
        elif r.focus is not None and key in {"up", "down"}:
            if not r.step_focus(1 if key == "down" else -1):
                self.say("End of book" if key == "down" else "Beginning of book")
        elif key in {"up", "down", "c-u", "c-d"}:
            r.line(
                (1 if key in {"down", "c-d"} else -1)
                * (max(1, r.height // 2) if key.startswith("c-") else 1)
            )
        elif key == "home":
            r.beginning()
        elif key == "J":
            r.move_to(r.book.start or Position(), True)
        elif key == "G":
            r.end()
        elif key in {"H", "L"}:
            t.chapter(1 if key == "L" else -1)
        elif key in {"u", "U"}:
            if not r.jump_history(key == "u"):
                self.say("No more jumps")
        elif key == "t":
            t.contents()
        elif key == "g":
            t.go()
        elif key == "/":
            t.search()
        elif key in {"n", "N"}:
            t.next_hit(1 if key == "n" else -1)
        elif key == "enter":
            t.links()
        elif key == "p":
            t.picture()
        elif key == "P" and (r.book.page or r.plates):
            self.present(PageGrid(self))
        elif key == "O":
            t.recognize()
        elif key == "i":
            t.info()
        elif key == "v" and r.rows:
            r.start_selection()
        elif key in {"a", "b"}:
            t.annotate("note" if key == "a" else "bookmark")
        elif key == "B":
            t.marks()
        elif key == "d":
            t.lookup()
        elif key == "S":
            self.shelf.organize(r.item)
        elif key == "F":
            self.status(r.item)
        elif key == "*":
            self.db.set_favorite(r.item.id, not r.item.favorite)
            r.item = self.db.get(r.item.id)
            self.say("Added to favorites" if r.item.favorite else "Removed from favorites")
        elif key in {"s", "m", "2"}:
            name = {"s": "footer", "m": "minutes", "2": "spread"}[key]
            self.preference(name, not getattr(self.prefs, name), key != "s")
            if key == "s" and self.prefs.footer:
                self.say("Progress on", 1.2)
            elif key == "2" and self.prefs.spread and self.size[0] < 100:
                self.say("Two columns at 100 cells or wider")
            elif key == "m" and self.prefs.minutes and not self.prefs.footer:
                self.say(r.chapter_estimate() if self.prefs.chapter_time else r.estimate())
        elif key == "c":
            if color_depth() <= 16:
                self.say("Themes need 256 colors" if color_depth() else "Color is disabled")
            else:
                themes = list(THEMES)
                self.preference("theme", themes[(themes.index(self.prefs.theme) + 1) % len(themes)])
        elif key in {"+", "-"}:
            self.preference(
                "width", min(120, max(30, self.prefs.width + (2 if key == "+" else -2)))
            )
        elif key == ",":
            self.settings()
        elif key == "A" and not r.picture:
            if r.focus is not None:
                r.toggle_focus()
            r.automatic = not r.automatic
            r.next_step = time.monotonic() + 1.5
            self.say(f"Scrolling at {self.prefs.pace} wpm   A pauses" if r.automatic else "Paused")

    def picture_key(self, key):
        r = self.reader
        image = r.picture
        if key == "escape" and not image.adaptive and (image.zoom != 1 or image.fits_width):
            key = "0"
        if key == "enter" and (index := r.plate_index) is not None:
            r.hide_picture()
            r.move_to(r.plates[index].pos, jump=True)
        elif key in {"escape", "p"}:
            if image.key or not r.layout.scan(r.pos):
                r.hide_picture()
            elif key == "p":
                self.tools.recognize(read=True)
            else:
                self.reader_key("tab")
        elif key == "v" and not image.key and r.book.fixed_layout:
            if not r.begin_page_selection():
                self.say(
                    "No selectable text here   O to recognize text"
                    if r.layout.scan(r.pos)
                    else "Press p to select in text view"
                )
        elif key in {"+", "=", "-", "0", "w", "D"} or (
            key in {"W", "I"} and not image.key and r.book.fixed_layout
        ):
            if key == "D" and r.viewer.dark_paper:
                key = "I"
            anchor = r.paper_position() if key in {"w", "W"} and image.zoom > 1 else None
            image.adjust(key)
            if key not in {"I", "D"}:
                if r.match:
                    r.reveal(r.match[0])
                elif anchor and (anchor.block or anchor.offset):
                    r.reveal(anchor)
                if key in {"w", "0"}:
                    r.page_hints_until = None
            r.dirty = True
        elif key in {" ", "backspace", "c-d", "c-u", "pagedown", "pageup", "c-f", "c-b"}:
            direction = 1 if key in {" ", "c-d", "pagedown", "c-f"} else -1
            continuous = key in {" ", "backspace", "c-d", "c-u"}
            if continuous and image.pan_page(direction):
                r.panned()
            elif image.key and not continuous and r.plate_index is not None:
                self.adjacent_plate(direction)
            elif image.key:
                r.hide_picture()
            else:
                self.turn(direction, continuous=continuous)
        elif key in {"left", "right", "up", "down", "h", "j", "k", "l"}:
            vertical = key in {"up", "down", "j", "k"}
            direction = 1 if key in {"right", "down", "j", "l"} else -1
            zoomed = image.zoom > 1 or image.fits_width
            if vertical and zoomed and r.viewer.can_pan_y:
                before = image.y
                image.adjust(key)
                r.panned()
                if before == image.y and not image.key:
                    self.turn(direction, continuous=True)
            elif not vertical and zoomed and r.viewer.can_pan_x:
                image.adjust(key)
                r.panned()
            elif image.key and not vertical and r.plate_index is not None:
                self.adjacent_plate(direction)
            elif not image.key:
                self.turn(direction, continuous=vertical)
        else:
            return False
        return True

    def adjacent_plate(self, direction):
        r = self.reader
        index = r.plate_index + direction
        if 0 <= index < len(r.plates):
            r.show_plate(index)
        elif len(r.plates) > 1:
            self.say("Last illustration" if direction > 0 else "First illustration")

    def turn(self, direction, *, continuous=False):
        if not self.reader.turn(direction):
            if direction > 0:
                self.shelf.completed()
            else:
                self.say("Beginning of book")
        elif (
            continuous
            and direction < 0
            and (image := self.reader.picture)
            and (image.fits_width or image.adaptive or image.zoom > 1)
        ):
            image.y = 1.0
