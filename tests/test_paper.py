"""The same passage in a page, an annotated original, and reflow."""

from __future__ import annotations

import asyncio
import base64
import io
from types import SimpleNamespace

import pymupdf
import pytest
import pytest_asyncio
from PIL import Image, ImageDraw

from peruse import graphics
from peruse.app import App
from peruse.library import Library
from peruse.model import PageInfo, Position
from peruse.pageview import PageView
from peruse.paper import Paper, palette
from peruse.terminal import Terminal

FG = (215, 225, 242)
BG = (18, 21, 29)


def test_paper_excludes_illustrations_and_distinguishes_scans():
    sheet = Image.new("RGB", (440, 620), "white")
    draw = ImageDraw.Draw(sheet)
    for y in range(60, 510, 17):
        draw.rectangle((20, y, 350, y + 7), fill="black")
    scan = Paper.inspect(sheet, PageInfo(figures=((0, 0, 1, 1),)))
    assert scan and 0.02 < scan.em < 0.04
    draw.rectangle((0, 310, 439, 619), fill="#004422")
    assert Paper.inspect(sheet, PageInfo(em=0.02, chars=340)) is None
    info = PageInfo(0.02, ((0, 0, 1, 0.2),), ((0, 0.5, 1, 1),), 340)
    page = Paper.inspect(sheet, info)
    for theme in ("Terminal", "Dusk", "Midnight", "Paper"):
        ink = palette(theme, (FG, BG), False)
        colored = page.color(sheet, ink)
        assert colored.getpixel((40, 63)) == ink.heading
        assert colored.getpixel((40, 232)) == ink.text
        assert colored.getpixel((10, 10)) == ink.paper
        assert colored.getpixel((20, 400)) == (0, 68, 34)
        crop = page.color(sheet.crop((0, 0, 220, 310)), ink, (0, 0, 0.5, 0.5))
        assert colored.crop((0, 0, 220, 310)).tobytes() == crop.tobytes()
    assert sheet.getpixel((40, 63)) == (0, 0, 0)
    assert palette("Terminal", None, False) is None


def test_upgrade_only_changes_untouched_auto_fit():
    previous = {"mode": "auto", "zoom": 1, "index": 0, "x": 0.5, "y": 0.5, "width": False}
    assert PageView.load(previous).at(0, adaptive=True).adaptive
    for options in ({"zoom": 1.2}, {"width": True}, {"mode": "page"}, {"adaptive": False}):
        assert not PageView.load(previous | options).at(0, adaptive=True).adaptive


@pytest_asyncio.fixture
async def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    monkeypatch.setattr(graphics, "terminal_colors", lambda: (FG, BG))
    file = tmp_path / "Paper.pdf"
    with pymupdf.open() as doc:
        for i in range(2):
            p = doc.new_page(width=440, height=720)
            p.insert_text((34, 55), f"Light on the bay {i + 1}", fontname="tibo", fontsize=26)
            for j in range(32):
                line = (
                    "We saw the silver lighthouse above the cliffs."
                    if j in (1, 28)
                    else f"Out into the wind they went, {j + 1} boats together."
                )
                p.insert_text((34, 107 + j * 17), line, fontname="tiro", fontsize=12)
        doc.save(file)
    with Library(tmp_path / "data") as db:
        app = App(db)
        try:
            app.start(file)
            await settle(app)
            yield app
        finally:
            await app.shutdown()


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)
    return app.draw(80, 24)


def press(app, *keys):
    for key in keys:
        app.handle(key)
        out = app.draw(80, 24)
    return out


def png(screen):
    data = next(iter(screen.graphics.values())).data
    return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")


