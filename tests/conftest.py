import json

import pytest
from fastapi.testclient import TestClient

from nookboard.app import create_app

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


class Board:
    """One running dashboard, seen from its own screen and from other machines."""

    def __init__(self, path):
        self.path = path
        self.plugins = path / "plugins"
        self.config = path / "config.json"
        self.restarts = 0
        self.start()

    def start(self):
        self.app = create_app(self.plugins, self.config, restart=self._restart)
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
