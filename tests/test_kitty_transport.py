"""The graphics wire format and the lifetime of images in the terminal."""

import base64
import re
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image

from peruse import kitty
from peruse.kitty import passthrough
from peruse.screen import Graphic, Renderer, Screen


@pytest.fixture(autouse=True)
def direct_terminal(monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)


def png(color="navy"):
    stream = BytesIO()
    Image.new("RGB", (80, 120), color).save(stream, "PNG", compress_level=0)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def screen(*images, size=(80, 24)):
    frame = Screen(*size)
    for image in images:
        frame.place(image)
    return frame


def packets(output):
    for body in re.findall(r"\x1b_G([^\x1b]+)\x1b\\", output):
        fields, _, payload = body.partition(";")
        yield dict(pair.split("=") for pair in fields.split(",")), payload


def test_direct_png_packets_are_quiet_and_contiguous():
    image = Graphic(3, 5, 8, 6, "kitty", png())
    output = image.render(1234)
    commands = list(packets(output))
    assert len(commands) > 2
    assert "".join(data for _, data in commands) == image.data
    assert commands[0][0] == {
        "a": "T",
        "f": "100",
        "i": "1234",
        "p": "1",
        "c": "8",
        "r": "6",
        "C": "1",
        "q": "2",
        "m": "1",
    }
    for params, data in commands[:-1]:
        assert len(data) == 4096
        assert params["m"] == "1"
    for params, _ in commands[1:]:
        assert params.keys() == {"q", "m"}
        assert params["q"] == "2"
    assert commands[-1][0]["m"] == "0"
    assert 0 < len(commands[-1][1]) <= 4096
    assert output.startswith("\033[6;4H\033_G")
    assert output.count("\033[") == 1


def test_pan_and_resize_reuse_the_placement_and_control_l_reuploads():
    renderer = Renderer()
    image = Graphic(20, 2, 8, 6, "kitty", png())
    frame = screen(image)
    upload = renderer.diff(frame)
    (identifier,) = frame.graphics
    assert 0 < identifier <= 0xFFFFFFFF
    assert upload.startswith("\033[?2026h") and upload.endswith("\033[?2026l")
    frame.put(4, 1, "Annotation")
    assert "\033_G" not in renderer.diff(frame)

    crop = replace(image, x=7, y=3, width=12, height=9, source=(6, 25, 40, 60))
    for size in [(80, 24), (100, 29)]:
        changed = screen(crop, size=size)
        changed.cursor = (10, 2)
        diff = renderer.diff(changed)
        assert "\033[2J" not in diff
        assert "\033[4;8H\033_Ga=p" in diff
        assert diff.endswith("\033[11;3H\033[?25h\033[?2026l")
        ((params, payload),) = packets(diff)
        assert not payload
        assert params == {
            "a": "p",
            "i": str(identifier),
            "p": "1",
            "c": "12",
            "r": "9",
            "x": "6",
            "y": "25",
            "w": "40",
            "h": "60",
            "C": "1",
            "q": "2",
        }
    renderer.size = None
    assert "\033_Ga=T" in renderer.diff(changed)


def test_identical_copies_share_data_and_delete_only_the_disappearing_copy():
    renderer = Renderer()
    a = Graphic(1, 2, 8, 6, "kitty", png())
    b = replace(a, x=32)
    frame = screen(a, b)
    output = renderer.diff(frame)
    identifier = next(iter(frame.graphics))
    assert frame.graphic.count("\033_Ga=T") == 1
    assert output.count("\033_Ga=T") == 1 and output.count("\033_Ga=p") == 1
    assert f"i={identifier},p=1" in output and f"i={identifier},p=2" in output
    assert "\033_G" not in renderer.diff(screen(b, a))
    ((deleted, _),) = packets(renderer.diff(screen(b)))
    assert deleted == {"a": "d", "d": "i", "i": str(identifier), "p": "1", "q": "2"}
    ((moved, _),) = packets(renderer.diff(screen(replace(b, y=9))))
    assert moved["a"] == "p" and moved["p"] == "2"
    ((released, _),) = packets(renderer.diff(screen()))
    assert released == {"a": "d", "d": "I", "i": str(identifier), "q": "2"}
    assert not renderer.delete_graphics()


