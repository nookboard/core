"""Installing plugins from ZIP files, uploaded or from the store, and removing them."""

import io
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from .plugins import Manifest, load

MAX_UPLOAD = 5 * 2**20
MAX_UNPACKED = 20 * 2**20
MAX_FILES = 500
PREVIOUS = ".previous"  # Next to the plugins: the version before, for each one that was updated.


class InstallError(Exception):
    pass


def _members(archive: zipfile.ZipFile, within: PurePosixPath) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    """List the plugin's files, relative to the folder that holds manifest.json."""
    files = [i for i in archive.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
    files = [i for i in files if PurePosixPath(i.filename).is_relative_to(within)]
    if len(files) > MAX_FILES or sum(i.file_size for i in files) > MAX_UNPACKED:
        raise InstallError("플러그인이 너무 큽니다")
    paths = [(i, PurePosixPath(i.filename)) for i in files]
    if any(p.is_absolute() or ".." in p.parts for _, p in paths):
        raise InstallError("ZIP 안에 잘못된 경로가 있습니다")
    roots = [p.parent for _, p in paths if p.name == "manifest.json"]
    if len(roots) != 1:
        raise InstallError("ZIP에는 manifest.json이 하나만 있어야 합니다")
    return [(i, p.relative_to(roots[0])) for i, p in paths if p.is_relative_to(roots[0])]


def install(
    data: bytes, target: Path, reserved: set[str], within: PurePosixPath = PurePosixPath()
) -> Manifest:
    """Unpack into target/<id>, replacing an older version only once the new one is valid.

    Only the files under `within` are used, for a ZIP that holds more than one plugin.
    """
    target.mkdir(parents=True, exist_ok=True)
    # Dot folders are never loaded as plugins, so an interrupted install stays invisible.
    with tempfile.TemporaryDirectory(prefix=".install-", dir=target) as tmp:
        new = Path(tmp, "new")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info, path in _members(archive, within):
                    file = new / path
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(archive.read(info))
            manifest = load(new)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, ValueError) as exc:
            raise InstallError(f"설치할 수 없는 플러그인입니다: {exc}") from None
        if manifest.id in reserved:
            raise InstallError(f"{manifest.id}는 개발 폴더의 플러그인이라 바꿀 수 없습니다")
        _replace(target, manifest, new, Path(tmp))
    return manifest


def _version(folder: Path) -> str | None:
    """None also for a plugin that this core cannot run."""
    try:
        return load(folder).version
    except (OSError, ValueError):
        return None


def _replace(target: Path, manifest: Manifest, new: Path, tmp: Path) -> None:
    """Put a version in place, and keep the one it replaces."""
    folder, previous = target / manifest.id, target / PREVIOUS / manifest.id
    if folder.exists():
        # Installing the same version again must not push out the one before.
        if _version(folder) in (None, manifest.version):
            folder.rename(tmp / "old")
        else:
            previous.parent.mkdir(exist_ok=True)
            if previous.exists():
                previous.rename(tmp / "older")
            folder.rename(previous)
    new.rename(folder)


def previous_versions(target: Path) -> dict[str, str]:
    """The versions that installed plugins can go back to."""
    found = {plugin_id: _version(target / PREVIOUS / plugin_id) for plugin_id in installed(target)}
    return {plugin_id: version for plugin_id, version in found.items() if version}


def back(target: Path, plugin_id: str) -> None:
    """Swap a plugin with the version before, so that this can be undone the same way."""
    if plugin_id not in previous_versions(target):
        raise InstallError("되돌릴 이전 버전이 없습니다")
    with tempfile.TemporaryDirectory(prefix=".install-", dir=target) as tmp:
        new = Path(tmp, "new")
        (target / PREVIOUS / plugin_id).rename(new)
        _replace(target, load(new), new, Path(tmp))


def installed(target: Path) -> list[str]:
    if not target.is_dir():
        return []
    return sorted(p.name for p in target.iterdir() if p.is_dir() and not p.name.startswith("."))


def remove(target: Path, plugin_id: str) -> bool:
    if plugin_id not in installed(target):
        return False
    shutil.rmtree(target / plugin_id)
    shutil.rmtree(target / PREVIOUS / plugin_id, ignore_errors=True)
    return True
