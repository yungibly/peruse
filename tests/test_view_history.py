"""Keep the reader's place across page, gallery and terminal transitions."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pymupdf
import pytest
import pytest_asyncio
from PIL import Image

from peruse.app import App
from peruse.graphics import Graphics
from peruse.library import Library
from peruse.model import Position
from peruse.pictures import MAX_ZOOM
from peruse.terminal import Terminal

pytestmark = pytest.mark.asyncio
SIZE = (82, 21)  # 640 × 320 pixels after margins and footer


@pytest_asyncio.fixture
async def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    graphics = Graphics()
    graphics.cell = (8, 16)
    with graphics.active(), Library(tmp_path / "data") as db:
        db.set_setting("introduced", True)
        app = App(db)
        try:
            yield app
        finally:
            await app.shutdown()


@pytest.fixture
def atlas(tmp_path):
    path = tmp_path / "Atlas.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=320, height=480).insert_text((50, 70), "Harbour entrance")
        doc.new_page(width=640, height=240).insert_text((50, 70), "Estuary panorama")
        doc.save(path)
    return path


def png(size, color):
    stream = BytesIO()
    Image.new("RGB", size, color).save(stream, "PNG")
    return stream.getvalue()


async def load(app, path):
    app.start(path)
    while app.jobs:
        await asyncio.gather(*app.jobs)
    return app.draw(*SIZE)


def press(app, *keys):
    for key in keys:
        app.handle(key)
        frame = app.draw(*SIZE)
    return frame


async def test_undo_restores_page_mode_and_pan_on_reopen(app, atlas):
    await load(app, atlas)
    press(app, "w", "down")
    pan = app.reader.picture.y
    assert 0 < pan < 1
    assert "Estuary panorama" in press(app, "g", "2", "enter", "p").text()
    press(app, "u")
    assert app.reader.pos == Position() and app.reader.picture.y == pan
    app.retire()
    assert (await load(app, atlas)).graphics
    assert app.reader.pos == Position()
    assert app.reader.picture.fits_width and app.reader.picture.y == pan


async def test_wheel_back_from_landscape_returns_to_bottom_of_portrait(app, atlas):
    await load(app, atlas)
    screen = press(app, "w", " ", " ", " ")
    assert app.reader.pos == Position() and app.reader.picture.y == 1
    ui = SimpleNamespace(app=app, screen=screen, drag=None)
    Terminal.pointer(ui, 65, 10, 40)
    ui.screen = app.draw(*SIZE)
    assert app.reader.pos == Position(1) and not app.reader.viewer.can_pan_y
    Terminal.pointer(ui, 64, 10, 40)
    app.draw(*SIZE)
    assert app.reader.pos == Position() and app.reader.picture.y == 1


@pytest.mark.parametrize("action", ["reopen", "turn"])
async def test_tall_strip_keeps_zoom_beyond_fit_width(app, tmp_path, action):
    path = tmp_path / "Strips.cbz"
    with ZipFile(path, "w") as archive:
        archive.writestr("1.png", png((100, 1800), "green"))
        archive.writestr("2.png", png((100, 1800), "blue"))
    await load(app, path)
    press(app, "w", "+", "down")
    zoom, pan = app.reader.picture.zoom, app.reader.picture.y
    assert zoom > app.reader.picture.width_zoom > MAX_ZOOM and pan > 0
    if action == "reopen":
        app.retire()
        await load(app, path)
        assert app.reader.pos == Position() and app.reader.picture.y == pan
    else:
        press(app, "pagedown")
        assert app.reader.pos == Position(1) and app.reader.picture.y == 0
    assert app.reader.picture.zoom == pytest.approx(zoom)


@pytest.mark.parametrize("action", ["home", "read again"])
async def test_restart_a_single_image_at_the_top(app, tmp_path, action):
    path = tmp_path / "Panel.png"
    path.write_bytes(png((320, 320), "navy"))
    await load(app, path)
    press(app, "w", " ", " ")
    assert app.reader.picture.y == 1 and app.panel is None
    if action == "home":
        press(app, "home")
    else:
        press(app, " ")
        assert app.panel.tag == "finished"
        press(app, "down", "enter")
    assert app.panel is None and app.reader.picture.y == 0
    press(app, " ")
    assert app.panel is None and app.reader.picture.y > 0


async def test_resize_during_drag_preserves_the_selected_passage(app, tmp_path):
    path = tmp_path / "Autumn.md"
    path.write_text(
        "The road wound through the trees. " * 5 + "\n\nAmber leaves fell by the gate.",
        encoding="utf-8",
    )
    ui = SimpleNamespace(app=app, screen=await load(app, path), drag=None)
    reader = app.reader

    def start_of_line():
        index = next(i for i, row in enumerate(reader.rows) if row.text.startswith("Amber"))
        return reader.text_points[index][:2]

    y, x = start_of_line()
    Terminal.pointer(ui, 0, y, x)
    Terminal.pointer(ui, 32, y, x + len("Amber "))
    ui.screen = app.draw(*SIZE)
    start, quote = reader.quote()
    assert quote == "Amber leaves"
    Terminal.resized(ui)
    ui.screen = app.draw(36, 26)
    new_y, new_x = start_of_line()
    assert new_y != y and reader.quote() == (start, quote)
    # A final motion event may arrive before the user releases the button.
    Terminal.pointer(ui, 32, new_y, new_x + len("Amber leaves "))
    app.draw(36, 26)
    assert reader.quote() == (start, quote)


async def test_end_from_illustration_stops_before_epub_license(app, tmp_path):
    path = tmp_path / "Crossing.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "package.opf",
            """<package><manifest>
            <item id="story" href="story.xhtml" media-type="application/xhtml+xml"/>
            <item id="license" href="license.xhtml" media-type="application/xhtml+xml"/>
            <item id="art" href="boat.png" media-type="image/png"/>
            </manifest><spine><itemref idref="story"/><itemref idref="license"/></spine></package>""",
        )
        archive.writestr(
            "story.xhtml",
            '<header id="pg-header"><h2>The Project Gutenberg eBook of Crossing</h2></header>'
            '<h2>Chapter I.</h2><img src="boat.png" alt="The ferry"/>'
            + "<p>We crossed the river.</p>" * 30
            + "<p>The boat came home.</p>",
        )
        archive.writestr(
            "license.xhtml",
            '<footer id="pg-footer"><p>*** END OF THE PROJECT GUTENBERG EBOOK CROSSING ***</p>'
            "<p>License terms</p></footer>",
        )
        archive.writestr("boat.png", png((120, 90), "blue"))
    assert "The boat came home." not in (await load(app, path)).text()
    origin = app.reader.pos
    press(app, "P", "enter")
    assert app.reader.plate_index == 0 and app.reader.book.backmatter
    screen = press(app, "end")
    assert app.reader.pos < app.reader.book.backmatter
    assert "The boat came home." in screen.text() and "License terms" not in screen.text()
    press(app, "u")
    assert app.reader.plate_index == 0
    press(app, "escape")
    assert app.reader.picture is None and app.reader.pos == origin
