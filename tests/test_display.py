"""Which page the Pi's own screen shows, seen and changed from the admin page."""

import pytest

from nookboard import app

HOME = {"plugin": "demo", "widget": "main"}
GONE = {"plugin": "off", "widget": "main"}


@pytest.fixture
def phone(board):
    """The second and third of the four saved pages do not reach the display."""
    phone = board.phone()
    save(phone, pages=[[HOME], [], [GONE], [HOME, GONE]], disabled=["off"])
    return phone


def save(phone, **changes):
    state = phone.get("/api/admin/state").json()
    keys = ("revision", "pages", "loop", "disabled", "plugin_settings", "screen", "night")
    done = phone.put("/api/admin/config", json={key: state[key] for key in keys} | changes)
    assert done.status_code == 200, done.text


def ask(board, page, dark=False):
    return board.display.get("/api/display/state", params={"page": page, "dark": dark}).json()["show"]


def show(phone, page, revision=None):
    revision = revision or phone.get("/api/admin/state").json()["revision"]
    return phone.post("/api/admin/display", json={"revision": revision, "page": page})


def test_pages_are_counted_as_in_the_saved_settings(board, phone):
    assert ask(board, 0) is None
    assert show(phone, 3).status_code == 204
    wanted = ask(board, 0)
    assert wanted["page"] == 1
    ask(board, 1, dark=True)
    seen = phone.get("/api/admin/display").json()
    assert (seen["online"], seen["page"], seen["dark"]) == (True, 3, True)
    assert show(phone, 3).status_code == 204
    assert ask(board, 1)["id"] != wanted["id"]  # Asking again counts, as someone may have swiped since.


def test_refuses_what_cannot_be_shown(board, phone):
    ask(board, 0)
    assert [show(phone, page).status_code for page in (1, 2, 4)] == [422] * 3
    assert show(phone, 0, "old").status_code == 409
    assert ask(board, 0) is None


def test_a_silent_screen_is_offline(board, phone, monkeypatch):
    assert show(phone, 0).status_code == 503
    ask(board, 0)
    now = app.time.monotonic()
    monkeypatch.setattr(app.time, "monotonic", lambda: now + app.SILENT + 1)
    assert phone.get("/api/admin/display").json()["online"] is False
    assert show(phone, 0).status_code == 503


def test_a_page_that_is_gone_is_not_reported(board, phone):
    ask(board, 7)
    assert phone.get("/api/admin/display").json()["page"] is None


def test_only_paired_devices_turn_pages(board):
    for client in (board.remote(), board.display):
        assert client.post("/api/admin/display", json={"revision": "", "page": 0}).status_code == 401
