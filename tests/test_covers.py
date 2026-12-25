"""Artwork comes from one local book, independently of the reader."""

import asyncio
import base64
from io import BytesIO
from threading import Event, current_thread, main_thread
from zipfile import ZipFile

import pymupdf
import pytest
import pytest_asyncio
from PIL import Image

from peruse import covers, formats
from peruse.app import App
from peruse.layout import cells
from peruse.library import Library
from peruse.model import Metadata, Position
from peruse.screen import Renderer


def png(color, size=(120, 180)):
    stream = BytesIO()
    Image.new("RGB", size, color).save(stream, "PNG")
    return stream.getvalue()


def color(art):
    with Image.open(BytesIO(base64.b64decode(art.data))) as im:
        return im.getpixel((im.width // 2, im.height // 2))


@pytest.mark.parametrize("kind", ["opf3", "opf2", "guide", "thumbnail"])
def test_epub_prefers_declared_cover_and_resolves_local_wrappers(tmp_path, kind):
    path = tmp_path / "book.kepub.epub"
    href = "Art/Front%20Page" + ("-th" if kind == "thumbnail" else "") + ".png"
    attrs = 'properties="one cover-image two"' if kind in {"opf3", "thumbnail"} else ""
    meta = '<meta name="cover" content="front"/>' if kind == "opf2" else ""
    guide = '<reference type="cover" href="Text/front.xhtml#start"/>' if kind == "guide" else ""
    with ZipFile(path, "w") as archive:
        archive.writestr("OPS/logo.png", png("red"))
        archive.writestr("OPS/Art/Front Page.png", png("blue"))
        archive.writestr("OPS/Art/Front Page-th.png", png("red", (8, 12)))
        archive.writestr(
            "OPS/Text/front.xhtml",
            '<html><body><svg><image xlink:href="../Art/Front%20Page.png"/></svg></body></html>',
        )
        archive.writestr(
            "OPS/package.opf",
            f"<package><metadata>{meta}</metadata><manifest>"
            '<item id="cover" href="logo.png"/>'
            f'<item id="front" href="{href}" {attrs}/>'
            f"</manifest><guide>{guide}</guide></package>",
        )
    assert color(covers._thumbnail(path, ())) == (0, 0, 255)


def test_epub_ignores_external_missing_encrypted_and_oversize_members(tmp_path, monkeypatch):
    path = tmp_path / "book.epub"
    outside = tmp_path / "outside.png"
    outside.write_bytes(png("red"))
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "package.opf",
            "<package><manifest>"
            '<item href="https://example.org/remote.jpg" properties="cover-image"/>'
            '<item href="front.html" properties="cover-image"/>'
            '<item href="hidden.png" properties="cover-image"/>'
            '<item href="missing.png" properties="cover-image"/>'
            '<item href="large.png" properties="cover-image"/>'
            "</manifest></package>",
        )
        archive.writestr("front.html", f'<img src="{outside.as_uri()}"/>')
        archive.writestr(
            "META-INF/encryption.xml",
            '<encryption><CipherReference URI="hidden.png"/></encryption>',
        )
        archive.writestr("hidden.png", png("green", (1, 1)))
        archive.writestr("large.png", png("blue"))
    monkeypatch.setattr(covers, "MAX_IMAGE", 100)
    assert covers._thumbnail(path, ()) is None


@pytest.mark.parametrize("declared", [True, False])
def test_comic_uses_front_cover_or_naturally_first_visible_page(tmp_path, declared):
    path = tmp_path / "issue.cbz"
    with ZipFile(path, "w") as archive:
        archive.writestr("__MACOSX/0.png", png("green"))
        archive.writestr("10.png", png("blue"))
        archive.writestr("2.png", png("red"))
        if declared:
            archive.writestr(
                "ComicInfo.xml",
                '<ComicInfo><Pages><Page Image="1" Type="FrontCover"/></Pages></ComicInfo>',
            )
    assert color(covers._thumbnail(path, ())) == ((0, 0, 255) if declared else (255, 0, 0))


def test_pdf_uses_first_page_without_the_text_reader(tmp_path, monkeypatch):
    from peruse.formats import doc_layout

    path = tmp_path / "visit.pdf"
    with pymupdf.open() as doc:
        for fill in ((1, 0, 0), (0, 0, 1)):
            page = doc.new_page(width=480, height=960)
            page.draw_rect(page.rect, fill=fill)
        doc.save(path)
    monkeypatch.setattr(doc_layout, "open_book", lambda *_: pytest.fail("opened book"))
    art = covers._thumbnail(path, ())
    assert art.height <= 480 and art.height == 2 * art.width
    assert color(art) == (255, 0, 0)


@pytest_asyncio.fixture
async def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    with Library(tmp_path / "home") as library:
        app = App(library)
        try:
            yield app
        finally:
            await app.shutdown()
            assert not app.shelf.covers.cover
            assert not app.shelf.covers._cached.cache_info().currsize


def add(app, folder, title, fill):
    path = folder / f"{title}.png"
    path.write_bytes(png(fill))
    return app.db.add(path, Metadata(title, "A. Writer"))


async def settle(app, w=110, h=32):
    app.draw(w, h)
    while app.jobs:
        await asyncio.gather(*app.jobs)
    return app.draw(w, h)


@pytest.mark.asyncio
async def test_one_worker_skips_intermediate_choices_and_never_paints_stale_art(
    app, tmp_path, monkeypatch
):
    first = add(app, tmp_path, "Amber", "red")
    add(app, tmp_path, "Birch", "green")
    last = add(app, tmp_path, "Cypress", "blue")
    entered, release = asyncio.Event(), Event()
    loop = asyncio.get_running_loop()
    original = covers._image
    calls = []

    def slow(path):
        assert current_thread() is not main_thread()
        calls.append(path)
        if path == first.path:
            loop.call_soon_threadsafe(entered.set)
            release.wait(timeout=3)
        return original(path)

    monkeypatch.setattr(covers, "_image", slow)
    app.shelf.order = "title"
    app.shelf.show()
    assert not app.draw(110, 32).graphics
    try:
        await asyncio.wait_for(entered.wait(), 2)
        for _ in range(2):
            app.handle("down")
            assert not app.draw(110, 32).graphics
        assert len(app.jobs) == 1
    finally:
        release.set()
    screen = await settle(app)
    assert calls == [first.path, last.path]
    (art,) = screen.graphics.values()
    assert color(art) == (0, 0, 255)
    target = screen.clicked(art.y, art.x)
    assert target == ("choice", app.panel.index)
    app.click(target, right=True)
    assert app.panel.tag == "actions" and not app.draw(110, 32).graphics
    app.handle("escape")
    assert (await settle(app)).graphics and calls == [first.path, last.path]


@pytest.mark.asyncio
async def test_resizes_filters_cache_invalidation_and_disabled_artwork(app, tmp_path, monkeypatch):
    item = add(app, tmp_path, "Summer", "blue")
    monkeypatch.setattr(formats, "open_book", lambda *_: pytest.fail("opened book"))
    app.shelf.show()
    for method in ["mono", "ansi", "kitty"]:
        monkeypatch.setenv("PERUSE_GRAPHICS", method)
        app.prefs.illustrations = "Off" if method == "kitty" else "On"
        assert not app.draw(110, 32).graphics and not app.jobs
    app.prefs.illustrations = "Auto"
    assert not app.draw(79, 30).graphics and not app.jobs
    assert not app.draw(110, 17).graphics and not app.jobs
    renderer = Renderer()
    ready = await settle(app)
    (first,) = ready.graphics.values()
    assert color(first) == (0, 0, 255)
    renderer.diff(ready)
    narrower = app.draw(80, 21)
    (same,) = narrower.graphics.values()
    assert same.data is first.data and same.height < first.height
    assert "a=T" not in renderer.diff(narrower)
    app.handle("x")
    selected = app.draw(110, 32)
    assert not selected.graphics and "a=d" in renderer.diff(selected)
    app.handle("escape")
    app.handle("/")
    app.handle("z")
    assert not app.draw(110, 32).graphics
    app.handle("escape")
    item.path.write_bytes(png("red", (200, 100)))
    app.shelf.refresh()
    (updated,) = (await settle(app)).graphics.values()
    assert color(updated) == (255, 0, 0)
    item.path.write_bytes(b"damaged")
    app.shelf.refresh()
    screen = await settle(app)
    assert not screen.graphics and "Summer" in screen.text() and app.panel.tag == "shelf"
    assert not app.jobs and not app.reader and not app.db.get(item.id).opened


@pytest.mark.asyncio
async def test_full_shelf_still_shows_the_saved_passage_without_overlapping_art(
    app, tmp_path, monkeypatch
):
    monkeypatch.setenv("PERUSE_GRAPHICS", "iterm")
    monkeypatch.setattr(covers, "cell_size", lambda: (8, 20))
    for n in range(40):
        add(app, tmp_path, f"清風 {n}", "blue")
    item = app.db.items()[0]
    app.db.save(item.id, Position(2), 0.4, 180, excerpt=("Chapter III", "A lantern shines. " * 10))
    app.shelf.show(focus=item.id)
    for w, h in [(80, 24), (95, 25), (148, 38)]:
        screen = await settle(app, w, h)
        (art,) = screen.graphics.values()
        assert art.method == "iterm" and art.x > w // 2
        assert abs(art.width * 8 * 1.5 - art.height * 20) <= 10
        assert "Chapter III" in screen.text() and "A lantern shines" in screen.text()
        assert all(cells(row) <= w for row in screen.text().splitlines())
        for line in screen.lines[art.y : art.y + art.height]:
            assert all(piece.x + piece.width <= art.x for piece in line)
        assert "Enter resume" in screen.text().splitlines()[-1]
