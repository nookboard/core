import json
from pathlib import Path

import httpx
import pytest
from harness import HOME, add_plugin, admin, manifest, offer_core, pack, publish, saved, until

EXTRA = {"plugin": "extra", "widget": "main"}


def ids(state):
    return [p["id"] for p in state["plugins"]]


def upload(phone, *args, **more):
    return phone.post("/api/admin/plugins", content=pack(*args, **more))


def version(state, name="extra"):
    return next(p["version"] for p in state["plugins"] if p["id"] == name), state["previous"].get(name)


@pytest.mark.parametrize("prefix", ["", "extra/", "repo-main/extra/"])
def test_an_installed_plugin_works_without_a_restart(started, phone, prefix):
    state = upload(phone, prefix=prefix, extra=[("__MACOSX/x", "")]).json()
    assert ids(state) == ["demo", "extra"] and state["installed"] == ["extra"]
    assert (started.installed / "extra/backend/main.py").is_file()
    assert len(started.pages()) == 2
    started.restart()
    assert ids(admin(started.phone())) == ["demo", "extra"]


def test_going_back_swaps_the_last_two_versions(started, phone):
    for number in ("1.0.0", "1.1.0", "1.2.0", "1.2.0"):  # Installing the same one again keeps the one before.
        state = upload(phone, version=number, code=f"# {number}").json()
    assert version(state) == ("1.2.0", "1.1.0")
    code = started.installed / "extra/backend/main.py"
    for now, before in (("1.1.0", "1.2.0"), ("1.2.0", "1.1.0")):
        assert version(phone.post("/api/admin/plugins/extra/back").json()) == (now, before)
        assert code.read_text() == f"# {now}"
    assert sorted(p.name for p in started.installed.iterdir()) == [".previous", "extra"]
    phone.delete("/api/admin/plugins/extra")
    assert not list((started.installed / ".previous").iterdir())
    assert version(upload(phone).json()) == ("0.1.0", None)


def test_a_plugin_that_does_not_load_can_go_back_but_not_return(started, phone):
    for number in ("1.0.0", "1.1.0"):
        upload(phone, version=number)
    (started.installed / "extra/manifest.json").write_text("{oops")
    assert version(phone.post("/api/admin/plugins/extra/back").json()) == ("1.0.0", None)


@pytest.mark.parametrize("name", ["demo", "gone", "extra", ".previous"])
def test_going_back_needs_a_version_before(started, phone, name):
    upload(phone)
    assert phone.post(f"/api/admin/plugins/{name}/back").status_code == 409


@pytest.mark.parametrize("change", [
    {"id": "demo"}, {"api": 99}, {"core": "99.0.0"}, {"core": "latest"}, {"code": None},
    {"extra": [("../escape.js", "")]}, {"extra": [("a/../../escape.js", "")]},
    {"extra": [("other/manifest.json", "{}")]}, {"extra": [(f"f{i}", "") for i in range(501)]},
    {"extra": [("big", bytes(21 * 2**20))]},
])
def test_a_bad_upload_changes_nothing(started, phone, change):
    refused = upload(phone, **change)
    assert refused.status_code == 422 and isinstance(refused.json()["detail"], str)
    assert ids(admin(phone)) == ["demo"]
    assert list(started.installed.iterdir()) == []
    assert not list(started.path.rglob("escape.js"))


def test_an_absolute_path_is_left_out(started, phone):
    assert upload(phone, extra=[("/escape.js", "")]).status_code == 200
    assert not list(started.path.rglob("escape.js")) and not Path("/escape.js").exists()


def test_what_is_not_a_plugin_at_all(phone):
    assert phone.post("/api/admin/plugins", content=b"not a zip").status_code == 422
    assert phone.post("/api/admin/plugins", content=bytes(6 * 2**20)).status_code == 413


def test_removing_a_plugin_cleans_up_after_it(started, phone):
    upload(phone)
    saved(phone, pages=[[EXTRA], [HOME, EXTRA], [], [EXTRA, EXTRA], [HOME]], disabled=["extra"],
          plugin_settings={"extra": {}})
    state = phone.delete("/api/admin/plugins/extra").json()
    assert [[item["plugin"] for item in page] for page in state["pages"]] == [["demo"], [], ["demo"]]
    assert (ids(state), state["disabled"], state["plugin_settings"]) == (["demo"], [], {})
    assert list(started.installed.iterdir()) == []


@pytest.mark.parametrize("name", ["demo", "gone", "..", "%2e%2e", ".previous"])
def test_only_installed_plugins_can_be_removed(started, phone, name):
    assert phone.delete(f"/api/admin/plugins/{name}").status_code in (404, 405)
    assert (started.plugins / "demo/manifest.json").exists() and started.config.parent.exists()


# The store

def listed(client, query=""):
    answer = client.get(f"/api/admin/store{query}")
    assert answer.status_code == 200, answer.text
    return {p["id"]: p["version"] for p in answer.json()}


def test_a_plugin_from_the_store(started, phone):
    code = started.installed / "clock/backend/main.py"
    publish(started, ("clock", "0.1.0"), ("weather", "1.0.0"))
    assert listed(phone, "?refresh=true") == {"clock": "0.1.0", "weather": "1.0.0"}
    assert phone.post("/api/admin/store/clock").json()["installed"] == ["clock"]
    assert code.read_text() == "# clock 0.1.0"
    publish(started, ("clock", "0.2.0"))
    assert listed(phone) == {"clock": "0.1.0", "weather": "1.0.0"}  # Not asked again so soon.
    assert listed(phone, "?refresh=true") == {"clock": "0.2.0"}
    phone.post("/api/admin/store/clock")
    assert code.read_text() == "# clock 0.2.0"
    started.store.unlink()
    assert phone.get("/api/admin/store?refresh=true").status_code == 502
    assert listed(phone) == {"clock": "0.2.0"}
    assert phone.post("/api/admin/store/clock").status_code == 200


