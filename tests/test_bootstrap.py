"""First installation, before any third-party Python packages are available."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

from nookboard import updater


@pytest.fixture
def install(monkeypatch):
    # The standalone installer is not part of the installed Python package.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import install
    return install


@pytest.fixture
def release(tmp_path, monkeypatch, install):
    root = tmp_path / "releases"
    manifest = root / "latest/download/release.json"
    archive = root / "download/v1.2.3/nookboard.tar.gz"
    manifest.parent.mkdir(parents=True)
    archive.parent.mkdir(parents=True)
    with tarfile.open(archive, "w:gz") as file:
        for name in ["nookboard/updater.py", "nookboard/static/font.woff2"]:
            item = tarfile.TarInfo(name)
            item.size = 4
            file.addfile(item, io.BytesIO(b"test"))
    manifest.write_text(json.dumps({
        "version": "1.2.3", "packages": ["python3-venv", "gir1.2-gtk-4.0"], "notes": "",
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }))
    monkeypatch.setattr(install, "RELEASES", root.as_uri())
    return manifest, archive


def test_bootstrap_reuses_the_verified_release(tmp_path, release, install):
    folder = tmp_path / "stage"
    packages = install.stage(folder)
    info = updater.latest(folder.as_uri())
    assert packages == info.packages == ["python3-venv", "gir1.2-gtk-4.0"]
    assert (folder / "nookboard/updater.py").read_bytes() == b"test"
    assert not (folder / "nookboard/static").exists()
    data = updater.fetch(f"{folder.as_uri()}/download/v{info.version}/nookboard.tar.gz", updater.MAX_ARCHIVE)
    assert data == release[1].read_bytes()


def test_no_code_extracted_before_checksum(tmp_path, release, install):
    release[1].write_bytes(b"cut off")
    with pytest.raises(SystemExit, match="손상"):
        install.stage(tmp_path / "stage")
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize("bad", [{"version": "../../x"}, {"packages": ["-oBad"]}, {"packages": ["./file.deb"]}])
def test_unsafe_manifest_is_refused(tmp_path, release, install, bad):
    manifest, _ = release
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | bad))
    with pytest.raises(SystemExit, match="배포 정보"):
        install.stage(tmp_path / "stage")


@pytest.mark.parametrize("first", [True, False])
def test_only_missing_packages_use_sudo(tmp_path, monkeypatch, release, install, first):
    calls = []
    monkeypatch.setattr(updater, "ROOT", tmp_path / "core")
    monkeypatch.setattr(updater, "missing_packages", lambda packages: packages[:1] if first else [])
    monkeypatch.setattr(updater.Core, "update", lambda core: calls.append(["update", core.releases]))
    monkeypatch.setattr(Path, "is_socket", lambda path: True)

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", run)
    if not first:
        (updater.ROOT / "current").mkdir(parents=True)
    install.install(tmp_path / "stage")
    update = ["update", (tmp_path / "stage").as_uri()]
    assert calls == ([
        ["sudo", "apt-get", "update"],
        ["sudo", "apt-get", "install", "-y", "--no-remove", "--", "python3-venv"],
        update,
        ["systemctl", "--user", "start", updater.KIOSK],
    ] if first else [update])


def test_do_not_install_as_root(monkeypatch, install):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    with pytest.raises(SystemExit, match="sudo 없이"):
        install.main()
