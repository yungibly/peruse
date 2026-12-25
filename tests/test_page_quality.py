"""Check the delivered pixels and scroll positions independently of the terminal."""

import base64
from io import BytesIO

import pytest
from PIL import Image

from peruse import pictures
from peruse.model import Book, Metadata
from peruse.pictures import MAX_ZOOM, Picture, Viewer, prepare_thumbnail
from peruse.screen import Renderer, Screen


@pytest.fixture(autouse=True)
def kitty(monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    monkeypatch.setattr(pictures, "cell_size", lambda: (10, 20))


def page(image):
    return Viewer(Book(Metadata("Art"), [], page=lambda *_: image))


def pixels(graphic):
    return Image.open(BytesIO(base64.b64decode(graphic.data)))


def draw(viewer, picture, w=62, h=16, **options):
    out = Screen(w, h)
    viewer.draw(out, picture, **options)
    return next(iter(out.graphics.values()))


@pytest.mark.parametrize("method", ["kitty", "iterm"])
def test_fit_uses_physical_cell_size_and_pads_without_distorting(monkeypatch, method):
    monkeypatch.setenv("PERUSE_GRAPHICS", method)
    monkeypatch.setattr(pictures, "cell_size", lambda: (7, 19))
    viewer = page(Image.new("RGB", (600, 600), "red"))
    picture = Picture(0)
    graphic = draw(viewer, picture, 82, 21)
    assert (graphic.width, graphic.height) == (55, 20)
    with pixels(graphic) as im:
        assert im.size == (385, 380)
        assert im.getbbox() == (2, 0, 382, 380)
    with pixels(draw(viewer, picture, 82, 21, footer=False)) as im:
        assert im.size == (399, 399)
    monkeypatch.setattr(pictures, "cell_size", lambda: (10, 16))
    with pixels(draw(viewer, picture, 82, 21)) as im:
        assert im.size == (320, 320)


def test_kitty_pans_reuse_one_upload_and_cover_both_edges():
    viewer = page(Image.new("RGB", (600, 1200), "blue"))
    picture = Picture(0)
    picture.adjust("w")
    renderer = Renderer()

    def frame():
        out = Screen(62, 16)
        viewer.draw(out, picture)
        return next(iter(out.graphics.values())), renderer.diff(out)

    first, upload = frame()
    assert first.source == (0, 0, 600, 300)
    assert first.data[:100] in upload
    assert not picture.pan_page(-1)
    picture.adjust("down")
    second, motion = frame()
    assert second.source == (0, 45, 600, 300)
    assert first.data is second.data
    assert len(motion) < 512 and "a=p," in motion
    assert picture.pan_page(1)
    third, _ = frame()
    assert third.source == (0, 300, 600, 300)
    viewer.drag(picture, 0, 3)
    assert frame()[0].source == (0, 240, 600, 300)
    viewer.drag(picture, 0, -100)
    assert frame()[0].source == (0, 900, 600, 300)
    assert not picture.pan_page(1)


def test_pointer_zoom_keeps_the_same_line_under_the_cursor():
    viewer = page(Image.new("RGB", (600, 1200), "white"))
    picture = Picture(0, fits_width=True, y=0)
    first = draw(viewer, picture)
    assert first.source == (0, 0, 600, 300)
    viewer.zoom_at(picture, "+", 13, 5)
    x, y, width, height = draw(viewer, picture).source
    assert (width, height) == (600, 300)
    # Center of cell (13, 5), measured from the one-cell side margin.
    assert x + 125 == pytest.approx(125 * 1.25, abs=1)
    assert y + 110 == pytest.approx(110 * 1.25, abs=1)
    viewer.drag(picture, -3, -2)
    assert draw(viewer, picture).source == (x + 30, y + 40, width, height)


@pytest.mark.parametrize("method", ["kitty", "iterm"])
def test_tall_strip_renders_only_the_visible_band(monkeypatch, method):
    monkeypatch.setenv("PERUSE_GRAPHICS", method)
    strip = Image.new("RGB", (100, 6000), "red")
    strip.paste("blue", (0, 5900, 100, 6000))
    viewer = page(strip)
    picture = Picture(0, fits_width=True, y=0)
    first = draw(viewer, picture)
    assert first.source is None
    with pixels(first) as im:
        assert im.size == (600, 300)
        assert im.getpixel((300, 150)) == (255, 0, 0)
    picture.y = 1
    with pixels(draw(viewer, picture)) as im:
        assert im.getpixel((300, 150)) == (0, 0, 255)
    picture.adjust("+")
    assert picture.zoom > picture.width_zoom > MAX_ZOOM


def test_night_paper_retains_color_and_does_not_mutate_the_source():
    original = Image.new("RGB", (600, 300), "white")
    original.paste("black", (0, 0, 200, 300))
    original.paste("red", (200, 0, 400, 300))
    viewer = page(original)
    picture = Picture(0)
    first = draw(viewer, picture)
    picture.adjust("D")
    night = draw(viewer, picture)
    assert prepare_thumbnail(original, 60, 15, "kitty", night=True).data == night.data
    with pixels(night) as im:
        assert min(im.getpixel((100, 150))) >= 220
        assert max(im.getpixel((500, 150))) <= 30
        r, g, b = im.getpixel((300, 150))
        assert r > max(g, b)
    picture.adjust("D")
    assert draw(viewer, picture).data == first.data
    assert original.getpixel((100, 150)) == (0, 0, 0)


def test_vector_page_uses_more_detail_when_zoomed_and_stays_bounded(monkeypatch):
    requests = []

    def render(_, width):
        requests.append(width)
        return Image.new("RGB", (width, width // 2), "white")

    viewer = Viewer(Book(Metadata("Map"), [], page=render))
    picture = Picture(0)
    draw(viewer, picture)
    for _ in range(16):
        picture.adjust("+")
    assert picture.zoom == MAX_ZOOM
    draw(viewer, picture)
    assert 600 <= requests[0] < requests[1] <= 4096
    picture.adjust("left")
    draw(viewer, picture)
    assert len(requests) == 2
    monkeypatch.setattr(pictures, "cell_size", lambda: (128, 256))
    with pixels(draw(viewer, picture, 180, 80)) as im:
        assert im.width * im.height <= 4_000_000
        assert max(im.size) <= 8192


def test_browser_plates_fit_their_box_and_inline_ornaments_stay_small(monkeypatch):
    image = Image.new("RGBA", (30, 40), "red")
    frame = prepare_thumbnail(image, 15, 8, "kitty")
    assert (frame.width, frame.height) == (12, 8)
    out = Screen(60, 20)
    frame.place(out, 10, 1)
    viewer = Viewer(Book(Metadata("Art"), [], image=lambda _: image))
    viewer.thumbnail(out, "ornament", 30, 9, 20, 8, "open")
    first, second = out.graphics.values()
    assert first.x == 10 and first.y == 1
    assert (second.width, second.height) == (3, 2)
    assert out.clicked(second.y, second.x) == "open"
    monkeypatch.setattr(pictures, "cell_size", lambda: (6, 10))
    viewer.thumbnail(out, "ornament", 30, 19, 20, 8, "open")
    third = list(out.graphics.values())[-1]
    assert (third.width, third.height) == (5, 4)
    assert image.size == (30, 40)
