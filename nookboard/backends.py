"""Plugin backends: one sandboxed process per plugin, kept running while a widget needs it."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from .views import check_view

log = logging.getLogger(__name__)

SDK = Path(__file__).parent / "sdk"  # What every backend can import.

MAX_LINE = 64 * 2**10
MAX_LOGGED = 500
STOP_TIMEOUT = 3
FIRST_RETRY = 1
LAST_RETRY = 300
# A backend that ran this long was working, so its next failure is treated as a new one.
STABLE_AFTER = 60
# For programs that find the choices of a setting. Someone is waiting for these.
CHOICES_TIMEOUT = 15
MAX_CHOICES = 10_000

TMP_SIZE = 16 * 2**20
# What Python needs to resolve names, check certificates and know the time zone.
ETC = ("resolv.conf", "hosts", "nsswitch.conf", "ssl", "ca-certificates", "localtime")


@dataclass(frozen=True)
class Launch:
    """Everything that decides how a backend runs. If any of it changes, the backend is restarted."""

    folder: Path
    entry: str
    network: bool
    system: bool
    start: str = field(repr=False)  # The first line it receives. Contains secrets, so keep it out of logs.
    loaded: int  # Changes when the plugin is installed again, even with the same version.
    views: int  # How many widgets it draws.


def sandbox(launch: Launch) -> list[str]:
    """Hide the home folder, other processes and, unless allowed, the network."""
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    if launch.network:
        args += ["--share-net"]
    args += ["--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8"]
    args += ["--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev"]
    if launch.system:
        args += ["--ro-bind", "/sys", "/sys"]
    for name in ("bin", "lib", "lib64"):
        args += ["--symlink", f"usr/{name}", f"/{name}"]
    for name in ETC:
        args += ["--ro-bind-try", f"/etc/{name}", f"/etc/{name}"]
    args += ["--size", str(TMP_SIZE), "--tmpfs", "/tmp"]
    args += ["--ro-bind", str(launch.folder), "/app", "--chdir", "/app"]
    args += ["--ro-bind", str(SDK), "/sdk", "--setenv", "PYTHONPATH", "/sdk"]
    # The system's Python, not the core's environment: backends get the standard library and the SDK.
    # A plugin's own files come before the SDK.
    return [*args, "/usr/bin/python3", "-s", "-B", "-u", f"/app/{launch.entry}"]


async def _discard(stream: asyncio.StreamReader) -> None:
    while await stream.read(MAX_LINE):
        pass


def _log_line(plugin_id: str, line: bytes) -> None:
    log.warning("backend %s: %s", plugin_id, line.decode(errors="replace").rstrip()[:MAX_LOGGED])


async def _log_lines(plugin_id: str, stream: asyncio.StreamReader) -> None:
    while True:
        try:
            line = await stream.readline()
        except ValueError:
            continue  # Too long to keep; the stream has already dropped it.
        if not line:
            return
        _log_line(plugin_id, line)


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Closing stdin asks the backend to finish. Keep reading, or it could block on a full pipe."""
    process.stdin.close()
    ended = asyncio.gather(process.wait(), _discard(process.stdout))
    try:
        await asyncio.wait({ended}, timeout=STOP_TIMEOUT)
    finally:  # Also when cancelled in the middle of this.
        if process.returncode is None:
            process.kill()
        await ended


