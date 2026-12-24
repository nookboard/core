"""Starts the server, a program of its own that crates/ makes.

The installed services and the updaters of all earlier versions start it this way, so this has to stay.
"""

import os
import platform
import sys
from pathlib import Path


def main() -> None:
    program = Path(__file__).resolve().parents[1] / "bin" / platform.machine() / "nookboard"
    if not program.is_file():
        sys.exit(f"이 기기의 프로세서({platform.machine()})에서 실행할 서버가 없습니다: {program}")
    os.execv(program, [str(program), *sys.argv[1:]])


if __name__ == "__main__":
    main()
