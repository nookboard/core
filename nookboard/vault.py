"""Secret values for plugin backends, kept apart from the settings that browsers can read."""

import json
import logging
from pathlib import Path

from pydantic import TypeAdapter

from .config import write_private

log = logging.getLogger(__name__)


class Vault:
    """Not encrypted: the key would have to be on the same SD card."""

    _adapter = TypeAdapter(dict[str, dict[str, str]])

    def __init__(self, path: Path):
        self.path = path
        self._items: dict[str, dict[str, str]] = {}
        self.error: str | None = None
        if path.exists():
            try:
                self._items = self._adapter.validate_json(path.read_bytes())
            except (OSError, ValueError) as exc:
                # The error's own text could quote a secret.
                self.error = type(exc).__name__
                log.error("secrets %s ignored: %s", path, self.error)

    def values(self, plugin_id: str) -> dict[str, str]:
        return dict(self._items.get(plugin_id, {}))

    def names(self) -> dict[str, list[str]]:
        return {plugin_id: sorted(values) for plugin_id, values in self._items.items()}

    def _save(self, items: dict[str, dict[str, str]]) -> None:
        write_private(self.path, json.dumps(items, ensure_ascii=False, indent=2))
        self._items = items

    def set(self, plugin_id: str, name: str, value: str) -> None:
        self._save(self._items | {plugin_id: self.values(plugin_id) | {name: value}})

    def remove(self, plugin_id: str, name: str) -> bool:
        values = self.values(plugin_id)
        if values.pop(name, None) is None:
            return False
        others = {k: v for k, v in self._items.items() if k != plugin_id}
        self._save(others | ({plugin_id: values} if values else {}))
        return True

    def forget(self, plugin_id: str) -> None:
        if plugin_id in self._items:
            self._save({k: v for k, v in self._items.items() if k != plugin_id})
