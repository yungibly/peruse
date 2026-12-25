"""Terminal lifetime, input decoding and a small asynchronous rendering loop."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sys
from contextlib import contextmanager, suppress

from prompt_toolkit.input import create_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import create_output

from .screen import Renderer, delete_graphic

KEYS = {
    Keys.ControlI: "tab",
    Keys.ControlM: "enter",
    Keys.ControlJ: "enter",
    Keys.ControlH: "backspace",
    Keys.ScrollUp: "up",
    Keys.ScrollDown: "down",
    Keys.SIGINT: "c-c",
}
MOUSE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)M")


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
            out.write_raw("\033[?1000l\033[?1006l")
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
        self.plain = "NO_COLOR" in os.environ
        self.mouse = False
        self.timer = None
        self.keys = asyncio.Queue()

    def ready(self):
        for key in self.inp.read_keys():
            self.keys.put_nowait(key)
        if self.inp.closed:
            self.app.running = False
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(0.05, self.flush)
        self.app.changed.set()

    def flush(self):
        for key in self.inp.flush_keys():
            self.keys.put_nowait(key)
            self.app.changed.set()

    def dispatch(self, press):
        key = press.key
        if self.screen and (self.screen.w < 20 or self.screen.h < 6):
            if key in {"q", Keys.ControlC, Keys.ControlQ}:
                self.app.running = False
            return
        if key == Keys.Vt100MouseEvent:
            if self.screen and self.mouse and (m := MOUSE.fullmatch(press.data)):
                button, x, y = map(int, m.groups())
                if button in {64, 65}:
                    delta = 1 if button == 65 else -1
                    r = self.app.reader
                    if self.app.panel or r and (r.picture or r.select is not None):
                        self.app.handle("down" if delta > 0 else "up")
                    elif r:
                        r.line(delta * 3)
                elif button == 0:
                    self.app.click(self.screen.clicked(y - 1, x - 1))
            return
        if key == Keys.BracketedPaste:
            self.app.handle("paste", press.data)
        elif key == Keys.ControlL:
            self.renderer.size = None
        else:
            self.app.handle(KEYS.get(key, key.value if isinstance(key, Keys) else key))

    def paint(self):
        size = self.out.get_size()
        if self.app.prefs.mouse != self.mouse:
            self.mouse = self.app.prefs.mouse
            flag = "h" if self.mouse else "l"
            self.out.write_raw(f"\033[?1000{flag}\033[?1006{flag}")
        self.screen = self.app.draw(size.columns, size.rows, self.plain)
        self.out.write_raw(self.renderer.diff(self.screen) + self.app.output)
        self.app.output = ""
        self.out.flush()

    async def run(self, **start):
        loop = asyncio.get_running_loop()

        def stop():
            self.app.running = False
            self.app.changed.set()

        handlers = []
        for name, callback in (
            ("SIGWINCH", self.app.changed.set),
            ("SIGTERM", stop),
            ("SIGHUP", stop),
        ):
            if sig := getattr(signal, name, None):
                with suppress(NotImplementedError, RuntimeError):
                    loop.add_signal_handler(sig, callback)
                    handlers.append(sig)
        try:
            with session(self.out, self.inp), self.inp.attach(self.ready):
                self.app.start(**start)
                self.app.changed.set()
                try:
                    while self.app.running:
                        self.app.tick()
                        if os.name == "nt" and self.screen:
                            size = self.out.get_size()
                            if (self.screen.w, self.screen.h) != (size.columns, size.rows):
                                self.app.changed.set()
                        if self.app.changed.is_set() or not self.keys.empty():
                            self.app.changed.clear()
                            if not self.keys.empty():
                                self.dispatch(self.keys.get_nowait())
                            if self.app.running:
                                self.paint()
                            if not self.keys.empty():
                                await asyncio.sleep(0)
                                continue
                        if self.app.running:
                            with suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(self.app.changed.wait(), 0.15)
                finally:
                    self.out.write_raw(delete_graphic(self.renderer.graphic))
                    if self.timer:
                        self.timer.cancel()
        finally:
            for sig in handlers:
                loop.remove_signal_handler(sig)
            self.inp.close()
            await self.app.shutdown()
