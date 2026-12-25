"""Exercise the relocated executable outside the checkout, without Python on PATH."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from archive import VERSION


def check(exe):
    with tempfile.TemporaryDirectory(prefix="reading room ") as temp:
        folder = Path(temp)
        env = dict(os.environ, PERUSE_HOME=str(folder / "Shelf"), PYTHONUTF8="1")
        for name in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME"):
            env.pop(name, None)
        env["PATH"] = os.defpath

        def run(*args):
            print(exe, *args, flush=True)
            result = subprocess.run(
                [exe, *args], env=env, cwd=folder, check=True, capture_output=True, timeout=40
            )
            return result.stdout.decode("utf-8")

        assert run("--version").strip() == f"peruse {VERSION}"
        assert ".epub" in run("--formats")
        assert "pears" in run("--print", exe.parent / "the-night-ferry.md")
        book = folder / "Night train.epub"
        with ZipFile(book, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="b.opf"/></rootfiles></container>',
            )
            z.writestr(
                "b.opf",
                """<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Night train</dc:title></metadata>
              <manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest>
              <spine><itemref idref="a"/></spine></package>""",
            )
            z.writestr(
                "a.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Lanterns in the mist.</p></body></html>',
            )
        assert "Lanterns" in run("--print", book)
        with pymupdf.open() as doc:
            doc.new_page().insert_text((72, 72), "Last stop")
            doc.save(folder / "Station.pdf")
        assert "Last stop" in run("--print", "Station.pdf")
        run("--add", book, "Station.pdf")
        listing = run("--list")
        assert "Night train" in listing and "Station" in listing, listing


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]).resolve(strict=True))
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode("utf-8", "replace"), file=sys.stderr)
        raise
