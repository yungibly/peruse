"""Per-book view choices. All coordinates are independent of terminal size."""

from __future__ import annotations

from dataclasses import dataclass, replace
from sys import float_info

from .pictures import Picture


@dataclass
class PageView:
    mode: str = "auto"
    last: Picture | None = None

    @classmethod
    def load(cls, state: dict):
        mode = state.get("mode")
        view = cls(mode if mode in ("text", "page") else "auto")
        # 0.4 recorded its unmodified default as a whole-page view. Promote
        # only untouched automatic pages; respect saved manual zoom and pan.
        if (
            mode == "auto"
            and "adaptive" not in state
            and state.get("zoom") == 1
            and not state.get("width")
            and not state.get("night")
            and state.get("x") == state.get("y") == 0.5
        ):
            return view
        if type(state.get("index")) is int:

            def bounded(key, low, high, fallback):
                value = state.get(key)
                return value if type(value) in (int, float) and low <= value <= high else fallback

            view.last = Picture(
                state["index"],
                # The viewer applies the page-specific limit once it knows its dimensions.
                zoom=bounded("zoom", 1, float_info.max, 1),
                x=bounded("x", 0, 1, 0.5),
                y=bounded("y", 0, 1, 0.5),
                fits_width=state.get("width") is True,
                night=state.get("night") is True,
                adaptive=state.get("adaptive") is True,
                original=state.get("original") is True,
            )
        return view

    def remember(self, picture: Picture | None):
        if picture and not picture.key:
            self.last = picture

    def at(self, index: int, *, adaptive=False) -> Picture:
        old = self.last
        if not old:
            return Picture(index, adaptive=adaptive, y=0 if adaptive else 0.5)
        if old.index == index:
            return replace(old)
        page = Picture(index, night=old.night, original=old.original)
        if old.fits_width:
            page.adjust("w")
        elif old.adaptive:
            page.adjust("W")
        elif old.zoom > 1:
            page.zoom, page.x, page.y = old.zoom, old.x, 0
        return page

    def state(self, picture: Picture | None) -> dict:
        self.remember(picture)
        state = {"mode": self.mode}
        if p := self.last:
            state.update(
                index=p.index,
                zoom=p.zoom,
                x=p.x,
                y=p.y,
                width=p.fits_width,
                night=p.night,
                adaptive=p.adaptive,
                original=p.original,
            )
        return state
