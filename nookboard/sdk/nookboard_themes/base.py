"""What every theme can draw. A new theme sets the colors, and replaces the parts that it draws in its own way.

Places are those of nookboard_scene: a page is 100 wide. x and y are the upper left corner unless it says otherwise.
"""

from nookboard_scene import disc, page, panel, picture, right, shapes, stroke, words

CAP = 0.72  # How high a digit is, and
ABOVE = 0.14  # how much is empty above it, as parts of the size of the text.


def digits_wide(value, digit=0.6):
    """How many times its size a number or a time format is wide. Every digit has the same width."""
    return sum({":": 0.25, ".": 0.25, ",": 0.25, "-": 0.45, "–": 0.65, "°": 0.4}.get(char, digit) for char in value)


class Theme:
    font = "body"  # Unless another is chosen in the settings.

    # Colors by what they are for.
    bg = "#101418"
    ink = "#fff"
    quiet = "#b5b5b5"  # Text that matters less.
    accent = "#ffb454"  # Today, now, about to happen.
    on = "#000"  # Text on the accent.
    off = "#333"  # The part of a scale that is not reached.
    alarm = "#ff4538"
    route = None  # The first column of a list, or None for the ink.
    wet = None  # The chance of rain, or None for the ink.
    sunday, saturday = "#ff9a8f", "#9cc2ff"
    clouds, sun, drops = "#fff", "#ffd45c", "#8fd0ff"

    heavier = 0  # Added to the weight of every text.
    numbers = 700  # The weight of large numbers, and
    digit = 0.6  # how wide a digit is at this weight, as a part of its size.
    wide = True  # Whether a clock has hours and minutes on one line.
    pictures = True  # Whether a forecast has small pictures above its ranges.

    # The page

    def page(self, *parts, hour=12, weather=None, tall=False):
        """hour is the time of day and weather a kind() from nookboard_scene, for themes that show them."""
        return page(self.bg, self.behind(hour, weather), parts, tall=tall)

    def behind(self, hour, weather):
        """A picture under everything else."""

    # Text

    def text(self, value, size, x, y, color=None, weight=600, place=words, **more):
        weight = max(100, min(900, weight + self.heavier))
        return place(value, size, x, y, color or self.ink, weight, **more)

    def right(self, *args, **more):
        return self.text(*args, place=right, **more)

    # Numbers

    def number(self, value, x, y, w, h, color=None, clock=False, font="text"):
        """The one thing to read from across the room, as large as fits. The value may be a time format."""
        size = min(h / CAP, w / digits_wide(value, self.digit))
        top = y + (h - size * CAP) / 2 - size * ABOVE
        return words(value, size, x, top, color or self.ink, self.numbers, font, clock, -0.04)

    def big(self, value, size, x, y, color):
        """A part of a time format, for clocks with a layout of their own."""
        return words(value, size, x, y, color, self.numbers, "time", True, -0.06)

    # Scales

    def meter(self, share, x, y, w, color=None):
        """A share from 0 to 1, 7 high. The color is None unless something is wrong."""
        start, end, middle = x + 1.5, x + w - 1.5, y + 3.5
        return [
            shapes(self.off, stroke([(start, middle), (end, middle)], 3)),
            shapes(color or self.ink, stroke([(start, middle), (start + (end - start) * share, middle)], 3)),
        ]

    def span(self, first, last, x, y, h, now=False):
        """A range on an upright scale around x, as shares from the top."""
        color = self.accent if now else self.ink
        top, high = y + 2, h - 4
        return [
            shapes(self.off, stroke([(x, top), (x, top + high)], 4)),
            shapes(color, stroke([(x, top + first * high), (x, top + last * high)], 4)),
        ]

    # Tables

    def rules(self, x, y, w, step, count):
        """What is behind a list, no matter how many rows it has."""

    def row(self, x, y, w, h, hot, cuts=()):
        """What is behind one row of a list. cuts are where its columns end."""
        return panel(x, y, w, h, self.accent if hot else self.off, 2)

    def row_colors(self, hot):
        """For the route, the main text and the note."""
        return (self.on,) * 3 if hot else (self.route or self.ink, self.ink, self.quiet)

    def day(self, x, y, w, h, when):
        """What is behind a day of a calendar with its middle here, and the color of its number or None.

        w and h are the room for it. when is below 0 for days that are over, 0 for today, and above 0 for the others.
        """
        return (shapes(self.accent, disc(x, y, 0.45 * min(w, h))), self.on) if when == 0 else (None, None)

    def tile(self, x, y, w, h, now=False):
        """What is behind a small group, such as one hour."""

    def tile_color(self, now):
        """For the number in a tile."""
        return self.accent if now else self.ink

    def tile_quiet(self, now):
        """For the other text in a tile."""
        return self.quiet

    # Pictures

    def weather(self, kind, x, y, size):
        """A kind() from nookboard_scene, with its middle here."""
        return picture(kind, x, y, size / 25, self.clouds, self.sun, self.drops)
