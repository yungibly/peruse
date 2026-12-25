"""Build a relocatable, native Peruse directory for the host platform."""

import os
import subprocess
import sys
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


if __name__ == "__main__":
    build()
