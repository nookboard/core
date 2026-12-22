import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile

import pytest

from nookboard import __version__
from nookboard import updater
from nookboard.updater import Core, UpdateError

# Stands in for the core of a release. 0.2 cannot read settings that mention the future.
MAIN = """
import sys
from pathlib import Path
from nookboard import __version__
if "future" in Path(sys.argv[-1]).read_text() and __version__.startswith("0.2."):
    sys.exit("unreadable")
print(__version__)
"""


class FakeServices:
    def __init__(self, unit, config):
        self.unit, self.config = unit, config
        self.running = self.display = False
        self.broken = set()  # Versions that do not start.
        self.started = []

    def save(self):
        return {self.unit: self.unit.read_text() if self.unit.exists() else None}

    def restore(self, saved):
        self.unit.write_text(saved[self.unit]) if saved[self.unit] else self.unit.unlink(missing_ok=True)

    def install(self, core):
        self.unit.write_text(str(core))

    def display_runs(self):
        return self.display

    def stop(self):
        self.running = self.display = False

    def start(self, display):
        self.running, self.display = True, display
        self.started.append(self.unit.read_text())

    def problem(self, version, display):
        # A new version may already have rewritten the settings by the time it turns out to be broken.
        if version == "0.3.0":
            self.config.write_text('"future"')
        return "broken" if version in self.broken else None


class TestCore(Core):
    __test__ = False

    def _packages(self, folder):
        python = folder / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        python.chmod(0o755)


class Pi:
    def __init__(self, path):
        self.releases, self.root = path / "releases", path / "core"
        self.config = path / "config/config.json"
        self.config.parent.mkdir()
        self.config.write_text('"mine"')
        self.services = FakeServices(path / "unit", self.config)
        self.core = TestCore(self.root, self.config.parent, self.services, self.releases.as_uri())

    def publish(self, version, inside=None, packages=(), extra=()):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            files = {"nookboard/__init__.py": f'__version__ = "{inside or version}"', "nookboard/__main__.py": MAIN}
            for name, text in [*files.items(), *extra]:
                info = tarfile.TarInfo(name)
                info.size = len(text.encode())
                archive.addfile(info, io.BytesIO(text.encode()))
        release = {
            "version": version, "sha256": hashlib.sha256(data.getvalue()).hexdigest(),
            "packages": list(packages), "notes": "",
        }
        for folder in (self.releases / "latest/download", self.releases / f"download/v{version}"):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "nookboard.tar.gz").write_bytes(data.getvalue())
            (folder / "release.json").write_text(json.dumps(release))

    def update(self, version, **more):
        self.publish(version, **more)
        self.core.update()

    @property
    def versions(self):
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and not p.is_symlink())


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


def test_updates_keep_the_version_before(pi):
    pi.update("0.2.0")
    assert (pi.core.current.name, pi.core.previous) == ("0.2.0", None)
    pi.services.display = True
    pi.update("0.9.0")
    pi.update("0.10.0")
    assert (pi.core.current.name, pi.core.previous.name) == ("0.10.0", "0.9.0")
    assert pi.versions == ["0.10.0", "0.9.0"]
    assert pi.services.running and pi.services.display
    # The services must follow the link, not one version.
    assert set(pi.services.started) == {str(pi.root / "current")}


def test_nothing_happens_without_a_newer_version(pi):
    pi.update("0.2.0")
    pi.update("0.2.0")
    pi.update("0.1.9")
    assert pi.versions == ["0.2.0"] and len(pi.services.started) == 1


def test_broken_version_is_undone_with_its_settings(pi):
    pi.update("0.2.0")
    pi.services.display, pi.services.broken = True, {"0.3.0"}
    with pytest.raises(UpdateError, match="broken"):
        pi.update("0.3.0")
    assert pi.core.current.name == "0.2.0" and pi.versions == ["0.2.0"]
    assert pi.config.read_text() == '"mine"'
    assert pi.services.running and pi.services.display


def test_broken_first_installation_brings_the_development_folder_back(pi):
    pi.services.unit.write_text("development")
    pi.services.broken = {"0.2.0"}
    with pytest.raises(UpdateError):
        pi.update("0.2.0")
    assert pi.core.current is None
    assert pi.services.running and pi.services.started[-1] == "development"


def test_going_back_keeps_settings_that_the_older_version_can_read(pi):
    pi.update("0.2.0")
    pi.update("0.2.1")
    pi.config.write_text('"changed since"')
    pi.core.back()
    assert (pi.core.current.name, pi.core.previous.name) == ("0.2.0", "0.2.1")
    assert pi.config.read_text() == '"changed since"'


