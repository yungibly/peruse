"""Regressions targeted by the tuipeek walkthrough, checked in source coordinates."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest
import pytest_asyncio
from prompt_toolkit.key_binding import KeyPress
from prompt_toolkit.keys import Keys

from peruse.app import App
from peruse.find import find
from peruse.layout import cells
from peruse.library import Library
from peruse.model import Block, Book, Metadata, Position, Section
from peruse.panels import Choice, Field, Panel, reading_panel
from peruse.screen import Screen
from peruse.shelf import DEMO
from peruse.terminal import Terminal


def press(app, *keys, size=(84, 24)):
    for key in keys:
        app.handle(key)
        out = app.draw(*size)
    return out


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)
    return app.draw(84, 24)


@pytest_asyncio.fixture
async def app(tmp_path):
    with Library(tmp_path / "home") as db:
        db.set_setting("introduced", True)
        reader = App(db)
        reader.start(DEMO)
        await settle(reader)
        try:
            yield reader
        finally:
            await reader.shutdown()


@pytest.mark.asyncio
async def test_preferences_are_live_and_preserve_source(app):
    r = app.reader
    initial = r.pos
    view = press(app, "?", *"settings", "enter", "down", "left")
    assert r.layout.width == 72 and r.pos == initial
    assert "At nine minutes" in view.text()
    assert view.text().count("change") == 1
    assert "0%" in view.text()
    press(app, *["down"] * 6, "right", "right")
    assert app.prefs.minutes and app.prefs.chapter_time
    assert "in chapter" in app.draw(84, 24).text()
    press(app, "escape")
    assert not app.panel and r.pos == initial
    settings = press(app, ",")
    target = next(t for t in settings.targets if t.y == 3)
    app.click(target.action)
    assert not app.panel


@pytest.mark.asyncio
async def test_footnote_leaves_reference_visible_without_affecting_page(app):
    before = app.draw(84, 24).text()
    note = press(app, "enter")
    assert "teaching my brother.[1]" in " ".join(note.text().split())
    assert note.text().count("Footnote") == 1 and "Our school" in note.text()
    assert press(app, "escape").text() == before
    href = app.reader.links[0].href
    app.reader.book.notes[href] = "\n".join(f"Footnote line {i}" for i in range(50))
    note = press(app, "enter", "end")
    assert "teaching my brother.[1]" in " ".join(note.text().split())
    assert "Footnote line 49" in note.text()
    assert len(note.lines) == 24
    assert press(app, "escape").text() == before


@pytest.mark.parametrize("height", [12, 24, 48])
def test_footnote_over_unbroken_paragraph(height):
    page = Screen(84, height)
    for y in range(height):
        page.put(y, 10, f"Paragraph line {y}.")
    page.put(height - 2, 30, "[1]", action=("link", SimpleNamespace(href="#n")))
    panel = Panel("Footnote", "footnote", body="One line.", placeholder="#n")
    reading_panel(page, panel, 68)
    assert len(page.lines) == height
    assert "[1]" in page.text() and "One line." in page.text()


def test_search_matches_typography_and_preserves_offsets():
    paragraph = "余白   Café!  Cafe\u0301\u00a0book\xadcase\n  L’été!  Straße."
    book = Book(Metadata("Test"), [Section("s", [Block(paragraph)])])
    for query, source in [
        ("cafe bookcase l'ete", "Cafe\u0301\u00a0book\xadcase\n  L’été"),
        ("l'été!", "L’été!"),
        ("STRASSE", "Straße"),
    ]:
        hit = find(book, query, False, threading.Event())[0]
        assert paragraph[hit.pos.offset : hit.pos.offset + hit.length] == source
        assert hit.snippet[slice(*hit.highlight)] == source
    assert not find(book, "cafe!", True, threading.Event())


@pytest.mark.asyncio
async def test_cancelling_new_query_restores_committed_results(app):
    press(app, "/", *"keeper", "enter")
    await settle(app)
    previous = app.reader.results
    assert len(previous) == 3
    press(app, "/", *"pears")
    await settle(app)
    assert len(app.panel.entries) == 2
    assert app.reader.results is previous
    press(app, "escape", "n")
    assert app.reader.match[0] == previous[1].pos
    restored = press(app, "/")
    assert "revisit" in restored.text()
    assert any("hit" in p.style and "keeper" in p.text for row in restored.lines for p in row)
    press(app, "down", "enter")
    assert app.reader.match[0] == previous[2].pos
    press(app, "/", "c-r", "[")
    await settle(app)
    assert "Invalid" in app.panel.message
    press(app, "escape", "n")
    assert app.reader.match[0] == previous[0].pos


@pytest.mark.asyncio
async def test_selection_by_mouse_and_menu_uses_words_after_justification(app):
    app.prefs.justify = True
    out = app.draw(84, 24)
    terminal = SimpleNamespace(app=app, screen=out, mouse=True, drag=None)
    terminal.pointer = lambda button, y, x: Terminal.pointer(terminal, button, y, x)

    def mouse(button, phrase, suffix="M"):
        row, piece = next(
            (y, p) for y, line in enumerate(out.lines) for p in line if phrase in p.text
        )
        x = piece.x + cells(piece.text[: piece.text.index(phrase)])
        Terminal.dispatch(
            terminal, KeyPress(Keys.Vt100MouseEvent, f"\033[<{button};{x + 1};{row + 1}{suffix}")
        )

    mouse(0, "nine")
    mouse(32, "eleven")
    mouse(0, "eleven", "m")
    assert terminal.drag is None
    assert app.reader.quote()[1] == "nine minutes past eleven"
    mouse(2, "nine")
    assert app.panel.tag == "selection"
    press(app, "a")
    app.handle("paste", "A very long note " * 15)
    for width, height in [(84, 24), (20, 6), (40, 12), (120, 42)]:
        view = app.draw(width, height)
        assert view.cursor and 0 <= view.cursor[0] < height and 0 <= view.cursor[1] < width
    press(app, "enter")
    assert app.reader.marks[0].text == "nine minutes past eleven"
    assert app.reader.marks[0].pos.offset == 3


def test_click_in_a_scrolled_field_respects_graphemes():
    field = Field("abcdefghij🌊界e\u0301")
    out = Screen(20, 6)
    field.draw(out, 1, 2, 6)
    assert out.cursor == (1, 7)
    assert out.clicked(1, 2) == out.clicked(1, 3) == ("cursor", 10)
    assert out.clicked(1, 4) == out.clicked(1, 5) == ("cursor", 11)
    field.cursor = out.clicked(1, 6)[1]
    field.type("delete")
    assert field.value.endswith("界")


def test_long_menus_restore_viewport_after_resize():
    menu = Panel("Menu", "group", entries=[Choice(f"Chapter {i}", i) for i in range(100)])
    menu.index = 45

    def render(w, h):
        out = Screen(w, h)
        menu.draw(out)
        return out.text()

    before = render(80, 24)
    assert "Chapter 45" in render(20, 6)
    assert before == render(80, 24)


@pytest.mark.asyncio
async def test_small_window_search_and_title_jump(app):
    press(app, "g", "0", "enter")
    assert app.panel.tag == "prompt" and "valid" in app.notify
    press(app, "2", "enter")
    assert app.reader.pos == app.reader.toc[1].pos
    press(app, "/", "k", "e", "e", "p", "e", "r")
    await settle(app)
    out = app.draw(20, 6)
    assert any("hit" in p.style and p.text == "keeper" for line in out.lines for p in line)
    press(app, "escape", "u")
    assert app.reader.pos == Position()


def test_search_equivalent_kana_keeps_original_characters():
    pieces = ["がぎぐげご", "か\u3099き\u3099く\u3099け\u3099こ\u3099"]
    source = "雨が " + "・".join(pieces) + "。"
    book = Book(Metadata("Source"), [Section("s", [Block(source)])])
    for query in pieces:
        results = find(book, query, False, threading.Event())
        assert len(results) == 2
        for hit, original in zip(results, pieces):
            assert hit.context(book)[0] == original
            assert source[hit.pos.offset : hit.end.offset] == original
    assert not find(book, "かきくけこ", False, threading.Event())


@pytest.mark.asyncio
async def test_find_a_selection_across_paragraphs_then_annotate(app):
    press(app, "home", "v", "down", " ", "down", "down")
    pos, text = app.reader.quote()
    assert "\n" in text
    press(app, "/")
    view = await settle(app)
    assert len(app.panel.entries) == 1
    assert "pears" in view.text() and "crossing" in view.text()
    page = press(app, "enter")
    highlighted = "".join(p.text for line in page.lines for p in line if "hit" in p.style)
    assert "pears" in highlighted and "crossing" in highlighted
    press(app, "a", *"Keep both", "enter")
    note = app.reader.marks[0]
    assert (note.pos, note.text) == (pos, text)
    assert "Keep both" in app.db.export()


@pytest.mark.asyncio
async def test_selection_menu_cannot_apply_after_selection_lost_on_resize(app):
    press(app, "v", "down", " ", *(["down"] * 8), "?")
    assert app.panel.tag == "selection"
    view = app.draw(31, 10)
    assert app.panel is None and app.reader.select is None
    assert "Selection" in view.text()
    assert not app.reader.marks


@pytest.mark.asyncio
async def test_preferences_mouse_direction_and_explicit_restore(app):
    view = press(app, ",", "down")
    for arrows, offset, value in [("← →", 0, 72), ("← →", 2, 74), ("↑ ↓", 0, 0), ("↑ ↓", 2, 1)]:
        y, x = next((i, p.x) for i, row in enumerate(view.lines) for p in row if p.text == arrows)
        app.click(view.clicked(y, x + offset))
        view = app.draw(84, 24)
        assert (app.prefs.width if arrows.startswith("←") else app.panel.index) == value
    press(app, "right", "end", "left", "right")
    assert app.prefs.width == 76 and app.panel.tag == "settings"
    press(app, "enter", "enter")
    assert app.prefs.width == 76 and app.panel.tag == "settings"
    press(app, "enter", "down", "enter")
    assert app.prefs.width == 74 and app.panel.tag == "settings"


@pytest.mark.asyncio
async def test_just_saved_mark_and_actions_after_filter(app):
    press(app, "a", *"First", "enter", " ", "a", *"Second", "enter", "B")
    assert app.panel.current().note == "Second"
    press(app, "/", *"nonesuch")
    assert "No marks yet" not in app.draw(84, 24).text()
    press(app, "c-u", *"second", "tab", "e")
    assert app.panel.field.value == "Second"
    press(app, "!", "enter")
    assert app.panel.current().note == "Second!"
    press(app, "/", *"first", "escape", "i")
    assert "First" in app.panel.body


@pytest.mark.asyncio
async def test_footnote_keeps_a_reference_when_smaller_page_no_longer_contains_it(app):
    before = app.reader.pos
    press(app, "enter")
    for w, h in [(31, 11), (20, 6), (84, 24)]:
        note = app.draw(w, h)
        assert "[1]" in note.text()
        assert "Our school" in note.text()
        assert len(note.lines) == h and app.reader.pos == before
    assert "teaching my brother.[1]" in " ".join(press(app, "escape").text().split())


@pytest.mark.asyncio
async def test_switcher_is_independent_of_shelf_selection(app, tmp_path):
    other = tmp_path / "Second.md"
    other.write_text("# Second\n\nA winter tide.", encoding="utf8")
    app.db.add(other)
    press(app, "tab")
    await settle(app)
    press(app, "x", "tab", "c-p", "enter")
    await settle(app)
    assert app.reader.item.path == other and not app.panel


@pytest.mark.asyncio
async def test_reader_does_not_reuse_a_path_taken_by_another_book(app, tmp_path):
    folder = tmp_path / "Books"
    folder.mkdir()
    old = folder / "First.md"
    old.write_text("# First\n\nA winter tide.", encoding="utf8")
    app.db.scan([folder])
    app.open(old)
    await settle(app)
    original = app.reader.item.id
    press(app, "b")
    moved = old.rename(folder / "Moved.md")
    old.write_text("# Second\n\nA summer storm.", encoding="utf8")
    press(app, "tab")
    await settle(app)
    assert app.db.get(original).path == moved
    press(app, "/", *"Second", "enter")
    view = await settle(app)
    assert "A summer storm" in view.text()
    assert app.reader.item.id != original and not app.reader.marks
    assert len(app.db.annotations(original)) == 1


@pytest.mark.asyncio
async def test_chapter_filter_uses_reading_order_not_percent(app):
    options = [
        Choice("Front matter", Position(0)),
        Choice("Chapter XXIII", Position(23), right="32%", chapter=23),
        Choice("Chapter XXXII", Position(32), right="49%", chapter=32),
    ]
    panel = Panel("Contents", "toc", entries=options)
    for value in ("32", "Chapter 32", "chapter32", "xxxii"):
        panel.field = Field(value)
        assert [e.value for e in panel.options()] == [Position(32)]


@pytest.mark.asyncio
async def test_quiet_reclaims_footer_and_keeps_anchor(app, tmp_path):
    file = tmp_path / "Excerpt.txt"
    file.write_text("A long time ago a story was told. " * 230, encoding="utf8")
    app.start(file)
    await settle(app)
    start, end = app.reader.pos, app.reader.after
    press(app, "s")
    assert app.reader.pos == start and app.reader.after > end
    press(app, "s")
    assert app.reader.pos == start and app.reader.after == end
