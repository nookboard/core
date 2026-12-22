"""Plugin manifests and discovery."""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator, SchemaError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .fonts import FONTS

log = logging.getLogger(__name__)

# Also used in URLs and folder names.
Id = Field(pattern=r"^[a-z][a-z0-9-]*$")


def with_fonts(schema: dict[str, Any]) -> dict[str, Any]:
    """Turn every {"format": "font"} setting into a choice between the core's fonts."""
    choices = [{"const": id, "title": name} for id, name in FONTS.items()]
    props = dict(schema.get("properties", {}))
    for key, spec in props.items():
        if isinstance(spec, dict) and spec.get("format") == "font":
            props[key] = {"default": "body"} | spec | {"type": "string", "oneOf": choices}
            if props[key]["default"] not in FONTS:
                raise ValueError(f"unknown font {props[key]['default']!r} in setting {key!r}")
    return schema | {"properties": props} if props else schema


class Configurable(BaseModel):
    """Something with settings, described by a JSON Schema."""

    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any] = {}

    @field_validator("settings")
    @classmethod
    def valid_schema(cls, schema):
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError(f"invalid settings schema: {exc.message}") from None
        return with_fonts(schema)

    def defaults(self) -> dict[str, Any]:
        props = self.settings.get("properties", {})
        return {key: spec["default"] for key, spec in props.items() if "default" in spec}

    def errors(self, values: dict[str, Any]) -> list[str]:
        found = Draft202012Validator(self.settings).iter_errors(self.defaults() | values)
        return [f"{'.'.join(map(str, error.path))} {error.message}" for error in found]


class SecretInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str = ""
    required: bool = False


class WidgetInfo(Configurable):
    id: str = Id
    name: str


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    network: bool = False
    system: bool = False  # May read /sys.


class BackendInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runtime: Literal["python"]
    entry: str = Field(pattern=r"^[A-Za-z0-9_-]+\.py$")


class Manifest(Configurable):
    """See docs/plugin-api.md."""

    api: Literal[1]
    id: str = Id
    name: str
    version: str
    description: str = ""
    backend: BackendInfo
    permissions: Permissions = Permissions()
    widgets: list[WidgetInfo] = Field(min_length=1)
    secrets: dict[Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")], SecretInfo] = {}

    @model_validator(mode="after")
    def unique_widgets(self):
        ids = [w.id for w in self.widgets]
        if len(ids) != len(set(ids)):
            raise ValueError("widget ids must be unique")
        return self

    @property
    def entry(self) -> str:
        """The one file that must exist for this plugin to work."""
        return f"backend/{self.backend.entry}"


@dataclass
class Plugin:
    manifest: Manifest
    path: Path
    loaded: int  # Differs after every install, even of the same version.


@dataclass
class Registry:
    plugins: dict[str, Plugin] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    def widget(self, plugin_id: str, widget_id: str) -> WidgetInfo | None:
        plugin = self.plugins.get(plugin_id)
        widgets = plugin.manifest.widgets if plugin else []
        return next((w for w in widgets if w.id == widget_id), None)


def load(folder: Path) -> Manifest:
    manifest = Manifest.model_validate_json((folder / "manifest.json").read_bytes())
    if not (folder / manifest.entry).is_file():
        raise ValueError(f"missing {manifest.entry}")
    return manifest


def discover(*roots: Path) -> Registry:
    """Load every <root>/*/manifest.json. A broken plugin never blocks the others."""
    registry = Registry()
    for path in (path for root in roots for path in sorted(root.glob("*/manifest.json"))):
        folder = path.parent
        if folder.name.startswith("."):
            continue
        try:
            loaded = folder.stat().st_ctime_ns
            manifest = load(folder)
            if manifest.id != folder.name:
                raise ValueError(f"id {manifest.id!r} must match folder name {folder.name!r}")
            if manifest.id in registry.plugins:
                raise ValueError(f"id {manifest.id!r} is already used by another plugin")
        except (OSError, ValueError) as exc:
            log.warning("plugin %s skipped: %s", folder.name, exc)
            registry.errors[folder.name] = str(exc)
        else:
            registry.plugins[manifest.id] = Plugin(manifest, folder, loaded)
    return registry
