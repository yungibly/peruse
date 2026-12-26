"""Tools that temporarily take the place of the reading surface."""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import threading
import webbrowser
from collections.abc import Sequence
from copy import copy
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from .find import find
from .layout import clean
from .model import BookError, Position
from .panels import Choice, Excerpt, Field, Panel
from .pictures import Picture
from .reading import Link
from .screen import Screen


def location(r, pos):
    if r.book.page:
        return str(pos.section + 1)
    if (r.book.start and pos < r.book.start) or (r.book.backmatter and pos >= r.book.backmatter):
        return ""
    return f"{round(100 * r.progress.fraction(pos))}%"


class Results(Sequence[Choice]):
    def __init__(self, hits, reader, query):
        self.hits, self.reader = hits, reader
        self.query = query

    def __len__(self):
        return len(self.hits)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        hit = self.hits[index]
        r = self.reader
        right = r.chapter_title(r.chapter_at(hit.pos))
        if r.book.page:
            right = "p. " + location(r, hit.pos)
        elif r.book.start and hit.pos < r.book.start:
            right = "Front matter"
        elif right == r.book.meta.title:
            right = location(r, hit.pos)
        return Choice(hit.snippet, index, right=right, hit=hit.highlight)


class ReadTools:
    def __init__(self, app):
        self.app, self.db = app, app.db
        self.stop = threading.Event()
        self.pattern = False
        self.pending = False
        self.last_mark = None

    @property
    def r(self):
        return self.app.reader

    def info(self, item=None):
        item = item or self.r.item
        meta = item.meta
        here = self.r and self.r.item.id == item.id
        seconds = item.seconds + (self.r.elapsed if here else 0)
        elapsed = f"{int(seconds // 3600)}h {int(seconds // 60) % 60}m"
        total = len(self.db.annotations(item.id))
        data = [
            meta.author,
            f"{meta.series} {meta.number}".strip(),
            "   ·   ".join(filter(None, [meta.publisher, meta.date, meta.language])),
            meta.description[:4000],
            "   ·   ".join(self.db.shelves(item.id)),
            f"{elapsed} read   ·   {total} {'mark' if total == 1 else 'marks'}",
        ]
        if here:
            data.append(f"{self.r.chapter}   ·   {self.r.estimate()}")
        data.append(str(item.path))
        self.app.message(meta.title, "\n\n".join(filter(None, data)))

    def chapters(self):
        r = self.r
        return [
            e
            for e in r.toc
            if (not r.book.start or e.pos >= r.book.start)
            and (not r.book.backmatter or e.pos < r.book.backmatter)
            and (not r.book.illustrations or e.pos < r.book.illustrations)
        ] or r.toc

    def contents(self):
        r = self.r

        def select(pos):
            if pos is not None:
                r.move_to(pos, True)
                self.app.panel = None

        chapters = (
            {entry.pos: i for i, entry in enumerate(self.chapters(), 1)} if not r.book.page else {}
        )
        options = [
            Choice(
                r.chapter_title(index),
                e.pos,
                right=location(r, e.pos),
                level=e.depth,
                keywords=e.title,
                chapter=chapters.get(e.pos),
            )
            for index, e in enumerate(r.toc)
        ]

        def preview(pos):
            blocks = r.book.sections[pos.section].blocks
            paragraphs = []
            for b in blocks[pos.block : pos.block + 10]:
                if (
                    b.text.strip()
                    and not b.kind.startswith("h")
                    and b.kind not in {"image", "rule", "caption"}
                ):
                    paragraphs.append(b.text[:900].strip())
                if sum(map(len, paragraphs)) > 500:
                    break
            return Excerpt("", "  ".join(paragraphs))

        self.app.present(
            Panel(
                "Contents",
                "toc",
                select,
                options,
                index=r.chapter_at(r.pos),
                preview=None if r.book.page else preview,
            )
        )

    def chapter(self, direction):
        r = self.r
        idx = r.chapter_at(r.pos) + direction
        if direction > 0 and r.pos < r.entries[0]:
            idx = 0
        if idx < 0:
            r.move_to(Position(), True)
        elif idx >= len(r.toc):
            self.app.say("Last chapter")
        else:
            r.move_to(r.toc[idx].pos, True)

    def go(self):
        r = self.r
        noun = "Page" if r.book.page else "Chapter"
        chapters = self.chapters()
        count = len(r.book.sections) if r.book.page else len(chapters)

        def seek(value):
            value = value.strip()
            try:
                if value.endswith("%"):
                    ratio = float(value[:-1]) / 100
                    if not 0 <= ratio <= 1:
                        raise ValueError
                    if ratio == 1:
                        r.end()
                        return
                    pos = r.progress.position(ratio)
                else:
                    n = int(value)
                    if n < 1 or n > count:
                        raise ValueError
                    pos = Position(n - 1) if r.book.page else chapters[n - 1].pos
                r.move_to(pos, True)
            except ValueError:
                prompt()
                self.app.say(f"Enter a valid {noun.lower()} (1–{count}) or 0–100%")

        def prompt():
            self.app.prompt("Go to", seek, placeholder=f"{noun} 1–{count} or 25%", verb="go")
            self.app.panel.progress = r.progress.fraction(r.pos)

        prompt()

    def search(self, initial=""):
        def preview(i):
            r = self.r
            hit = p.entries.hits[i]
            pos = hit.pos
            excerpt, start = hit.context(r.book, 220, 450)
            end = pos.offset + hit.length
            return Excerpt("", excerpt[:1100], (pos.offset - start, end - start))

        p = Panel(
            "Find in book",
            "search",
            self.found,
            filtered=False,
            field=Field(initial),
            message="Type to search across all chapters.",
            placeholder="Search",
            preview=preview,
            footer=[("Enter", "go"), ("Tab", "page"), ("Ctrl+R", "regex"), ("Esc", "back")],
        )
        self.app.present(p)
        self.search_changed()

    def search_changed(self):
        p, r = self.app.panel, self.r
        self.stop.set()
        self.stop = stop = threading.Event()
        query = p.field.value.strip()
        p.first = None
        p.entries, p.index, p.selected = [], 0, 0
        p.title = "Find by expression" if self.pattern else "Find in book"
        p.footer[2] = ("Ctrl+R", "plain text" if self.pattern else "regex")
        p.placeholder = "Regular expression" if self.pattern else "Search"
        p.message = "Searching…" if query else "Type to search across all chapters."
        self.pending = bool(query)
        if not query:
            if r.results:
                p.placeholder = f"New search or revisit “{r.query}”"
                p.entries = Results(r.results, r, r.query)
                p.index = max(0, r.result)
            return

        async def run():
            await asyncio.sleep(0.09)
            if stop.is_set() or self.app.panel is not p:
                return
            loop = asyncio.get_running_loop()

            def update(count, hits):
                if not stop.is_set() and self.app.panel is p:
                    p.message = (
                        f"Searching…   {count} / {len(r.book.sections)}   ·   {hits} matches"
                    )
                    self.app.changed.set()

            try:
                results = await asyncio.to_thread(
                    find,
                    r.book,
                    query,
                    self.pattern,
                    stop,
                    lambda count, hits: loop.call_soon_threadsafe(update, count, hits),
                )
            except BookError as e:
                if not stop.is_set():
                    p.message, self.pending = str(e), False
                return
            if stop.is_set() or self.app.panel is not p:
                return
            self.pending = False
            p.entries = Results(results, r, query)
            p.message = "No matches"
            p.index = results.nearest(r.paper_position())
            if p.selected:
                self.found(p.current())

        self.app.run_task(run())

    def draw_search(self, out):
        panel, reader = self.app.panel, self.r
        native = reader.native_text
        # Preview without changing the cached page position, selection or
        # history. A real shorter viewport keeps the search field off the image.
        reader = copy(reader)
        reader.visited, reader._stops = [], {}
        reader.focus = reader.page_selection = None
        reader.select = None
        if native:
            reader.page_view = copy(reader.page_view)
            reader.picture = copy(reader.picture)
            reader.prefs = replace(reader.prefs, footer=False)
        if panel.entries:
            hit = panel.entries.hits[panel.index]
            reader.result, reader.results = panel.index, panel.entries.hits
            self.place_hit(reader, hit, remember=False)
        elif reader.match and panel.field.value.strip():
            reader.match = None
        if panel.entries or native:
            page = Screen(out.w, out.h if native else out.h - 2, out.theme, out.plain)
            reader.draw(page, reserve_message=native)
            out.lines[: page.h] = page.lines
            out.graphics = page.graphics
        else:
            reader.draw(out)
        panel.find_bar(out, self.app.prefs.width, native=native)

    def found(self, i):
        if self.pending and self.app.panel and self.app.panel.tag == "search":
            self.app.panel.selected = 1
            return
        if i is None:
            return
        r = self.r
        if self.app.panel and self.app.panel.tag == "search":
            shown = self.app.panel.entries
            r.results, r.query = shown.hits, shown.query
            self.stop.set()
        r.result = i % len(r.results)
        hit = r.results[r.result]
        self.place_hit(r, hit, remember=bool(self.app.panel) or not r.match)
        self.app.panel = None
        self.app.say(f"{r.result + 1} of {len(r.results)}   n next   N previous   u back")

    @staticmethod
    def place_hit(r, hit, remember):
        if r.native_text and r.book.page_boxes(hit.pos, hit.end):
            r.move_to(hit.pos, remember)
            r.page_view.mode = "page"
            r.match = hit.pos, hit.length
            r.match_end = hit.end
            r.reveal(hit.pos)
            return
        start = r.layout.move(hit.pos, -min(3, r.height // 4))
        # Context may be a previous scanned page or an illustration that
        # takes the entire remaining column. Keep the match visible.
        if r.book.page and start.section != hit.pos.section:
            start = Position(hit.pos.section)
        preview = r.layout.page(start, r.height, getattr(r, "thumbnail_height", 0))
        if preview.after is not None and preview.after <= hit.pos:
            start = hit.pos
        r.move_to(start, remember, text=True)
        r.match = hit.pos, hit.length
        r.match_end = hit.end

    def next_hit(self, direction):
        if self.r.results:
            self.found(self.r.result + direction)
        else:
            self.search()

    def follow(self, link: Link):
        r = self.r
        if self.app.panel and self.app.panel.tag == "links":
            self.app.dismiss()
        if not link:
            return
        if link.image:
            r.picture = Picture(r.pos.section, link.href)
            r.automatic = False
        elif note := r.book.notes.get(link.href):
            reference = None
            if pos := link.source:
                text = r.layout.block(pos).text
                left = max(0, pos.offset - 1200)
                start = pos.offset - left
                reference = Excerpt(
                    r.toc[r.chapter_at(pos)].title,
                    text[left : pos.offset + 450],
                    (start, start + len(link.label)),
                )
            self.app.present(
                Panel(
                    "Footnote",
                    "footnote",
                    body=note,
                    placeholder=link.href,
                    reference=reference,
                    footer=[("Esc", "back"), ("↑ ↓", "scroll")],
                )
            )
        elif link.href in r.book.targets:
            r.move_to(r.book.targets[link.href], True, text=not r.picture)
        elif urlsplit(link.href).scheme.lower() in {"http", "https"}:

            def launch():
                async def go():
                    ok = await asyncio.to_thread(webbrowser.open, link.href)
                    if not ok:
                        self.app.say("No web browser available")

                self.app.run_task(go())

            self.app.confirm("Open in your browser?\n\n" + link.href, launch, "Open link")
        else:
            self.app.message("Link", link.href)

    def links(self, images=False):
        links = [link for link in self.r.links if not images or link.image]
        if len(links) == 1:
            self.follow(links[0])
        elif links:
            self.app.present(
                Panel(
                    "Illustrations" if images else "Links on this page",
                    "links",
                    self.follow,
                    [
                        Choice(
                            link.label,
                            link,
                            right="Image"
                            if link.image
                            else "Footnote"
                            if link.href in self.r.book.notes
                            else "Link",
                        )
                        for link in links
                    ],
                )
            )
        else:
            self.app.say(
                "No illustrations on this page"
                if images
                else "No links or illustrations on this page"
            )

    def picture(self):
        if self.r.picture:
            self.r.hide_picture()
        elif self.r.book.page:
            self.r.show_page(manual=True)
        elif not any(link.image for link in self.r.links) and self.r.plates:
            self.app.reader_key("P")
        else:
            self.links(images=True)

    def _reload_marks(self):
        if self.r:
            self.r.set_marks(self.db.annotations(self.r.item.id))

    def annotate(self, kind):
        r = self.r
        pos, text = r.quote()
        if (index := r.plate_index) is not None:
            plate = r.plates[index]
            pos, text = plate.pos, plate.caption
        elif (
            r.picture
            and not r.picture.key
            and not r.page_selection
            and (kind == "bookmark" or not r.match)
        ):
            pos = Position(r.picture.index)
            text = f"Page {r.picture.index + 1}"
            if r.chapter != text:
                text = f"{r.chapter} · {text}"
        elif r.match and r.select is None and not r.page_selection:
            hit = r.results[r.result]
            pos = hit.pos
            text, _ = hit.context(r.book)
        elif kind == "bookmark":
            pos = r.focus or r.pos
        if kind == "bookmark":
            existing = next((a for a in r.marks if a.kind == kind and a.pos == pos), None)
            if existing:
                self.db.delete_annotation(existing.id)
                self._reload_marks()
                self.app.say("Bookmark removed")
                return

        def save(note=""):
            if kind == "note" and not note.strip():
                return
            mark = self.db.annotate(
                r.item.id, kind, pos, text, note, r.toc[r.chapter_at(pos)].title
            )
            self.last_mark = mark.id
            self._reload_marks()
            r.anchor = r.select = None
            r.page_selection = None
            self.app.say(f"{kind.capitalize()} saved   B to view")

        if kind == "note":
            self.app.prompt("Add note", save, placeholder="Write a note", body=text)
        else:
            save()

    def marks(self, all_books=False, index=None, replace=False):
        book_id = None if all_books else self.r.item.id
        marks = self.db.annotations(book_id)
        books = {item.id: item for item in self.db.items()} if all_books else {book_id: self.r.item}

        def choose(a):
            if not a:
                return
            if self.r and self.r.item.id == a.book_id:
                self.r.move_to(a.pos, True)
                if (
                    self.r.native_text
                    and a.kind != "bookmark"
                    and not self.r.reveal(self.r.pos)
                    and self.r.layout.scan(self.r.pos)
                ):
                    self.app.say("Scanned page   O to recognize text again")
                self.app.panel = None
            else:
                if item := books.get(a.book_id):
                    self.app.shelf.open(item, a.pos)
                else:
                    self.app.say("Book removed from the library")

        entries = [
            Choice(
                a.note or a.text or a.chapter,
                a,
                books[a.book_id].meta.title if all_books else "",
                a.kind.capitalize(),
                f"{a.chapter} {a.text}",
            )
            for a in marks
            if a.book_id in books
        ]

        if index is None:
            index = next((i for i, e in enumerate(entries) if e.value.id == self.last_mark), 0)
            self.last_mark = None

        def preview(a):
            if self.r and a.book_id == self.r.item.id and not self.r.book.page:
                pos = self.r.layout.clamp(a.pos)
                block = self.r.layout.block(pos)
                if a.text and block.text[a.pos.offset :].startswith(a.text):
                    left = max(0, a.pos.offset - 180)
                    begin = a.pos.offset - left
                    text = block.text[left : left + 900]
                    # A bookmark can already quote a complete paragraph in
                    # the list. Include its surroundings in the preview.
                    if not a.note and text == a.text:
                        blocks = self.r.book.sections[pos.section].blocks
                        if pos.block and not left:
                            lead = blocks[pos.block - 1].text[-180:].strip() + "\n"
                            begin += len(lead)
                            text = lead + text
                        if pos.block + 1 < len(blocks) and blocks[pos.block + 1].kind == "p":
                            text += "\n" + blocks[pos.block + 1].text[:240]
                    return Excerpt(a.chapter, text, (begin, begin + len(a.text)))
            return Excerpt(a.chapter, a.text[:1200])

        panel = Panel(
            "All marks" if all_books else "Bookmarks & notes",
            "marks",
            choose,
            entries,
            index=index,
            preview=preview,
            message="No marks yet. Press b to bookmark or v to select a passage.",
            footer=[
                ("Enter", "go"),
                ("i", "view"),
                ("e", "edit"),
                ("D", "delete"),
                ("x", "export"),
                ("/", "find"),
                ("Esc", "back"),
            ],
        )

        def update():
            self._reload_marks()
            self.marks(all_books, panel.index, True)

        def edit():
            if a := panel.current():

                def save(note):
                    self.db.edit_annotation(a.id, note)
                    update()

                self.app.prompt("Edit note", save, a.note, body=a.text)

        def remove():
            if a := panel.current():

                def delete():
                    self.db.delete_annotation(a.id)
                    update()

                self.app.confirm("Delete this mark and its note?", delete, "Delete mark")

        def show():
            if a := panel.current():
                self.app.message(a.chapter, "\n\n".join(filter(None, [a.text, a.note])))

        def export():
            def write(value):
                path = Path(value).expanduser()
                with path.open("x", encoding="utf-8") as f:
                    f.write(self.db.export(book_id))
                self.app.say("Saved " + str(path))

            self.app.prompt("Export Markdown to a new file", write, "reading-notes.md")

        panel.actions = {"e": edit, "D": remove, "x": export, "i": show}
        self.app.present(panel, replace=replace)

    def lookup(self, initial=""):
        def query(text):
            if not text.strip():
                return
            if not shutil.which("sdcv"):
                self.app.message(
                    "Dictionary", "Install sdcv and a StarDict dictionary for offline lookup."
                )
                return

            self.background(text, ["sdcv", "-n", "--", text])

        if initial.strip() and len(initial.split()) == 1:
            query(initial)
        else:
            self.app.prompt(
                "Dictionary", query, initial, placeholder="Look up a word", verb="look up"
            )

    def background(self, title, command, raster=None, finish=None):
        self.app.message(title, "Working…")
        p = self.app.panel

        async def run():
            try:
                data = await asyncio.to_thread(raster) if raster else None
                if self.app.panel is not p or not self.app.running:
                    return
                # Single-page OCR suffers from thread contention on many-core
                # hosts. Leave an explicit user setting alone.
                env = os.environ.copy()
                if raster:
                    env.setdefault("OMP_THREAD_LIMIT", "1")
                proc = await asyncio.create_subprocess_exec(
                    *command,
                    env=env,
                    stdin=asyncio.subprocess.PIPE if raster else asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                task = asyncio.create_task(proc.communicate(data))
                try:
                    async with asyncio.timeout(45 if raster else 10):
                        while not task.done():
                            if self.app.panel is not p or not self.app.running:
                                return
                            await asyncio.wait([task], timeout=0.15)
                    output = task.result()[0].decode("utf8", "replace")
                finally:
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    await asyncio.gather(task, return_exceptions=True)
                if self.app.panel is not p or not self.app.running:
                    return
                if raster and proc.returncode:
                    raise BookError("Tesseract could not read this page. Check its language data.")
                if finish:
                    finish(p, output)
                elif raster:
                    p.body = (
                        "\n\n".join(clean(b) for b in output.split("\n\n")).strip()
                        or "No text found."
                    )
                else:
                    p.body = output.strip() or "No definition found."
            except TimeoutError:
                p.body = (
                    "Recognition took too long. Try another page."
                    if raster
                    else "Dictionary lookup took too long."
                )
            except (OSError, BookError) as exc:
                p.body = str(exc)

        self.app.run_task(run())

    def recognize(self, *, read=False):
        import base64

        from .layout import Layout
        from .ocr import attach, parse, recognized

        r = self.r
        picture = r.picture or Picture(r.pos.section)
        if not picture.key and not r.book.page:
            self.app.say("Open a picture or a scanned page first")
            return

        index = picture.index
        cached = recognized(r.book, index) if not picture.key else None
        scanned = not picture.key and r.layout.scan(Position(index))

        def read_text():
            self.app.dismiss()
            r.hide_picture()
            r.move_to(Position(index), text=True)
            self.app.suggest([("p", "page"), ("/", "find"), ("v", "select")])

        def search():
            self.app.dismiss()
            self.search()

        def show(panel, scan):
            if not scan.blocks:
                panel.body = "No text found."
                return
            # Keep a publisher's existing layer and inline images intact.
            if scanned:
                attach(r.book, index, scan)
                old = r.layout
                r.layout = Layout(r.book, old.width, old.compact, verse_margin=old.verse_margin)
                r._clear_pages()
                r.set_marks(r.marks)
                r.results, r.query, r.result = [], "", -1
                r.match = r.match_end = None
            if read and (cached or scanned):
                read_text()
                return
            panel.body = scan.text

            def copy_page():
                encoded = base64.b64encode(panel.body.encode()).decode()
                self.app.output += "\033]52;c;" + encoded + "\a"
                self.app.say("Sent page text to terminal clipboard")

            panel.actions = {"y": copy_page}
            panel.footer = [("y", "copy"), ("Esc", "back")]
            if cached or scanned:
                panel.actions.update({"enter": read_text, "p": read_text, "/": search})
                panel.footer[:0] = [("Enter", "read"), ("/", "find")]

        if cached:
            self.app.message("Recognized text", cached.text)
            show(self.app.panel, cached)
            return
        if not shutil.which("tesseract"):
            self.app.message("Scan to text", "Install Tesseract OCR to recognize scanned pages.")
            return

        def raster():
            image = r.book.image(picture.key) if picture.key else r.book.page(index, 1800)
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()

        self.background(
            "Recognized text",
            ["tesseract", "stdin", "stdout", "tsv"],
            raster,
            lambda panel, output: show(panel, parse(output, index)),
        )
