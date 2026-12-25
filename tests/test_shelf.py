"""End-to-end shelf interactions with real files, mouse targets and a local database."""

import asyncio

import pytest
import pytest_asyncio

from peruse.app import App
from peruse.layout import cells
from peruse.library import Library
from peruse.model import Metadata, Position


@pytest_asyncio.fixture
async def app(tmp_path):
    with Library(tmp_path / "state") as db:
        app = App(db)
        app.shelf.folder = tmp_path
        try:
            yield app
        finally:
            await app.shutdown()


def book(path, title):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {title}\n\nA quiet winter morning.", encoding="utf8")
    return path


def draw(app):
    return app.draw(80, 24).text()


def press(app, *keys):
    for key in keys:
        app.handle(key)
        screen = draw(app)
    return screen


def click(app, text, *, right=False):
    screen = app.draw(80, 24)
    row, piece = next((y, p) for y, line in enumerate(screen.lines) for p in line if text in p.text)
    app.click(screen.clicked(row, piece.x), right=right)
    return draw(app)


async def settle(app):
    while app.jobs:
        await asyncio.gather(*app.jobs)
    return draw(app)


@pytest.mark.asyncio
async def test_picker_paste_natural_order_back_and_visible_tracking(app, tmp_path):
    root = tmp_path / "Fall reading"
    folder = root / "Books"
    first = book(folder / "2.md", "Tales 2")
    book(folder / "10.md", "Tales 10")
    book(folder / ".hidden.md", "Hidden")
    book(folder / ".cache" / "info.md", "Hidden folder")
    book(root / "Other" / "excluded.md", "Elsewhere")
    app.start()
    press(app, "o", "g")
    app.handle("paste", str(root))
    assert "add folder" in press(app, "enter")
    click(app, "Books/")
    assert app.panel.current() == first
    assert ".hidden.md" not in draw(app)
    assert ".hidden.md" in press(app, ".")
    press(app, ".", "left")
    assert app.panel.current() == folder
    click(app, "Books/", right=True)
    click(app, "Add and track")
    press(app, "down", "enter")
    await settle(app)
    assert app.db.roots() == [folder]
    assert [b.meta.title for b in app.db.items()] == ["Tales 2", "Tales 10"]
    assert "Tracking Books" in app.notify
    press(app, "R", "D", "down", "enter")
    assert app.panel.tag == "folders" and not app.panel.entries and not app.db.roots()
    assert len(app.db.items()) == 2
    assert "add folder" in press(app, "o")
    app.handle("paste", str(folder))
    assert app.panel.current() == first
    press(app, ".")
    click(app, ".hidden.md", right=True)
    click(app, "without reading")
    await settle(app)
    assert app.db.items()[0].meta.title == "Hidden" and not app.reader


@pytest.mark.asyncio
async def test_rapid_refresh_and_untrack_during_background_scan(app, tmp_path):
    root = tmp_path / "Books"
    book(root / "story.md", "Story")
    app.db.scan([root])
    app.start()
    assert app.shelf.pending
    press(app, "r", "R", "D", "down", "enter")
    book(root / "new.md", "New story")
    await settle(app)
    assert not app.db.roots() and len(app.db.items()) == 1
    assert not app.shelf.pending and app.notify == "Library up to date"


@pytest.mark.asyncio
async def test_relocate_offline_folder_during_background_scan(app, tmp_path):
    root = tmp_path / "Reading"
    original = book(root / "stories" / "novel.md", "Winter")
    app.db.scan([root])
    item = app.db.find(original)
    app.db.save(item.id, Position(0, 1), 0.4, 180)
    app.db.set_shelf(item.id, "Fiction")
    mark = app.db.annotate(item.id, "bookmark", Position(0, 1))
    renamed = root.rename(tmp_path / "New reading")
    app.start()
    assert "Offline" in press(app, "R") and "m relocate" in draw(app)
    press(app, "m")
    app.handle("paste", str(renamed))
    press(app, "enter")
    await settle(app)
    assert app.db.roots() == [renamed] and app.panel.tag == "shelf"
    record = app.db.get(item.id)
    assert not record.missing and record.path == renamed / "stories" / original.name
    assert record.pos == Position(0, 1) and record.seconds == 180
    assert app.db.annotations(item.id) == [mark] and app.db.shelves(item.id) == ["Fiction"]