class Backend:
    """One plugin's backend: its process, and the last thing it said."""

    def __init__(self, plugin_id: str):
        self.id = plugin_id
        self.status = "stopped"
        self.error: str | None = None
        self.views: dict[int, dict[str, Any]] = {}  # By the widget's place in the start message.
        self.launch: Launch | None = None
        self.task: asyncio.Task | None = None
        # Held as long as a process exists, so a replacement waits for the old one to end.
        self._alone = asyncio.Lock()

    def _change(self, status: str, error: str | None = None) -> None:
        self.status, self.error = status, error

    def start(self, launch: Launch) -> asyncio.Task:
        self._cancel()
        if launch != self.launch:
            # The widgets may be others now, so their old views could end up in the wrong places.
            self.launch, self.views = launch, {}
        self._change("starting")
        self.task = asyncio.create_task(self._keep_running(launch), name=f"backend {self.id}")
        return self.task

    def stop(self, problem: str | None = None) -> None:
        """Stop for good, or until the problem with its settings is solved."""
        self._cancel()
        self.launch, self.views = None, {}
        self._change("setup" if problem else "stopped", problem)

    def _cancel(self) -> None:
        # Exactly once per task: a second cancel would interrupt the wait for its process to end.
        if self.task:
            self.task.cancel()
            self.task = None

    async def _keep_running(self, launch: Launch) -> None:
        async with self._alone:
            delay = FIRST_RETRY
            while True:
                began = time.monotonic()
                problem = await self._run(launch)
                if time.monotonic() - began >= STABLE_AFTER:
                    delay = FIRST_RETRY
                # Stays an error until the next attempt says something, so widgets do not flicker.
                self._change("error", problem)
                log.warning("backend %s: %s; next try in %d s", self.id, problem, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, LAST_RETRY)

    async def _run(self, launch: Launch) -> str:
        """Run the process until it ends, and return why it did."""
        try:
            process = await asyncio.create_subprocess_exec(
                *sandbox(launch), limit=MAX_LINE, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return "bubblewrap이 필요합니다. Pi에서 sudo apt install bubblewrap을 실행하세요"
        except OSError as exc:
            return f"백엔드를 실행할 수 없습니다: {exc}"
        errors = asyncio.create_task(_log_lines(self.id, process.stderr))
        try:
            process.stdin.write(launch.start.encode() + b"\n")
            problem = await self._listen(process.stdout, launch)
        finally:
            await _stop(process)
            await errors
        return problem or f"백엔드가 종료되었습니다 (코드 {process.returncode})"

    async def _listen(self, stream: asyncio.StreamReader, launch: Launch) -> str | None:
        while True:
            try:
                line = await stream.readline()
            except ValueError:
                return f"백엔드가 {MAX_LINE // 2**10}KB보다 긴 메시지를 보냈습니다"
            if not line:
                return None
            self._receive(line, launch)

    def _receive(self, line: bytes, launch: Launch) -> None:
        try:
            message = json.loads(line)
            # NaN and broken text parse, but could not be sent on to the display.
            json.dumps(message, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, RecursionError):
            message = None
        match message:
            case {"type": "view", "widget": int(index), "view": view}:
                self._show(index, view, launch)
            case {"type": "error", "message": str(text)}:
                self._change("error", text)
            case _:
                _log_line(self.id, line)

    def _show(self, index: int, view: Any, launch: Launch) -> None:
        """Keep a view if it is valid. Otherwise the last valid one stays."""
        if not 0 <= index < launch.views:
            self._change("error", f"{index}번 위젯은 화면에 없습니다")
            return
        try:
            checked = check_view(view)
        except ValueError as exc:
            self._change("error", f"화면 형식이 잘못되었습니다: {exc}")
        else:
            self.views[index] = checked
            self._change("running")


class ChoicesError(Exception):
    pass


class Choice(BaseModel):
    """One line of a program that finds choices, and the same as an entry of a .json file with choices."""

    model_config = ConfigDict(extra="forbid", strict=True)

    const: str
    title: str
    description: str = ""


async def find_choices(plugin_id: str, launch: Launch) -> list[Choice]:
    """Run a program of a plugin once, in the same sandbox as its backend, and return the choices it prints."""
    try:
        process = await asyncio.create_subprocess_exec(
            *sandbox(launch), limit=MAX_LINE, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        log.warning("choices of %s: %s", plugin_id, exc)
        raise ChoicesError("선택지를 찾는 프로그램을 실행할 수 없습니다") from None
    errors = asyncio.create_task(_log_lines(plugin_id, process.stderr))
    try:
        async with asyncio.timeout(CHOICES_TIMEOUT):
            process.stdin.write(launch.start.encode() + b"\n")
            found = await _read_choices(plugin_id, process.stdout)
            code = await process.wait()
    except TimeoutError:
        raise ChoicesError("선택지를 찾는 데 너무 오래 걸립니다") from None
    finally:  # Also when the server stops in the middle of this.
        await _stop(process)
        await errors
    if code:  # A part of the choices would look like all of them.
        raise ChoicesError("선택지를 찾지 못했습니다. 서버 로그를 확인하세요")
    return found


async def _read_choices(plugin_id: str, stream: asyncio.StreamReader) -> list[Choice]:
    found = []
    while True:
        try:
            line = await stream.readline()
        except ValueError:
            raise ChoicesError(f"선택지 하나가 {MAX_LINE // 2**10}KB보다 깁니다") from None
        if not line:
            return found
        try:
            message = json.loads(line)
            json.dumps(message, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, RecursionError):
            message = None
        match message:
            case {"type": "choice", **rest}:
                try:
                    found.append(Choice(**rest))
                except (ValidationError, TypeError):
                    raise ChoicesError("선택지의 형식이 잘못되었습니다") from None
                if len(found) > MAX_CHOICES:
                    raise ChoicesError(f"선택지가 {MAX_CHOICES}개보다 많습니다")
            case {"type": "error", "message": str(text)}:
                raise ChoicesError(text)
            case _:
                _log_line(plugin_id, line)


class Backends:
    """All backends. Nothing runs before open() or after close()."""

    def __init__(self):
        self._backends: dict[str, Backend] = {}
        self._tasks: set[asyncio.Task] = set()
        self._open = False

    def get(self, plugin_id: str) -> Backend:
        return self._backends.setdefault(plugin_id, Backend(plugin_id))

    def open(self) -> None:
        self._open = True

    def reconcile(self, wanted: dict[str, Launch | str]) -> None:
        """Run exactly the wanted backends. Text instead of a launch says what keeps one from running.

        Returns at once: processes end and start in the background.
        """
        if not self._open:
            return
        for plugin_id in self._backends.keys() | wanted.keys():
            backend, want = self.get(plugin_id), wanted.get(plugin_id)
            if not isinstance(want, Launch):
                backend.stop(want)
            elif want != backend.launch:
                self._start(backend, want)

    def _start(self, backend: Backend, launch: Launch) -> None:
        task = backend.start(launch)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def fetch_again(self) -> None:
        """Restart the backends that use the network. Their last views stay until there are new ones."""
        for backend in self._backends.values():
            if backend.launch and backend.launch.network:
                self._start(backend, backend.launch)

    async def close(self) -> None:
        """Stop everything and wait for it: "restart" replaces this process without ending its children."""
        self.reconcile({})
        self._open = False
        if self._tasks:
            await asyncio.wait(self._tasks)
