import struct

import pytest
from test_backends import SAY, live, processes, until  # noqa: F401
from test_native import WAIT, add_view_plugin, can_draw, needs_bwrap, placed

from nookboard import preview

ECHO = SAY + "for i, w in enumerate(start['widgets']): show(i, text(w['settings']['label']))\n" + WAIT
# Answers with what it was asked to draw instead of a picture.
FAKE = """
import sys
for line in sys.stdin.buffer:
    sys.stdout.buffer.write(len(line).to_bytes(4) + line)
    sys.stdout.buffer.flush()
"""


@pytest.fixture
def echo(live, monkeypatch):  # noqa: F811
    monkeypatch.setattr(preview, "DRAW", ("/usr/bin/python3", "-c", FAKE))
    add_view_plugin(live.board.plugins, "live", ECHO)
    with live:
        live.save(pages=[[placed("saved")]])
        until(lambda: live.backend().views)
        yield live


def draft(*pages, page=0, **more):
    return {"pages": pages, "disabled": [], "plugin_settings": {}, "page": page, "width": 480, "height": 320} | more


def picture(client, body):
    """Ask like the admin page: again as long as the plugin has not drawn anything."""
    def ask():
        response = client.post("/api/admin/picture", json=body)
        return response if response.status_code != 204 else None

    return until(ask)


def drawn(client, *pages, **more):
    response = picture(client, draft(*pages, **more))
    assert response.status_code == 200, response.text
    return [item["view"]["value"] if "view" in item else item["message"] for item in response.json()["items"]]


@needs_bwrap
def test_draft_runs_next_to_the_saved_settings(echo):
    launch = echo.backend().launch
    assert drawn(echo.phone, [placed("saved")]) == ["saved"]
    assert echo.count() == 1  # Nothing changed, so nothing runs twice.
    assert drawn(echo.phone, [placed("new"), placed("b")]) == ["new", "b"]
    assert echo.count() == 2
    assert echo.backend().launch is launch and echo.backend().views[0]["value"] == "saved"
    echo.save(pages=[[placed("new"), placed("b")]])
    assert drawn(echo.phone, [placed("new"), placed("b")])
    until(lambda: echo.count() == 1)


@needs_bwrap
def test_pages_are_counted_like_on_the_display(echo):
    pages = [placed("a")], [], [placed("b")]
    assert drawn(echo.phone, *pages, page=1) == ["b"]
    assert drawn(echo.phone, *pages, page=9) == ["b"]
    assert "두 번 터치" in drawn(echo.phone, *pages, disabled=["live"])[0]


@needs_bwrap
def test_drafts_end_when_nobody_looks(echo, monkeypatch):
    monkeypatch.setattr(preview, "IDLE", 0.3)
    assert drawn(echo.phone, [placed("new")]) == ["new"]
    until(lambda: echo.count() == 1)
    assert drawn(echo.phone, [placed("new")]) == ["new"]


@needs_bwrap
def test_two_people_do_not_restart_each_others_plugins(echo, monkeypatch):
    other = echo.board.remote("192.168.0.10")
    other.portal = echo.phone.portal
    assert other.post("/api/pair", json={"code": echo.board.code(), "name": "b"}).status_code == 204
    assert drawn(echo.phone, [placed("one")]) == ["one"]
    assert picture(other, draft([placed("two")])).status_code == 503
    assert drawn(other, [placed("one")]) == ["one"]
    monkeypatch.setattr(preview, "HELD", 0)
    assert drawn(echo.phone, [placed("two")]) == ["two"]


@needs_bwrap
def test_wrong_requests(echo):
    ask = echo.phone.post
    bad = placed("") | {"settings": {"label": 5}}
    assert ask("/api/admin/picture", json=draft([bad])).status_code == 422
    assert ask("/api/admin/picture", json=draft([placed("a")], width=99999)).status_code == 422
    stranger = echo.board.remote("192.168.0.11")
    assert stranger.post("/api/admin/picture", json=draft([placed("a")])).status_code == 401


@needs_bwrap
def test_a_broken_renderer_is_reported_and_replaced(echo, monkeypatch):
    working = preview.DRAW
    monkeypatch.setattr(preview, "DRAW", ("/usr/bin/false",))
    response = picture(echo.phone, draft([placed("saved")]))
    assert response.status_code == 503 and "글꼴" in response.json()["detail"]
    monkeypatch.setattr(preview, "DRAW", working)
    assert drawn(echo.phone, [placed("saved")]) == ["saved"]


@needs_bwrap
@pytest.mark.skipif(not can_draw(), reason="needs python3-gi-cairo and the fonts from deploy/native.sh")
def test_the_real_renderer_makes_pictures(live):  # noqa: F811
    add_view_plugin(live.board.plugins, "live", ECHO)
    with live:
        for size in ((480, 320), (320, 480)):
            body = draft([placed("a")], width=size[0], height=size[1])
            png = picture(live.phone, body).content
            assert png.startswith(b"\x89PNG") and struct.unpack(">II", png[16:24]) == size
    assert not processes(live.board.path)
