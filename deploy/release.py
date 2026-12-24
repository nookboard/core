#!/usr/bin/env python3
"""Pack the last commit and the programs in bin/ as a release, with what CHANGELOG.md says about its version.

Writes dist/ and prints the command that publishes it; nothing leaves this machine before that.
GitHub runs both when the version was raised: see .github/workflows/release.yml.
"""

import gzip
import hashlib
import io
import json
import re
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from nookboard import __version__  # noqa: E402
from nookboard.updater import MAX_ARCHIVE  # noqa: E402

MACHINES = ("aarch64", "armv7l", "x86_64")  # As the system names its processors: see nookboard/__main__.py.


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", CORE, *args], check=True, capture_output=True).stdout


def pack(sources: bytes) -> bytes:
    """Add the programs to the archive of the sources. All versions of the updater take the one file for every Pi."""
    data = io.BytesIO(sources)
    with tarfile.open(fileobj=data, mode="a") as archive:
        for machine in MACHINES:
            program = CORE / "bin" / machine / "nookboard"
            if not program.is_file():
                sys.exit(f"{program}이 없습니다. 먼저 deploy/build.sh를 실행하세요")
            if f"nookboard {__version__}\n".encode() not in (content := program.read_bytes()):
                sys.exit(f"{program}은 {__version__}이 아닙니다. deploy/build.sh를 다시 실행하세요")
            entry = tarfile.TarInfo(f"bin/{machine}/nookboard")
            entry.size, entry.mode = len(content), 0o755
            archive.addfile(entry, io.BytesIO(content))
    packed = gzip.compress(data.getvalue(), mtime=0)
    if len(packed) > MAX_ARCHIVE:
        sys.exit("배포 파일이 너무 커서 이미 설치된 업데이터가 받지 못합니다")
    return packed


def notes_of(version: str) -> str:
    changes = (CORE / "CHANGELOG.md").read_text()
    found = re.search(rf"^## {re.escape(version)}\n(.*?)(?=^## |\Z)", changes, re.MULTILINE | re.DOTALL)
    notes = found and found[1].strip()
    if not notes:
        sys.exit(f"CHANGELOG.md에 {version}의 내용을 적으세요")
    return notes


def main() -> None:
    notes, tag = notes_of(__version__), f"v{__version__}"
    if git("status", "--porcelain"):
        sys.exit("커밋하지 않은 변경이 있습니다")
    if git("tag", "--list", tag):
        sys.exit(f"{tag}는 이미 배포했습니다. nookboard/__init__.py의 버전을 올리세요")

    dist = CORE / "dist"
    dist.mkdir(exist_ok=True)
    archive, info = dist / "nookboard.tar.gz", dist / "release.json"
    archive.write_bytes(pack(git("archive", "HEAD", "nookboard", "deploy", "requirements.txt")))
    info.write_text(json.dumps({
        "version": __version__,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "packages": (CORE / "deploy/packages.txt").read_text().split(),
        "notes": notes,
    }, ensure_ascii=False, indent=2))
    print(shlex.join([
        "gh", "release", "create", tag, str(archive), str(info),
        "--repo", "nookboard/core", "--target", git("rev-parse", "HEAD").decode().strip(), "--title", tag, "--notes", notes,
    ]))


if __name__ == "__main__":
    main()
