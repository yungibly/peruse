"""Exercise the installed reader in tuipeek and save real terminal captures."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas import atlas
from press import press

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
    path = folder / "Tides.pdf"
    atlas(path)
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
        capture("footnote", "Our school", "brother.[1]")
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

        # Exercise live negotiation without a terminal brand in the environment.
        start(pdf, size="90x30", mode=["--env", "TERM_PROGRAM=", "--env", "TERM=xterm-256color"])
        peek("wait", "fit width")
        capture("pdf", "1 / 8", "images:")
        peek("click", "16,45")
        capture("linked", "2 / 8", "images:")
        peek("press", "u", "P")
        for _ in range(50):
            if peek("look", "--now").count(" cells, ") == 8:
                break
            time.sleep(0.1)
        else:
            raise AssertionError(peek("look"))
        capture("pages", "Pages", "1 / 8", "images:")
        peek("press", "2", "Enter", "w")
        capture("width", "2 / 8", "Width", "images:")
        peek("press", "Space")
        capture("panned", "2 / 8", "Width", "images:")
        peek("press", "PageDown")
        capture("turned", "3 / 8", "Width", "images:")
        peek("press", "0", "D")
        capture("night", "3 / 8", "images:")
        peek("press", "Tab")
        peek("resize", "108x28")
        capture("covers", "Library", "An Atlas of Tides", "images:")
        peek("press", "Enter")
        peek("wait", "3 / 8")
        exit_reader()

        start(pdf, size="90x30")
        peek("wait", "3 / 8")
        capture("resumed", "3 / 8", "images:")
        peek("press", "p")
        peek("wait", "limpets")
        capture("reflow", "limpets")
        exit_reader()

        start(pdf, size="68x22", mode=["--env", "PERUSE_GRAPHICS=mono"])
        peek("wait", "limpets")
        peek("press", "p")
        capture("fallback", "3 / 8")
        if "images:" in peek("look"):
            raise AssertionError("Forced character art should not send image data")
        exit_reader()

        story = home / "The spare key.pdf"
        press(story)
        for name, mode in (("paper", []), ("daylight", ["--light"])):
            start(story, mode=mode, size="92x27")
            peek("wait", "1 / 2")
            capture(name, "1 / 2", "images:")
            if name == "paper":
                peek("do", "press:/", "type:station", "wait:Tab list")
                capture("paper-search", "Tab list", "station", "images:")
                peek("press", "Enter", "v", "Right")
                capture("paper-select", "highlight", "images:")
                peek("press", "Enter", "B")
                capture("paper-marks", "Highlight")
                peek("press", "Esc", "u", "Home")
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
