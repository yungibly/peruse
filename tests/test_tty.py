"""Exercise the public entry point through a real pseudo-terminal and VT screen."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from io import StringIO
from time import monotonic

import pytest

if os.name == "posix":
    import termios

    import pexpect
    import pyte

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Requires a POSIX pseudo-terminal")
TIMEOUT = 10


class Reader:
    def __init__(self, child):
        self.child = child
        rows, columns = child.getwinsize()
        self.screen = pyte.Screen(columns, rows)
        self.stream = pyte.Stream(self.screen)

    def send(self, keys):
        self.child.send(keys)

    def resize(self, rows, columns):
        self.screen.resize(rows, columns)
        self.child.setwinsize(rows, columns)

    def see(self, *phrases, absent=None):
        """Wait for visible content, including incremental redraws, without sleeps."""
        deadline = monotonic() + TIMEOUT
        while True:
            text = "\n".join(row.rstrip() for row in self.screen.display)
            if all(p in text for p in phrases) and (not absent or absent not in text):
                return text
            remaining = deadline - monotonic()
            if remaining <= 0:
                pytest.fail(f"Timed out waiting for {phrases} on screen\n{text}")
            try:
                self.stream.feed(self.child.read_nonblocking(65536, timeout=remaining))
            except (pexpect.EOF, pexpect.TIMEOUT) as exc:
                pytest.fail(f"{type(exc).__name__} waiting for {phrases} on screen\n{text}")


@contextmanager
def peruse(tmp_path, *args, exit_key="q"):
    env = dict(
        os.environ, PERUSE_HOME=str(tmp_path / "home"), TERM="xterm-256color", PYTHONUTF8="1"
    )
    with pexpect.spawn(
        sys.executable,
        ["-m", "peruse", *args],
        env=env,
        dimensions=(20, 75),
        encoding="utf-8",
        timeout=TIMEOUT,
    ) as child:
        original = termios.tcgetattr(child.child_fd)
        child.delaybeforesend = None
        child.logfile_read = log = StringIO()
        reader = Reader(child)
        yield reader
        assert not termios.tcgetattr(child.child_fd)[3] & (termios.ICANON | termios.ECHO)
        reader.send(exit_key)
        child.expect(pexpect.EOF)
        assert termios.tcgetattr(child.child_fd) == original
    transcript = log.getvalue()
    assert child.exitstatus == 0 and "Traceback" not in transcript, transcript
    # Alternate screen, bracketed paste, mouse tracking, cursor and line wrapping.
    for mode, start, end in (
        (1049, "h", "l"),
        (2004, "h", "l"),
        (1000, "h", "l"),
        (1006, "h", "l"),
        (25, "l", "h"),
        (7, "l", "h"),
    ):
        assert (
            0 <= transcript.rfind(f"\x1b[?{mode}{start}") < transcript.rfind(f"\x1b[?{mode}{end}")
        )


def test_demo_resize_bookmark_resume_and_exit(tmp_path):
    with peruse(tmp_path, "--demo") as reader:
        reader.see("The Night Ferry", "At nine minutes")
        reader.send(" ")
        page = reader.see("Across the narrows", "%", absent="At nine minutes")
        first_words = page.strip()[:20]
        reader.resize(5, 18)
        reader.see("Enlarge terminal")
        reader.resize(19, 58)
        reader.see(first_words, "Across the narrows", absent="Enlarge terminal")
        reader.send("b")
        reader.see("Bookmark saved")

    # No arguments should restore this page, even at a different terminal width.
    with peruse(tmp_path, exit_key="\x03") as resumed:
        resumed.see(first_words, "Across the narrows", absent="At nine minutes")
        resumed.send("B")
        resumed.see("Bookmarks & notes", first_words, "Bookmark")


def test_search_library_and_open_matching_book(tmp_path):
    books = tmp_path / "My books"
    books.mkdir()
    (books / "1.md").write_text(
        "---\ntitle: Indigo Bridge\nauthor: Élodie Simon\n---\n\nLanterns drift below the bridge.",
        encoding="utf-8",
    )
    (books / "2.md").write_text("# Orange Coast\n\nA different story.", encoding="utf-8")
    with peruse(tmp_path, str(books)) as reader:
        reader.see("Indigo Bridge", "Orange Coast")
        reader.send("/elodie")
        reader.see("elodie", "Indigo Bridge", absent="Orange Coast")
        reader.send("\r")
        reader.see("Lanterns drift below the bridge.")
        reader.send("*")
        reader.see("Added to favorites")
        reader.send("S")
        reader.see("Create a shelf")
        reader.send("\r")
        reader.see("New shelf")
        reader.send("Evening reads\r")
        reader.see("Added to Evening reads")
        reader.send("\t")
        reader.see("★ Indigo Bridge", "Orange Coast")
        reader.send("f")
        reader.see("Show", "Evening reads")
        reader.send("G\r")
        reader.see("Evening reads", "★ Indigo Bridge", absent="Orange Coast")


def test_relative_filename_match_and_quick_switch(tmp_path):
    books = tmp_path / "My books"
    books.mkdir()
    title = books / "windows.md"
    title.write_text("# Summer wind\n\nA moving tree.", encoding="utf8")
    with peruse(tmp_path, str(title)) as reader:
        reader.see("Summer wind")
    with peruse(tmp_path, "--demo") as reader:
        reader.see("The Night Ferry")
        reader.send("\x10")
        reader.see("Switch books", "Summer wind")
        reader.send("\r")
        reader.see("A moving tree.")
        reader.send(".")
        reader.see("windows.md", "add folder")
        reader.send("\x1b")
        reader.see("A moving tree.")
    with peruse(tmp_path, "windows.md") as reader:
        reader.see("A moving tree.")
