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
from peruse.panels import Choice, Field, Panel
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
    assert r.layout.width == 66 and r.pos == initial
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
    assert "teaching my brother.[1]" in note.text()
    assert note.text().count("Footnote") == 1 and "Our school" in note.text()
    assert press(app, "escape").text() == before
    href = app.reader.links[0].href
    app.reader.book.notes[href] = "\n".join(f"Footnote line {i}" for i in range(50))
    note = press(app, "enter", "end")
    assert "teaching my brother.[1]" in note.text()
    assert "Footnote line 49" in note.text()
    assert len(note.lines) == 24
    assert press(app, "escape").text() == before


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
