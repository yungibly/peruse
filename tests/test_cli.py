"""Public commands, with no terminal attached."""

import os
import subprocess
import sys

import pytest

from peruse.library import Library
from peruse.model import Position


def call(tmp_path, *args, success=True):
    result = subprocess.run(
        [sys.executable, "-m", "peruse", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        env=dict(os.environ, PERUSE_HOME=str(tmp_path / "state"), PYTHONUTF8="1"),
        check=False,
        encoding="utf8",
    )
    assert "Traceback" not in result.stderr
    if success:
        assert result.returncode == 0, result.stderr
        return result.stdout
    assert result.returncode != 0
    return result.stderr


def test_book_paths_and_commands(tmp_path):
    path = tmp_path / "A long walk.md"
    path.write_text("---\nauthor: Ángeles\n---\n\n# Islands\n\nFind the quiet.", encoding="utf8")
    assert call(tmp_path, "--print", path).strip() == "Islands\n\nFind the quiet."
    assert not (tmp_path / "state").exists()
    assert "1 added" in call(tmp_path, "--add", tmp_path)
    assert "0 added" in call(tmp_path, "--refresh")
    assert "Islands" in call(tmp_path, "--list", "angeles")
    assert not call(tmp_path, "--list", "unmatched")
    with Library(tmp_path / "state") as db:
        assert db.recent() is None
        db.annotate(
            db.find(path).id, "note", Position(), text="Find the quiet.", note="At the lake"
        )
    assert "At the lake" in call(tmp_path, "--export", path)
    assert "Find the quiet." in call(tmp_path, "--export")


@pytest.mark.parametrize(
    "args,error",
    [
        (["--add"], "files or directories"),
        (["--print"], "single book file"),
        (["--width", "5"], "width"),
        (["--print", "missing.epub"], "Cannot find"),
        (["--library"], "interactive terminal"),
    ],
)
def test_useful_errors(tmp_path, args, error):
    assert error in call(tmp_path, *args, success=False)


def test_formats(tmp_path):
    text = call(tmp_path, "--formats")
    assert ".epub" in text and ".pdf" in text and "Calibre" in text


def test_literal_tilde_and_format_discovery(tmp_path):
    assert call(tmp_path, "--list", "~not_a_user_peruse") == ""
    listing = call(tmp_path, "--formats")
    assert " · found" in listing or " · not installed" in listing
    assert ".htmlz" in listing and ".fbz" in listing


def test_demo_does_not_displace_an_imported_collection(tmp_path):
    from peruse.cli import resume
    from peruse.shelf import DEMO

    with Library(tmp_path / "shelf") as db:
        demo = db.add(DEMO)
        db.mark_opened(demo.id)
        assert resume(db, DEMO) == DEMO.resolve()
        path = tmp_path / "book.md"
        path.write_text("# The hills", encoding="utf8")
        book = db.add(path)
        assert resume(db, DEMO) is None
        db.mark_opened(book.id)
        db.mark_opened(demo.id)
        assert resume(db, DEMO) == path
