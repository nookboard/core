"""The themes of the official plugins, one per file. Standard library only.

A plugin decides what is where, and a theme how it looks. See docs/themes.md.
"""

from importlib import import_module

# By file name, in the order of the admin page. The core reads this too, for settings with the format "theme".
THEMES = {
    "plain": "여백", "poster": "포스터", "petal": "꽃잎", "wave": "물결", "pixel": "픽셀", "airport": "공항",
    "window": "창밖",
}


def get(name):
    """Loads only the theme that is used."""
    if name not in THEMES:
        raise ValueError(f"unknown theme {name!r}")
    return import_module(f"{__name__}.{name}").Look()
