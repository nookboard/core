import json
import sys

import pytest
from conftest import SETTINGS, add_plugin
from test_preview import FAKE
from test_store import publish

from nookboard import preview
from nookboard.samples import MAX_SIZE, find_sample

PATH = "/api/admin/samples"


def text(value):
    return {"type": "text", "value": value, "size": 5}


def samples(value, theme="plain", now="2026-12-24T09:41:00"):
    return json.dumps({"now": now, "views": {"main": {theme: text(value)}}})


@pytest.fixture
def phone(board, monkeypatch):
    """A paired device, with a painter that answers with what it was asked to draw."""
    monkeypatch.setattr(preview, "DRAW", (sys.executable, "-c", FAKE))
    phone = board.phone()
    with phone:
        yield phone


def test_a_plugin_in_the_store_is_shown_before_it_is_installed(board, phone):
    publish(board, ("clock", "0.1.0"), extra=[("plugins-main/clock/samples.json", samples("in the store"))])
    assert phone.get(f"{PATH}/clock/main/plain").status_code == 404  # The store was not opened yet.
    phone.get("/api/admin/store")
    asked = phone.get(f"{PATH}/clock/main/plain").json()
    assert asked["items"][0]["view"]["value"] == "in the store"
    assert asked["now"] == "2026-12-24T09:41:00"


def test_an_installed_plugin_shows_its_own_samples(board, phone):
    (board.plugins / "demo/samples.json").write_text(samples("installed"))
    publish(board, ("demo", "9.0.0"), extra=[("plugins-main/demo/samples.json", samples("newer"))])
    phone.get("/api/admin/store")
    assert phone.get(f"{PATH}/demo/main/plain").json()["items"][0]["view"]["value"] == "installed"


def test_an_unchanged_sample_is_neither_sent_nor_drawn_again(board, phone, monkeypatch):
    path = board.plugins / "demo/samples.json"
    path.write_text(samples("one"))
    first = phone.get(f"{PATH}/demo/main/plain")
    monkeypatch.setattr(preview.Preview, "draw", None)
    assert phone.get(f"{PATH}/demo/main/plain").content == first.content
    again = phone.get(f"{PATH}/demo/main/plain", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and not again.content
    path.write_text(samples("two"))
    monkeypatch.undo()
    monkeypatch.setattr(preview, "DRAW", (sys.executable, "-c", FAKE))
    changed = phone.get(f"{PATH}/demo/main/plain", headers={"If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200


@pytest.mark.parametrize("path", ["demo/main/pixel", "demo/other/plain", "gone/main/plain"])
def test_missing_samples(board, phone, path):
    (board.plugins / "demo/samples.json").write_text(samples("x"))
    assert phone.get(f"{PATH}/{path}").status_code == 404


@pytest.mark.parametrize("data", [
    None, b"{oops", b"{}", b"[]", b"\xff",
    samples("x", now="yesterday").encode(),
    json.dumps({"now": "2026-12-24T09:41:00", "views": {"main": {"plain": {"type": "nothing"}}}}).encode(),
    samples("x").encode() + b" " * MAX_SIZE,
])
def test_broken_samples_only_mean_no_picture(data):
    assert find_sample(data, "main", "plain") is None


def test_a_broken_painter_is_reported(board, phone, monkeypatch):
    (board.plugins / "demo/samples.json").write_text(samples("x"))
    monkeypatch.setattr(preview, "DRAW", ("/usr/bin/false",))
    assert phone.get(f"{PATH}/demo/main/plain").status_code == 503


def test_strangers_see_no_samples(board):
    (board.plugins / "demo/samples.json").write_text(samples("x"))
    assert board.remote("192.168.0.11").get(f"{PATH}/demo/main/plain").status_code == 401


def test_the_store_tells_how_to_present_a_plugin(board):
    store = {"headline": "One look", "color": "#ff7a5c", "theme": "poster", "credit": "Someone"}
    manifest = {
        "api": 1, "id": "new", "name": "New", "version": "1.0.0", "category": "time", "store": store,
        "backend": {"runtime": "python", "entry": "main.py"}, "widgets": [{"id": "main", "name": "Main", "settings": SETTINGS}],
    }
    later = manifest | {"id": "later", "core": "99.0.0", "store": {"unknown": 1}, "category": "home"}
    files = [("plugins-main/new/backend/main.py", ""), ("plugins-main/new/manifest.json", json.dumps(manifest)),
             ("plugins-main/later/manifest.json", json.dumps(later))]
    publish(board, ("old", "0.1.0"), extra=files)
    found = {p["id"]: p for p in board.phone().get("/api/admin/store").json()}
    assert found["new"]["store"] == store and found["new"]["category"] == "time"
    assert found["old"]["category"] == "other" and found["old"]["store"]["theme"] == "plain"
    assert found["later"]["category"] == "home" and found["later"]["blocked"]  # Also one for a newer core has its place.


@pytest.mark.parametrize("store", [{"color": "red"}, {"theme": "gone"}, {"headline": "x" * 61}, {"other": 1}])
def test_wrong_store_info_is_reported(board, store):
    add_plugin(board.plugins, "wrong", store=store)
    board.start()
    assert "wrong" in board.phone().get("/api/admin/state").json()["plugin_errors"]
