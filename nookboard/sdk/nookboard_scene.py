"""Draws the themes of the official plugins. Standard library only.

A page is 100 wide and 66.67 high, and everything on it has a fixed place. Shapes are icon paths with thick, round
lines: a line without length is a disc. Texts name a role such as "time" as their font, see set_fonts.
"""

import calendar
import math

from nookboard_plugin import GLYPHS

HEIGHT = 66.67
TALL = 112  # Half of a screen, also of one that is a little wider than 3:2.
GRID = 24 / 100  # An icon has a grid of 24, here for the full width of the page.
WEEKDAYS = "월화수목금토일"  # In the order of Python's weekday().
CREDIT = "Open-Meteo CC BY 4.0"


# Placing

def page(bg, *parts, anchor=0.5, tall=False):
    """The anchor says where the page stands if the space is higher: 0.5 in the middle, 1 at the bottom.

    A tall page is for widgets that share the screen with others. It is TALL high instead of HEIGHT.
    """
    inside = {"type": "stack", "w": 100, "h": HEIGHT, "at": [0.5, anchor], "children": flat(parts)}
    if tall:  # Its parts reach below the usual page, whose upper left corner everything is placed from.
        inside = {"type": "stack", "w": 100, "h": TALL, "at": [0.5, anchor], "children": [inside | {"at": [0, 0]}]}
    return {"type": "stack", "bg": bg, "children": [inside]}


def flat(parts):
    """The nodes in nested lists, without empty values such as None and False."""
    nodes = []
    for part in parts:
        if isinstance(part, list | tuple):
            nodes += flat(part)
        elif part:
            nodes.append(part)
    return nodes


def put(node, x, y):
    """A node with its upper left corner here, which may be outside the page."""
    # Padding cannot be negative, so the box around it starts one page further left and up.
    return {
        "type": "column", "w": 200, "h": 2 * HEIGHT, "pad": [round(x + 100, 2), round(y + HEIGHT, 2)],
        "align": "start", "at": [1, 1], "children": [node],
    }


def words(value, size, x, y, color="#fff", weight=600, font="text", clock=False, spacing=0, **more):
    """A text, or with clock=True a time format, starting at x."""
    node = {
        "type": "text", "time" if clock else "value": value, "size": round(size, 2), "color": color, "weight": weight,
        "font": font, "spacing": spacing, "line": 1, **more,
    }
    return put(node, x, y)


def right(value, size, x, y, *style, **more):
    return words(value, size, x - 90, y, *style, w=90, align="right", **more)


def center(value, size, x, y, *style, **more):
    return words(value, size, x - 50, y, *style, w=100, align="center", **more)


def panel(x, y, w, h, color, radius=0):
    return put({"type": "row", "w": w, "h": h, "bg": color, "radius": radius}, x, y)


def fit(value, width, largest):
    """A size at which a short number is not wider than this."""
    return min(largest, width / sum({"-": 0.46, "°": 0.42, "1": 0.6}.get(char, 0.65) for char in value))


def set_fonts(node, fonts):
    """Replace the roles by fonts."""
    if "font" in node:
        node["font"] = fonts.get(node["font"], node["font"])
    for child in node.get("children", ()):
        set_fonts(child, fonts)
    return node


# Shapes

def shapes(color, *paths):
    """Shapes of one color, in the coordinates of the page."""
    parts = [{"d": d, "width": round(width * GRID, 3)} for d, width in paths]
    nodes = []
    for i in range(0, len(parts), 32):
        nodes.append(put({"type": "icon", "size": 100, "color": color, "paths": parts[i:i + 32]}, 0, 0))
    return nodes


def _point(x, y):
    return f"{x * GRID:.2f} {y * GRID:.2f}"


def disc(x, y, radius):
    return f"M{_point(x, y)}v.001", 2 * radius


def discs(points, radius):
    """Many discs of the same size, in as few paths as their length allows."""
    points = list(points)
    return [
        ("".join(f"M{_point(x, y)}v.001" for x, y in points[i:i + 24]), 2 * radius) for i in range(0, len(points), 24)
    ]


def stroke(points, width):
    return "M" + "L".join(_point(x, y) for x, y in points), width


