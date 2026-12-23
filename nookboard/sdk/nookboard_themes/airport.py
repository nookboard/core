"""Everything is on a split flap, and what matters now is yellow."""

from nookboard_scene import BOARD, CREAM, FLAP, YELLOW, flap, panel

from .base import Theme

TILES = 10
NARROW = {".": 0.45, ",": 0.45, "°": 0.76, "-": 0.7}


class Look(Theme):
    font = "tech"
    bg, ink, quiet, accent, on, off, alarm = BOARD, CREAM, "#c9c2b0", YELLOW, "#1a1815", "#34342f", "#ff8f7a"
    wet = "#b9d4ff"
    sunday, saturday = "#ff8f7a", "#b9d4ff"
    clouds, sun, drops = CREAM, YELLOW, "#b9d4ff"
    wide = False

    def number(self, value, x, y, w, h, color=None, clock=False, font="text"):
        """A flap for every sign, or for each part of the time."""
        parts = [value] if clock else list(value)
        gap = 1.2
        # Signs get narrower flaps, so that the digits can be larger.
        shares = [NARROW.get(part, 1) for part in parts]
        wide = min((w - gap * (len(parts) - 1)) / sum(shares), h * (1.5 if clock else 0.95))
        size = min(h * 0.92, wide * (0.75 if clock else 1.4))
        flaps = []
        for part, share in zip(parts, shares):
            flaps.append(flap(part, size, x, y, wide * share, h, color or self.ink, clock, font))
            x += wide * share + gap
        return flaps

    def _tiles(self, places, lit, color):
        """Small flaps, of which some show their colored side."""
        parts = []
        for i, (x, y, w, h) in enumerate(places):
            parts += [panel(x, y, w, h, color if i in lit else FLAP, 0.7), panel(x, y + h / 2 - 0.15, w, 0.3, "#0c0b0a")]
        return parts

    def meter(self, share, x, y, w, color=None):
        step = w / TILES
        places = [(x + i * step, y + 0.4, step - 0.7, 6) for i in range(TILES)]
        return self._tiles(places, range(max(1, round(share * TILES))), color or self.ink)

    def span(self, first, last, x, y, h, now=False):
        count = max(4, round(h / 3.4))
        step = h / count
        lit = range(round(first * (count - 1)), round(last * (count - 1)) + 1)
        places = [(x - 5, y + i * step, 10, step - 0.6) for i in range(count)]
        return self._tiles(places, lit, self.accent if now else self.ink)

    def row(self, x, y, w, h, hot, cuts=()):
        """A flap for every column."""
        edges = [x, *cuts, x + w]
        return [panel(start, y, end - start - 0.8, h, FLAP, 1.6) for start, end in zip(edges, edges[1:])]

    def row_colors(self, hot):
        return (self.accent,) * 3 if hot else super().row_colors(hot)

    def day(self, x, y, w, h, when):
        high = min(9.3, h - 0.8) if h < 12 else h - 1.2
        return panel(x - w * 0.45, y - high / 2, w * 0.9, high, self.accent if when == 0 else FLAP, 1), None

    def tile(self, x, y, w, h, now=False):
        return panel(x, y, w, h, FLAP, 1.6)
