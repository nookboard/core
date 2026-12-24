import sys
from pathlib import Path

import pytest

from nookboard.sdk.nookboard_themes import THEMES

SDK = Path(__file__).parents[1] / "nookboard/sdk"


@pytest.mark.parametrize("name", THEMES)
def test_every_theme_can_be_loaded(monkeypatch, name):
    monkeypatch.syspath_prepend(SDK)
    for module in [module for module in sys.modules if module.startswith("nookboard_")]:
        monkeypatch.delitem(sys.modules, module)
    import nookboard_themes

    assert nookboard_themes.get(name).page()["type"] == "stack"
    with pytest.raises(ValueError):
        nookboard_themes.get("neon")