@pytest.mark.asyncio
async def test_automatic_size_color_navigation_and_resume(app):
    r = app.reader
    initial = app.draw(80, 24)
    assert initial.text().strip() == "1 / 2"
    assert png(initial).getpixel((30, 30)) == BG
    assert r.picture.adaptive and 1.4 < r.picture.zoom <= r.picture.width_zoom
    assert r.picture.y == 0
    first = r.viewer.frame
    press(app, "j")
    assert 0 < r.picture.y < 0.2 and first is r.viewer.frame
    press(app, "k")
    assert r.picture.y == 0
    count = 0
    while r.pos.section == 0 and count < 6:
        press(app, " ")
        count += 1
    assert 2 <= count <= 4 and r.picture.y == 0 and r.pos.section == 1
    press(app, "backspace")
    assert r.picture.y == r.picture.last_y and r.pos.section == 0
    assert png(press(app, "I")).getpixel((30, 30)) == (255,) * 3
    assert png(press(app, "I")).getpixel((30, 30)) == BG
    for _ in range(2):
        assert png(press(app, "D")).getpixel((30, 30)) == (255,) * 3
        assert png(press(app, "D")).getpixel((30, 30)) == BG
    press(app, "0")
    assert not r.picture.adaptive and r.picture.zoom == 1
    press(app, "w", "W", "j", "I")
    app.save()
    saved = PageView.load(app.db.page_view(r.item.id)).at(0, adaptive=True)
    assert saved.y == r.picture.y and saved.adaptive and saved.original
    assert press(app, "s").text().strip() == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["kitty", "iterm"])
async def test_native_search_preview_and_history(app, monkeypatch, protocol):
    monkeypatch.setenv("PERUSE_GRAPHICS", protocol)
    r = app.reader
    press(app, "w", "j")
    origin = r.picture.y
    press(app, "/", *"silver")
    result = await settle(app)
    assert "Tab list" in result.text() and bytes((252, 202, 105)) in png(result).tobytes()
    press(app, "down", "tab")
    assert not app.draw(80, 24).graphics
    assert press(app, "tab").graphics
    press(app, "escape")
    assert r.pos == Position() and r.picture.y == origin and not r.back
    press(app, "/", *"silver")
    await settle(app)
    press(app, "enter", "n")
    assert r.pos.section == 0 and r.picture.y > 0.6
    assert [style for style, _ in r.page_marks()] == ["other", "hit"]
    press(app, "n")
    assert r.pos.section == 1 and r.picture.y < 0.3
    press(app, "u")
    assert not r.match and r.picture.y == origin and r.picture.fits_width
    press(app, "U", "N", "v")
    assert r.quote()[1] == "silver"
    press(app, "right")
    assert r.quote()[1] == "silver lighthouse"
    press(app, "enter")
    assert r.marks[0].text == "silver lighthouse" and r.picture and not r.page_selection
    assert "mark" in {style for style, _ in r.page_marks()}
    press(app, "home", "B", "enter")
    assert r.picture.y > 0.6
    text = press(app, "p")
    assert not r.picture and any("mark" in p.style for line in text.lines for p in line)


@pytest.mark.asyncio
async def test_drag_words_and_copy_exact_quote(app):
    r = app.reader
    press(app, "/", *"silver lighthouse")
    await settle(app)
    frame = press(app, "enter")
    marks = [rect for style, rect in r.page_marks() if style == "hit"]

    def cell(box):
        x, y, right, bottom = box
        viewer = r.viewer
        a, b = viewer.horizontal.visible_cells((x + right) / 2, (x + right) / 2, r.picture.x)
        c, d = viewer.vertical.visible_cells((y + bottom) / 2, (y + bottom) / 2, r.picture.y)
        return viewer.y + (c + d - 1) // 2, viewer.x + (a + b - 1) // 2

    ui = SimpleNamespace(app=app, screen=frame, drag=None)
    Terminal.pointer(ui, 0, *cell(marks[0]))
    Terminal.pointer(ui, 32, *cell(marks[-1]))
    assert r.page_selection and r.quote()[1] == "silver lighthouse"
    app.draw(57, 16)
    assert r.quote()[1] == "silver lighthouse"
    press(app, "y")
    assert base64.b64encode(b"silver lighthouse").decode() in app.output
    assert r.page_selection is None and r.picture
    Terminal.pointer(ui, 16, *cell(marks[0]))
    Terminal.pointer(ui, 48, 1, 2)
    assert not r.page_selection and r.picture.y > 0


@pytest.mark.asyncio
async def test_reflow_follows_the_viewport_in_both_directions(app):
    r = app.reader
    press(app, "w", " ")
    pan = r.picture.y
    text = press(app, "p")
    assert not r.picture and (r.pos.offset or r.pos.block)
    assert "Light on the bay" not in text.text().splitlines()[:3]
    pos = r.pos
    press(app, "p")
    assert r.picture.y == pan
    press(app, "p", *(["down"] * 10))
    assert r.pos > pos
    target = r.pos
    press(app, "p")
    end = Position(target.section, target.block, target.offset + 20)
    _, y, _, bottom = r.book.page_boxes(target, end)[0]
    axis = r.viewer.vertical
    top, bottom = axis.visible_cells(y, bottom, r.picture.y)
    assert 0 <= top < bottom <= axis.cells and r.picture.y > pan


