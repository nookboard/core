"""Installs releases of the core side by side, and switches between them.

    python3 -m nookboard.updater          install the newest release
    python3 -m nookboard.updater --back   return to the version before

Every version has its own folder and its own packages, and the `current` link says which one runs.
Standard library only: this also does the first installation, when there are no other packages yet.
"""

import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import numbers
from .local import TOKEN, Server

ROOT = Path.home() / ".local/share/nookboard/core"
RELEASES = "https://github.com/nookboard/core/releases"
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
PYTHON = "/usr/bin/python3"  # The display needs the system's Python, so the server uses the same one.
MAX_INFO = 256 * 2**10
MAX_ARCHIVE = 100 * 2**20
FREE_SPACE = 500 * 2**20
TIMEOUT = 30
INSTALL_TIMEOUT = 1200
START_TIMEOUT = 120
SETTLE = 10
LAUNCH_TIME = 15  # Until a launched updater must have taken the lock.
SERVER, KIOSK = "nookboard.service", "nookboard-kiosk.service"
UPDATER = "nookboard-update"
STATUS = "status.json"
BEFORE = "config-before"  # In a version's folder: the settings as they were when it took over.


class UpdateError(Exception):
    pass


def fetch(url: str, limit: int) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("아직 배포된 버전이 없습니다") from None
        raise UpdateError(f"배포 서버가 응답하지 않습니다 (HTTP {exc.code})") from None
    except OSError:
        raise UpdateError("배포 서버에 연결할 수 없습니다. Pi의 인터넷 연결을 확인하세요") from None
    if len(data) > limit:
        raise UpdateError("내려받을 파일이 너무 큽니다")
    return data


def run(*command: str | Path, cwd: Path | None = None, timeout: float = 60) -> str:
    try:
        done = subprocess.run(
            command, cwd=cwd, timeout=timeout, text=True, stdin=subprocess.DEVNULL, capture_output=True
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"{Path(command[0]).name}를 실행하지 못했습니다: {exc}") from None
    if done.returncode:
        raise UpdateError((done.stderr or done.stdout).strip()[-2000:] or f"{Path(command[0]).name} 실행에 실패했습니다")
    return done.stdout


@dataclass(frozen=True)
class Release:
    version: str
    sha256: str
    packages: list[str]  # What apt has to provide.
    notes: str


def latest(releases: str) -> Release:
    try:
        info = json.loads(fetch(f"{releases}/latest/download/release.json", MAX_INFO))
        release = Release(info["version"], info["sha256"], list(info["packages"]), info["notes"])
        valid = VERSION.fullmatch(release.version)  # It becomes a folder name.
    except (ValueError, KeyError, TypeError):
        valid = None
    if not valid:
        raise UpdateError("배포 정보를 읽을 수 없습니다")
    return release


def missing_packages(packages: list[str]) -> list[str]:
    def there(name: str) -> bool:
        try:
            return run("dpkg-query", "-W", "-f", "${Status}", "--", name).endswith(" installed")
        except UpdateError:
            return False

    return [name for name in packages if not there(name)]


class Services:
    """The server and the display, as systemd runs them for this user."""

    def __init__(self, config: Path):
        self.server = Server("http://127.0.0.1:8080", config / TOKEN)
        home = Path.home() / ".config"
        self.files = [
            home / "systemd/user" / SERVER, home / "systemd/user" / KIOSK, home / "autostart/nookboard-kiosk.desktop"
        ]

    def systemctl(self, *args: str) -> str:
        return run("systemctl", "--user", *args)

    def save(self) -> dict[Path, bytes | None]:
        return {file: file.read_bytes() if file.exists() else None for file in self.files}

    def restore(self, saved: dict[Path, bytes | None]) -> None:
        for file, data in saved.items():
            if data is None:
                file.unlink(missing_ok=True)
            else:
                file.write_bytes(data)
        self.systemctl("daemon-reload")

    def install(self, core: Path) -> None:
        run(core / "deploy/install.sh")

    def display_runs(self) -> bool:
        return self._show(KIOSK)["ActiveState"] in ("active", "activating")

    def _show(self, unit: str) -> dict[str, str]:
        lines = self.systemctl("show", unit, "-p", "ActiveState", "-p", "NRestarts").splitlines()
        return dict(line.split("=", 1) for line in lines)

    def stop(self) -> None:
        for unit in (KIOSK, SERVER):
            # Before the first installation there is nothing to stop.
            if self._show(unit)["ActiveState"] != "inactive":
                self.systemctl("stop", unit)

    def start(self, display: bool) -> None:
        with contextlib.suppress(UpdateError):  # Only needed, and only possible, after they failed.
            self.systemctl("reset-failed", SERVER, KIOSK)
        self.systemctl("start", SERVER, *([KIOSK] if display else []))

    def problem(self, version: str, display: bool) -> str | None:
        """Wait until this version answers and the display has asked it for its pages, and see whether both last."""
        found = "서버가 시작되지 않았습니다"
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            time.sleep(1)
            try:
                with self.server.open("device/health") as response:
                    health = json.load(response)
            except (OSError, ValueError):
                continue
            if health["version"] != version:
                found = f"다른 버전({health['version']})이 실행되고 있습니다"
            elif display and not health["display"]:
                found = "Pi 화면이 시작되지 않았습니다"
            else:
                break
        else:
            return found
        time.sleep(SETTLE)
        for unit, name in ((SERVER, "서버가"), (KIOSK, "Pi 화면이"))[: 2 if display else 1]:
            state = self._show(unit)
            if state["ActiveState"] != "active" or state["NRestarts"] != "0":
                return f"{name} 계속 실행되지 못했습니다"
        return None


