"""Plugins that really run, in the real sandbox."""

import http.server
import json
import os
import shutil
import signal
import socket
import struct
import threading
from pathlib import Path

import pytest
from harness import CORE, ECHO, SAY, SETTINGS, add_plugin, admin, needs_sandbox, pack, sandboxes, saved, until

pytestmark = needs_sandbox
LIVE = {"plugin": "live", "widget": "main"}


@pytest.fixture
def run(board):
    """Starts a board with only this plugin, and returns a phone."""
    def start(code=ECHO, **overrides):
        shutil.rmtree(board.plugins / "demo", ignore_errors=True)
        if code is not None:
            add_plugin(board.plugins, "live", code, **overrides)
        board.start()
        return board.phone()

    return start


def status(phone, name="live"):
    return phone.get("/api/admin/backends").json()[name]


def test_a_backend_gets_its_settings(board, run):
    phone = run(settings=SETTINGS)
    assert board.running()["start"] == {
        "type": "start", "settings": {"size": 3}, "secrets": {},
        "widgets": [{"widget": "main", "columns": 1, "settings": {"size": 3}}],
    }
    assert status(phone) == {"status": "running", "error": None}
    assert board.count() == 1
    [[shown]] = board.pages()
    assert shown["stale"] is False and shown["view"]["color"] == "fg" and shown["view"]["size"] == 5
    board.stop()
    assert sandboxes(board.path) == []


def test_every_widget_has_its_own_view(board, run):
    code = SAY + "for i, w in enumerate(start['widgets']): show(i, text(json.dumps(w)))\nsys.stdin.read()\n"
    phone = run(code)
    first, second = LIVE | {"settings": {"size": 1}}, LIVE | {"settings": {"size": 2}}
    saved(phone, pages=[[first, second], [LIVE]])
    until(lambda: [[json.loads(i["view"]["value"])["settings"]["size"] if "view" in i else 0 for i in page] for page in board.pages()] == [[1, 2], [3]])
    assert [board.told(*at)["columns"] for at in ((0, 0), (0, 1), (1, 0))] == [2, 2, 1]
    assert board.count() == 1


def test_it_runs_only_while_a_widget_is_shown(board, run):
    phone = run()
    board.running()
    saved(phone, disabled=["live"])
    until(lambda: board.count() == 0)
    assert status(phone)["status"] == "stopped"
    saved(phone, disabled=[])
    board.running()
    saved(phone, pages=[[{"plugin": "gone", "widget": "main"}]])
    until(lambda: board.count() == 0)
    phone.post("/api/admin/undo")
    board.running()


def test_only_changes_it_can_see_restart_it(board, run):
    phone = run()
    board.running()
    before = sandboxes(board.path)
    saved(phone, loop=False)
    assert sandboxes(board.path) == before
    for size in range(1, 60):  # Faster than a process can be replaced.
        saved(phone, pages=[[LIVE | {"settings": {"size": size}}]])
        assert board.count() <= 1
    until(lambda: (board.told() or {}).get("start", {}).get("widgets", [{}])[0].get("settings") == {"size": 59})
    until(lambda: board.count() == 1)


def test_installing_updating_and_removing(board, run):
    phone = run(None)

    def upload(number):
        return phone.post("/api/admin/plugins", content=pack("live", code=SAY + f"say(code={number})\nsys.stdin.read()\n"))

    for number in (1, 2):
        assert upload(number).status_code == 200
        until(lambda: board.told() == {"code": number})
    phone.delete("/api/admin/plugins/live")
    until(lambda: board.count() == 0)


def test_it_waits_for_settings_that_no_longer_fit(board, run):
    needs_url = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    phone = run(settings=needs_url)
    assert status(phone)["status"] == "setup" and "url" in status(phone)["error"]
    assert "url" in board.pages()[0][0]["message"] and board.count() == 0
    saved(phone, plugin_settings={"live": {"url": "http://x"}})
    assert board.running()["start"]["settings"] == {"url": "http://x"}


def test_a_crashing_backend_is_tried_again(board, run):
    folder = board.path / "installed"
    phone = run("import sys; sys.exit(3)")
    until(lambda: status(phone)["status"] == "error")
    assert "코드 3" in status(phone)["error"]
    (board.plugins / "live/backend/main.py").write_text(ECHO)
    board.running()
    assert not folder.exists() or not list(folder.iterdir())


def test_the_last_view_stays_when_it_stops(board, run):
    run(SAY + "say(n=1)\nsys.exit(0)\n")
    shown = until(lambda: next((i for page in board.pages() for i in page if i.get("stale")), None))
    assert json.loads(shown["view"]["value"]) == {"n": 1}


