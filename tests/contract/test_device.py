"""Wi-Fi, power and the other things only the screen itself may do. The system's programs are fakes."""

import time

import pytest
from harness import admin, saved, until

NEW = "00000001-0000-0000-0000-000000000000"


def connect(board, ssid, password=None):
    return board.display.post("/api/device/connect", json={"ssid": ssid, "password": password})


def ups(board):
    return [call[-1] for call in board.calls("nmcli") if "up" in call]


def test_health_and_status(started):
    assert set(started.display.get("/api/device/health").json()) == {"version", "display"}
    assert started.display.get("/api/device/health").json()["display"] is False
    started.pages()
    assert started.display.get("/api/device/health").json()["display"] is True
    started.phone("old phone")
    status = started.display.get("/api/device/status").json()
    assert set(status) == {"name", "address", "version", "display", "devices"}
    assert status["display"] == {"loop": True, "night": {"enabled": True, "start": "23:00", "end": "07:00"}}
    [device] = status["devices"]
    assert set(device) == {"id", "name", "created"} and device["name"] == "old phone"
    facts = started.display.get("/api/device/facts").json()
    assert set(facts) == {"model", "temperature", "uptime", "disk_free", "disk_total"} and facts["disk_total"] > 0


def test_the_screen_changes_its_own_settings(started, phone):
    change = {"loop": False, "night": {"enabled": True, "start": "22:30", "end": "06:00"}}
    for _ in range(2):  # The second time changes nothing, or undo would lead nowhere.
        assert started.display.put("/api/device/display", json=change).status_code == 204
    assert started.display.get("/api/device/status").json()["display"] == change
    assert phone.post("/api/admin/undo").json()["loop"] is True
    wrong = change | {"night": {"enabled": True, "start": "22:30", "end": "24:00"}}
    assert started.display.put("/api/device/display", json=wrong).status_code == 422


def test_the_screen_removes_phones(started, phone):
    [device] = started.display.get("/api/device/status").json()["devices"]
    assert started.display.delete(f"/api/device/devices/{device['id']}").status_code == 204
    assert phone.get("/api/admin/state").status_code == 401


def test_networks_in_range(started):
    networks = started.display.get("/api/device/networks").json()
    assert [n["ssid"] for n in networks] == ["home", "cafe: 2층", "open", "office", "new"]
    assert networks[0] == {
        "ssid": "home", "signal": 70, "secured": True, "supported": True, "saved": True, "active": True}
    assert [n["ssid"] for n in networks if not n["secured"]] == ["open"]
    assert [n["ssid"] for n in networks if not n["supported"]] == ["office"]
    started.display.get("/api/device/networks?rescan=true")
    assert started.calls("nmcli")[-1 - len(started.system()["profiles"]) - 1][-1] == "yes"


def test_the_current_wifi(started):
    started.system(profiles={"u-home": {"ssid": "home", "auto": "yes"}, "u-far": {"ssid": "far", "auto": "no"}})
    assert started.display.get("/api/device/wifi").json() == {
        "on": True, "saved": [{"ssid": "far", "automatic": False}, {"ssid": "home", "automatic": True}],
        "current": {
            "ssid": "home", "connected": True, "automatic": True, "signal": 70, "security": "WPA2",
            "address": "192.168.0.5", "gateway": "192.168.0.1", "dns": ["1.1.1.1", "8.8.8.8"], "hardware": "AA:BB:CC",
        },
    }


@pytest.mark.parametrize(("ssid", "password", "key"), [
    ("cafe: 2층", "pass:word\\1", "wpa-psk"), ("new", "password", "sae"), ("open", None, None),
])
def test_joining_a_new_network(started, ssid, password, key):
    assert connect(started, ssid, password).status_code == 204
    state = started.system()
    assert state["profiles"][state["active"]] == {"ssid": ssid, "auto": "yes", "psk": password, "key": key}
    assert "u-home" in state["profiles"]
    [added] = [call for call in started.calls("nmcli") if "add" in call]
    assert added[added.index("connection.autoconnect") + 1] == "no"  # Not by itself before it has worked once.


@pytest.mark.parametrize(("broken", "reason"), [
    (["new"], "비밀번호가 맞지 않습니다"), (["new", "home"], "돌아가지 못했습니다"),
])
def test_a_wrong_password(started, broken, reason):
    started.system(broken=broken)
    refused = connect(started, "new", "wrongpass")
    assert refused.status_code == 503 and reason in refused.json()["detail"]
    assert list(started.system()["profiles"]) == ["u-home"] and ups(started) == [NEW, "u-home"]


def test_a_new_password_replaces_the_saved_one_only_if_it_works(started):
    started.system(broken=["home"])
    assert connect(started, "home", "wrongpass").status_code == 503
    assert list(started.system()["profiles"]) == ["u-home"]
    started.system(broken=[])
    assert connect(started, "home", "rightpass").status_code == 204
    assert [p["psk"] for p in started.system()["profiles"].values()] == ["rightpass"]


