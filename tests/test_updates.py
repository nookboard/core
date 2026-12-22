import json

import pytest
from conftest import add_plugin
from test_store import publish

from nookboard import __version__
from nookboard.updates import newer


def offer_core(board, version="99.0.0"):
    folder = board.path / "releases/latest/download"
    folder.mkdir(parents=True, exist_ok=True)
    release = {"version": version, "sha256": "", "packages": [], "notes": "what is new"}
    (folder / "release.json").write_text(json.dumps(release))


def check(client, who="admin"):
    return client.get(f"/api/{who}/updates?refresh=true").json()


def with_permissions(version, **permissions):
    manifest = {
        "api": 1, "id": "photo", "name": "Photo", "version": version, "permissions": permissions,
        "backend": {"runtime": "python", "entry": "main.py"}, "widgets": [{"id": "main", "name": "Main"}],
    }
    return [("plugins-main/photo/manifest.json", json.dumps(manifest)), ("plugins-main/photo/backend/main.py", "")]


@pytest.fixture
def updatable(board):
    for name in ("clock", "photo", "same"):
        add_plugin(board.installed, name, version="1.0.0")
    board.start()
    blocked = {"id": "same", "name": "same", "version": "1.1.0", "core": "99.0.0"}
    publish(board, ("clock", "1.10.0"), ("other", "1.0.0"), extra=[
        *with_permissions("2.0.0", network=True), ("plugins-main/same/manifest.json", json.dumps(blocked)),
    ])
    offer_core(board)
    return board


@pytest.mark.parametrize(("version", "than", "expected"), [
    ("0.10.0", "0.9.0", True), ("1.0.0", "1.0", False), ("1.0", "1.0.0", False), ("1.0.1", "1.0", True),
    ("1.0.0", "1.0.1", False), ("beta", "1.0.0", True), ("beta", "beta", False),
])
def test_newer(version, than, expected):
    assert newer(version, than) is expected


def test_nothing_is_known_before_a_check(updatable):
    updates = updatable.phone().get("/api/admin/state").json()["updates"]
    assert (updates["checked"], updates["plugins"], updates["core"]["version"]) == (None, [], None)
    assert updates["core"]["current"] == __version__


def test_check_finds_the_core_and_installed_plugins(updatable):
    updates = check(updatable.phone())
    assert updates["core"]["version"] == "99.0.0" and updates["core"]["notes"] == "what is new"
    found = {p["id"]: (p["current"], p["version"], bool(p["blocked"]), p["new_permissions"]) for p in updates["plugins"]}
    assert found == {
        "clock": ("1.0.0", "1.10.0", False, []),
        "photo": ("1.0.0", "2.0.0", False, ["network"]),
        "same": ("1.0.0", "1.1.0", True, []),
    }
    assert updates["checked"] and updates["error"] is None


def test_older_release_is_not_offered(board):
    publish(board)
    offer_core(board, "0.0.1")
    assert check(board.phone())["core"]["version"] is None


def test_failed_check_is_reported_and_keeps_what_was_found(updatable):
    phone = updatable.phone()
    checked = check(phone)["checked"]
    updatable.store.unlink()
    updates = check(phone)
    assert updates["error"] and updates["checked"] == checked and len(updates["plugins"]) == 3


def test_screen_updates_all_that_needs_no_decision(updatable):
    check(updatable.display, "device")
    updates = updatable.display.post("/api/device/update").json()
    assert [p["id"] for p in updates["plugins"]] == ["photo", "same"]
    assert updates["problems"] == [] and updates["core"]["progress"]["state"] == "running"
    assert updatable.core.launched == ["update"]


def test_version_that_someone_went_back_from_is_not_installed_with_all_others(updatable):
    phone = updatable.phone()
    check(phone)
    phone.post("/api/admin/store/clock")
    phone.post("/api/admin/plugins/clock/back")
    updatable.core.previous = updatable.path / "99.0.0"
    updates = updatable.display.post("/api/device/update").json()
    clock = next(p for p in updates["plugins"] if p["id"] == "clock")
    assert (clock["current"], clock["returned"], updates["core"]["returned"]) == ("1.0.0", True, True)
    assert updatable.core.launched == []

    publish(updatable, ("clock", "1.11.0"))
    offer_core(updatable, "99.0.1")
    updates = check(phone)
    assert not updates["plugins"][0]["returned"] and not updates["core"]["returned"]


def test_screen_leaves_the_core_alone_without_a_newer_version(updatable):
    offer_core(updatable, __version__)
    check(updatable.display, "device")
    assert updatable.display.post("/api/device/update").status_code == 200
    assert updatable.core.launched == []


def test_admin_updates_the_core_and_goes_back(board):
    phone = board.phone()
    assert phone.post("/api/admin/core/update").status_code == 204
    assert phone.post("/api/admin/core/back").status_code == 204
    assert board.core.launched == ["update", "back"]


def test_development_folder_is_never_updated(board):
    publish(board)
    offer_core(board)
    board.core.runs_here = False
    phone = board.phone()
    core = check(phone)["core"]
    assert (core["managed"], core["version"]) == (False, None)
    assert phone.post("/api/admin/core/update").status_code == 409
    assert board.core.launched == []


def test_updates_need_a_paired_device_or_the_screen(board):
    assert board.remote().get("/api/admin/updates").status_code == 401
    assert board.remote().post("/api/admin/core/update").status_code == 401
    assert board.phone().post("/api/device/update").status_code == 403
    assert board.local().post("/api/device/update").status_code == 403
