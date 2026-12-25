"""Read, navigate, annotate, close and reopen real files through the TUI controller."""

from __future__ import annotations

import asyncio

import pymupdf
import pytest
import pytest_asyncio
from PIL import Image

from peruse.app import App
from peruse.library import Library
from peruse.shelf import DEMO

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def app(tmp_path):
    with Library(tmp_path / "data") as db:
        app = App(db)
        app.db.set_setting("introduced", True)
        try:
            yield app
        finally:
            await app.shutdown()


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)
    app.draw(84, 24)


def keys(app, *presses):
    for key in presses:
        app.handle(key)
        frame = app.draw(84, 24)
    return frame.text()


async def test_page_reflow_and_marks(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    r = app.reader
    start = r.pos
    assert "The Night Ferry" in app.draw(84, 24).text()
    note = keys(app, "enter")
    assert "Our school" in note and "teaching my brother" in note
    keys(app, "escape", " ")
    next_page = r.pos
    assert next_page > start
    keys(app, "left")
    assert r.pos == start
    keys(app, " ", "b", "v", "down", " ", "down", "a", *"memorable", "enter")
    assert r.pos == next_page
    assert len(r.marks) == 2 and r.marks[1].note == "memorable"
    assert "memorable" in keys(app, "B")
    keys(app, "down", "e", "c-u", *"updated", "enter", "escape")
    assert "updated" in app.db.export()
    assert len(r.marks[1].text.splitlines()) == 2
    assert sum("mark" in p.style for row in app.draw(52, 21).lines for p in row) >= 2
    keys(app, "+", "2")
    assert r.pos == next_page
    keys(app, "t", "end", "enter")
    assert r.pos == r.toc[-1].pos
    keys(app, "u")
    assert r.pos == next_page
    keys(app, "U")
    assert r.pos == r.toc[-1].pos
    app.save()
    assert app.db.recent().pos == r.pos
    assert app.db.setting("spread")
    assert app.db.setting("width") == 70


async def test_typeahead_search_and_jump(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    keys(app, "/", *"keeper", "enter")
    await settle(app)
    r = app.reader
    assert r.match and len(r.results) >= 3
    first = r.match
    keys(app, "n")
    assert r.match != first
    keys(app, "N")
    assert r.match == first
    keys(app, "/", "c-r", "[")
    await settle(app)
    assert "Invalid" in app.draw(60, 22).text()
    keys(app, "escape", "/", *"her", "escape", "n")
    assert app.panel is None and r.match
    keys(app, "g", "5", "0", "%", "enter")
    assert abs(r.progress.fraction(r.pos) - 0.5) < 0.002
    keys(app, "g", "0", "enter")
    assert "valid" in app.notify


async def test_library_controls_completion_and_series(app, tmp_path):
    items = []
    for i in [1, 2]:
        path = tmp_path / f"book {i}.md"
        path.write_text(
            f"---\nseries: Moss\nnumber: {i}\n---\n\n# Volume {i}\n\nFin.", encoding="utf8"
        )
        items.append(app.db.add(path))
    app.start(items[0].path)
    await settle(app)
    assert "Next in series" in keys(app, " ")
    keys(app, "enter")
    await settle(app)
    assert app.reader.item.id == items[1].id
    assert app.db.get(items[0].id).status == "finished"
    keys(app, "tab", "*", "f", "down", "down", "down", "enter")
    assert app.panel.current().favorite
    assert len(app.panel.options()) == 1
    keys(app, "D")
    assert "Forget this book" in app.draw(84, 24).text()
    keys(app, "enter")
    assert app.db.get(items[1].id)
    keys(app, "D", "down", "enter")
    assert not app.db.get(items[1].id) and items[1].path.exists()
    assert app.reader is None


async def test_graphics_and_scanned_pages(app, tmp_path):
    path = tmp_path / "mix.pdf"
    with pymupdf.open() as doc:
        doc.new_page().draw_rect((60, 60, 220, 200), fill=(0, 0.1, 0.5))
        doc.new_page().insert_text((80, 80), "Reading in the clear")
        doc.new_page().draw_rect((80, 90, 120, 320), fill=(1, 0.5, 0))
        doc.save(path)
    app.start(path)
    await settle(app)
    r = app.reader
    assert r.picture and r.pos.section == 0
    assert "Reading in the clear" in keys(app, " ")
    assert not r.picture
    keys(app, " ")
    assert r.picture and r.pos.section == 2
    keys(app, "left", "p", "left", "right")
    assert r.picture and r.pos.section == 1
    keys(app, "p")
    assert not r.picture
    keys(app, "home", "/", *"clear", "enter")
    await settle(app)
    assert "Reading in the clear" in app.draw(84, 24).text() and r.match


async def test_image_preview_and_footnote_mouse(app, tmp_path):
    app.prefs.illustrations = "On"
    Image.new("RGB", (40, 60), "red").save(tmp_path / "test.png")
    path = tmp_path / "book.md"
    path.write_text("# A book\n\n![Plate one](test.png)\n\nWords here.", encoding="utf8")
    app.start(path)
    await settle(app)
    out = app.draw(84, 24)
    assert "Plate one" in out.text() and any(p.raw for row in out.lines for p in row)
    action = next(t for t in out.targets if t.action[0] == "link")
    app.click(out.clicked(action.y, action.x))
    assert app.reader.picture
    keys(app, "escape", "s")
    assert not app.draw(84, 24).text().split("\n")[-1].strip()
    assert "Reading preferences" in keys(app, ",")
    keys(app, "escape", "?", "c", "o", "n", "t", "e", "n", "t", "s", "enter")
    assert app.panel.tag == "toc"


async def test_open_failure_does_not_close_or_forget_current_book(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    original = app.reader
    keys(app, " ")
    app.open(tmp_path / "missing.epub")
    await settle(app)
    assert "Cannot open" in app.draw(56, 16).text()
    keys(app, "escape")
    assert app.reader is original and app.panel is None
    assert app.db.recent().pos == original.pos


async def test_word_and_search_selection(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    keys(app, "v", "right", "right", " ", "right")
    assert app.reader.quote()[1] == "Night Ferry"
    keys(app, "enter")
    mark = app.reader.marks[0]
    assert mark.pos.offset == 4 and mark.text == "Night Ferry"
    keys(app, "/", *"kettle", "enter")
    await settle(app)
    assert "kettle" in keys(app, "a")
    keys(app, *"house", "enter")
    assert any("kettle" in m.text and m.note == "house" for m in app.reader.marks)


async def test_custom_collection_and_stable_sort(app, tmp_path):
    for title in ["Ash", "Birch", "Cedar"]:
        path = tmp_path / (title + ".md")
        path.write_text("# " + title, encoding="utf8")
        app.db.add(path)
    app.start()
    app.draw(84, 24)
    assert app.panel.current().meta.title == "Cedar"
    keys(app, "s", "j", "enter")
    assert app.panel.current().meta.title == "Cedar"
    keys(app, "S", "enter", *"Field notes", "enter", "f", "end", "enter")
    assert len(app.panel.options()) == 1 and "Field notes" in app.panel.title
    assert "1 shelf" in keys(app, "I")
    keys(app, "escape", "escape")
    assert len(app.panel.options()) == 3


async def test_active_match_stays_visible_after_resize(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    keys(app, "/", *"stitches", "enter")
    await settle(app)
    screen = app.draw(20, 6)
    assert "stitches" in screen.text()
    app.key("a")
    assert "stitches" in app.panel.body


async def test_justification_never_changes_source_or_copy(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    app.prefs.justify = True
    keys(app, "v", "down")
    r = app.reader
    raw = r.rows[1].text
    assert r.quote()[1] == raw
    assert len(app.draw(84, 24).text().splitlines()[3].strip()) == 68


async def test_selection_survives_resize_in_source_coordinates(app, tmp_path):
    app.start(DEMO)
    await settle(app)
    keys(app, "v", "down", "right", "right", " ", "right")
    r = app.reader
    before = r.quote()
    assert before[1] == "nine minutes"
    for width, height in [(35, 16), (21, 8), (104, 36)]:
        app.draw(width, height)
        assert r.quote() == before
    keys(app, "enter")
    assert r.marks[0].text == "nine minutes"


async def test_picture_key_ignores_other_links(app, tmp_path):
    Image.new("RGB", (40, 60), "red").save(tmp_path / "pic.png")
    path = tmp_path / "mixed.md"
    path.write_text(
        "# Hello\n\n![Sunrise](pic.png)\n\n[Site](https://example.org)", encoding="utf8"
    )
    app.start(path)
    await settle(app)
    assert len(app.reader.links) == 2
    keys(app, "p")
    assert app.panel is None and app.reader.picture


async def test_first_run_from_empty_library(app, tmp_path):
    app.start()
    assert "Read The Night Ferry" in app.draw(78, 24).text()
    assert "add folder" in keys(app, "enter")
    keys(app, "escape", "down", "enter")
    await settle(app)
    assert app.reader.book.meta.title == "The Night Ferry"
    assert "Library" in keys(app, "tab")
