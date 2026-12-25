"""Reflow properties. These tests compare source coordinates, not just a picture."""

from __future__ import annotations

import random
import threading

import pytest
from PIL import Image

from peruse.find import find
from peruse.layout import Layout, cells, cut, geometry, wrap
from peruse.model import Block, Book, BookError, Metadata, Position, Section
from peruse.pictures import Picture, Viewer
from peruse.screen import Renderer, Screen


def test_unicode_wrap_preserves_clusters_and_source_indices():
    rng = random.Random(983)
    chars = ["字", "是", "）", "é", "e\u0301", "Ā", "☺️", "👨‍👩‍👧", "w", " ", "…", "ㅇ", "क"]
    for _ in range(500):
        text = "".join(rng.choice(chars) for _ in range(rng.randrange(1, 160)))
        width = rng.randrange(5, 45)
        lines = list(wrap(Block(text), 0, 0, width))
        assert all(cells(line.text) <= width for line in lines)
        assert "".join(line.text for line in lines).replace(" ", "") == text.replace(" ", "")
        for row in lines:
            assert text[row.pos.offset : row.end] == row.text
            assert not row.text.startswith(("\u0301", "\u200d", "\ufe0f"))
            assert not row.text.endswith("\u200d")
    assert cut("a界b", 2) == "a"
    assert cut("e\u0301x", 1) == "e\u0301"


def test_whitespace_and_long_unbroken_words():
    for text in ["a" * 1000, " " * 50 + "one     word  ", "\tα\n      b", "    abc\n\n  def"]:
        for kind in ["pre", "p", "quote"]:
            lines = list(wrap(Block(text, kind), 4, 5, 12))
            assert all(cells(line.text + line.prefix) <= 12 for line in lines)
            assert "".join(row.text for row in lines).replace(" ", "") == "".join(text.split())
            if kind == "pre":
                assert "".join(row.text for row in lines) == text.replace("\n", "").replace(
                    "\t", " "
                )


def test_opening_quotes_stay_with_their_text_at_cjk_line_breaks():
    text = (
        "雨が止んだころ、港に小さな船が一隻戻ってきた。「この本を読んでください」と船頭は笑った。"
    )
    for width in range(10, 75):
        lines = list(wrap(Block(text), 1, 1, width))
        assert "".join(row.text for row in lines) == text
        for row in lines:
            assert cells(row.text) <= width
            assert text[row.pos.offset : row.end] == row.text
            assert not row.text.endswith("「")
            assert not row.text.startswith(("」", "。", "、", "\u3099"))


