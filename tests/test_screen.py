import asyncio
import json

import pytest

from nookboard import screen
from nookboard.screen import Screen, ScreenControl, ScreenError

OUTPUT = {
    "name": "HDMI-A-1", "enabled": True, "transform": "normal", "scale": 1.0,
    "modes": [
        {"width": 1920, "height": 1080, "refresh": 60.0, "current": True},
        {"width": 1920, "height": 1080, "refresh": 50.0, "current": False},
        {"width": 1280, "height": 720, "refresh": 60.0, "current": False},
    ],
}


@pytest.fixture
def calls(monkeypatch):
    made = []

    async def fake(command, *args):
        if command == "grim":
            made.append(args)
            return b"png"
        if args == ("--json",):
            return json.dumps([{"name": "off", "enabled": False}, OUTPUT]).encode()
        made.append(args)

    monkeypatch.setattr(screen, "run", fake)
    return made


def test_reads_the_enabled_output(calls):
    info = asyncio.run(ScreenControl().read())
    assert (info.name, info.modes) == ("HDMI-A-1", ["1920x1080", "1280x720"])
    assert info.current == Screen(mode="1920x1080")


def test_sets_the_mode_only_when_it_changes(calls):
    asyncio.run(ScreenControl().apply(Screen(mode="1920x1080")))
    assert calls == []
    asyncio.run(ScreenControl().apply(Screen(mode="1920x1080", rotation=90)))
    assert "--mode" not in calls[-1]
    asyncio.run(ScreenControl().apply(Screen(mode="1280x720", scale=1.5)))
    assert calls[-1] == ("--output", "HDMI-A-1", "--scale", "1.5", "--transform", "normal", "--mode", "1280x720")


def test_refuses_a_mode_the_screen_does_not_have(calls):
    with pytest.raises(ScreenError):
        asyncio.run(ScreenControl().apply(Screen(mode="800x600")))
    assert calls == []


def test_viewers_at_the_same_moment_share_one_capture(calls, monkeypatch):
    async def watch():
        control = ScreenControl()
        assert await asyncio.gather(control.capture(), control.capture()) == [b"png", b"png"]
        assert len(calls) == 1
        assert calls[0][-3:] == ("-o", "HDMI-A-1", "-")
        monkeypatch.setattr(screen, "CAPTURE_LIFETIME", -1)
        await control.capture()
        assert len(calls) == 2

    asyncio.run(watch())


def test_spi_panel_takes_priority_over_hdmi_in_either_order():
    spi = OUTPUT | {"name": "SPI-1", "modes": [{"width": 480, "height": 320, "current": True}]}
    for outputs in ([OUTPUT, spi], [spi, OUTPUT]):
        info = screen.parse(outputs)
        assert info.name == "SPI-1" and info.current.mode == "480x320"
    assert screen.parse([spi | {"enabled": False}, OUTPUT]).name == "HDMI-A-1"
    assert screen.parse([OUTPUT, OUTPUT | {"name": "HDMI-A-2"}]).name == "HDMI-A-1"
