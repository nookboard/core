"""Dashboard configuration and its on-disk storage."""

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .night import Night
from .screen import Screen

log = logging.getLogger(__name__)


def write_private(path: Path, text: str) -> None:
    """Replace a file atomically, so a power cut never leaves it half-written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    tmp.replace(path)


class Placement(BaseModel):
    plugin: str
    widget: str
    settings: dict[str, Any] = {}


class Config(BaseModel):
    # None means "not arranged yet": every widget gets its own page.
    pages: list[list[Placement]] | None = None
    # Swiping past the last page leads to the first one, and the other way round.
    loop: bool = True
    disabled: list[str] = []
    plugin_settings: dict[str, dict[str, Any]] = {}
    # None means "never changed here": the system's own screen setup is left alone.
    screen: Screen | None = None
    night: Night = Night()

    @property
    def revision(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]


class ConfigStore:
    def __init__(self, path: Path):
        self.path = path
        self.backup = path.with_name(path.name + ".bak")
        self.error: str | None = None
        try:
            self.config = self._read(path) if path.exists() else Config()
        except (OSError, ValueError) as exc:
            log.error("config %s ignored: %s", path, exc)
            self.error = str(exc)
            self.config = Config()

    @staticmethod
    def _read(path: Path) -> Config:
        return Config.model_validate_json(path.read_bytes())

    @property
    def can_undo(self) -> bool:
        return self.backup.exists()

    def save(self, config: Config) -> None:
        if self.error and self.path.exists():
            self.path.replace(self.path.with_name(self.path.name + ".broken"))
        write_private(self.backup, self.config.model_dump_json(indent=2))
        write_private(self.path, config.model_dump_json(indent=2))
        self.config = config
        self.error = None

    def previous(self) -> Config:
        """The config before the last save. Saving it swaps the two, so undo can be undone."""
        return self._read(self.backup)
