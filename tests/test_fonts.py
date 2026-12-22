import re

from conftest import add_plugin

from nookboard.app import STATIC
from nookboard.fonts import FONTS as CHOICES

FONTS = STATIC / "fonts"
FILES = re.findall(r'url\("([^"]+)"\)', (FONTS / "fonts.css").read_text())


def test_every_font_is_served_to_the_sandboxed_preview(board):
    assert FILES
    for name in FILES:
        response = board.remote().get(f"/static/fonts/{name}")
        assert response.status_code == 200, name
        assert response.content[:4] == b"wOF2", name
        assert response.headers["access-control-allow-origin"] == "*"


def test_no_font_file_is_unused():
    assert {p.name for p in FONTS.glob("*.woff2")} == set(FILES)


def test_display_loads_the_fonts(board):
    assert "/static/fonts/fonts.css" in board.display.get("/display").text


def test_every_choice_has_a_variable():
    variables = re.findall(r"--nb-font-([a-z]+):", (FONTS / "fonts.css").read_text())
    assert set(variables) == set(CHOICES)


def font_plugin(board, **spec):
    settings = {"type": "object", "properties": {"title": {"type": "string", "format": "font"} | spec}}
    add_plugin(board.plugins, "fonts", widgets=[
        {"id": "main", "name": "Main", "module": "main.js", "settings": settings},
    ])
    board.start()


def test_font_setting_becomes_a_choice(board):
    font_plugin(board)
    phone = board.phone()
    state = phone.get("/api/admin/state").json()
    widget = next(p for p in state["plugins"] if p["id"] == "fonts")["widgets"][0]
    assert [c["const"] for c in widget["settings"]["properties"]["title"]["oneOf"]] == list(CHOICES)

    def save(font):
        page = [{"plugin": "fonts", "widget": "main", "settings": {"title": font} if font else {}}]
        body = {"pages": [page], "disabled": [], "plugin_settings": {}}
        return phone.post("/api/admin/preview", json=body)

    assert save(None).json()[0][0]["settings"] == {"title": "body"}
    assert save("mono").json()[0][0]["settings"] == {"title": "mono"}
    assert save("Comic Sans").status_code == 422


def test_unknown_default_font_is_reported(board):
    font_plugin(board, default="Comic Sans")
    assert "unknown font" in board.phone().get("/api/admin/state").json()["plugin_errors"]["fonts"]
