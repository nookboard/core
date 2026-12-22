import json

import pytest
from conftest import add_plugin


def test_default_layout_shows_installed_widgets(board):
    item = board.pages()[0][0]
    assert item["settings"] == {"size": 3}
    assert board.display.get(item["module"]).status_code == 200


def test_configured_settings_override_defaults(board):
    board.config.write_text(json.dumps({"pages": [[{"plugin": "demo", "widget": "main", "settings": {"size": 9}}]]}))
    board.start()
    assert board.pages()[0][0]["settings"] == {"size": 9}


def test_missing_plugin_is_reported_in_place(board):
    board.config.write_text(json.dumps({"pages": [[{"plugin": "gone", "widget": "main"}]]}))
    board.start()
    assert board.pages()[0][0]["error"] == "not available"


@pytest.mark.parametrize("bad", [
    {"api": 99},
    {"id": "other"},
    {"widgets": []},
    {"widgets": [{"id": "main", "name": "Main", "module": "main.js", "settings": {"type": "nonsense"}}]},
])
def test_broken_plugin_does_not_block_others(board, bad):
    add_plugin(board.plugins, "bad", **bad)
    board.start()
    state = board.phone().get("/api/admin/state").json()
    assert [p["id"] for p in state["plugins"]] == ["demo"]
    assert list(state["plugin_errors"]) == ["bad"]


def test_only_ui_files_are_served(board):
    assert board.display.get("/plugins/demo/manifest.json").status_code == 404
    assert board.display.get("/plugins/demo/%2e%2e/manifest.json").status_code == 404
