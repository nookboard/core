#!/usr/bin/env python3
"""Give the same views to the Python and the Rust server, and compare what they make of them.

Usage: compare_views.py <core with the Python server> <nookboard program> <plugins folder> [number of views]

The views are those of the official plugins, and copies with random mistakes. The seed is fixed, so a run can be repeated.
"""

import json
import random
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, sys.argv[1])

VALUES = [
    None, True, False, 0, 1, -1, 0.5, 1.0, 2, 7, 24, 24.5, 31, 32, 100, 100.0, 100.5, 200, 201, 400, 400.0, 900, 901, 1e9, 1e-9,
    float("nan"), float("inf"), "", "a", "1", "yes", "OFF", "fg", "bg", "red", "#fff", "#FFFFFF", "#12345", "#12345678", "#fff\n",
    "HH:mm", "HH", "now", "A h:mm", "dddd", "YYYY년 M월 D일", "HH x", "Asia/Seoul", "Mars/Base", "../etc/passwd", "Asia", "UTC",
    "center", "stretch", "between", "left", "baseline", "body", "mono", "text", "dots", "icon", "bar", "row", "column", "stack",
    "가" * 500, "가" * 501, "a" * 60, "ss" * 31, "\ud800", "0 0 1 0 1 0 0", "11 1 1 1 1 1 1", "012 000 000 000 000 000 000",
    "M1 1", "M12 2.5v2M7 19h10a4 4 0 0 0 .6-7.95Z", "M1.5.5-3+4", "M1 1a3 4 0 0 1 2 2", "M1 1a0 0 0 0 1 2 2", "m1", "L1 1", "M1 1C1 1",
    "M1 1h101", "M1 1h-100", "M1 1z1", "M1 1 2", "M1..5 1", "M1 1a2 2 0 2 0 1 1", "\x1cM1 1", "M1,1,", "M1 1hh1",
    [], [0, 1], [None, 0.5], [0, 1, 2], [1, 2], [4, 2], [[0, "#fff"], [1, "fg"]], [[0, "#fff"]], {}, {"d": "M1 1"},
    {"stops": [[0, "#b4d6fa"], [1, "#d9d2f3"]], "angle": 135}, {"stops": [[0, "#fff"], [2, "#000"]]}, {"stops": [], "x": 1},
    {"type": "text", "value": "a", "size": 5}, {"type": "text", "time": "HH", "zone": "Europe/Paris", "size": 5},
    [{"type": "text", "value": "a", "size": 5}] * 3,
]
KEYS = [
    "type", "w", "h", "grow", "cross", "at", "value", "time", "zone", "size", "color", "font", "weight", "line", "spacing", "align",
    "wrap", "glyphs", "accent", "accent_at", "off", "paths", "stroke", "d", "width", "track", "radius", "segment", "stops", "angle",
    "children", "gap", "pad", "justify", "bg", "shadow", "onclick", "1", "가",
]


def places(value, found):
    """Every object and list inside a view."""
    if isinstance(value, dict | list):
        found.append(value)
        for child in value.values() if isinstance(value, dict) else value:
            places(child, found)
    return found


def spoil(view, chance):
    """Change a few random things."""
    for _ in range(chance.choice([1, 1, 1, 2, 3])):
        spot, value = chance.choice(places(view, [])), json.loads(json.dumps(chance.choice(VALUES)))
        if isinstance(spot, list):
            action = chance.randrange(3)
            if action == 0 or not spot:
                spot.insert(chance.randrange(len(spot) + 1), value)
            elif action == 1:
                spot[chance.randrange(len(spot))] = value
            else:
                del spot[chance.randrange(len(spot))]
        elif spot and chance.random() < 0.7:
            key = chance.choice(list(spot))
            if chance.random() < 0.2:
                del spot[key]
            else:
                spot[key] = value
        else:
            spot[chance.choice(KEYS)] = value
    return view


def parts(view, found):
    """A view and the smaller ones inside it, which are quicker to check and as good to spoil."""
    found.append(view)
    for child in view.get("children", []):
        parts(child, found)
    return found


def expected(lines):
    from nookboard.views import check_view

    answers = []
    for line in lines:
        view = json.loads(line)
        try:
            json.dumps(view, ensure_ascii=False, allow_nan=False).encode()  # As backends.py does it.
            answers.append(json.loads(json.dumps(check_view(view))))  # What reaches the display.
        except ValueError:
            answers.append(None)
    return answers


def main():
    program, plugins, wanted = sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 100_000
    whole = [
        view for file in sorted(plugins.glob("*/samples.json"))
        for themes in json.loads(file.read_text())["views"].values() for view in themes.values()
    ]
    pieces = {json.dumps(part): None for view in whole for part in parts(view, []) if len(json.dumps(part)) < 4000}
    chance = random.Random(1)
    lines = [json.dumps(view) for view in whole] + list(pieces)
    while len(lines) < wanted:
        source = json.dumps(chance.choice(whole)) if chance.random() < 0.02 else chance.choice(list(pieces)[:5000])
        lines.append(json.dumps(spoil(json.loads(source), chance)))

    done = subprocess.run([program, "check-view"], input="\n".join(lines).encode(), capture_output=True, check=True)
    found = [json.loads(line).get("view") for line in done.stdout.splitlines()]
    chunks = [lines[i : i + 500] for i in range(0, len(lines), 500)]
    with ProcessPoolExecutor() as pool:
        right = [answer for chunk in pool.map(expected, chunks) for answer in chunk]
    assert len(found) == len(right) == len(lines)
    wrong = [i for i in range(len(lines)) if found[i] != right[i]]
    good = sum(answer is not None for answer in right)
    print(f"{len(lines)} views, {good} valid, {len(lines) - good} refused, {len(wrong)} differences")
    for i in sorted(wrong, key=lambda i: len(lines[i]))[:8]:
        print("\nview    ", lines[i][-500:], "\npython  ", str(right[i])[-300:], "\nrust    ", done.stdout.splitlines()[i].decode()[-300:])
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
