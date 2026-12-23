"""First install on Raspberry Pi OS. Runs from stdin with just the system Python."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

RELEASES = "https://github.com/nookboard/core/releases"


def download(url, limit):
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        sys.exit("배포 파일이 너무 큽니다.")
    return data


def stage(folder):
    # Serve the verified release to the stock updater over file:// so it won't download it twice.
    raw = download(f"{RELEASES}/latest/download/release.json", 256 * 1024)
    try:
        info = json.loads(raw)
        version, packages = info["version"], info["packages"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError
        if not isinstance(packages, list) or not all(re.fullmatch(r"[a-z0-9][a-z0-9.+-]+", p) for p in packages):
            raise ValueError
        checksum = info["sha256"]
    except (KeyError, TypeError, ValueError):
        sys.exit("배포 정보를 읽을 수 없습니다.")
    print(f"Nookboard {version}을 내려받는 중…", flush=True)
    asset = f"download/v{version}/nookboard.tar.gz"
    data = download(f"{RELEASES}/{asset}", 100 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != checksum:
        sys.exit("내려받은 파일이 손상되었습니다. 다시 시도하세요.")
    manifest = folder / "latest/download/release.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(raw)
    archive = folder / asset
    archive.parent.mkdir(parents=True)
    archive.write_bytes(data)
    with tarfile.open(archive) as release:
        # Only load the updater's Python sources here. It extracts the full app itself.
        files = [m for m in release if m.isfile() and m.name.startswith("nookboard/") and m.name.endswith(".py")]
        release.extractall(folder, members=files, filter="data")
    return packages


def install(folder):
    packages = stage(folder)
    sys.path.insert(0, str(folder))
    from nookboard import updater

    if missing := updater.missing_packages(packages):
        print("시스템 패키지를 설치합니다 —", " ".join(missing), flush=True)
        subprocess.run(["sudo", "apt-get", "update"], check=True)
        subprocess.run(["sudo", "apt-get", "install", "-y", "--no-remove", "--", *missing], check=True)

    config = Path.home() / ".config/nookboard"
    core = updater.Core(updater.ROOT, config, updater.Services(config), folder.as_uri())
    first = core.current is None
    try:
        core.update()
    except updater.UpdateError as exc:
        sys.exit(str(exc))
    return first


def raspberry_pi():
    try:
        return Path("/proc/device-tree/model").read_bytes().startswith(b"Raspberry Pi ")
    except OSError:
        return False


def reboot():
    print("설치가 끝났습니다. 재부팅하면 SSH 연결이 끊기고 자동 로그인 후 Nookboard가 열립니다.", flush=True)
    try:
        for seconds in range(10, 0, -1):
            print(f"\r{seconds:2}초 후 재부팅합니다. 취소하려면 Ctrl+C를 누르세요.", end="", flush=True)
            time.sleep(1)
        print(flush=True)
        subprocess.run(["sudo", "systemctl", "reboot"], check=True)
    except KeyboardInterrupt:
        print("\n자동 재부팅을 취소했습니다. 준비되면 sudo reboot를 실행하세요.")
    except (OSError, subprocess.CalledProcessError):
        sys.exit("설치는 완료했지만 자동 재부팅에 실패했습니다. 직접 sudo reboot를 실행하세요.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Nookboard 설치")
    parser.add_argument("--no-reboot", action="store_true", help="첫 설치 후 자동 재부팅 생략")
    args = parser.parse_args(argv)
    if sys.platform != "linux" or sys.version_info < (3, 11) or not hasattr(tarfile, "data_filter"):
        sys.exit("최신 보안 업데이트가 적용된 Raspberry Pi OS와 Python 3.11 이상이 필요합니다.")
    if os.geteuid() == 0:
        sys.exit("sudo 없이 Pi 데스크톱에 로그인하는 일반 사용자로 실행하세요.")
    try:
        if subprocess.run(["systemctl", "--user", "show", "--property=Version"], stdout=subprocess.DEVNULL).returncode:
            sys.exit("사용자 서비스를 시작할 수 없습니다. 데스크톱이나 SSH로 다시 로그인하세요.")
        automatic = not args.no_reboot and raspberry_pi()
        if automatic:
            print("처음 설치하는 경우 설치 완료 10초 뒤 Pi가 자동으로 재부팅됩니다.", flush=True)
        with tempfile.TemporaryDirectory(prefix="nookboard-") as temp:
            first = install(Path(temp))
    except subprocess.CalledProcessError:
        sys.exit("시스템 패키지 설치에 실패했습니다. 위 오류를 확인한 뒤 다시 실행하세요.")
    except (OSError, tarfile.TarError, EOFError) as exc:
        sys.exit(f"설치를 완료하지 못했습니다. {exc}")
    if first:
        if automatic:
            reboot()
        else:
            print("설치가 끝났습니다. 데스크톱에 다시 로그인하면 Nookboard가 열립니다.")


if __name__ == "__main__":
    main()