def test_strange_output_is_survived(board, run):
    phone = run(SAY + r"""
print("debugging")
print("[" * 50000)
print('{"type": "view", "widget": 0, "view": {"type": "text", "value": "x", "size": NaN}}')
print('{"type": "view", "widget": 0, "view": {"type": "text", "value": "x", "size": 1e999}}')
print('{"type": "view", "widget": 0, "view": {"type": "text", "value": "\\ud800", "size": 5}}')
sys.stdout.flush(); sys.stdout.buffer.write(b"\xff\xfe\n"); sys.stdout.buffer.flush()
print('{"type": "state", "state": {}}')
print("to stderr", file=sys.stderr)
print("x" * 100_000, file=sys.stderr)
print("after", file=sys.stderr)
say(ok=True)
sys.stdin.read()
""")
    assert board.running() == {"ok": True} and status(phone)["error"] is None
    until(lambda: "to stderr" in board.output() and "after" in board.output() and "debugging" in board.output())


@pytest.mark.parametrize(("line", "reason"), [
    ('{"type": "error", "message": "bad token"}', "bad token"),
    ('{"type": "view", "widget": 5, "view": {"type": "text", "value": "x", "size": 5}}', "5번 위젯"),
    ('{"type": "view", "widget": 0, "view": {"type": "text", "value": "x", "size": 0}}', "size"),
])
def test_an_error_keeps_the_last_view(board, run, line, reason):
    phone = run(SAY + f"say(n=1)\nprint({line!r}, flush=True)\nsys.stdin.read()\n")
    until(lambda: reason in (status(phone)["error"] or ""))
    assert status(phone)["status"] == "error"
    [[shown]] = board.pages()
    assert json.loads(shown["view"]["value"]) == {"n": 1} and shown["stale"] is True


def test_an_endless_line_ends_the_process(board, run):
    phone = run("while True: print('x' * 100_000, end='')")
    until(lambda: "64KB" in (status(phone)["error"] or ""))


def test_a_long_line_that_still_fits(board, run):
    run(SAY + "print(json.dumps({'type': 'view', 'widget': 0, 'view': text('{}')}) + ' ' * 60000, flush=True)\nsys.stdin.read()\n")
    until(lambda: "view" in board.pages()[0][0])


def test_a_stubborn_backend_is_killed_and_never_doubled(board, run):
    phone = run(SAY + "import time\nsay(start=start)\nwhile True: time.sleep(1)\n")
    board.running()
    saved(phone, pages=[[LIVE | {"settings": {"size": 9}}]])
    most = 0

    def replaced():
        nonlocal most
        most = max(most, board.count())
        told = board.told()
        return told and told["start"]["widgets"][0]["settings"] == {"size": 9}

    until(replaced)
    assert most == 1


def test_a_hundred_quick_changes_leave_nothing_behind(board, run):
    phone = run(ECHO)
    for size in range(1, 101):
        saved(phone, pages=[[LIVE | {"settings": {"size": size}}]])
    until(lambda: (told := board.told()) and told["start"]["widgets"][0]["settings"] == {"size": 100}, 20)
    until(lambda: board.count() == 1)
    children = Path(f"/proc/{board.process.pid}/task/{board.process.pid}/children").read_text().split()
    assert len(children) == 1  # Also none that has ended and still waits for the server to notice.


def test_a_flooding_backend_can_be_stopped(board, run):
    run(SAY + "say(ok=1)\nwhile True: print('{}' + ' ' * 5000)\n")
    board.running()
    board.stop()
    assert sandboxes(board.path) == []


def test_nothing_is_left_when_the_server_is_killed(board, run):
    run()
    board.running()
    board.process.send_signal(signal.SIGKILL)
    board.process.wait()
    until(lambda: sandboxes(board.path) == [])


PROBE = SAY + """
import socket
def connects(port):
    try:
        socket.create_connection(("127.0.0.1", port), 2).close()
        return True
    except OSError:
        return False
def writable(path):
    try:
        open(path, "w").close()
        return True
    except OSError:
        return False
say(home=os.path.exists(HOME), run=os.path.exists("/run"), app=writable("/app/x"), sdk=writable("/sdk/x"), tmp=writable("/tmp/x"),
    processes=len([p for p in os.listdir("/proc") if p.isdigit()]), secret="NB_TEST" in os.environ,
    connects=connects(PORT), system=os.path.isdir("/sys/class"), env=sorted(os.environ))
sys.stdin.read()
"""


