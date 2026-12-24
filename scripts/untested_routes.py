#!/usr/bin/env python3
"""List the parts of the API that no contract test got a real answer from.

Usage: untested_routes.py <list of routes> <CONTRACT_LOG of a test run>
"""

import re
import sys
from pathlib import Path


def main() -> None:
    routes = [line.split() for line in Path(sys.argv[1]).read_text().splitlines() if line]
    answers = [line.split() for line in Path(sys.argv[2]).read_text().splitlines() if line]
    # A refusal at the door says nothing about what is behind it.
    seen = {(method, path) for method, path, status in answers if status not in ("401", "403")}
    missing = [
        f"{method} {path}" for method, path in routes
        if not any(m == method and re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", path), p) for m, p in seen)
    ]
    if missing:
        sys.exit("no test reaches:\n" + "\n".join(missing))
    print(f"all {len(routes)} routes are tested")


main()
