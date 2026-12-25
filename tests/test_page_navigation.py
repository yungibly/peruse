"""Real PDF pages, original/reflow transitions and the visual page browser."""

import asyncio
from types import SimpleNamespace

import pymupdf
import pytest
import pytest_asyncio

from peruse.app import App
from peruse.graphics import Graphics
from peruse.library import Library
from peruse.model import Position
from peruse.pagegrid import PageGrid
from peruse.pageview import PageView
from peruse.terminal import Terminal

pytestmark = pytest.mark.asyncio


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "Atlas.pdf"
    with pymupdf.open() as doc:
        for i in range(13):
            page = doc.new_page(width=320, height=620)
            page.insert_text((50, 70), f"Atlas chapter {i + 1}", fontsize=16)
            page.insert_text((50, 300), "The harbour in spring")
            page.insert_text((50, 580), "Over the horizon")
        doc[0].insert_link(
            {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(40, 50, 190, 85), "page": 6}
        )
        doc[0].insert_link(
            {
                "kind": pymupdf.LINK_URI,
                "from": pymupdf.Rect(40, 550, 180, 590),
                "uri": "https://example.org",
            }
        )
        doc[1].insert_link(
            {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(40, 50, 190, 85), "page": 0}
        )
        doc[1].set_rotation(90)
        doc.save(path)
    return path


@pytest_asyncio.fixture
async def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    with Library(tmp_path / "data") as db:
        app = App(db)
        try:
            yield app
        finally:
            await app.shutdown()


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)


def press(app, *keys):
    for key in keys:
        app.handle(key)
        frame = app.draw(88, 25)
    return frame


async def load(app, file):
    app.start(file)
    await settle(app)
    return app.draw(88, 25)


async def test_original_resume_scroll_then_turn_then_scroll_back(app, file):
    screen = await load(app, file)
    assert screen.graphics and "1 / 13" in screen.text() and "P pages" in screen.text()
    press(app, "w", "D", " ")
    r = app.reader
    assert 0 < r.picture.y < 1 and r.pos == Position()
    pan = r.picture.y
    app.retire()
    await load(app, file)
    r = app.reader
    assert r.picture.night and r.picture.fits_width and r.picture.y == pan
    for _ in range(8):
        press(app, " ")
        if r.pos.section:
            break
    assert r.pos.section == 1 and r.picture.fits_width and r.picture.y == 0
    press(app, "backspace")
    assert r.pos == Position() and r.picture.y == 1 and r.picture.night
    press(app, "right", "right", "down")
    assert r.pos == Position(2) and 0 < r.picture.y < 1
    press(app, "pagedown")
    assert r.pos == Position(3) and r.picture.y == 0
    press(app, "s")
    assert next(iter(app.draw(88, 25).graphics.values())).height == 25
    frame = press(app, "b")
    assert frame.graphics and "bookmark" in frame.text().lower()


async def test_mode_choice_reset_and_nonpixel_terminal(app, file, monkeypatch):
    await load(app, file)
    assert "Atlas chapter" in press(app, "p").text()
    app.retire()
    assert not (await load(app, file)).graphics
    press(app, "p", "D", "w")
    book_id = app.reader.item.id
    app.retire()
    monkeypatch.setenv("PERUSE_GRAPHICS", "mono")
    assert "Atlas chapter" in (await load(app, file)).text()
    app.retire()
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    await load(app, file)
    assert app.reader.picture.night
    app.retire()
    app.db.set_status(book_id, "new")
    assert not app.db.page_view(book_id)
    await load(app, file)
    assert not app.reader.picture.night
    state = {"mode": [], "index": 2, "zoom": float("nan"), "width": "yes", "x": -400, "y": None}
    picture = PageView.load(state).at(2)
    assert picture.zoom == 1 and not picture.fits_width and picture.x == picture.y == 0.5


