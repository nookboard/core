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

    async def fake(*args):
        if args == ("--json",):
            return json.dumps([{"name": "off", "enabled": False}, OUTPUT]).encode()
        made.append(args)

    monkeypatch.setattr(screen, "wlr_randr", fake)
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
