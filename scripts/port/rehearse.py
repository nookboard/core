#!/usr/bin/env python3
"""Update between releases on a system that is set up like a Pi, with systemd and a desktop without a monitor.

Usage, as the user of that desktop: rehearse.py <releases folder> <scenario>

The releases folder has old.tar.gz and new.tar.gz with their release.json, as deploy/release.py makes them.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

CORE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CORE / "tests/contract"))

import harness  # noqa: E402
import httpx  # noqa: E402

HOME, SOURCES = Path.home(), Path(sys.argv[1])
ROOT, CONFIG = HOME / ".local/share/nookboard/core", HOME / ".config/nookboard"
PUBLISHED = HOME / "releases"
URL = "http://127.0.0.1:8080"
KEYS = ("pages", "loop", "night", "disabled", "plugin_settings", "screen", "secrets", "devices", "installed", "can_undo")
# These programs pass the check of the updater, and then do not work. Each damages the settings first.
DAMAGE = 'echo "[]" > "$HOME/.config/nookboard/config.json"; rm -f "$HOME/.config/nookboard/devices.json"'
BROKEN = {
    "crashes": f"{DAMAGE}; exit 1",
    "hangs": f"{DAMAGE}; exec sleep 1000",
    # Answers, but as another version than the one that was installed.
    "lies": 'exec "$(dirname "$0")/real" "$@"',
}


def run(*command, **more):
    return subprocess.run(command, check=True, text=True, capture_output=True, **more).stdout.strip()


def say(text):
    print(f"{time.monotonic() - BEGAN:5.0f}s  {text}", flush=True)


def publish(archive, info):
    """Make this the newest release."""
    folder = PUBLISHED / f"download/v{info['version']}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "nookboard.tar.gz").write_bytes(archive)
    latest = PUBLISHED / "latest/download"
    latest.mkdir(parents=True, exist_ok=True)
    (latest / "release.json").write_text(json.dumps(info | {"sha256": hashlib.sha256(archive).hexdigest()}))


def release(name):
    return (SOURCES / f"{name}.tar.gz").read_bytes(), json.loads((SOURCES / f"{name}.json").read_text())


def broken(how, version):
    """The new release with something wrong in it."""
    archive, info = release("new")
    data = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(archive)) as source, tarfile.open(fileobj=data, mode="w:gz") as target:
        for entry in source:
            content = source.extractfile(entry).read() if entry.isfile() else None
            if entry.name.startswith("bin/"):
                if how == "misses this processor":
                    continue
                real = tarfile.TarInfo(entry.name.replace("/nookboard", "/real"))
                real.size, real.mode = len(content), 0o755
                target.addfile(real, io.BytesIO(content))
                content = f'#!/bin/sh\nif [ "$1" = check ]; then echo {version}; exit; fi\n{BROKEN[how]}\n'.encode()
                entry.size = len(content)
            elif entry.name == "nookboard/__init__.py":
                content = content.replace(info["version"].encode(), version.encode())
                entry.size = len(content)
            target.addfile(entry, io.BytesIO(content) if content is not None else None)
    return data.getvalue(), info | {"version": version}


def install(name):
    """The first installation, the way install.py does it."""
    archive, info = release(name)
    publish(archive, info)
    stage = HOME / "stage"
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(stage, filter="data")
    # All starts of the server look here for releases, whatever unit the versions bring along.
    extra = HOME / ".config/systemd/user/nookboard.service.d"
    extra.mkdir(parents=True)
    program = f"{ROOT}/current/.venv/bin/python -m nookboard"
    (extra / "releases.conf").write_text(f"[Service]\nExecStart=\nExecStart={program} --releases {PUBLISHED.as_uri()}\n")
    run("/usr/bin/python3", "-m", "nookboard.updater", "--releases", PUBLISHED.as_uri(), cwd=stage)
    shutil.rmtree(stage)
    return info["version"]


def health():
    token = (CONFIG / "screen.token").read_text()
    try:
        return httpx.get(f"{URL}/api/device/health", headers={"X-Nookboard-Screen": token}).json()
    except (httpx.TransportError, ValueError):
        return None


def set_up():
    """Everything that people would not want to lose. Returns their phone."""
    token = (CONFIG / "screen.token").read_text()
    code = httpx.post(f"{URL}/api/display/pairing", headers={"X-Nookboard-Screen": token}).json()["code"]
    phone = httpx.Client(base_url=URL, timeout=30)
    assert phone.post("/api/pair", json={"code": code, "name": "내 휴대폰"}).status_code == 204
    say_secret = harness.SAY + "say(secret=start['secrets'].get('key'), size=start['widgets'][0]['settings']['size'])\nsys.stdin.read()\n"
    plugin = harness.pack("extra", code=say_secret, secrets={"key": {"title": "Key"}})
    assert phone.post("/api/admin/plugins", content=plugin).status_code == 200
    assert phone.put("/api/admin/plugins/extra/secrets/key", json={"value": "not a real secret"}).status_code == 204
    harness.saved(phone, pages=[[{"plugin": "extra", "widget": "main", "settings": {"size": 7}}], []])
    harness.saved(phone, loop=False, night={"enabled": True, "start": "22:30", "end": "06:10"})
    return phone


def told(phone):
    """What the plugin shows, which needs the settings, the secret and the sandbox."""
    pages = phone.get("/api/display/state", headers={"X-Nookboard-Screen": (CONFIG / "screen.token").read_text()}).json()["pages"]
    return json.loads(pages[0][0]["view"]["value"]) if "view" in pages[0][0] else None


def look(phone):
    state = harness.admin(phone)
    return {key: state[key] for key in KEYS}


def unit(name, field):
    return run("systemctl", "--user", "show", name, "-p", field, "--value")


def expect(version, phone, before):
    """This version runs, on the screen too, and knows everything."""
    assert health() == {"version": version, "display": True}
    assert (ROOT / "current").resolve().name == version
    assert unit("nookboard-kiosk.service", "ActiveState") == "active"
    assert look(phone) == before, (look(phone), before)
    assert harness.until(lambda: told(phone), 20) == {"secret": "not a real secret", "size": 7}
    for file in CONFIG.iterdir():
        assert file.stat().st_mode & 0o777 == 0o600, file
    pid = unit("nookboard.service", "MainPID")
    size = re.search(r"^Pss:\s+(\d+)", Path(f"/proc/{pid}/smaps_rollup").read_text(), re.MULTILINE)[1]
    say(f"{version} runs with all settings, and the server uses {int(size) / 1024:.1f} MB")


def press(phone, button):
    """Update or go back from the admin page, and wait for the outcome."""
    status = ROOT / "status.json"
    answer = phone.post(f"/api/admin/core/{button}")
    assert answer.status_code == 204, answer.text
    result = harness.until(lambda: (s := json.loads(status.read_text()))["state"] != "running" and s, 400)
    say(f"{button}: {result['message'].splitlines()[0][:110]}")
    return result["state"]


def there_and_back():
    old = install("old")
    phone = begin()
    expect(old, phone, before := look(phone))
    archive, info = release("new")
    publish(archive, info)
    assert press(phone, "update") == "done"
    expect(info["version"], phone, before)
    assert press(phone, "back") == "done"
    expect(old, phone, before)
    assert press(phone, "update") == "done"
    expect(info["version"], phone, before)
    # And the new one restarts itself in place.
    pid = unit("nookboard.service", "MainPID")
    boot = harness.admin(phone)["boot"]
    assert phone.post("/api/admin/restart").status_code == 204
    harness.until(lambda: health() and harness.admin(phone)["boot"] != boot, 20)
    harness.until(lambda: health()["display"], 20)
    assert unit("nookboard.service", "MainPID") == pid
    expect(info["version"], phone, before)


def recovers(first, how):
    version = install(first)
    phone = begin()
    before = look(phone)
    publish(*broken(how, "9.9.9"))
    assert press(phone, "update") == "failed"
    harness.until(lambda: (now := health()) and now["display"], 30)
    expect(version, phone, before)


def begin():
    """Start the display, as logging in to the desktop would."""
    phone = set_up()
    run("systemctl", "--user", "start", "nookboard-kiosk.service")
    harness.until(lambda: health()["display"], 90)
    harness.until(lambda: told(phone), 20)
    return phone


BEGAN = time.monotonic()
os.umask(0o022)
if sys.argv[2] == "there and back":
    there_and_back()
else:
    recovers(*sys.argv[2].split(" ", 1))
say(f"passed: {sys.argv[2]}")
