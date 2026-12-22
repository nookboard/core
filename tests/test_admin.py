def save(client, size=9, **changes):
    state = client.get("/api/admin/state").json()
    page = [{"plugin": "demo", "widget": "main", "settings": {"size": size}}]
    body = {"revision": state["revision"], "pages": [page], "disabled": []} | changes
    return client.put("/api/admin/config", json=body)


def test_saved_settings_reach_the_display_and_survive_restart(board):
    before = board.display.get("/api/display/state").json()["revision"]
    assert save(board.phone()).status_code == 200
    assert board.display.get("/api/display/state").json()["revision"] != before
    board.start()
    assert board.pages()[0][0]["settings"] == {"size": 9}


def test_invalid_settings_are_not_saved(board):
    response = save(board.phone(), size=0)
    assert response.status_code == 422
    assert "size" in response.json()["detail"]
    assert board.pages()[0][0]["settings"] == {"size": 3}


def test_stale_edit_does_not_overwrite_another_device(board):
    phone = board.phone()
    old = phone.get("/api/admin/state").json()["revision"]
    save(phone, size=5)
    assert save(phone, size=6, revision=old).status_code == 409
    assert board.pages()[0][0]["settings"] == {"size": 5}


def test_disabled_plugin_is_hidden(board):
    assert save(board.phone(), disabled=["demo"]).status_code == 200
    assert board.pages() == []


def test_undo_restores_the_previous_config(board):
    phone = board.phone()
    assert phone.post("/api/admin/undo").status_code == 409
    save(phone, size=5)
    save(phone, size=6)
    assert phone.post("/api/admin/undo").status_code == 200
    assert board.pages()[0][0]["settings"] == {"size": 5}


def test_unreadable_config_starts_with_defaults_and_is_kept(board):
    board.config.write_text("{oops")
    board.start()
    phone = board.phone()
    assert phone.get("/api/admin/state").json()["config_error"]
    assert board.pages()[0][0]["settings"] == {"size": 3}
    assert save(phone).json()["config_error"] is None
    assert (board.path / "config.json.broken").read_text() == "{oops"


def test_reload_and_restart(board):
    phone = board.phone()
    before = board.display.get("/api/display/state").json()["boot"]
    phone.post("/api/admin/reload")
    assert board.display.get("/api/display/state").json()["boot"] != before
    phone.post("/api/admin/restart")
    assert board.restarts == 1