@pytest.mark.asyncio
async def test_standalone_book_missing_on_start_and_available_after_refresh(app, tmp_path):
    path = book(tmp_path / "read.md", "A story")
    item = app.db.add(path)
    hidden = path.rename(tmp_path / "temporarily away")
    app.start()
    assert "Missing" in await settle(app)
    assert app.db.get(item.id).missing and not app.db.roots()
    hidden.rename(path)
    press(app, "r")
    assert "Missing" not in await settle(app)
    assert not app.db.get(item.id).missing


@pytest.mark.asyncio
async def test_locating_one_book_rejects_a_mismatch_and_resumes_the_original(app, tmp_path):
    item = app.db.add(book(tmp_path / "Books" / "old.md", "Winter"))
    app.db.save(item.id, Position(0, 1), 0.25)
    mark = app.db.annotate(item.id, "bookmark", Position(0, 1))
    other = book(tmp_path / "New folder" / "other.md", "Spring")
    moved = item.path.rename(other.with_name("original.md"))
    app.start()
    await settle(app)
    assert "Locate missing book" in press(app, "enter")
    app.handle("paste", str(other))
    press(app, "enter")
    assert "differs from the original" in await settle(app)
    assert app.db.get(item.id).missing and not app.db.find(other)
    press(app, "escape", "enter")
    app.handle("paste", str(moved))
    press(app, "enter")
    await settle(app)
    assert app.reader.item.id == item.id and app.reader.item.path == moved
    assert app.db.annotations(item.id) == [mark]


@pytest.mark.asyncio
async def test_interactive_scopes_search_and_mouse_actions(app, tmp_path):
    first, second, third = [
        app.db.add(book(tmp_path / name, title), Metadata(title, author, series=series))
        for name, title, author, series in [
            ("West/one.md", "The River", "A. Writer", "Travels"),
            ("West/two.md", "Island", "A. Writer", "Travels"),
            ("East/tale.txt", "The Road", "B. Writer", ""),
        ]
    ]
    app.start()
    click(app, "The River", right=True)
    assert app.panel.tag == "actions"
    press(app, "*")
    assert app.db.get(first.id).favorite and not app.db.get(third.id).favorite
    for field, value, ids in (
        ("author", "A. Writer", {first.id, second.id}),
        ("series", "Travels", {first.id, second.id}),
        ("format", "TXT", {third.id}),
        ("folder", "West", {first.id, second.id}),
    ):
        press(app, "f")
        click(app, "By " + field)
        click(app, value)
        assert {e.value.id for e in app.panel.entries} == ids
        press(app, "escape")
    app.handle("paste", "river")
    assert app.panel.current().id == first.id and len(app.panel.entries) == 1
    press(app, "tab", "X", "F")
    assert [b.id for b in app.db.items(filter="finished")] == [first.id]
    press(app, "escape")
    app.handle("paste", "no chance of this matching")
    empty = draw(app)
    assert "No matching books" in empty and "Enter read" not in empty
    press(app, "escape", "f")
    click(app, "Missing")
    assert "All books are available" in draw(app) and "reset" in draw(app)


