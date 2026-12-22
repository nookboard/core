"""Knows which updates there are, for the admin page and the Pi's own screen."""

import asyncio
import logging
import time
from typing import Any

from . import __version__, numbers
from .plugins import Manifest, Registry
from .store import Store, StoreError
from .updater import Core, Release, UpdateError, latest

log = logging.getLogger(__name__)

CHECK_EVERY = 24 * 3600
RETRY_AFTER = 15 * 60


def newer(version: str, than: str) -> bool:
    try:
        a, b = numbers(version), numbers(than)
    except ValueError:
        return version != than
    size = max(len(a), len(b))  # 1.0 and 1.0.0 are the same.
    return a + [0] * (size - len(a)) > b + [0] * (size - len(b))


def _granted(manifest: Manifest) -> set[str]:
    return {name for name, allowed in manifest.permissions.model_dump().items() if allowed}


class Updates:
    def __init__(self, store: Store, core: Core):
        self.store, self.core = store, core
        self.checked: int | None = None
        self.error: str | None = None
        self._release: Release | None = None

    async def check(self) -> None:
        problems = []
        try:
            await self.store.plugins(refresh=True)
        except StoreError as exc:
            problems.append(str(exc))
        if self.core.runs_here:
            try:
                self._release = await asyncio.to_thread(latest, self.core.releases)
            except UpdateError as exc:
                problems.append(str(exc))
        self.error = "\n".join(problems) or None
        if not problems:
            self.checked = int(time.time())

    async def keep_checking(self) -> None:
        while True:
            await self.check()
            if self.error:
                log.warning("checking for updates failed: %s", self.error)
            await asyncio.sleep(RETRY_AFTER if self.error else CHECK_EVERY)

    def plugins(self, registry: Registry, installed: list[str], previous: dict[str, str]) -> list[dict[str, Any]]:
        """Newer versions of installed plugins, also those that cannot be installed yet."""
        found = []
        for offered in self.store.listed:
            plugin = registry.plugins.get(offered.id)
            if plugin and offered.id in installed and newer(offered.version, plugin.manifest.version):
                supported = isinstance(offered, Manifest)
                found.append({
                    "id": offered.id,
                    "name": offered.name,
                    "current": plugin.manifest.version,
                    "version": offered.version,
                    "returned": previous.get(offered.id) == offered.version,  # Someone went back from it.
                    "blocked": None if supported else offered.blocked,
                    "new_permissions": sorted(_granted(offered) - _granted(plugin.manifest)) if supported else [],
                })
        return found

    def view(self, registry: Registry, installed: list[str], previous_plugins: dict[str, str]) -> dict[str, Any]:
        release, previous = self._release, self.core.previous
        offered = release if release and newer(release.version, __version__) else None
        return {
            "checked": self.checked,
            "error": self.error,
            "core": {
                "current": __version__,
                "managed": self.core.runs_here,  # Otherwise it is a development folder, which is never changed.
                "version": offered and offered.version,
                "notes": offered and offered.notes,
                "previous": previous and previous.name,
                "returned": bool(offered and previous and previous.name == offered.version),
                "progress": self.core.progress(),
            },
            "plugins": self.plugins(registry, installed, previous_plugins),
        }
