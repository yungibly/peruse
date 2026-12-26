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
    assert "Our school" in note and "teaching my brother" in " ".join(note.split())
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
    assert app.db.setting("width") == 76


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


@pytest.mark.parametrize("protocol", ["ansi", "kitty", "iterm"])
async def test_graphics_and_scanned_pages(app, tmp_path, monkeypatch, protocol):
    monkeypatch.setenv("PERUSE_GRAPHICS", protocol)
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
    text = keys(app, " ")
    if protocol != "ansi":
        assert r.picture and r.pos.section == 1
        text = keys(app, "p")
    assert "Reading in the clear" in text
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


@pytest.mark.parametrize("protocol", ["ansi", "kitty", "iterm"])
async def test_image_preview_and_footnote_mouse(app, tmp_path, monkeypatch, protocol):
    monkeypatch.setenv("PERUSE_GRAPHICS", protocol)
    app.prefs.illustrations = "On"
    Image.new("RGB", (40, 60), "red").save(tmp_path / "test.png")
    path = tmp_path / "book.md"
    path.write_text("# A book\n\n![Plate one](test.png)\n\nWords here.", encoding="utf8")
    app.start(path)
    await settle(app)
    out = app.draw(84, 24)
    assert "Plate one" in out.text()
    if protocol == "ansi":
        assert any(p.raw for row in out.lines for p in row)
    else:
        assert [g.method for g in out.graphics.values()] == [protocol]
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
    assert len(app.draw(84, 24).text().splitlines()[3].strip()) == 74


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


async def test_search_is_reversible_and_all_matches_share_one_return(app):
    app.start(DEMO)
    await settle(app)
    r = app.reader
    before = app.draw(84, 24).text()
    origin = r.pos
    assert "At nine minutes" in keys(app, "/")
    keys(app, *"keeper")
    await settle(app)
    first = app.draw(84, 24)
    assert "1 / 3" in first.text() and "Tab list" in first.text()
    assert any("hit" in piece.style for line in first.lines for piece in line)
    assert "kettle" in keys(app, "down")
    assert "Tab page" in keys(app, "tab")
    assert "kettle" in keys(app, "tab")
    assert r.pos == origin and not r.back and not r.match
    assert keys(app, "escape") == before
    keys(app, "/", *"keeper", "enter")
    await settle(app)
    keys(app, "n", "n")
    last = r.pos
    assert last != origin and len(r.back) == 1
    assert keys(app, "u") == before
    assert "kettle" in keys(app, "/", "up")
    assert keys(app, "escape") == before
    keys(app, "U")
    assert r.pos == last


async def test_search_preview_keeps_hit_above_images_and_bar(app, tmp_path):
    app.prefs.illustrations = "On"
    Image.new("RGB", (30, 40), "navy").save(tmp_path / "night.png")
    path = tmp_path / "pages.md"
    path.write_text(
        "# Night\n\n![A](night.png)\n\nA shadow at the door.\n\n![B](night.png)\n\nWho is the visitor?\n\n![Visitor at night](night.png)",
        encoding="utf8",
    )
    app.start(path)
    await settle(app)
    keys(app, "/", *"visitor")
    await settle(app)
    for step in ("down", "up"):
        app.handle(step)
        for size in [(80, 24), (32, 12), (110, 28), (20, 6)]:
            out = app.draw(*size)
            assert any("hit" in p.style for line in out.lines for p in line), out.text()
    keys(app, "enter", "/", *"nonexistent")
    await settle(app)
    out = app.draw(80, 24)
    assert "No matches" in out.text()
    assert not any("hit" in p.style for line in out.lines for p in line)
    keys(app, "escape")
    assert app.reader.match


@pytest.mark.parametrize("protocol", ["ansi", "kitty", "iterm"])
async def test_search_returns_to_original_pdf_zoom(app, tmp_path, monkeypatch, protocol):
    monkeypatch.setenv("PERUSE_GRAPHICS", protocol)
    path = tmp_path / "paper.pdf"
    with pymupdf.open() as doc:
        for line in ("First stop", "Last station"):
            doc.new_page().insert_text((70, 75), line)
        doc.save(path)
    app.start(path)
    await settle(app)
    if protocol == "ansi":
        keys(app, "p")
    keys(app, "w", "/", *"Last")
    await settle(app)
    preview = app.draw(80, 24)
    if protocol != "ansi":
        assert preview.graphics and "Tab list" in preview.text()
    else:
        assert "Tab page" not in preview.text()
    keys(app, "enter")
    assert (app.reader.picture is None) == (protocol == "ansi")
    assert app.reader.pos.section == 1 and app.reader.match
    keys(app, "u")
    assert app.reader.picture.fits_width and app.reader.pos.section == 0
    keys(app, "U")
    assert (app.reader.picture is None) == (protocol == "ansi")
    assert app.reader.pos.section == 1 and app.reader.match


async def test_go_bar_is_clickable_and_undoable(app):
    app.start(DEMO)
    await settle(app)
    r = app.reader
    before = r.pos
    keys(app, "g")
    page = app.draw(84, 24)
    scale = [t for t in page.targets if t.action[0] == "seek"]
    assert scale[0].action[1] == 0 and scale[-1].action[1] == 1
    middle = scale[len(scale) // 2]
    app.click(page.clicked(middle.y, middle.x))
    assert app.panel is None and abs(r.progress.fraction(r.pos) - 0.5) < 0.02
    keys(app, "u")
    assert r.pos == before and not any(t.action[0] == "seek" for t in app.draw(84, 24).targets)


async def test_focus_bookmarks_and_saved_place_follow_the_passage(app):
    app.start(DEMO)
    await settle(app)
    r = app.reader
    keys(app, "V", "j", "j", "b")
    first = r.focus
    keys(app, "j", "b")
    assert first != r.focus
    assert {a.pos for a in app.db.annotations(r.item.id)} == {first, r.focus}
    app.save()
    assert app.db.get(r.item.id).pos == r.focus
    assert app.db.excerpt(r.item.id)


async def test_wide_spread_reports_current_width(app):
    app.start(DEMO)
    await settle(app)
    app.draw(116, 32)
    app.handle("2")
    assert "100 cells or wider" not in app.draw(116, 32).text()
    assert app.reader.columns == 2


async def test_closing_tool_panel_stops_helper_without_waiting_for_timeout(app, tmp_path):
    import sys

    app.start(DEMO)
    await settle(app)
    started = tmp_path / "started"
    command = [
        sys.executable,
        "-c",
        "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)",
        str(started),
    ]
    app.tools.background("Dictionary", command)
    async with asyncio.timeout(6):
        while not started.exists():
            await asyncio.sleep(0.02)
    keys(app, "escape")
    await asyncio.wait_for(settle(app), 3)
    assert app.panel is None and not app.jobs
