import asyncio
import json
import math
import subprocess

import pytest

from nookboard import calibration as cal
from nookboard.native.calibrate import BTN_TOUCH, Press


def test_rotation_offsets_and_axis_swap():
    for points in (cal.TARGETS, [(1 - x * .91, .96 - y * .9) for x, y in cal.TARGETS],
                   [(.04 + y * .92, .96 - x * .91) for x, y in cal.TARGETS]):
        a, b, c, d, e, f = cal.fit(points)
        for (u, v), target in zip(points, cal.TARGETS):
            assert math.dist((a*u + b*v + c, d*u + e*v + f), target) < .001


@pytest.mark.parametrize("samples", [[(.1, .1)] * 5, cal.TARGETS[:-1], [*cal.TARGETS[:4], (.9, .5)]])
def test_bad_samples_are_not_saved(samples):
    with pytest.raises(cal.CalibrationError):
        cal.fit(samples)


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


def test_keep_existing_config_replace_only_our_block():
    original = '<openbox_config>\r\n<!-- keep -->\r\n<touch deviceName="other"/>\r\n</openbox_config>'
    added = cal.edited(original, "SPI-1", cal.fit(cal.TARGETS))
    assert 'mapToOutput="SPI-1"' in added and cal.DEVICE in added
    changed = cal.edited(added, "SPI-2", cal.fit(cal.TARGETS))
    assert changed.count(cal.BEGIN) == 1 and "SPI-1" not in changed
    assert cal.edited(changed, "", None) == original
    for text in (original.replace("other", cal.DEVICE), "<invalid>", cal.BEGIN):
        with pytest.raises(cal.CalibrationError):
            cal.edited(text, "SPI-1", cal.fit(cal.TARGETS))


def test_failed_reload_restores_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "rc.xml"
    monkeypatch.setattr(cal, "settings", lambda: path)
    monkeypatch.setattr(cal, "compositor", lambda: "123")

    def failed(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "labwc")

    monkeypatch.setattr(subprocess, "run", failed)
    with pytest.raises(cal.CalibrationError):
        cal.apply("SPI-1", cal.fit(cal.TARGETS))
    assert not path.exists()


def test_admin_authentication(board):
    for action in ("start", "apply", "cancel", "reset"):
        assert board.remote().post("/api/admin/calibration/" + action).status_code == 401
    phone = board.phone()
    assert phone.post("/api/admin/calibration/apply").status_code == 409
    assert phone.post("/api/admin/calibration/run-command").status_code == 422
    assert phone.post("/api/admin/calibration/cancel").status_code == 200


def test_measurement_stays_private_until_confirmed(board, monkeypatch):
    calls = []
    monkeypatch.setattr(cal, "compositor", lambda: "1")
    monkeypatch.setattr(cal, "apply", lambda *args: calls.append(args))
    monkeypatch.setattr(cal, "settings", lambda: board.path / "rc.xml")

    async def child(*args, **kwargs):
        class Process:
            stdout = asyncio.StreamReader()
            returncode = 0

            async def wait(self):
                return 0

        for point in cal.TARGETS:
            Process.stdout.feed_data(json.dumps(point).encode() + b"\n")
        Process.stdout.feed_eof()
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", child)

    async def run():
        session = cal.Calibration(board.screen)
        await session.start()
        with pytest.raises(cal.CalibrationError):
            await session.start()
        await session.task
        assert session.status()["ready"] and not calls
        board.screen.current = board.screen.current.model_copy(update={"rotation": 180})
        with pytest.raises(cal.CalibrationError):
            await session.save()
        assert not calls
        await session.cancel()
        await session.start()
        await session.task
        await session.save()
        assert calls[0][0] == "SPI-1" and not session.status()["ready"]
        await session.save(reset=True)
        assert calls[-1] == ("", None)

    asyncio.run(run())


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_desktop_applies_panel_rotation_exactly_once(rotation):
    def rotate(x, y, angle):
        for _ in range(angle // 90):
            x, y = 1 - y, x
        return x, y

    # Physical panel has margins. Calibration markers are in the current desktop orientation.
    raw = [(x * .9 + .04, y * .92 + .05) for x, y in
           (rotate(u, v, -rotation % 360) for u, v in cal.TARGETS)]
    a, b, c, d, e, f = cal.panel_matrix(cal.fit(raw), rotation)
    for x, y in (*cal.TARGETS, (.03, .97)):
        u, v = x * .9 + .04, y * .92 + .05
        panel = a*u + b*v + c, d*u + e*v + f
        for next_angle in (0, 90, 180, 270):
            assert rotate(*panel, next_angle) == pytest.approx(rotate(x, y, next_angle))
