"""Exercise negotiation through prompt_toolkit's actual VT input parser."""

import os
import re
import struct

import pytest
from prompt_toolkit.input.vt100_parser import Vt100Parser
from prompt_toolkit.keys import Keys

from peruse import graphics
from peruse.graphics import Graphics, cell_size, protocol, supports_images, terminal_colors


@pytest.fixture(autouse=True)
def terminal(monkeypatch):
    for name in ("NO_COLOR", "TERM_PROGRAM", "KITTY_WINDOW_ID", "STY", "TMUX", "PERUSE_GRAPHICS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("COLORFGBG", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")


def send(session, *reads):
    """Split input at PTY read boundaries. Flush as the idle timer would."""
    events = []
    parser = Vt100Parser(events.append)
    delivered = []
    for read in reads:
        parser.feed(read)
        delivered.extend(session.keys(events))
        events.clear()
    parser.flush()
    delivered.extend(session.keys(events, flush=True))
    return delivered


def answer(query, result="OK"):
    identifier = re.search(r"i=(\d+)", query).group(1)
    return f"\x1b_Gi={identifier};{result}\x1b\\"


@pytest.mark.parametrize(
    "name,value,expected",
    [
        ("TERM", "xterm-kitty", "kitty"),
        ("TERM", "xterm-ghostty", "kitty"),
        ("TERM_PROGRAM", "WezTerm", "kitty"),
        ("TERM_PROGRAM", "iTerm.app", "iterm"),
        ("KITTY_WINDOW_ID", "6", "kitty"),
    ],
)
def test_known_terminals_skip_image_query(monkeypatch, name, value, expected):
    monkeypatch.setenv(name, value)
    assert protocol() == expected and supports_images()
    session = Graphics()
    assert session.probe(-1, first=True) == "\x1b[16t"
    assert session.color_query() == "\x1b]10;?\x1b\\\x1b]11;?\x1b\\"
    assert not session.color_query()


def test_overrides_and_plain_terminals_do_not_probe(monkeypatch):
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    for method in ("ansi", "mono"):
        monkeypatch.setenv("PERUSE_GRAPHICS", method)
        assert protocol() == method
        assert not Graphics().probe(-1, first=True)
        assert not Graphics().color_query()
    monkeypatch.delenv("PERUSE_GRAPHICS")
    monkeypatch.setenv("STY", "screen")
    assert protocol() == "ansi" and not Graphics().probe(-1, first=True)
    assert not Graphics().color_query()
    monkeypatch.delenv("STY")
    monkeypatch.setenv("NO_COLOR", "1")
    assert protocol() == "mono" and not Graphics().probe(-1, first=True)
    assert not Graphics().color_query()
    monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
    assert protocol() == "kitty"
    assert not Graphics().color_query()


def test_color_and_cell_replies_interleaved_with_typing(monkeypatch):
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    session = Graphics()
    with session.active():
        session.probe(-1, first=True)
        session.color_query()
        assert not send(session, "\x1b]11;rgb:16", "16/1818/1d1d\x1b", "\\")
        assert terminal_colors() is None
        keys = send(session, "a\x1b", "\x1b[6;20;10t", "\x1b]10;RGB:d8d8/db", "db/e2e2\x07\x1b[Aq")
        assert [k.key for k in keys] == ["a", Keys.Escape, Keys.Up, "q"]
        assert cell_size() == (10, 20)
        assert terminal_colors() == ((216, 219, 226), (22, 24, 29))
    assert terminal_colors() is None


