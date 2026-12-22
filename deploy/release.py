#!/usr/bin/env python3
"""Pack the last commit as a release. Usage: deploy/release.py "What is new"

Writes dist/ and prints the command that publishes it; nothing leaves this machine before that.
"""

import hashlib
import json
import shlex
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from nookboard import __version__  # noqa: E402


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", CORE, *args], check=True, capture_output=True, text=True).stdout.strip()


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    notes, tag = sys.argv[1], f"v{__version__}"
    if git("status", "--porcelain"):
        sys.exit("커밋하지 않은 변경이 있습니다")
    if git("tag", "--list", tag):
        sys.exit(f"{tag}는 이미 배포했습니다. nookboard/__init__.py의 버전을 올리세요")

    dist = CORE / "dist"
    dist.mkdir(exist_ok=True)
    archive, info = dist / "nookboard.tar.gz", dist / "release.json"
    git("archive", "--output", str(archive), "HEAD", "nookboard", "deploy", "requirements.txt")
    info.write_text(json.dumps({
        "version": __version__,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "packages": (CORE / "deploy/packages.txt").read_text().split(),
        "notes": notes,
    }, ensure_ascii=False, indent=2))
    print(shlex.join([
        "gh", "release", "create", tag, str(archive), str(info),
        "--repo", "nookboard/core", "--target", git("rev-parse", "HEAD"), "--title", tag, "--notes", notes,
    ]))


main()