@pytest.mark.parametrize("permissions", [{}, {"network": True}, {"system": True}])
def test_the_sandbox(board, run, permissions):
    board.environment = {"NB_TEST": "1"}
    with socket.create_server(("127.0.0.1", 0)) as server:
        code = f"HOME = {str(board.home)!r}\nPORT = {server.getsockname()[1]}\n" + PROBE
        run(code, permissions=permissions)
        told = board.running()
        environment = told.pop("env")
        assert told == {
            "home": False, "run": False, "processes": 2, "app": False, "sdk": False, "tmp": True, "secret": False,
            "connects": "network" in permissions, "system": "system" in permissions,
        }
        assert set(environment) <= {"PATH", "LANG", "PYTHONPATH", "PWD", "LC_CTYPE"}


def test_the_sdk_unless_it_has_its_own(board, run):
    own = add_plugin(board.plugins, "own", SAY + "import nookboard_plugin\nsay(own=nookboard_plugin.OWN)\nsys.stdin.read()\n")
    (own / "backend/nookboard_plugin.py").write_text("OWN = 1")
    run("from nookboard_plugin import Screen, begin, text\nstart, stop = begin()\n"
        "Screen().show([text('{\"sdk\": true}', 5)])\nstop.wait()\n")
    until(lambda: (board.told(0), board.told(1)) == ({"sdk": True}, {"own": 1}))


def test_a_missing_sandbox_is_explained(board, run):
    empty = board.path / "empty"
    empty.mkdir()
    for name in ("python3", "env"):
        (empty / name).symlink_to(shutil.which(name))
    board.environment = {"PATH": f"{board.path / 'bin'}:{empty}"}
    phone = run()
    until(lambda: "bubblewrap" in (status(phone)["error"] or ""))


# Secrets

TOKEN = {"token": {"title": "Token", "required": True}}
SECRET = "s3cret-한글-\"quoted\""
COUNT = SAY + "say(names=sorted(start['secrets']), length=len(start['secrets'].get('token', '')))\nsys.stdin.read()\n"
SECRETS = "/api/admin/plugins/live/secrets/token"


def test_a_secret_only_reaches_its_own_backend(board, run):
    add_plugin(board.plugins, "other", COUNT)
    phone = run(COUNT, secrets=TOKEN)
    assert status(phone)["status"] == "setup" and "Token" in status(phone)["error"]
    answer = phone.put(SECRETS, json={"value": SECRET})
    assert answer.status_code == 204
    until(lambda: board.told(0) == {"names": ["token"], "length": len(SECRET)})
    until(lambda: board.told(1) == {"names": [], "length": 0})
    saved(phone, loop=False)
    texts = [phone.get("/api/admin/state").text, board.display.get("/api/display/state").text, board.output()]
    texts += [(board.folder / name).read_text() for name in ("config.json", "config.json.bak", "devices.json")]
    for pid in sandboxes(board.path):
        texts += [Path(f"/proc/{pid}/{name}").read_bytes().decode(errors="replace") for name in ("cmdline", "environ")]
    assert not [text for text in texts if "s3cret" in text]
    assert admin(phone)["secrets"] == {"live": ["token"]}
    file = board.folder / "secrets.json"
    assert json.loads(file.read_text()) == {"live": {"token": SECRET}} and file.stat().st_mode & 0o777 == 0o600

    board.restart()
    phone = board.phone()
    until(lambda: board.told(0) == {"names": ["token"], "length": len(SECRET)})
    for path in (SECRETS + "x", SECRETS.replace("live", "gone")):
        assert phone.put(path, json={"value": "x"}).status_code == 404
    assert phone.put(SECRETS, json={"value": ""}).status_code == 422
    assert board.display.put(SECRETS, json={"value": "x"}).status_code == 401
    assert phone.get(SECRETS).status_code == 405
    assert [phone.delete(SECRETS).status_code for _ in range(2)] == [204, 404]
    until(lambda: status(phone)["status"] == "setup")


def test_an_update_keeps_secrets_and_removal_deletes_them(board, run):
    phone = run(None)

    def upload(secrets):
        return phone.post("/api/admin/plugins", content=pack("live", code=COUNT, secrets=secrets))

    upload(TOKEN)
    phone.put(SECRETS, json={"value": "abc"})
    until(lambda: board.told() == {"names": ["token"], "length": 3})
    upload({})  # A version that no longer asks for it does not get it.
    until(lambda: board.told() == {"names": [], "length": 0})
    phone.delete("/api/admin/plugins/live")
    assert "abc" not in (board.folder / "secrets.json").read_text()


# Programs that find choices

