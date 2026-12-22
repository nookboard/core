from conftest import add_plugin
from test_admin import save

from nookboard.app import STATIC
from nookboard.fonts import FAMILIES, FONTS


def test_every_font_can_be_drawn():
    assert set(FAMILIES) == set(FONTS)
    files = list((STATIC / "fonts").glob("*.woff2"))
    assert files and all(file.read_bytes()[:4] == b"wOF2" for file in files)


def font_plugin(board, **spec):
    settings = {"type": "object", "properties": {"title": {"type": "string", "format": "font"} | spec}}
    add_plugin(board.plugins, "fonts", widgets=[
        {"id": "main", "name": "Main", "settings": settings},
    ])
    board.start()


def test_font_setting_becomes_a_choice(board):
    font_plugin(board)
    phone = board.phone()
    state = phone.get("/api/admin/state").json()
    widget = next(p for p in state["plugins"] if p["id"] == "fonts")["widgets"][0]
    assert [c["const"] for c in widget["settings"]["properties"]["title"]["oneOf"]] == list(FONTS)

    def choose(**settings):
        return save(phone, pages=[[{"plugin": "fonts", "widget": "main", "settings": settings}]]).status_code

    assert choose() == 200
    assert board.started("fonts")["widgets"][0]["settings"] == {"title": "body"}
    assert choose(title="mono") == 200
    assert board.started("fonts")["widgets"][0]["settings"] == {"title": "mono"}
    assert choose(title="Comic Sans") == 422


def test_unknown_default_font_is_reported(board):
    font_plugin(board, default="Comic Sans")
    assert "unknown font" in board.phone().get("/api/admin/state").json()["plugin_errors"]["fonts"]