def test_color_queries_follow_confirmation_through_tmux(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux,22,0")
    session = Graphics()
    with session.active():
        query = session.probe(-1, first=True)
        assert not session.color_query()
        assert not send(session, answer(query))
        # tmux handles color requests directly, unlike the image query.
        assert session.color_query() == "\x1b]10;?\x1b\\\x1b]11;?\x1b\\"
        assert not send(session, "\x1b]10;rgb:0/7f/FFF\x07\x1b]11;rgb:1/ff/abc\x1b\\")
        assert terminal_colors() == ((0, 127, 255), (17, 255, 171))
        assert not session.color_query()


def test_only_outstanding_color_replies_are_consumed(monkeypatch):
    session = Graphics()
    with session.active():
        session.probe(-1, first=True)
        assert not session.color_query()
        reply = "\x1b]11;rgb:a/b/c\x07"
        assert "".join(k.data for k in send(session, reply)) == reply
        monkeypatch.setenv("PERUSE_GRAPHICS", "kitty")
        assert session.color_query()
        (key,) = send(session, f"\x1b[200~{reply}\x1b[201~")
        assert key.key == Keys.BracketedPaste and key.data == reply
        assert not session.colors
        incomplete = "\x1b]10;rgb:f"
        assert "".join(k.data for k in send(session, incomplete)) == incomplete
        assert not send(session, reply)
        assert "".join(k.data for k in send(session, reply)) == reply
        assert [k.key for k in send(session, "q\x1b")] == ["q", Keys.Escape]


@pytest.mark.parametrize(
    "hint,light",
    [("15;0", False), ("0;default;7", True), ("0;15", True), ("0;231", True), ("7;235", False)],
)
def test_color_hint_until_real_responses_arrive(monkeypatch, hint, light):
    monkeypatch.setenv("COLORFGBG", hint)
    monkeypatch.setenv("PERUSE_GRAPHICS", "iterm")
    session = Graphics()
    with session.active():
        session.color_query()
        fg, bg = terminal_colors()
        assert (sum(bg) > sum(fg)) == light
        assert not send(session, "\x1b]10;rgb:01/23/45\x1b\\\x1b]11;rgb:fa/c0/fe\x07")
        assert terminal_colors() == ((1, 35, 69), (250, 192, 254))
    monkeypatch.setenv("COLORFGBG", "0;default")
    assert terminal_colors() is None


def test_split_replies_preserve_typing_and_escape_and_do_not_leak_outside_session():
    session = Graphics()
    with session.active():
        query = session.probe(-1, first=True)
        assert "a=q,t=d,f=24,s=1,v=1;AAAA" in query and "\x1b[16t" in query
        assert not supports_images()
        reply = answer(query)
        delivered = send(
            session, "a\x1b", reply[:6], reply[6:-1], reply[-1:] + "\x1b[6;19", ";9t\x1b[Aq\x1b"
        )
        assert [k.key for k in delivered] == ["a", Keys.Escape, Keys.Up, "q", Keys.Escape]
        assert protocol() == "kitty"
        assert cell_size() == (9, 19)
        assert session.probe(-1, first=False) == "\x1b[16t"
        assert not send(session, "\x1b[6;0;0t")
        assert cell_size() == (9, 19)
    assert protocol() == "ansi" and cell_size() == (12, 24)


def test_paste_and_unsolicited_sequences_are_not_replies():
    session = Graphics()
    query = session.probe(-1, first=True)
    reply = answer(query)
    paste = f"\x1b[200~{reply}\x1b[201~"
    (pressed,) = send(session, paste)
    assert pressed.key == Keys.BracketedPaste and pressed.data == reply
    assert not session.confirmed
    foreign = "\x1b_Gi=1000;OK\x1b\\"
    assert "".join(k.data for k in send(session, foreign)) == foreign
    assert not send(session, answer(query, "EINVAL:unsupported query"))
    assert not session.confirmed
    assert "".join(k.data for k in send(session, reply)) == reply
    assert not session.confirmed
    assert [k.key for k in send(session, "\x1b")] == [Keys.Escape]


def test_tmux_retries_once_and_ignores_the_outer_terminal_hint(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux,22,0")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    session = Graphics()
    with session.active():
        assert not supports_images()
        query = session.probe(-1, first=True)
        assert query.startswith("\x1bPtmux;\x1b\x1b_G")
        assert session.retry_needed
        assert session.probe(-1, first=False) == query
        assert not session.retry_needed
        assert "a=q" not in session.probe(-1, first=False)
        assert not send(session, answer(query), answer(query))
        assert protocol() == "kitty"
    other = Graphics()
    assert not send(other, answer(other.probe(-1, first=True)))
    assert other.confirmed and not other.retry_needed


@pytest.mark.skipif(os.name != "posix", reason="TIOCGWINSZ is POSIX only")
def test_ioctl_pixel_size_changes_on_resize_without_a_cell_query(monkeypatch):
    import fcntl

    sizes = iter(((24, 80, 840, 432), (30, 90, 720, 600), (24, 80, 0, 0)))
    monkeypatch.setattr(fcntl, "ioctl", lambda *_: struct.pack("HHHH", *next(sizes)))
    session = Graphics()
    with session.active():
        query = session.probe(1, first=True)
        assert "a=q" in query and "\x1b[16t" not in query
        assert cell_size() == (10, 18)
        assert not session.probe(1, first=False)
        assert cell_size() == (8, 20)
        assert session.probe(1, first=False) == "\x1b[16t"
        assert not send(session, "\x1b[6;16;7t")
        assert cell_size() == (7, 16)


def test_no_cell_report_keeps_fallback(monkeypatch):
    monkeypatch.setattr(graphics, "_measured", lambda _: None)
    session = Graphics()
    with session.active():
        session.probe(1, first=True)
        assert not send(session, "\x1b[6;9999;9999t")
        assert cell_size() == (12, 24)