def test_broken_store_plugins_are_left_out(started, phone):
    publish(started, ("clock", "0.1.0"), extra=[
        ("plugins-main/broken/manifest.json", "{oops"), ("plugins-main/future/manifest.json", '{"api": 99}'),
        ("plugins-main/clock/tests/manifest.json", "{}"), ("plugins-main/.hidden/manifest.json", "{}"),
        ("plugins-main/empty/manifest.json", json.dumps(manifest("empty"))),
        ("plugins-main/other/manifest.json", json.dumps(manifest("name"))),
    ])
    assert listed(phone, "?refresh=true") == {"clock": "0.1.0"}


def test_what_the_store_cannot_install(started, phone):
    future = {"id": "clock", "name": "Clock", "version": "2.0.0", "core": "99.0.0", "api": 2, "sound": True}
    publish(started, ("demo", "9.0.0"), extra=[("plugins-main/clock/manifest.json", json.dumps(future))])
    offered = {p["id"]: p for p in phone.get("/api/admin/store?refresh=true").json()}
    assert set(offered["clock"]) == {"id", "name", "version", "description", "category", "core", "blocked"}
    assert "99.0.0" in offered["clock"]["blocked"]
    for name in ("gone", "demo", "clock"):
        assert phone.post(f"/api/admin/store/{name}").status_code == 422
    assert not list(started.installed.glob("*"))


def test_an_unreachable_or_unreadable_store(started, phone):
    assert phone.get("/api/admin/store").status_code == 502
    started.store.write_bytes(b"not a zip")
    assert phone.get("/api/admin/store").status_code == 502
    assert started.client().get("/api/admin/store").status_code == 401


def test_without_a_development_folder(board):
    board.plugins = None
    publish(board, ("clock", "0.1.0"))
    board.start()
    phone = board.phone()
    assert phone.post("/api/admin/store/clock").status_code == 200
    assert ids(admin(phone)) == ["clock"]


# Updates

def with_permissions(version, **permissions):
    photo = manifest("photo", name="Photo", version=version, permissions=permissions)
    return [("plugins-main/photo/manifest.json", json.dumps(photo)), ("plugins-main/photo/backend/main.py", "")]


@pytest.fixture
def updatable(board):
    for name in ("clock", "photo", "same"):
        add_plugin(board.installed, name, version="1.0.0")
    board.start()
    blocked = {"id": "same", "name": "same", "version": "1.1.0", "core": "99.0.0"}
    publish(board, ("clock", "1.10.0"), ("other", "1.0.0"), extra=[
        *with_permissions("2.0.0", network=True), ("plugins-main/same/manifest.json", json.dumps(blocked)),
    ])
    return board


def test_updates_of_plugins(updatable):
    phone = updatable.phone()
    assert started_empty(admin(phone)["updates"])
    updates = phone.get("/api/admin/updates?refresh=true").json()
    found = {p["id"]: (p["current"], p["version"], bool(p["blocked"]), p["new_permissions"]) for p in updates["plugins"]}
    assert found == {
        "clock": ("1.0.0", "1.10.0", False, []), "photo": ("1.0.0", "2.0.0", False, ["network"]),
        "same": ("1.0.0", "1.1.0", True, []),
    }
    assert set(updates["plugins"][0]) == {
        "id", "name", "current", "version", "returned", "blocked", "new_permissions"}
    assert updates["checked"] and updates["error"] is None

    updatable.store.unlink()
    failed = phone.get("/api/admin/updates?refresh=true").json()
    assert failed["error"] and failed["checked"] == updates["checked"] and len(failed["plugins"]) == 3


def started_empty(updates):
    """Before the first check that found something."""
    return updates["checked"] is None and updates["plugins"] == [] and updates["core"]["version"] is None


def test_the_screen_updates_all_that_needs_no_decision(updatable):
    phone = updatable.phone()
    updatable.display.get("/api/device/updates?refresh=true")
    updates = updatable.display.post("/api/device/update").json()
    assert [p["id"] for p in updates["plugins"]] == ["photo", "same"] and updates["problems"] == []
    phone.post("/api/admin/plugins/clock/back")
    updates = updatable.display.post("/api/device/update").json()
    clock = next(p for p in updates["plugins"] if p["id"] == "clock")
    assert (clock["current"], clock["returned"]) == ("1.0.0", True)


def test_a_development_folder_is_never_updated(started, phone):
    publish(started)
    offer_core(started)
    core = phone.get("/api/admin/updates?refresh=true").json()["core"]
    assert set(core) == {"current", "managed", "version", "notes", "previous", "returned", "progress"}
    assert (core["managed"], core["version"], core["progress"]) == (False, None, None)
    for path in ("update", "back"):
        assert phone.post(f"/api/admin/core/{path}").status_code == 409
    assert started.calls("systemd-run") == []


def test_restarting(started, phone):
    boot = admin(phone)["boot"]
    for ask in (lambda: phone.post("/api/admin/restart"), lambda: started.display.post("/api/device/restart")):
        pid = started.process.pid
        assert ask().status_code == 204

        def again():
            try:
                now = admin(phone)["boot"]
            except (httpx.TransportError, KeyError):
                return None
            return now if now != boot else None

        boot = until(again)
        assert started.process.poll() is None and started.process.pid == pid
