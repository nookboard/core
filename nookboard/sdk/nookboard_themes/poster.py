"""Two inks on black paper: orange, and pink printed over it a little out of place."""

from nookboard_scene import disc, panel, picture, shapes

from .base import Theme

SHIFT = 0.9


class Look(Theme):
    bg, ink, quiet, accent, on, off, alarm = "#0a0a0c", "#fff", "#c9c9ce", "#ff5a36", "#0a0a0c", "#26262b", "#ffd400"
    over = "#ffb3c7e0"
    route = "#ffb3c7"
    wet = "#ffb3c7"
    sunday, saturday = "#ff8b6f", "#ffb3c7"
    clouds, sun, drops = "#ffb3c7", "#ff5a36", "#fff"
    heavier, numbers, digit = 200, 900, 0.66
    wide = False

    def number(self, value, x, y, w, h, color=None, clock=False, font="text"):
        """Reaches over the edge of its place, as if the paper had been cut too small."""
        return super().number(value, x - 2, y - 3.5, w * 1.12, h * 1.16, color or self.accent, clock, font)

    def _block(self, x, y, w, h, color):
        return [panel(x, y, w, h, color or self.accent), panel(x + SHIFT, y + SHIFT, w, h, "#ffb3c780")]

    def meter(self, share, x, y, w, color=None):
        return [panel(x, y + 1, w, 5, self.off), self._block(x, y + 1, max(1, (w - SHIFT) * share), 5, color)]

    def span(self, first, last, x, y, h, now=False):
        top, high = y + first * (h - 2), max(2, (last - first) * (h - 2))
        bar = self._block(x - 4.5, top, 9, high, None) if now else panel(x - 4.5, top, 9, high, self.route)
        return [panel(x - 4.5, y, 9, h, self.off), bar]

    def row(self, x, y, w, h, hot, cuts=()):
        return self._block(x, y, w - SHIFT, h - SHIFT, None) if hot else panel(x, y, w, h, "#19191d")

    def day(self, x, y, w, h, when):
        if when:
            return None, None
        w, h = w * 0.92, min(h * 0.86, w)
        return self._block(x - w / 2, y - h / 2, w - SHIFT, h - SHIFT, None), self.on

    def weather(self, kind, x, y, size):
        """The sun shines through the cloud."""
        k = size / 25
        if kind != "partly":
            return super().weather(kind, x, y, size)
        return [picture("cloud", x - 1.5 * k, y + 1.5 * k, 0.9 * k, self.clouds),
                shapes("#ff5a36d9", disc(x + 5 * k, y - 4 * k, 5.4 * k))]
