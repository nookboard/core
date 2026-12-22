import pytest

from nookboard import access

PRIVATE = ["/display", "/api/display/state", "/api/admin/state", "/api/admin/screen.png", "/plugins/demo/main.js", "/anything"]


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
    refused = phone.post("/api/admin/reload", headers={"Origin": "http://192.168.0.7"})
    assert refused.status_code == 403
    assert phone.post("/api/admin/reload", headers={"Origin": "http://192.168.0.2:8080"}).status_code == 204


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


def test_preview_path_opens_only_the_page_and_plugin_files(board):
    preview = board.phone().get("/api/admin/state").json()["preview"].removesuffix("/display")
    frame = board.remote()  # A sandboxed frame has no device cookie.
    page = frame.get(f"{preview}/display")
    assert page.status_code == 200
    assert "sandbox allow-scripts;" in page.headers["Content-Security-Policy"]
    script = frame.get(f"{preview}/plugins/demo/main.js")
    assert script.status_code == 200
    assert script.headers["Access-Control-Allow-Origin"] == "*"
    assert frame.get(f"{preview}/api/admin/state").status_code == 404
    assert frame.get("/preview/wrong/display").status_code == 401
    assert "Access-Control-Allow-Origin" not in board.display.get("/api/display/state").headers
