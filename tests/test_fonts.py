from pathlib import Path

from nookboard.fonts import FAMILIES, FONTS

STATIC = Path(__file__).parents[1] / "nookboard/static"


def test_every_font_can_be_drawn():
    assert set(FAMILIES) == set(FONTS)
    files = list((STATIC / "fonts").glob("*.woff2"))
    assert files and all(file.read_bytes()[:4] == b"wOF2" for file in files)
