import json

import pytest
from conftest import add_plugin


def test_default_pages_show_installed_widgets(board):
    assert "불러오는 중" in board.pages()[0][0]["message"]
    assert board.started()["widgets"] == [{"widget": "main", "columns": 1, "settings": {"size": 3}}]


def test_configured_settings_override_defaults(board):
    board.config.write_text(json.dumps({"pages": [[{"plugin": "demo", "widget": "main", "settings": {"size": 9}}]]}))
    assert board.size() == 9


def test_missing_plugin_is_reported_in_place(board):
    board.config.write_text(json.dumps({"pages": [[{"plugin": "gone", "widget": "main"}]]}))
    board.start()
    assert "gone/main" in board.pages()[0][0]["message"]


@pytest.mark.parametrize("bad", [
    {"api": 99},
    {"api": 0},
    {"code": None},
    {"id": "other"},
    {"widgets": []},
    {"widgets": [{"id": "main", "name": "Main", "settings": {"type": "nonsense"}}]},
])
def test_broken_plugin_does_not_block_others(board, bad):
    add_plugin(board.plugins, "bad", **bad)
    board.start()
    state = board.phone().get("/api/admin/state").json()
    assert [p["id"] for p in state["plugins"]] == ["demo"]
    assert list(state["plugin_errors"]) == ["bad"]


def test_plugin_files_are_not_served(board):
    phone = board.phone()
    for path in ("/plugins/demo/manifest.json", "/plugins/demo/backend/main.py", "/static/../../plugins/demo/manifest.json"):
        assert phone.get(path).status_code == 404