def ring(x, y, radius, width, share=1):
    """A circle, or the first part of it, clockwise from the top."""
    turn = min(share, 0.999) * math.tau
    ends = [around(x, y, radius, turn * part) for part in (0, 0.5, 1)]
    r = f"{radius * GRID:.2f}"
    return f"M{_point(*ends[0])}" + "".join(f"A{r} {r} 0 0 1 {_point(*end)}" for end in ends[1:]), width


def around(x, y, radius, angle):
    return x + radius * math.sin(angle), y - radius * math.cos(angle)


def cookie(x, y, radius, bumps=9, bump=0.24):
    edge = [around(x, y, radius * (1 - bump), i * math.tau / bumps) for i in range(bumps)]
    return [disc(x, y, radius * (1 - bump / 2)), *discs(edge, radius * bump)]


def flower(x, y, radius):
    petals = [around(x, y, radius * 0.48, (i + 0.5) * math.tau / 4) for i in range(4)]
    return [disc(x, y, radius * 0.4), *discs(petals, radius * 0.52)]


def crescent(x, y, radius):
    """Discs along an arc, thickest in the middle. A full moon in one color could be a sun."""
    steps, thick = 48, radius * 0.36
    parts = []
    for i in range(2, steps - 1):  # The first and the last would be apart from the others.
        share = i / steps
        size = thick * math.sin(math.pi * share)
        parts.append(disc(*around(x, y, radius - size, math.tau * (0.36 + 0.62 * share)), size))
    return parts


def blossom(x, y, w, h):
    """A flower that is wider than it is high, with its upper left corner here."""
    petal = h * 0.13
    radius, straight = h / 2 - petal, w - h
    length = 2 * straight + math.tau * radius
    count = round(length / (petal * 1.7))
    left, middle = x + h / 2, y + h / 2
    edge = []
    for i in range(count):
        at = i * length / count
        if at < straight:
            edge.append((left + at, middle - radius))
        elif (at := at - straight) < math.pi * radius:
            edge.append(around(left + straight, middle, radius, at / radius))
        elif (at := at - math.pi * radius) < straight:
            edge.append((left + straight - at, middle + radius))
        else:
            edge.append(around(left, middle, radius, math.pi + (at - straight) / radius))
    return [stroke([(left, middle), (left + straight, middle)], 2 * radius + petal * 0.6), *discs(edge, petal)]


def cloud(x, y, k):
    """About 20k wide, with its middle here."""
    x -= 7.5 * k
    return [
        disc(x, y, 5 * k), disc(x + 7 * k, y - 4 * k, 7.5 * k), disc(x + 15 * k, y - k, 6 * k),
        stroke([(x, y + k), (x + 15 * k, y + k)], 8 * k),
    ]


def hills(back, front, y):
    """Reach beyond the page, for screens that are wider."""
    return [
        shapes(back, disc(-30, y + 48, 49), disc(40, y + 49, 49), disc(82, y + 44, 49), disc(140, y + 49, 49)),
        shapes(front, disc(-40, y + 52, 49), disc(12, y + 49, 49), disc(60, y + 53, 49), disc(104, y + 52, 49),
               disc(150, y + 52, 49)),
    ]


def ribbons(x, y, k):
    """Folded ribbons, one inside the other."""
    folds = (
        (0, 0, 44, "#a9cdff"), (3, 3, 38, "#7fb4ff"), (-2, 6, 31, "#539bfb"), (4, 8, 25, "#2f7df0"),
        (-1, 10, 18, "#1a62d8"), (4, 12, 11, "#0f4db8"),
    )
    return [shapes(color, disc(x + dx * k, y + dy * k, r * k)) for dx, dy, r, color in folds]


# Weather

def kind(code, day=True):
    """The picture for a WMO weather code."""
    if code <= 1:
        return "sun" if day else "moon"
    if code == 2:
        return "partly" if day else "cloud"
    if code in (45, 48):
        return "fog"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "rain" if 51 <= code <= 82 else "cloud"


def name(code):
    if code == 2:
        return "구름 조금"
    names = {"sun": "맑음", "cloud": "흐림", "fog": "안개", "snow": "눈", "storm": "뇌우", "rain": "비"}
    return names[kind(code)]


