"""The small notations inside a view: colors, time formats and icon paths.

Standard library only, because the renderer runs on the system's Python and not in the core's environment.
"""

import re
from datetime import datetime

COLORS = {"bg": "#101418", "fg": "#f2f4f5", "muted": "#9aa5ad"}

_WEEKDAYS = "월화수목금토일"
_TOKENS = {
    "YYYY": lambda t: f"{t.year:04}",
    "dddd": lambda t: _WEEKDAYS[t.weekday()] + "요일",
    "ddd": lambda t: _WEEKDAYS[t.weekday()],
    "HH": lambda t: f"{t.hour:02}",
    "hh": lambda t: f"{(t.hour + 11) % 12 + 1:02}",
    "mm": lambda t: f"{t.minute:02}",
    "ss": lambda t: f"{t.second:02}",
    "MM": lambda t: f"{t.month:02}",
    "DD": lambda t: f"{t.day:02}",
    "H": lambda t: str(t.hour),
    "h": lambda t: str((t.hour + 11) % 12 + 1),
    "M": lambda t: str(t.month),
    "D": lambda t: str(t.day),
    "A": lambda t: "오전" if t.hour < 12 else "오후",
}
_TOKEN = re.compile("|".join(sorted(_TOKENS, key=len, reverse=True)))
_WORDS = ("dddd", "ddd", "A")

_ARGUMENTS = {"m": 2, "l": 2, "h": 1, "v": 1, "a": 7, "z": 0}
_NUMBER = r"[+-]?(?:\d*\.\d+|\d+)"
# Only single characters: a repeated number pattern would take forever on a long row of digits.
_PATH = re.compile(r"\s*[Mm][MmLlHhVvAaZz0-9\s,.+-]*")
_MAX_NUMBER = 100


def rgba(color: str) -> tuple[float, float, float, float]:
    """The parts of "#rgb", "#rrggbb", "#rrggbbaa" or a name from COLORS, each from 0 to 1."""
    digits = COLORS.get(color, color)[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    red, green, blue, alpha = bytes.fromhex(digits.ljust(8, "f"))
    return red / 255, green / 255, blue / 255, alpha / 255


def time_text(form: str, now: datetime) -> str:
    return _TOKEN.sub(lambda match: _TOKENS[match[0]](now), form)


def check_time(form: str) -> str:
    """Latin letters are kept for tokens, so that new ones never change the meaning of an old format."""
    if not _TOKEN.search(form):
        raise ValueError("a time format needs at least one token, such as HH")
    if unknown := re.search("[A-Za-z]+", _TOKEN.sub("", form)):
        raise ValueError(f"unknown time token {unknown[0]!r}")
    return form


def time_characters(form: str) -> set[str]:
    """Every character a format can produce."""
    words = "".join(_WEEKDAYS + "요일오전오후" for token in _TOKEN.findall(form) if token in _WORDS)
    return set("0123456789" + words + _TOKEN.sub("", form))


def path_steps(d: str) -> list[tuple[str, list[float]]]:
    """Split an icon path into single commands. Curves are limited to circular arcs, which line icons need."""
    if not _PATH.fullmatch(d):
        raise ValueError("a path starts with M and uses only M, L, H, V, A and Z")
    steps = []
    for command, rest in re.findall(r"([A-Za-z])([^A-Za-z]*)", d):
        numbers, count = [float(n) for n in re.findall(_NUMBER, rest)], _ARGUMENTS[command.lower()]
        if len(numbers) % count if count else numbers:
            raise ValueError(f"wrong number of values after {command!r} in a path")
        if count and not numbers:
            raise ValueError(f"no values after {command!r} in a path")
        if any(abs(n) > _MAX_NUMBER for n in numbers):
            raise ValueError("a path is drawn on a 24 by 24 grid")
        for i in range(0, len(numbers), count) if count else [0]:
            values = numbers[i : i + count]
            if command in "Aa" and (values[0] != values[1] or values[0] <= 0 or not {*values[3:5]} <= {0, 1}):
                raise ValueError("an arc needs two equal radii and flags of 0 or 1")
            # More pairs after a move are lines.
            steps.append(({"M": "L", "m": "l"}.get(command, command) if i else command, values))
    return steps
