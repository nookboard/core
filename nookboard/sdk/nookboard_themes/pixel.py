"""Everything is a dot, and a dot is off, on, or red."""

from nookboard_scene import (
    DIM, RED, UNLIT, disc, discs, dot_number, dot_picture, dot_width, panel, ring, shapes,
)

from .base import Theme


class Look(Theme):
    font = "tech"
    bg, ink, quiet, accent, on, off, alarm = "#000", "#fff", DIM, RED, "#000", UNLIT, RED
    sunday, saturday = RED, DIM
    wide = pictures = False

    def number(self, value, x, y, w, h, color=None, clock=False, font="text"):
        color = color or self.ink
        degrees = value.endswith("°")
        value = value.removesuffix("°")
        columns = 11 if clock else dot_width(value)
        pitch = min(w / columns, h / 7)
        wide = columns * pitch
        y += (h - 7 * pitch) / 2
        mark = shapes(color, ring(x + wide + 4.2, y + 3, 2.3, 1.65)) if degrees else None
        return [dot_number(value, wide, x, y, color, clock), mark]

    def meter(self, share, x, y, w, color=None):
        """Two rows of dots, lit column by column so that the length is the share. The first one is always on."""
        gaps = round((w - 3) / 3.85)
        step = (w - 3) / gaps
        points = [(x + 1.5 + i * step, y + 1.5 + j * step) for i in range(gaps + 1) for j in range(2)]
        count = max(1, round(share * len(points)))
        return [shapes(shade, *discs(some, 1.5))
                for shade, some in ((UNLIT, points[count:]), (color or self.ink, points[:count])) if some]

    def span(self, first, last, x, y, h, now=False):
        rows = int((h - 2.4) / 3) + 1
        start, end = round(first * (rows - 1)), round(last * (rows - 1))
        lit, unlit = [], []
        for i in range(rows):
            (lit if start <= i <= end else unlit).extend((x + side * 3, y + 1.2 + i * 3) for side in (-1, 0, 1))
        return [shapes(shade, *discs(some, 1.2))
                for shade, some in ((UNLIT, unlit), (RED if now else self.ink, lit)) if some]

    def rules(self, x, y, w, step, count):
        return shapes(UNLIT, *discs(
            [(x + 1.5 + i * 2.5, y + j * step) for j in range(count + 1) for i in range(int((w - 1.5) / 2.5) + 1)], 0.45,
        ))

    def row(self, x, y, w, h, hot, cuts=()):
        return panel(x, y, w, h, RED) if hot else None

    def day(self, x, y, w, h, when):
        """The days to come are lit."""
        color = RED if when == 0 else UNLIT if when < 0 else self.ink
        return shapes(color, disc(x, y, 0.45 * min(w, h))), "#c2c2c2" if when < 0 else self.on

    def weather(self, kind, x, y, size):
        return dot_picture(kind, x - size / 2, y - size * 0.45, size / 10)
