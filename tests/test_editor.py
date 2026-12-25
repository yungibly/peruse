"""Prompt editing and compact controls, including terminal mouse targets."""

import pytest

from peruse.layout import clusters
from peruse.panels import Choice, Field, Panel, reading_panel
from peruse.screen import Screen


def prompt(text="", quote="Selected passage."):
    return Panel(
        "Edit note" if text else "Add note",
        "prompt",
        field=Field(text),
        body=quote,
        prompt=True,
        placeholder="Write a note",
        footer=[("Enter", "save"), ("Esc", "cancel")],
    )


def render(panel, w=43, h=13, inline=True):
    out = Screen(w, h)
    if inline:
        out.put(0, 0, "The page")
        reading_panel(out, panel, 68)
    else:
        panel.draw(out)
    return out


def test_dirty_prompt_cannot_be_cancelled_by_a_stray_click():
    panel = prompt()
    assert render(panel).clicked(0, 2) == ("key", "escape")
    panel.field.type("paste", "An unfinished thought.")
    out = render(panel)
    assert out.clicked(0, 2) is None
    assert any(t.action == ("hint", "Esc") for t in out.targets)
    panel.field.type("c-u")
    assert render(panel).clicked(0, 2) == ("key", "escape")


def test_add_and_edit_wrap_at_the_same_words():
    text = "The tide turned a few minutes before midnight on the last crossing."
    add = prompt()
    add.field.type("paste", text)
    edit = prompt(text)
    for out in (render(add), render(edit, inline=False)):
        assert "The tide turned a few minutes before\n" in out.text()
        assert "midnight on the last crossing." in out.text()
        assert "Selected passage." in out.text()


def test_vertical_motion_preserves_cell_column_across_short_lines():
    field = Field("abcdefg a 界界界界 abcdefg", cursor=5)
    assert not field.type("down")  # Regular filter fields still navigate their menu.
    rows, _ = field.wrapped(8)
    assert [r.text for r in rows] == ["abcdefg", "a", "界界界界", "abcdefg"]
    for key, index in [("down", 9), ("down", 12), ("down", 20), ("up", 12)]:
        assert field.type(key)
        assert field.cursor == index
    field.type("left")
    field.type("down")
    assert field.cursor == 17


@pytest.mark.parametrize("size", [(20, 6), (31, 11), (84, 24)])
def test_click_and_caret_round_trip_on_every_grapheme(size):
    value = "  你好 🌊  e\u0301  👩‍🏫 ALongUnbrokenWordThatMustWrap and a tail  "
    panel = prompt(value, "A long passage. " * 20)
    for i, _ in [*clusters(value), (len(value), "")]:
        panel.field.cursor = i
        out = render(panel, *size)
        assert out.clicked(*out.cursor) == ("cursor", i)
        assert "…" in out.text()
    assert panel.field.value == value


def test_compact_scroll_controls_and_selection_counter():
    note = Panel("Footnote", "footnote", body="\n".join(f"Line {i}" for i in range(5)))
    for size in [(20, 6), (31, 11)]:
        out = render(note, *size)
        for symbol, key in (("↑", "up"), ("↓", "down"), ("Esc", "escape")):
            y, line = next((i, s) for i, s in enumerate(out.text().splitlines()) if symbol in s)
            assert out.clicked(y, line.index(symbol)) == ("key", key)
    assert "1–3/5" in out.text()
    note.move(1)
    assert "2–4/5" in render(note, 31, 11).text()
    menu = Panel("Selection", "selection", entries=[Choice(str(i)) for i in range(5)])
    assert "1 / 5" in render(menu).text()


def test_command_order_and_empty_mark_filter():
    entries = [Choice(s) for s in ("Bookmarks, notes and export", "Follow footnote", "Add note")]
    menu = Panel("Commands", "commands", entries=entries, field=Field("note"))
    assert menu.options() == [entries[2], entries[0], entries[1]]
    menu = Panel("Marks", "marks", entries=entries, field=Field("missing"), message="No marks yet")
    text = render(menu, inline=False).text()
    assert "No matches" in text and "No marks yet" not in text
    assert "Tab actions" in text and "Esc clear" in text


def test_search_snippet_keeps_whole_words_on_either_side_of_the_match():
    text = "Their friend Mr. Darcy arrived on Wednesday at noon."
    i = text.index("Darcy")
    out = Screen(40, 10)
    Choice(text, hit=(i, i + 5)).draw_label(out, 0, 0, 33, True)
    assert out.text().strip() == "…Mr. Darcy arrived on Wednesday…"
