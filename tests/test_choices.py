import json
import shutil
import sys

import pytest
from conftest import add_plugin
from test_admin import save

from nookboard import backends

STOPS = [{"const": "1", "title": "교보생명", "description": "다음 신시장"}]


def search_plugin(board, stops=STOPS, **spec):
    settings = {"type": "object", "properties": {
        "stop": {"type": "string", "format": "search", "choices": "stops.json", "default": ""} | spec,
    }}
    add_plugin(board.plugins, "bus", widgets=[{"id": "main", "name": "Main", "settings": settings}])
    if stops is not None:
        (board.plugins / "bus" / "stops.json").write_text(json.dumps(stops))
    board.start()


def test_choices_are_sent_to_paired_devices_only(board):
    search_plugin(board)
    assert board.phone().get("/api/admin/plugins/bus/choices/stops.json").json() == STOPS
    assert board.remote().get("/api/admin/plugins/bus/choices/stops.json").status_code == 401


def test_only_files_named_as_choices_are_sent(board):
    search_plugin(board)
    phone = board.phone()
    for path in ("bus/choices/manifest.json", "bus/choices/..%2Fdemo%2Fmanifest.json", "demo/choices/stops.json",
                 "none/choices/stops.json"):
        assert phone.get(f"/api/admin/plugins/{path}").status_code == 404


def test_any_text_can_be_saved(board):
    search_plugin(board)
    page = [{"plugin": "bus", "widget": "main", "settings": {"stop": "not listed"}}]
    assert save(board.phone(), pages=[page]).status_code == 200
    assert board.started("bus")["widgets"][0]["settings"] == {"stop": "not listed"}


@pytest.mark.parametrize("spec", [
    {"choices": "../stops.json"}, {"choices": "/etc/passwd"}, {"choices": None}, {"type": "integer"}, {"query": True},
])
def test_wrong_choices_are_reported(board, spec):
    search_plugin(board, **spec)
    assert "as choices" in board.phone().get("/api/admin/state").json()["plugin_errors"]["bus"]


def test_missing_choices_are_reported(board):
    search_plugin(board, stops=None)
    assert "missing stops.json" in board.phone().get("/api/admin/state").json()["plugin_errors"]["bus"]


PROGRAM = """
import json, sys
start = json.loads(sys.stdin.readline())
def say(**message):
    print(json.dumps(message), flush=True)
"""
PATH = "/api/admin/plugins/home/choices/entities.py"
PROGRAMS = {
    "echo": 'say(type="choice", const="a", title=json.dumps(start), description="b")',
    "many": 'for i in range(3000): say(type="choice", const=str(i), title="거실 온도" * 10)',
    "chatty": 'print("debugging"); say(type="other"); say(type="choice", const="a", title="A")',
    "error": 'say(type="choice", const="a", title="A"); say(type="error", message="토큰이 올바르지 않습니다")',
    "crash": 'say(type="choice", const="a", title="A"); sys.exit(1)',
    "wrong": 'say(type="choice", const=1, title="A")',
    "slow": 'import time; time.sleep(60)',
}


@pytest.fixture(params=["sandbox", "plain"])
def runner(request, monkeypatch):
    """Runs the programs in the real sandbox and, so that the rest is tested on every system, without one."""
    if request.param == "plain":
        monkeypatch.setattr(backends, "sandbox", lambda launch: [sys.executable, str(launch.folder / launch.entry)])
    elif not shutil.which("bwrap"):
        pytest.skip("needs bubblewrap")


def program_plugin(board, code, **more):
    settings = {"type": "object", "properties": {
        "entity": {"type": "string", "format": "search", "choices": "entities.py", "default": ""},
    }}
    shared = {"type": "object", "properties": {"url": {"type": "string", "default": "http://ha", "maxLength": 20}}}
    add_plugin(board.plugins, "home", settings=shared, widgets=[{"id": "main", "name": "Main", "settings": settings}], **more)
    if code is not None:
        (board.plugins / "home" / "backend" / "entities.py").write_text(PROGRAM + code)
    board.start()
    return board.phone()


def test_a_program_gets_the_draft_and_the_secrets(board, runner):
    phone = program_plugin(board, PROGRAMS["echo"], secrets={"token": {"title": "토큰", "required": True}})
    missing = phone.post(PATH, json={"settings": {}})
    assert missing.status_code == 422 and "토큰" in missing.json()["detail"]
    phone.put("/api/admin/plugins/home/secrets/token", json={"value": "s3cret"})
    for settings, url in (({}, "http://ha"), ({"url": "http://other"}, "http://other")):
        [found] = phone.post(PATH, json={"settings": settings}).json()
        assert (found["const"], found["description"]) == ("a", "b")
        assert json.loads(found["title"]) == {"type": "choices", "settings": {"url": url}, "secrets": {"token": "s3cret"}}
    assert phone.post(PATH, json={"settings": {"url": "x" * 21}}).status_code == 422


def test_a_program_that_searches_gets_what_was_typed(board, runner):
    phone = program_plugin(board, PROGRAMS["echo"])
    for query in ("안동", ""):
        [found] = phone.post(PATH, json={"settings": {}, "query": query}).json()
        assert json.loads(found["title"])["query"] == query
    assert phone.post(PATH, json={"settings": {}, "query": "가" * 101}).status_code == 422


def test_more_choices_than_fit_in_one_message(board, runner):
    found = program_plugin(board, PROGRAMS["many"]).post(PATH, json={"settings": {}}).json()
    assert [one["const"] for one in found] == [str(i) for i in range(3000)]


def test_other_output_of_a_program_is_ignored(board, runner):
    found = program_plugin(board, PROGRAMS["chatty"]).post(PATH, json={"settings": {}}).json()
    assert [one["title"] for one in found] == ["A"]


@pytest.mark.parametrize("name, reason", [
    ("error", "토큰이 올바르지 않습니다"), ("crash", "찾지 못했습니다"), ("wrong", "형식"), ("slow", "오래"),
])
def test_problems_of_a_program_are_reported(board, runner, monkeypatch, name, reason):
    monkeypatch.setattr(backends, "CHOICES_TIMEOUT", 0.5 if name == "slow" else 15)
    answer = program_plugin(board, PROGRAMS[name]).post(PATH, json={"settings": {}})
    assert answer.status_code == 502 and reason in answer.json()["detail"]


def test_programs_are_run_for_paired_devices_and_never_sent(board):
    phone = program_plugin(board, PROGRAMS["echo"])
    assert board.remote().post(PATH, json={"settings": {}}).status_code == 401
    assert phone.get(PATH).status_code == 404
    assert phone.post(PATH.replace("entities.py", "main.py"), json={"settings": {}}).status_code == 404


def test_missing_programs_are_reported(board):
    phone = program_plugin(board, None)
    assert "missing backend/entities.py" in phone.get("/api/admin/state").json()["plugin_errors"]["home"]
