"""The view from a window at this hour. What counts is a light in the sky."""

from nookboard_scene import disc, hills, page, panel, shapes, stroke

from .base import Theme

# The sky from top to bottom, and the hills behind and in front. White text has to be readable everywhere.
SKIES = {
    "night": ((0, "#0b1440"), (0.55, "#2f3380"), (1, "#6b4a80"), "#2b2a63", "#171a45"),
    "dawn": ((0, "#2f4a8a"), (0.55, "#7a5088"), (1, "#94504f"), "#6a4070", "#432b58"),
    "day": ((0, "#124a8c"), (0.6, "#25629c"), (1, "#326894"), "#1f6256", "#17503f"),
    "dusk": ((0, "#3b1d52"), (0.5, "#7f3360"), (1, "#9c4644"), "#6a2a5c", "#3a1a48"),
    "grey": ((0, "#2b4468"), (0.6, "#446387"), (1, "#48647f"), "#355a7e", "#1f3a60"),
    "dark": ((0, "#10182c"), (0.6, "#2a3a5c"), (1, "#46587a"), "#24324f", "#131d33"),
}
STARS = (58, 3, 0.3), (74, 15, 0.25), (50, 12, 0.3), (3, 20, 0.25), (97, 30, 0.3), (72, 5, 0.3), (97, 4, 0.25)


def phase(hour, weather):
    name = "dawn" if 5 <= hour < 8 else "day" if 8 <= hour < 17 else "dusk" if 17 <= hour < 19 else "night"
    if weather in ("cloud", "fog", "rain", "snow", "storm"):
        return "dark" if name == "night" else "grey"
    return name


class Look(Theme):
    ink, quiet, accent, on, off, alarm = "#fff", "#e3e8fb", "#ffe3a0", "#3a1a48", "#ffffff40", "#ffb09c"
    route = wet = "#ffe3a0"
    sunday, saturday = "#ffc9a0", "#cfe0ff"
    clouds, sun, drops = "#fff", "#ffe3a0", "#fff"
    numbers = 600

    def page(self, *parts, hour=12, weather=None, tall=False):
        *stops, back, front = SKIES[phase(hour, weather)]
        ground = hills(back, front, 97 if tall else 52)
        if tall:  # Below the hills, which are only as high as a usual page.
            ground = [ground, panel(-50, 112, 200, 20, front)]
        stars = shapes("#ffffffcc", *(disc(*star) for star in STARS)) if phase(hour, weather) == "night" else None
        view = page({"stops": [list(stop) for stop in stops]}, stars, ground, anchor=1, tall=tall)
        # Only the hills belong at the bottom of a higher screen. The rest is in the middle, as in the other themes.
        view["children"] += page(None, *parts, tall=tall)["children"]
        return view

    def _light(self, x, y, radius, color):
        return [shapes("#ffffff2e", disc(x, y, radius * 1.7)), shapes(color or self.accent, disc(x, y, radius))]

    def meter(self, share, x, y, w, color=None):
        """How far the light has come. A sun at its end would look like the handle of a slider."""
        thick = 2.6
        middle, start, end = y + 3.2, x + thick / 2, x + w - thick / 2
        at = start + (end - start) * share
        return [
            shapes(self.off, stroke([(start, middle), (end, middle)], thick)),
            shapes(color or self.accent, stroke([(start, middle), (at, middle)], thick)),
        ]

    def span(self, first, last, x, y, h, now=False):
        """Light from the lowest temperature to the highest."""
        thick = 2.6
        top, high = y + thick / 2, h - thick
        ends = [(x, top + share * high) for share in (first, last)]
        return [
            shapes(self.off, stroke([(x, top), (x, top + high)], thick)),
            shapes(self.accent if now else self.ink, stroke(ends, thick)),
        ]

    def row(self, x, y, w, h, hot, cuts=()):
        return panel(x, y, w, h, self.accent if hot else "#0b1f3d80", 2.5)

    def day(self, x, y, w, h, when):
        if when:
            return None, None
        return self._light(x, y, 0.42 * min(w, h), None), self.on
