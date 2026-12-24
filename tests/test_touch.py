import subprocess

import pytest

from nookboard.native.calibrate import BTN_TOUCH, Press
from nookboard.native.touch import Touch

WIDTH = 480


def tap(touch, x, y, now):
    touch.press(x, y, WIDTH, now)
    return touch.release(x, y, now + 0.05)


def test_a_swipe_turns_one_page():
    touch = Touch()
    assert touch.press(300, 100, WIDTH, 1) == 0
    assert [touch.move(x, 100) for x in (280, 259, 200, 50)] == [0, 1, 0, 0]
    touch.release(50, 100, 1.5)
    touch.press(100, 100, WIDTH, 3)
    assert touch.move(145, 110) == -1


def test_a_vertical_move_turns_nothing():
    touch = Touch()
    touch.press(100, 100, WIDTH, 1)
    assert touch.move(150, 200) == 0


def pull(touch, start, end, now=1):
    touch.press(*start, WIDTH, now)
    touch.move(*end)
    return touch.release(*end, now + 0.3)


@pytest.mark.parametrize(("start", "end", "expected"), [
    ((200, 50), (210, 150), "pull"), ((20, 20), (20, 150), "pull"),
    ((200, 50), (200, 130), None), ((200, 200), (200, 50), None), ((200, 50), (260, 150), None),
])
def test_only_a_long_straight_pull_refreshes(start, end, expected):
    assert pull(Touch(), start, end) == expected


def test_a_pull_counts_once_when_the_screen_loses_the_finger():
    touch = Touch()
    assert pull(touch, (200, 50), (200, 150)) == "pull"
    assert pull(touch, (200, 155), (200, 260), 1.4) is None
    assert pull(touch, (200, 50), (200, 150), 5) == "pull"


def test_a_swipe_goes_on_when_the_screen_loses_the_finger():
    touch = Touch()
    touch.press(300, 100, WIDTH, 1)
    touch.move(275, 100)
    touch.release(275, 100, 1.1)
    assert touch.press(255, 100, WIDTH, 1.2) == 1
    touch.release(255, 100, 1.3)
    assert touch.press(200, 100, WIDTH, 1.4) == 0  # Still the same swipe.


def test_two_taps_in_a_corner():
    touch = Touch()
    assert tap(touch, 20, 20, 1) is None and tap(touch, 25, 22, 1.4) == "left"
    assert tap(touch, 20, 20, 1.8) is None  # A third tap starts over.
    assert tap(touch, 470, 20, 3) is None and tap(touch, 470, 20, 3.3) == "right"


@pytest.mark.parametrize("second", [(20, 20, 2), (470, 20, 1.3), (20, 100, 1.3)])
def test_other_taps_open_nothing(second):
    touch = Touch()
    tap(touch, 20, 20, 1)
    assert tap(touch, *second) is None


def test_a_swipe_from_a_corner_is_not_a_tap():
    touch = Touch()
    tap(touch, 20, 20, 1)
    touch.press(20, 20, WIDTH, 1.3)
    assert touch.release(60, 20, 1.4) is None
    assert tap(touch, 20, 20, 1.6) is None


HAS_GTK = not subprocess.run(["/usr/bin/python3", "-c", "import gi; gi.require_version('Gtk', '4.0')"], capture_output=True).returncode


@pytest.mark.skipif(not HAS_GTK, reason="needs gir1.2-gtk-4.0")
def test_keyboard_has_every_character_of_a_password():
    code = """
import gi
gi.require_version("Gtk", "4.0")
from nookboard.native.keyboard import COLUMNS, LAYOUTS
print("".join(c for lines in LAYOUTS.values() for line in lines for c in line))
assert all(len(line) * 2 <= COLUMNS for lines in LAYOUTS.values() for line in lines)
assert all(len(lines[-1]) * 2 + 6 <= COLUMNS for lines in LAYOUTS.values())
"""
    done = subprocess.run(["/usr/bin/python3", "-B", "-c", code], capture_output=True, text=True)
    if "Namespace Gtk not available" in done.stderr:
        pytest.skip("needs gir1.2-gtk-4.0")
    assert done.returncode == 0, done.stderr
    # The space has a key of its own.
    assert sorted(done.stdout.strip()) == [chr(c) for c in range(ord("!"), ord("~") + 1)]


def test_bounce_and_drag_are_not_extra_taps():
    press = Press([(50, 0, 100), (50, 0, 100)])

    def touch(t, *xs):
        press.feed(1, BTN_TOUCH, 1, t)
        for x in xs:
            press.feed(3, 0, x, t)
            press.feed(0, 0, 0, t)
        press.feed(1, BTN_TOUCH, 0, t)
        return press.feed(0, 0, 0, t)

    assert touch(1, 11, 13, 12) == (.12, .5)
    assert touch(1.1, 12) is None
    assert touch(2, 12, 78) is None
    assert touch(3, 87) == (.87, .5)