FIND = "/api/admin/plugins/live/choices/entities.py"
PROGRAM = """
import json, sys
start = json.loads(sys.stdin.readline())
def say(**message):
    print(json.dumps(message), flush=True)
"""


@pytest.fixture
def program(board, run):
    def start(code, **more):
        entity = {"type": "string", "format": "search", "choices": "entities.py", "default": ""}
        shared = {"type": "object", "properties": {"url": {"type": "string", "default": "http://ha", "maxLength": 20}}}
        folder = add_plugin(
            board.plugins, "live", "import sys; sys.stdin.read()", settings=shared,
            widgets=[{"id": "main", "name": "Main", "settings": {"type": "object", "properties": {"entity": entity}}}], **more)
        (folder / "backend/entities.py").write_text(PROGRAM + code)
        return run(None)

    return start


def test_a_program_gets_the_draft_and_the_secrets(board, program):
    phone = program('say(type="choice", const="a", title=json.dumps(start), description="b")',
                    secrets={"token": {"title": "토큰", "required": True}})
    missing = phone.post(FIND, json={"settings": {}})
    assert missing.status_code == 422 and "토큰" in missing.json()["detail"]
    phone.put(SECRETS, json={"value": "s3cret"})
    for body, more in (
        ({"settings": {}}, {"settings": {"url": "http://ha"}}),
        ({"settings": {"url": "http://b"}, "query": "안동"}, {"settings": {"url": "http://b"}, "query": "안동"}),
    ):
        [found] = phone.post(FIND, json=body).json()
        assert (found["const"], found["description"]) == ("a", "b")
        assert json.loads(found["title"]) == {"type": "choices", "secrets": {"token": "s3cret"}} | more
    for wrong in ({"settings": {"url": "x" * 21}}, {"settings": {}, "query": "가" * 101}, {}):
        assert phone.post(FIND, json=wrong).status_code == 422
    assert board.client().post(FIND, json={"settings": {}}).status_code == 401
    assert phone.get(FIND).status_code == 404
    assert phone.post(FIND.replace("entities", "main"), json={"settings": {}}).status_code == 404


@pytest.mark.parametrize(("code", "expected"), [
    ('for i in range(3000): say(type="choice", const=str(i), title="거실 온도" * 10)', 3000),
    ('print("debugging"); say(type="other"); say(type="choice", const="a", title="A")', 1),
    ('say(type="choice", const="a", title="A"); say(type="error", message="토큰이 올바르지 않습니다")', "토큰이 올바르지 않습니다"),
    ('say(type="choice", const="a", title="A"); sys.exit(1)', "찾지 못했습니다"),
    ('say(type="choice", const=1, title="A")', "형식"),
    ('say(type="choice", const="a", title="A", extra=1)', "형식"),
    ('for i in range(10001): say(type="choice", const="a", title="A")', "10000개"),
    ('print("x" * 70000)', "64KB"),
    ('import time; time.sleep(60)', "오래"),
])
def test_what_programs_answer(program, code, expected):
    answer = program(code).post(FIND, json={"settings": {}})
    if isinstance(expected, int):
        assert len(answer.json()) == expected and set(answer.json()[0]) == {"const", "title", "description"}
    else:
        assert answer.status_code == 502 and expected in answer.json()["detail"]


# Pictures of drafts, by the real painter

LABEL = {"type": "object", "properties": {"label": {"type": "string", "default": "x"}}}
LABELS = SAY + "for i, w in enumerate(start['widgets']): show(i, text(w['settings']['label']))\nsys.stdin.read()\n"


def placed(label):
    return LIVE | {"settings": {"label": label}}


def draft(*pages, **more):
    return {"pages": pages, "disabled": [], "plugin_settings": {}, "page": 0, "width": 480, "height": 320} | more


def picture(client, body):
    """Ask like the admin page: again as long as the plugin has not drawn anything."""
    def ask():
        answer = client.post("/api/admin/picture", json=body)
        return answer if answer.status_code != 204 else None

    answer = until(ask, 20)
    assert answer.status_code == 200, answer.text
    return answer


def size(png):
    assert png.startswith(b"\x89PNG")
    return struct.unpack(">II", png[16:24])


