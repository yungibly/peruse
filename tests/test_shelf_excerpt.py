"""The library can show the last passage without opening a book."""

import asyncio
from types import SimpleNamespace

import pytest

from peruse import formats
from peruse.app import App
from peruse.layout import Row, cells
from peruse.library import Library
from peruse.model import Position
from peruse.shelf import Shelf


@pytest.mark.asyncio
async def test_shelf_previews_the_current_place_then_the_persisted_passage(tmp_path, monkeypatch):
    book = tmp_path / "travel.md"
    book.write_text(
        "# The journey\n\nThe road stretched ahead.\n\n## Chapter II\n\n"
        "Earlier. A lantern shines in the distance. " + "The rain has stopped. " * 60,
        encoding="utf8",
    )
    home = tmp_path / "state"
    with Library(home) as db:
        app = App(db)
        try:
            app.start(book)
            while app.jobs:
                await asyncio.gather(*app.jobs)
            reader = app.reader
            item = reader.item
            assert db.excerpt(item.id) is None
            assert app.shelf.preview(item)[1] == "The road stretched ahead."
            assert db.excerpt(item.id) is None
            reader.move_to(Position(0, 3, 9))
            app.handle("tab")
            while app.jobs:
                await asyncio.gather(*app.jobs)
            live = app.draw(80, 24).text()
            assert "A lantern shines" in live and "Earlier." not in live
            chapter, passage = db.excerpt(item.id)
            assert chapter == "Chapter II" and chapter in live
            assert passage.startswith("A lantern shines") and len(passage) <= 320
        finally:
            await app.shutdown()

    def unexpected_open(*args):
        pytest.fail("Viewing library entries must not open the books")

    monkeypatch.setattr(formats, "open_book", unexpected_open)
    with Library(home) as db:
        app = App(db)
        try:
            app.shelf.show()
            assert app.reader is None
            assert app.draw(80, 24).text() == live
            narrow = app.draw(22, 9).text()
            assert "lantern" not in narrow
            assert all(cells(row) <= 22 for row in narrow.splitlines())
            assert app.draw(80, 24).text() == live
            app.handle("x")
            assert "lantern" not in app.draw(80, 24).text()
        finally:
            await app.shutdown()


def test_excerpts_follow_book_identity_and_clear_on_reset_or_replacement(tmp_path):
    path = tmp_path / "journey.md"
    path.write_text("# The journey\n\nThe rain stopped.", encoding="utf8")
    with Library(tmp_path / "state") as db:
        item = db.add(path)
        excerpt = ("Chapter II", "The rain stopped.")
        db.save(item.id, Position(0, 1), 0.2, excerpt=excerpt)
        moved = path.rename(tmp_path / "renamed.md")
        assert db.add(moved).id == item.id
        assert db.excerpt(item.id) == excerpt
        db.set_status([item.id], "new")
        assert db.excerpt(item.id) is None
        db.save(item.id, Position(), 0, excerpt=excerpt)
        moved.write_text("# Another book", encoding="utf8")
        db.add(moved)
        assert db.excerpt(item.id) is None
        db.save(item.id, Position(), 0, excerpt=excerpt)
        db.remove(item.id)
        assert db.excerpt(item.id) is None
        db.save(item.id, Position(), 0, excerpt=excerpt)  # A late autosave cannot resurrect it.
        assert db.excerpt(item.id) is None


def test_lazy_page_excerpt_only_uses_already_rendered_rows():
    reader = SimpleNamespace(
        book=SimpleNamespace(sections=object(), page=True),
        resume_pos=Position(4),
        picture=None,
        rows=[Row(Position(4), "A lantern"), Row(Position(5), "Next page")],
    )
    assert Shelf.excerpt(reader) == ("Page 5", "A lantern")
    reader.resume_pos = Position(4, 1)
    assert Shelf.excerpt(reader) is None
    reader.resume_pos = Position(5)
    assert Shelf.excerpt(reader) is None
    reader.rows = []
    assert Shelf.excerpt(reader) is None
