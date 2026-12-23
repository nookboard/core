import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from conftest import add_plugin
from test_backends import SAY, live, until  # noqa: F401

from nookboard.native.board import Board, times
from nookboard.views import check_view

CORE = Path(__file__).parent.parent
FONTS = Path.home() / ".local/share/nookboard/fonts"
WAIT = "sys.stdin.read()\n"


def add_view_plugin(root, name, code, **overrides):
    settings = {"type": "object", "properties": {"label": {"type": "string", "default": "x"}}}
    add_plugin(root, name, code, **{"widgets": [{"id": "main", "name": "Main", "settings": settings}]} | overrides)


def placed(label, plugin="live"):
    return {"plugin": plugin, "widget": "main", "settings": {"label": label}}


def native(live):  # noqa: F811
    return live.board.display.get("/api/display/state").json()["pages"]


def values(live):  # noqa: F811
    return [[item["view"]["value"] if "view" in item else None for item in page] for page in native(live)]


needs_bwrap = pytest.mark.skipif(not shutil.which("bwrap"), reason="needs bubblewrap")


@needs_bwrap
def test_each_widget_gets_its_own_view(live):  # noqa: F811
    code = SAY + "for i, w in enumerate(start['widgets']): show(i, text(w['settings']['label']))\n" + WAIT
    add_view_plugin(live.board.plugins, "live", code)
    with live:
        until(lambda: values(live) == [["x"]])
        live.save(pages=[[placed("a"), placed("b")], [placed("", "gone")], [placed("c")]])
        until(lambda: values(live) == [["a", "b"], [None], ["c"]])
        live.save(pages=[[placed("c")], [placed("a")]])
        assert None in sum(values(live), []) or values(live) == [["c"], ["a"]]  # Never in the wrong place.
        until(lambda: values(live) == [["c"], ["a"]])
        live.save(disabled=["live"])
        assert native(live) == []


@needs_bwrap
def test_a_bad_view_keeps_the_last_good_one(live):  # noqa: F811
    code = SAY + "show(0, text('good'))\nshow(0, text('bad') | {'size': -1})\n" + WAIT
    add_view_plugin(live.board.plugins, "live", code)
    with live:
        until(lambda: "size" in (live.backend().error or ""))
        assert live.backend().status == "error"
        item = native(live)[0][0]
        assert item["view"]["value"] == "good" and item["stale"] is True


@needs_bwrap
def test_a_view_for_no_widget_is_an_error(live):  # noqa: F811
    add_view_plugin(live.board.plugins, "live", SAY + "show(1, text('x'))\n" + WAIT)
    with live:
        until(lambda: live.backend().status == "error")
        assert "1번 위젯" in native(live)[0][0]["message"]


@needs_bwrap
@pytest.mark.parametrize("system", [False, True])
def test_only_the_system_permission_shows_sys(live, system):  # noqa: F811
    code = SAY + "show(0, text(str(os.path.exists('/sys/class'))))\n" + WAIT
    add_view_plugin(live.board.plugins, "live", code, permissions={"system": system})
    with live:
        until(lambda: values(live)[0] == [str(system)])


@pytest.mark.parametrize("change", [
    {"backend": None}, {"backend": {"runtime": "ruby", "entry": "main.py"}}, {"permissions": {"root": True}},
    {"widgets": [{"id": "main", "name": "Main", "module": "main.js"}]}, {"api": 0}, {"api": 2},
])
def test_wrong_manifests_are_reported(board, change):
    add_view_plugin(board.plugins, "live", "", **change)
    board.start()
    assert "live" in board.phone().get("/api/admin/state").json()["plugin_errors"]


def answer(*pages, loop=True, show=None):
    return json.dumps({"boot": "a", "paired": True, "pairing": None, "loop": loop, "night": {}, "pages": pages, "show": show}).encode()


CLOCK = {"view": check_view({"type": "column", "children": [{"type": "text", "time": "HH:mm", "size": 5}]})}


def test_board_draws_only_what_changed():
    board, noon = Board(), datetime(2026, 1, 1, 12, 0, 1)
    assert board.outdated(noon) and not board.outdated(noon)
    board.receive(answer([CLOCK], [{"message": "x"}]))
    assert board.outdated(noon)
    board.receive(answer([CLOCK], [{"message": "x"}]))
    assert not board.outdated(noon.replace(second=59))
    assert board.outdated(noon.replace(minute=1))
    board.receive(None)
    assert board.offline and board.items == [CLOCK] and board.outdated(noon.replace(minute=1))
    board.receive(answer([CLOCK], [{"message": "x"}]))
    assert not board.offline and board.outdated(noon.replace(minute=1))


def test_board_turns_pages():
    board = Board()
    board.turn(1)
    assert board.items == [{"message": "서버에 연결하는 중"}]
    pages = [[{"message": str(i)}] for i in range(3)]
    board.receive(answer(*pages))
    board.turn(-1)
    assert board.page == 2
    board.turn(1)
    assert board.page == 0
    board.receive(answer(*pages, loop=False))
    board.turn(-1)
    assert board.page == 0
    board.turn(1), board.turn(1), board.turn(1)
    assert board.page == 2
    board.receive(answer(pages[0]))
    assert board.items == pages[0]
    board.receive(answer())
    assert "표시할 위젯이 없습니다" in board.items[0]["message"]


