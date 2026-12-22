import json

import pytest
from fastapi.testclient import TestClient

from nookboard.app import create_app
from nookboard.device import DeviceError
from nookboard.screen import Screen, ScreenError, ScreenInfo

LAN_URL = "http://192.168.0.2:8080"
SETTINGS = {"type": "object", "properties": {"size": {"type": "integer", "default": 3, "minimum": 1}}}


def add_plugin(root, name, **overrides):
    folder = root / name
    (folder / "ui").mkdir(parents=True)
    (folder / "ui" / "main.js").write_text("export default class extends HTMLElement {}")
    manifest = {
        "api": 0, "id": name, "name": name, "version": "0.1.0",
        "widgets": [{"id": "main", "name": "Main", "module": "main.js", "settings": SETTINGS}],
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

    async def networks(self, rescan):
        raise DeviceError("no wifi")

    async def connect(self, ssid, password):
        self.calls.append(("connect", ssid, password))

    async def reboot(self):
        self.calls.append(("reboot",))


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
        self.restarts = 0
        self.start()

    def start(self):
        self.app = create_app(
            self.plugins, self.installed, self.config, restart=self._restart, screen=self.screen,
            device=self.device, store_url=self.store.as_uri(),
        )
        self.display = TestClient(self.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000))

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


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr("nookboard.app.lan_address", lambda: "192.168.0.2")
    add_plugin(tmp_path / "plugins", "demo")
    return Board(tmp_path)
