"""Regenerate the two README examples with 'uv run python docs/capture.py'."""

import asyncio
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from peruse.app import App
from peruse.library import Library
from peruse.model import Metadata, Position
from peruse.screen import THEMES, Screen
from peruse.shelf import DEMO


# These samples use 10×21 cells and the standard xterm 256-color palette.
def color(index):
    if index >= 232:
        return "#" + f"{8 + 10 * (index - 232):02x}" * 3
    levels = [0, 95, 135, 175, 215, 255]
    return "#" + "".join(f"{levels[(index - 16) // base % 6]:02x}" for base in (36, 6, 1))


def write(screen: Screen, name: str):
    fg, bg, accent, muted, *_ = THEMES[screen.theme]
    width, height = screen.w * 10, screen.h * 21 + 22
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" rx="10" fill="{color(bg)}"/>',
        '<g font-size="16" font-family="SFMono-Regular, Consolas, DejaVu Sans Mono, monospace" xml:space="preserve">',
    ]
    for y, pieces in enumerate(screen.lines):
        for p in pieces:
            style = p.style.split()
            ink = muted if "muted" in style else accent if set(style) & {"accent", "link"} else fg
            attributes = [
                f'x="{p.x * 10}"',
                f'y="{y * 21 + 26}"',
                f'fill="{color(ink)}"',
                f'textLength="{p.width * 10}"',
                'lengthAdjust="spacingAndGlyphs"',
            ]
            for code, attr in (
                ("bold", 'font-weight="bold"'),
                ("italic", 'font-style="italic"'),
                ("link", 'text-decoration="underline"'),
            ):
                if code in style:
                    attributes.append(attr)
            value = escape(p.text).replace(" ", "&#160;")
            parts.append(f"<text {' '.join(attributes)}>{value}</text>")
    parts.append("</g></svg>")
    Path(__file__).with_name(name + ".svg").write_text("\n".join(parts) + "\n", encoding="utf-8")


async def capture(root):
    with Library(root) as db:
        db.set_setting("introduced", True)
        app = App(db)
        app.prefs.theme = "Dusk"
        app.start(DEMO)
        await asyncio.gather(*app.jobs)
        write(app.draw(86, 24), "reading")
        await app.shutdown()
        for i, (title, author, extension, progress) in enumerate(
            [
                ("The Raven", "Edgar Allan Poe", "epub", 1),
                ("The Voyage Out", "Virginia Woolf", "epub", 0),
                ("Calculus Made Easy", "Silvanus P. Thompson", "pdf", 0.17),
                ("Middlemarch", "George Eliot", "epub", 0.42),
            ]
        ):
            source = root / f"book{i}.{extension}"
            source.write_bytes(title.encode())
            item = db.add(source, Metadata(title, author))
            if progress:
                db.save(item.id, Position(), progress)
        db.set_favorite(item.id, True)
        app = App(db)
        app.prefs.theme = "Dusk"
        app.start()
        write(app.draw(86, 16), "library")
        await app.shutdown()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        asyncio.run(capture(Path(tmp)))
