"""Tests of a running server, over HTTP, that do not care what it is written in.

NOOKBOARD_SERVER is the command that starts it. Without it, the one that deploy/build.sh made is tested.
"""

import contextlib
import fcntl
import io
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import fakes
import httpx
import pytest

CORE = Path(__file__).resolve().parents[2]
SERVER = shlex.split(os.environ.get("NOOKBOARD_SERVER", f"{sys.executable} -m nookboard"))
PROGRAMS = ("nmcli", "wlr-randr", "grim", "ip", "ping", "systemctl", "systemd-run", "labwc")
SETTINGS = {"type": "object", "properties": {"size": {"type": "integer", "default": 3, "minimum": 1}}}
HOME = {"plugin": "demo", "widget": "main"}
KEYS = ("revision", "pages", "loop", "disabled", "plugin_settings", "screen", "night")

SAY = """
import json, os, sys
start = json.loads(sys.stdin.readline())
def show(index, view):
    print(json.dumps({"type": "view", "widget": index, "view": view}), flush=True)
def text(value):
    return {"type": "text", "value": value, "size": 5}
def say(**state):
    show(0, text(json.dumps(state)))
"""
ECHO = SAY + "say(start=start)\nsys.stdin.read()\n"

needs_sandbox = pytest.mark.skipif(not shutil.which("bwrap"), reason="needs bubblewrap")


def manifest(name, /, **overrides):
    return {
        "api": 1, "id": name, "name": name, "version": "0.1.0", "backend": {"runtime": "python", "entry": "main.py"},
        "widgets": [{"id": "main", "name": "Main", "settings": SETTINGS}],
    } | overrides


def add_plugin(root, name, code="", /, **overrides):
    """Write a plugin folder. Without code, it has no backend file."""
    folder = root / name
    (folder / "backend").mkdir(parents=True)
    if code is not None:
        (folder / "backend/main.py").write_text(code)
    (folder / "manifest.json").write_text(json.dumps(manifest(name, **overrides)))
    return folder