def test_slot_changes_never_replace_an_image_still_in_use():
    renderer = Renderer()
    a = Graphic(1, 2, 8, 6, "kitty", png())
    b = replace(a, x=11, data=png("red"))
    c = replace(a, x=21, data=png("green"))
    frame = screen(a, b)
    first, second = frame.graphics
    renderer.diff(frame)
    assert "\033_G" not in renderer.diff(screen(b, a))
    diff = renderer.diff(screen(c, b))
    assert diff.index("\033_Ga=T") < diff.index(f"\033_Ga=d,d=I,i={first}")
    assert f"i={second}" not in diff
    assert next(packets(diff))[0]["i"] not in {str(first), str(second)}
    assert renderer.delete_graphics().count("d=I") == 2


def test_overlay_retains_only_the_underlying_page_and_current_preview():
    renderer = Renderer()
    image = Graphic(6, 8, 8, 6, "kitty", png())
    frame = screen(image)
    (identifier,) = frame.graphics
    renderer.diff(frame)
    hidden = renderer.diff(screen(), overlay=True)
    assert f"d=i,i={identifier},p=1" in hidden
    assert f"d=I,i={identifier}" in renderer.delete_graphics()
    for color in ("red", "pink", "cyan", "brown"):
        renderer.diff(screen(replace(image, data=png(color))), overlay=True)
        assert renderer.delete_graphics().count("d=I") == 2
    restored = renderer.diff(frame)
    assert f"a=p,i={identifier}" in restored and "a=T" not in restored
    assert renderer.delete_graphics().count("d=I") == 1


def test_tmux_quotes_each_packet_including_placement_and_cleanup(monkeypatch):
    query = "\033_Ga=q,i=44,s=1,v=1,f=24;AAAA\033\\"
    assert passthrough(query) == query
    monkeypatch.setenv("TMUX", "/tmp/tmux,1,0")
    assert passthrough(query) == "\033Ptmux;\033\033_Ga=q,i=44,s=1,v=1,f=24;AAAA\033\033\\\033\\"
    image = Graphic(5, 1, 8, 6, "kitty", png())
    renderer = Renderer()
    output = renderer.diff(screen(image))
    output += renderer.diff(screen(replace(image, y=3)))
    output += renderer.delete_graphics()
    wrappers = re.findall(r"\033Ptmux;((?:\033\033|[^\033])*)\033\\", output)
    assert len(wrappers) == output.count("_G")
    assert all(len(body) + 9 <= 4096 for body in wrappers)
    decoded = "".join(body.replace("\033\033", "\033") for body in wrappers)
    assert "".join(data for _, data in packets(decoded)) == image.data
    assert "\033[2;6H\033_G" in decoded
    assert "\033[4;6H\033_Ga=p" in decoded
    assert "\033_Ga=d,d=I" in decoded


def test_tmux_split_pane_and_top_status_offsets_are_remeasured_on_resize(monkeypatch):
    origins = iter(["60 0 top on", "24 12 top 2"])

    def display_message(command, **kwargs):
        assert command[:5] == ["tmux", "display-message", "-p", "-t", "%5"]
        return next(origins)

    monkeypatch.setenv("TMUX", "/tmp/tmux,1,0")
    monkeypatch.setenv("TMUX_PANE", "%5")
    monkeypatch.setattr(kitty.subprocess, "check_output", display_message)
    image = Graphic(0, 0, 8, 6, "kitty", png())
    renderer = Renderer()
    assert "\033[2;61H" in renderer.diff(screen(image))
    assert "\033[3;61H" in renderer.diff(screen(replace(image, y=1)))
    assert "\033[15;25H" in renderer.diff(screen(image, size=(60, 12)))
