import json
import subprocess

import httpx
import pytest
from harness import HOME, admin, save, saved

COOKIE = "nookboard_device"


def test_strangers_only_reach_the_pairing_page(started):
    stranger = started.client()
    assert stranger.get("/admin").status_code == 200
    assert "default-src 'self'" in stranger.get("/admin").headers["content-security-policy"]
    assert stranger.get("/static/admin.js").status_code == 200
    assert stranger.get("/").headers["location"] == "/admin"
    for path in ("/api/display/state", "/api/admin/state", "/api/admin/screen.png", "/anything"):
        refused = stranger.get(path)
        assert (refused.status_code, refused.json()) == (401, {"detail": "device not paired"})
    assert stranger.post("/api/display/pairing").status_code == 401


def test_headers_of_every_answer(started):
    for path in ("/admin", "/static/admin.css", "/api/admin/state"):
        headers = started.client().get(path).headers
        assert (headers["cache-control"], headers["x-content-type-options"]) == ("no-cache", "nosniff")


def test_unchanged_static_files_are_not_sent_again(started):
    first = started.client().get("/static/admin.js")
    again = started.client().get("/static/admin.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


@pytest.mark.parametrize("host, status", [
    ("evil.example", 403), ("pi.local:8080", 200), ("localhost", 200), ("192.168.0.2:8080", 200), ("8.8.8.8", 403),
])
def test_names_that_public_dns_could_point_here_are_refused(started, host, status):
    assert started.client(Host=host).get("/admin").status_code == status


def test_writes_from_other_pages_are_refused(started, phone):
    for origin, status in (("http://192.168.0.7", 403), ("null", 403), (started.url, 409)):
        assert phone.post("/api/admin/undo", headers={"Origin": origin}).status_code == status


def test_a_code_works_once(started):
    code = started.code()
    assert len(code) == 6 and code.isdigit()
    answers = [started.client().post("/api/pair", json={"code": code, "name": n}).status_code for n in "ab"]
    assert answers == [204, 403]


def test_a_code_closes_after_five_wrong_guesses(started):
    code = started.code()
    wrong = "000000" if code != "000000" else "111111"
    for guess in (wrong,) * 5 + (code,):
        assert started.client().post("/api/pair", json={"code": guess, "name": "x"}).status_code == 403


def test_a_closed_code_does_not_work(started):
    code = started.code()
    assert started.display.get("/api/display/state").json()["pairing"]
    assert started.display.delete("/api/display/pairing").status_code == 204
    assert started.display.get("/api/display/state").json()["pairing"] is None
    assert started.client().post("/api/pair", json={"code": code, "name": "x"}).status_code == 403


def test_what_the_screen_needs_to_show_a_code(started):
    info = started.display.post("/api/display/pairing").json()
    assert set(info) == {"id", "code", "url", "qr", "modules", "expires_in"}
    assert info["expires_in"] == 300 and info["url"].endswith(f":{started.port}/admin")
    assert info["qr"].startswith("data:image/svg+xml")
    assert {len(line) for line in info["modules"]} == {len(info["modules"])} and set("".join(info["modules"])) == {"0", "1"}


@pytest.mark.parametrize("body", [{}, {"code": "1", "name": ""}, {"code": "1" * 17, "name": "x"}, {"code": 1, "name": "x"}, []])
def test_wrong_pairing_requests(started, body):
    assert started.client().post("/api/pair", json=body).status_code == 422


def test_pairing_survives_a_restart_without_storing_the_token(started):
    phone = started.phone()
    cookie = next(c for c in phone.cookies.jar if c.name == COOKIE)
    assert cookie.has_nonstandard_attr("HttpOnly") and cookie.get_nonstandard_attr("SameSite").lower() == "strict"
    file = started.folder / "devices.json"
    assert cookie.value not in file.read_text() and file.stat().st_mode & 0o777 == 0o600
    started.restart()
    again = httpx.Client(base_url=started.url, cookies={COOKIE: cookie.value})
    assert again.get("/api/admin/state").status_code == 200


def test_a_removed_device_loses_access(started):
    first, second = started.phone("first"), started.phone("second")
    devices = first.get("/api/admin/devices").json()
    assert [(d["name"], d["current"], set(d)) for d in devices] == [
        ("first", True, {"id", "name", "created", "current"}), ("second", False, {"id", "name", "created", "current"})]
    assert admin(first)["devices"] == devices
    assert first.delete(f"/api/admin/devices/{devices[1]['id']}").status_code == 204
    assert first.delete(f"/api/admin/devices/{devices[1]['id']}").status_code == 404
    assert second.get("/api/admin/state").status_code == 401
    assert first.get("/api/admin/state").status_code == 200


def test_only_the_screen_itself_is_trusted_on_this_machine(started):
    token = started.folder / "screen.token"
    assert token.stat().st_mode & 0o777 == 0o600
    for program in (started.local(), started.local("wrong"), started.local("한글".encode())):
        assert program.get("/api/display/state").status_code == 401
        assert program.post("/api/device/reboot").status_code == 403
    assert started.calls("systemctl") == []
    assert started.display.get("/api/admin/state").status_code == 401
    kept = token.read_text()
    started.restart()
    assert started.local(kept).get("/api/display/state").status_code == 200


DEVICE = {
    "GET": ("status", "networks", "wifi", "diagnosis", "facts", "health", "updates"),
    "POST": ("connect", "disconnect", "reconnect", "forget", "refresh", "restart", "reboot", "poweroff", "update"),
    "PUT": ("wifi", "automatic", "display"),
    "DELETE": ("devices/x",),
}


def test_phones_cannot_control_the_device(started, phone):
    before = started.system()["calls"]
    for client in (phone, started.client()):
        for method, names in DEVICE.items():
            for name in names:
                assert client.request(method, f"/api/device/{name}").status_code == 403, name
    foreign = started.display.post("/api/device/reboot", headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    assert started.calls("systemctl") == [] and [c for c in started.system()["calls"][len(before):] if c[0] == "nmcli"] == []


def test_the_command_line_shows_a_code(started):
    done = subprocess.run(
        [*started.command("pair"), "--port", str(started.port)], env=started.surroundings(), capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    code = done.stdout.rsplit("코드: ", 1)[1][:6]
    assert started.client().post("/api/pair", json={"code": code, "name": "x"}).status_code == 204


def test_check_says_the_version_unless_the_settings_are_unreadable(started, phone):
    def check():
        return subprocess.run(started.command("check"), env=started.surroundings(), capture_output=True, text=True)

    saved(phone, pages=[[HOME]])
    version = admin(phone)["updates"]["core"]["current"]
    assert (check().returncode, check().stdout) == (0, f"{version}\n")
    for name in ("config.json", "devices.json", "secrets.json"):
        file = started.folder / name
        kept = file.read_text() if file.exists() else None
        file.write_text("{oops")
        broken = check()
        assert broken.returncode != 0 and name in broken.stderr
        file.write_text(kept) if kept else file.unlink()


def test_wrong_bodies_are_refused(started, phone):
    assert phone.put("/api/admin/config", content=b"{oops").status_code == 422
    assert phone.put("/api/admin/config", json={}).status_code == 422
    assert save(phone, pages=[[{"plugin": "demo"}]]).status_code == 422
    assert json.loads(started.display.get("/api/display/state").content)["pages"]
    assert phone.get("/api/admin/nothing").status_code == 404
