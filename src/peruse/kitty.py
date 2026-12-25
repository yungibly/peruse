"""Kitty Graphics Protocol over direct, in-band terminal escape sequences."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .screen import Graphic


def passthrough(sequence: str) -> str:
    """Quote one terminal command for tmux with allow-passthrough enabled."""
    if os.getenv("TMUX"):
        return "\033Ptmux;" + sequence.replace("\033", "\033\033") + "\033\\"
    return sequence


def _pane_origin() -> tuple[int, int]:
    """Passthrough cursor positions are relative to the host, even in a split."""
    pane = os.getenv("TMUX_PANE", "")
    if not os.getenv("TMUX") or not pane.startswith("%") or not pane[1:].isdigit():
        return 0, 0
    fields = "#{pane_left} #{pane_top} #{status-position} #{status}"
    try:
        result = subprocess.check_output(
            ["tmux", "display-message", "-p", "-t", pane, fields],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=0.2,
            text=True,
        )
        left, top, position, status = result.split()
        lines = 0
        if position == "top" and status != "off":
            lines = 1 if status == "on" else int(status)
        return int(left), int(top) + lines
    except (OSError, ValueError, subprocess.SubprocessError):
        # tmux may be running outside a container or on another host.
        return 0, 0


def _delete(identifier: int, placement: int = 0) -> str:
    # Lowercase i removes only a placement. Uppercase I frees the PNG as well.
    target = f"i,i={identifier},p={placement}" if placement else f"I,i={identifier}"
    return passthrough(f"\033_Ga=d,d={target},q=2\033\\")


def display(image: Graphic, identifier: int, placement: int = 1, *, upload: bool = True) -> str:
    """Transmit a PNG once, then move, resize or crop it with small a=p commands."""
    cursor = f"\033[{image.y + 1};{image.x + 1}H"
    params = f"i={identifier},p={placement},c={image.width},r={image.height},C=1,q=2"
    if image.source is not None:
        x, y, width, height = image.source
        params += f",x={x},y={y},w={width},h={height}"
    if not upload:
        return passthrough(f"{cursor}\033_Ga=p,{params}\033\\")

    # Kitty allows at most 4096 base64 bytes per packet. Leave room for the
    # control fields on multiplexers limiting the whole DCS to 4096 bytes.
    tmux = bool(os.getenv("TMUX"))
    size = 3840 if tmux else 4096
    header = f"a=T,f=100,{params},"
    packets = [] if tmux else [cursor]
    for start in range(0, len(image.data), size):
        data = image.data[start : start + size]
        more = int(start + size < len(image.data))
        # The terminal uses the cursor at the end of the upload. Keep that
        # cursor move inside the same DCS as the final packet for tmux.
        head = cursor if tmux and not more else ""
        packet = f"{head}\033_G{header}m={more};{data}\033\\"
        packets.append(passthrough(packet) if tmux else packet)
        header = "q=2,"
    return "".join(packets)


@dataclass(slots=True)
class _Image:
    identifier: int
    placements: dict[Graphic, int] = field(default_factory=dict)

    def update(self, previous: _Image | None, *, redraw: bool, refresh: bool) -> str:
        """Match unchanged copies first, then reuse placement IDs for moves."""
        old = previous.placements if previous else {}
        spare = set(old.values())
        for graphic in self.placements.keys() & old.keys():
            self.placements[graphic] = old[graphic]
            spare.remove(old[graphic])
        next_id = max(old.values(), default=0) + 1
        upload = previous is None or refresh
        commands = []
        for graphic, placement in self.placements.items():
            if not placement:
                if spare:
                    placement = spare.pop()
                else:
                    placement, next_id = next_id, next_id + 1
                self.placements[graphic] = placement
            elif not redraw:
                continue
            commands.append(display(graphic, self.identifier, placement, upload=upload))
            upload = False
        commands.extend(_delete(self.identifier, p) for p in spare)
        return "".join(commands)


class Kitty:
    """Track terminal storage for the visible frame and at most one covered frame."""

    def __init__(self):
        self.images: dict[str, _Image] = {}
        self._covered: set[str] | None = None
        self._origin: tuple[int, int] | None = None

    def delete(self, keep: dict[int, Graphic] | None = None) -> str:
        retained = {g.data for g in (keep or {}).values() if g.method == "kitty"}
        return "".join(
            _delete(img.identifier) for data, img in self.images.items() if data not in retained
        )

    def diff(
        self, graphics: dict[int, Graphic], *, overlay: bool, redraw: bool, refresh: bool
    ) -> str:
        if redraw:
            self._origin = None
        if not overlay or refresh:
            self._covered = None
        elif self._covered is None:
            self._covered = set(self.images)

        # Screen keys are suggested IDs. Keying the cache by the PNG itself
        # preserves images through reordering and lets copies share an upload.
        # Python caches string hashes on unchanged frames.
        current: dict[str, _Image] = {}
        used = {image.identifier for image in self.images.values()}
        for identifier, graphic in graphics.items():
            if graphic.method != "kitty":
                continue
            if self._origin is None:
                self._origin = _pane_origin()
            left, top = self._origin
            if left or top:
                graphic = replace(graphic, x=graphic.x + left, y=graphic.y + top)
            data = graphic.data
            if data not in current:
                if previous := self.images.get(data):
                    identifier = previous.identifier
                else:
                    while identifier in used:
                        identifier += 1
                    used.add(identifier)
                current[data] = _Image(identifier)
            current[data].placements[graphic] = 0
        for data in self._covered or ():
            if data not in current:
                current[data] = _Image(self.images[data].identifier)

        # Upload before retiring the last page, even on terminals where
        # synchronized output can time out during a large transfer.
        commands = [
            image.update(self.images.get(data), redraw=redraw, refresh=refresh)
            for data, image in current.items()
        ]
        commands.extend(
            _delete(image.identifier) for data, image in self.images.items() if data not in current
        )
        self.images = current
        return "".join(commands)
