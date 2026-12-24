"""Draws pages without a window, for the admin page. Reads one request per line and answers with PNGs."""

import argparse
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import cairo

from .painter import FONTS, draw_page, missing_fonts, use_fonts


def main() -> None:
    parser = argparse.ArgumentParser(prog="nookboard.native.picture")
    parser.add_argument("--fonts", type=Path, default=FONTS)
    args = parser.parse_args()
    use_fonts(args.fonts, Path(os.environ["XDG_RUNTIME_DIR"]))
    if missing := missing_fonts():
        parser.error(f"fonts not found in {args.fonts}: {', '.join(missing)}; run deploy/native.sh")

    for line in sys.stdin:
        request = json.loads(line)
        width, height = request["width"], request["height"]
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
        now = datetime.fromisoformat(request["now"]) if "now" in request else datetime.now()
        draw_page(cairo.Context(surface), request["items"], width, height, now)
        png = io.BytesIO()
        surface.write_to_png(png)
        # The length goes first, so the reader knows where the picture ends.
        sys.stdout.buffer.write(len(png.getvalue()).to_bytes(4) + png.getvalue())
        sys.stdout.buffer.flush()


main()
