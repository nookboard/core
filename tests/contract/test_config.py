import json

import pytest
from harness import HOME, KEYS, SETTINGS, add_plugin, admin, needs_sandbox, save, saved, until

NIGHT = {"enabled": True, "start": "23:00", "end": "07:00"}


def sized(size, plugin="demo"):
    return {"plugin": plugin, "widget": "main", "settings": {"size": size}}


def test_the_whole_state_of_a_new_board(started, phone):
    state = admin(phone)
    assert set(state) == {
        "boot", "updates", "revision", "pages", "loop", "night", "disabled", "plugin_settings", "screen", "display",
        "display_error", "can_undo", "config_error", "plugins", "plugin_errors", "backends", "secrets", "installed",
        "previous", "devices",
    }
    assert state["pages"] == [[HOME | {"settings": {}}]]
    assert (state["loop"], state["night"], state["screen"], state["can_undo"]) == (True, NIGHT, None, False)
    assert state["display"] == {
        "name": "SPI-1", "modes": ["480x320", "320x240"], "current": {"mode": "480x320", "rotation": 0, "scale": 1.0}}
    assert state["plugins"] == [{
        "id": "demo", "name": "demo", "version": "0.1.0", "description": "", "category": "other", "core": None,
        "settings": {}, "api": 1, "backend": {"runtime": "python", "entry": "main.py"},
        "permissions": {"network": False, "system": False},
        "store": {"headline": "", "color": None, "theme": "plain", "credit": ""},
        "widgets": [{"settings": SETTINGS, "id": "main", "name": "Main"}], "secrets": {},
    }]
    shown = started.display.get("/api/display/state").json()
    assert set(shown) == {"boot", "loop", "night", "pages", "paired", "pairing", "show"}
    assert shown["boot"] == state["boot"] and shown["paired"] is True


def test_saved_settings_survive_a_restart(started, phone):
    assert saved(phone, pages=[[sized(9)]], loop=False)["pages"] == [[sized(9)]]
    assert started.config.stat().st_mode & 0o777 == 0o600
    started.restart()
    state = admin(started.phone())
    assert (state["pages"], state["loop"]) == ([[sized(9)]], False)


def test_the_files_can_be_read_by_other_versions(started, phone):
    """What the versions before wrote, field by field. An update can be undone only if they stay the same."""
    screen = {"mode": "320x240", "rotation": 90, "scale": 1.5}
    saved(phone, pages=[[sized(9)], []], disabled=["gone"], plugin_settings={"demo": {}}, screen=screen)
    assert json.loads(started.config.read_text()) == {
        "pages": [[sized(9)], []], "loop": True, "disabled": ["gone"], "plugin_settings": {"demo": {}},
        "screen": screen, "night": NIGHT,
    }
    assert json.loads((started.folder / "config.json.bak").read_text())["pages"] is None
    [device] = json.loads((started.folder / "devices.json").read_text())
    assert set(device) == {"id", "name", "created", "token_hash"} and len(device["token_hash"]) == 64


def test_settings_of_an_older_version_get_defaults(board):
    board.config.write_text(json.dumps({"pages": [[HOME]], "unknown": 1, "night": {"start": "22:00"}}))
    board.start()
    state = admin(board.phone())
    assert (state["config_error"], state["loop"], state["night"]) == (None, True, NIGHT | {"start": "22:00"})


def test_settings_that_do_not_fit_are_not_saved(started, phone):
    refused = save(phone, pages=[[HOME], [sized(0)]])
    assert refused.status_code == 422
    assert "2페이지 Main" in refused.json()["detail"] and "size" in refused.json()["detail"]
    assert save(phone, plugin_settings={"gone": {"any": 1}}, pages=[[sized(1, "gone")]]).status_code == 200


def test_a_stale_edit_does_not_overwrite_another_device(started, phone):
    old = admin(phone)["revision"]
    saved(phone, pages=[[sized(5)]])
    assert save(phone, pages=[[sized(6)]], revision=old).status_code == 409
    assert admin(phone)["pages"] == [[sized(5)]]


@needs_sandbox
def test_a_missing_or_switched_off_plugin(started, phone):
    saved(phone, pages=[[{"plugin": "gone", "widget": "main"}, HOME]])
    assert started.pages()[0][0] == {"message": "gone/main: 설치되어 있지 않습니다"}
    assert started.pages()[0][1] == {"message": "Main: 불러오는 중", "loading": True}
    saved(phone, disabled=["demo", "gone"])
    assert started.pages() == []


@pytest.mark.parametrize("night", [{"start": "24:00"}, {"end": "7:00"}, {"start": 5}])
def test_wrong_hours_are_refused(started, phone, night):
    assert save(phone, night=night).status_code == 422


