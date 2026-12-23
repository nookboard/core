import sys

import pytest
from conftest import add_plugin
from test_admin import save

from nookboard.backends import SDK
from nookboard.sdk.nookboard_themes import THEMES


def theme_plugin(board, **spec):
    settings = {"type": "object", "properties": {"look": {"type": "string", "format": "theme"} | spec}}
    add_plugin(board.plugins, "themed", widgets=[{"id": "main", "name": "Main", "settings": settings}])
    board.start()


def test_theme_setting_becomes_a_choice(board):
    theme_plugin(board)
    phone = board.phone()
    plugins = phone.get("/api/admin/state").json()["plugins"]
    widget = next(p for p in plugins if p["id"] == "themed")["widgets"][0]
    assert {c["const"]: c["title"] for c in widget["settings"]["properties"]["look"]["oneOf"]} == THEMES

    def choose(**settings):
        return save(phone, pages=[[{"plugin": "themed", "widget": "main", "settings": settings}]]).status_code

    assert choose() == 200
    assert board.started("themed")["widgets"][0]["settings"] == {"look": "plain"}
    assert choose(look="pixel") == 200
    assert board.started("themed")["widgets"][0]["settings"] == {"look": "pixel"}
    assert choose(look="neon") == 422


def test_unknown_default_theme_is_reported(board):
    theme_plugin(board, default="neon")
    assert "unknown theme" in board.phone().get("/api/admin/state").json()["plugin_errors"]["themed"]


def test_backends_know_how_many_widgets_share_a_page(board):
    theme_plugin(board)
    phone, item = board.phone(), {"plugin": "themed", "widget": "main"}
    demo = {"plugin": "demo", "widget": "main"}
    assert save(phone, pages=[[item, demo], [item], [item, item, demo]]).status_code == 200
    assert [widget["columns"] for widget in board.started("themed")["widgets"]] == [2, 1, 3, 3]
    # A disabled plugin leaves its place to the others.
    assert save(phone, pages=[[item, demo]], disabled=["demo"]).status_code == 200
    assert [widget["columns"] for widget in board.started("themed")["widgets"]] == [1]


@pytest.mark.parametrize("name", THEMES)
def test_every_theme_can_be_loaded(monkeypatch, name):
    monkeypatch.syspath_prepend(SDK)
    for module in [module for module in sys.modules if module.startswith("nookboard_")]:
        monkeypatch.delitem(sys.modules, module)
    import nookboard_themes

    assert nookboard_themes.get(name).page()["type"] == "stack"
    with pytest.raises(ValueError):
        nookboard_themes.get("neon")
