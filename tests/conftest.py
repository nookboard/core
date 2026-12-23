import json

import pytest
from fastapi.testclient import TestClient

from nookboard.app import create_app, wanted_backends
from nookboard.config import ConfigStore
from nookboard.device import Current, DeviceError, Link, Saved, Wifi
from nookboard.local import HEADER, TOKEN
from nookboard.plugins import discover
from nookboard.screen import Screen, ScreenError, ScreenInfo
from nookboard.vault import Vault

LAN_URL = "http://192.168.0.2:8080"
SETTINGS = {"type": "object", "properties": {"size": {"type": "integer", "default": 3, "minimum": 1}}}


def add_plugin(root, name, code="", **overrides):
    """Write a plugin folder. Without code, it has no backend file."""
    folder = root / name
    (folder / "backend").mkdir(parents=True)
    if code is not None:
        (folder / "backend" / "main.py").write_text(code)
    manifest = {
        "api": 1, "id": name, "name": name, "version": "0.1.0", "backend": {"runtime": "python", "entry": "main.py"},
        "widgets": [{"id": "main", "name": "Main", "settings": SETTINGS}],
    } | overrides
    (folder / "manifest.json").write_text(json.dumps(manifest))


class FakeScreen:
    def __init__(self):
        self.current = Screen(mode="480x320")
        self.picture = b"first"

    async def read(self):
        return ScreenInfo(name="SPI-1", modes=["480x320"], current=self.current)

    async def apply(self, screen):
        if screen.mode != "480x320":
            raise ScreenError("unsupported mode")
        self.current = screen

    async def capture(self):
        if self.picture is None:
            raise ScreenError("no screen")
        return self.picture


class FakeDevice:
    def __init__(self):
        self.calls = []
        self.state = Link.FINE
        self.on = True

    async def wifi(self):
        connected = self.on and self.state is not Link.LOST
        current = connected and Current(
            ssid="home", connected=True, automatic=True, signal=70, security="WPA2", address="192.168.0.2",
            gateway="192.168.0.1", dns=["192.168.0.1"], hardware="AA:BB",
        )
        return Wifi(on=self.on, current=current or None, saved=[Saved(ssid="home", automatic=True)])

    async def joined(self):
        return self.on and self.state is not Link.LOST

    async def router_answers(self):
        return self.state is Link.FINE

    async def switch_wifi(self, on):
        self.calls.append(("wifi", on))
        self.on = on

    async def disconnect(self):
        self.calls.append(("disconnect",))
        self.state = Link.LOST

    async def set_automatic(self, ssid, on):
        self.calls.append(("automatic", ssid, on))

    async def link(self):
        return self.state

    async def reconnect(self):
        self.calls.append(("reconnect",))
        self.state = Link.FINE

    async def networks(self, rescan):
        raise DeviceError("no wifi")

    async def connect(self, ssid, password):
        self.calls.append(("connect", ssid, password))

    async def reboot(self):
        self.calls.append(("reboot",))

    async def power_off(self):
        self.calls.append(("poweroff",))


class FakeCore:
    """An installed core, which only notes what it is asked to do."""

    def __init__(self):
        self.runs_here, self.previous, self.releases = True, None, ""
        self.launched = []
        self.status = None

    def progress(self):
        return self.status

    def launch(self, back):
        self.launched.append("back" if back else "update")
        self.status = {"state": "running", "message": "started"}


class Board:
    """One running dashboard, seen from its own screen and from other machines."""

    def __init__(self, path):
        self.path = path
        self.plugins = path / "plugins"
        self.installed = path / "installed"
        self.config = path / "config.json"
        self.store = path / "store.zip"
        self.screen = FakeScreen()
        self.device = FakeDevice()
        self.core = FakeCore()
        self.core.releases = (path / "releases").as_uri()
        self.restarts = 0
        self.start()

    def start(self):
        self.app = create_app(
            self.plugins, self.installed, self.config, self.core, restart=self._restart, screen=self.screen,
            device=self.device, store_url=self.store.as_uri(),
        )
        self.display = self.local(self.config.with_name(TOKEN).read_text())

    def local(self, token=""):
        """A program on the same machine. Only the display knows the token."""
        return TestClient(
            self.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), headers={HEADER: token}
        )

    def _restart(self):
        self.restarts += 1

    def remote(self, address="192.168.0.9", url=LAN_URL):
        return TestClient(self.app, base_url=url, client=(address, 5000))

    def code(self):
        return self.display.post("/api/display/pairing").json()["code"]

    def phone(self, name="phone"):
        client = self.remote()
        assert client.post("/api/pair", json={"code": self.code(), "name": name}).status_code == 204
        return client

    def pages(self):
        return self.display.get("/api/display/state").json()["pages"]

    def started(self, plugin="demo"):
        """What this plugin's backend is told with the saved settings."""
        registry = discover(*(root for root in (self.plugins, self.installed) if root))
        vault = Vault(self.path / "secrets.json")
        return json.loads(wanted_backends(ConfigStore(self.config).config, registry, vault)[plugin].start)

    def size(self):
        """The setting of the demo widget, as its backend gets it."""
        return self.started()["widgets"][0]["settings"]["size"]


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr("nookboard.app.lan_address", lambda: "192.168.0.2")
    add_plugin(tmp_path / "plugins", "demo")
    return Board(tmp_path)