@pytest.mark.asyncio
async def test_batch_favorites_shelving_and_removal_are_scoped(app, tmp_path):
    for title in ["Amber", "Blue", "Green", "Red"]:
        app.db.add(book(tmp_path / f"{title}.md", title))
    app.start()
    click(app, "Red", right=True)
    click(app, "Select for group")
    click(app, "Blue")
    assert "2 selected" in draw(app)
    press(app, "S", "enter", *"Colors", "enter")
    assert {b.meta.title for b in app.db.items(shelf="Colors")} == {"Red", "Blue"}
    press(app, "f", "end", "enter", "X", "*")
    assert len(app.db.items(filter="favorites")) == 2
    press(app, "X", "e", "F")
    assert len(app.db.items(filter="finished")) == 2
    press(app, "S", "r", "c-u", *"Pigments", "enter")
    assert app.db.shelves() == ["Pigments"] and "Pigments" in app.panel.title
    press(app, "S", "D", "down", "enter")
    assert not app.db.shelves() and len(app.panel.entries) == 4
    press(app, "f", "down", "down", "down", "enter", "X", "D")
    assert "Forget 2 books" in draw(app)
    press(app, "enter")
    assert len(app.db.items()) == 4
    press(app, "D", "down", "enter")
    assert len(app.db.items()) == 2 and len(list(tmp_path.glob("*.md"))) == 4


@pytest.mark.asyncio
async def test_shelf_name_conflict_is_atomic_and_notes_survive(app, tmp_path):
    item = app.db.add(book(tmp_path / "book.md", "A book"))
    app.db.set_shelf(item.id, "Rain")
    app.db.set_shelf(item.id, "Snow")
    mark = app.db.annotate(item.id, "bookmark", Position())
    with pytest.raises(ValueError):
        app.db.rename_shelf("Rain", "snow")
    assert app.db.shelves() == ["Rain", "Snow"]
    assert app.db.rename_shelf("Rain", "  RAIN  ") == "RAIN"
    app.db.remove_shelf("Rain")
    assert app.db.memberships() == {"Snow": {item.id}}
    assert app.db.annotations(item.id) == [mark]


@pytest.mark.asyncio
async def test_layout_remembers_its_viewport_across_resizes(app, tmp_path):
    for i in range(35):
        app.db.add(book(tmp_path / f"{i}.md", f"清風 {i}"))
    app.start()
    before = press(app, *(["down"] * 9))
    item = app.panel.current()
    for width, height in [(20, 6), (40, 12), (64, 20), (124, 36)]:
        text = app.draw(width, height).text()
        assert "?" in text and item.meta.title in text
        assert all(cells(row) <= width for row in text.splitlines())
    assert draw(app) == before
    assert app.panel.current().id == item.id


@pytest.mark.asyncio
async def test_mark_unread_retires_current_copy_and_preserves_bookmarks(app, tmp_path):
    item = app.db.add(book(tmp_path / "novel.md", "Winter"))
    app.db.save(item.id, Position(0, 1), 0.4, 180)
    note = app.db.annotate(item.id, "bookmark", Position(0, 1))
    app.start(item.path)
    await settle(app)
    press(app, "tab", "e")
    click(app, "Mark unread")
    press(app, "enter")
    assert app.reader and app.db.get(item.id).status == "reading"
    press(app, "e")
    click(app, "Mark unread")
    press(app, "down", "enter")
    record = app.db.get(item.id)
    assert app.reader is None and record.status == "new"
    assert record.pos == Position() and record.seconds >= 180
    assert app.db.annotations(item.id) == [note]


@pytest.mark.asyncio
async def test_duplicate_editions_are_distinguishable_on_shelf_and_switcher(app, tmp_path):
    for name in ["raven.txt", "raven.md", "prose.md", "West/copy.md", "East/copy.md"]:
        path = book(tmp_path / name, "The Raven")
        app.db.add(path, Metadata("The Raven", "Edgar Allan Poe"))
    current = book(tmp_path / "single.md", "A lone title")
    app.start(current)
    await settle(app)
    press(app, "tab")
    await settle(app)
    for kind in ("shelf", "switch"):
        assert app.panel.tag == kind
        rows = draw(app).splitlines()
        editions = [row for row in rows if "The Raven" in row]
        assert len(editions) == 5
        assert all("Edgar Allan Poe" in row for row in editions)
        for label in ("TXT", "raven.md", "prose.md", "West", "East"):
            assert sum(label in row for row in editions) == 1
        for row in rows:
            if "A lone title" in row:
                assert "MD" not in row
        assert "TXT" in app.draw(26, 14).text()
        if kind == "shelf":
            press(app, "tab", "c-p")
