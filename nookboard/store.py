"""The plugin store: a public GitHub repository where every top-level folder is one plugin."""

import asyncio
import io
import logging
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from .install import InstallError, install
from .plugins import CoreTooOld, Manifest, Unsupported, read_manifest

log = logging.getLogger(__name__)

# The whole repository in one download. Unlike the GitHub API, it has no hourly request limit.
STORE_URL = "https://codeload.github.com/nookboard/plugins/zip/refs/heads/main"
MAX_DOWNLOAD = 20 * 2**20
MAX_MANIFEST = 256 * 2**10
MAX_FILE = 2**20
MAX_AGE = 600
TIMEOUT = 20

Catalog = dict[str, tuple[Manifest | Unsupported, PurePosixPath]]


class StoreError(Exception):
    pass


def download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise StoreError("플러그인 저장소를 찾을 수 없습니다. 비공개이거나 주소가 바뀌었습니다") from None
        raise StoreError(f"플러그인 저장소가 응답하지 않습니다 (HTTP {exc.code})") from None
    except OSError as exc:
        log.warning("store download failed: %s", exc)
        raise StoreError("플러그인 저장소에 연결할 수 없습니다. Pi의 인터넷 연결을 확인하세요") from None
    if len(data) > MAX_DOWNLOAD:
        raise StoreError("플러그인 저장소가 너무 큽니다")
    return data


def read_catalog(data: bytes) -> Catalog:
    """Find <repository>/<id>/manifest.json files. A broken plugin never hides the others."""
    catalog: Catalog = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            for info in archive.infolist():
                path = PurePosixPath(info.filename)
                if len(path.parts) != 3 or path.name != "manifest.json" or path.parts[1].startswith("."):
                    continue
                folder = path.parent
                try:
                    if info.file_size > MAX_MANIFEST:
                        raise ValueError("manifest.json is too large")
                    try:
                        manifest = read_manifest(archive.read(info))
                    except CoreTooOld as exc:
                        manifest = exc.plugin
                    if manifest.id != folder.name:
                        raise ValueError(f"id {manifest.id!r} must match folder name")
                    if isinstance(manifest, Manifest) and f"{folder}/{manifest.entry}" not in names:
                        raise ValueError(f"missing {manifest.entry}")
                except ValueError as exc:
                    log.warning("store plugin %s skipped: %s", folder.name, exc)
                else:
                    catalog[manifest.id] = (manifest, folder)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
        log.warning("store archive is unreadable: %s", exc)
        raise StoreError("플러그인 저장소의 파일을 읽을 수 없습니다") from None
    return dict(sorted(catalog.items()))


class Store:
    def __init__(self, url: str = STORE_URL):
        self.url = url
        self._data = b""
        self._catalog: Catalog | None = None
        self._fetched = 0.0
        self._lock = asyncio.Lock()

    @property
    def listed(self) -> list[Manifest | Unsupported]:
        """What the last download had, without asking again."""
        return [manifest for manifest, _ in (self._catalog or {}).values()]

    async def plugins(self, refresh: bool = False) -> list[Manifest | Unsupported]:
        async with self._lock:
            if refresh or self._catalog is None or time.monotonic() - self._fetched > MAX_AGE:
                data = await asyncio.to_thread(download, self.url)
                self._catalog = read_catalog(data)
                self._data = data
                self._fetched = time.monotonic()
            return self.listed

    def file(self, plugin_id: str, name: str) -> bytes | None:
        """A file next to the manifest of a listed plugin, from the last download."""
        if plugin_id not in (self._catalog or {}):
            return None
        try:
            with zipfile.ZipFile(io.BytesIO(self._data)) as archive:
                info = archive.getinfo(f"{self._catalog[plugin_id][1]}/{name}")
                return archive.read(info) if info.file_size <= MAX_FILE else None
        except (KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError):
            return None

    async def install(self, plugin_id: str, target: Path, reserved: set[str]) -> Manifest:
        """Install from the same download the catalog came from, so it matches what was listed."""
        if self._catalog is None:
            await self.plugins()
        if plugin_id not in self._catalog:
            raise InstallError("스토어에 없는 플러그인입니다")
        return install(self._data, target, reserved, within=self._catalog[plugin_id][1])
