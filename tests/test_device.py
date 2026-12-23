import asyncio
import json

import pytest

from nookboard import device
from nookboard.device import DeviceControl, DeviceError, Link, facts

WRONG_PASSWORD = "Error: Connection activation failed: Secrets were required, but not provided."


class FakeNmcli:
    """Saved profiles and networks in range, with only the nmcli calls the module makes."""

    def __init__(self):
        self.air = [("home", "WPA2"), ("cafe: 2층", "WPA2"), ("open", ""), ("office", "WPA2 802.1X"), ("new", "WPA3")]
        self.profiles = {"u-home": {"ssid": "home", "auto": "yes"}}
        self.active = "u-home"
        self.broken = set()  # SSIDs that cannot be joined
        self.ups = []
        self.devices = "wlan0:wifi:connected\np2p-dev-wlan0:wifi-p2p:disconnected\neth0:ethernet:unavailable\n"
        self.routes = [{"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}]
        self.ping, self.neighbor = True, "REACHABLE"
        self.radio = "enabled"

    async def __call__(self, command, *args, timeout=0):
        args = [a for a in args if a not in ("-t",)]
        text = " ".join(args)
        if command == "ping":
            if not self.ping:
                raise DeviceError("no answer")
            return ""
        if command == "ip":
            return json.dumps(self.routes if "route" in args else [{"state": [self.neighbor]}])
        if args[:2] == ["radio", "wifi"]:
            if args[2:]:
                self.radio = {"on": "enabled", "off": "disabled"}[args[2]]
            return self.radio + "\n"
        if "device disconnect" in text:
            self.devices, self.active = self.devices.replace(f"{args[-1]}:wifi:connected", f"{args[-1]}:wifi:disconnected"), None
            return ""
        if "device show" in text:
            return "GENERAL.HWADDR:AA:BB:CC\nIP4.ADDRESS[1]:192.168.0.5/24\nIP4.GATEWAY:192.168.0.1\nIP4.DNS[1]:1.1.1.1\nIP4.DNS[2]:8.8.8.8\n"
        if "DEVICE,TYPE,STATE" in args:
            return self.devices
        if "connection.autoconnect" in args and "show" in args:
            return f"connection.autoconnect:{self.profiles[args[-1]]['auto']}\n"
        if "device wifi list" in text:
            current = self.profiles.get(self.active, {}).get("ssid")
            return "".join(
                f"{'*' if s == current else ' '}:{70 - i}:{sec}:{s.replace(':', chr(92) + ':')}\n"
                for i, (s, sec) in enumerate(self.air)
            )
        if "UUID,TYPE connection show" in text:
            shown = [self.active] if "--active" in args else self.profiles
            return "lo:loopback\n" + "".join(f"{u}:802-11-wireless\n" for u in shown if u)
        if "802-11-wireless.ssid" in args:
            return f"802-11-wireless.ssid:{self.profiles[args[-1]]['ssid']}\n"
        if "add" in args:
            uuid = f"{len(self.profiles):08}-0000-0000-0000-000000000000"
            pairs = dict(zip(args[2::2], args[3::2], strict=True))
            self.profiles[uuid] = {
                "ssid": pairs["ssid"], "auto": pairs["connection.autoconnect"],
                "psk": pairs.get("wifi-sec.psk"), "key": pairs.get("wifi-sec.key-mgmt"),
            }
            return f"Connection '{pairs['ssid']}' ({uuid}) successfully added.\n"
        uuid = args[args.index("uuid") + 1]
        if "up" in args:
            self.ups.append(uuid)
            self.active = None
            if self.profiles[uuid]["ssid"] in self.broken:
                raise DeviceError(WRONG_PASSWORD)
            self.active = uuid
        elif "modify" in args:
            self.profiles[uuid]["auto"] = args[-1]
        elif "delete" in args:
            del self.profiles[uuid]
            if uuid == self.active:
                self.active = None
        return ""


@pytest.fixture
def nmcli(monkeypatch):
    fake = FakeNmcli()
    monkeypatch.setattr(device, "run", fake)
    return fake


def connect(*args):
    asyncio.run(DeviceControl().connect(*args))


def test_lists_the_current_network_first(nmcli):
    networks = asyncio.run(DeviceControl().networks())
    assert [n.ssid for n in networks] == ["home", "cafe: 2층", "open", "office", "new"]
    assert (networks[0].active, networks[0].saved) == (True, True)
    assert [n.ssid for n in networks if not n.secured] == ["open"]
    assert [n.ssid for n in networks if not n.supported] == ["office"]


@pytest.mark.parametrize(("ssid", "password", "key"), [
    ("cafe: 2층", "pass:word\\1", "wpa-psk"), ("new", "password", "sae"), ("open", None, None),
])
def test_joins_a_new_network_and_keeps_the_old_profile(nmcli, ssid, password, key):
    connect(ssid, password)
    profile = nmcli.profiles[nmcli.active]
    assert (profile["ssid"], profile["key"], profile["auto"]) == (ssid, key, "yes")
    assert profile["psk"] == password
    assert "u-home" in nmcli.profiles


def test_goes_back_after_a_wrong_password(nmcli):
    nmcli.broken = {"new"}
    with pytest.raises(DeviceError, match="비밀번호가 맞지 않습니다"):
        connect("new", "wrongpass")
    assert nmcli.active == "u-home"
    assert list(nmcli.profiles) == ["u-home"]


def test_says_so_when_it_cannot_go_back(nmcli):
    nmcli.broken = {"new", "home"}
    with pytest.raises(DeviceError, match="돌아가지 못했습니다"):
        connect("new", "wrongpass")


def test_an_untried_network_never_connects_by_itself(nmcli, monkeypatch):
    seen = []

    async def up(self, uuid):
        seen.append(nmcli.profiles[uuid]["auto"])

    monkeypatch.setattr(DeviceControl, "_up", up)
    connect("new", "password")
    assert seen == ["no"]


def test_a_new_password_replaces_the_saved_one_only_if_it_works(nmcli):
    nmcli.broken = {"home"}
    with pytest.raises(DeviceError):
        connect("home", "wrongpass")
    assert list(nmcli.profiles) == ["u-home"]
    nmcli.broken = set()
    connect("home", "rightpass")
    assert [p["psk"] for p in nmcli.profiles.values()] == ["rightpass"]


def test_uses_the_saved_profile_without_a_password(nmcli):
    nmcli.profiles["u-new"] = {"ssid": "new", "auto": "yes"}
    connect("new")
    assert nmcli.ups == ["u-new"]


@pytest.mark.parametrize(("ssid", "password"), [
    ("gone", "password"), ("office", "password"), ("new", None), ("new", "short"), ("new", "한글비밀번호입니다"),
])
def test_refuses_without_dropping_the_connection(nmcli, ssid, password):
    with pytest.raises(DeviceError):
        connect(ssid, password)
    assert nmcli.ups == []
    assert list(nmcli.profiles) == ["u-home"]


def test_forgets_any_saved_network(nmcli):
    nmcli.profiles["u-new"] = {"ssid": "new", "auto": "yes"}
    asyncio.run(DeviceControl().forget("new"))
    assert list(nmcli.profiles) == ["u-home"]
    asyncio.run(DeviceControl().forget("home"))  # Also the one in use.
    assert (nmcli.profiles, nmcli.active) == ({}, None)


def test_tells_about_the_current_wifi(nmcli):
    nmcli.profiles["u-far"] = {"ssid": "far", "auto": "no"}  # Saved, but out of range.
    wifi = asyncio.run(DeviceControl().wifi())
    assert wifi.on and [(s.ssid, s.automatic) for s in wifi.saved] == [("far", False), ("home", True)]
    now = wifi.current
    assert (now.ssid, now.connected, now.automatic, now.signal, now.security) == ("home", True, True, 70, "WPA2")
    assert (now.address, now.gateway, now.hardware) == ("192.168.0.5", "192.168.0.1", "AA:BB:CC")
    assert now.dns == ["1.1.1.1", "8.8.8.8"]


def test_leaves_the_wifi_and_switches_it_off(nmcli):
    control = DeviceControl()
    assert asyncio.run(control.joined())
    asyncio.run(control.disconnect())
    assert not asyncio.run(control.joined())
    assert asyncio.run(control.wifi()).current is None
    asyncio.run(control.switch_wifi(False))
    wifi = asyncio.run(control.wifi())
    assert not wifi.on and [s.ssid for s in wifi.saved] == ["home"]


def test_a_network_can_stop_joining_by_itself(nmcli):
    asyncio.run(DeviceControl().set_automatic("home", False))
    assert nmcli.profiles["u-home"]["auto"] == "no"
    with pytest.raises(DeviceError):
        asyncio.run(DeviceControl().set_automatic("new", True))


def test_facts_survive_a_machine_that_does_not_tell(tmp_path):
    assert facts(tmp_path)["model"] is None and facts(tmp_path)["disk_total"] > 0
    for name, text in {
        "sys/class/thermal/thermal_zone0/temp": "48312\n", "proc/uptime": "3700.12 9000.00\n",
        "proc/device-tree/model": "Raspberry Pi 4\0",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    known = facts(tmp_path)
    assert (known["model"], known["temperature"], known["uptime"]) == ("Raspberry Pi 4", 48.312, 3700)


def link():
    return asyncio.run(DeviceControl().link())


def test_a_connection_is_dead_only_if_the_router_is_silent(nmcli):
    assert link() is Link.FINE
    nmcli.ping = False
    assert link() is Link.FINE  # A router that ignores pings.
    for state in ("FAILED", "INCOMPLETE"):
        nmcli.neighbor = state
        assert link() is Link.DEAD
    nmcli.routes.append({"dev": "eth0", "gateway": "10.0.0.1", "metric": 100})
    assert link() is Link.FINE  # The cable is used.


@pytest.mark.parametrize(("state", "expected"), [
    ("disconnected", Link.LOST), ("connecting (getting IP configuration)", Link.BUSY),
    ("unavailable", Link.FINE), ("connected", Link.FINE),
])
def test_link_without_a_route(nmcli, state, expected):
    nmcli.routes, nmcli.devices = [], f"wlan0:wifi:{state}\n"
    assert link() is expected


def test_leaves_the_link_alone_while_someone_changes_it(nmcli):
    async def check():
        control = DeviceControl()
        async with control._changing:
            return await control.link()

    nmcli.ping, nmcli.neighbor = False, "FAILED"
    assert asyncio.run(check()) is Link.BUSY


def test_reconnects_to_the_current_network(nmcli):
    nmcli.profiles["u-new"] = {"ssid": "new", "auto": "yes"}
    asyncio.run(DeviceControl().reconnect())
    assert nmcli.ups == ["u-home"]


def test_reconnects_to_the_strongest_saved_network_that_works(nmcli):
    nmcli.active = None
    nmcli.profiles = {
        "u-new": {"ssid": "new", "auto": "yes"}, "u-open": {"ssid": "open", "auto": "no"},
        "u-home": {"ssid": "home", "auto": "yes"}, "u-away": {"ssid": "away", "auto": "yes"},
    }
    nmcli.broken = {"home"}
    asyncio.run(DeviceControl().reconnect())
    assert nmcli.ups == ["u-home", "u-new"]
    nmcli.active, nmcli.broken = None, {"home", "new"}
    with pytest.raises(DeviceError, match="비밀번호"):
        asyncio.run(DeviceControl().reconnect())


def test_only_the_device_itself_may_use_the_api(board):
    paired = board.phone()
    for client in (paired, board.remote()):
        assert client.get("/api/device/status").status_code == 403
        for name in ("networks", "wifi", "diagnosis", "facts"):
            assert client.get(f"/api/device/{name}").status_code == 403
        for action in ("connect", "disconnect", "reconnect", "forget", "refresh", "restart", "reboot", "poweroff"):
            assert client.post(f"/api/device/{action}", json={"ssid": "home"}).status_code == 403
        for name in ("wifi", "automatic", "display"):
            assert client.put(f"/api/device/{name}", json={"ssid": "home", "on": False}).status_code == 403
    foreign = board.display.post("/api/device/reboot", headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    assert (board.device.calls, board.restarts) == ([], 0)


def test_screen_controls_the_device(board):
    assert board.display.get("/api/device/status").json()["address"] == "192.168.0.2:8080"
    assert board.display.post("/api/device/connect", json={"ssid": "a", "password": "b"}).status_code == 204
    assert board.display.post("/api/device/reboot").status_code == 204
    assert board.display.post("/api/device/poweroff").status_code == 204
    assert board.display.post("/api/device/restart").status_code == 204
    assert (board.device.calls, board.restarts) == ([("connect", "a", "b"), ("reboot",), ("poweroff",)], 1)
    failed = board.display.get("/api/device/networks")
    assert (failed.status_code, failed.json()["detail"]) == (503, "no wifi")


def test_screen_controls_the_wifi(board):
    screen = board.display
    assert screen.get("/api/device/wifi").json()["current"]["ssid"] == "home"
    assert screen.put("/api/device/automatic", json={"ssid": "home", "on": False}).status_code == 204
    assert screen.post("/api/device/disconnect").status_code == 204
    assert screen.get("/api/device/diagnosis").json() == {"on": True, "ssid": None, "router": False, "internet": False}
    assert screen.post("/api/device/reconnect").status_code == 204
    assert screen.get("/api/device/diagnosis").json()["router"] is True
    assert screen.put("/api/device/wifi", json={"on": False}).status_code == 204
    assert screen.get("/api/device/wifi").json()["current"] is None
    assert board.device.calls == [("automatic", "home", False), ("disconnect",), ("reconnect",), ("wifi", False)]


def test_screen_changes_its_own_settings(board):
    night = {"enabled": True, "start": "22:30", "end": "06:00"}
    change = {"loop": False, "night": night}
    assert board.display.put("/api/device/display", json=change).status_code == 204
    assert board.display.get("/api/device/status").json()["display"] == change
    phone = board.phone()
    assert phone.get("/api/admin/state").json()["night"] == night
    assert board.display.put("/api/device/display", json=change).status_code == 204
    assert phone.post("/api/admin/undo").json()["loop"] is True  # The second time changed nothing.
    wrong = change | {"night": night | {"end": "24:00"}}
    assert board.display.put("/api/device/display", json=wrong).status_code == 422


def test_screen_removes_paired_devices(board):
    phone = board.phone("old phone")
    (paired,) = board.display.get("/api/device/status").json()["devices"]
    assert paired["name"] == "old phone" and "token_hash" not in paired
    assert board.display.delete(f"/api/device/devices/{paired['id']}").status_code == 204
    assert phone.get("/api/admin/state").status_code == 401
