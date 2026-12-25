"""Build a relocatable, native Peruse directory for the host platform."""

import os
import shutil
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

# Compile Peruse itself. Keep third-party Python code in its original bytecode
# form, especially MuPDF's generated bindings. Their native libraries and the
# Python runtime ship beside the executable, with no extraction on startup.
VENDORS = (
    "PIL",
    "charset_normalizer",
    "libarchive",
    "lxml",
    "markdown_it",
    "mdit_py_plugins",
    "mdurl",
    "prompt_toolkit",
    "pymupdf",
    "regex",
    "striprtf",
    "wcwidth",
)


def build():
    root = Path(__file__).resolve().parents[1]
    command = [
        sys.executable,
        "-m",
        "nuitka",
        "--mode=standalone",
        "--output-dir=build/native",
        "--output-filename=peruse" + (".exe" if os.name == "nt" else ""),
        "--update-check=never",
        "--assume-yes-for-downloads",
        "--lto=no",
        # MuPDF embeds a ZIP inside its ELF data. Nuitka interprets that
        # as a trailing ZIP overlay, truncating ELF sections before patchelf.
        # This library needs no RPATH changes. Copy the wheel file verbatim.
        *(["--noinclude-dlls=libmupdf.so.*"] if sys.platform == "linux" else []),
        "--jobs=4",
        "--include-package=peruse",
        "--include-data-files=src/peruse/the-night-ferry.md=the-night-ferry.md",
        "--include-package-data=charset_normalizer",
        "--include-package-data=wcwidth",
        "--nofollow-import-to=tkinter",
        "--nofollow-import-to=pygments",
        "--report=build/native/report.xml",
        *(f"--noinclude-custom-mode={name}:bytecode" for name in VENDORS),
        "packaging/launcher.py",
    ]
    subprocess.run(command, cwd=root, check=True)
    if sys.platform == "linux":
        package = distribution("pymupdf").locate_file("pymupdf")
        (library,) = package.glob("libmupdf.so.*")
        shutil.copy(library, root / "build/native/launcher.dist")


if __name__ == "__main__":
    build()
