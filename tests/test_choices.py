import json

import pytest
from conftest import add_plugin
from test_admin import save

STOPS = [{"const": "1", "title": "교보생명", "description": "다음 신시장"}]


def search_plugin(board, stops=STOPS, **spec):
    settings = {"type": "object", "properties": {
        "stop": {"type": "string", "format": "search", "choices": "stops.json", "default": ""} | spec,
    }}
    add_plugin(board.plugins, "bus", widgets=[{"id": "main", "name": "Main", "settings": settings}])
    if stops is not None:
        (board.plugins / "bus" / "stops.json").write_text(json.dumps(stops))
    board.start()


def test_choices_are_sent_to_paired_devices_only(board):
    search_plugin(board)
    assert board.phone().get("/api/admin/plugins/bus/choices/stops.json").json() == STOPS
    assert board.remote().get("/api/admin/plugins/bus/choices/stops.json").status_code == 401


def test_only_files_named_as_choices_are_sent(board):
    search_plugin(board)
    phone = board.phone()
    for path in ("bus/choices/manifest.json", "bus/choices/..%2Fdemo%2Fmanifest.json", "demo/choices/stops.json",
                 "none/choices/stops.json"):
        assert phone.get(f"/api/admin/plugins/{path}").status_code == 404


def test_any_text_can_be_saved(board):
    search_plugin(board)
    page = [{"plugin": "bus", "widget": "main", "settings": {"stop": "not listed"}}]
    assert save(board.phone(), pages=[page]).status_code == 200
    assert board.started("bus")["widgets"][0]["settings"] == {"stop": "not listed"}


@pytest.mark.parametrize("spec", [
    {"choices": "../stops.json"}, {"choices": "/etc/passwd"}, {"choices": None}, {"type": "integer"},
])
def test_wrong_choices_are_reported(board, spec):
    search_plugin(board, **spec)
    assert "as choices" in board.phone().get("/api/admin/state").json()["plugin_errors"]["bus"]


def test_missing_choices_are_reported(board):
    search_plugin(board, stops=None)
    assert "missing stops.json" in board.phone().get("/api/admin/state").json()["plugin_errors"]["bus"]