def test_pictures_of_a_draft(board, run):
    phone = run(LABELS, widgets=[{"id": "main", "name": "Main", "settings": LABEL}])
    saved(phone, pages=[[placed("saved")]])
    until(lambda: "view" in board.pages()[0][0])
    same = picture(phone, draft([placed("saved")]))
    assert same.headers["content-type"] == "image/png" and size(same.content) == (480, 320)
    assert board.count() == 1  # Nothing changed, so nothing runs twice.
    other = picture(phone, draft([placed("new")], width=320, height=480))
    assert size(other.content) == (320, 480) and board.count() == 2
    assert board.pages()[0][0]["view"]["value"] == "saved"
    second = board.phone("second")
    held = second.post("/api/admin/picture", json=draft([placed("theirs")]))
    assert held.status_code == 503 and "다른 기기" in held.json()["detail"]
    assert phone.post("/api/admin/picture", json=draft([placed(5)])).status_code == 422
    assert phone.post("/api/admin/picture", json=draft([placed("a")], width=99999)).status_code == 422
    assert board.client().post("/api/admin/picture", json=draft([placed("a")])).status_code == 401
    saved(phone, pages=[[placed("new")]])
    picture(phone, draft([placed("new")]))
    until(lambda: board.count() == 1)


def test_a_draft_ends_when_nobody_looks(board, run):
    phone = run(LABELS, widgets=[{"id": "main", "name": "Main", "settings": LABEL}])
    saved(phone, pages=[[placed("saved")]])
    picture(phone, draft([placed("new")]))
    assert board.count() == 2
    until(lambda: board.count() == 1, 45)
    picture(phone, draft([placed("new")]))
    assert board.count() == 2


def test_someone_else_can_draw_soon(board, run):
    phone = run(LABELS, widgets=[{"id": "main", "name": "Main", "settings": LABEL}])
    picture(phone, draft([placed("one")]))
    other, theirs = board.phone("other"), draft([placed("two")])
    assert other.post("/api/admin/picture", json=theirs).status_code == 503
    picture(other, draft([placed("one")]))  # The same runs already.
    until(lambda: other.post("/api/admin/picture", json=theirs).status_code in (200, 204), 15)


def test_a_missing_font_is_reported_and_forgiven(board, run):
    phone = run(LABELS, widgets=[{"id": "main", "name": "Main", "settings": LABEL}])
    fonts = board.home / ".local/share/nookboard/fonts"
    there = fonts.rename(fonts.with_name("elsewhere"))
    until(lambda: "view" in board.pages()[0][0])
    body = draft([placed("x")])
    answer = until(lambda: (a := phone.post("/api/admin/picture", json=body)).status_code != 204 and a)
    assert answer.status_code == 503 and "글꼴" in answer.json()["detail"]
    there.rename(fonts)
    picture(phone, body)


def test_pictures_of_samples(board, run):
    view = {"type": "text", "value": "sample", "size": 5}
    samples = {"now": "2026-12-24T09:41:00", "views": {"main": {"plain": view, "wave": {"type": "none"}}}}
    folder = add_plugin(board.plugins, "live", "import sys; sys.stdin.read()")
    (folder / "samples.json").write_text(json.dumps(samples))
    phone = run(None)
    path = "/api/admin/samples/live/main"
    first = phone.get(f"{path}/plain")
    assert size(first.content) == (480, 320)
    assert phone.get(f"{path}/plain", headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    for wrong in (f"{path}/wave", f"{path}/none", "/api/admin/samples/gone/main/plain"):
        assert phone.get(wrong).status_code == 404
    assert board.client().get(f"{path}/plain").status_code == 401


def test_fetching_again_restarts_only_what_uses_the_network(board, run):
    """Someone pulled the screen down. Only works where the store's address can be reached."""
    add_plugin(board.plugins, "other", ECHO)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        phone = run(SAY + "import time\nsay(at=time.time())\nsys.stdin.read()\n", permissions={"network": True})
        before = board.running()
        answer = board.display.post("/api/device/refresh")
        assert answer.status_code == 503 and "인터넷" in answer.json()["detail"]
        assert board.told() == before and status(phone)["status"] == "running"
        server.shutdown()


@pytest.mark.skipif(not (Path(os.environ.get("NOOKBOARD_PLUGINS", CORE.parent / "plugins")) / "clock").is_dir(), reason="needs the plugins repository")
def test_the_official_plugins_all_draw_something(board, run):
    source = Path(os.environ.get("NOOKBOARD_PLUGINS", CORE.parent / "plugins"))
    names = sorted(p.parent.name for p in source.glob("*/manifest.json"))
    for name in names:
        shutil.copytree(source / name, board.plugins / name)
    phone = run(None)
    assert [p["id"] for p in admin(phone)["plugins"]] == names and admin(phone)["plugin_errors"] == {}

    def settled():
        return all("loading" not in item for page in board.pages() for item in page)

    until(settled, 40)
    drawn = {p["id"] for p in admin(phone)["plugins"] if status(phone, p["id"])["status"] == "running"}
    assert {"clock", "calendar", "pi-status", "world-clock"} <= drawn
