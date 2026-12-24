"""What the display shares with the server: times, colours and icon paths. crates/nookboard-view checks the same in Rust."""

import time
from datetime import datetime

import pytest

from nookboard.notation import path_steps, rgba, time_text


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