def test_large_paragraph_wraps_on_demand_and_preserves_every_row_in_both_directions():
    text = "朝の雨が止んだ。「旅に出よう。」A boat departed. " * 500
    paragraph = Block(text)
    blocks = [Block("Beginning"), paragraph, Block("After")]
    book = Book(Metadata("Novel"), [Section("Chapter", blocks)])
    layout = Layout(book, 34)
    assert len(layout.page(Position(), 20).rows) == 20
    assert layout._cache[0, 1].pending is not None
    expected = [row for i, block in enumerate(blocks) for row in wrap(block, 0, i, 34)]
    middle = Position(0, 1, len(text) // 2)
    assert layout.move(middle, 0) == max(row.pos for row in expected if row.pos <= middle)
    forward = [row for row in layout._walk(Position(), 1) if row]
    assert forward == expected
    fresh = Layout(book, 34)
    reverse = [row for row in fresh._walk(Position(0, 2), -1) if row]
    assert reverse == expected[::-1]


def test_screen_diff_and_control_filter():
    screen = Screen(25, 4, plain=True)
    screen.put(0, 1, "\x1b]52;foo\x07\x9bα\u202e")
    screen.put(2, 3, "wide 界", "link", action="click")
    renderer = Renderer()
    first = renderer.diff(screen)
    assert (
        "\033]" not in first
        and "\x07" not in first
        and "\x9b" not in first
        and "\u202e" not in first
    )
    assert "38;5" not in first and "wide" in first
    assert "wide" not in renderer.diff(screen)
    assert screen.clicked(2, 9) == "click" and screen.clicked(2, 10) is None
    screen.clear_row(2)
    assert screen.clicked(2, 9) is None


@pytest.mark.parametrize("compact", [True, False])
@pytest.mark.parametrize("width,height", [(12, 5), (23, 10), (65, 22), (105, 37)])
def test_no_skipped_or_duplicate_text_when_paging(width, height, compact):
    sections = [
        Section(
            str(i),
            [
                Block(f"Heading {i}", "h2"),
                Block("αβγ wind " * 45),
                Block("one verse\ntwo verse", "verse"),
                Block("Picture", "image", image="id"),
                Block("longword" * 18),
            ],
        )
        for i in range(6)
    ]
    layout = Layout(Book(Metadata("Book"), sections), width, compact)
    target = [
        row
        for i, section in enumerate(sections)
        for j, b in enumerate(section.blocks)
        for row in wrap(b, i, j, width)
    ]
    pos = Position()
    actual = []
    while pos is not None:
        leaf = layout.page(pos, height, thumbnails=height // 3)
        actual.extend(row for row in leaf.rows if row)
        assert leaf.after is None or leaf.after > pos
        assert len(leaf.rows) <= height
        pos = leaf.after
    assert actual == target


def test_search_has_source_offsets_and_can_stop():
    text = "Come to Straße. STRASSE!\n漢字"
    book = Book(Metadata("Test"), [Section("s", [Block(text)])])
    stop = threading.Event()
    hits = find(book, "strasse", False, stop)
    assert [text[h.pos.offset : h.pos.offset + h.length] for h in hits] == ["Straße", "STRASSE"]
    assert find(book, "漢.", True, stop)[0].length == 2
    assert not find(book, "^", True, stop)
    with pytest.raises(BookError, match="Invalid"):
        find(book, "[", True, stop)
    stop.set()
    assert not find(book, "Come", False, stop)


@pytest.mark.parametrize("method", ["kitty", "iterm", "ansi", "mono"])
def test_image_protocol_and_cache(method, monkeypatch):
    monkeypatch.setenv("PERUSE_GRAPHICS", method)
    opened = []

    def page(index, width):
        opened.append(index)
        return Image.new("RGBA", (320, 160), (18, 54, 76, 120))

    book = Book(Metadata("Test"), [Section("s", [])], page=page)
    viewer = Viewer(book)
    screen = Screen(60, 16)
    picture = Picture(0)
    viewer.draw(screen, picture)
    if method == "kitty":
        assert "\033_Ga=T" in screen.graphic
    elif method == "iterm":
        assert "1337;File=" in screen.graphic
    else:
        assert any(screen.lines)
        assert not screen.graphic
    picture.adjust("+")
    picture.adjust("right")
    viewer.draw(screen, picture)
    assert opened == [0]
    assert picture.zoom > 1 and picture.x > 0.5
    picture.adjust("0")
    assert picture.zoom == 1


def test_adaptive_columns():
    assert len(geometry(99, 24, 68, True)[0]) == 1
    xs, width, top, height = geometry(142, 32, 68, True)
    assert len(xs) == 2 and xs[1] + width <= 142 and xs[0] + width < xs[1]
    assert top + height <= 31


def test_last_page_includes_final_line_for_every_height():
    book = Book(Metadata("Test"), [Section("1", [Block("x" * n) for n in range(1, 51)])])
    layout = Layout(book, 20)
    for height in range(5, 60):
        assert layout.page(layout.end(height), height).after is None


def test_heading_and_single_orphan_move_together():
    book = Book(
        Metadata("Test"),
        [Section("s", [Block("opening\ntext"), Block("Chapter", "h1"), Block("word " * 30)])],
    )
    layout = Layout(book, 20)
    page = layout.page(Position(), 7)
    assert page.after == Position(0, 1)


def test_omitted_plates_keep_offsets_without_adding_blank_lines():
    missing = Block("", "placeholder")
    book = Book(
        Metadata("Test"),
        [
            Section("One", [Block("Before"), missing, missing, Block("After"), missing]),
            Section("Two", [missing, Block("Next"), missing]),
        ],
    )
    layout = Layout(book, 40)
    leaf = layout.page(Position(), 10)
    assert [row.text if row else None for row in leaf.rows] == [
        "Before",
        None,
        "After",
        None,
        None,
        "Next",
    ]
    assert layout.clamp(Position(0, 1, 12)) == Position(0, 3)
    assert layout.clamp(Position(1, 2)) == Position(1, 1)
    assert layout.move(Position(0, 3), 1) == Position(1, 1)
    assert layout.move(Position(1, 1), -2) == Position()
    assert layout.backfill(Position(1, 1), 3) == Position()


def test_only_complete_verse_lines_use_the_margin():
    line = "Deep into that darkness peering, long I stood there wondering, fearing,"
    long = line + " A much longer line continues."
    verse = Block(f"{line}\n{long}", "verse")
    rows = list(wrap(verse, 0, 0, 68, verse_margin=10))
    assert rows[0].text == line
    assert len(rows) == 3 and len(rows[-1].prefix) > len(rows[1].prefix)
    assert all(cells(row.prefix + row.text) <= 68 for row in rows[1:])
    assert all(verse.text[row.pos.offset : row.end] == row.text for row in rows)
    assert list(wrap(Block(line), 0, 0, 68, verse_margin=10)) == list(wrap(Block(line), 0, 0, 68))


def test_image_and_caption_share_space_and_turn_together():
    image = Block("Plate", "image", image="source")
    caption = Block("First\nSecond", "caption")
    blocks = [Block("Introduction"), image, caption, Block("After")]
    layout = Layout(Book(Metadata("Title"), [Section("Gallery", blocks)]), 50)
    first = layout.page(Position(), 7, thumbnails=3)
    assert first.after == Position(0, 1)
    second = layout.page(first.after, 7, thumbnails=3)
    assert [r.text for r in second.rows if r] == ["Plate", "First", "Second"]
    tight = layout.page(Position(), 8, thumbnails=3)
    assert tight.after == Position(0, 3)
    tall = layout.page(first.after, 6, thumbnails=4)
    assert tall.after == Position(0, 2, len("First\n"))


def test_focus_passages_respect_dialogue_names_stanzas_and_cjk():
    sentences = [
        "“My dear Mr. Bennet,” she said in a quiet voice, “are you listening?”",
        "He looked up from his long letter and nodded in reply.",
        "She folded her hands together, then began again.",
    ]
    verse = "First line.\nSecond line.\nThird line."
    cjk = "雨が降る。風が吹く。海が見える。" * 4
    blocks = [
        Block("Opening", "h2"),
        Block(" ".join(sentences)),
        Block("·", "rule"),
        Block(verse, "verse"),
        Block(cjk),
    ]
    layout = Layout(Book(Metadata("Story"), [Section("Chapter", blocks)]), 16)
    rows = [row for row in layout.page(Position(), 100).rows if row]
    passages = layout.passages(rows)
    assert [
        blocks[start.block].text[start.offset : end.offset].strip() for start, end in passages
    ] == sentences + [verse] + ["雨が降る。", "風が吹く。", "海が見える。"] * 4


def test_late_search_and_illustration_captions():
    book = Book(
        Metadata("Test"),
        [Section("s", [Block("Prince " * 3100), Block("A square with width", "image")])],
    )
    hits = find(book, "prince", False, threading.Event())
    assert len(hits) == 3100
    assert hits.nearest(Position(0, 0, 3000 * 7)) == 3000
    assert hits[-1].pos.offset == 3099 * 7
    assert find(book, "square", False, threading.Event())[0].pos == Position(0, 1, 2)


def test_small_character_art_scans_and_zoom(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.setenv("PERUSE_GRAPHICS", "ansi")
    widths = []

    def page(index, width):
        widths.append(width)
        return Image.new("RGB", (1, 1), "red")

    book = Book(Metadata("Test"), [Section("s", [])], page=page)
    viewer = Viewer(book)
    picture = Picture(0)
    viewer.draw(Screen(100, 35), picture)
    assert widths[0] <= 400
    picture.x = picture.y = 1
    picture.zoom = 8
    viewer.draw(Screen(100, 35), picture)
    assert widths[-1] > widths[0]
    assert "255;0;0" in viewer.rows[0]
