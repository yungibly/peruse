"""Command line entry point and non-interactive library operations."""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sqlite3
import sys
import textwrap
from pathlib import Path

from . import __version__, formats
from .layout import clean
from .library import Library
from .model import BookError


def parser():
    p = argparse.ArgumentParser(
        prog="peruse",
        description="Read a book, open a folder, or resume where you stopped.",
        epilog="In the reader, Space turns the page, Tab opens your library, ? finds commands and q saves and quits.",
    )
    p.add_argument(
        "books", metavar="BOOK", nargs="*", help="file, folder, or words from a title or author"
    )
    p.add_argument("-V", "--version", action="version", version=f"peruse {__version__}")
    group = p.add_mutually_exclusive_group()
    group.add_argument("-l", "--library", action="store_true", help="start on the library shelf")
    group.add_argument("--demo", action="store_true", help="read the included short story")
    group.add_argument(
        "--formats", action="store_true", help="list accepted file types and optional helpers"
    )
    group.add_argument("--add", action="store_true", help="index files or track folders, then exit")
    group.add_argument(
        "--refresh", action="store_true", help="refresh all tracked folders and files"
    )
    group.add_argument(
        "--list", action="store_true", help="list library matches, most recent first"
    )
    group.add_argument(
        "--export", action="store_true", help="print Markdown notes for one file or all books"
    )
    group.add_argument(
        "--print", dest="dump", action="store_true", help="print text without changing history"
    )
    p.add_argument("--quiet", action="store_true", help="start without the progress line")
    p.add_argument("--no-mouse", action="store_true", help="leave mouse selection to the terminal")
    p.add_argument("--width", type=int, metavar="CELLS", choices=None, help="column width (30–120)")
    return p


def formats_list():
    from .formats import doc_images
    from .formats import documents as d

    optional = {
        "DjVuLibre": d._DJVU,
        "Calibre": d._CALIBRE,
        "Pandoc": set(d._PANDOC),
        "antiword": {".doc"},
        "libarchive + comics extra": {".cbr", ".cb7"} & doc_images.COMICS,
    }
    builtin = formats.EXTENSIONS.difference(*optional.values())
    helpers = {
        "DjVuLibre": "ddjvu",
        "Calibre": "ebook-convert",
        "Pandoc": "pandoc",
        "antiword": "antiword",
    }
    for name, exts in {"Included": builtin, **optional}.items():
        state = ""
        if name in helpers:
            state = " · found" if shutil.which(helpers[name]) else " · not installed"
        elif name.startswith("libarchive"):
            try:
                from libarchive import file_reader
            except (ImportError, OSError, TypeError, AttributeError):
                state = " · not installed"
            else:
                if file_reader:
                    state = " · found"
        extensions = textwrap.fill(
            " ".join(sorted(exts)), width=76, initial_indent="  ", subsequent_indent="  "
        )
        print(f"{name}{state}\n{extensions}")
    print("DRM-free files only. Some Kindle variants need Calibre.")


def dump(path):
    book = formats.open_book(path)
    try:
        first = True
        for section in book.sections:
            for block in section.blocks:
                if not first:
                    print()
                print("\n".join(clean(line) for line in block.text.split("\n")))
                first = False
    finally:
        if book.close:
            book.close()


def expand_path(value):
    try:
        return Path(value).expanduser()
    except RuntimeError:
        # It can still be a literal filename or a query such as '~author'.
        return Path(value)


def resume(db, demo):
    item = db.recent()
    if item and item.path == demo.resolve():
        # The bundled story should never obscure a newly imported collection.
        others = [i for i in db.items() if i.id != item.id and not i.missing]
        if others:
            item = next((i for i in others if i.opened and i.status == "reading"), None)
            if item:
                item = db.resolve(item.id)
    return item.path if item and item.status != "finished" else None


def run(args, p):
    paths = [expand_path(v) for v in args.books]
    query = " ".join(args.books)
    if args.width is not None and not 30 <= args.width <= 120:
        p.error("Choose a width between 30 and 120.")
    if args.formats:
        formats_list()
        return 0
    if args.dump:
        if len(paths) != 1:
            p.error("--print requires a single book file.")
        dump(paths[0])
        return 0
    with Library() as db:
        if args.list:
            for b in db.items(query):
                print(
                    "\t".join(
                        [
                            b.status,
                            f"{round(100 * b.progress)}%",
                            clean(b.meta.title),
                            clean(b.meta.author),
                            clean(str(b.path)),
                        ]
                    )
                )
            return 0
        if args.export:
            if len(paths) > 1:
                p.error("--export takes at most one book.")
            item = db.find(paths[0]) if paths else None
            if paths and not item:
                p.error("That file is not in your library.")
            print(db.export(item.id if item else None), end="")
            return 0
        if args.add or args.refresh:
            if args.add and not paths:
                p.error("Pass files or directories to --add.")
            if args.refresh and paths:
                p.error("--refresh takes no files. Use --add for new folders.")
            result = db.scan(paths)
            print(
                f"{result.added} added, {result.updated} updated, {result.moved} moved, {result.missing} missing"
            )
            for error in result.errors:
                print(clean(error), file=sys.stderr)
            return int(bool(result.errors))
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            p.error(
                "Reading needs an interactive terminal. Use --print BOOK to extract text or --list to see the shelf."
            )
        from .app import App
        from .shelf import DEMO
        from .terminal import Terminal

        app = App(db)
        if args.quiet:
            app.prefs.footer = False
        if args.no_mouse:
            app.prefs.mouse = False
        if args.width:
            app.prefs.width = args.width
        start = {}
        if args.demo:
            start["path"] = DEMO
        elif paths and all(path.exists() for path in paths):
            if len(paths) == 1 and paths[0].is_file() and not args.library:
                start["path"] = paths[0]
            else:
                start["paths"] = paths
        elif paths:
            matches = db.items(query)
            if not matches and any(os.sep in v or formats.supported(Path(v)) for v in args.books):
                p.error("Cannot find " + clean(next(str(v) for v in paths if not v.exists())))
            item = db.resolve(matches[0].id) if len(matches) == 1 and not args.library else None
            if item and not item.missing:
                start["path"] = item.path
            else:
                start["query"] = query
        elif not args.library and (path := resume(db, DEMO)):
            start["path"] = path
        asyncio.run(Terminal(app).run(**start))
    return 0


def main():
    p = parser()
    try:
        return run(p.parse_args(), p)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except (OSError, BookError, sqlite3.Error, ValueError) as exc:
        print("peruse · " + clean(str(exc)), file=sys.stderr)
        return 1
