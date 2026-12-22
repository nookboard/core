import io
import json
import zipfile

import pytest
from conftest import add_plugin


def pack(tmp_path, name="extra", prefix="", extra=(), **overrides):
    add_plugin(tmp_path / "source", name, **overrides)
    folder = tmp_path / "source" / name
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for file in folder.rglob("*"):
            if file.is_file():
                archive.write(file, prefix + str(file.relative_to(folder)))
        for path, text in extra:
            archive.writestr(path, text)
    for file in sorted(folder.rglob("*"), reverse=True):
        file.unlink() if file.is_file() else file.rmdir()
    folder.rmdir()
    return data.getvalue()


def ids(state):
    return [p["id"] for p in state["plugins"]]


@pytest.mark.parametrize("prefix", ["", "extra/", "repo-main/extra/"])
def test_installed_plugin_works_without_a_restart(board, tmp_path, prefix):
    phone = board.phone()
    state = phone.post("/api/admin/plugins", content=pack(tmp_path, prefix=prefix)).json()
    assert ids(state) == ["demo", "extra"]
    assert state["installed"] == ["extra"]
    assert (board.installed / "extra/backend/main.py").is_file()
    assert len(board.pages()) == 2
    board.start()
    assert ids(board.phone().get("/api/admin/state").json()) == ["demo", "extra"]


def test_installing_again_updates(board, tmp_path):
    phone = board.phone()
    phone.post("/api/admin/plugins", content=pack(tmp_path))
    state = phone.post("/api/admin/plugins", content=pack(tmp_path, version="0.2.0")).json()
    assert [p["version"] for p in state["plugins"]] == ["0.1.0", "0.2.0"]
    assert [p.name for p in board.installed.iterdir()] == ["extra"]


@pytest.mark.parametrize("change", [
    {"name": "demo"},
    {"api": 99},
    {"api": 0},
    {"core": "99.0.0"},
    {"core": "latest"},
    {"code": None},
    {"extra": [("../escape.js", "")]},
    {"extra": [("other/manifest.json", "{}")]},
])
def test_bad_upload_changes_nothing(board, tmp_path, change):
    phone = board.phone()
    assert phone.post("/api/admin/plugins", content=pack(tmp_path, **change)).status_code == 422
    assert phone.post("/api/admin/plugins", content=b"not a zip").status_code == 422
    assert ids(phone.get("/api/admin/state").json()) == ["demo"]
    assert list(board.installed.iterdir()) == []


@pytest.mark.parametrize("core", ["0.1.10", "0.2.0"])
def test_plugin_for_this_or_an_older_core_is_installed(board, tmp_path, monkeypatch, core):
    monkeypatch.setattr("nookboard.plugins.__version__", "0.2.0")
    assert board.phone().post("/api/admin/plugins", content=pack(tmp_path, core=core)).status_code == 200


def test_versions_are_compared_as_numbers(board, tmp_path, monkeypatch):
    monkeypatch.setattr("nookboard.plugins.__version__", "0.10.0")
    assert board.phone().post("/api/admin/plugins", content=pack(tmp_path, core="0.9.0")).status_code == 200


def test_oversized_upload_is_refused(board):
    assert board.phone().post("/api/admin/plugins", content=bytes(6 * 2**20)).status_code == 413


def test_removing_a_plugin_cleans_up_its_widgets_and_settings(board, tmp_path):
    phone = board.phone()
    state = phone.post("/api/admin/plugins", content=pack(tmp_path)).json()
    body = {
        "revision": state["revision"], "loop": True, "disabled": ["extra"], "screen": None, "plugin_settings": {"extra": {}},
        "pages": [[{"plugin": "demo", "widget": "main"}, {"plugin": "extra", "widget": "main"}]],
    }
    assert phone.put("/api/admin/config", json=body).status_code == 200
    state = phone.delete("/api/admin/plugins/extra").json()
    assert ids(state) == ["demo"]
    assert "extra" not in json.dumps([state["pages"], state["disabled"], state["plugin_settings"]])
    assert list(board.installed.iterdir()) == []


@pytest.mark.parametrize("name", ["demo", "gone", "..", "%2e%2e"])
def test_only_installed_plugins_can_be_removed(board, name):
    assert board.phone().delete(f"/api/admin/plugins/{name}").status_code in (404, 405)
    assert (board.plugins / "demo" / "manifest.json").exists()
