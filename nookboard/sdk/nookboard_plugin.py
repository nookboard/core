"""Builds views and talks to the core. Every plugin backend can import this, so it uses the standard library only."""

import json
import sys
import threading

# Shared by the themes of all official plugins.
CARD = {"stops": [[0, "#2b2924"], [0.5, "#2b2924"], [0.5, "#1d1b16"], [1, "#1d1b16"]]}
SKY = {"stops": [[0, "#b4d6fa"], [1, "#d9d2f3"]], "angle": 135}
GLYPHS = {
    "0": "01110 10001 10011 10101 11001 10001 01110",
    "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111",
    "3": "11111 00010 00100 00010 00001 10001 01110",
    "4": "00010 00110 01010 10010 11111 00010 00010",
    "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110",
    "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110",
    "9": "01110 10001 10001 01111 00001 00010 01100",
    " ": "00000 00000 00000 00000 00000 00000 00000",
    ":": "0 0 1 0 1 0 0",
}


def text(value, size, **more):
    return {"type": "text", "value": value, "size": size, **more}


def box(kind, *children, **more):
    """Leaves out children that are None."""
    return {"type": kind, "children": [c for c in children if c is not None], **more}


def row(*children, **more):
    return box("row", *children, **more)


def column(*children, **more):
    return box("column", *children, **more)


def flap(content, height, *corner, **more):
    """A card of a flip clock, with a line across its middle."""
    middle = column(content, at=[0.5, 0.5])
    line = row(bg="#0b0a08", h=0.8, at=[None, 0.5])
    return box("stack", middle, line, *corner, bg=CARD, radius=2.5, h=height, **more)


def begin():
    """Returns the start message, and an event that is set when the core wants this program to end."""
    start = json.loads(sys.stdin.readline())
    stop = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
    return start, stop


class Screen:
    """Sends views, but only those that changed."""

    def __init__(self):
        self._shown = {}

    def show(self, views):
        for i, view in enumerate(views):
            if self._shown.get(i) != view:
                print(json.dumps({"type": "view", "widget": i, "view": view}), flush=True)
                self._shown[i] = view
