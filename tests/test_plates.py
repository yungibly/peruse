"""Indexing illustrations never decodes a page or changes a source block."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from PIL import Image

from peruse import formats
from peruse.model import Block, Book, Metadata, Position, Section
from peruse.plates import Plate, plates


def unexpected(*args):
    pytest.fail("Indexing should not decode anything")


def test_plates_keep_reading_order_paths_and_first_positions():
    cover = Block("Cover", "image", image="Art/Front cover.png")
    chapters = [
        Section("Front", [cover, Block("Prelude")]),
        Section(
            "Book",
            [
                Block("Figure 1", "image", image="Maps/1.png"),
                Block("A map\nof the island", "caption"),
                Block("Old map", "image", image="Maps/1.png"),
                Block("Missing picture", "image"),
                Block("", "image", image="Diagrams/1.png"),
                Block("Text beside an illustration"),
                Block("Title", "image", image="Art/Front cover.png"),
                Block("Smaller island", "image", image="Maps/1-small.png"),
            ],
        ),
    ]
    book = Book(Metadata("Book"), chapters, image=unexpected, start=Position(1))
    assert plates(book) == [
        Plate("Art/Front cover.png", Position(), "Cover"),
        Plate("Maps/1.png", Position(1), "A map of the island"),
        Plate("Diagrams/1.png", Position(1, 4), "Illustration 3"),
        Plate("Maps/1-small.png", Position(1, 7), "Smaller island"),
    ]
    assert chapters[0].blocks[0] is cover and chapters[1].blocks[0].text == "Figure 1"


def test_skip_lazy_documents_and_books_without_an_image_loader():
    class Lazy:
        __getitem__ = __len__ = unexpected

    assert not plates(Book(Metadata("Comic"), Lazy(), image=unexpected, page=unexpected))
    assert not plates(Book(Metadata("Lazy"), Lazy(), image=unexpected))
    section = Section("Text", [Block("Missing", "image", image="x.jpg")])
    assert not plates(Book(Metadata("Text"), [section]))


def test_epub_indexes_the_cover_once_and_keeps_its_full_resolution(tmp_path):
    path = tmp_path / "plates.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "OPS/package.opf",
            """<package><manifest>
        <item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>
        <item id="cover" href="art/cover-th.png" properties="cover-image" media-type="image/png"/>
        <item id="full" href="art/cover.png" media-type="image/png"/>
        </manifest><spine><itemref idref="text"/></spine></package>""",
        )
        archive.writestr(
            "OPS/text.xhtml",
            '<img src="art/cover-th.png" alt="Cover"/><p>Text</p><img src="art/cover.png"/>',
        )
        for name, size in [("cover-th", (8, 12)), ("cover", (200, 300))]:
            stream = BytesIO()
            Image.new("RGB", size).save(stream, "PNG")
            archive.writestr(f"OPS/art/{name}.png", stream.getvalue())
    book = formats.open_book(path)
    try:
        assert book.image_aliases == {"OPS/art/cover-th.png": "OPS/art/cover.png"}
        (plate,) = plates(book)
        assert plate.pos == Position() and plate.caption == "Cover"
        assert plate.key == "OPS/art/cover-th.png"
        assert book.image(plate.key).size == (200, 300)
    finally:
        book.close()
