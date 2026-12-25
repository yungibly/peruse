"""Build standalone archives with notices and matching dependency sources."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
from importlib import metadata
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
RELEASE = f"https://github.com/yungibly/peruse/releases/tag/v{VERSION}"
OUT = ROOT / "dist"


def packages():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    entries = {p["name"]: p for p in lock}
    project = entries["peruse-reader"]
    if project["version"] != VERSION:
        raise ValueError("Version mismatch in uv.lock")
    queue = [*project["dependencies"], *project["optional-dependencies"]["comics"]]
    queue.append({"name": "nuitka"})
    chosen = {}
    while queue:
        name = queue.pop()["name"]
        if name not in chosen:
            chosen[name] = entries[name]
            queue.extend(chosen[name].get("dependencies", []))
    return chosen


def notices(root):
    target = root / "licenses"
    target.mkdir(exist_ok=True)
    runtime = next(
        p / "LICENSE.txt"
        for p in [Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix)]
        if (p / "LICENSE.txt").is_file()
    )
    shutil.copyfile(runtime, target / "Python.txt")
    manifest = [
        f"Peruse {VERSION}   GNU AGPL version 3",
        "",
        "Complete source and build instructions",
        RELEASE,
        "",
        "This distribution includes PyMuPDF and MuPDF from Artifex Software under the GNU AGPL v3.",
        "There is no warranty. See LICENSE and the accompanying third-party notices.",
        "",
        f"Python {sys.version.split()[0]}",
    ]
    for name, pkg in sorted(packages().items()):
        dist = metadata.distribution(name)
        if pkg["version"] != dist.version:
            raise ValueError(f"{name} is not the locked version")
        manifest.append(f"{name} {dist.version}")
        found = False
        for part in dist.files or ():
            if ".dist-info" not in str(part) and not str(part).startswith("mdit_py_plugins/"):
                continue
            if not any(t in str(part).lower() for t in ("licen", "copying", "notice")):
                continue
            filename = target / name / Path(*part.parts[1:])
            filename.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(part.locate(), filename)
            found = True
        if not found:
            raise ValueError(f"No notices for {name}")
    (root / "NOTICE.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    for name in ("LICENSE", "README.md", "docs/guide.md"):
        shutil.copy(ROOT / name, root)


def archive(platform):
    folder = ROOT / "build/native/launcher.dist"
    for file in ("peruse.exe" if sys.platform == "win32" else "peruse", "the-night-ferry.md"):
        if not (folder / file).is_file():
            raise FileNotFoundError(file)
    notices(folder)
    name = f"peruse-{platform}"
    with tempfile.TemporaryDirectory() as temp:
        shutil.copytree(folder, Path(temp) / name, symlinks=True)
        kind = "zip" if sys.platform == "win32" else "gztar"
        shutil.make_archive(str(OUT / name), kind, temp, name)


def sources():
    with tempfile.TemporaryDirectory() as temp:
        bundles = {name: pkg["sdist"] for name, pkg in packages().items()}
        # The Python source distribution downloads MuPDF during its build.
        # Include that exact upstream source tree as well as the bindings.
        if "pymupdf-1.28.2.tar.gz" not in bundles["pymupdf"]["url"]:
            raise ValueError("Check the matching MuPDF version in PyMuPDF setup.py")
        bundles["mupdf"] = {
            "url": "https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz",
            "hash": "sha256:44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156",
        }
        for name, source in sorted(bundles.items()):
            filename = Path(temp) / source["url"].split("/")[-1]
            print(filename.name, flush=True)
            with urlopen(source["url"], timeout=120) as response, filename.open("wb") as f:
                shutil.copyfileobj(response, f)
            with filename.open("rb") as f:
                if "sha256:" + hashlib.file_digest(f, "sha256").hexdigest() != source["hash"]:
                    raise ValueError(f"Checksum mismatch for {name}")
        with tarfile.open(OUT / "dependency-sources.tar", "w") as bundle:
            bundle.add(temp, arcname="dependency-sources")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Platform label or 'sources'")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    if args.target == "sources":
        sources()
    else:
        archive(args.target)
