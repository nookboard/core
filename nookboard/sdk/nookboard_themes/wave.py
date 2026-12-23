"""Water: the more there is of something, the higher and deeper it stands."""

from nookboard_scene import disc, panel, shapes, stroke

from .base import Theme

DEPTHS = "#8fc0ff", "#2f7df0", "#0f4db8"  # From the surface down.


class Look(Theme):
    bg = {"stops": [[0, "#eef5ff"], [1, "#cfe2fc"]], "angle": 135}
    ink, quiet, accent, on, off, alarm = "#0b2545", "#33517a", "#0f5fc2", "#fff", "#c3d7f2", "#c42b1c"
    route = wet = "#0f5fc2"
    sunday, saturday = "#c42b1c", "#0f5fc2"
    clouds, sun, drops = "#5d86bd", "#f2a100", "#2f7df0"
    heavier, numbers = 0, 600

    def behind(self, hour, weather):
        """Pale rings, so that text can be read on them."""
        return [shapes("#8fc0ff38", disc(88, 74, radius)) for radius in (46, 34, 22)]

    def _water(self, start, end, thick, color):
        """Layers from start to end, each a little shorter than the one before."""
        depths = (color,) if color else DEPTHS
        parts = []
        for i, shade in enumerate(depths):
            share = 1 - i * 0.2
            reach = [a + (b - a) * share for a, b in zip(start, end)]
            parts.append(shapes(shade, stroke([start, reach], thick)))
        return parts

    def meter(self, share, x, y, w, color=None):
        thick = 5
        start, full = (x + thick / 2, y + 3.4), x + w - thick / 2
        return [
            shapes(self.off, stroke([start, (full, start[1])], thick)),
            self._water(start, (start[0] + (full - start[0]) * share, start[1]), thick, color),
        ]

    def span(self, first, last, x, y, h, now=False):
        """Stands on the lowest temperature. Today is filled, the other days are shallow."""
        thick = min(8, h / 2.4)
        top, high = y + thick / 2, h - thick
        low, up = (x, top + last * high), (x, top + first * high)
        return [shapes(self.off, stroke([(x, top), (x, top + high)], thick)), self._water(low, up, thick, None if now else "#6ea8f5")]

    def row(self, x, y, w, h, hot, cuts=()):
        return panel(x, y, w, h, self.accent if hot else "#ffffffd9", 3)

    def day(self, x, y, w, h, when):
        return (shapes(self.accent, disc(x, y, 0.44 * min(w, h))), self.on) if when == 0 else (None, None)

    def tile(self, x, y, w, h, now=False):
        return panel(x, y, w, h, "#ffffffd9", 3)
