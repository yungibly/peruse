"""Exercise actual SQLite databases in temporary homes with a tiny fake importer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from itertools import count
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from peruse import library
from peruse.library import Library, Progress, Scan
from peruse.model import Block, Book, BookError, Metadata, Position, Section


@pytest.fixture
def imports(monkeypatch):
    calls = []

    def metadata(path):
        calls.append(path)
        title = path.read_text(encoding="utf-8")
        if not title:
            raise BookError("Empty book")
        return Metadata(title, "M. Reader")

    monkeypatch.setattr(library, "_supported", lambda p: p.suffix.lower() == ".txt")
    monkeypatch.setattr(library, "_metadata", metadata)
    return calls


@pytest.fixture
def shelf(tmp_path, imports):
    with Library(tmp_path / "peruse") as lib:
        yield lib


def book(path: Path, text: str = "A book") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_storage_location(tmp_path, monkeypatch):
    monkeypatch.delenv("PERUSE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", "relative/path")
    with Library() as default:
        assert default.home == tmp_path / ".local/share/peruse"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "custom"))
    with Library() as xdg:
        assert xdg.home == tmp_path / "custom/peruse"
    monkeypatch.setenv("PERUSE_HOME", "~/mine")
    with Library() as overridden:
        assert overridden.home == tmp_path / "mine"
        assert (overridden.home / "library.sqlite3").is_file()


def test_resume_persistence_and_completion(tmp_path, imports):
    path = book(tmp_path / "read.txt")
    pos = Position(10, 20, 30)
    with Library(tmp_path) as lib:
        item = lib.add(path)
        assert item.status == "new"
        assert lib.recent() is None
        lib.mark_opened(item.id)
        assert lib.recent().status == "reading"
        lib.save(item.id, pos, 0.6, 5)
        lib.save(item.id, pos, 0.6, 2.5)
        lib.set_favorite(item.id, True)
        lib.set_setting("appearance", {"width": 72, "dark": False})
        lib.set_setting("zero", 0)
    with Library(tmp_path) as lib:
        assert lib.setting("appearance") == {"width": 72, "dark": False}
        assert lib.setting("zero", 10) == 0
        assert lib.setting("absent", 12) == 12
        saved = lib.find(path)
        assert saved == lib.recent()
        assert saved.favorite and saved.progress == 0.6 and saved.seconds == 7.5
        assert saved.pos == pos and saved.opened > 0
        lib.save(saved.id, pos, 1)
        assert lib.get(item.id).status == "finished"
        lib.mark_opened(item.id)
        lib.save(item.id, Position(1), 0.2, -1)
        completed = lib.recent()
        assert completed.status == "finished" and completed.progress == 1
        assert completed.pos == Position(1)
        lib.set_status(item.id, "reading")
        assert lib.get(item.id).progress == 0.2
        lib.save(item.id, pos, 0.4)
        assert lib.get(item.id).progress == 0.4
        lib.set_status(item.id, "new")
        reset = lib.get(item.id)
        assert reset.pos == Position() and reset.progress == 0 and reset.seconds == 7.5
        assert lib.recent() is None
        assert imports == [path]


def test_multifield_search_and_sort(shelf, tmp_path):
    later = shelf.add(
        book(tmp_path / "north" / "blue.txt"),
        Metadata("A tale 10", "Zoë García", series="Voyages", number="10"),
    )
    first = shelf.add(
        book(tmp_path / "red.txt"),
        Metadata("A tale 2", "Bücher", series="Voyages", number="2"),
    )
    lone = shelf.add(book(tmp_path / "silent.txt"), Metadata("100%"))
    shelf.set_status(first.id, "finished")
    shelf.set_favorite(first.id, True)
    shelf.save(later.id, Position(), 0.7)

    def ids(**kw):
        return [i.id for i in shelf.items(**kw)]

    assert ids(query="Garcia north VOYages tale Zoë") == [later.id]
    assert ids(query="BÜCHER") == [first.id]
    assert ids(query="%") == [lone.id]
    assert ids(query="' OR 1=1") == []
    assert ids(sort="title") == [lone.id, first.id, later.id]
    assert ids(sort="series") == ids(sort="author") == [first.id, later.id, lone.id]
    assert ids(sort="progress") == [first.id, later.id, lone.id]
    assert ids(sort="recent")[0] == later.id
    assert ids(sort="added") == [lone.id, first.id, later.id]
    assert ids(filter="favorites") == ids(filter="finished") == [first.id]
    assert ids(filter="reading") == [later.id]
    assert ids(filter="new") == [lone.id]
    with pytest.raises(ValueError):
        shelf.items(filter="invalid")


def test_large_shelf_search_unicode_isolation_and_external_updates(shelf, tmp_path, imports):
    folder = tmp_path / "日本語 – Editions"
    for i in range(300):
        book(folder / f"note-{i}.txt", f"Volume {i}")
    special = book(folder / "月🌙.txt", "Straße Café ΕΛΛΑΔΑ 물결")
    assert shelf.scan([folder]) == Scan(added=301)
    ordered = shelf.items(sort="title")
    assert len(ordered) == 301 and ordered[-1].meta.title == "Volume 299"
    result = shelf.items("strasse Cafe\u0301 ελλαδα 日本語 月🌙 물결", sort="title")
    assert len(result) == 1 and result[0].path == special
    result[0].meta.title = "Edited by the caller"
    assert shelf.items("cafe", sort="title")[0].meta.title.startswith("Straße")
    assert [b.meta.title for b in shelf.items("volume note-29", sort="title")] == [
        f"Volume {n}" for n in (29, *range(290, 300))
    ]
    shelf.set_favorite(result[0].id, True)
    assert next(i for i in shelf.items(sort="title") if i.path == special).favorite
    with Library(shelf.home) as other:
        other.set_status(result[0].id, "finished")
        other.add(book(folder / "new.txt", "A new arrival"))
    updated = shelf.items(sort="title")
    assert len(updated) == 302 and updated[0].meta.title == "A new arrival"
    assert next(i for i in updated if i.path == special).status == "finished"
    assert len(imports) == 302


def test_named_shelves_persist_and_combine_with_search(shelf, tmp_path):
    first = shelf.add(book(tmp_path / "one.txt", "Indigo Bridge"))
    second = shelf.add(book(tmp_path / "two.txt", "Orchard"))
    third = shelf.add(book(tmp_path / "three.txt", "Indigo Sky"))
    shelf.set_shelf(first.id, "  Café   10 ")
    shelf.set_shelf(first.id, "Cafe\u0301 10")
    shelf.set_shelf(first.id, "Café 2")
    shelf.set_shelf(second.id, "CAFÉ 10")
    shelf.set_shelf(third.id, "Japanese 日本語")
    shelf.set_favorite(second.id, True)
    assert shelf.shelves() == ["Café 2", "Café 10", "Japanese 日本語"]
    assert shelf.shelves(first.id) == ["Café 2", "Café 10"]
    assert shelf.shelves(second.id) == ["Café 10"]
    assert [b.id for b in shelf.items("indigo", shelf="café 10")] == [first.id]
    assert [b.id for b in shelf.items(filter="favorites", shelf="Café 10")] == [second.id]
    assert shelf.items(shelf="nonexistent") == []
    with pytest.raises(ValueError):
        shelf.set_shelf(first.id, " \t ")
    with Library(shelf.home) as reopened:
        assert [b.id for b in reopened.items(sort="title", shelf="Café 10")] == [
            first.id,
            second.id,
        ]
        reopened.set_shelf(first.id, "café 10", False)
        assert reopened.shelves(first.id) == ["Café 2"]
        assert reopened.shelves(second.id) == ["Café 10"]
        reopened.set_shelf(second.id, "café 10", False)
        assert reopened.shelves() == ["Café 2", "Japanese 日本語"]
        assert len(reopened.items()) == 3


def test_shelves_follow_moves_and_drop_empty_memberships(shelf, tmp_path):
    first = shelf.add(book(tmp_path / "one.txt", "One"))
    second = shelf.add(book(tmp_path / "two.txt", "Two"))
    shelf.set_shelf(first.id, "Read next")
    shelf.set_shelf(second.id, "Read next")
    moved = first.path.rename(tmp_path / "renamed.txt")
    assert shelf.scan([moved]) == Scan(moved=1)
    assert shelf.shelves(shelf.find(moved).id) == ["Read next"]
    shelf.remove(second.id)
    assert [b.id for b in shelf.items(shelf="Read next")] == [first.id]
    moved.rename(tmp_path / "temporarily away")
    shelf.scan()
    assert shelf.shelves() == ["Read next"]
    assert shelf.prune() == 1 and shelf.shelves() == []


def test_incremental_scan_and_corrupt_book(shelf, tmp_path, imports):
    folder = tmp_path / "folder"
    one = book(folder / "chapter.txt", "Original")
    two = book(folder / "nested" / "second.TXT", "Second")
    other = book(tmp_path / "standalone.txt", "Loose")
    book(folder / "junk.xml")
    assert shelf.scan([folder, one, other]) == Scan(added=3)
    assert shelf.roots() == [folder]
    assert shelf.scan() == Scan()
    assert imports == [one, two, other]
    one.write_text("A revised title")
    other.write_text("A revised loose title")
    book(folder / "nested" / "bad.txt", "")
    book(folder / "nested" / "new.txt", "New")
    report = shelf.scan()
    assert report.added == 1 and report.updated == 2
    assert len(report.errors) == 1 and "bad.txt" in report.errors[0]
    assert imports.count(two) == 1
    assert shelf.find(one).meta.title == "A revised title"
    assert shelf.items("original") == []


def test_scan_skips_artwork_but_explicit_imports_work(tmp_path, monkeypatch):
    from peruse.formats.doc_images import IMAGES

    folder = tmp_path / "collection"
    book(folder / "reading.md")
    book(folder / "comic.cbz")
    for ext in IMAGES | {".svg"}:
        book(folder / "art" / ("COVER" + ext.upper()))
    monkeypatch.setattr(library, "_metadata", lambda path: Metadata(path.stem))
    with Library(tmp_path) as lib:
        assert lib.scan([folder]) == Scan(added=2)
        assert {i.path.suffix for i in lib.items()} == {".md", ".cbz"}
        assert lib.scan([folder / "art/COVER.SVG"]) == Scan(added=1)
        image = lib.add(folder / "art/COVER.JPG")
        assert lib.scan() == Scan() and len(lib.items()) == 4
        assert lib.get(image.id) == image


def test_move_and_distinct_copies_keep_history(shelf, tmp_path):
    folder = tmp_path / "collection"
    original = book(folder / "old.txt")
    assert shelf.scan([folder]) == Scan(added=1)
    item = shelf.find(original)
    shelf.save(item.id, Position(4, 3, 2), 0.4, 60)
    shelf.set_favorite(item.id, True)
    mark = shelf.annotate(item.id, "bookmark", Position(4))
    copy = book(folder / "duplicate.txt")
    assert shelf.scan() == Scan(added=1)
    assert shelf.find(copy).id != item.id
    renamed = original.rename(folder / "renamed.txt")
    assert shelf.scan() == Scan(moved=1)
    found = shelf.find(renamed)
    assert shelf.find(original) is None
    assert found.id == item.id and found.added == item.added
    assert found.pos == Position(4, 3, 2) and found.seconds == 60
    assert found.favorite and shelf.annotations(found.id) == [mark]
    dest = renamed.rename(tmp_path / "elsewhere.txt")
    assert shelf.scan().missing == 1
    assert shelf.items(filter="missing")[0].id == item.id
    assert not shelf.add(dest).missing
    assert shelf.find(dest).id == item.id
    assert shelf.items("renamed") == []


@pytest.mark.parametrize("destination", ["a-first.txt", "z-last.txt"])
def test_rename_with_new_book_at_old_path(shelf, tmp_path, destination):
    folder = tmp_path / "collection"
    path = book(folder / "current.txt", "Original")
    shelf.scan([folder])
    item = shelf.find(path)
    shelf.set_shelf(item.id, "Remember")
    shelf.save(item.id, Position(8), 0.5, 90)
    note = shelf.annotate(item.id, "note", Position(8), note="Keep with original")
    moved = path.rename(folder / destination)
    book(path, "Replacement")
    assert shelf.scan() == Scan(added=1, moved=1)
    assert shelf.find(moved).id == item.id
    assert shelf.find(moved).pos == Position(8)
    assert shelf.annotations(item.id) == [note]
    assert shelf.items(shelf="Remember") == [shelf.find(moved)]
    replacement = shelf.find(path)
    assert replacement.meta.title == "Replacement"
    assert replacement.status == "new" and replacement.seconds == 0
    assert not shelf.annotations(replacement.id) and not shelf.shelves(replacement.id)


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("first", ["resume", "direct", "refresh"])
def test_reused_filename_keeps_the_right_history_before_a_rescan(shelf, tmp_path, tracked, first):
    path = book(tmp_path / "books" / "current.txt", "Original")
    shelf.scan([path.parent if tracked else path])
    original = shelf.find(path)
    shelf.save(original.id, Position(2), 0.5, 20)
    shelf.set_favorite(original.id, True)
    shelf.set_shelf(original.id, "Remember")
    note = shelf.annotate(original.id, "note", Position(2), note="An original thought")
    destination = path.parent / "new" if tracked else path.parent
    destination.mkdir(exist_ok=True)
    renamed = path.rename(destination / "renamed.txt")
    book(path, "New edition")
    if first == "resume":
        assert shelf.recent().path == renamed
    elif first == "direct":
        opened = shelf.add(path, Metadata("New edition"))
        assert opened.id != original.id and not opened.opened
    else:
        shelf.scan()
    found = shelf.resolve(original.id)
    assert found.path == renamed and found.pos == Position(2)
    assert found.favorite and found.seconds == 20 and found.meta.title == "Original"
    assert shelf.annotations(found.id) == [note] and shelf.shelves(found.id) == ["Remember"]
    replacement = shelf.add(path)
    assert replacement.status == "new" and not replacement.favorite
    assert not shelf.annotations(replacement.id) and not shelf.shelves(replacement.id)
    assert shelf.recent().id == found.id and len(shelf.items()) == 2


def test_changed_in_place_keeps_progress_and_skips_known_and_excluded_copies(shelf, tmp_path):
    folder = tmp_path / "books"
    original = book(folder / "current.txt", "Original")
    copy = book(folder / "known.txt", "Original")
    excluded = book(folder / "excluded.txt", "Original")
    shelf.scan([folder])
    item = shelf.find(original)
    shelf.remove(shelf.find(excluded).id)
    shelf.save(item.id, Position(1), 0.25)
    book(original, "Edited in place")
    assert shelf.recent().path == original
    updated = shelf.add(original)
    assert updated.id == item.id and updated.pos == Position(1)
    assert updated.meta.title == "Edited in place"
    assert not shelf.find(excluded) and not shelf.find(copy).opened
    assert len(shelf.items()) == 2


def test_resume_follows_a_rename_without_importing_nearby_books(shelf, tmp_path):
    assert not shelf.has_sources()
    item = shelf.add(book(tmp_path / "books" / "original.txt", "New book"))
    assert shelf.has_sources() and not shelf.roots()
    shelf.mark_opened(item.id)
    other = book(item.path.parent / "other.txt", "Old book")
    renamed = item.path.rename(item.path.parent / "renamed.txt")
    assert shelf.recent().path == renamed and not shelf.find(other)
    renamed.unlink()
    assert shelf.recent() is None and shelf.get(item.id).missing
    book(renamed, "New book")
    assert shelf.recent().id == item.id and not shelf.get(item.id).missing


def test_refresh_reconciles_loose_books_in_one_pass(shelf, tmp_path, monkeypatch):
    folder = tmp_path / "books"
    items = [shelf.add(book(folder / f"{i}.txt", f"Volume {i}")) for i in range(4)]
    for i, item in enumerate(items):
        item.path.rename(folder / f"new-{i}.txt")
    book(folder / "other.txt", "Volume 5")
    visited = []
    iterdir = Path.iterdir

    def record(path):
        visited.append(path)
        return iterdir(path)

    monkeypatch.setattr(Path, "iterdir", record)
    assert shelf.scan() == Scan(moved=4)
    assert visited == [folder] and len(shelf.items()) == 4
    for i, item in enumerate(items):
        assert shelf.get(item.id).path.name == f"new-{i}.txt"


def test_import_progress_is_incremental(shelf, tmp_path, monkeypatch):
    folder = tmp_path / "books"
    for i in range(4):
        book(folder / f"volume-{i}.txt", f"Volume {i}")
    clock = SimpleNamespace(monotonic=count().__next__, time=library.time.time)
    monkeypatch.setattr(library, "time", clock)
    reports = []
    result = shelf.scan([folder], progress=lambda n, added: reports.append((n, added)))
    assert result == Scan(added=4)
    assert reports == [(i, i) for i in range(4)]


def test_missing_reappearance_and_prune(shelf, tmp_path):
    old = shelf.add(book(tmp_path / "old.txt", "old"))
    new = shelf.add(book(tmp_path / "new.txt", "new"))
    shelf.mark_opened(old.id)
    shelf.mark_opened(new.id)
    shelf.annotate(new.id, "note", Position(2), note="Don't lose me")
    assert shelf.recent() == shelf.get(new.id)
    moved = new.path.rename(tmp_path / "away")
    assert shelf.recent() == shelf.get(old.id)
    assert shelf.scan() == Scan(missing=1)
    moved.rename(new.path)
    assert shelf.recent().id == new.id and not shelf.recent().missing
    assert shelf.prune() == 0
    assert shelf.annotations(new.id)[0].note == "Don't lose me"
    new.path.rename(moved)
    assert shelf.prune() == 1
    assert shelf.get(new.id) is None and not shelf.annotations()
    assert old.path.is_file() and moved.is_file()


def test_remove_and_untrack_leave_files_intact(shelf, tmp_path):
    folder = tmp_path / "folder"
    path = book(folder / "book.txt")
    shelf.scan([folder])
    item = shelf.find(path)
    shelf.remove(item.id)
    assert shelf.scan() == Scan() and not shelf.items()
    assert path.read_text() == "A book"
    restored = shelf.add(path)
    assert restored.id != item.id
    assert shelf.scan() == Scan() and shelf.items() == [restored]
    shelf.untrack(folder)
    book(folder / "another.txt")
    assert shelf.roots() == []
    assert shelf.scan() == Scan() and shelf.items() == [restored]


def test_symlink_import_and_remove_respect_the_original(shelf, tmp_path):
    actual = book(tmp_path / "outside.txt")
    folder = tmp_path / "folder"
    folder.mkdir()
    link = folder / "alias.txt"
    try:
        link.symlink_to(actual)
    except OSError:
        pytest.skip("Symlinks unavailable")
    assert shelf.scan([folder, actual]) == Scan(added=1)
    assert shelf.find(link) == shelf.find(actual)
    shelf.remove(shelf.find(link).id)
    assert shelf.scan() == Scan() and not shelf.items()
    assert link.is_symlink() and actual.read_text() == "A book"
    assert shelf.scan([link]) == Scan(added=1)


def test_prune_keeps_files_during_permission_errors(shelf, tmp_path, monkeypatch):
    item = shelf.add(book(tmp_path / "private.txt"))
    original_stat = Path.stat

    def blocked(path, *args, **kwargs):
        if path == item.path:
            raise PermissionError
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", blocked)
    assert shelf.prune() == 0
    assert shelf.get(item.id) == item


def test_annotation_order_edit_export_and_delete(shelf, tmp_path):
    first = shelf.add(book(tmp_path / "one.txt", "First"))
    second = shelf.add(book(tmp_path / "two.txt", "Second"))
    end = shelf.annotate(first.id, "note", Position(1), note="End", chapter="Epilogue")
    mark = shelf.annotate(first.id, "bookmark", Position())
    quote = shelf.annotate(
        first.id, "highlight", Position(0, 7, 3), "Some *text*\n<script>", "Brief"
    )
    shelf.annotate(second.id, "note", Position(), note="Second note")
    assert shelf.annotations(first.id) == [mark, quote, end]
    shelf.edit_annotation(quote.id, "A new insight")
    shelf.delete_annotation(mark.id)
    result = shelf.export(first.id)
    assert result.startswith("# First\n") and "*M. Reader*" in result
    assert "> Some \\*text\\*\n> \\<script\\>" in result
    assert "A new insight" in result and "Brief" not in result
    assert "Section 1, block 8, character 4" in result
    assert "Second note" not in result and "Bookmark" not in result
    assert result.index("Highlight") < result.index("## Epilogue")
    assert "Second note" in shelf.export()
    shelf.remove(first.id)
    assert not shelf.annotations(first.id) and len(shelf.annotations()) == 1


def test_export_groups_each_chapter_in_single_section(shelf, tmp_path):
    item = shelf.add(book(tmp_path / "book.txt"))
    for i, chapter in enumerate(("One", "One", "Two", "Two")):
        shelf.annotate(item.id, "note", Position(0, i), chapter=chapter, note=f"line {i}")
    shelf.annotate(item.id, "note", Position(1), chapter="Two", note="another section")
    result = shelf.export(item.id)
    assert result.count("## One") == 1 and result.count("## Two") == 2
    assert result.index("line 1") < result.index("## Two") < result.index("line 2")
    assert result.index("line 3") < result.rindex("## Two") < result.index("another section")


def test_scan_can_read_metadata_while_the_ui_saves(shelf, tmp_path, monkeypatch):
    item = shelf.add(book(tmp_path / "one.txt"))
    item.path.write_text("Revised title")
    started, resume = Event(), Event()

    def slow_import(path):
        started.set()
        assert resume.wait(5)
        return Metadata(path.read_text())

    monkeypatch.setattr(library, "_metadata", slow_import)
    with ThreadPoolExecutor(max_workers=1) as pool:
        scan = pool.submit(shelf.scan)
        try:
            assert started.wait(5)
            shelf.save(item.id, Position(3), 0.72, 42)
            assert shelf.items()[0].progress == 0.72
            note = shelf.annotate(item.id, "note", Position(3), note="Concurrent note")
        finally:
            resume.set()
        assert scan.result() == Scan(updated=1)
    refreshed = shelf.get(item.id)
    assert refreshed.meta.title == "Revised title"
    assert refreshed.pos == Position(3) and refreshed.seconds == 42
    assert shelf.annotations(item.id) == [note]


def test_another_instance_can_organize_the_current_book(shelf, tmp_path):
    item = shelf.add(book(tmp_path / "shared.txt"))
    shelf.mark_opened(item.id)
    with Library(shelf.home) as other:
        other.set_shelf(item.id, "Read next")
        other.set_favorite(item.id, True)
        other.save(item.id, Position(1), 0.1, 3)
        other.set_status(item.id, "finished")
        mark = other.annotate(item.id, "bookmark", Position(1))
        shelf.save(item.id, Position(2), 0.25, 7)
        current = other.items(shelf="Read next")[0]
        assert current.favorite and current.status == "finished" and current.seconds == 10
        assert current.pos == Position(2) and shelf.annotations(item.id) == [mark]
        other.set_status(item.id, "reading")
        assert shelf.get(item.id).progress == 0.25


def test_forgetting_during_refresh_cannot_resurrect_a_book(shelf, tmp_path, monkeypatch):
    folder = tmp_path / "collection"
    path = book(folder / "old.txt")
    shelf.scan([folder])
    old = shelf.find(path)
    shelf.set_shelf(old.id, "Temporary")
    path.write_text("Revised title")
    with Library(shelf.home) as other:

        def remove_while_importing(source):
            other.remove(old.id)
            return Metadata(source.read_text())

        with monkeypatch.context() as patch:
            patch.setattr(library, "_metadata", remove_while_importing)
            assert shelf.scan() == Scan()
        assert not shelf.items() and not shelf.shelves() and path.is_file()
        assert other.scan() == Scan()
        fresh = other.add(path)
        shelf.save(old.id, Position(8), 0.8, 60)
        assert old.id != fresh.id and other.get(fresh.id) == fresh


@pytest.mark.parametrize("close", [False, True])
def test_cancel_active_scan_keeps_imports_and_can_resume(shelf, tmp_path, monkeypatch, close):
    folder = tmp_path / "collection"
    first = book(folder / "a.txt", "Already done")
    second = book(folder / "b.txt", "In progress")
    started, resume = Event(), Event()

    def slow_import(path):
        if path == second:
            started.set()
            assert resume.wait(5)
        return Metadata(path.read_text())

    monkeypatch.setattr(library, "_metadata", slow_import)
    with ThreadPoolExecutor(max_workers=1) as pool:
        scan = pool.submit(shelf.scan, [folder])
        try:
            assert started.wait(5)
            if close:
                shelf.close()
            else:
                shelf.cancel_scan()
        finally:
            resume.set()
        assert scan.result() == Scan(added=1, cancelled=True)
    with Library(shelf.home) as reopened:
        lib = reopened if close else shelf
        assert [i.path for i in lib.items()] == [first]
        assert lib.scan() == Scan(added=1)
        assert lib.find(second).meta.title == "In progress"


def test_detect_changed_file_during_import(shelf, tmp_path, monkeypatch):
    path = book(tmp_path / "moving.txt")

    def changed(source):
        source.write_text("Changed while reading")
        return Metadata("Old title")

    monkeypatch.setattr(library, "_metadata", changed)
    result = shelf.scan([path])
    assert result.added == 0 and "changed during import" in result.errors[0]
    assert shelf.find(path) is None


def test_character_weighted_progress_roundtrips():
    sections = [
        Section("Short", [Block("🙂ab")]),
        Section("Empty", []),
        Section("Long", [Block("q" * 90), Block("tail")]),
    ]
    index = Progress(Book(Metadata("Book"), sections))
    assert index.fraction(Position(2)) == pytest.approx(0.05)
    for offset in range(101):
        pos = index.position(offset / 100)
        assert index.fraction(pos) == pytest.approx(offset / 100)
    assert index.position(-1) == Position()
    assert index.position(5) == Position(2, 1, 4)
    assert index.fraction(Position(99, 99, 99)) == 1


def test_lazy_page_progress_does_not_load_pages():
    class LazyPages:
        def __len__(self):
            return 501

        def __getitem__(self, page):
            pytest.fail(f"Progress must not extract page {page}")

    index = Progress(Book(Metadata("Comic"), LazyPages()))
    assert index.position(0.2) == Position(100)
    assert index.fraction(Position(250)) == 0.5
    assert index.position(1) == Position(500)
    single = Progress(Book(Metadata("Single"), [Section("Blank", [])]))
    assert single.position(1) == Position() and single.fraction(Position()) == 0