@pytest.mark.parametrize(("ssid", "password", "status"), [
    ("gone", "password", 503), ("office", "password", 503), ("new", None, 503), ("new", "short", 503),
    ("new", "한글비밀번호입니다", 503), ("", None, 422), ("new", "x" * 65, 422),
])
def test_refused_without_dropping_the_connection(started, ssid, password, status):
    assert connect(started, ssid, password).status_code == status
    assert ups(started) == [] and list(started.system()["profiles"]) == ["u-home"]


def test_a_saved_network(started):
    screen = started.display
    started.system(profiles={"u-home": {"ssid": "home", "auto": "yes"}, "u-new": {"ssid": "new", "auto": "yes"}})
    assert connect(started, "new").status_code == 204 and ups(started) == ["u-new"]
    assert screen.put("/api/device/automatic", json={"ssid": "new", "on": False}).status_code == 204
    assert started.system()["profiles"]["u-new"]["auto"] == "no"
    assert screen.put("/api/device/automatic", json={"ssid": "gone", "on": False}).status_code == 503
    assert screen.post("/api/device/forget", json={"ssid": "new"}).status_code == 204
    assert list(started.system()["profiles"]) == ["u-home"]


def test_leaving_the_wifi_and_coming_back(started):
    screen = started.display
    assert screen.post("/api/device/disconnect").status_code == 204
    assert screen.get("/api/device/wifi").json()["current"] is None
    refused = screen.post("/api/device/refresh")
    started.system(routes=[])
    refused = screen.post("/api/device/refresh")
    assert refused.status_code == 503 and "끊어 두었습니다" in refused.json()["detail"]
    diagnosis = screen.get("/api/device/diagnosis").json()
    assert (diagnosis["on"], diagnosis["ssid"], diagnosis["router"]) == (True, None, False)
    assert screen.post("/api/device/reconnect").status_code == 204
    assert ups(started) == ["u-home"]
    assert screen.put("/api/device/wifi", json={"on": False}).status_code == 204
    assert screen.get("/api/device/wifi").json()["on"] is False


def test_the_strongest_saved_network_that_works(started):
    started.system(active=None, wlan="disconnected", broken=["home"], profiles={
        "u-new": {"ssid": "new", "auto": "yes"}, "u-open": {"ssid": "open", "auto": "no"},
        "u-home": {"ssid": "home", "auto": "yes"}, "u-away": {"ssid": "away", "auto": "yes"},
    })
    assert started.display.post("/api/device/reconnect").status_code == 204
    assert ups(started) == ["u-home", "u-new"]


@pytest.mark.parametrize(("ping", "neighbor", "expected"), [
    (True, "REACHABLE", True), (False, "REACHABLE", True), (False, "FAILED", False), (False, "INCOMPLETE", False),
])
def test_whether_the_router_answers(started, ping, neighbor, expected):
    started.system(ping=ping, neighbor=neighbor)
    assert started.display.get("/api/device/diagnosis").json()["router"] is expected


def test_power(started):
    for action, command in (("reboot", "reboot"), ("poweroff", "poweroff")):
        assert started.display.post(f"/api/device/{action}").status_code == 204
        assert started.calls("systemctl")[-1] == [command]
    started.system(fail=["systemctl"])
    refused = started.display.post("/api/device/reboot")
    assert (refused.status_code, refused.json()["detail"]) == (503, "기기를 재부팅하지 못했습니다")


# Touch calibration. Measuring needs a real panel and a desktop.

BLOCK = "<!-- Nookboard ADS7846 -->\n<touch/>\n<!-- /Nookboard ADS7846 -->\n"


def test_calibration_without_a_desktop(started, phone):
    path = "/api/admin/calibration"
    assert phone.get(path).json() == {"running": False, "step": 0, "ready": False, "message": "", "saved": False}
    assert phone.post(f"{path}/run-command").status_code == 422
    assert phone.post(f"{path}/cancel").status_code == 200
    refused = phone.post(f"{path}/start")
    assert refused.status_code == 409 and "labwc" in refused.json()["detail"]
    assert phone.post(f"{path}/apply").status_code == 409
    for action in ("start", "apply", "cancel", "reset"):
        assert started.client().post(f"{path}/{action}").status_code == 401


def test_whether_a_calibration_is_saved(started, phone):
    file = started.home / ".config/labwc/rc.xml"
    file.parent.mkdir(parents=True)
    file.write_text(f"<labwc_config>\n{BLOCK}</labwc_config>\n")
    assert phone.get("/api/admin/calibration").json()["saved"] is True


def test_a_lost_connection_does_not_disturb_the_rest(started, phone):
    started.system(fail=["nmcli", "ip", "ping"])
    assert started.display.get("/api/device/networks").status_code == 503
    assert saved(phone, loop=False)["loop"] is False
    assert until(lambda: admin(phone))


def test_a_lost_wifi_is_joined_again(started):
    """The server looks every 30 seconds, and does something after the third time."""
    started.system(wlan="disconnected", active=None, routes=[])
    time.sleep(70)
    assert ups(started) == []
    until(lambda: ups(started) == ["u-home"], 40)
    assert "wifi: not connected, connecting again" in started.output()