def picture(what, x, y, k, white="#fff", sun="#ffd45c", drops="#8fd0ff"):
    """About 20k wide and high, with its middle here."""
    if what == "sun":
        rays = [stroke([around(x, y, r * k, i * math.tau / 8) for r in (7.6, 9.6)], 1.7 * k) for i in range(8)]
        return shapes(sun, disc(x, y, 5.2 * k), *rays)
    if what == "moon":
        return shapes(sun, *crescent(x, y, 7.5 * k))
    if what == "partly":
        return shapes(sun, disc(x + 5 * k, y - 4.5 * k, 5 * k)) + shapes(white, *cloud(x - 1.5 * k, y + 4 * k, 0.85 * k))
    if what == "cloud":
        return shapes(white, *cloud(x, y + 3 * k, k))
    below = {
        "snow": [disc(x + dx * k, y + dy * k, 1.05 * k) for dx, dy in ((-6, 8), (0, 10.3), (6, 8))],
        "rain": [stroke([(x + dx * k, y + 7.4 * k), (x + (dx - 1.2) * k, y + 10.6 * k)], 1.6 * k)
                 for dx in (-5, 0.6, 6.2)],
        "fog": [stroke([(x - 7 * k, y + 8 * k), (x + 7 * k, y + 8 * k)], 1.5 * k),
                stroke([(x - 4 * k, y + 11 * k), (x + 4 * k, y + 11 * k)], 1.5 * k)],
        "storm": [stroke([(x + dx * k, y + dy * k) for dx, dy in ((1.5, 6.8), (-1.5, 9.3), (1.8, 9.3), (-1, 12))],
                         1.3 * k)],
    }[what]
    return shapes(white, *cloud(x, y + 0.5 * k, k)) + shapes(sun if what == "storm" else drops, *below)


def credit(color, x=None, tall=False):
    """In the lower right corner, or starting at x."""
    if tall:
        return right(CREDIT, 4, 95, TALL - 5.5, color, 500)
    return right(CREDIT, 2.6, 96, 63.1, color, 500) if x is None else words(CREDIT, 2.6, x, 63.1, color, 500)


# The view from a window

SKIES = {  # The sky from top to bottom, and the hills behind and in front.
    "night": ((0, "#0b1440"), (0.5, "#3a3f8f"), (0.75, "#a9698f"), (0.9, "#e79a7b"), "#2b2a63", "#171a45"),
    "dawn": ((0, "#3f5fa8"), (0.45, "#a4709f"), (0.8, "#ec9a7c"), "#7a4a78", "#432b58"),
    "day": ((0, "#1c5aa3"), (0.6, "#3f86c6"), (0.95, "#8cc0e6"), "#2f7a6b", "#17503f"),
    "dusk": ((0, "#3b1d52"), (0.45, "#8c3a68"), (0.85, "#e0785f"), "#6a2a5c", "#3a1a48"),
    "evening": ((0, "#2c1546"), (0.55, "#6f2b5e"), (0.95, "#a5465a"), "#5a2452", "#331640"),
    "grey": ((0, "#34527d"), (0.6, "#587ba4"), (0.95, "#8fabc8"), "#355a7e", "#1f3a60"),
    "dark": ((0, "#10182c"), (0.6, "#2a3a5c"), (0.95, "#4d5f82"), "#24324f", "#131d33"),
    "machine": ((0, "#0a4a5c"), (0.6, "#1f7f80"), (0.95, "#e9b872"), "#14606a", "#0a3f4d"),
    "hot": ((0, "#4a0f1c"), (0.55, "#a8262b"), (0.95, "#f08a4b"), "#7d1c26", "#460d18"),
}


def sky(name):
    """The background, and the two colors for hills()."""
    *stops, back, front = SKIES[name]
    return {"stops": [list(stop) for stop in stops]}, (back, front)


# Split flaps

BOARD, CREAM, YELLOW = "#111110", "#f7f1e1", "#ffc93c"
FLAP = {"stops": [[0, "#34342f"], [0.5, "#2b2b27"], [0.5, "#201f1c"], [1, "#262521"]]}