def test_the_admin_page_turns_the_board_once():
    pages = [[{"message": str(i)}] for i in range(3)]
    old, new = {"id": "a", "page": 2}, {"id": "b", "page": 1}
    board = Board()
    board.receive(answer(*pages, show=old))
    assert board.page == 0  # Asked before this display started.
    board.receive(answer(*pages, show=new))
    assert board.page == 1
    board.turn(1)
    board.receive(answer(*pages, loop=False, show=new))
    assert board.page == 2
    board.receive(answer(pages[0], show={"id": "c", "page": 2}))
    assert board.items == pages[0]


def test_time_zone_of_a_text():
    node = check_view({"type": "text", "time": "HH", "zone": "Asia/Seoul", "size": 5})
    assert times(node, datetime.fromisoformat("2026-01-01T00:00+00:00")) == ["09"]


DRAW = """
import sys, json
from datetime import datetime
from pathlib import Path
import cairo
from nookboard.native import painter
painter.use_fonts(Path(sys.argv[1]), Path(sys.argv[2]))
def draw(*items):
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 480, 320)
    painter.draw_page(cairo.Context(surface), items, 480, 320, datetime(2026, 1, 1))
    data, stride = bytes(surface.get_data()), surface.get_stride()
    return lambda x, y: data[y * stride + x * 4 : y * stride + x * 4 + 3][::-1].hex()
views = json.load(sys.stdin)
red = {"view": views["red"]}
def rows(name, left, right):
    at = draw({"view": views[name]})
    return [y for y in range(320) if any(at(x, y) > "808080" for x in range(left, right))]
every, broken = draw({"view": views["every"]}), draw({"view": {"type": "row"}}, red)
print(json.dumps({
    "missing": painter.missing_fonts(), "one": draw(red)(240, 160),
    "two": [draw(red, {"message": "x"})(x, 5) for x in (120, 360)],
    "stale": draw(red | {"stale": True})(240, 160),
    "broken": [broken(x, 160) for x in (120, 360)],
    "wrapped": rows("wrapped", 0, 480) == rows("lines", 0, 480),
    "bottoms": [rows("baseline", *part)[-1] for part in ((0, 240), (240, 480))],
    "drawn": len({every(x, y) for x in range(0, 480, 4) for y in range(0, 320, 4)}) > 5,
}))
"""


def can_draw():
    code = "import cairo, gi; gi.require_foreign('cairo'); gi.require_version('PangoCairo', '1.0')"
    done = subprocess.run(["/usr/bin/python3", "-c", code], capture_output=True)
    return done.returncode == 0 and any(FONTS.glob("*.ttf"))


@pytest.mark.skipif(not can_draw(), reason="needs python3-gi-cairo and the fonts from deploy/native.sh")
def test_painter(tmp_path):
    glyphs = {c: "101 010 101 010 101 010 101" for c in "0123456789:"}
    every = [
        {"type": "text", "value": "가나다 abc", "size": 6, "font": font} for font in ("body", "serif", "display")
    ] + [
        {"type": "text", "value": "긴 글 " * 80, "size": 4, "wrap": True, "spacing": 0.1, "align": "right"},
        {"type": "text", "value": "긴 글 " * 80, "size": 4},
        {"type": "text", "value": "", "size": 4},
        {"type": "dots", "time": "HH:mm", "glyphs": glyphs, "accent_at": [2, 30], "accent": "#f00"},
        {"type": "icon", "size": 9, "paths": [{"d": "M2 2h5v5a4 4 0 1 1 0 0A4 4 0 0 1 12 12a.1.1 0 0 0 9 9zl1 1"}]},
        {"type": "bar", "value": 0.5, "h": 3, "segment": 0.5, "radius": 50},
        {"type": "bar", "value": 0, "h": 3},
        {"type": "stack", "h": 5, "children": [{"type": "row", "h": 1, "w": 200, "bg": "#fff", "at": [1, 0.5]}]},
        {"type": "row", "h": 5, "radius": 9, "shadow": True, "pad": 50,
         "bg": {"stops": [[0, "#f00"], [1, "#0000ff80"]], "angle": 45}},
        {"type": "row", "children": [], "justify": "evenly", "grow": 1},
    ]
    # Wide enough for "지역의 위", but Korean words stay whole.
    def narrow(*children):
        texts = [{"type": "text", "size": 10, **child} for child in children]
        return check_view({"type": "row", "children": [{"type": "column", "w": 45, "children": texts}]})

    ones = [{"type": "text", "value": "1", "size": size, "w": 50} for size in (40, 10)]
    views = {
        "wrapped": narrow({"value": "지역의 위도와", "wrap": True}),
        "lines": narrow({"value": "지역의"}, {"value": "위도와"}),
        "baseline": check_view({"type": "row", "align": "baseline", "children": ones}),
        "red": check_view({"type": "row", "bg": "#ff0000"}),
        "every": check_view({"type": "column", "children": every, "justify": "between"}),
    }
    done = subprocess.run(
        ["/usr/bin/python3", "-B", "-c", DRAW, FONTS, tmp_path], input=json.dumps(views), text=True,
        capture_output=True, cwd=CORE, env=os.environ, timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert done.stderr.count("could not be drawn") == 1, done.stderr  # Only the one broken on purpose.
    drawn = json.loads(done.stdout)
    assert drawn["missing"] == []
    assert drawn["one"] == "ff0000" and drawn["two"] == ["ff0000", "101418"]
    assert drawn["stale"] not in ("ff0000", "101418")
    assert drawn["broken"] == ["101418", "ff0000"]
    assert drawn["wrapped"]
    assert abs(drawn["bottoms"][0] - drawn["bottoms"][1]) <= 1
    assert drawn["drawn"]