async def test_late_detection_only_affects_untouched_book(app, file, monkeypatch):
    for key in ("NO_COLOR", "KITTY_WINDOW_ID", "TERM_PROGRAM", "PERUSE_GRAPHICS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    session = Graphics()
    with session.active():
        first = await load(app, file)
        assert not first.graphics
        session.confirmed = True
        assert app.draw(88, 25).graphics
        session.confirmed = False
        app.retire()
        await load(app, file)
        press(app, "g", "3", "enter")
        session.confirmed = True
        assert not app.draw(88, 25).graphics and app.reader.pos.section == 2


async def test_links_track_clip_rotation_and_jump_history(app, file):
    await load(app, file)
    screen = press(app, "w")
    link = next(t for t in screen.targets if t.action[0] == "link")
    assert len(app.reader.links) == 1
    app.click(screen.clicked(link.y, link.x))
    assert app.reader.pos.section == 6 and app.reader.picture.fits_width
    screen = press(app, "u")
    assert app.reader.pos == Position() and app.reader.picture.y == 0
    app.reader.picture.y = 1
    screen = app.draw(88, 25)
    assert len(app.reader.links) == 1 and app.reader.links[0].href.startswith("https://example.org")
    press(app, "enter")
    assert app.panel and "browser" in app.draw(88, 25).text()
    screen = press(app, "escape", "0", "right")
    rotated = next(t for t in screen.targets if t.action[0] == "link")
    assert rotated.x > 55
    app.click(rotated.action)
    assert app.reader.pos == Position() and app.reader.picture


async def test_grid_mouse_keys_jump_history_resize_and_monochrome(app, file, monkeypatch):
    await load(app, file)
    press(app, "b", "w", "down", "P")
    original = app.reader.picture
    grid = app.panel
    assert isinstance(grid, PageGrid)
    await settle(app)
    screen = app.draw(88, 25)
    assert "◆" in screen.text()
    assert 1 < len(screen.graphics) == grid.capacity < grid.count
    press(app, "1", "2")
    assert grid.index == 11 and app.reader.pos == Position()
    screen = app.draw(20, 6)
    await settle(app)
    screen = app.draw(20, 6)
    assert grid.capacity == len(screen.graphics) == 1 and grid.index == 11
    press(app, "escape")
    assert app.reader.picture is original and app.reader.picture.y > 0
    press(app, "P", "end", "enter")
    assert app.reader.pos == Position(12) and app.reader.picture.fits_width
    press(app, "u", "P")
    await settle(app)
    screen = app.draw(88, 25)
    tile = list(screen.graphics.values())[2]
    app.click(screen.clicked(tile.y, tile.x))
    assert not app.panel and app.reader.pos == Position(2)
    press(app, "p")
    monkeypatch.setenv("PERUSE_GRAPHICS", "mono")
    press(app, "P")
    await settle(app)
    screen = app.draw(88, 25)
    assert not screen.graphics and "Atlas chapter" in screen.text()
    press(app, "home", "right", "enter")
    assert app.reader.pos == Position(1) and not app.reader.picture


async def test_drag_and_control_wheel(app, file):
    await load(app, file)
    screen = press(app, "w")
    ui = SimpleNamespace(app=app, screen=screen, drag=None)
    picture = app.reader.picture
    Terminal.pointer(ui, 0, 18, 30)
    Terminal.pointer(ui, 32, 7, 30)
    assert picture.y > 0
    before = picture.zoom
    Terminal.pointer(ui, 80, 10, 40)
    assert picture.zoom > before
    app.draw(88, 25)
    Terminal.pointer(ui, 81, 10, 40)
    assert picture.zoom == pytest.approx(before)
    app.draw(88, 25)
    picture.y = 1
    Terminal.pointer(ui, 65, 10, 40)
    assert app.reader.pos.section == 1


async def test_illustration_gallery_can_browse_without_moving_or_follow_to_source(app, tmp_path):
    from PIL import Image

    text = "# Opening\n\n" + "The river was still.\n\n" * 30
    for i, color in enumerate(["green", "purple", "yellow"]):
        Image.new("RGB", (180, 220), color).save(tmp_path / f"{i}.png")
        text += f"## Part {i + 1}\n\n![{color} woods]({i}.png)\n\nTrees.\n\n"
    book = tmp_path / "Drawings.md"
    book.write_text(text, encoding="utf-8")
    await load(app, book)
    reader = app.reader
    origin = reader.pos
    press(app, "p")
    await settle(app)
    grid = app.draw(88, 25)
    assert "Illustrations" in grid.text() and len(grid.graphics) == 3
    press(app, "g", "2", "enter", "enter")
    assert reader.plate_index == 1 and reader.pos == origin
    screen = press(app, "right")
    assert "3 / 3" in screen.text() and reader.plate_index == 2
    press(app, "b", "a")
    app.handle("paste", "Afternoon")
    press(app, "enter", "P")
    assert app.panel.marked == {2}
    assert len(reader.marks) == 2
    assert all(
        mark.pos == reader.plates[2].pos and mark.text == reader.plates[2].caption
        for mark in reader.marks
    )
    press(app, "9", "enter")
    assert isinstance(app.panel, PageGrid)
    press(app, "escape")
    press(app, "escape")
    assert not reader.picture and reader.pos == origin
    press(app, "P", "3", "enter", "enter")
    assert not reader.picture and reader.pos == reader.plates[2].pos
    press(app, "u")
    assert reader.pos == origin


async def test_search_redo_recovers_the_match_and_undo_origin(app, file):
    await load(app, file)
    before = press(app, "w", "down")
    app.handle("/")
    app.handle("paste", "harbour")
    await settle(app)
    press(app, "enter", "n")
    reader = app.reader
    assert reader.match
    hit = reader.match
    assert press(app, "u").graphics == before.graphics
    press(app, "U")
    assert reader.match == hit
    press(app, "n")
    assert reader.match != hit
    assert press(app, "u").graphics == before.graphics


async def test_grid_skips_retired_jobs_and_prioritizes_new_selection(app, file):
    from threading import Event

    from PIL import Image

    await load(app, file)
    loop = asyncio.get_running_loop()
    waiting = asyncio.Event()
    release = Event()
    fetched = []

    def slow(index, width):
        fetched.append(index)
        if len(fetched) == 1:
            loop.call_soon_threadsafe(waiting.set)
            release.wait(timeout=5)
        return Image.new("RGB", (48, 72), "red")

    app.reader.book.page = slow
    press(app, "P")
    try:
        await asyncio.wait_for(waiting.wait(), timeout=4)
        for _ in range(4):
            press(app, "escape", "P")
            await asyncio.sleep(0)
        press(app, "end")
        assert fetched == [0]
    finally:
        release.set()
    await settle(app)
    assert fetched[1] == 12
    assert len(fetched) == 1 + len(app.draw(88, 25).graphics)
    assert len(set(fetched)) == len(fetched)