@contextlib.contextmanager
def undisturbed():
    """Closing the terminal or pressing Ctrl+C must not leave the Pi halfway between two versions."""
    signals = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)
    before = [signal.signal(number, signal.SIG_IGN) for number in signals]
    try:
        yield
    finally:
        for number, handler in zip(signals, before, strict=True):
            signal.signal(number, handler)


def copy_files(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for file in source.iterdir() if source.is_dir() else ():
        if file.is_file():
            new = target / f"{file.name}.tmp"
            new.touch(0o600)
            shutil.copyfile(file, new)
            new.replace(target / file.name)


class Core:
    def __init__(self, root: Path, config: Path, services: Services, releases: str = RELEASES):
        self.root, self.config, self.services, self.releases = root, config, services, releases
        self._said = ""

    def _linked(self, name: str) -> Path | None:
        link = self.root / name
        return link.resolve() if link.is_dir() else None

    @property
    def current(self) -> Path | None:
        return self._linked("current")

    @property
    def previous(self) -> Path | None:
        return self._linked("previous")

    def _link(self, name: str, target: Path | None) -> None:
        if target is None:
            (self.root / name).unlink(missing_ok=True)
            return
        new = self.root / f".{name}"
        new.unlink(missing_ok=True)
        new.symlink_to(target.name)
        new.replace(self.root / name)

    # An update runs apart from the server, which it stops, so it tells how it goes in a file.

    def _tell(self, state: str, message: str) -> None:
        new = self.root / f".{STATUS}"
        new.write_text(json.dumps({"state": state, "message": message}, ensure_ascii=False))
        new.replace(self.root / STATUS)

    def _say(self, text: str) -> None:
        self._said = text
        self._tell("running", text)
        with contextlib.suppress(OSError):  # The terminal may be gone.
            print(text, flush=True)

    @contextlib.contextmanager
    def _alone(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".lock", "w") as lock:
            for attempt in range(10):  # progress() also holds it for an instant.
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if attempt == 9:
                        raise UpdateError("이미 업데이트하고 있습니다") from None
                    time.sleep(0.1)
            try:
                yield
            except BaseException as exc:
                self._tell("failed", str(exc) if isinstance(exc, UpdateError) else "업데이트가 중단되었습니다")
                raise
            self._tell("done", self._said)

    def _locked(self) -> bool:
        try:
            with open(self.root / ".lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except FileNotFoundError:
            return False
        except BlockingIOError:
            return True
        return False

    def progress(self) -> dict[str, str] | None:
        """How the last update went, or how the one that runs now is going."""
        locked = self._locked()  # First: the result is written before the lock is released.
        try:
            status = json.loads((self.root / STATUS).read_text())
            age = time.time() - (self.root / STATUS).stat().st_mtime
        except (OSError, ValueError):
            return None
        if status["state"] == "running" and not locked and not 0 <= age < LAUNCH_TIME:
            return {"state": "failed", "message": "업데이트가 중간에 끊겼습니다"}
        return status

    @property
    def runs_here(self) -> bool:
        """Whether this very program is the installed version, and not a development folder."""
        return Path(__file__).resolve().parents[1] == self.current

    def launch(self, back: bool = False) -> None:
        """Start the updater as a service of its own, which outlives the server that asks for it."""
        progress = self.progress()
        if progress and progress["state"] == "running":
            raise UpdateError("이미 업데이트하고 있습니다")
        self._tell("running", "준비하는 중…")
        try:
            run(
                "systemd-run", "--user", "--quiet", "--collect", f"--unit={UPDATER}",
                f"--working-directory={self.root / 'current'}",
                PYTHON, "-m", "nookboard.updater", "--releases", self.releases, *(["--back"] if back else []),
            )
        except UpdateError as exc:
            self._tell("failed", f"업데이트를 시작하지 못했습니다: {exc}")
            raise

    def _check(self, folder: Path) -> str:
        """Load that version without starting it. Raises if it cannot run or cannot read the settings."""
        python = folder / ".venv/bin/python"
        return run(python, "-m", "nookboard", "check", "--config", self.config / "config.json", cwd=folder).strip()

    def _packages(self, folder: Path) -> None:
        """Give a version its own packages."""
        run(PYTHON, "-m", "venv", folder / ".venv", timeout=INSTALL_TIMEOUT)
        run(
            folder / ".venv/bin/python", "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
            "--only-binary", ":all:", "-r", folder / "requirements.txt", timeout=INSTALL_TIMEOUT,
        )

    def _prepare(self, release: Release) -> Path:
        self._say("내려받는 중…")
        data = fetch(f"{self.releases}/download/v{release.version}/nookboard.tar.gz", MAX_ARCHIVE)
        if hashlib.sha256(data).hexdigest() != release.sha256:
            raise UpdateError("내려받은 파일이 손상되었습니다. 다시 시도하세요")
        folder = self.root / release.version
        shutil.rmtree(folder, ignore_errors=True)  # Left over from an interrupted attempt, or once returned from.
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                archive.extractall(folder, filter="data")
            self._say("필요한 패키지를 설치하는 중… 몇 분 걸릴 수 있습니다")
            self._packages(folder)
            if (version := self._check(folder)) != release.version:
                raise UpdateError(f"배포 파일의 버전이 다릅니다: {version}")
        except (OSError, tarfile.TarError) as exc:
            shutil.rmtree(folder, ignore_errors=True)
            raise UpdateError(f"설치하지 못했습니다: {exc}") from None
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return folder

    def _switch(self, new: Path, settings: Path | None = None) -> None:
        """Run another version, with other settings if given, or go back to how everything was."""
        old, units, display = self.current, self.services.save(), self.services.display_runs()
        before = new / BEFORE
        saved = False
        self._say(f"{new.name} 버전으로 바꾸는 중…")
        with undisturbed():
            try:
                self.services.stop()
                shutil.rmtree(before, ignore_errors=True)
                copy_files(self.config, before)
                saved = True
                if settings:
                    copy_files(settings, self.config)
                os.sync()  # A power cut must not leave the link pointing at files that were never written.
                self._link("current", new)
                self.services.install(self.root / "current")
                self.services.start(display)
                self._say("잘 실행되는지 확인하는 중…")
                if problem := self.services.problem(new.name, display):
                    raise UpdateError(problem)
            except Exception as exc:
                self._say("문제가 생겨 이전 상태로 되돌리는 중…")
                self.services.stop()
                self._link("current", old)
                if saved:
                    copy_files(before, self.config)
                self.services.restore(units)
                if any(units.values()):
                    self.services.start(display)
                raise UpdateError(f"{new.name} 버전을 실행하지 못해 이전 상태로 되돌렸습니다: {exc}") from exc
            if old:
                self._link("previous", old)
            self._clean()

    def _clean(self) -> None:
        kept = {self.current, self.previous}
        for folder in self.root.iterdir():
            if folder.is_dir() and not folder.is_symlink() and VERSION.fullmatch(folder.name) and folder not in kept:
                shutil.rmtree(folder, ignore_errors=True)

    def update(self) -> None:
        with self._alone():
            release, current = latest(self.releases), self.current
            if current and numbers(release.version) <= numbers(current.name):
                self._say(f"이미 최신 버전입니다 ({current.name})")
                return
            self._say(f"{current.name if current else '새로 설치'} → {release.version}\n{release.notes}".rstrip())
            if missing := missing_packages(release.packages):
                raise UpdateError(f"먼저 필요한 패키지를 설치하세요: sudo apt install {' '.join(missing)}")
            if shutil.disk_usage(self.root).free < FREE_SPACE:
                raise UpdateError(f"저장 공간이 부족합니다. {FREE_SPACE // 2**20}MB 이상 비워 주세요")
            folder = self._prepare(release)
            try:
                self._switch(folder)
            except UpdateError:
                shutil.rmtree(folder, ignore_errors=True)
                raise
            self._say(f"{release.version} 버전으로 업데이트했습니다")

    def back(self) -> None:
        with self._alone():
            current, previous = self.current, self.previous
            if not current or not previous:
                raise UpdateError("되돌릴 이전 버전이 없습니다")
            try:
                self._check(previous)
                settings = None
            except UpdateError:
                settings = current / BEFORE
                self._say("이전 버전이 지금 설정을 읽지 못해, 업데이트하기 전의 설정으로 되돌립니다")
            self._switch(previous, settings)
            self._say(f"{previous.name} 버전으로 되돌렸습니다")


def main() -> None:
    parser = argparse.ArgumentParser(prog="nookboard.updater")
    parser.add_argument("--back", action="store_true", help="return to the version before the last update")
    parser.add_argument("--releases", default=RELEASES, help="where releases are published")
    args = parser.parse_args()
    config = Path.home() / ".config/nookboard"
    core = Core(ROOT, config, Services(config), args.releases)
    try:
        core.back() if args.back else core.update()
    except UpdateError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
