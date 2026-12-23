"""The physical screen: its settings, controlled through wlr-randr, and its picture, taken with grim."""

import asyncio
import json
import logging
import os
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from .outputs import spi_output

log = logging.getLogger(__name__)

TIMEOUT = 5
CAPTURE_LIFETIME = 0.5


class Screen(BaseModel):
    mode: str = Field(pattern=r"^[1-9]\d{1,4}x[1-9]\d{1,4}$")
    rotation: Literal[0, 90, 180, 270] = 0
    scale: float = Field(default=1, ge=0.5, le=4)


class ScreenInfo(BaseModel):
    name: str
    modes: list[str]
    current: Screen


class ScreenError(Exception):
    pass


async def run(command: str, *args: str) -> bytes:
    # The server starts before the desktop, so its environment may not name the display yet.
    env = {"WAYLAND_DISPLAY": "wayland-0"} | os.environ
    try:
        process = await asyncio.create_subprocess_exec(
            command, *args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except OSError as exc:
        raise ScreenError(f"{command}를 실행할 수 없습니다: {exc}") from None
    try:
        out, err = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise ScreenError("화면이 응답하지 않습니다") from None
    if process.returncode:
        raise ScreenError(err.decode(errors="replace").strip() or f"{command} 실행에 실패했습니다")
    return out


def parse(outputs: list[dict[str, Any]]) -> ScreenInfo:
    """Prefer the kiosk's SPI panel, otherwise keep the first enabled output."""
    active = [o for o in outputs if o["enabled"]]
    if not active:
        raise ScreenError("켜져 있는 화면이 없습니다")
    connector = spi_output(o["name"] for o in active)
    output = next((o for o in active if o["name"] == connector), active[0])
    sizes = [(m["width"], m["height"], m.get("current")) for m in output["modes"]]
    modes = list(dict.fromkeys(f"{w}x{h}" for w, h, _ in sizes))
    current = next((f"{w}x{h}" for w, h, active in sizes if active), None)
    if current is None:
        raise ScreenError("현재 해상도를 알 수 없습니다")
    turn = output["transform"].rpartition("-")[2]
    return ScreenInfo(
        name=output["name"],
        modes=modes,
        current=Screen(mode=current, rotation=int(turn) if turn.isdigit() else 0, scale=output["scale"]),
    )


class ScreenControl:
    def __init__(self) -> None:
        self._capturing = asyncio.Lock()
        self._captured: tuple[float, bytes] | None = None

    async def read(self) -> ScreenInfo:
        return parse(json.loads(await run("wlr-randr", "--json")))

    async def apply(self, screen: Screen) -> None:
        info = await self.read()
        if screen.mode not in info.modes:
            raise ScreenError(f"이 화면은 {screen.mode} 해상도를 지원하지 않습니다")
        if screen == info.current:
            return
        args = ["--output", info.name, "--scale", str(screen.scale)]
        args += ["--transform", str(screen.rotation) if screen.rotation else "normal"]
        if screen.mode != info.current.mode:
            args += ["--mode", screen.mode]
        await run("wlr-randr", *args)

    async def capture(self) -> bytes:
        """Take a PNG of the screen. Everyone watching at the same moment shares one."""
        async with self._capturing:
            if self._captured is None or time.monotonic() - self._captured[0] > CAPTURE_LIFETIME:
                name = (await self.read()).name
                png = await run("grim", "-t", "png", "-l", "1", "-o", name, "-")
                self._captured = time.monotonic(), png
            return self._captured[1]

    async def apply_at_startup(self, screen: Screen) -> None:
        """Keep trying for a while, because the desktop starts after the server."""
        for _ in range(60):
            try:
                return await self.apply(screen)
            except ScreenError as exc:
                error = exc
                await asyncio.sleep(2)
        log.error("screen settings not applied: %s", error)
