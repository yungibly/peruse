"""The command finder doubles as a runnable shortcut reference."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    key: str
    label: str
    aliases: tuple[str, ...] = ()

    @property
    def display(self):
        return DISPLAY.get(self.key, self.key)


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
}


def commands(context: str) -> list[Command]:
    if context == "welcome":
        return [
            Command("o", "Open a book or folder"),
            Command("d", "Read the sample story"),
            Command("R", "Manage tracked folders"),
            Command("r", "Refresh folders"),
            Command(",", "Reading preferences"),
            Command("q", "Quit"),
        ]
    if context == "shelf":
        return [
            Command("enter", "Read selected book"),
            Command("/", "Search title, author, series or path"),
            Command("o", "Open a file or folder"),
            Command("c", "Continue most recent book"),
            Command("f", "Show shelves, reading status or favorites"),
            Command("S", "Add to or remove from a shelf"),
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
            Command(",", "Reading preferences"),
            Command("q", "Quit"),
        ]
    if context == "files":
        return [
            Command("enter", "Open selected file or folder"),
            Command("a", "Add and track this entire folder"),
            Command("g", "Open by path"),
            Command("left", "Parent folder"),
            Command("~", "Home folder"),
            Command(".", "Show or hide hidden files"),
            Command("/", "Filter names"),
            Command("escape", "Back"),
        ]
    if context == "picture":
        return [
            Command(" ", "Next page"),
            Command("backspace", "Previous page"),
            Command("+", "Zoom in"),
            Command("-", "Zoom out"),
            Command("0", "Fit page"),
            Command("left", "Pan with arrows or h j k l"),
            Command("p", "Return to text"),
            Command("O", "Recognize text with Tesseract"),
        ]
    return [
        Command(" ", "Next page   →  l", ("right", "l", "pagedown", "c-f")),
        Command("left", "Previous page   h  PgUp", ("h", "backspace", "pageup", "c-b")),
        Command("down", "Next line   j", ("j",)),
        Command("up", "Previous line   k", ("k",)),
        Command("c-d", "Half a page down"),
        Command("c-u", "Half a page up"),
        Command("tab", "Library", ("escape",)),
        Command("o", "Open a file or folder"),
        Command("r", "Reload current file"),
        Command("t", "Table of contents"),
        Command("L", "Next chapter", ("]",)),
        Command("H", "Previous chapter", ("[",)),
        Command("g", "Go to chapter, page or percent"),
        Command("home", "Beginning of book"),
        Command("G", "End of book", ("end",)),
        Command("/", "Find in book"),
        Command("n", "Next match"),
        Command("N", "Previous match"),
        Command("u", "Jump back", ("c-o",)),
        Command("U", "Jump forward"),
        Command("enter", "Follow link, footnote or illustration", ("f",)),
        Command("p", "Original page or illustration"),
        Command("O", "Recognize scanned text"),
        Command("v", "Select lines to highlight, copy or annotate"),
        Command("b", "Toggle bookmark"),
        Command("a", "Add note"),
        Command("B", "Bookmarks, notes and export"),
        Command("d", "Look up word in dictionary"),
        Command("i", "Book details and time read"),
        Command("S", "Add to or remove from a shelf"),
        Command("*", "Toggle favorite"),
        Command("F", "Mark finished or return to reading"),
        Command("s", "Show or hide progress", ("z",)),
        Command("+", "Wider column", ("=",)),
        Command("-", "Narrower column"),
        Command("2", "Toggle two columns on wide terminals"),
        Command("c", "Cycle color theme"),
        Command("m", "Toggle time remaining"),
        Command("A", "Start or pause automatic scrolling"),
        Command(",", "Reading preferences"),
        Command("q", "Save and quit"),
    ]