def test_undo_can_be_looked_at_first_and_undone_itself(started, phone):
    assert phone.get("/api/admin/undo").status_code == phone.post("/api/admin/undo").status_code == 409
    saved(phone, pages=[[sized(5)]])
    saved(phone, pages=[[sized(6)]])
    before = phone.get("/api/admin/undo").json()
    assert set(before) == set(KEYS) - {"revision"} and before["pages"] == [[sized(5)]]
    for size in (5, 6):
        state = phone.post("/api/admin/undo").json()
        assert state["pages"] == [[sized(size)]] and state["can_undo"]


def test_unreadable_settings_start_with_defaults_and_are_kept(board):
    board.config.write_text("{oops")
    board.start()
    phone = board.phone()
    assert admin(phone)["config_error"]
    assert saved(phone, pages=[[HOME]])["config_error"] is None
    assert (board.folder / "config.json.broken").read_text() == "{oops"


def test_the_screen_changes_with_the_settings_and_back(started, phone):
    turned = {"mode": "320x240", "rotation": 90, "scale": 1.5}
    assert saved(phone, screen=turned)["display"]["current"] == turned
    assert started.calls("wlr-randr")[-2] == [
        "--output", "SPI-1", "--scale", "1.5", "--transform", "90", "--mode", "320x240"]
    phone.post("/api/admin/undo")
    assert started.system()["screen"] == {"mode": [480, 320], "transform": "normal", "scale": 1.0}


def test_a_refused_screen_change_saves_nothing(started, phone):
    before = admin(phone)["revision"]
    refused = save(phone, screen={"mode": "800x480", "rotation": 0, "scale": 1})
    assert refused.status_code == 503 and "800x480" in refused.json()["detail"]
    for wrong in ({"mode": "480x320", "rotation": 45}, {"mode": "480x320", "scale": 100}, {"rotation": 0}):
        assert save(phone, screen=wrong).status_code == 422, wrong
    assert admin(phone)["revision"] == before


def test_the_saved_screen_is_applied_at_startup(started, phone):
    saved(phone, screen={"mode": "480x320", "rotation": 180, "scale": 1})
    started.stop()
    started.system(screen={"mode": [480, 320], "transform": "normal", "scale": 1.0})
    started.start()
    until(lambda: started.system()["screen"]["transform"] == "180")


def test_the_picture_of_the_screen(started, phone):
    first = phone.get("/api/admin/screen.png")
    assert (first.content, first.headers["content-type"]) == (b"first", "image/png")
    seen = {"If-None-Match": first.headers["etag"]}
    assert phone.get("/api/admin/screen.png", headers=seen).status_code == 304
    started.system(picture="second")

    until(lambda: phone.get("/api/admin/screen.png", headers=seen).content == b"second")
    started.system(fail=["grim", "wlr-randr"])
    until(lambda: phone.get("/api/admin/screen.png").status_code == 503)
    state = admin(phone)
    assert state["display"] is None and "wlr-randr is broken" in state["display_error"]


def test_a_machine_without_a_screen_or_wifi(board):
    """Any other Linux machine: everything else still works."""
    for name in ("wlr-randr", "grim", "nmcli"):
        (board.path / "bin" / name).unlink()
    board.environment = {"PATH": f"{board.path / 'bin'}:/nowhere"}
    board.start()
    phone = board.phone()
    assert "wlr-randr" in admin(phone)["display_error"]
    assert saved(phone, pages=[[sized(4)]])["pages"] == [[sized(4)]]
    assert board.display.get("/api/device/wifi").status_code == 503


# Which page the screen shows, seen and changed from a phone.

GONE = {"plugin": "off", "widget": "main"}


@pytest.fixture
def four(started, phone):
    """The second and third of the four saved pages do not reach the display."""
    saved(phone, pages=[[HOME], [], [GONE], [HOME, GONE]], disabled=["off"])
    return started


def ask(board, page, dark=False):
    return board.display.get("/api/display/state", params={"page": page, "dark": dark}).json()["show"]


def show(phone, page, revision=None):
    return phone.post("/api/admin/display", json={"revision": revision or admin(phone)["revision"], "page": page})


def test_pages_are_counted_as_in_the_saved_settings(four, phone):
    assert phone.get("/api/admin/display").json()["online"] is False
    assert show(phone, 0).status_code == 503
    assert ask(four, 0) is None
    assert show(phone, 3).status_code == 204
    wanted = ask(four, 0)
    assert wanted["page"] == 1
    ask(four, 1, dark=True)
    assert phone.get("/api/admin/display").json() == {
        "revision": admin(phone)["revision"], "online": True, "page": 3, "dark": True}
    assert show(phone, 3).status_code == 204
    assert ask(four, 1)["id"] != wanted["id"]
    assert [show(phone, page).status_code for page in (1, 2, 4, -1)] == [422] * 4
    assert show(phone, 0, "old").status_code == 409
    ask(four, 7)
    assert phone.get("/api/admin/display").json()["page"] is None


