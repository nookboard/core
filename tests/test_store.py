import json
import zipfile

import pytest
from conftest import SETTINGS, add_plugin

from nookboard import __version__


def publish(board, *plugins, extra=()):
    """Write a repository archive the way GitHub packs it: everything under one top folder."""
    with zipfile.ZipFile(board.store, "w") as archive:
        archive.writestr("plugins-main/README.md", "# Plugins")
        for name, version in plugins:
            manifest = {
                "api": 1, "id": name, "name": name, "version": version, "description": f"about {name}",
                "backend": {"runtime": "python", "entry": "main.py"},
                "widgets": [{"id": "main", "name": "Main", "settings": SETTINGS}],
            }
            archive.writestr(f"plugins-main/{name}/manifest.json", json.dumps(manifest))
            archive.writestr(f"plugins-main/{name}/backend/main.py", f"# {name} {version}")
        for path, text in extra:
            archive.writestr(path, text)


def listed(client, query=""):
    response = client.get(f"/api/admin/store{query}")
    assert response.status_code == 200
    return {p["id"]: p["version"] for p in response.json()}


def test_store_plugin_can_be_installed_updated_and_removed(board):
    phone, installed = board.phone(), board.installed / "clock/backend/main.py"
    publish(board, ("clock", "0.1.0"), ("weather", "1.0.0"))
    assert listed(phone) == {"clock": "0.1.0", "weather": "1.0.0"}

    state = phone.post("/api/admin/store/clock").json()
    assert state["installed"] == ["clock"]
    assert installed.read_text() == "# clock 0.1.0"

    publish(board, ("clock", "0.2.0"))
    assert listed(phone, "?refresh=true") == {"clock": "0.2.0"}
    phone.post("/api/admin/store/clock")
    assert installed.read_text() == "# clock 0.2.0"

    assert phone.delete("/api/admin/plugins/clock").json()["installed"] == []


def test_catalog_is_not_downloaded_every_time(board):
    phone = board.phone()
    publish(board, ("clock", "0.1.0"))
    listed(phone)
    board.store.unlink()
    assert listed(phone) == {"clock": "0.1.0"}
    assert phone.get("/api/admin/store?refresh=true").status_code == 502
    assert phone.post("/api/admin/store/clock").status_code == 200


def test_broken_store_plugins_are_left_out(board):
    publish(board, ("clock", "0.1.0"), extra=[
        ("plugins-main/broken/manifest.json", "{oops"),
        ("plugins-main/future/manifest.json", '{"api": 99}'),
        ("plugins-main/script/manifest.json", '{"api": 0}'),
        ("plugins-main/clock/tests/manifest.json", "{}"),
    ])
    assert listed(board.phone()) == {"clock": "0.1.0"}


@pytest.mark.parametrize("name", ["gone", "demo"])
def test_unknown_and_development_plugins_are_not_installed(board, name):
    publish(board, ("demo", "9.0.0"))
    assert board.phone().post(f"/api/admin/store/{name}").status_code == 422
    assert not list(board.installed.glob("*"))


def test_plugin_for_a_newer_core_is_listed_but_not_installed(board):
    phone = board.phone()
    publish(board, ("clock", "0.1.0"))
    phone.post("/api/admin/store/clock")

    # A later core may know fields, and another API, that this one does not.
    future = {"id": "clock", "name": "Clock", "version": "2.0.0", "core": "99.0.0", "api": 2, "sound": True}
    publish(board, extra=[("plugins-main/clock/manifest.json", json.dumps(future))])
    [offered] = phone.get("/api/admin/store?refresh=true").json()
    assert (offered["id"], offered["version"]) == ("clock", "2.0.0")
    assert "99.0.0" in offered["blocked"] and __version__ in offered["blocked"]

    refused = phone.post("/api/admin/store/clock")
    assert refused.status_code == 422 and "99.0.0" in refused.json()["detail"]
    assert (board.installed / "clock/backend/main.py").read_text() == "# clock 0.1.0"


def test_installed_plugin_says_when_the_core_became_too_old(board):
    add_plugin(board.installed, "clock", core="99.0.0")
    board.start()
    state = board.phone().get("/api/admin/state").json()
    assert "99.0.0" in state["plugin_errors"]["clock"]
    assert state["updates"]["core"]["current"] == __version__


def test_unreachable_or_unreadable_store_is_reported(board):
    phone = board.phone()
    assert phone.get("/api/admin/store").status_code == 502
    board.store.write_bytes(b"not a zip")
    assert phone.get("/api/admin/store").status_code == 502


def test_store_needs_a_paired_device(board):
    publish(board, ("clock", "0.1.0"))
    assert board.remote().get("/api/admin/store").status_code == 401
    assert board.remote().post("/api/admin/store/clock").status_code == 401


def test_works_without_a_development_folder(board):
    board.plugins = None
    board.start()
    publish(board, ("clock", "0.1.0"))
    assert board.phone().post("/api/admin/store/clock").status_code == 200
    assert board.started("clock")["widgets"]