@pytest.mark.asyncio
async def test_cross_paragraph_mark_covers_both_source_blocks(app):
    r = app.reader
    assert r.begin_page_selection()
    r.page_selection.extend(Position(0, 1, 8))
    pos, quote = r.quote()
    assert pos == Position() and "\n" in quote
    press(app, "enter")
    assert r.marks[0].text == quote
    assert len(r.page_marks()) > len(r.book.page_boxes(Position(), Position(0, 0, 99)))


@pytest.mark.asyncio
async def test_zoom_keeps_hit_visible_until_reader_pans_away(app):
    r = app.reader
    press(app, "/", *"silver")
    await settle(app)
    press(app, "enter", "n")
    for key in ("+", "+", "+", "w", "W"):
        press(app, key)
        x, y, right, bottom = next(rect for style, rect in r.page_marks() if style == "hit")
        viewer = r.viewer
        assert r.picture.x * viewer.horizontal.overflow <= x * viewer.horizontal.size
        assert r.picture.y * viewer.vertical.overflow <= y * viewer.vertical.size
        assert (
            viewer.horizontal.overflow * r.picture.x + viewer.horizontal.visible
            >= right * viewer.horizontal.size
        )
        assert (
            viewer.vertical.overflow * r.picture.y + viewer.vertical.visible
            >= bottom * viewer.vertical.size
        )
    press(app, "backspace")
    assert r.results and r.match is None
    press(app, "n")
    assert r.match


def test_last_page_omits_trailing_blanks_but_preserves_low_ink():
    image = Image.new("RGB", (440, 700), "white")
    draw = ImageDraw.Draw(image)
    for y in range(50, 290, 17):
        draw.rectangle((20, y, 370, y + 7), fill="black")
    draw.rectangle((210, 659, 218, 670), fill="black")
    sheet = Paper.inspect(image, PageInfo(0.025, chars=180, folios=((0.46, 0.9, 0.54, 0.98),)))
    assert sheet.last_screen(700, 320, 20) == 0
    draw.rectangle((40, 564, 200, 572), fill="black")
    sheet = Paper.inspect(image, PageInfo(0.025, chars=180, folios=((0.46, 0.9, 0.54, 0.98),)))
    assert sheet.last_screen(700, 320, 20) * 380 + 320 >= 573


@pytest.mark.asyncio
async def test_queued_whole_page_turns_stop_at_prompt(app):
    from collections import deque

    from prompt_toolkit.key_binding import KeyPress
    from prompt_toolkit.keys import Keys

    ui = Terminal.__new__(Terminal)
    ui.app = app
    ui.screen = app.draw(80, 24)
    ui.keys = deque(KeyPress(Keys.PageDown) for _ in range(5))
    ui.dispatch_pending()
    assert app.reader.pos.section == 1 and app.panel and len(ui.keys) == 3


@pytest.mark.asyncio
async def test_saved_code_block_preserves_literal_newlines(app, tmp_path):
    path = tmp_path / "Code.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((58, 130), "First line\nSecond line\nThird line", fontname="cour")
        page.insert_text((58, 330), "This is unrelated.")
        doc.save(path)
    app.open(path)
    await settle(app)
    press(app, "v", " ", *(["right"] * 5), "enter")
    r = app.reader
    assert r.marks[0].text == "First line\nSecond line\nThird line"
    assert set(r.marked) == {(0, 0)}
    assert len(r.page_marks()) == 6
    press(app, "p")
    assert all(
        "unrelated" not in piece.text
        for line in app.draw(80, 24).lines
        for piece in line
        if "mark" in piece.style
    )


@pytest.mark.asyncio
async def test_open_library_mark_reveals_passage_even_after_home(app):
    press(app, "/", *"silver")
    await settle(app)
    press(app, "enter", "n", "v", "enter", "home")
    assert app.reader.picture.y == 0
    app.retire()
    app.start()
    press(app, "B", "enter")
    await settle(app)
    r = app.reader
    assert r.picture.y > 0 and r.marks[0].text == "silver"
    _, top, _, bottom = r.page_marks()[0][1]
    first, last = r.viewer.vertical.visible_cells(top, bottom, r.picture.y)
    assert first < last
