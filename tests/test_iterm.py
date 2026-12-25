"""Incremental iTerm2 image uploads and invalidation of occupied cells."""

import base64
from dataclasses import replace
from io import BytesIO

from PIL import Image

from peruse.screen import Graphic, Renderer, Screen


def tile(x, y, color="navy"):
    stream = BytesIO()
    Image.new("RGB", (80, 80), color).save(stream, "PNG")
    return Graphic(x, y, 8, 4, "iterm", base64.b64encode(stream.getvalue()).decode("ascii"))


def frame(*tiles, size=(80, 24)):
    screen = Screen(*size)
    for graphic in tiles:
        screen.place(graphic)
    return screen


def test_grid_uploads_each_placement_once_as_thumbnails_arrive_out_of_order():
    renderer = Renderer()
    renderer.diff(frame())
    tiles = []
    for index in reversed(range(28)):
        row, col = divmod(index, 7)
        new = tile(1 + col * 11, 1 + row * 5)
        tiles.insert(0, new)
        output = renderer.diff(frame(*tiles), overlay=True)
        assert "\033[2J" not in output
        assert output.count("1337;File=") == 1
        assert new.render(0) in output
    assert "1337;File=" not in renderer.diff(frame(*reversed(tiles)), overlay=True)


def test_move_replace_and_remove_clear_stale_cells_and_restore_remaining_images():
    renderer = Renderer()
    first, second = tile(2, 3), tile(20, 3)
    renderer.diff(frame(first, second))
    for current in (replace(first, y=10), tile(2, 10, "red"), None):
        updated = frame(second, current) if current else frame(second)
        output = renderer.diff(updated)
        assert output.index("\033[2J") < output.index(second.render(0))
        assert output.count("1337;File=") == len(updated.graphics)
        if current:
            assert current.render(0) in output
        assert "1337;File=" not in renderer.diff(updated)


def test_only_images_on_repainted_rows_return_until_resize_or_explicit_refresh():
    renderer = Renderer()
    first, second = tile(2, 3), tile(20, 12)
    screen = frame(first, second)
    renderer.diff(screen)
    screen.put(0, 2, "Pages")
    assert "1337;File=" not in renderer.diff(screen)
    screen.put(5, 20, "Caption")
    output = renderer.diff(screen)
    assert first.render(0) in output and second.render(0) not in output
    resized = frame(first, second, size=(90, 30))
    assert renderer.diff(resized).count("1337;File=") == 2
    renderer.size = None
    assert renderer.diff(resized).count("1337;File=") == 2
