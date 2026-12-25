"""Pixel placements, bounded page viewports and ordinary terminal fallbacks."""

import asyncio
import base64
from io import BytesIO
from zipfile import ZipFile

import pytest
from PIL import Image

from peruse.app import App
from peruse.library import Library
from peruse.model import Book, Metadata
from peruse.pictures import Picture, Viewer, protocol
from peruse.screen import Renderer, Screen, color_depth


def test_independent_inline_illustrations_cache_and_cleanup(monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    fetched = []

    def fetch(key):
        fetched.append(key)
        return Image.new("RGBA", (300, 400), key)

    viewer = Viewer(Book(Metadata("Art"), [], image=fetch))
    screen = Screen(84, 24)
    viewer.thumbnail(screen, "red", 2, 10, 35, 7, "first")
    viewer.thumbnail(screen, "blue", 45, 10, 35, 7, "second")
    assert not any(screen.lines)
    first, second = screen.graphics
    for image, action in zip(screen.graphics.values(), ("first", "second"), strict=True):
        assert image.y == 3 and image.height == 7
        with Image.open(BytesIO(base64.b64decode(image.data))) as thumbnail:
            assert thumbnail.width > 100
        assert screen.clicked(image.y, image.x) == action
        assert screen.clicked(9, image.x + image.width - 1) == action
    renderer = Renderer()
    assert renderer.diff(screen).count("\033_Ga=T") == 2
    assert "\033_G" not in renderer.diff(screen)
    assert renderer.delete_graphics().count("\033_Ga=d") == 2
    updated = Screen(84, 24)
    viewer.thumbnail(updated, "red", 2, 10, 35, 7, "first")
    assert fetched == ["red", "blue"]
    diff = renderer.diff(updated)
    assert f"d=I,i={second}" in diff and f"i={first}" not in diff
    assert "\033[2J" not in diff
    updated.clear_row(8)
    assert not updated.graphics
    assert f"d=I,i={first}" in renderer.diff(updated)
    assert not renderer.delete_graphics()


def test_iterm_image_survives_other_column_repaint(monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "iterm")
    original = Image.new("RGB", (500, 500))
    viewer = Viewer(Book(Metadata("Art"), [], image=lambda _: original))
    screen = Screen(105, 24)
    viewer.thumbnail(screen, "figure", 2, 10, 45, 7, "first")
    assert original.size == (500, 500)
    renderer = Renderer()
    assert "1337;File=" in renderer.diff(screen)
    assert "1337;File=" not in renderer.diff(screen)
    screen.put(6, 60, "Across the gutter")
    assert "1337;File=" in renderer.diff(screen)
    assert "\033[2J" in renderer.diff(Screen(105, 24))


@pytest.mark.parametrize(
    "term,colors,depth",
    [("xterm", "", 16), ("xterm-256color", "", 256), ("xterm-256color", "truecolor", 1 << 24)],
)
def test_respect_ansi_palette(monkeypatch, term, colors, depth):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", term)
    monkeypatch.setenv("COLORTERM", colors)
    monkeypatch.setenv("PERUSE_GRAPHICS", "ansi")
    assert color_depth() == depth
    viewer = Viewer(Book(Metadata("Art"), [], page=lambda *_: Image.new("RGB", (80, 80), "red")))
    viewer.draw(Screen(80, 24), Picture(0))
    row = viewer.rows[0]
    assert "▀" in row and ("38;2;" in row) == (depth > 256)
    assert ("38;5;" in row) == (depth == 256)
    if depth == 16:
        assert "\033[91;101m" in row
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("PERUSE_GRAPHICS")
    assert color_depth() == 0 and protocol() == "mono"
    viewer.draw(Screen(80, 24, plain=True), Picture(0))
    assert all("\033" not in line for line in viewer.rows)


def test_tall_strip_pans_with_overlap_after_resizing(monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    viewer = Viewer(Book(Metadata("Strip"), [], page=lambda *_: Image.new("RGB", (100, 4000))))
    picture = Picture(0)
    picture.adjust("w")
    for width in [82, 140, 70]:
        screen = Screen(width, 24)
        viewer.draw(screen, picture)
        assert viewer.frame.width == width - 2 and picture.zoom > 8
        assert picture.step_y * (picture.zoom - 1) < 0.5
        before = picture.y
        picture.adjust("down")
        assert picture.y > before
    picture.adjust("w")
    assert not picture.fits_width and picture.zoom == 1 and picture.y == 0.5


@pytest.mark.asyncio
async def test_comic_fit_width_turn_and_escape(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    comic = tmp_path / "Visit.cbz"
    with ZipFile(comic, "w") as archive:
        for i, color in enumerate(("red", "blue")):
            image = BytesIO()
            Image.new("RGB", (400, 800), color).save(image, "PNG")
            archive.writestr(f"page{i}.png", image.getvalue())
    with Library(tmp_path / "data") as db:
        db.set_setting("introduced", True)
        app = App(db)
        try:
            app.start(comic)
            while app.jobs:
                await asyncio.gather(*app.jobs)
            assert "fit width" in app.draw(84, 24).text()
            app.handle("w")
            assert "↑ ↓ pan" in app.draw(84, 24).text()
            app.handle("down")
            assert app.reader.picture.y > 0
            app.handle("right")
            assert "2 / 2" in app.draw(84, 24).text()
            assert app.reader.picture.fits_width and app.reader.picture.y == 0
            app.handle("escape")
            assert app.reader.picture and not app.reader.picture.fits_width
            app.handle("up")
            assert "1 / 2" in app.draw(84, 24).text()
            app.handle("escape")
            assert app.panel and not app.draw(84, 24).graphics
        finally:
            await app.shutdown()
