import argparse
from pathlib import Path

import uvicorn

from .app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="nookboard")
    parser.add_argument("--plugins", type=Path, default=Path("../plugins"))
    parser.add_argument("--config", type=Path, default=Path.home() / ".config/nookboard/config.json")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if not args.plugins.is_dir():
        parser.error(f"plugins folder not found: {args.plugins}")
    # Loopback only until /admin has authentication.
    uvicorn.run(create_app(args.plugins, args.config), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
