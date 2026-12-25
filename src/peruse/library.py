"""Peruse's local collection, reading history and annotations.

Only the database is managed here. Import, remove and prune never write to a
book. File inspection happens outside the SQLite lock so a background scan can
run alongside the reader. Progress and annotations refer to stable book IDs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Self

from .library_progress import Progress
from .model import BookError, Metadata, Position

__all__ = ["Annotation", "Item", "Library", "Progress", "Scan"]


@dataclass(frozen=True, slots=True)
class Item:
    id: int
    path: Path
    meta: Metadata
    added: float
    opened: float
    favorite: bool
    status: str
    progress: float
    pos: Position
    seconds: float
    missing: bool


@dataclass(frozen=True, slots=True)
class Annotation:
    id: int
    book_id: int
    kind: str
    pos: Position
    text: str
    note: str
    chapter: str
    created: float


@dataclass(slots=True)
class Scan:
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False


@dataclass(slots=True)
class _Listing:
    """One ordered shelf, reused while the reader types a search."""

    version: tuple[str, str, str | None, int, int]
    entries: list[tuple[Item, str]]

    def matches(self, terms: tuple[str, ...]) -> list[Item]:
        # Metadata is mutable, so never expose the cached instance.
        return [
            replace(item, meta=replace(item.meta))
            for item, searchable in self.entries
            if all(term in searchable for term in terms)
        ]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    size INTEGER NOT NULL,
    mtime INTEGER NOT NULL,
    digest BLOB NOT NULL,
    metadata TEXT NOT NULL,
    searchable TEXT NOT NULL,
    added REAL NOT NULL,
    opened REAL NOT NULL DEFAULT 0,
    favorite INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'reading', 'finished')),
    progress REAL NOT NULL DEFAULT 0,
    section INTEGER NOT NULL DEFAULT 0,
    block INTEGER NOT NULL DEFAULT 0,
    offset INTEGER NOT NULL DEFAULT 0,
    seconds REAL NOT NULL DEFAULT 0,
    missing INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS by_digest ON books(digest);
CREATE INDEX IF NOT EXISTS by_recent ON books(opened DESC);
CREATE TABLE IF NOT EXISTS page_views (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    state TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS clear_page_view AFTER UPDATE OF status, digest ON books
WHEN NEW.status='new' OR NEW.digest<>OLD.digest
BEGIN
    DELETE FROM page_views WHERE book_id=NEW.id;
END;
CREATE TABLE IF NOT EXISTS reading_excerpts (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    chapter TEXT NOT NULL,
    passage TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS clear_reading_excerpt AFTER UPDATE OF status, digest ON books
WHEN NEW.status='new' OR NEW.digest<>OLD.digest
BEGIN
    DELETE FROM reading_excerpts WHERE book_id=NEW.id;
END;
CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('bookmark', 'highlight', 'note')),
    section INTEGER NOT NULL,
    block INTEGER NOT NULL,
    offset INTEGER NOT NULL,
    text TEXT NOT NULL,
    note TEXT NOT NULL,
    chapter TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS by_location ON annotations(book_id, section, block, offset);
CREATE TABLE IF NOT EXISTS shelf_members (
    shelf TEXT NOT NULL,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    PRIMARY KEY(shelf, book_id)
);
CREATE INDEX IF NOT EXISTS by_book ON shelf_members(book_id);
CREATE TABLE IF NOT EXISTS roots (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ignored (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _home() -> Path:
    if override := os.getenv("PERUSE_HOME"):
        return Path(override).expanduser()
    data = Path(os.getenv("XDG_DATA_HOME", "")).expanduser()
    return (data if data.is_absolute() else Path.home() / ".local" / "share") / "peruse"


def _canonical(path: Path) -> Path:
    return Path(path).expanduser().resolve()


def _shelf_name(value: str) -> str:
    return unicodedata.normalize("NFC", " ".join(value.split()))


def _supported(path: Path) -> bool:
    from .formats import supported

    return supported(path)


def _metadata(path: Path) -> Metadata:
    from .formats import metadata

    try:
        return metadata(path)
    except BookError:
        raise
    except Exception as exc:
        # A corrupt book can raise format-specific exceptions deep in a parser.
        raise BookError(f"Could not read metadata for {path.name}. {exc}") from exc


def _fold(value: str) -> str:
    if value.isascii():
        return value.lower()
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(ch)
    )


def natural(value: str) -> tuple:
    # Extremely long runs of digits in untrusted metadata can exceed int's limit.
    return tuple(
        (0, int(s)) if s.isdecimal() and len(s) < 32 else (1, s)
        for s in re.split(r"(\d+)", _fold(value))
    )


def _ids(book_id: int | Iterable[int]) -> tuple[int, ...]:
    return (book_id,) if isinstance(book_id, int) else tuple(book_id)


class _Cancelled(Exception):
    pass


def _checkpoint(stop: threading.Event | None) -> None:
    if stop is not None and stop.is_set():
        raise _Cancelled


def _digest(path: Path, stop: threading.Event | None) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1024 * 1024):
            _checkpoint(stop)
            digest.update(data)
    return digest.digest()


def _missing(path: Path) -> bool:
    try:
        return not stat.S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        # A temporary permission or device error should never cause pruning.
        return False


def _vacated(row: sqlite3.Row, digest: bytes, stop: threading.Event | None) -> bool:
    """Does this old name no longer refer to our exact content?"""
    path = Path(row["path"])
    try:
        current = path.stat()
        if not stat.S_ISREG(current.st_mode) or current.st_size != row["size"]:
            return True
        return current.st_mtime_ns != row["mtime"] and _digest(path, stop) != digest
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False


def _item(row: sqlite3.Row) -> Item:
    return Item(
        row["id"],
        Path(row["path"]),
        Metadata(**json.loads(row["metadata"])),
        row["added"],
        row["opened"],
        bool(row["favorite"]),
        row["status"],
        1.0 if row["status"] == "finished" else row["progress"],
        Position(row["section"], row["block"], row["offset"]),
        row["seconds"],
        bool(row["missing"]),
    )


def _annotation(row: sqlite3.Row) -> Annotation:
    return Annotation(
        row["id"],
        row["book_id"],
        row["kind"],
        Position(row["section"], row["block"], row["offset"]),
        row["text"],
        row["note"],
        row["chapter"],
        row["created"],
    )


class Library:
    """An independently closable SQLite connection shared by the UI and scanner."""

    def __init__(self, home: Path | None = None):
        self.home = _canonical(home if home is not None else _home())
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._scans: set[threading.Event] = set()
        self._closed = False
        self._listing: _Listing | None = None
        self._db = sqlite3.connect(
            self.home / "library.sqlite3", timeout=10, check_same_thread=False
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._listing = None
            self.cancel_scan()
            # Let a parser already in flight return without blocking the UI.
            if not self._scans:
                self._db.close()

    def cancel_scan(self) -> None:
        """Stop active scans at their next checkpoint. Completed imports stay saved."""
        with self._lock:
            for stop in self._scans:
                stop.set()

    def _rows(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql: str, args: tuple = ()) -> None:
        with self._lock, self._db:
            self._db.execute(sql, args)
            self._listing = None

    def _edit(self, sql: str, book_id: int | Iterable[int], *values) -> None:
        """Change a single book or a whole selection in one transaction."""
        ids = _ids(book_id)
        with self._lock, self._db:
            self._db.executemany(sql, ((*values, i) for i in ids))
            self._listing = None

    def get(self, book_id: int) -> Item | None:
        rows = self._rows("SELECT * FROM books WHERE id=?", (book_id,))
        return _item(rows[0]) if rows else None

    def find(self, path: Path) -> Item | None:
        rows = self._rows("SELECT * FROM books WHERE path=?", (str(_canonical(path)),))
        return _item(rows[0]) if rows else None

    def resolve(self, book_id: int) -> Item | None:
        """Follow a saved identity, even when a different file took its old name."""
        rows = self._rows("SELECT * FROM books WHERE id=?", (book_id,))
        if not rows:
            return None
        row = rows[0]
        path = Path(row["path"])
        missing = _missing(path)
        if not (missing and row["missing"]) and _vacated(row, row["digest"], None):
            self._recover([row])
            if (item := self.get(book_id)) is None or item.path != path:
                return item
        if bool(row["missing"]) != missing:
            self._write(
                "UPDATE books SET missing=? WHERE id=? AND path=?", (missing, book_id, str(path))
            )
            return self.get(book_id)
        return _item(row)

    def recent(self) -> Item | None:
        """Most recently opened book that still exists, even before a rescan."""
        rows = self._rows("SELECT id FROM books WHERE opened>0 ORDER BY opened DESC")
        for row in rows:
            try:
                if (item := self.resolve(row["id"])) and not item.missing and item.path.is_file():
                    return item
            except OSError:
                continue
        return None

    def has_sources(self) -> bool:
        """A standalone book needs a disk check even without tracked folders."""
        return bool(self._rows("SELECT 1 FROM roots UNION ALL SELECT 1 FROM books LIMIT 1"))

    def shelves(self, book_id: int | None = None) -> list[str]:
        """List populated shelves, optionally restricted to one book."""
        if book_id is None:
            rows = self._rows("SELECT DISTINCT label FROM shelf_members")
        else:
            rows = self._rows("SELECT label FROM shelf_members WHERE book_id=?", (book_id,))
        return sorted((row["label"] for row in rows), key=natural)

    def memberships(self) -> dict[str, set[int]]:
        """Populate shelf counts and selection state without a query per book."""
        result: dict[str, set[int]] = {}
        for row in self._rows("SELECT label, book_id FROM shelf_members"):
            result.setdefault(row["label"], set()).add(row["book_id"])
        return dict(sorted(result.items(), key=lambda pair: natural(pair[0])))

    def set_shelf(self, book_id: int | Iterable[int], name: str, member: bool = True) -> None:
        """Memberships own their shelf, so the last removal also drops the name."""
        label = _shelf_name(name)
        if not label:
            raise ValueError("Enter a shelf name.")
        key = label.casefold()
        if member:
            # First spelling wins, even when another process adds a book at once.
            self._edit(
                """INSERT OR IGNORE INTO shelf_members(shelf, label, book_id)
                   VALUES (?, COALESCE(
                       (SELECT label FROM shelf_members WHERE shelf=? LIMIT 1), ?), ?)""",
                book_id,
                key,
                key,
                label,
            )
        else:
            self._edit("DELETE FROM shelf_members WHERE shelf=? AND book_id=?", book_id, key)

    def rename_shelf(self, name: str, new_name: str) -> str:
        """Rename the entire shelf without silently merging it with another."""
        old, label = _shelf_name(name).casefold(), _shelf_name(new_name)
        if not label:
            raise ValueError("Enter a shelf name.")
        key = label.casefold()
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if (
                key != old
                and self._db.execute(
                    "SELECT 1 FROM shelf_members WHERE shelf=? LIMIT 1", (key,)
                ).fetchone()
            ):
                raise ValueError(f"A shelf named {label} already exists.")
            self._db.execute(
                "UPDATE shelf_members SET shelf=?, label=? WHERE shelf=?", (key, label, old)
            )
            self._listing = None
        return label

    def remove_shelf(self, name: str) -> None:
        """Drop only the shelf's memberships, keeping all reading data."""
        self._write("DELETE FROM shelf_members WHERE shelf=?", (_shelf_name(name).casefold(),))

    def items(
        self,
        query: str = "",
        sort: str = "recent",
        filter: str = "all",
        shelf: str | None = None,
    ) -> list[Item]:
        """Search for all query words in any combination of the indexed fields."""
        filters = {
            "all": "1",
            "new": "status='new'",
            "reading": "status='reading'",
            "finished": "status='finished'",
            "favorites": "favorite=1",
            "missing": "missing=1",
        }
        if filter not in filters:
            raise ValueError(f"Unknown library filter {filter!r}")
        terms = tuple(dict.fromkeys(_fold(query).split()))
        shelf_key = _shelf_name(shelf).casefold() if shelf is not None else None
        # total_changes covers this connection, data_version covers other Peruse
        # processes. Hold no lock while filtering or copying the result.
        with self._lock:
            external = self._db.execute("PRAGMA data_version").fetchone()[0]
            revision = self._db.total_changes
            version = (sort, filter, shelf_key, revision, external)
            if self._listing and self._listing.version != version:
                self._listing = None
            cached = self._listing
        if cached is not None:
            return cached.matches(terms)

        sql = (
            """SELECT id, path, metadata, added, opened, favorite, status, progress,
                      section, block, offset, seconds, missing, searchable FROM books WHERE """
            + filters[filter]
            + " AND instr(searchable, ?) > 0" * len(terms)
        )
        params = terms
        if shelf_key is not None:
            sql += " AND id IN (SELECT book_id FROM shelf_members WHERE shelf=?)"
            params += (shelf_key,)
        orders = {
            "added": "added DESC, id DESC",
            "progress": "CASE WHEN status='finished' THEN 1 ELSE progress END DESC, opened DESC",
        }
        if sort in orders:
            sql += " ORDER BY missing, " + orders[sort]
        elif sort not in ("recent", "title", "author", "series"):
            raise ValueError(f"Unknown library sort {sort!r}")

        def sort_key(entry: tuple[Item, str]) -> tuple:
            item = entry[0]
            meta = item.meta
            if sort == "recent":
                # Each import shares an arrival time. Its unread titles belong in
                # natural order, independent of the scanner's traversal order.
                group = (-item.opened, -item.added)
            elif sort == "series":
                group = (not meta.series, natural(meta.series), natural(str(meta.number)))
            elif sort == "author":
                group = (not meta.author, natural(meta.author))
            else:
                group = ()
            return (item.missing, *group, natural(meta.title), item.path)

        entries = [(_item(row), row["searchable"]) for row in self._rows(sql, params)]
        if sort not in orders:
            entries.sort(key=sort_key)
        # Small shelves and one-off filtered CLI queries are cheap directly in SQL.
        if terms or len(entries) < 256:
            return [item for item, _ in entries]
        listing = _Listing(version, entries)
        with self._lock:
            if not self._closed and self._db.total_changes == revision:
                self._listing = listing
        return listing.matches(())

    def set_favorite(self, book_id: int | Iterable[int], favorite: bool) -> None:
        self._edit("UPDATE books SET favorite=? WHERE id=?", book_id, bool(favorite))

    def mark_opened(self, book_id: int) -> None:
        self._write(
            """UPDATE books SET opened=?,
               status=CASE WHEN status='new' THEN 'reading' ELSE status END WHERE id=?""",
            (time.time(), book_id),
        )

    def excerpt(self, book_id: int) -> tuple[str, str] | None:
        """Fetch only the focused book's passage, never the whole shelf's text."""
        rows = self._rows(
            "SELECT chapter, passage FROM reading_excerpts WHERE book_id=?", (book_id,)
        )
        return (rows[0]["chapter"], rows[0]["passage"]) if rows else None

    def page_view(self, book_id: int) -> dict:
        rows = self._rows("SELECT state FROM page_views WHERE book_id=?", (book_id,))
        if rows:
            try:
                state = json.loads(rows[0]["state"])
                if isinstance(state, dict):
                    return state
            except (ValueError, TypeError):
                pass
        return {}

    def save(
        self,
        book_id: int,
        pos: Position,
        progress: float,
        seconds: float = 0,
        *,
        excerpt: tuple[str, str] | None = None,
        page_view: dict | None = None,
    ) -> None:
        """Save the location and add elapsed seconds. A completed book stays complete."""
        with self._lock, self._db:
            saved = self._db.execute(
                """UPDATE books SET section=?, block=?, offset=?, opened=?, seconds=seconds+?,
                   progress=?,
                   status=CASE WHEN status='finished' OR ?>=1 THEN 'finished' ELSE 'reading' END
                   WHERE id=?""",
                (
                    pos.section,
                    pos.block,
                    pos.offset,
                    time.time(),
                    max(0.0, seconds),
                    min(1.0, max(0.0, progress)),
                    progress,
                    book_id,
                ),
            )
            if page_view is not None and saved.rowcount:
                self._db.execute(
                    "INSERT OR REPLACE INTO page_views VALUES (?, ?)",
                    (book_id, json.dumps(page_view)),
                )
            if excerpt and saved.rowcount:
                self._db.execute(
                    "INSERT OR REPLACE INTO reading_excerpts VALUES (?, ?, ?)",
                    (book_id, *excerpt),
                )
            else:
                self._db.execute("DELETE FROM reading_excerpts WHERE book_id=?", (book_id,))
            self._listing = None

    def set_status(self, book_id: int | Iterable[int], status: str) -> None:
        """Marking a book new clears its position but keeps notes and reading time."""
        if status == "new":
            self._edit(
                """UPDATE books SET status='new', section=0, block=0, offset=0,
                   progress=0, opened=0 WHERE id=?""",
                book_id,
            )
        elif status in {"finished", "reading"}:
            # Keep the true position for a later return to reading.
            self._edit("UPDATE books SET status=? WHERE id=?", book_id, status)
        else:
            raise ValueError(f"Unknown reading status {status!r}")

    def setting(self, key: str, default: Any = None) -> Any:
        rows = self._rows("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value: Any) -> None:
        self._write(
            "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
            (key, json.dumps(value, allow_nan=False)),
        )

    def roots(self) -> list[Path]:
        return [Path(row["path"]) for row in self._rows("SELECT path FROM roots ORDER BY path")]

    def untrack(self, path: Path) -> None:
        """Stop discovering new books here. Keep already imported items."""
        self._write("DELETE FROM roots WHERE path=?", (str(_canonical(path)),))

    def remove(self, book_id: int | Iterable[int]) -> None:
        """Exclude exact paths until explicitly re-added. Leave all files intact."""
        rows = [(i,) for i in _ids(book_id)]
        with self._lock, self._db:
            # A symlink inside a tracked folder can point outside that folder.
            self._db.executemany(
                "INSERT OR IGNORE INTO ignored SELECT path FROM books WHERE id=?", rows
            )
            self._db.executemany("DELETE FROM books WHERE id=?", rows)
            self._listing = None

    def _check_files(self, *, prune: bool = False, stop: threading.Event | None = None) -> int:
        # Check outside the lock. Match id *and* path in case a file moved in the meantime.
        rows = self._rows("SELECT id, path, missing FROM books")
        gone, back = [], []
        count = 0
        for row in rows:
            _checkpoint(stop)
            key = (row["id"], row["path"])
            if _missing(Path(row["path"])):
                count += 1
                if prune or not row["missing"]:
                    gone.append(key)
            elif row["missing"]:
                back.append(key)
        with self._lock, self._db:
            _checkpoint(stop)
            query = "DELETE FROM books" if prune else "UPDATE books SET missing=1"
            changed = self._db.executemany(query + " WHERE id=? AND path=?", gone)
            self._db.executemany("UPDATE books SET missing=0 WHERE id=? AND path=?", back)
        return changed.rowcount if prune and gone else count

    def prune(self) -> int:
        """Forget missing books and their annotations. Recheck the disk first."""
        return self._check_files(prune=True)

    def add(self, path: Path, meta: Metadata | None = None) -> Item:
        """Explicit file imports also restore previously excluded paths."""
        path = _canonical(path)
        self._index(path, meta, explicit=True)
        item = self.find(path)
        if item is None:
            raise BookError(f"{path.name} was removed from the library during import.")
        return item

    def relocate(self, book_id: int, path: Path) -> None:
        """Relink a missing book only to an unclaimed, byte-identical file."""
        rows = self._rows("SELECT id, path, digest FROM books WHERE id=?", (book_id,))
        if not rows:
            raise BookError("This book is no longer in the library.")
        old = Path(rows[0]["path"])
        path = _canonical(path)
        if old == path and path.is_file():
            return
        if not _missing(old):
            raise BookError("This book is available at its original location again.")
        if self.find(path):
            raise BookError("That file already has its own place in the library.")
        change = self._index(path, explicit=True, expected={rows[0]["digest"]: rows})
        if change != "moved":
            raise BookError(
                "This file differs from the original. Progress and notes are unchanged."
            )

    def _recover(
        self,
        records: list[sqlite3.Row],
        stop: threading.Event | None = None,
        *,
        siblings_only: bool = False,
    ) -> int:
        """Find renamed books before replacing their old content signatures.

        Resume and direct opens may precede a scan. On a regular scan, check
        displaced standalone books one directory at a time. Only exact matches
        qualify, so unrelated neighbours and known copies stay untouched.
        """
        stop = stop or threading.Event()
        old = Path(records[0]["path"])
        expected: dict[bytes, list[sqlite3.Row]] = {}
        for row in records:
            expected.setdefault(row["digest"], []).append(row)
        sizes = {row["size"] for row in records}
        roots = [] if siblings_only else self.roots()
        roots.sort(key=lambda root: not old.is_relative_to(root))

        def candidates():
            # A standalone book can have been renamed in its own folder.
            if not any(old.is_relative_to(root) for root in roots):
                try:
                    for path in old.parent.iterdir():
                        if not path.name.startswith(".") and _supported(path):
                            yield path
                except OSError:
                    pass
            for root in roots:
                yield from self._walk(root, [], stop)

        moved = 0
        for path in candidates():
            _checkpoint(stop)
            if path == old:
                continue
            try:
                info = path.stat()
                if info.st_size not in sizes or not stat.S_ISREG(info.st_mode):
                    continue
                path = _canonical(path)
                if self._rows("SELECT 1 FROM ignored WHERE path=?", (str(path),)):
                    continue
                if self._index(path, explicit=False, stop=stop, expected=expected) == "moved":
                    moved += 1
                    if moved == len(records):
                        break
            except (OSError, RuntimeError, BookError, ValueError):
                continue
        return moved

    def _index(
        self,
        path: Path,
        meta: Metadata | None = None,
        *,
        explicit: bool,
        stop: threading.Event | None = None,
        defer_updates: bool = False,
        added: float | None = None,
        expected: dict[bytes, list[sqlite3.Row]] | None = None,
    ) -> str:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not _supported(path):
            raise BookError(f"Unsupported book file: {path.name}")
        key = (str(path),)
        rows = self._rows(
            "SELECT id, path, size, mtime, digest, missing FROM books WHERE path=?", key
        )
        if expected is not None and rows:
            return ""  # Already in the library as a separate copy.
        signature = info.st_size, info.st_mtime_ns
        unchanged = bool(rows) and (rows[0]["size"], rows[0]["mtime"]) == signature
        if unchanged and meta is None:
            if rows[0]["missing"]:
                self._write("UPDATE books SET missing=0 WHERE path=?", key)
            return ""
        if rows and defer_updates:
            return "defer"

        # Only new or modified files need a content hash. A matching copy is a
        # separate item unless the original disappeared or was replaced.
        digest = rows[0]["digest"] if unchanged else _digest(path, stop)
        if explicit and rows and digest != rows[0]["digest"]:
            self._recover(rows, stop)
            rows = self._rows("SELECT id FROM books WHERE path=?", key)
        moved = None
        if expected is not None:
            if not expected.get(digest):
                return ""
            moved = expected[digest][-1]
        elif not rows:
            for row in self._rows(
                "SELECT id, path, size, mtime FROM books WHERE digest=?", (digest,)
            ):
                if _vacated(row, digest, stop):
                    moved = row
                    break

        _checkpoint(stop)
        if meta is None:
            meta = _metadata(path)
        if not unchanged:
            after = path.stat()
            if signature != (after.st_size, after.st_mtime_ns):
                raise BookError("File changed during import. Try refreshing the library.")
        searchable = _fold(
            " ".join((meta.title, meta.author, meta.series, str(meta.number), str(path)))
        )
        if added is None:
            added = time.time()
        fields = (*key, *signature, digest, json.dumps(asdict(meta)), searchable, added)

        with self._lock, self._db:
            _checkpoint(stop)
            # Reserve the writer before checking exclusions. A different process
            # can forget this book while we parse it, but never between this
            # check and the upsert that would otherwise bring it back.
            self._db.execute("BEGIN IMMEDIATE")
            if explicit:
                self._db.execute("DELETE FROM ignored WHERE path=?", key)
            elif self._db.execute("SELECT 1 FROM ignored WHERE path=?", key).fetchone():
                return ""  # The reader removed this book while metadata was loading.
            if moved:
                cursor = self._db.execute(
                    "UPDATE OR IGNORE books SET path=? WHERE id=? AND path=? AND digest=?",
                    (*key, moved["id"], moved["path"], digest),
                )
                if not cursor.rowcount:
                    if expected is not None:
                        return ""  # Removed or already moved by a concurrent scan.
                    moved = None
            # Don't replace the row (and cascade-delete its annotations). Only the
            # importer-owned fields change, even if a position was just saved.
            self._db.execute(
                """INSERT INTO books (path, size, mtime, digest, metadata, searchable, added)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET
                     size=excluded.size, mtime=excluded.mtime, digest=excluded.digest,
                     metadata=excluded.metadata, searchable=excluded.searchable, missing=0""",
                fields,
            )
        if moved and expected is not None:
            expected[digest].pop()
        return "moved" if moved else "updated" if rows else "added"

    def _walk(self, root: Path, errors: list[str], stop: threading.Event) -> Iterator[Path]:
        from .formats.doc_images import IMAGES

        def report(error: OSError) -> None:
            errors.append(str(error))

        # Covers and extracted artwork are common alongside ebooks. Standalone
        # images can still be opened directly or imported as explicit paths.
        artwork = IMAGES | {".svg"}
        for directory, dirs, files in os.walk(root, onerror=report):
            _checkpoint(stop)
            # Match the picker. Dotfiles and cache directories often contain
            # unrelated text. Explicitly picked hidden paths still work.
            dirs[:] = sorted(name for name in dirs if not name.startswith("."))
            for name in sorted(files):
                _checkpoint(stop)
                if name.startswith("."):
                    continue
                path = Path(directory, name)
                if path.suffix.lower() not in artwork and _supported(path):
                    yield path

    def scan(
        self, paths: Iterable[Path] = (), *, progress: Callable[[int, int], None] | None = None
    ) -> Scan:
        """Import files and track folders, or rescan everything if no paths are given.

        Errors are per-file. Missing books are kept until explicitly pruned so a
        disconnected disk or a directory rename doesn't discard reading history.
        """
        result = Scan()
        stop = threading.Event()
        with self._lock:
            if self._closed:
                raise RuntimeError("Library is closed")
            self._scans.add(stop)
        try:
            self._scan(paths, result, stop, progress)
        except _Cancelled:
            result.cancelled = True
        finally:
            with self._lock:
                self._scans.remove(stop)
                if self._closed and not self._scans:
                    self._db.close()
        return result

    def _scan(
        self,
        paths: Iterable[Path],
        result: Scan,
        stop: threading.Event,
        progress: Callable[[int, int], None] | None,
    ) -> None:
        sources = [paths] if isinstance(paths, (str, Path)) else list(paths)
        rescan = not sources
        if rescan:
            sources = self.roots()
        standalone = self._rows("SELECT id, path, size, mtime, digest FROM books") if rescan else ()
        ignored = {Path(row["path"]) for row in self._rows("SELECT path FROM ignored")}
        seen: set[Path] = set()
        updates: list[tuple[Path, bool]] = []
        added = time.time()
        next_report = time.monotonic() + 0.2

        def visit(path: Path, *, explicit: bool = False, update: bool = False) -> None:
            nonlocal next_report
            _checkpoint(stop)
            if progress and time.monotonic() >= next_report:
                progress(len(seen), result.added)
                next_report = time.monotonic() + 0.2
            try:
                path = _canonical(path)
                if (not update and path in seen) or (not explicit and path in ignored):
                    return
                seen.add(path)
                change = self._index(
                    path, explicit=explicit, stop=stop, defer_updates=not update, added=added
                )
            except (BookError, OSError, ValueError, RuntimeError) as exc:
                result.errors.append(f"{path}: {exc}")
                return
            if change == "added":
                result.added += 1
            elif change == "updated":
                result.updated += 1
            elif change == "moved":
                result.moved += 1
            elif change == "defer":
                updates.append((path, explicit))

        for source in sources:
            _checkpoint(stop)
            try:
                path = _canonical(source)
                if path.is_dir():
                    if not rescan:
                        self._write("INSERT OR IGNORE INTO roots VALUES (?)", (str(path),))
                    for candidate in self._walk(path, result.errors, stop):
                        visit(candidate)
                elif rescan:
                    result.errors.append(f"Library folder unavailable: {path}")
                else:
                    visit(path, explicit=True)
            except (OSError, RuntimeError) as exc:
                result.errors.append(f"{source}: {exc}")

        displaced: dict[Path, list[sqlite3.Row]] = {}
        for row in standalone:
            _checkpoint(stop)
            path = Path(row["path"])
            if path in seen:
                continue
            if not any(path.is_relative_to(root) for root in sources) and _vacated(
                row, row["digest"], stop
            ):
                displaced.setdefault(path.parent, []).append(row)
            if not _missing(path):
                visit(path)
        for records in displaced.values():
            result.moved += self._recover(records, stop, siblings_only=True)
        # Check new names first. If a file moved and another book took its old
        # path, the original digest must still be available to identify the move.
        for path, explicit in updates:
            visit(path, explicit=explicit, update=True)
        result.missing = self._check_files(stop=stop)

    def annotate(
        self,
        book_id: int,
        kind: str,
        pos: Position,
        text: str = "",
        note: str = "",
        chapter: str = "",
    ) -> Annotation:
        if kind not in {"bookmark", "highlight", "note"}:
            raise ValueError(f"Unknown annotation type {kind!r}")
        created = time.time()
        with self._lock, self._db:
            cursor = self._db.execute(
                """INSERT INTO annotations
                   (book_id, kind, section, block, offset, text, note, chapter, created)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (book_id, kind, pos.section, pos.block, pos.offset, text, note, chapter, created),
            )
            return Annotation(cursor.lastrowid, book_id, kind, pos, text, note, chapter, created)

    def annotations(self, book_id: int | None = None) -> list[Annotation]:
        where = " WHERE book_id=?" if book_id is not None else ""
        rows = self._rows(
            "SELECT * FROM annotations" + where + " ORDER BY book_id, section, block, offset, id",
            (book_id,) if book_id is not None else (),
        )
        return [_annotation(row) for row in rows]

    def delete_annotation(self, annotation_id: int) -> None:
        self._write("DELETE FROM annotations WHERE id=?", (annotation_id,))

    def edit_annotation(self, annotation_id: int, note: str) -> None:
        self._write("UPDATE annotations SET note=? WHERE id=?", (note, annotation_id))

    def export(self, book_id: int | None = None) -> str:
        """Render a portable Markdown notebook, grouped by book and chapter."""
        with self._lock:
            notes = self.annotations(book_id)
            books = {i: self.get(i) for i in dict.fromkeys(a.book_id for a in notes)}
        lines = ["# Reading notes", ""] if book_id is None else []
        if not notes:
            return "# Reading notes\n\nNo annotations yet.\n"
        heading = "##" if book_id is None else "#"
        current_book = current_section = None
        for ann in notes:
            if current_book != ann.book_id:
                item = books[ann.book_id]
                if item is None:
                    continue
                lines.extend([f"{heading} {_heading(item.meta.title)}", ""])
                if item.meta.author:
                    lines.extend([f"*{_heading(item.meta.author)}*", ""])
                current_book = ann.book_id
                current_section = None
            pos = ann.pos
            if current_section != (pos.section, ann.chapter):
                chapter = _heading(ann.chapter) or f"Section {pos.section + 1}"
                lines.extend([f"{heading}# {chapter}", ""])
                current_section = (pos.section, ann.chapter)
            location = f"Section {pos.section + 1}, block {pos.block + 1}"
            if pos.offset:
                location += f", character {pos.offset + 1}"
            when = date.fromtimestamp(ann.created).isoformat()
            lines.extend([f"**{ann.kind.title()}** · {location} · {when}", ""])
            if ann.text:
                lines.extend("> " + _plain(line) for line in ann.text.splitlines())
                lines.append("")
            if ann.note:
                lines.extend(_plain(line) for line in ann.note.splitlines())
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def _plain(text: str) -> str:
    # Preserve literal prose when a quotation contains markup, links or HTML.
    text = re.sub(r"([\\*_\x60\[\]<>~|])", r"\\\1", text)
    return re.sub(r"^(\s*)([#\-+=])", r"\1\\\2", text)


def _heading(text: str) -> str:
    return _plain(" ".join(text.split()))
