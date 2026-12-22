import asyncio
import json

import pytest

from nookboard import device
from nookboard.device import DeviceControl, DeviceError, Link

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

    async def __call__(self, command, *args, timeout=0):
        args = [a for a in args if a not in ("-t",)]
        text = " ".join(args)
        if command == "ping":
            if not self.ping:
                raise DeviceError("no answer")
            return ""
        if command == "ip":
            return json.dumps(self.routes if "route" in args else [{"state": [self.neighbor]}])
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


def test_forgets_only_networks_not_in_use(nmcli):
    nmcli.profiles["u-new"] = {"ssid": "new", "auto": "yes"}
    asyncio.run(DeviceControl().forget("new"))
    with pytest.raises(DeviceError):
        asyncio.run(DeviceControl().forget("home"))
    assert list(nmcli.profiles) == ["u-home"]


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
        assert client.get("/api/device/networks").status_code == 403
        for action in ("connect", "forget", "refresh", "restart", "reboot", "poweroff"):
            assert client.post(f"/api/device/{action}", json={"ssid": "home"}).status_code == 403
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
