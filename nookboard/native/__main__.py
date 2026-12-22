"""Start the native display. Use deploy/native.sh, which also prepares the fonts."""

import argparse
import os
from pathlib import Path

from ..local import TOKEN, Server
from .painter import FONTS, missing_fonts, use_fonts


def main() -> None:
    parser = argparse.ArgumentParser(prog="nookboard.native")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--token", type=Path, default=Path.home() / ".config/nookboard" / TOKEN)
    parser.add_argument("--fonts", type=Path, default=FONTS)
    args = parser.parse_args()

    use_fonts(args.fonts, Path(os.environ["XDG_RUNTIME_DIR"]))
    # Importing GTK already settles which fonts there are, so it has to wait until here.
    from .window import run

    if missing := missing_fonts():
        parser.error(f"fonts not found in {args.fonts}: {', '.join(missing)}; run deploy/native.sh")
    run(Server(args.url, args.token))


main()
