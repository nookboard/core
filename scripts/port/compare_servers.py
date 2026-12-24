#!/usr/bin/env python3
"""Ask the Python and the Rust server the same questions, and compare the whole answers.

Usage: compare_servers.py <core with the Python server> <plugins folder>

Both run all official plugins with the same settings and the same fake system around them.
"""

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CORE / "tests/contract"))

import harness  # noqa: E402

VERSIONS = [re.search('__version__ = "(.*)"', Path(core, "nookboard/__init__.py").read_text())[1] for core in (sys.argv[1], CORE)]

# What differs between any two runs.
CHANGING = {"boot", "created", "code", "uptime", "disk_free", "disk_total", "temperature", "checked", "qr", "modules", "url", "address"}


def steady(value, key=""):
    """The same answer without what differs between any two runs."""
    if key in CHANGING:
        return type(value).__name__
    if isinstance(value, dict):
        named = {k: steady(v, k) for k, v in value.items()}
        # Ids of devices and codes are random. Those of plugins are not.
        return {k: "random" if k in ("id", "pairing") and re.fullmatch("[0-9a-f]{8}", str(v)) else v for k, v in named.items()}
    if value in ("starting", "running"):
        return "alive"  # Which of them is a matter of milliseconds.
    if value in VERSIONS:
        return "version"
    return [steady(item) for item in value] if isinstance(value, list) else value


def answer(response):
    kind = response.headers.get("content-type", "").partition(";")[0]
    body = steady(response.json()) if kind == "application/json" and response.content else len(response.content)
    if response.status_code == 422 and isinstance(body, dict) and isinstance(body["detail"], list):
        body = "malformed"  # For programs. The words differ.
    return [response.status_code, kind, body]


def questions(board, plugins):
    """Every request, and its answer without the changing parts."""
    names = sorted(path.parent.name for path in plugins.glob("*/manifest.json"))
    phone, screen, stranger = board.phone(), board.display, board.client()
    found = {}

    def ask(client, method, path, **more):
        found[f"{len(found)} {method} {path} {str(more)[:200]}"] = answer(client.request(method, path, **more))

    def read_all():
        for path in ("state", "backends", "devices", "display", "undo", "updates", "calibration"):
            ask(phone, "GET", f"/api/admin/{path}")
        for path in ("status", "facts", "wifi", "networks", "diagnosis", "updates"):
            ask(screen, "GET", f"/api/device/{path}")

    def drawn():
        return all("loading" not in item for page in board.pages() for item in page)

    harness.until(drawn, 60)
    read_all()
    state = harness.admin(phone)
    settings = {key: state[key] for key in harness.KEYS}
    manifests = {plugin["id"]: plugin for plugin in state["plugins"]}

    # Settings, right and wrong ones
    for name in names:
        for widget in manifests[name]["widgets"]:
            for key, spec in widget["settings"].get("properties", {}).items():
                for value in (None, 5, "x" * 300, "", True, [], spec.get("default")):
                    page = [{"plugin": name, "widget": widget["id"], "settings": {key: value}}]
                    draft = settings | {"pages": [page], "revision": "old"}
                    ask(phone, "PUT", "/api/admin/config", json=draft)
                    draft = {"pages": [page], "disabled": [name], "plugin_settings": {}, "page": 0, "width": 480, "height": 320}
                    answered = answer(phone.post("/api/admin/picture", json=draft))
                    # The plugin's complaint about a value is in the words of a library.
                    if answered[0] == 422:
                        answered[2] = re.sub(r" [^ ]* .*", "", answered[2]["detail"]) if isinstance(answered[2], dict) else answered[2]
                    found[f"{len(found)} picture {name} {key} {str(value)[:9]}"] = answered
        for theme in ("plain", "wave", "none"):
            ask(phone, "GET", f"/api/admin/samples/{name}/{manifests[name]['widgets'][0]['id']}/{theme}")
        for file in ("cities.json", "places.py", "manifest.json", "samples.json"):
            ask(phone, "GET", f"/api/admin/plugins/{name}/choices/{file}")

    # Requests that make no sense
    for path in ("/", "/admin", "/static/admin.js", "/static/admin.css", "/static/none", "/static/../app.py", "/none", "/api/none", "/api/admin/none"):
        for client in (phone, screen, stranger):
            ask(client, "GET", path)
    for path in ("/api/pair", "/api/admin/display", "/api/admin/config", "/api/admin/picture", "/api/device/connect", "/api/device/display"):
        for body in ("", "{", "[]", "{}", "null", '{"code": 5}', '{"revision": "a", "page": -1}', '{"loop": true}'):
            for client in (phone, screen):
                method = "PUT" if path in ("/api/admin/config", "/api/device/display") else "POST"
                ask(client, method, path, content=body, headers={"Content-Type": "application/json"})
    for host in ("evil.example", "pi.local", "8.8.8.8", "[::1]"):
        ask(phone, "GET", "/api/admin/state", headers={"Host": host})

    # Changes
    saved = settings | {"pages": [[{"plugin": "clock", "widget": "digital"}], []], "loop": False, "disabled": ["calendar"]}
    ask(phone, "PUT", "/api/admin/config", json=saved)
    read_all()
    ask(phone, "POST", "/api/admin/undo")
    read_all()
    # Without the plugin that shows the load of this machine.
    calm = {key: harness.admin(phone)[key] for key in harness.KEYS} | {"disabled": ["pi-status"]}
    ask(phone, "PUT", "/api/admin/config", json=calm)
    harness.until(drawn, 60)
    ask(screen, "POST", "/api/display/pairing")
    ask(screen, "GET", "/api/display/state?page=0&dark=1")
    ask(phone, "GET", "/api/admin/display")
    files = {path.name: json.loads(path.read_text()) for path in board.folder.glob("*.json*")}
    files["devices.json"] = [device | {"token_hash": len(device["token_hash"])} for device in files["devices.json"]]
    found["files"] = steady(files)
    found["order"] = [json.dumps(files[name]) for name in ("config.json", "config.json.bak")]  # Also that of the keys.
    found["modes"] = {path.name: oct(path.stat().st_mode) for path in sorted(board.folder.iterdir())}
    return found


def main():
    old, plugins = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    answers = []
    for core in (old, CORE):
        harness.CORE = core
        with tempfile.TemporaryDirectory() as tmp:
            board = harness.Board(Path(tmp, "board"))
            for path in plugins.glob("*/manifest.json"):
                shutil.copytree(path.parent, board.plugins / path.parent.name)
            harness.publish(board, ("clock", "9.0.0"))
            board.start()
            try:
                answers.append(questions(board, plugins))
            finally:
                board.stop()
    python, rust = answers
    wrong = [key for key in python | rust if python.get(key) != rust.get(key)]
    print(f"{len(python)} answers, {len(wrong)} differences")

    def differences(a, b, place=""):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in a | b:
                yield from differences(a.get(key, "(missing)"), b.get(key, "(missing)"), f"{place}.{key}")
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            for index, pair in enumerate(zip(a, b)):
                yield from differences(*pair, f"{place}.{index}")
        elif a != b:
            yield f"  {place}: {str(a)[:150]} | {str(b)[:150]}"

    for key in wrong[: int(os.environ.get("SHOW", 25))]:
        print(key, *list(differences(python.get(key), rust.get(key)))[:6], sep="\n")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
