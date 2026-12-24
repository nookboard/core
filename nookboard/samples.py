"""Example pages that a plugin brings along, so that its themes and a plugin in the store can be shown without running it."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from .views import check_view

FILE = "samples.json"
MAX_SIZE = 2**20


class Samples(BaseModel):
    """See docs/plugin-api.md."""

    now: datetime  # When the pages were made. Clocks in them show this time.
    views: dict[str, dict[str, Any]]  # By widget and theme.


def find_sample(data: bytes | None, widget: str, theme: str) -> dict[str, Any] | None:
    """What the painter needs to draw one page, or None. A broken file only means that there is no picture."""
    if data is None or len(data) > MAX_SIZE:
        return None
    try:
        samples = Samples.model_validate_json(data)
        view = check_view(samples.views[widget][theme])
    except (KeyError, ValidationError, ValueError):
        return None
    return {"items": [{"view": view}], "now": samples.now.replace(tzinfo=None).isoformat()}
