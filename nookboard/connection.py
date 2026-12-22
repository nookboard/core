"""Keeps the Wi-Fi usable, and has the plugins fetch their data again when it is back or someone asks.

NetworkManager joins again when it notices that a network is gone. It does not notice a connection
that only looks alive, and it gives up on a network after a few failures.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from .device import DeviceControl, DeviceError, Link

log = logging.getLogger(__name__)

CHECK = 30
MISSES = 3  # A router that restarts or a short disturbance is no reason to do anything.
WAITS = (60, 120, 300)  # After each attempt that did not help. The last one repeats.
BROKEN = (Link.LOST, Link.DEAD)


class Connection:
    def __init__(self, device: DeviceControl, online: Callable[[], Awaitable[bool]], fetch: Callable[[], None]):
        """fetch makes the plugins get their data again. What they have is lost, so only call it when online."""
        self._device, self._online, self._fetch = device, online, fetch
        self._misses = self._attempts = 0
        self._next = float("-inf")  # No attempt before this.
        self._outdated = False  # The connection was gone, and the data was not fetched again yet.

    async def _link(self) -> Link:
        try:
            return await self._device.link()
        except DeviceError:
            return Link.FINE  # Without NetworkManager there is nothing to repair.

    async def refresh(self) -> None:
        """Someone asked for new data."""
        if await self._link() in BROKEN:
            try:
                await self._device.reconnect()
            except DeviceError as exc:
                raise DeviceError(f"와이파이에 다시 연결하지 못했습니다: {exc}") from None
        if not await self._online():
            raise DeviceError("인터넷에 연결되어 있지 않습니다")
        self._fetch()
        self._outdated = False

    async def check(self) -> None:
        link = await self._link()
        if link is Link.BUSY:
            return
        if link is Link.FINE:
            self._misses = self._attempts = 0
            self._next = float("-inf")
            if self._outdated and await self._online():
                self._outdated = False
                self._fetch()
            return
        self._outdated = True
        self._misses += 1
        if self._misses < MISSES or time.monotonic() < self._next:
            return
        log.warning("wifi: %s, connecting again", link.value)
        try:
            await self._device.reconnect()
            log.warning("wifi: connected again")
        except DeviceError as exc:
            log.warning("wifi: %s", exc)
        self._next = time.monotonic() + WAITS[min(self._attempts, len(WAITS) - 1)]
        self._attempts += 1

    async def keep(self) -> None:
        while True:
            await asyncio.sleep(CHECK)
            try:
                await self.check()
            except Exception:
                log.exception("the connection could not be checked")
