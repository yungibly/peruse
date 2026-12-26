"""OCR stays opt-in and local to a single open book."""

import asyncio
import base64
import threading

import pymupdf
import pytest

from peruse.app import App
from peruse.find import find
from peruse.formats.doc_common import Pages, picture
from peruse.library import Library
from peruse.model import Book, Metadata, PageInfo, Position
from peruse.ocr import attach, parse, recognized

TSV = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    "1\t1\t0\t0\t0\t0\t0\t0\t1000\t500\t-1\t\n"
    "5\t1\t1\t1\t1\t1\t100\t100\t100\t20\t95\tQuiet\n"
    "5\t1\t1\t2\t1\t1\t100\t130\t120\t20\t96\tharbor\n"
    "5\t1\t2\t1\t1\t1\t500\t200\t100\t20\t97\tQuiet\n"
    "5\t1\t2\t1\t1\t2\t620\t200\t140\t20\t92\twaves.\n"
)


def test_scan_coordinates_survive_lazy_eviction_and_keep_native_neighbors():
    loaded = []

    def load(index):
        loaded.append(index)
        section = picture(index)
        section.paper = PageInfo(figures=((0, 0, 1, 1),))
        return section

    pages = Pages(80, load)
    native = [(0.1, 0.2, 0.3, 0.4)]
    book = Book(
        Metadata("Scans"),
        pages,
        page_boxes=lambda start, end: native,
        page_point=lambda index, x, y: Position(index, 1, 3),
    )
    scan = parse(TSV, 0)
    attach(book, 0, scan)
    assert scan.text == "Quiet harbor\n\nQuiet waves."
    assert book.sections[0].paper == pages[0].paper
    assert pages[0].blocks[0].kind == "image"
    assert loaded == [0]
    hits = find(book, "quiet", False, threading.Event())
    assert len(hits) == 2
    assert book.sections[-80] is book.sections[:1][0]
    assert loaded == list(range(80))
    hit = hits[1]
    assert hit.pos == Position(0, 1)
    assert book.page_boxes(hit.pos, hit.end) == [(0.5, 0.4, 0.6, 0.44)]
    assert book.page_point(0, 0.55, 0.42) == hit.pos
    assert not book.page_boxes(hit.pos, hit.pos)
    assert not book.page_boxes(hit.pos, Position(1))
    assert book.page_point(0, -1, 1) is None
    assert book.page_point(1, 0.5, 0.5) == Position(1, 1, 3)
    assert book.page_boxes(Position(1), Position(1, 1)) == native
    book.close()
    assert recognized(book, 0) is None


def test_text_only_tesseract_and_empty_results():
    assert parse("First\nline\n\nNext.\x1b", 0).text == "First line\n\nNext."
    assert not parse(TSV.split("5\t1", 1)[0], 0).blocks
    assert not parse("  \n", 0).blocks


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)


@pytest.fixture
def calls(monkeypatch):
    calls = []

    class Tesseract:
        returncode = 0

        async def communicate(self, data):
            assert data.startswith(b"\x89PNG")
            return TSV.encode(), None

    async def run(*args, **kwargs):
        calls.append(args)
        return Tesseract()

    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    monkeypatch.setattr("peruse.readtools.shutil.which", lambda cmd: cmd)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", run)
    return calls


@pytest.mark.asyncio
async def test_explicit_ocr_search_copy_reflow_and_privacy(tmp_path, calls):
    path = tmp_path / "harbor.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.new_page().insert_text((30, 100), "Original printed text")
        doc.save(path)
    original = path.read_bytes()
    with Library(tmp_path / "db") as db:
        app = App(db)
        try:
            app.start(path)
            await settle(app)
            app.draw(80, 24)
            r = app.reader
            assert r.layout.scan(r.pos) and r.picture
            assert not find(r.book, "harbor", False, threading.Event())
            assert not calls
            app.handle("O")
            await settle(app)
            assert calls == [("tesseract", "stdin", "stdout", "tsv")]
            assert "Quiet harbor" in app.draw(80, 24).text()
            app.handle("y")
            assert base64.b64decode(app.output.split(";")[-1][:-1]).decode() == app.panel.body
            app.output = ""
            app.handle("/")
            app.handle("paste", "harbor")
            await settle(app)
            app.draw(80, 24)
            assert len(app.panel.entries) == 1
            app.handle("enter")
            app.draw(80, 24)
            assert r.match and r.picture and r.page_marks()
            app.handle("v")
            assert r.quote()[1] == "harbor"
            app.handle("y")
            assert app.output == "\x1b]52;c;aGFyYm9y\x07"
            app.handle("O")
            assert "Quiet harbor" in app.panel.body and len(calls) == 1
            app.handle("enter")
            assert "Quiet harbor" in app.draw(80, 24).text() and not r.picture
            app.save()
            assert db.excerpt(r.item.id) is None
            app.handle(" ")
            app.draw(80, 24)
            assert r.picture.index == 1 and r.layout.scan(r.pos)
            assert len(calls) == 1
            app.handle("p")
            await settle(app)
            assert "Quiet harbor" in app.draw(80, 24).text()
            assert not r.picture and app.panel is None
            assert len(find(r.book, "harbor", False, threading.Event())) == 2
            r.move_to(Position(2))
            app.handle("O")
            await settle(app)
            assert "Quiet harbor" in app.panel.body
            assert r.book.sections[2].blocks[0].text == "Original printed text"
            assert recognized(r.book, 2) is None
            app.handle("escape")
            quote = "Quiet harbor\nQuiet waves."
            db.annotate(r.item.id, "highlight", Position(1), quote)
            app.open(path, Position(1), reload=True)
            await settle(app)
            r = app.reader
            assert r.layout.scan(Position())
            # The second OCR paragraph must not leak into the first block
            # of the next printed page when the overlay is absent.
            assert r.marks[0].text == quote and not r.marked
            assert len(calls) == 3
            app.handle("O")
            await settle(app)
            assert set(r.marked) == {(1, 0), (1, 1)}
        finally:
            await app.shutdown()
    assert path.read_bytes() == original


@pytest.mark.asyncio
async def test_dismissal_and_missing_tesseract_leave_scan_unmodified(tmp_path, calls, monkeypatch):
    path = tmp_path / "blank.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path)
    with Library(tmp_path / "db") as db:
        app = App(db)
        try:
            app.start(path)
            await settle(app)
            app.handle("O")
            app.handle("escape")
            await settle(app)
            assert not calls and app.panel is None
            monkeypatch.setattr("peruse.readtools.shutil.which", lambda cmd: None)
            app.handle("p")
            assert "Install Tesseract" in app.panel.body
            assert app.reader.layout.scan(Position()) and not calls
        finally:
            await app.shutdown()
