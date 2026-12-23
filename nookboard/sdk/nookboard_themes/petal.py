"""Things bloom: as many flowers as there is of something, and the biggest one holds the number."""

from nookboard_scene import blossom, cookie, panel, shapes, words

from .base import ABOVE, CAP, Theme, digits_wide


class Look(Theme):
    bg, ink, quiet, accent, on, off, alarm = "#23104a", "#cdbdff", "#b3a1ec", "#ffd45c", "#23104a", "#432b7a", "#ff9d82"
    hand = "#d9421f"
    wet = "#ff9d82"
    sunday, saturday = "#ff9d82", "#9fd0ff"
    clouds, sun, drops = "#fff", "#ffd45c", "#9fd0ff"
    heavier, numbers = 100, 800

    def number(self, value, x, y, w, h, color=None, clock=False, font="text"):
        """On a flower that is a little larger than its place."""
        if clock:
            return super().number(value, x, y, w, h, color, clock, font)
        if digits_wide(value) > 1.7:
            return self._wide_number(value, x, y, w, h, color, font)
        radius = min(h * 0.57, w * 0.47)
        cx, cy = x + radius, y + h / 2
        size = min(radius, radius * 1.36 / digits_wide(value))
        sign = words(value, size, cx - 50 + (size * 0.08 if value.endswith("°") else 0), cy - size * (ABOVE + CAP / 2),
                     self.on, self.numbers, font, spacing=-0.04, w=100, align="center")
        return [shapes(color or self.ink, *cookie(cx, cy, radius, 9)), sign]

    def _wide_number(self, value, x, y, w, h, color, font):
        """Longer numbers would be tiny on a round flower."""
        long = digits_wide(value, 0.63)
        size = min(h * 0.72, (w - h * 0.36) / long)
        wide = min(w, max(h * 1.15, size * long + h * 0.5))
        sign = words(value, size, x + wide / 2 - 50, y + h / 2 - size * (ABOVE + CAP / 2), self.on, self.numbers, font,
                     spacing=-0.04, w=100, align="center")
        return [shapes(color or self.ink, *blossom(x, y, wide, h)), sign]

    def _flowers(self, places, radius, lit, color):
        groups = ((self.off, [one for i, one in enumerate(places) if i not in lit]),
                  (color, [one for i, one in enumerate(places) if i in lit]))
        return [shapes(shade, *(path for place in some for path in cookie(*place, radius, 6, 0.34)))
                for shade, some in groups if some]

    def meter(self, share, x, y, w, color=None):
        """Ten flowers."""
        step = w / 10
        radius = min(3.2, step * 0.47)
        places = [(x + (i + 0.5) * step, y + 3.4) for i in range(10)]
        return self._flowers(places, radius, range(max(1, round(share * 10))), color or self.ink)

    def span(self, first, last, x, y, h, now=False):
        count = max(4, round(h / 4.2))
        step = h / count
        lit = range(round(first * (count - 1)), round(last * (count - 1)) + 1)
        places = [(x, y + (i + 0.5) * step) for i in range(count)]
        return self._flowers(places, min(2.6, step * 0.52), lit, self.accent if now else self.ink)

    def row(self, x, y, w, h, hot, cuts=()):
        return panel(x, y, w, h, self.accent if hot else "#341d66", min(h / 2, 6))

    def day(self, x, y, w, h, when):
        return (shapes(self.accent, *cookie(x, y, 0.53 * min(w, h), 8)), self.on) if when == 0 else (None, None)

    def tile(self, x, y, w, h, now=False):
        return panel(x, y, w, h, self.accent if now else "#341d66", min(w, h) / 2.4)

    def tile_color(self, now):
        return self.on if now else self.ink

    def tile_quiet(self, now):
        return self.on if now else self.quiet
