"""Terminal lifetime, input decoding and a small asynchronous rendering loop."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sys
from collections import deque
from contextlib import contextmanager, suppress

from prompt_toolkit.input import create_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import create_output

from .graphics import Graphics
from .screen import Renderer, color_depth

KEYS = {
    Keys.ControlI: "tab",
    Keys.ControlM: "enter",
    Keys.ControlJ: "enter",
    Keys.ControlH: "backspace",
    Keys.ScrollUp: "up",
    Keys.ScrollDown: "down",
    Keys.SIGINT: "c-c",
}
MOUSE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)[Mm]")


@contextmanager
def session(out, inp):
    with inp.raw_mode():
        try:
            out.enter_alternate_screen()
            out.hide_cursor()
            out.disable_autowrap()
            out.enable_bracketed_paste()
            out.flush()
            yield
        finally:
            out.write_raw("\033[?1002l\033[?1000l\033[?1006l")
            out.disable_bracketed_paste()
            out.reset_attributes()
            out.enable_autowrap()
            out.show_cursor()
            out.quit_alternate_screen()
            out.flush()


class Terminal:
    def __init__(self, app):
        self.app = app
        self.out = create_output(stdout=sys.stdout)
        self.inp = create_input()
        self.screen = None
        self.renderer = Renderer()
        self.graphics = Graphics()
        self.remeasure = True
        self.plain = color_depth() == 0
        self.mouse = False
        self.drag = None
        self.timer = None
        self.retry = None
        self.keys = deque()

    def ready(self):
        for key in self.graphics.keys(self.inp.read_keys()):
            self.keys.append(key)
        if self.inp.closed:
            self.app.running = False
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(0.05, self.flush)
        self.app.changed.set()

    def flush(self):
        for key in self.graphics.keys(self.inp.flush_keys(), flush=True):
            self.keys.append(key)
            self.app.changed.set()

    def pointer(self, button, y, x):
        app, screen = self.app, self.screen
        r = app.reader
        if button in {80, 81} and not app.panel and r and r.picture:
            r.viewer.zoom_at(r.picture, "+" if button == 80 else "-", x, y)
            app.notify = ""
            r.dirty = True
            return
        if button in {64, 65}:
            down = button == 65
            if app.panel or r and (r.picture or r.select is not None):
                app.handle("down" if down else "up")
            elif r:
                app.notify = ""
                r.line(3 if down else -3)
            return
        if button in {32, 48}:
            if self.drag and r and r.picture and not app.panel:
                if r.page_selection:
                    if pos := r.viewer.point(r.picture, x, y):
                        r.page_selection.extend(pos)
                    return
                old_x, old_y = self.drag
                if button == 32 and self.may_select and r.begin_page_selection(old_x, old_y):
                    app.notify = ""
                    if pos := r.viewer.point(r.picture, x, y):
                        r.page_selection.extend(pos)
                    return
                r.viewer.drag(r.picture, x - old_x, y - old_y)
                self.may_select = False
                self.drag = x, y
                r.panned()
                return
            if (
                self.drag
                and r
                and not app.panel
                and not r.picture
                and (end := r.word_at(y, x, nearest=True))
            ):
                r.select_words(self.drag, end)
            return
        self.drag = None
        if button not in {0, 2, 16}:
            return
        right = button == 2
        action = screen.clicked(y, x)
        if app.panel or action and not right:
            app.click(action, right=right)
        elif r and not r.picture:
            point = r.word_at(y, x)
            if right:
                if point or r.select is not None:
                    if r.select is None:
                        r.select_words(point, point)
                    app.selection_actions()
                else:
                    app.help("reader")
            elif r.select is not None:
                app.handle("escape")
                self.drag = point
            elif point:
                self.drag = point
            elif screen.w >= 72 and (x < 2 or x >= screen.w - 2):
                app.handle("left" if x < 2 else "right")
        elif right and r:
            if r.page_selection or r.begin_page_selection(x, y):
                app.selection_actions()
            else:
                app.help("picture")
        elif r and r.picture:
            self.may_select = button == 0
            if r.page_selection:
                r.page_selection = None
                if button == 0:
                    r.begin_page_selection(x, y)
            self.drag = x, y

    def dispatch(self, press):
        key = press.key
        if self.screen and (self.screen.w < 20 or self.screen.h < 6):
            if key in {"q", Keys.ControlC, Keys.ControlQ}:
                self.app.running = False
            return
        if key == Keys.Vt100MouseEvent:
            if self.screen and self.mouse and (m := MOUSE.fullmatch(press.data)):
                button, x, y = map(int, m.groups())
                if press.data.endswith("m"):
                    self.drag = None
                else:
                    self.pointer(button, y - 1, x - 1)
            return
        self.drag = None
        if key == Keys.BracketedPaste:
            self.app.handle("paste", press.data)
        elif key == Keys.ControlL:
            self.renderer.size = None
        else:
            self.app.handle(KEYS.get(key, key.value if isinstance(key, Keys) else key))

    def resized(self):
        self.drag = None
        self.remeasure = True
        self.app.changed.set()

    def dispatch_pending(self):
        press = self.keys.popleft()
        self.dispatch(press)
        if press.key not in {Keys.PageDown, Keys.PageUp}:
            return
        # Whole-page turns don't depend on intermediate viewport geometry.
        # Render once for a burst of repeats. Never consume a prompt key.
        r = self.app.reader
        while (
            r
            and r.picture
            and not r.picture.key
            and self.app.running
            and not self.app.panel
            and self.keys
            and self.keys[0].key == press.key
        ):
            self.dispatch(self.keys.popleft())

    def retry_graphics(self):
        if self.graphics.retry_needed and self.app.running:
            self.resized()

    def paint(self):
        size = self.out.get_size()
        if self.remeasure and os.name == "posix":
            query = self.graphics.probe(sys.stdout.fileno(), first=self.screen is None)
            if query:
                self.out.write_raw(query)
            if self.screen is None and self.graphics.retry_needed:
                self.retry = asyncio.get_running_loop().call_later(0.12, self.retry_graphics)
            self.remeasure = False
        if os.name == "posix" and (query := self.graphics.color_query()):
            self.out.write_raw(query)
        if self.app.prefs.mouse != self.mouse:
            self.mouse = self.app.prefs.mouse
            flag = "h" if self.mouse else "l"
            self.out.write_raw(f"\033[?1000{flag}\033[?1002{flag}\033[?1006{flag}")
        self.screen = self.app.draw(size.columns, size.rows, self.plain)
        self.out.write_raw(
            self.renderer.diff(self.screen, overlay=bool(self.app.panel)) + self.app.output
        )
        self.app.output = ""
        self.out.flush()

    async def run(self, **start):
        loop = asyncio.get_running_loop()

        def stop():
            self.app.running = False
            self.app.changed.set()

        handlers = []
        for name, callback in (
            ("SIGWINCH", self.resized),
            ("SIGTERM", stop),
            ("SIGHUP", stop),
        ):
            if sig := getattr(signal, name, None):
                with suppress(NotImplementedError, RuntimeError):
                    loop.add_signal_handler(sig, callback)
                    handlers.append(sig)
        try:
            with self.graphics.active(), session(self.out, self.inp), self.inp.attach(self.ready):
                self.app.start(**start)
                self.app.changed.set()
                try:
                    while self.app.running:
                        self.app.tick()
                        if os.name == "nt" and self.screen:
                            size = self.out.get_size()
                            if (self.screen.w, self.screen.h) != (size.columns, size.rows):
                                self.app.changed.set()
                        if self.app.changed.is_set() or self.keys:
                            self.app.changed.clear()
                            if self.keys:
                                self.dispatch_pending()
                            if self.app.running:
                                self.paint()
                            if self.keys:
                                await asyncio.sleep(0)
                                continue
                        if self.app.running:
                            with suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(self.app.changed.wait(), 0.15)
                finally:
                    self.out.write_raw(self.renderer.delete_graphics())
                    if self.timer:
                        self.timer.cancel()
                    if self.retry:
                        self.retry.cancel()
        finally:
            for sig in handlers:
                loop.remove_signal_handler(sig)
            self.inp.close()
            await self.app.shutdown()
