"""A thin line for what there is, and an amber dot for where it stands."""

from nookboard_scene import disc, put, ring, shapes, stroke
from nookboard_weather import icon

from .base import Theme

CODES = {"sun": 0, "moon": 0, "partly": 2, "cloud": 3, "fog": 45, "rain": 61, "snow": 71, "storm": 95}


class Look(Theme):
    bg, ink, quiet, accent, on, off, alarm = "#101418", "#f2f4f5", "#a3adb5", "#ffb454", "#ffb454", "#39424a", "#ff8a80"
    sunday, saturday = "#ff9a8f", "#9cc2ff"
    heavier, numbers = -100, 300

    def meter(self, share, x, y, w, color=None):
        """The dot is as thick as the line. A larger one would look like the handle of a slider."""
        thick = 1.8
        middle, start = y + 3, x + thick / 2
        at = start + (w - thick) * share
        return [
            shapes(self.off, stroke([(start, middle), (x + w - thick / 2, middle)], 0.7)),
            shapes(color or self.ink, stroke([(start, middle), (at, middle)], thick)),
            shapes(color or self.accent, disc(at, middle, thick / 2)),
        ]

    def span(self, first, last, x, y, h, now=False):
        """The dot is the highest temperature of today."""
        thick = 1.8
        top, high = y + thick / 2, h - thick
        ends = [(x, top + share * high) for share in (first, last)]
        return [
            shapes(self.off, stroke([(x, top), (x, top + high)], 0.7)), shapes(self.ink, stroke(ends, thick)),
            shapes(self.accent, disc(*ends[0], thick / 2)) if now else None,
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
