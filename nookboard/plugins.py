"""Plugin manifests and discovery."""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

log = logging.getLogger(__name__)

# Also used in URLs and custom element names.
Id = Field(pattern=r"^[a-z][a-z0-9-]*$")


class Widget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Id
    name: str
    module: str = Field(pattern=r"^[A-Za-z0-9_-]+\.js$")
    settings: dict[str, Any] = {}

    def defaults(self) -> dict[str, Any]:
        props = self.settings.get("properties", {})
        return {key: spec["default"] for key, spec in props.items() if "default" in spec}


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api: Literal[0]
    id: str = Id
    name: str
    version: str
    widgets: list[Widget] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_widgets(self):
        ids = [w.id for w in self.widgets]
        if len(ids) != len(set(ids)):
            raise ValueError("widget ids must be unique")
        return self


@dataclass
class Plugin:
    manifest: Manifest
    path: Path

    def widget(self, widget_id: str) -> Widget | None:
        return next((w for w in self.manifest.widgets if w.id == widget_id), None)


@dataclass
class Registry:
    plugins: dict[str, Plugin] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


def discover(root: Path) -> Registry:
    """Load every <root>/*/manifest.json. A broken plugin never blocks the others."""
    registry = Registry()
    for path in sorted(root.glob("*/manifest.json")):
        folder = path.parent
        try:
            manifest = Manifest.model_validate_json(path.read_bytes())
            if manifest.id != folder.name:
                raise ValueError(f"id {manifest.id!r} must match folder name {folder.name!r}")
            for widget in manifest.widgets:
                if not (folder / "ui" / widget.module).is_file():
                    raise ValueError(f"missing ui/{widget.module}")
        except (OSError, ValueError) as exc:
            log.warning("plugin %s skipped: %s", folder.name, exc)
            registry.errors[folder.name] = str(exc)
        else:
            registry.plugins[manifest.id] = Plugin(manifest, folder)
    return registry
