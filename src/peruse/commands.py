"""The command finder doubles as a runnable shortcut reference."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    key: str
    label: str
    aliases: tuple[str, ...] = ()
    keywords: str = ""

    @property
    def display(self):
        return "  ".join(DISPLAY.get(key, key) for key in (self.key, *self.aliases[:2]))


DISPLAY = {
    " ": "Space",
    "escape": "Esc",
    "tab": "Tab",
    "enter": "Enter",
    "backspace": "⌫",
    "left": "←",
    "right": "→",
    "down": "↓",
    "up": "↑",
    "home": "Home",
    "end": "End",
    "c-i": "Ctrl+I",
    "c-o": "Ctrl+O",
    "c-d": "Ctrl+D",
    "c-u": "Ctrl+U",
    "c-f": "Ctrl+F",
    "c-p": "Ctrl+P",
    "c-b": "Ctrl+B",
    "pageup": "PgUp",
    "pagedown": "PgDn",
}


def commands(context: str) -> list[Command]:
    if context == "welcome":
        return [
            Command("o", "Open a book or folder"),
            Command("g", "Open by path"),
            Command("d", "Read the sample story"),
            Command("R", "Manage tracked folders"),
            Command("r", "Refresh folders"),
            Command(",", "Reading preferences", keywords="settings options customize appearance"),
            Command("q", "Quit"),
        ]
    if context == "shelf":
        return [
            Command("enter", "Read selected book"),
            Command("e", "Book actions"),
            Command("/", "Search title, author, series or path"),
            Command("o", "Open a file or folder"),
            Command("c", "Continue most recent book"),
            Command("f", "Filter by shelf, status, author, series, folder or format"),
            Command("S", "Add to or remove from a shelf"),
            Command("x", "Select a book for group actions"),
            Command("X", "Select or clear all results"),
            Command("I", "Reading overview and statistics"),
            Command("s", "Sort library"),
            Command("*", "Toggle favorite"),
            Command("F", "Mark finished or return to reading"),
            Command("i", "Book details and time read"),
            Command("B", "All bookmarks and notes"),
            Command("r", "Refresh tracked folders"),
            Command("R", "Manage tracked folders"),
            Command("E", "View import errors"),
            Command("D", "Forget book and annotations"),
            Command("d", "Open the sample story"),
            Command(",", "Reading preferences", keywords="settings options customize appearance"),
            Command("q", "Quit"),
        ]
    if context == "files":
        return [
            Command("enter", "Open selected file or folder"),
            Command("e", "File or folder actions"),
            Command("a", "Add and track this entire folder"),
            Command("R", "Manage tracked folders"),
            Command("g", "Open by path"),
            Command("left", "Parent folder"),
            Command("~", "Home folder"),
            Command(".", "Show or hide hidden files"),
            Command("/", "Filter names"),
            Command("escape", "Back"),
        ]
    if context == "picture":
        return [
            Command(" ", "Next screen or page"),
            Command("backspace", "Previous screen or page"),
            Command("+", "Zoom in"),
            Command("-", "Zoom out"),
            Command("0", "Fit page"),
            Command("w", "Fit to width"),
            Command("D", "Toggle night view", keywords="dark invert paper colors"),
            Command("pagedown", "Next whole page"),
            Command("pageup", "Previous whole page"),
            Command("down", "Pan or turn page", ("j",), "arrows drag scroll"),
            Command("p", "Return to text", keywords="reflow close"),
            Command("O", "Recognize text with Tesseract", keywords="ocr"),
        ]
    return [
        Command("tab", "Library", ("escape",)),
        Command("c-p", "Switch books", keywords="recent history previous"),
        Command("t", "Table of contents", keywords="toc outline chapters"),
        Command("/", "Find in book", keywords="search text regex"),
        Command("g", "Go to chapter, page or percent", keywords="goto jump"),
        Command(
            "B", "Bookmarks, notes and export", keywords="marks highlights annotations markdown"
        ),
        Command(
            ",",
            "Reading preferences",
            keywords="settings options customize appearance margins font spacing mouse colors illustrations speed pace justification compact",
        ),
        Command("o", "Open a file or folder"),
        Command(".", "Browse this book’s folder", keywords="directory siblings"),
        Command("q", "Save and quit", keywords="exit close"),
        Command(" ", "Next page", ("right", "l", "pagedown", "c-f")),
        Command("left", "Previous page", ("h", "backspace", "pageup", "c-b")),
        Command("down", "Next line", ("j",)),
        Command("up", "Previous line", ("k",)),
        Command("c-d", "Half a page down"),
        Command("c-u", "Half a page up"),
        Command("L", "Next chapter", ("]",)),
        Command("H", "Previous chapter", ("[",)),
        Command("home", "Beginning of book", keywords="front matter cover"),
        Command("J", "Start of text"),
        Command("G", "End of book", ("end",)),
        Command("n", "Next match"),
        Command("N", "Previous match"),
        Command("u", "Jump back", ("c-o",)),
        Command("U", "Jump forward"),
        Command("enter", "Follow link, footnote or illustration", ("f",)),
        Command("p", "Original page or illustration", keywords="picture image zoom pdf"),
        Command("P", "Browse pages", keywords="grid thumbnails overview contact sheet pdf"),
        Command("O", "Recognize scanned text", keywords="ocr tesseract"),
        Command(
            "v", "Select a passage to highlight, copy or annotate", keywords="clipboard quotation"
        ),
        Command("V", "Focus on a paragraph", keywords="sentence line dim guided reading"),
        Command("b", "Toggle bookmark"),
        Command("a", "Add note"),
        Command("d", "Look up word in dictionary", keywords="define definition"),
        Command("r", "Reload current file"),
        Command("i", "Book details and time read"),
        Command("S", "Add to or remove from a shelf"),
        Command("*", "Toggle favorite"),
        Command("F", "Mark finished or return to reading"),
        Command("s", "Show or hide progress", ("z",), "footer status quiet distraction free zen"),
        Command("+", "Wider column", ("=",), "width"),
        Command("-", "Narrower column", keywords="width"),
        Command("2", "Toggle two columns on wide terminals", keywords="spread double"),
        Command("c", "Cycle color theme", keywords="dark light paper dusk midnight"),
        Command("m", "Toggle time remaining"),
        Command("A", "Start or pause automatic scrolling"),
    ]
