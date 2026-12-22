from datetime import datetime

import pytest

from nookboard.night import PEEK, Night, Sleep, light


def at(clock, day=1):
    return datetime.fromisoformat(f"2026-01-{day:02} {clock}")


@pytest.mark.parametrize("start, end, inside, outside", [
    ("23:00", "07:00", ["23:00", "00:00", "06:59"], ["22:59", "07:00", "12:00"]),
    ("01:00", "06:00", ["01:00", "05:59"], ["00:59", "06:00", "23:00"]),
    ("07:00", "07:00", [], ["07:00", "00:00"]),
])
def test_night_covers_its_hours(start, end, inside, outside):
    night = Night(start=start, end=end)
    assert all(night.covers(at(clock)) for clock in inside)
    assert not any(night.covers(at(clock)) for clock in outside)
    assert not any(Night(enabled=False, start=start, end=end).covers(at(clock)) for clock in inside)


def test_a_touch_at_night_lights_the_screen_for_a_moment():
    sleep = Sleep()
    sleep.night = Night()
    assert sleep.dark(at("23:30"), 100)
    sleep.touch(at("23:30"), 100)
    assert not sleep.dark(at("23:30"), 100 + PEEK - 1)
    assert sleep.dark(at("23:30"), 100 + PEEK)
    assert not sleep.dark(at("07:00", 2), 1000)


def test_switched_off_by_hand_it_stays_dark_until_morning():
    sleep = Sleep()
    sleep.night = Night()
    sleep.touch(at("22:00"), 100)
    sleep.switch_off(at("22:00"))
    assert sleep.dark(at("22:00"), 100)
    assert sleep.dark(at("06:59", 2), 200)
    assert not sleep.dark(at("07:00", 2), 300)


def test_a_touch_outside_the_night_switches_it_on_again():
    sleep = Sleep()
    sleep.night = Night()
    sleep.switch_off(at("12:00"))
    sleep.touch(at("12:01"), 100)
    assert not sleep.dark(at("12:30"), 1000)
    assert sleep.dark(at("23:00"), 2000)


def test_backlight(tmp_path):
    light(False, tmp_path)  # A screen without one.
    power = tmp_path / "panel" / "bl_power"
    power.parent.mkdir()
    power.write_text("0")
    light(False, tmp_path)
    assert power.read_text() == "4"
    light(True, tmp_path)
    assert power.read_text() == "0"
