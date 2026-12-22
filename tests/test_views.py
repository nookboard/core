import json
import time
from datetime import datetime

import pytest

from nookboard.notation import path_steps, rgba, time_text
from nookboard.views import MAX_DEPTH, MAX_NODES, check_view

DIGITS = {c: "1 0 1 0 1 0 1" for c in "0123456789"}


def text(**more):
    return {"type": "text", "value": "a", "size": 5} | more


def column(*children, **more):
    return {"type": "column", "children": list(children)} | more


def test_defaults_are_filled_in():
    view = check_view(column(text()))
    assert view["align"] == "stretch"
    assert view["children"][0]["color"] == "fg"
    json.dumps(view, allow_nan=False)


@pytest.mark.parametrize("view", [
    text(time="HH:mm", value=None),
    {"type": "text", "time": "HH:mm", "zone": "Asia/Seoul", "size": 5},
    {"type": "dots", "time": "HH:mm", "glyphs": DIGITS | {":": "0 0 1 0 1 0 0"}, "accent_at": [2]},
    {"type": "dots", "value": "42", "glyphs": DIGITS},
    {"type": "icon", "size": 9, "paths": [{"d": "M12 2.5v2M7 19h10a4 4 0 0 0 .6-7.95Z", "accent": True}]},
    {"type": "bar", "value": 0.4, "h": 2.6, "segment": 2},
    column(bg={"stops": [[0, "#b4d6fa"], [1, "#d9d2f3"]], "angle": 135}, shadow=True, pad=[4, 2]),
    {"type": "stack", "children": [text(at=[0.5, None])]},
])
def test_valid(view):
    # What was checked once stays valid.
    assert check_view(check_view(view)) == check_view(view)


@pytest.mark.parametrize("view, problem", [
    (None, "view"),
    ([], "view"),
    ({"type": "script"}, "view"),
    (column(text(), text(size=0)), "children.1.size"),
    (text(size=float("nan")), "size"),
    (text(size=True), "size"),
    (text(size=1e9), "size"),
    (text(onclick="x"), "onclick"),
    (text(color="red"), "color"),
    (text(color="#12345"), "color"),
    (text(font="Comic Sans"), "unknown font"),
    (text(time="HH"), "either value or time"),
    (text(zone="Asia/Seoul"), "zone needs time"),
    (text(value="a" * 501), "value"),
    ({"type": "text", "size": 5, "time": "HH", "zone": "../../etc/passwd"}, "unknown time zone"),
    ({"type": "text", "size": 5, "time": "HH", "zone": "Mars/Base"}, "unknown time zone"),
    ({"type": "text", "size": 5, "time": "HH x"}, "unknown time token 'x'"),
    ({"type": "text", "size": 5, "time": "now"}, "at least one token"),
    ({"type": "dots", "value": "", "glyphs": DIGITS}, "1 to 32"),
    ({"type": "dots", "value": "1x", "glyphs": DIGITS}, "no glyph for 'x'"),
    ({"type": "dots", "time": "HH:mm", "glyphs": DIGITS}, "no glyph for ':'"),
    ({"type": "dots", "time": "dddd", "glyphs": DIGITS}, "no glyph"),
    ({"type": "dots", "value": "1", "glyphs": {"1": "11 1 1 1 1 1 1"}}, "equally long rows"),
    ({"type": "icon", "size": 5, "paths": [{"d": "M1"}]}, "wrong number"),
    ({"type": "icon", "size": 5, "paths": [{"d": "L1 1"}]}, "starts with M"),
    ({"type": "icon", "size": 5, "paths": [{"d": "M1 1C1 1 1 1 1 1"}]}, "uses only"),
    ({"type": "icon", "size": 5, "paths": [{"d": "M1 1a3 4 0 0 1 2 2"}]}, "equal radii"),
    ({"type": "icon", "size": 5, "paths": [{"d": "M1 1h999999"}]}, "24 by 24"),
    ({"type": "dots", "value": "1", "glyphs": {"1": "1 1 1"}}, "glyphs.1"),
    ({"type": "bar", "value": 1.2, "h": 2}, "value"),
    ({"type": "bar", "value": 0.5, "h": 2, "segment": 1e-9}, "segment"),
])
def test_invalid(view, problem):
    with pytest.raises(ValueError, match="(?s).*") as error:
        check_view(view)
    assert problem in str(error.value)


def test_size_limits():
    check_view(column(*[text()] * (MAX_NODES - 1)))
    with pytest.raises(ValueError, match="elements"):
        check_view(column(*[text()] * MAX_NODES))

    def nested(depth):
        view = text()
        for _ in range(depth - 1):
            view = column(view)
        return view
    check_view(nested(MAX_DEPTH))
    for depth in (MAX_DEPTH + 1, 5000):
        with pytest.raises(ValueError, match="levels deep"):
            check_view(nested(depth))


@pytest.mark.parametrize("form, expected", [
    ("HH:mm:ss", "00:05:09"),
    ("A h:mm", "오전 12:05"),
    ("A hh", "오전 12"),
    ("YYYY년 M월 D일 dddd", "2026년 3월 1일 일요일"),
    ("MM/DD (ddd) H", "03/01 (일) 0"),
])
def test_time_text(form, expected):
    assert time_text(form, datetime(2026, 3, 1, 0, 5, 9)) == expected


def test_afternoon():
    assert time_text("A h", datetime(2026, 3, 1, 12)) == "오후 12"
    assert time_text("A h", datetime(2026, 3, 1, 23)) == "오후 11"


def test_colors():
    assert rgba("#fff") == rgba("#ffffff") == (1, 1, 1, 1)
    assert rgba("#00000080")[3] == pytest.approx(0.5, abs=0.01)
    assert rgba("bg") == rgba("#101418")


def test_path_steps():
    assert path_steps("M1 2 3 4h-.5.5z") == [("M", [1, 2]), ("L", [3, 4]), ("h", [-0.5]), ("h", [0.5]), ("z", [])]
    assert path_steps("M12 12a4 4 0 0 0 .6-7.95") == [("M", [12, 12]), ("a", [4, 4, 0, 0, 0, 0.6, -7.95])]


def test_hostile_path_is_refused_quickly():
    began = time.monotonic()
    with pytest.raises(ValueError):
        path_steps("M" + "1" * 498 + "!")
    assert time.monotonic() - began < 0.5
