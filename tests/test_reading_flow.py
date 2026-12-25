"""First opens, navigation and page composition for reflowable books."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import pytest

from peruse.formats import ebooks
from peruse.layout import Layout, cells, wrap
from peruse.library import Item, Library, Progress
from peruse.model import Block, Book, Entry, Metadata, Position, Section
from peruse.pictures import Picture
from peruse.reading import Preferences, Reading
from peruse.screen import Screen


def _epub(folder, body, nav="", guide=""):
    path = folder / "story.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "OPS/story.opf",
            f"""<package>
            <metadata><title>The Crossing</title></metadata>
            <manifest>
              <item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>
              <item id="nav" href="nav/index.xhtml" media-type="application/xhtml+xml" properties="nav"/>
            </manifest>
            <spine><itemref idref="text"/></spine>
            <guide><reference type="text" href="{guide}"/></guide>
            </package>""",
        )
        archive.writestr("OPS/text.xhtml", f"<html><body>{body}</body></html>")
        archive.writestr("OPS/nav/index.xhtml", f"<html><body>{nav}</body></html>")
    return closing(ebooks.open_book(path))


def _item(book):
    return Item(1, Path("book.epub"), book.meta, 1, 0, False, "new", 0, Position(), 0, False)


@pytest.mark.parametrize(
    ("landmark", "guide", "destination"),
    [
        ("../text.xhtml#one", "text.xhtml#two", Position(0, 1)),
        ("../text.xhtml#missing", "text.xhtml#two", Position(0, 3)),
        ("", "text.xhtml#one", Position(0, 1)),
        ("../text.xhtml#missing", "text.xhtml#missing", None),
    ],
)
def test_first_open_prefers_epub_landmarks_then_guide(tmp_path, landmark, guide, destination):
    source = '<p>Copyright</p><h2 id="one">One</h2><p>Story.</p><h2 id="two">Two</h2>'
    nav = f"""
    <nav epub:type="landmarks"><a epub:type="bodymatter" href="{landmark}">Read</a></nav>
    <nav epub:type="page-list"><a href="../text.xhtml#two">2</a></nav>
    """
    with _epub(tmp_path, source, nav, guide) as book:
        assert book.start == destination
        assert [e.title for e in book.toc] == ["One", "Two"]
        item = _item(book)
        assert Reading(book, item, Preferences(), []).pos == (destination or Position())
        for saved in (Position(), Position(0, 2, 3)):
            previous = replace(item, pos=saved, opened=4, status="reading")
            assert Reading(book, previous, Preferences(), []).pos == saved


def test_inline_bodymatter_respects_first_section_and_preserves_front_matter():
    book = ebooks.html_book(
        '<p>Introduction</p><section epub:type="bodymatter chapter"><p>First</p></section>'
        '<section epub:type="bodymatter"><p>Second</p></section>',
        "Book",
    )
    assert book.start == Position(0, 1)
    assert Progress(book).position(0) == book.start
    assert book.sections[0].blocks[0].text == "Introduction"


def test_gutenberg_text_progress_and_license_are_separate():
    book = ebooks.html_book(
        '<header id="pg-header"><h2>The Project Gutenberg eBook of A Voyage</h2>'
        f"<p>{'notice ' * 960}</p></header>"
        "<h2>Contents</h2><h2>Prologue</h2><p>The journey.</p>"
        '<footer id="pg-footer"><p>*** END OF THE PROJECT GUTENBERG EBOOK A VOYAGE ***</p>'
        f"<p>{'license ' * 960}</p></footer>",
        "A Voyage",
    )
    assert book.start == Position(0, 3)
    assert book.backmatter == Position(0, 5)
    progress = Progress(book)
    assert progress.position(0) == book.start
    assert progress.position(1) == Position(0, 4, len("The journey."))
    assert progress.fraction(Position()) == progress.fraction(book.start) == 0
    assert progress.fraction(book.backmatter) == 1
    for spread in [False, True]:
        reader = Reading(book, _item(book), Preferences(spread=spread), [])
        reader.draw(screen := Screen(150, 28))
        assert "The journey." in screen.text() and "license" not in screen.text()
        assert reader.estimate() == "1 min left"
        assert reader.after is None and not reader.turn(1)
        reader.end()
        assert reader.pos == book.start
        reader.move_to(book.backmatter, True)
        reader.draw(screen := Screen(150, 28))
        assert "license" in screen.text() and "License" in screen.text()
        assert reader.jump_history(True) and reader.pos == book.start


def test_ordinary_books_keep_their_preface_and_footer():
    book = ebooks.html_book(
        '<header id="pg-header">Introduction</header><h2>Chapter I</h2><p>Prose</p>'
        '<footer id="pg-footer">Notes</footer>',
        "Original",
    )
    assert book.start is None and book.backmatter is None


def test_opening_heading_replaces_duplicate_footer_but_keeps_progress_controls():
    opening = Position(0, 1)
    book = Book(
        Metadata("Travel"),
        [
            Section(
                "Travel",
                [
                    Block("Preface"),
                    Block("\n\nCHAPTER I.", "h2"),
                    Block("harbour " * 22000),
                ],
            )
        ],
        [Entry("Chapter I", opening)],
        start=opening,
    )
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(first := Screen(80, 24))
    assert "CHAPTER I." in first.text() and not first.lines[-1]
    reader.draw(settings := Screen(80, 24), preview_footer=True)
    assert settings.text().splitlines()[-1].strip() == "0%"
    reader.prefs.minutes = True
    reader.draw(timed := Screen(80, 24))
    assert "left" in timed.text().splitlines()[-1]
    reader.prefs.minutes = False
    assert reader.turn(1)
    reader.draw(second := Screen(80, 24))
    footer = second.text().splitlines()[-1]
    assert "Chapter I" in footer and "<1%" in footer
    assert second.clicked(23, footer.index("Chapter")) == ("key", "t")
    assert second.clicked(23, footer.index("%")) == ("key", "g")
    reader.move_to(Position(), True)
    reader.draw(front := Screen(80, 24))
    assert "Front matter" in front.text().splitlines()[-1]


def test_visible_heading_does_not_repeat_at_later_chapter_or_end():
    second = Position(0, 2)
    blocks = [Block("A", "h1"), Block("tide " * 500), Block("Bay", "h2"), Block("low " * 500)]
    book = Book(
        Metadata("Harbour"),
        [Section("Bay", blocks)],
        [Entry("A", Position()), Entry("Bay", second)],
    )
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(first := Screen(80, 24))
    assert not first.lines[-1]
    reader.move_to(second, True)
    reader.draw(page := Screen(80, 24))
    assert page.text().count("Bay") == 1
    assert page.text().splitlines()[-1].strip().endswith("%")
    reader.end()
    reader.draw(last := Screen(80, 24))
    assert "Bay" in last.text() and "End" in last.text().splitlines()[-1]


@pytest.mark.parametrize("cols,rows,count", [(80, 24, 3), (116, 32, 4)])
def test_opening_stanzas_keep_their_last_line_across_turn_and_resume(cols, rows, count):
    start = Position(0, 1)
    blocks = [Block("Preface"), Block("\n\nThe Poem", "h2")]
    for i in range(9):
        blocks.append(Block(f"{i} first\nsecond\nthird\nfourth\nfifth\n\xa0\xa0refrain", "verse"))
    book = Book(
        Metadata("Verse"),
        [Section("Verse", blocks)],
        [Entry("The Poem", start)],
        start=start,
    )
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(first := Screen(cols, rows))
    assert first.text().count("refrain") == count
    assert reader.after == Position(0, count + 2)
    assert reader.text_points[-1][0] == rows - 2 and not first.lines[-1]
    assert reader.turn(1)
    reader.draw(second := Screen(cols, rows))
    reopened = replace(_item(book), opened=1, status="reading", pos=reader.pos)
    resumed = Reading(book, reopened, Preferences(), [])
    resumed.draw(Screen(cols, rows))
    assert resumed.turn(-1)
    resumed.draw(previous := Screen(cols, rows))
    assert resumed.pos == start and previous.text() == first.text()
    assert resumed.turn(1)
    resumed.draw(again := Screen(cols, rows))
    assert again.text() == second.text()


def test_verse_overhang_preserves_alignment_and_selection_after_resize():
    line = "Deep into that darkness peering, long I stood there wondering, fearing,"
    book = Book(Metadata("Verse"), [Section("Verse", [Block(f"Opening\n{line}", "verse")])])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(page := Screen(80, 24))
    assert line in page.text()
    y, x, *_ = reader.text_points[1]
    assert 2 <= x == reader.text_points[0][1] and x + cells(line) <= 78
    reader.select_words(reader.word_at(y, x), reader.word_at(y, x + cells(line) - 1))
    assert reader.quote() == (Position(0, 0, 8), line)
    reader.draw(Screen(74, 24))  # Same prose width, less space in the margins.
    assert len(reader.rows) == 3 and reader.quote() == (Position(0, 0, 8), line)


@pytest.mark.parametrize("spread,cols", [(False, 80), (True, 124)])
def test_focus_steps_keep_text_still_and_reverse_across_pages(spread, cols):
    blocks = [Block("Heading", "h2"), *(Block(f"Passage {i}") for i in range(1, 22))]
    book = Book(Metadata("Heading"), [Section("Heading", blocks)])
    reader = Reading(book, _item(book), Preferences(spread=spread), [])
    reader.draw(initial := Screen(cols, 12))
    reader.automatic = True
    reader.toggle_focus()
    assert not reader.automatic and reader.focus == Position(0, 1)
    assert not reader.step_focus(-1)
    positions = []
    for index in range(1, 22):
        reader.draw(page := Screen(cols, 12))
        positions.append(reader.pos)
        if reader.pos == Position():
            assert page.text() == initial.text()
        active = [p.text for line in page.lines[:-1] for p in line if "muted" not in p.style]
        assert active == [f"Passage {index}"]
        assert reader.step_focus(1) == (index < 21)
    for index in range(20, 0, -1):
        assert reader.step_focus(-1)
        reader.draw(Screen(cols, 12))
        assert (reader.pos, reader.focus) == (positions[index - 1], Position(0, index))
    reader.toggle_focus()
    reader.draw(again := Screen(cols, 12))
    assert reader.focus is None and again.lines == initial.lines


def test_focus_tracks_search_selection_and_a_smaller_window():
    blocks = [Block(f"Stanza {i}\nA second line.", "verse") for i in range(8)]
    book = Book(Metadata("Verse"), [Section("Title", blocks)])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(Screen(80, 24))
    reader.match = Position(0, 4, 3), 2
    reader.toggle_focus()
    assert reader.focus == Position(0, 4)
    assert reader.step_focus(1) and reader.match is None
    reader.draw(full := Screen(80, 24))
    reader.draw(small := Screen(50, 9))
    assert reader.focus == Position(0, 5) and "Stanza 5" in small.text()
    reader.draw(restored := Screen(80, 24))
    assert restored.lines == full.lines
    reader.draw(Screen(50, 9))
    assert reader.step_focus(1)
    reader.draw(Screen(50, 9))
    reader.start_selection()
    assert reader.quote() == (Position(0, 6), "Stanza 6")


def test_focus_splits_long_prose_within_a_line_without_reflow():
    first = "She went home."
    second = "Mr. Pym stayed."
    block = Block(f"{first} {second} " + "The tide rose. " * 30)
    book = Book(Metadata("Title"), [Section("Title", [block])])
    reader = Reading(book, _item(book), Preferences(width=40), [])
    reader.draw(plain := Screen(80, 24))
    reader.toggle_focus()
    assert reader.step_focus(1)
    reader.draw(focused := Screen(80, 24))
    assert focused.text() == plain.text()
    assert reader.focus == Position(0, 0, len(first) + 1)
    active = [p.text for line in focused.lines[:-1] for p in line if "muted" not in p.style]
    assert "".join(active).strip() == second


def test_focus_history_restores_the_active_passage_and_adapts_to_a_shorter_window():
    blocks = [Block(f"Paragraph {i}") for i in range(30)]
    book = Book(Metadata("Title"), [Section("Title", blocks)])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(Screen(80, 24))
    reader.toggle_focus()
    for _ in range(6):
        reader.step_focus(1)
    reader.draw(first := Screen(80, 24))
    assert reader.focus == Position(0, 6)
    reader.move_to(Position(0, 18), True, text=True)
    reader.draw(Screen(80, 24))
    assert reader.step_focus(1)
    assert reader.jump_history(True)
    reader.draw(back := Screen(80, 24))
    assert back.lines == first.lines
    assert reader.jump_history(False)
    reader.draw(Screen(40, 8))
    assert reader.focus == Position(0, 19)
    assert reader.jump_history(True)
    reader.draw(narrow := Screen(40, 8))
    assert reader.focus == Position(0, 6) and "Paragraph 6" in narrow.text()
    reader.draw(full := Screen(80, 24))
    assert full.lines == first.lines


def test_resume_position_saves_focus_without_enabling_the_mode_for_another_session():
    blocks = [Block("Heading", "h1"), Block("First"), Block("Second")]
    book = Book(Metadata("Title"), [Section("Title", blocks)])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(Screen(80, 24))
    reader.toggle_focus()
    reader.dirty = False
    reader.step_focus(1)
    assert reader.dirty and reader.resume_pos == Position(0, 2) and reader.pos == Position()
    reopened = replace(reader.item, opened=1, status="reading", pos=reader.resume_pos)
    resumed = Reading(book, reopened, Preferences(), [])
    resumed.draw(Screen(80, 24))
    assert resumed.rows[0].text == "Second" and resumed.focus is None
    reader.dirty = False
    reader.toggle_focus()
    assert reader.dirty and reader.resume_pos == reader.pos


def test_jump_to_text_on_same_page_remembers_explicit_picture_and_pan():
    book = Book(Metadata("Title"), [Section("Page 1", [Block("Searchable text")])])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.explicit_page = True
    reader.picture = Picture(0)
    reader.picture.adjust("w")
    reader.picture.adjust("down")
    pan = reader.picture.y
    reader.move_to(Position(), jump=True, text=True)
    assert not reader.picture and not reader.explicit_page
    assert reader.jump_history(True)
    assert reader.explicit_page and reader.picture.fits_width and reader.picture.y == pan
    assert reader.jump_history(False)
    assert not reader.picture and not reader.explicit_page


def test_navigation_labels_are_tidy_without_changing_the_original_text():
    titles = ["PRIDE. and PREJUDICE", "CHAPTER IX.", "THE FULL PROJECT GUTENBERG™ LICENSE"]
    book = Book(
        Metadata("Pride and Prejudice"),
        [Section("Story", [Block(title, "h2") for title in titles])],
        [Entry(title, Position(0, i)) for i, title in enumerate(titles)],
        start=Position(0, 1),
    )
    reader = Reading(book, _item(book), Preferences(), [])
    assert [reader.chapter_title(i) for i in range(3)] == [
        "Front matter",
        "Chapter IX",
        "Project Gutenberg license",
    ]
    assert reader.chapter == "Chapter IX" and [entry.title for entry in reader.toc] == titles
    reader.draw(page := Screen(80, 24))
    assert "CHAPTER IX." in page.text()


def test_illustration_captions_remain_searchable_but_distinct_from_dialogue(tmp_path):
    body = (
        '<h2 id="two"><br/><span class="caption">Sails up.</span><br/><br/>Chapter II.</h2>'
        '<div role="figure"><div class="caption" id="plate"><p>“An evening.”<br/></p>'
        "<p><i>Credit.</i></p></div></div><p>“Away!”</p>"
    )
    nav = '<nav epub:type="toc"><a href="../text.xhtml#two">Sails up. Chapter II.</a></nav>'
    with _epub(tmp_path, body, nav) as book:
        assert book.toc == [Entry("Chapter II.", Position())]
        heading, quote, credit, prose = book.sections[0].blocks
        assert heading.text == "\nSails up.\n\nChapter II."
        assert quote.kind == credit.kind == "caption" and prose.kind == "p"
        assert book.targets["OPS/text.xhtml#plate"] == Position(0, 1)
        reader = Reading(book, _item(book), Preferences(), [])
        reader.draw(screen := Screen(80, 24))
        assert reader.rows[0].pos.offset == 1
        assert reader.rows[0].text == "Sails up."
        pieces = {p.text: p for line in screen.lines[:-1] for p in line}
        assert all("muted" in pieces[t].style for t in ["Sails up.", "“An evening.”", "Credit."])
        assert "bold" in pieces["Chapter II."].style
        assert pieces["Chapter II."].x == (80 - cells("Chapter II.")) // 2


def test_multipart_epub_disambiguates_repeated_chapter_numbers(tmp_path):
    labels = ["Book One", "Chapter I", "Chapter II", "Book Two", "Chapter I", "Notes"]
    body = "".join(f'<h2 id="h{i}">{t}</h2><p>Some text.</p>' for i, t in enumerate(labels))
    links = "".join(f'<a href="../text.xhtml#h{i}">{t}</a>' for i, t in enumerate(labels))
    with _epub(tmp_path, body, f'<nav epub:type="toc">{links}</nav>') as book:
        assert [e.depth for e in book.toc] == [0, 1, 1, 0, 1, 0]
        reader = Reading(book, _item(book), Preferences(), [])
        reader.move_to(book.toc[4].pos)
        assert reader.chapter == "Book Two · Chapter I"


def test_script_figures_preserve_search_and_copy_offsets():
    book = ebooks.html_book(
        '<p>H<sub>2</sub>O and x<sup>12</sup><sup><a href="#n">[1]</a></sup></p>', "Science"
    )
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(screen := Screen(80, 24))
    assert "H₂O and x¹²[1]" in screen.text()
    assert reader.quote() == (Position(), "H2O and x12[1]")


def test_time_estimates_for_chapter_and_whole_book():
    book = ebooks.html_book(
        f"<h2>One</h2><p>{'day ' * 120}</p><h2>Two</h2><p>{'day ' * 240}</p>", "Travel"
    )
    reader = Reading(book, _item(book), Preferences(pace=60), [])
    assert reader.chapter_estimate() == "2 min left"
    assert reader.estimate() == "6 min left"
    reader.move_to(book.toc[1].pos)
    assert reader.chapter_estimate() == reader.estimate() == "4 min left"


def test_unspaced_prose_uses_the_same_pace_for_a_line_and_a_whole_book():
    text = "雨が降る。日出東方！" * 120
    book = Book(Metadata("雨"), [Section("雨", [Block(text)])])
    reader = Reading(book, _item(book), Preferences(pace=60), [])
    assert reader.reading_units("Rain on the sea.") == 4
    assert reader.reading_units("The rain「雨が降る。」") == 4
    assert reader.reading_units("雨が降る。") == 2
    assert reader.reading_units("海" * 34) == 17
    assert reader.estimate() == "8 min left"
    reader.move_to(Position(0, 0, len(text) // 2))
    assert reader.estimate() == "4 min left"


def test_select_ideographs_and_kana_next_to_words_as_whole_graphemes():
    units = [
        "船",
        "Lin’s",
        "雨",
        "が",
        "止",
        "ん",
        "だ",
        "。",
        "ペ",
        "ー",
        "ジ",
        "學󠄀",
        "👩‍🔬",
        "café",
    ]
    text = "".join(units)
    book = Book(Metadata("Rain"), [Section("Rain", [Block(text)])])
    reader = Reading(book, _item(book), Preferences(), [])
    reader.draw(Screen(80, 24))
    reader.start_selection()
    y, x, *_ = reader.text_points[0]
    offset = 0
    for i, unit in enumerate(units):
        reader.next_word(1)
        assert reader.quote() == (Position(0, 0, offset), unit)
        for column in range(cells(unit)):
            assert reader.word_at(y, x + column) == (0, i)
        x += cells(unit)
        offset += len(unit)
    reader.select_words((0, 2), (0, 6))
    reader.draw(screen := Screen(43, 13))
    assert reader.quote() == (Position(0, 0, 6), "雨が止んだ")
    footer = screen.text().splitlines()[-1]
    assert "Space release" in footer and "Esc" in footer and "? more" in footer
    assert screen.clicked(12, footer.index("?")) == ("hint", "?")


def test_illustrations_auto_and_legacy_preference_migration(tmp_path, monkeypatch):
    with Library(tmp_path) as library:
        for old, expected in ((True, "On"), (False, "Off"), ("auto-missing", "Auto")):
            library.set_setting("illustrations", old)
            assert Preferences.load(library).illustrations == expected
    book = ebooks.html_book('<img src="plate.png" alt="Plate"/><p>Story.</p>', "Book")
    reader = Reading(book, _item(book), Preferences(), [])
    requests = []
    reader.viewer.thumbnail = lambda *args: requests.append(args)
    for protocol, choice, thumbnail in [
        ("ansi", "Auto", False),
        ("mono", "Auto", False),
        ("kitty", "Auto", True),
        ("iterm", "Off", False),
        ("ansi", "On", True),
    ]:
        monkeypatch.setenv("PERUSE_GRAPHICS", protocol)
        requests.clear()
        reader.prefs.illustrations = choice
        reader.draw(screen := Screen(80, 24))
        assert bool(requests) is thumbnail
        assert "Plate" in screen.text() and "Story." in screen.text()


def test_prose_balances_a_single_short_word_without_changing_source():
    text = "We walked down to the harbour before tea."
    rows = list(wrap(Block(text), 4, 7, 38))
    assert rows[-1].text == "before tea."
    assert all(text[row.pos.offset : row.end] == row.text for row in rows)
    assert " ".join(row.text for row in rows) == text


def test_no_widow_over_a_turn_or_stranded_heading():
    blocks = [
        Block("opening\nlines"),
        Block("first\nsecond\nthird\nfourth"),
        Block("\n\nPart\nTitle\n", "h2"),
        Block("end\nof\npart"),
    ]
    layout = Layout(Book(Metadata("Title"), [Section("One", blocks)]), 48)
    first = layout.page(Position(), 6)
    assert [row.text for row in first.rows if row][-2:] == ["first", "second"]
    assert first.after == Position(0, 1, len("first\nsecond\n"))
    second = layout.page(first.after, 6)
    assert [row.text for row in second.rows if row] == ["third", "fourth"]
    assert second.after == Position(0, 2, 2)


def test_stanza_paging_and_hanging_indent_for_wrapped_verse():
    stanza = Block("First\nSecond\nThird\nFourth\n", "verse")
    longer = Block("A line with many words\nFinal refrain\n", "verse")
    layout = Layout(Book(Metadata("Verse"), [Section("Verse", [stanza, stanza, longer])]), 18)
    page = layout.page(Position(), 8)
    assert page.after == Position(0, 1)
    poem = list(wrap(longer, 0, 2, 18))
    assert len(poem) == 3
    assert len(poem[0].prefix) < len(poem[1].prefix)
    assert poem[0].prefix == poem[2].prefix
    assert all(cells(row.text + row.prefix) <= 18 for row in poem)
    assert all(longer.text[row.pos.offset : row.end] == row.text for row in poem)


@pytest.mark.parametrize("width", [18, 33, 68])
def test_every_page_preserves_each_source_line_exactly_once(width):
    blocks = [
        Block("\n\nHeading\nSubtitle", "h2"),
        Block("late spring rain " * 27 + "sun."),
        Block("A short line\nAnd a few more lines\nTo make a complete stanza\n", "verse"),
        Block("Captions are distinct.\n", "caption"),
        Block("Credit.", "caption"),
        Block("Second heading", "h2"),
        Block("a b c d e f g h i j k " * 8),
    ] * 3
    book = Book(Metadata("Pages"), [Section("One", blocks)])
    expected = [row for i, block in enumerate(blocks) for row in wrap(block, 0, i, width)]
    for compact in (False, True):
        layout = Layout(book, width, compact)
        for height in range(5, 31):
            pos, seen = Position(), []
            while pos is not None:
                page = layout.page(pos, height)
                seen.extend(row for row in page.rows if row is not None)
                assert len(page.rows) <= height
                assert page.after is None or page.after > pos
                pos = page.after
            assert seen == expected


@pytest.mark.parametrize(("cols", "height"), [(33, 13), (80, 24), (129, 24)])
def test_reverse_page_turns_restore_exact_jump_after_reflow(cols, height):
    blocks = [
        Block("\n\nA heading", "h2"),
        Block("Some text for a line of variable width. " * 6),
        Block("Verse one\nVerse two\nVerse three\nVerse four\n", "verse"),
        Block("Text between chapters. " * 4),
    ] * 15
    book = Book(Metadata("Title"), [Section("Chapter", blocks)])
    reader = Reading(book, _item(book), Preferences(spread=True), [])
    for percentage in range(10, 99, 7):
        target = reader.progress.position(percentage / 100)
        reader.move_to(target, True)
        reader.draw(Screen(92, 28))
        reader.draw(original := Screen(cols, height))
        first = reader.rows[0].pos
        assert reader.turn(-1)
        reader.draw(previous := Screen(cols, height))
        assert reader.rows[-1].pos < first
        assert reader.after == target
        assert reader.turn(1)
        reader.draw(current := Screen(cols, height))
        assert reader.pos == target
        assert current.text() == original.text()
        assert reader.turn(-1)
        reader.draw(again := Screen(cols, height))
        assert previous.text() == again.text()


def test_landmark_at_physical_beginning_needs_no_front_matter_action(tmp_path):
    source = '<section epub:type="bodymatter"><h2 id="one">One</h2><p>Story.</p></section>'
    nav = '<nav epub:type="landmarks"><a epub:type="bodymatter" href="../text.xhtml#one">Read</a></nav>'
    with _epub(tmp_path, source, nav) as book:
        assert book.start is None
