"""Per-book view choices. All coordinates are independent of terminal size."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .pictures import MAX_ZOOM, Picture


@dataclass
class PageView:
    mode: str = "auto"
    last: Picture | None = None

    @classmethod
    def load(cls, state: dict):
        mode = state.get("mode")
        view = cls(mode if mode in ("text", "page") else "auto")
        if type(state.get("index")) is int:

            def bounded(key, low, high, fallback):
                value = state.get(key)
                return value if type(value) in (int, float) and low <= value <= high else fallback

            view.last = Picture(
                state["index"],
                zoom=bounded("zoom", 1, MAX_ZOOM, 1),
                x=bounded("x", 0, 1, 0.5),
                y=bounded("y", 0, 1, 0.5),
                fits_width=state.get("width") is True,
                night=state.get("night") is True,
            )
        return view

    def remember(self, picture: Picture | None):
        if picture and not picture.key:
            self.last = picture

    def at(self, index: int) -> Picture:
        old = self.last
        if not old:
            return Picture(index)
        if old.index == index:
            return replace(old)
        page = Picture(index, night=old.night)
        if old.fits_width:
            page.adjust("w")
        elif old.zoom > 1:
            page.zoom, page.x, page.y = min(MAX_ZOOM, old.zoom), old.x, 0
        return page

    def state(self, picture: Picture | None) -> dict:
        self.remember(picture)
        state = {"mode": self.mode}
        if p := self.last:
            state.update(
                index=p.index, zoom=p.zoom, x=p.x, y=p.y, width=p.fits_width, night=p.night
            )
        return state
