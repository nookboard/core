import pytest

from nookboard import access

PRIVATE = ["/api/display/state", "/api/admin/state", "/api/admin/screen.png", "/anything"]


@pytest.mark.parametrize("path", PRIVATE)
def test_unpaired_device_only_reaches_the_pairing_page(board, path):
    stranger = board.remote()
    assert stranger.get("/admin").status_code == 200
    assert stranger.get(path).status_code == 401


def test_unpaired_device_cannot_request_a_code(board):
    assert board.remote().post("/api/display/pairing").status_code == 401


def test_display_cannot_use_admin_api(board):
    assert board.display.get("/api/admin/state").status_code == 401


def test_internet_addresses_are_refused(board):
    assert board.remote("8.8.8.8").get("/admin").status_code == 403


def test_foreign_host_names_are_refused(board):
    assert board.remote(url="http://evil.example").get("/admin").status_code == 403
    assert board.remote(url="http://pi.local:8080").get("/admin").status_code == 200


def test_cross_origin_writes_are_refused(board):
    phone = board.phone()
    refused = phone.post("/api/admin/restart", headers={"Origin": "http://192.168.0.7"})
    assert refused.status_code == 403
    assert phone.post("/api/admin/restart", headers={"Origin": "http://192.168.0.2:8080"}).status_code == 204


def test_code_works_once(board):
    code = board.code()
    assert board.remote().post("/api/pair", json={"code": code, "name": "a"}).status_code == 204
    assert board.remote().post("/api/pair", json={"code": code, "name": "b"}).status_code == 403


def test_code_closes_after_too_many_guesses(board):
    code = board.code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(access.MAX_ATTEMPTS):
        assert board.remote().post("/api/pair", json={"code": wrong, "name": "x"}).status_code == 403
    assert board.remote().post("/api/pair", json={"code": code, "name": "x"}).status_code == 403


def test_code_expires(board, monkeypatch):
    code = board.code()
    now = access.time.monotonic()
    monkeypatch.setattr(access.time, "monotonic", lambda: now + access.CODE_LIFETIME + 1)
    assert board.remote().post("/api/pair", json={"code": code, "name": "x"}).status_code == 403


def test_pairing_survives_restart_without_storing_the_token(board):
    token = board.phone().cookies["nookboard_device"]
    saved = board.path / "devices.json"
    assert token not in saved.read_text()
    assert saved.stat().st_mode & 0o777 == 0o600
    board.start()
    again = board.remote()
    again.cookies.set("nookboard_device", token)
    assert again.get("/api/admin/state").status_code == 200


def test_removed_device_loses_access(board):
    first, second = board.phone("first"), board.phone("second")
    devices = first.get("/api/admin/state").json()["devices"]
    target = next(d for d in devices if d["name"] == "second")
    assert first.delete(f"/api/admin/devices/{target['id']}").status_code == 204
    assert second.get("/api/admin/state").status_code == 401
    assert first.get("/api/admin/state").status_code == 200


def test_only_the_display_itself_is_trusted_on_this_machine(board):
    token = board.config.with_name("screen.token")
    assert token.stat().st_mode & 0o777 == 0o600
    for program in (board.local(), board.local("wrong")):
        assert program.get("/api/display/state").status_code == 401
        assert program.post("/api/display/pairing").status_code == 401
        assert program.post("/api/device/reboot").status_code == 403
    assert board.device.calls == []
    # Knowing the token does not help from another machine.
    stranger = board.remote()
    stranger.headers["X-Nookboard-Screen"] = token.read_text()
    assert stranger.post("/api/device/reboot").status_code == 403
    assert stranger.get("/api/display/state").status_code == 401


def test_display_stays_trusted_after_a_restart(board):
    token = board.display.headers["X-Nookboard-Screen"]
    board.start()
    assert board.local(token).get("/api/display/state").status_code == 200
