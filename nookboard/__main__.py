import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import segno
import uvicorn

from .app import create_app
from .store import STORE_URL


def run(args: argparse.Namespace) -> None:
    restarting = False

    def restart() -> None:
        nonlocal restarting
        restarting = True
        server.should_exit = True

    app = create_app(args.plugins, args.installed, args.config, args.port, restart, store_url=args.store)
    # proxy_headers would let a client on this machine choose its own address.
    server = uvicorn.Server(
        uvicorn.Config(
            app, host=args.host, port=args.port, proxy_headers=False,
            access_log=False, timeout_graceful_shutdown=3,
        )
    )
    server.run()
    if restarting:
        os.execv(sys.executable, [sys.executable, "-m", "nookboard", *sys.argv[1:]])


def pair(args: argparse.Namespace) -> None:
    """Show a pairing code in the terminal, for when the display is not usable."""
    request = urllib.request.Request(f"http://127.0.0.1:{args.port}/api/display/pairing", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            info = json.load(response)
    except urllib.error.HTTPError as exc:
        sys.exit(json.load(exc)["detail"])
    except urllib.error.URLError:
        sys.exit(f"포트 {args.port}에서 실행 중인 Nookboard가 없습니다")
    segno.make(f"{info['url']}#{info['code']}", error="m").terminal(compact=True)
    print(f"{info['url']}\n코드: {info['code']} ({info['expires_in'] // 60}분 동안 한 번만 사용 가능)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="nookboard")
    parser.add_argument("command", nargs="?", choices=["run", "pair"], default="run")
    parser.add_argument("--plugins", type=Path, help="development folder, loaded in place")
    parser.add_argument("--installed", type=Path, default=Path.home() / ".local/share/nookboard/plugins")
    parser.add_argument("--store", default=STORE_URL, help="ZIP of the plugin repository")
    parser.add_argument("--config", type=Path, default=Path.home() / ".config/nookboard/config.json")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.command == "pair":
        pair(args)
        return
    if args.plugins and not args.plugins.is_dir():
        parser.error(f"plugins folder not found: {args.plugins}")
    run(args)


if __name__ == "__main__":
    main()
