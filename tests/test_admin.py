from conftest import SETTINGS, add_plugin


def save(client, size=9, **changes):
    state = client.get("/api/admin/state").json()
    page = [{"plugin": "demo", "widget": "main", "settings": {"size": size}}]
    body = {"revision": state["revision"], "pages": [page], "loop": True, "disabled": [], "plugin_settings": {}, "screen": None, "night": {}} | changes
    return client.put("/api/admin/config", json=body)


def test_saved_settings_reach_the_plugin_and_survive_restart(board):
    assert save(board.phone()).status_code == 200
    assert board.size() == 9
    board.start()
    assert board.phone().get("/api/admin/state").json()["pages"][0][0]["settings"] == {"size": 9}


def test_invalid_settings_are_not_saved(board):
    response = save(board.phone(), size=0)
    assert response.status_code == 422
    assert "size" in response.json()["detail"]
    assert board.size() == 3


def test_stale_edit_does_not_overwrite_another_device(board):
    phone = board.phone()
    old = phone.get("/api/admin/state").json()["revision"]
    save(phone, size=5)
    assert save(phone, size=6, revision=old).status_code == 409
    assert board.size() == 5


def test_disabled_plugin_is_hidden(board):
    assert save(board.phone(), disabled=["demo"]).status_code == 200
    assert board.pages() == []


def test_loop_is_on_until_switched_off(board):
    phone = board.phone()
    assert board.display.get("/api/display/state").json()["loop"] is True
    assert save(phone, loop=False).json()["loop"] is False
    board.start()
    assert board.display.get("/api/display/state").json()["loop"] is False


def test_night_hours_reach_the_display_and_survive_restart(board):
    def night():
        return board.display.get("/api/display/state").json()["night"]

    assert night() == {"enabled": True, "start": "23:00", "end": "07:00"}
    wanted = {"enabled": False, "start": "22:30", "end": "06:15"}
    assert save(board.phone(), night=wanted).json()["night"] == wanted
    board.start()
    assert night() == wanted
    assert save(board.phone(), night={"start": "24:00"}).status_code == 422


def test_undo_restores_the_previous_config(board):
    phone = board.phone()
    assert phone.post("/api/admin/undo").status_code == 409
    save(phone, size=5)
    save(phone, size=6)
    assert phone.post("/api/admin/undo").status_code == 200
    assert board.size() == 5


def test_undo_can_be_looked_at_first(board):
    phone = board.phone()
    assert phone.get("/api/admin/undo").status_code == 409
    save(phone, size=5)
    save(phone, size=6)
    before = phone.get("/api/admin/undo").json()
    assert before["pages"][0][0]["settings"] == {"size": 5} and before["night"]
    assert board.size() == 6
    assert phone.post("/api/admin/undo").json()["pages"] == before["pages"]


def test_the_page_with_the_code_sees_a_new_device(board):
    phone = board.phone()
    assert [device["current"] for device in phone.get("/api/admin/devices").json()] == [True]
    other = board.remote("192.168.0.10")
    assert other.get("/api/admin/devices").status_code == 401
    other.post("/api/pair", json={"code": board.code(), "name": "tablet"})
    found = phone.get("/api/admin/devices").json()
    assert [device["name"] for device in found][-1] == "tablet" and "token_hash" not in found[0]


def test_unreadable_config_starts_with_defaults_and_is_kept(board):
    board.config.write_text("{oops")
    board.start()
    phone = board.phone()
    assert phone.get("/api/admin/state").json()["config_error"]
    assert board.size() == 3
    assert save(phone).json()["config_error"] is None
    assert (board.path / "config.json.broken").read_text() == "{oops"


def test_restart(board):
    assert board.phone().post("/api/admin/restart").status_code == 204
    assert board.restarts == 1


def test_plugin_settings_reach_every_widget_of_the_plugin(board):
    add_plugin(board.plugins, "zone", settings=SETTINGS)
    board.start()
    phone = board.phone()
    item = {"plugin": "zone", "widget": "main"}
    assert save(phone, pages=[[item], [item]], plugin_settings={"zone": {"size": 7}}).status_code == 200
    start = board.started("zone")
    assert start["settings"] == {"size": 7} and len(start["widgets"]) == 2
    assert save(phone, plugin_settings={"zone": {"size": 0}}).status_code == 422


def test_screen_change_is_applied_and_can_be_undone(board):
    phone = board.phone()
    turned = {"mode": "480x320", "rotation": 90, "scale": 1}
    assert save(phone, screen=turned).status_code == 200
    assert board.screen.current.rotation == 90
    assert phone.post("/api/admin/undo").status_code == 200
    assert board.screen.current.rotation == 0


def test_refused_screen_change_saves_nothing(board):
    phone = board.phone()
    before = phone.get("/api/admin/state").json()["revision"]
    assert save(phone, screen={"mode": "800x480", "rotation": 0, "scale": 1}).status_code == 503
    assert phone.get("/api/admin/state").json()["revision"] == before


def test_saved_screen_is_applied_at_startup(board):
    applied = []

    async def apply_at_startup(screen):
        applied.append(screen.rotation)

    board.screen.apply_at_startup = apply_at_startup
    save(board.phone(), screen={"mode": "480x320", "rotation": 180, "scale": 1})
    board.start()
    with board.display:
        board.display.get("/api/display/state")
    assert applied == [180]


def test_screen_picture_is_sent_again_only_when_it_changed(board):
    phone = board.phone()
    first = phone.get("/api/admin/screen.png")
    assert (first.content, first.headers["content-type"]) == (b"first", "image/png")
    seen = {"If-None-Match": first.headers["etag"]}
    assert phone.get("/api/admin/screen.png", headers=seen).status_code == 304
    board.screen.picture = b"second"
    assert phone.get("/api/admin/screen.png", headers=seen).content == b"second"


def test_missing_screen_is_reported_instead_of_a_picture(board):
    board.screen.picture = None
    response = board.phone().get("/api/admin/screen.png")
    assert response.status_code == 503
    assert response.json()["detail"] == "no screen"