# Broken plugins and those that are only described.

@pytest.mark.parametrize("bad", [
    {"api": 99}, {"api": 0}, {"code": None}, {"id": "other"}, {"widgets": []}, {"surprise": 1}, {"name": None},
    {"widgets": [{"id": "main", "name": "Main", "settings": {"type": "nonsense"}}]},
    {"widgets": [{"id": "main", "name": "A"}, {"id": "main", "name": "B"}]},
    {"widgets": [{"id": "Main", "name": "A"}]},
    {"backend": {"runtime": "node", "entry": "main.py"}}, {"backend": {"runtime": "python", "entry": "../main.py"}},
    {"store": {"theme": "none"}}, {"store": {"color": "red"}}, {"store": {"headline": "가" * 61}},
    {"secrets": {"to/ken": {"title": "x"}}}, {"secrets": {"token": {}}}, {"core": "1.0"},
    {"settings": {"properties": {"f": {"format": "font", "default": "none"}}}},
    {"settings": {"properties": {"s": {"type": "string", "format": "search", "choices": "../x.json"}}}},
    {"settings": {"properties": {"s": {"type": "integer", "format": "search", "choices": "x.json"}}}},
    {"settings": {"properties": {"s": {"type": "string", "format": "search", "choices": "x.json", "query": True}}}},
    {"settings": {"properties": {"s": {"type": "string", "format": "search", "choices": "x.json"}}}},
])
def test_a_broken_plugin_does_not_block_others(board, bad):
    add_plugin(board.plugins, "bad", **bad)
    board.start()
    state = admin(board.phone())
    assert [p["id"] for p in state["plugins"]] == ["demo"]
    assert list(state["plugin_errors"]) == ["bad"] and state["plugin_errors"]["bad"]


def test_a_plugin_that_needs_a_newer_core_says_so(board):
    add_plugin(board.plugins, "new", core="99.0.0", surprise=True)
    board.start()
    assert "99.0.0" in admin(board.phone())["plugin_errors"]["new"]


def test_fonts_and_themes_become_choices(board):
    add_plugin(board.plugins, "look", settings={"type": "object", "properties": {
        "font": {"type": "string", "format": "font", "title": "글꼴", "default": "display"},
        "theme": {"type": "string", "format": "theme"},
    }})
    board.start()
    phone = board.phone()
    props = next(p for p in admin(phone)["plugins"] if p["id"] == "look")["settings"]["properties"]
    assert (props["font"]["default"], props["theme"]["default"]) == ("display", "plain")
    assert {"const": "body", "title": "Pretendard (기본)"} in props["font"]["oneOf"]
    assert len(props["theme"]["oneOf"]) > 4 and props["font"]["title"] == "글꼴"
    assert save(phone, plugin_settings={"look": {"theme": "none"}}).status_code == 422
    assert save(phone, plugin_settings={"look": {"theme": "wave"}}).status_code == 200


def test_the_order_of_settings_is_kept(board):
    names = ["zebra", "apple", "mango", "banana"]
    add_plugin(board.plugins, "many", settings={"type": "object", "properties": {n: {"type": "string"} for n in names}})
    board.start()
    shown = next(p for p in admin(board.phone())["plugins"] if p["id"] == "many")
    assert list(shown["settings"]["properties"]) == names


STOPS = [{"const": "1", "title": "교보생명", "description": "다음 신시장"}]


def test_lists_of_choices(board):
    search = {"type": "object", "properties": {
        "stop": {"type": "string", "format": "search", "choices": "stops.json", "default": ""}}}
    folder = add_plugin(board.plugins, "bus", widgets=[{"id": "main", "name": "Main", "settings": search}])
    (folder / "stops.json").write_text(json.dumps(STOPS))
    board.start()
    phone = board.phone()
    path = "/api/admin/plugins/bus/choices/stops.json"
    assert phone.get(path).json() == STOPS
    assert board.client().get(path).status_code == 401
    for wrong in ("bus/choices/manifest.json", "bus/choices/..%2Fdemo%2Fmanifest.json", "demo/choices/stops.json",
                  "none/choices/stops.json"):
        assert phone.get(f"/api/admin/plugins/{wrong}").status_code == 404
    assert phone.post(path, json={"settings": {}}).status_code == 404


def test_files_of_plugins_are_not_served(started, phone):
    for path in ("/plugins/demo/manifest.json", "/static/..%2f..%2fapp.py", "/static/%2e%2e/%2e%2e/app.py", "/static/none"):
        assert phone.get(path).status_code == 404
