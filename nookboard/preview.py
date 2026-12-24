"""Pictures of unsaved settings for the admin page, drawn by the same code as the Pi's own screen."""

import asyncio
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .backends import Backend, Backends, Launch

CORE = Path(__file__).parent.parent
DRAW = ("/usr/bin/python3", "-B", "-m", "nookboard.native.picture")
DRAW_TIMEOUT = 10
# Without requests for this long, nobody is looking any more.
IDLE = 30
# While someone else is looking at other settings, their plugins would restart with every request.
HELD = 5
# A plugin that just started may not have drawn yet. Until then the page keeps its last picture.
SETTLE = 2
# Pictures of samples to remember. Each has about 20 KB.
MAX_SAMPLES = 200


class PictureError(Exception):
    pass


class Preview:
    """Runs plugins with unsaved settings, next to the ones on the screen, while someone is looking."""

    def __init__(self, live: Backends):
        self._live, self._drafts = live, Backends()
        self._wanted: dict[str, Launch | str] = {}
        self._changed = self._asked = float("-inf")
        self._user: str | None = None
        self._drawing = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._samples: dict[str, bytes] = {}

    def open(self) -> None:
        self._drafts.open()

    def follow(self, user: str, wanted: dict[str, Launch | str]) -> Callable[[str], Backend]:
        """Run what these settings need. Returns where to find each plugin's backend."""
        # A plugin with the same settings as on the screen does not have to run twice.
        own = {id: want for id, want in wanted.items() if want != self._live.get(id).launch}
        now = time.monotonic()
        if own != self._wanted:
            if user != self._user and now - self._asked < HELD:
                raise PictureError("다른 기기에서 미리보기를 쓰고 있습니다")
            self._wanted, self._changed = own, now
            self._drafts.reconcile(own)
        self._user, self._asked = user, now
        self._stay_awake()
        return lambda id: (self._drafts if id in own else self._live).get(id)

    @property
    def settling(self) -> bool:
        return time.monotonic() - self._changed < SETTLE

    def _stay_awake(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(IDLE, self._rest)

    async def draw_sample(self, sample: dict[str, Any], width: int, height: int) -> bytes:
        """Draw a page that no plugin has to run for. The same one is drawn only once."""
        key = json.dumps([sample, width, height], sort_keys=True)
        if key not in self._samples:
            self._stay_awake()
            png = await self.draw(sample["items"], width, height, now=sample["now"])
            while len(self._samples) >= MAX_SAMPLES:
                del self._samples[next(iter(self._samples))]
            self._samples[key] = png
        return self._samples[key]

    async def draw(self, items: list[dict[str, Any]], width: int, height: int, **more: Any) -> bytes:
        request = json.dumps({"items": items, "width": width, "height": height} | more).encode() + b"\n"
        async with self._drawing:
            done = False
            try:
                png = await asyncio.wait_for(self._ask(request), DRAW_TIMEOUT)
                done = True
                return png
            except (OSError, TimeoutError, asyncio.IncompleteReadError):
                raise PictureError(
                    "미리보기를 그릴 수 없습니다. Pi에 화면용 패키지와 글꼴이 있는지 확인하세요"
                ) from None
            finally:
                if not done:  # Also when cancelled: the rest of this answer must not become the next one.
                    self._end_process()

    async def _ask(self, request: bytes) -> bytes:
        if self._process is None:
            self._process = await asyncio.create_subprocess_exec(
                *DRAW, cwd=CORE, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"} | os.environ,
            )
        self._process.stdin.write(request)
        await self._process.stdin.drain()
        size = int.from_bytes(await self._process.stdout.readexactly(4))
        return await self._process.stdout.readexactly(size)

    def _end_process(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.kill()
        self._process = None

    def _rest(self) -> None:
        self._wanted, self._timer = {}, None
        self._drafts.reconcile({})
        self._end_process()

    async def close(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._end_process()
        await self._drafts.close()