def test_going_back_restores_settings_that_the_older_version_cannot_read(pi):
    pi.update("0.2.0")
    pi.update("0.3.0")
    assert "future" in pi.config.read_text()
    pi.core.back()
    assert pi.core.current.name == "0.2.0" and pi.config.read_text() == '"mine"'


def test_going_back_needs_a_version_before(pi):
    pi.update("0.2.0")
    with pytest.raises(UpdateError):
        pi.core.back()


@pytest.mark.parametrize("change", [
    {"inside": "0.2.5"},
    {"packages": ["no-such-package-for-nookboard"]},
    {"extra": [("../../escaped", "")]},
])
def test_bad_release_changes_nothing(pi, change):
    pi.update("0.2.0")
    with pytest.raises(UpdateError):
        pi.update("0.3.0", **change)
    assert pi.versions == ["0.2.0"] and len(pi.services.started) == 1
    assert not (pi.root.parent / "escaped").exists()


def test_damaged_download_is_refused(pi):
    pi.publish("0.2.0")
    (pi.releases / "download/v0.2.0/nookboard.tar.gz").write_bytes(b"cut off")
    with pytest.raises(UpdateError, match="손상"):
        pi.core.update()
    assert pi.versions == []


@pytest.mark.parametrize("text", ["{oops", "[]", '{"version": "../../x", "sha256": "", "packages": [], "notes": ""}'])
def test_unreadable_release_information_is_refused(pi, text):
    pi.publish("0.2.0")
    (pi.releases / "latest/download/release.json").write_text(text)
    with pytest.raises(UpdateError, match="배포 정보"):
        pi.core.update()


def test_only_one_update_at_a_time(pi):
    pi.publish("0.2.0")
    with pi.core._alone(), pytest.raises(UpdateError, match="이미"):
        pi.core.update()


def test_progress_tells_how_an_update_goes(pi, monkeypatch):
    assert pi.core.progress() is None
    seen = []
    monkeypatch.setattr(pi.services, "stop", lambda: seen.append(pi.core.progress()["state"]))
    pi.update("0.2.0")
    assert seen == ["running"]
    assert pi.core.progress() == {"state": "done", "message": "0.2.0 버전으로 업데이트했습니다"}
    pi.services.broken = {"0.3.0"}
    with pytest.raises(UpdateError):
        pi.update("0.3.0")
    assert pi.core.progress()["state"] == "failed" and "broken" in pi.core.progress()["message"]


def test_launched_updater_is_separate_and_only_one(pi, monkeypatch):
    pi.update("0.2.0")
    calls = []
    monkeypatch.setattr(updater, "run", lambda *command, **_: calls.append(command))
    pi.core.launch(back=True)
    assert calls[0][:2] == ("systemd-run", "--user") and calls[0][-1] == "--back"
    with pytest.raises(UpdateError, match="이미"):
        pi.core.launch()
    assert len(calls) == 1

    # It never took the lock, or lost it to a power cut.
    os.utime(pi.root / "status.json", (0, 0))
    assert "끊겼" in pi.core.progress()["message"]
    pi.core.launch()
    assert len(calls) == 2


def test_updater_that_cannot_start_is_reported(pi, monkeypatch):
    pi.update("0.2.0")

    def run(*_, **__):
        raise UpdateError("no systemd")

    monkeypatch.setattr(updater, "run", run)
    with pytest.raises(UpdateError):
        pi.core.launch()
    assert "no systemd" in pi.core.progress()["message"]


def test_copied_settings_are_private(pi):
    pi.config.chmod(0o600)
    pi.update("0.2.0")
    copy = pi.core.current / "config-before"
    assert copy.stat().st_mode & 0o077 == 0 and (copy / "config.json").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("name", [None, "config.json", "devices.json", "secrets.json"])
def test_check_command_tells_whether_the_settings_are_readable(tmp_path, name):
    if name:
        (tmp_path / name).write_text('"a secret"')
    command = [sys.executable, "-m", "nookboard", "check", "--config", tmp_path / "config.json"]
    done = subprocess.run(command, capture_output=True, text=True, env=os.environ)
    assert (done.stdout.strip() == __version__) == (done.returncode == 0) == (name is None)
    assert name != "secrets.json" or "a secret" not in done.stderr


def test_health_tells_when_the_display_has_its_pages(board):
    assert board.display.get("/api/device/health").json() == {"version": __version__, "display": False}
    board.pages()
    assert board.display.get("/api/device/health").json()["display"]
    assert board.phone().get("/api/device/health").status_code == 403
