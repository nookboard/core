import json

import pytest
from fastapi.testclient import TestClient

from nookboard.app import create_app


def add_plugin(root, name, **overrides):
    folder = root / name
    (folder / "ui").mkdir(parents=True)
    (folder / "ui" / "main.js").write_text("export default class extends HTMLElement {}")
    settings = {"type": "object", "properties": {"size": {"type": "integer", "default": 3}}}
    manifest = {
        "api": 0, "id": name, "name": name, "version": "0.1.0",
        "widgets": [{"id": "main", "name": "Main", "module": "main.js", "settings": settings}],
    } | overrides
    (folder / "manifest.json").write_text(json.dumps(manifest))


@pytest.fixture
def client(tmp_path):
    def make(config=None):
        path = tmp_path / "config.json"
        if config:
            path.write_text(json.dumps(config))
        return TestClient(create_app(tmp_path / "plugins", path))
    return make


def test_default_layout_shows_installed_widgets(tmp_path, client):
    add_plugin(tmp_path / "plugins", "demo")
    c = client()
    item = c.get("/api/layout").json()["pages"][0][0]
    assert item["settings"] == {"size": 3}
    assert c.get(item["module"]).status_code == 200


def test_configured_settings_override_defaults(tmp_path, client):
    add_plugin(tmp_path / "plugins", "demo")
    c = client({"pages": [[{"plugin": "demo", "widget": "main", "settings": {"size": 9}}]]})
    assert c.get("/api/layout").json()["pages"][0][0]["settings"] == {"size": 9}


def test_missing_plugin_is_reported_in_place(tmp_path, client):
    add_plugin(tmp_path / "plugins", "demo")
    c = client({"pages": [[{"plugin": "gone", "widget": "main"}]]})
    assert c.get("/api/layout").json()["pages"][0][0]["error"] == "not available"


@pytest.mark.parametrize("bad", [{"api": 99}, {"id": "other"}, {"widgets": []}])
def test_broken_plugin_does_not_block_others(tmp_path, client, bad):
    add_plugin(tmp_path / "plugins", "good")
    add_plugin(tmp_path / "plugins", "bad", **bad)
    body = client().get("/api/plugins").json()
    assert [p["id"] for p in body["plugins"]] == ["good"]
    assert list(body["errors"]) == ["bad"]


def test_only_ui_files_are_served(tmp_path, client):
    add_plugin(tmp_path / "plugins", "demo")
    c = client()
    assert c.get("/plugins/demo/manifest.json").status_code == 404
    assert c.get("/plugins/demo/%2e%2e/manifest.json").status_code == 404
