"""Five-point calibration for the resistive SPI panel, in normalized coordinates."""

import asyncio
import contextlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

DEVICE = "ADS7846 Touchscreen"
TARGETS = ((.12, .15), (.88, .15), (.88, .85), (.12, .85), (.5, .5))
BEGIN = "<!-- Nookboard ADS7846 -->"
END = "<!-- /Nookboard ADS7846 -->"
EMPTY = "<labwc_config>\n</labwc_config>\n"


class CalibrationError(Exception):
    pass


def fit(points):
    """Least-squares affine map. Subtract the means to solve two 2x2 systems."""
    bad = CalibrationError("누른 위치가 불규칙합니다. 표시한 점의 가운데를 다시 눌러 주세요.")
    if len(points) != len(TARGETS) or any(len(pair) != 2 or not all(0 <= v <= 1 for v in pair) for pair in points):
        raise bad
    mx, my = (sum(axis) / len(points) for axis in zip(*points, strict=True))
    x, y = zip(*[(a - mx, b - my) for a, b in points])

    def dot(a, b):
        return sum(u * v for u, v in zip(a, b))

    xx, yy, xy = dot(x, x), dot(y, y), dot(x, y)
    det = xx * yy - xy * xy
    if det < .02:
        raise bad

    def axis(values):
        vx, vy = dot(values, x), dot(values, y)
        a, b = (yy * vx - xy * vy) / det, (xx * vy - xy * vx) / det
        if not .65 < math.hypot(a, b) < 1.7:
            raise bad
        return a, b, .5 - a * mx - b * my

    a, b, c = axis([p[0] for p in TARGETS])
    d, e, f = axis([p[1] for p in TARGETS])
    for (u, v), target in zip(points, TARGETS):
        if math.dist((a*u + b*v + c, d*u + e*v + f), target) > .055:
            raise bad
    return a, b, c, d, e, f


def panel_matrix(matrix, rotation):
    """Undo the desktop rotation of our targets. wlroots rotates mapped touches itself."""
    a, b, c, d, e, f = matrix
    for _ in range(rotation // 90):
        # Inverse of wlroots' (x, y) -> (1-y, x).
        a, b, c, d, e, f = d, e, f, -a, -b, 1 - c
    return a, b, c, d, e, f


def compositor():
    # The user manager may have started before labwc exported LABWC_PID.
    matches = []
    for cmd in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):
            if cmd.stat().st_uid == os.getuid() and (cmd.parent / "comm").read_text().strip() == "labwc":
                matches.append((cmd.parent.name, cmd.read_bytes().split(b"\0")))
    if len(matches) != 1 or not {b"-m", b"--merge-config"}.intersection(matches[0][1]):
        raise CalibrationError("기본 Raspberry Pi OS 데스크톱(labwc -m)에서 사용할 수 있습니다.")
    pid, args = matches[0]
    if any(a in args for a in (b"-c", b"-C", b"--config", b"--config-dir")):
        raise CalibrationError("사용자 지정 labwc 설정 경로는 지원하지 않습니다.")
    return pid


def settings():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "labwc/rc.xml"


def edited(original, output, matrix):
    """Preserve other settings, whitespace and comments byte for byte."""
    text = original if original is not None else EMPTY
    invalid = CalibrationError("기존 labwc 터치 설정과 충돌합니다. rc.xml을 확인하세요.")
    if BEGIN in text or END in text:
        if text.count(BEGIN) != 1 or text.count(END) != 1 or text.index(BEGIN) > text.index(END):
            raise invalid
        start = text.index(BEGIN)
        stop = text.index(END) + len(END)
        text = text[:start] + text[stop:].removeprefix("\n")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise invalid from None
    tag = root.tag.split("}")[-1]
    if tag not in ("labwc_config", "openbox_config") or f"</{tag}>" not in text:
        raise invalid
    if matrix is None:
        return None if text == EMPTY else text
    if DEVICE in text or not re.fullmatch("SPI-[0-9]+", output):
        raise invalid
    values = " ".join(f"{v:.7f}" for v in matrix)
    block = (
        f'{BEGIN}\n<touch deviceName="{DEVICE}" mapToOutput="{output}" mouseEmulation="no" />\n'
        f'<libinput><device category="{DEVICE}"><calibrationMatrix>{values}</calibrationMatrix>'
        f'</device></libinput>\n{END}\n'
    )
    idx = text.rindex(f"</{tag}>")
    result = text[:idx] + block + text[idx:]
    ET.fromstring(result)
    return result