def flap(value, size, x, y, w, h, color=CREAM, clock=False, font="text"):
    """The gap between the halves crosses large signs only. Small ones and a minus would be hard to read."""
    middle = y + h / 2
    gap = panel(x, middle - 0.25, w, 0.5, "#0c0b0a")
    more = size * 0.3  # Wide fonts may reach over the edge. Otherwise the text would be cut off.
    sign = words(value, size, x - more, y + (h - size) / 2, color, 700, font, clock, -0.03, w=w + 2 * more,
                 align="center")
    pins = [panel(at, middle - 1.6, 0.9, 3.2, "#0c0b0a") for at in (x, x + w - 0.9)]
    parts = [sign, gap] if h > 25 and value not in "-–" else [gap, sign]
    return [panel(x, y, w, h, FLAP, 2.2 if h > 25 else 1.6), *parts, *pins]


# Dots

UNLIT, RED, DIM = "#2b2b2b", "#ff4538", "#b5b5b5"
SIGNS = GLYPHS | {
    "-": "000 000 000 111 000 000 000",
    "–": "00000 00000 00000 11111 00000 00000 00000",
    ".": "0 0 0 0 0 0 1",
    ",": "00 00 00 00 01 01 10",
}
_CLOUD = "0001110000 0011111100 0111111110 1111111111 0111111110 "
_PICTURES = {
    "sun": "0000110000 0100000010 0001111000 0011111100 1011111101 0011111100 0001111000 0100000010 0000110000",
    "moon": "0000000000 0001111000 0011110000 0111100000 0111100000 0111110001 0011111110 0001111100 0000000000",
    "partly": "0000022200 0000222220 0000222222 0011122222 0111112220 1111111100 1111111110 0111111100 0000000000",
    "cloud": "0000000000 0000000000 " + _CLOUD + "0000000000 0000000000",
    "fog": _CLOUD + "0000000000 0222222220 0000000000 0022222200",
    "rain": _CLOUD + "0000000000 0020020020 0200200200 0000000000",
    "snow": _CLOUD + "0000000000 0200200200 0000000000 0020020020",
    "storm": _CLOUD + "0000220000 0002200000 0000220000 0002200000",
}


def dot_number(value, width, x, y, color="#fff", clock=False):
    node = {
        "type": "dots", "time" if clock else "value": value, "w": width, "glyphs": SIGNS, "color": color, "off": UNLIT,
    }
    return put(node, x, y)


def dot_width(value):
    """How many columns of dots a number has."""
    return sum(len(SIGNS[char].split()[0]) + 1 for char in value) - 1


def dot_picture(what, x, y, pitch):
    """10 dots wide and 9 high."""
    lit = {"1": [], "2": []}
    for j, line in enumerate(_PICTURES[what].split()):
        for i, dot in enumerate(line):
            if dot != "0":
                lit[dot].append((x + (i + 0.5) * pitch, y + (j + 0.5) * pitch))
    first = RED if what == "sun" else "#fff"
    second = DIM if what in ("rain", "snow", "fog") else RED
    return [
        shapes(color, *discs(points, pitch * 0.42)) for color, points in ((first, lit["1"]), (second, lit["2"])) if points
    ]


# Calendar

def month(today, first, left, step, top, bottom, size, ink, quiet, sunday, saturday, on, weight=600, mark=None,
          cell=None):
    """The days of this month, with "first" as the weekday in the first column.

    mark(x, y) draws the background of today. cell(x, y, height, number) instead returns the background of every day
    and the color of its number, or None for the usual one.
    """
    order = [(first + i) % 7 for i in range(7)]
    special = {5: saturday, 6: sunday}
    weeks = calendar.Calendar(first).monthdayscalendar(today.year, today.month)
    height = (bottom - top) / (len(weeks) + 1)
    parts = [
        center(WEEKDAYS[day], size * 0.85, left + i * step, top, sunday if day == 6 else quiet, weight, "grid")
        for i, day in enumerate(order)
    ]
    for j, week in enumerate(weeks, 1):
        for i, (number, day) in enumerate(zip(week, order)):
            if not number:
                continue
            x, y, now = left + i * step, top + j * height, number == today.day
            color = on if now else special.get(day, ink)
            if cell:
                background, own = cell(x, y + size / 2, height, number)
                parts.append(background)
                color = own or color
            elif now:
                parts.append(mark(x, y + size / 2))
            parts.append(center(str(number), size, x, y, color, 800 if now else weight, "grid"))
    return parts