def pack(folder="extra", /, prefix="", extra=(), code="", **overrides):
    """A plugin as a ZIP file."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{prefix}manifest.json", json.dumps(manifest(folder, **overrides)))
        if code is not None:
            archive.writestr(f"{prefix}backend/main.py", code)
        for path, text in extra:
            archive.writestr(path, text)
    return data.getvalue()


def note(response):
    """Keep a list of what was answered, to see which parts of the API no test reaches."""
    if path := os.environ.get("CONTRACT_LOG"):
        with open(path, "a") as file:
            file.write(f"{response.request.method} {response.request.url.path} {response.status_code}\n")


def until(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.02)
    raise AssertionError("timed out")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def sandboxes(folder):
    """The outermost sandbox processes of the plugins under a folder."""
    found = {}
    for path in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            args = (path / "cmdline").read_bytes().split(b"\0")
            parent = int((path / "stat").read_text().rsplit(")", 1)[1].split()[1])
            if args[0].endswith(b"bwrap") and any(a.startswith(bytes(folder)) for a in args):
                found[int(path.name)] = parent
    return [pid for pid, parent in found.items() if parent not in found]


class Board:
    """One server with a home folder of its own, seen from its screen and from phones."""

    def __init__(self, path):
        self.path, self.home = path, path / "home"
        self.plugins, self.installed = path / "plugins", path / "installed"
        self.folder = self.home / ".config/nookboard"
        self.config, self.store = self.folder / "config.json", path / "store.zip"
        self.releases = path / "releases"
        self.arguments = ["--store", self.store.as_uri(), "--releases", self.releases.as_uri()]
        self.environment = {}
        self.process = None
        for folder in (self.plugins, self.folder, path / "bin", path / "run"):
            folder.mkdir(parents=True)
        self.state = path / "fakes.json"
        self.state.write_text(json.dumps(fakes.START))
        for name in PROGRAMS:
            (path / "bin" / name).symlink_to(Path(fakes.__file__).resolve())
        fonts = Path.home() / ".local/share/nookboard/fonts"  # As deploy/native.sh unpacks them.
        if fonts.is_dir():
            (self.home / ".local/share/nookboard").mkdir(parents=True)
            (self.home / ".local/share/nookboard/fonts").symlink_to(fonts)

    # The server

    def command(self, *args):
        return [
            *SERVER, *args, "--installed", str(self.installed), "--config", str(self.config),
            *(["--plugins", str(self.plugins)] if self.plugins else []),
        ]

    def surroundings(self):
        return {
            **os.environ, "PATH": f"{self.path / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.path / "run"), "FAKE_STATE": str(self.state), "PYTHONPATH": str(CORE), **self.environment,
        }

    def start(self):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log = open(self.path / "log.txt", "ab")
        self.process = subprocess.Popen(
            [*self.command("run"), "--host", "127.0.0.1", "--port", str(self.port), *self.arguments],
            cwd=CORE, env=self.surroundings(), stdout=self.log, stderr=self.log,
        )
        until(self._answers, 20)
        self.display = self.local((self.folder / "screen.token").read_text())
        return self

    def _answers(self):
        assert self.process.poll() is None, self.output()
        try:
            return httpx.get(f"{self.url}/admin").status_code == 200
        except httpx.TransportError:
            return False

    def output(self):
        return (self.path / "log.txt").read_text(errors="replace")

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
                raise AssertionError("the server did not stop") from None
        self.process = None

    def restart(self):
        self.stop()
        return self.start()

    # Who talks to it

    def client(self, **headers):
        return httpx.Client(base_url=self.url, headers=headers, timeout=30, event_hooks={"response": [note]})

    def local(self, token=""):
        return self.client(**{"X-Nookboard-Screen": token})

    def code(self):
        return self.display.post("/api/display/pairing").json()["code"]

    def phone(self, name="phone"):
        client = self.client()
        answer = client.post("/api/pair", json={"code": self.code(), "name": name})
        assert answer.status_code == 204, answer.text
        return client

    # What it says

    def pages(self):
        return self.display.get("/api/display/state").json()["pages"]

    def told(self, page=0, item=0):
        """What the plugin at this place says that it was told, with the ECHO code or another that uses say()."""
        shown = self.pages()
        if len(shown) <= page or "view" not in shown[page][item] or shown[page][item]["stale"]:
            return None
        return json.loads(shown[page][item]["view"]["value"])

    def running(self, page=0, item=0):
        return until(lambda: self.told(page, item))

    def count(self):
        return len(sandboxes(self.path))

    # The system around it

    def system(self, **changes):
        """The state of the fake programs, after changing it."""
        with open(self.state, "r+") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            state = json.load(file) | changes
            file.seek(0)
            file.truncate()
            json.dump(state, file, ensure_ascii=False)
        return state

    def calls(self, name):
        return [call[1:] for call in self.system()["calls"] if call[0] == name]


def admin(phone):
    return phone.get("/api/admin/state").json()


def save(phone, **changes):
    state = admin(phone)
    return phone.put("/api/admin/config", json={key: state[key] for key in KEYS} | changes)


def saved(phone, **changes):
    answer = save(phone, **changes)
    assert answer.status_code == 200, answer.text
    return answer.json()


def publish(board, *plugins, extra=()):
    """Write a repository archive the way GitHub packs it: everything under one top folder."""
    with zipfile.ZipFile(board.store, "w") as archive:
        archive.writestr("plugins-main/README.md", "# Plugins")
        for name, version in plugins:
            archive.writestr(f"plugins-main/{name}/manifest.json", json.dumps(manifest(name, version=version)))
            archive.writestr(f"plugins-main/{name}/backend/main.py", f"# {name} {version}")
        for path, text in extra:
            archive.writestr(path, text)


def offer_core(board, version="99.0.0"):
    folder = board.releases / "latest/download"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "release.json").write_text(json.dumps(
        {"version": version, "sha256": "", "packages": [], "notes": "what is new"}))
