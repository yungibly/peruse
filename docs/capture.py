"""Exercise the installed reader in tuipeek and save real terminal captures."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

from peruse.library import Library
from peruse.model import Position


def collection(home):
    # Small working fixtures in an isolated library. Don't touch the reader's books.
    folder = home / "Books"
    folder.mkdir()
    with Library(home) as db:
        db.set_setting("introduced", True)
        for title, author, progress in (
            ("A Thousand Windows", "Ada Finch", 0),
            ("The Mill at Westbridge", "Robin Elliot", 1),
            ("Northern Orchards", "Mae Huang", 0),
            ("Under the Alder", "Léa Navarro", 0.63),
            ("An Atlas of Tides", "Joseph Hale", 0.24),
        ):
            path = folder / f"{title}.md"
            page = (
                "\n\nBy noon the sea had drawn a new coastline."
                if title == "An Atlas of Tides"
                else ""
            )
            path.write_text(
                f"---\ntitle: {title}\nauthor: {author}\n---\n\n# {title}{page}", encoding="utf8"
            )
            item = db.add(path)
            if progress:
                db.save(item.id, Position(), progress)
        db.set_favorite(item.id, True)
    path = folder / "Proof.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=380, height=440)
        page.draw_rect((30, 20, 350, 80), fill=(0, 0.4, 0.45))
        page.insert_text((36, 60), "A proof in two pages", fontsize=24, color=(1, 1, 1))
        page.insert_text((36, 115), "A quiet reading room.", fontsize=16)
        doc.new_page(width=380, height=440).insert_text((36, 80), "Second page.")
        doc.save(path)
    return path


def exercise(home, dest, binary=None):
    session = f"peruse-{os.getpid()}"

    def peek(*args):
        proc = subprocess.run(
            ["tuipeek", "-n", session, *map(str, args)],
            text=True,
            check=False,
            capture_output=True,
            timeout=45,
        )
        if proc.returncode or "terminal not restored" in proc.stdout:
            raise RuntimeError(f"tuipeek {args!r}\n{proc.stdout}\n{proc.stderr}")
        return proc.stdout

    def start(*cli, mode=(), size="86x24"):
        peek(
            "run",
            "--size",
            size,
            *mode,
            "--env",
            f"PERUSE_HOME={home}",
            *([binary] if binary else [sys.executable, "-m", "peruse"]),
            *cli,
        )

    def capture(name, *expected):
        image = dest / f"{name}.png"
        peek("look", "--png", image)
        text = peek("look")
        for phrase in expected:
            if phrase not in text:
                raise AssertionError(f"Missing {phrase!r} in {name}\n{text}")
        print(image)

    def exit_reader():
        report = peek("press", "q")
        if "exited with code 0" not in report:
            raise AssertionError(report)

    pdf = collection(home)
    dest.mkdir(exist_ok=True, parents=True)
    try:
        start("--demo")
        peek("wait", "At nine minutes")
        capture("reading", "The Night Ferry", "pears")
        peek("press", "Enter")
        capture("footnote", "Our school", "teaching my brother")
        peek("resize", "31x11")
        capture("footnote-small", "[1]", "Our school")
        peek("resize", "86x24")
        peek("press", "Esc", ",", "Down")
        capture("preferences", "Reading preferences", "Column width", "At nine minutes")
        peek("press", "Esc")
        peek("drag", "nine", "eleven")
        peek("press", "a")
        capture("selection", "Add note", "nine minutes past eleven")
        peek("paste", "A late crossing")
        peek("click", "season")
        capture("draft", "Add note", "A late crossing")
        peek("press", "Enter", "B")
        capture("marks", "A late crossing")
        peek("do", "press:Esc", "press:/", "type:keeper", "wait:1 / 3")
        capture("search", "Tab list", "keeper", "light")
        peek("press", "Tab")
        capture("matches", "Find in book", "keeper", "narrows")
        peek("press", "Tab")
        peek("press", "Down", "Enter")
        peek("wait", "kettle")
        peek("press", "u", "Home", "v", "Down", "Space", "Down", "Down", "/")
        peek("wait", "1 / 1")
        capture("phrase", "Tab list", "pears.", "last crossing")
        peek("press", "Enter", "a")
        capture("quotation", "Add note", "pears.", "last crossing")
        peek("press", "Esc", "Esc", "Tab")
        peek("resize", "86x16")
        capture("library", "Library", "The Night Ferry", "An Atlas of Tides", "Read")
        peek("click", "--right", "Orchards")
        capture("actions", "Northern Orchards", "favorite")
        peek("press", "Esc")
        peek("sizes", "36x12", "80x24", "142x38", "--png", dest / "shelf-sizes.png")
        peek("press", "x", "Tab", "Ctrl+p")
        peek("wait", "Switch books")
        peek("do", "type:atlas", "press:Enter", "wait:new coastline")
        capture("switch", "An Atlas of Tides", "new coastline")
        exit_reader()

        for label, mode in (
            ("light", ["--light"]),
            ("basic", ["--colors", "16"]),
            ("plain", ["--colors", "none"]),
        ):
            start("--demo", mode=mode, size="72x20")
            peek("wait", "The Night Ferry")
            report = peek("press", "Home", "?")
            if "colours that" in report:
                raise AssertionError(report)
            capture(label, "Commands", "Table of contents")
            peek("do", "type:settings", "press:Enter", "wait:Reading preferences")
            peek("press", "Esc", "2")
            peek("sizes", "40x12", "80x24", "152x36", "--png", dest / f"{label}-sizes.png")
            peek("press", "2")
            exit_reader()

        start(pdf, size="68x22")
        peek("wait", "quiet reading room")
        peek("press", "p")
        capture("pdf", "1 / 2")
        peek("press", "w")
        capture("width", "Width")
        peek("press", "Space")
        capture("turned", "2 / 2")
        peek("press", "p")
        peek("wait", "Second page")
        exit_reader()
    finally:
        subprocess.run(["tuipeek", "-n", session, "stop"], check=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=Path("build/captures"))
    parser.add_argument("--binary", type=Path, help="Test a standalone executable")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        exercise(Path(folder), args.output.resolve(), args.binary and args.binary.resolve())
