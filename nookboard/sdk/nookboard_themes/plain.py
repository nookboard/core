"""A thin line for what there is, and one amber dot for where it stands."""

from nookboard_scene import disc, put, ring, shapes, stroke
from nookboard_weather import icon

from .base import Theme

CODES = {"sun": 0, "moon": 0, "partly": 2, "cloud": 3, "fog": 45, "rain": 61, "snow": 71, "storm": 95}


class Look(Theme):
    bg, ink, quiet, accent, on, off, alarm = "#101418", "#f2f4f5", "#a3adb5", "#ffb454", "#ffb454", "#39424a", "#ff8a80"
    sunday, saturday = "#ff9a8f", "#9cc2ff"
    heavier, numbers = -100, 300

    def meter(self, share, x, y, w, color=None):
        middle, at = y + 3, x + 1.5 + (w - 3) * share
        return [
            shapes(self.off, stroke([(x + 0.4, middle), (x + w - 0.4, middle)], 0.7)),
            shapes(color or self.ink, stroke([(x + 0.4, middle), (at, middle)], 0.9)),
            shapes(color or self.accent, disc(at, middle, 1.6)),
        ]

    def span(self, first, last, x, y, h, now=False):
        """The dot is the highest temperature of today."""
        top, high = y + 1.6, h - 3.2
        ends = [(x, top + share * high) for share in (first, last)]
        return [
            shapes(self.off, stroke([(x, top), (x, top + high)], 0.7)), shapes(self.ink, stroke(ends, 0.9)),
            shapes(self.accent if now else self.ink, disc(*ends[0], 1.6 if now else 1)),
        ]

    def row(self, x, y, w, h, hot, cuts=()):
        line = shapes(self.accent if hot else self.off, stroke([(x + 1.5, y + h), (x + w - 1.5, y + h)], 0.5))
        return [line, shapes(self.accent, disc(x + w - 1.5, y + h, 1.3)) if hot else None]

    def day(self, x, y, w, h, when):
        return (shapes(self.accent, ring(x, y, 0.43 * min(w, h), 0.6)), self.accent) if when == 0 else (None, None)

    def weather(self, kind, x, y, size):
        node = {"type": "icon", "size": round(size, 2), "color": self.ink, "accent": self.accent, "stroke": 1.1,
                "paths": icon(CODES[kind], kind != "moon")}
        return put(node, x - size / 2, y - size / 2)
