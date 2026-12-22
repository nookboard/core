import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest
from conftest import SETTINGS, add_plugin
from test_install import pack

from nookboard import backends

pytestmark = pytest.mark.skipif(not shutil.which("bwrap"), reason="needs bubblewrap")

SAY = """
import json, os, sys
start = json.loads(sys.stdin.readline())
def say(**state):
    print(json.dumps({"type": "state", "state": state}))
"""
ECHO = SAY + "say(start=start)\nsys.stdin.read()\n"


def add_backend(root, name, code, network=False, **overrides):
    add_plugin(root, name, backend={"module": "main.py", "network": network}, **overrides)
    (root / name / "backend").mkdir()
    (root / name / "backend" / "main.py").write_text(code)


def processes(folder):
    """The sandboxes started for plugins under this folder, without the processes inside them."""
    found = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().split(b"\0")
            parent = int((path.parent / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except OSError:
            continue
        if args[0] == b"bwrap" and parent == os.getpid() and any(a.startswith(bytes(folder)) for a in args):
            found.append(int(path.parent.name))
    return found


def until(check, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.02)
    raise AssertionError("timed out")


class Live:
    """A board whose backends really run. All clients share its event loop."""

    def __init__(self, board, monkeypatch):
        self.board = board
        self.made = []
        original = backends.Backends

        def make():
            self.made.append(original())
            return self.made[-1]

        monkeypatch.setattr("nookboard.app.Backends", make)

    def __enter__(self):
        self.board.start()
        self.board.display.__enter__()
        self.phone = self.board.remote()
        self.phone.portal = self.board.display.portal
        self.phone.post("/api/pair", json={"code": self.board.code(), "name": "phone"})
        return self

    def __exit__(self, *exc):
        self.board.display.__exit__(*exc)

    def backend(self, name="live"):
        return self.made[-1].get(name)

    def running(self, name="live"):
        backend = self.backend(name)
        return until(lambda: backend.status == "running" and backend.state)

    def admin(self):
        return self.phone.get("/api/admin/state").json()

    def save(self, **changes):
        state = self.admin()
        body = {k: state[k] for k in ("revision", "pages", "loop", "disabled", "plugin_settings", "screen")}
        response = self.phone.put("/api/admin/config", json=body | changes)
        assert response.status_code == 200, response.text
        return response.json()

    def count(self):
        return len(processes(self.board.path))


@pytest.fixture
def live(board, monkeypatch):
    return Live(board, monkeypatch)


def test_backend_gets_settings_and_reports_state(live):
    add_backend(live.board.plugins, "live", ECHO, settings=SETTINGS)
    with live:
        start = live.running()["start"]
        assert start == {
            "type": "start", "settings": {"size": 3}, "secrets": {},
            "widgets": [{"widget": "main", "settings": {"size": 3}}],
        }
        assert live.admin()["backends"] == {"live": {"status": "running", "error": None}}
        assert live.count() == 1
    assert live.count() == 0


def test_display_and_preview_follow_the_state(live):
    code = SAY + """
import time
say(n=1)
time.sleep(0.5)
say(n=2)
sys.stdin.read()
"""
    add_backend(live.board.plugins, "live", code)
    with live:
        def view():
            return live.board.display.get("/api/display/state").json()["backends"]["live"]

        first = until(lambda: view()["state"] == {"n": 1} and view())
        assert first["status"] == "running" and first["error"] is None and 0 <= first["age"] < 5
        second = until(lambda: view()["state"] == {"n": 2} and view())
        assert second["version"] > first["version"]
        assert view()["version"] == second["version"]
        assert "demo" not in live.board.display.get("/api/display/state").json()["backends"]

        path = live.admin()["preview"].replace("/display", "/backends")
        preview = live.phone.get(path)
        assert preview.json()["live"]["state"] == {"n": 2}
        assert preview.headers["access-control-allow-origin"] == "*"

        live.save(disabled=["live"])
        assert view()["status"] == "stopped" and view()["state"] is None
        stopped = view()["version"]
        live.save(loop=False)
        assert view()["version"] == stopped


def test_admin_sees_status_but_not_the_data(live):
    add_backend(live.board.plugins, "live", ECHO)
    with live:
        live.running()
        assert live.phone.get("/api/admin/backends").json() == {"live": {"status": "running", "error": None}}
        assert live.board.remote("192.168.0.77").get("/api/admin/backends").status_code == 401


def test_runs_only_while_a_widget_is_on_the_display(live):
    add_backend(live.board.plugins, "live", ECHO)
    with live:
        live.running()
        live.save(disabled=["live"])
        until(lambda: live.count() == 0)
        assert live.backend().status == "stopped"
        live.save(disabled=[])
        live.running()
        live.save(pages=[[{"plugin": "demo", "widget": "main"}]])
        until(lambda: live.count() == 0)
        live.phone.post("/api/admin/undo")
        live.running()
        assert live.count() == 1


def test_only_changes_it_can_see_restart_it(live):
    add_backend(live.board.plugins, "live", ECHO)
    with live:
        live.running()
        before = processes(live.board.path)
        live.save(loop=False)
        live.phone.post("/api/admin/reload")
        assert processes(live.board.path) == before
        for size in (5, 6, 7):  # Faster than a process can be replaced.
            live.save(pages=[[{"plugin": "live", "widget": "main", "settings": {"size": size}}]])
        until(lambda: live.backend().state["start"]["widgets"][0]["settings"] == {"size": 7})
        until(lambda: live.count() == 1)
        assert processes(live.board.path) != before


def test_installing_updating_and_removing(live, tmp_path):
    info = {"backend": {"module": "main.py"}}

    def upload(version):
        code = SAY + f"say(code={version})\nsys.stdin.read()\n"
        return live.phone.post("/api/admin/plugins", content=pack(
            tmp_path, "live", extra=[("backend/main.py", code)], **info))

    with live:
        # The packed folder has no backend file until it is in the archive.
        assert upload(1).status_code == 200
        assert live.running() == {"code": 1}
        assert upload(2).status_code == 200
        until(lambda: live.backend().state == {"code": 2})
        until(lambda: live.count() == 1)
        live.phone.delete("/api/admin/plugins/live")
        until(lambda: live.count() == 0)
        missing = live.phone.post("/api/admin/plugins", content=pack(tmp_path, "live", **info))
        assert missing.status_code == 422 and "backend/main.py" in missing.text


def test_waits_for_settings_that_no_longer_fit(live):
    needs_url = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    add_backend(live.board.plugins, "live", ECHO, settings=needs_url)
    with live:
        assert live.backend().status == "setup" and "url" in live.backend().error
        assert live.count() == 0
        live.save(plugin_settings={"live": {"url": "http://x"}})
        assert live.running()["start"]["settings"] == {"url": "http://x"}


def test_crashing_backend_is_retried_with_growing_delays(live, monkeypatch):
    waits = []
    sleep = backends.asyncio.sleep

    async def record(seconds):
        waits.append(seconds)
        await sleep(0)

    monkeypatch.setattr(backends.asyncio, "sleep", record)
    monkeypatch.setattr(backends, "LAST_RETRY", 4)
    add_backend(live.board.plugins, "live", "import sys; sys.exit(3)")
    with live:
        until(lambda: len(waits) >= 4)
        assert waits[:4] == [1, 2, 4, 4]
        assert live.backend().status == "error" and "코드 3" in live.backend().error


def test_strange_output_is_survived(live, caplog):
    code = SAY + r"""
print("debugging")
print("[" * 50000)
print('{"type": "state", "state": {"x": NaN}}')
print('{"type": "state", "state": {"x": 1e999}}')
print('{"type": "state", "state": {"x": "\\ud800"}}')
print('{"type": "state", "state": []}')
print("to stderr", file=sys.stderr)
print("x" * 100_000, file=sys.stderr)
say(ok=True)
sys.stdin.read()
"""
    add_backend(live.board.plugins, "live", code)
    with live:
        assert live.running() == {"ok": True}
        until(lambda: "to stderr" in caplog.text)
        assert "debugging" in caplog.text


def test_error_keeps_the_last_state(live):
    code = SAY + 'say(n=1)\nprint(json.dumps({"type": "error", "message": "bad token"}))\nsys.stdin.read()\n'
    add_backend(live.board.plugins, "live", code)
    with live:
        until(lambda: live.backend().error == "bad token")
        assert live.backend().status == "error" and live.backend().state == {"n": 1}


def test_endless_line_ends_the_process(live):
    add_backend(live.board.plugins, "live", "while True: print('x' * 100_000, end='')")
    with live:
        until(lambda: "64KB" in (live.backend().error or ""))


def test_stubborn_backend_is_killed_and_never_doubled(live, monkeypatch):
    monkeypatch.setattr(backends, "STOP_TIMEOUT", 0.3)
    add_backend(live.board.plugins, "live", SAY + "import time\nsay(start=start)\nwhile True: time.sleep(1)\n")
    with live:
        live.running()
        live.save(pages=[[{"plugin": "live", "widget": "main", "settings": {"size": 9}}]])
        most = 0

        def replaced():
            nonlocal most
            most = max(most, live.count())
            return live.backend().state["start"]["widgets"][0]["settings"] == {"size": 9}

        until(replaced)
        assert most == 1
    assert live.count() == 0


def test_flooding_backend_can_be_stopped(live):
    add_backend(live.board.plugins, "live", SAY + "say(ok=1)\nwhile True: print('{}' + ' ' * 5000)\n")
    with live:
        live.running()
    assert live.count() == 0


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
say(home=os.path.exists(HOME), config=os.path.exists(CONFIG), run=os.path.exists("/run"),
    processes=len([p for p in os.listdir("/proc") if p.isdigit()]), app=writable("/app/x"), tmp=writable("/tmp/x"),
    secret="NB_TEST" in os.environ, connects=connects(PORT), temperature=os.path.isdir("/sys/class"))
sys.stdin.read()
"""


@pytest.mark.parametrize("network", [False, True])
def test_sandbox(live, monkeypatch, network):
    monkeypatch.setenv("NB_TEST", "1")
    with socket.create_server(("127.0.0.1", 0)) as server:
        values = {"HOME": str(Path.home()), "CONFIG": str(live.board.path), "PORT": server.getsockname()[1]}
        code = "".join(f"{k} = {json.dumps(v)}\n" for k, v in values.items()) + PROBE
        add_backend(live.board.plugins, "live", code, network=network)
        with live:
            assert live.running() == {
                "home": False, "config": False, "run": False, "processes": 2, "app": False, "tmp": True,
                "secret": False, "connects": network, "temperature": True,
            }


def test_missing_bubblewrap_is_explained(live, monkeypatch):
    monkeypatch.setattr(backends, "sandbox", lambda launch: ["bwrap-is-not-here"])
    add_backend(live.board.plugins, "live", ECHO)
    with live:
        until(lambda: "bubblewrap" in (live.backend().error or ""))


def test_backend_files_are_not_served(live):
    add_backend(live.board.plugins, "live", ECHO)
    live.board.start()
    for path in ("backend/main.py", "../backend/main.py", "%2e%2e/backend/main.py"):
        assert live.board.display.get(f"/plugins/live/{path}").status_code == 404


def test_nothing_is_left_when_the_core_is_killed(tmp_path):
    (tmp_path / "main.py").write_text("import time; print(1); time.sleep(60)")
    launch = backends.Launch(tmp_path, "main.py", False, "{}", 0)
    script = f"import subprocess, time; subprocess.Popen({backends.sandbox(launch)!r}); time.sleep(60)"
    core = subprocess.Popen(["python3", "-c", script], stdout=subprocess.PIPE)
    core.stdout.readline()
    core.kill()
    core.wait()
    marker = str(tmp_path).encode()
    until(lambda: not any(marker in _read(p) for p in Path("/proc").glob("[0-9]*/cmdline")))


def _read(path):
    try:
        return path.read_bytes()
    except OSError:
        return b""