def write(path, text):
    if text is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(text.encode())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def apply(output, matrix):
    path = settings()
    pid = compositor()
    if path.is_symlink():
        raise CalibrationError("연결된 rc.xml은 자동으로 변경하지 않습니다.")
    original = path.read_bytes().decode() if path.exists() else None
    if matrix is None and BEGIN not in (original or ""):
        return
    result = edited(original, output, matrix)
    backup = path.with_name("rc.xml.before-nookboard")
    if original is not None and BEGIN not in original and not backup.exists():
        write(backup, original)
    write(path, result)
    try:
        subprocess.run(["labwc", "-r"], env=os.environ | {"LABWC_PID": pid}, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        write(path, original)
        raise CalibrationError("화면 설정을 다시 불러오지 못해 이전 설정으로 되돌렸습니다.") from None


class Calibration:
    """One bounded screen session. Only the local helper can provide samples."""

    def __init__(self, screen):
        self.screen = screen
        self.task = self.output = self.matrix = None
        self.step, self.message = 0, ""

    def status(self):
        path = settings()
        saved = False
        with contextlib.suppress(OSError):
            saved = not path.is_symlink() and path.is_file() and BEGIN.encode() in path.read_bytes()
        return dict(running=self.task is not None, step=self.step, ready=self.matrix is not None,
                    message=self.message, saved=saved)

    async def cancel(self):
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        self.task = self.output = self.matrix = None
        self.step, self.message = 0, ""

    async def start(self):
        if self.task or self.matrix:
            raise CalibrationError("진행 중인 보정을 먼저 완료하거나 취소하세요.")
        output = await self.screen.read()
        if not re.fullmatch("SPI-[0-9]+", output.name):
            raise CalibrationError("SPI LCD가 켜져 있는지 확인하세요.")
        compositor()
        self.step, self.matrix, self.message = 0, None, ""
        self.output = output
        self.task = asyncio.create_task(self.measure())

    async def measure(self):
        process = None
        try:
            async with asyncio.timeout(120):
                process = await asyncio.create_subprocess_exec(
                    "/usr/bin/python3", "-u", "-B", "-m", "nookboard.native.calibrate", self.output.name,
                    cwd=Path(__file__).resolve().parents[1], stdout=asyncio.subprocess.PIPE,
                    env={"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"} | os.environ,
                )
                points = []
                async for line in process.stdout:
                    sample = json.loads(line)
                    if isinstance(sample, str):
                        raise CalibrationError(sample)
                    points.append(sample)
                    self.step = len(points)
                if await process.wait() != 0:
                    raise CalibrationError("보정 화면을 열지 못했습니다. Pi 데스크톱을 확인하세요.")
                self.matrix = panel_matrix(fit(points), self.output.current.rotation)
        except CalibrationError as exc:
            self.message = str(exc)
        except TimeoutError:
            self.message = "시간이 지나 보정을 취소했습니다."
        except (OSError, ValueError, TypeError):
            self.message = "터치 입력을 읽지 못했습니다."
        finally:
            if process and process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            self.task = None

    async def save(self, reset=False):
        if self.task or (not reset and not self.matrix):
            raise CalibrationError("먼저 다섯 점을 눌러 보정을 마치세요.")
        if not reset and self.output != await self.screen.read():
            raise CalibrationError("화면 설정이 바뀌었습니다. 다시 보정하세요.")
        try:
            await asyncio.to_thread(apply, "" if reset else self.output.name, None if reset else self.matrix)
        except (OSError, ValueError):
            raise CalibrationError("labwc 설정을 저장할 수 없습니다.") from None
        self.matrix = None
        self.message = "보정 설정을 제거했습니다." if reset else "보정을 적용했습니다. Pi에서 터치를 확인하세요."
