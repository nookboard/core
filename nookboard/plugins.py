"""Plugin manifests and discovery."""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator, SchemaError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import __version__, numbers
from .fonts import FONTS
from .sdk.nookboard_themes import THEMES

log = logging.getLogger(__name__)

# Also used in URLs and folder names.
Id = Field(pattern=r"^[a-z][a-z0-9-]*$")


# What the core offers for settings with these formats: the names by id, and the usual choice.
OFFERED = {"font": (FONTS, "body"), "theme": (THEMES, "plain")}


def with_offered(schema: dict[str, Any]) -> dict[str, Any]:
    """Turn every {"format": "font"} or {"format": "theme"} setting into a choice between what the core has."""
    props = dict(schema.get("properties", {}))
    for key, spec in props.items():
        kind = spec.get("format") if isinstance(spec, dict) else None
        if isinstance(kind, str) and kind in OFFERED:
            names, usual = OFFERED[kind]
            choices = [{"const": id, "title": name} for id, name in names.items()]
            props[key] = {"default": usual} | spec | {"type": "string", "oneOf": choices}
            if props[key]["default"] not in names:
                raise ValueError(f"unknown {kind} {props[key]['default']!r} in setting {key!r}")
    return schema | {"properties": props} if props else schema


def check_choices(schema: dict[str, Any]) -> None:
    """A {"format": "search"} setting names the file with its choices, which would be too long for the manifest.

    A .json file lists them. A .py file in the backend's folder finds them, for choices that differ in every home.
    With "query" it gets what was typed, for choices that are too many to list.
    """
    for key, spec in schema.get("properties", {}).items():
        if isinstance(spec, dict) and spec.get("format") == "search":
            if spec.get("type") != "string" or not re.fullmatch(r"[A-Za-z0-9_-]+\.(json|py)", str(spec.get("choices"))):
                raise ValueError(f"setting {key!r} needs the type string, and a .json or .py file as choices")
            if spec.get("query", False) not in ((True, False) if spec["choices"].endswith(".py") else (False,)):
                raise ValueError(f"setting {key!r} can have a query only with a .py file as choices")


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
        check_choices(schema)
        return with_offered(schema)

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


class StoreInfo(BaseModel):
    """How the store presents a plugin."""

    model_config = ConfigDict(extra="forbid")

    headline: str = Field(default="", max_length=60)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-f]{6}$")
    theme: str = "plain"  # The one that is shown first.
    credit: str = ""  # Where the data comes from.

    @field_validator("theme")
    @classmethod
    def known_theme(cls, theme):
        if theme not in THEMES:
            raise ValueError(f"unknown theme {theme!r}")
        return theme


class About(BaseModel):
    """The part of a manifest that every version of the core can read. Never change what these fields mean."""

    id: str = Id
    name: str
    version: str
    description: str = ""
    category: str = "other"  # Where the store lists it. One that the admin page does not know counts as "other".
    core: str | None = Field(default=None, pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")  # The oldest core it works with.


class Unsupported(About):
    """A plugin that needs a newer core."""

    blocked: str  # Why it cannot be installed.


class CoreTooOld(ValueError):
    def __init__(self, about: About):
        message = f"Nookboard {about.core} 이상이 필요합니다. 지금 버전은 {__version__}입니다"
        super().__init__(message)
        self.plugin = Unsupported(**about.model_dump(), blocked=message)


class Manifest(About, Configurable):
    """See docs/plugin-api.md."""

    api: Literal[1]
    backend: BackendInfo
    permissions: Permissions = Permissions()
    store: StoreInfo = StoreInfo()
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
        """The program that is run."""
        return f"backend/{self.backend.entry}"

    @property
    def choices(self) -> set[str]:
        """The files that settings with a search take their choices from."""
        specs = [spec for part in (self, *self.widgets) for spec in part.settings.get("properties", {}).values()]
        return {spec["choices"] for spec in specs if isinstance(spec, dict) and spec.get("format") == "search"}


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


def read_manifest(data: bytes) -> Manifest:
    """Check the core version first: a plugin for a newer core may use fields that this one does not know."""
    try:
        about = About.model_validate_json(data)
    except ValidationError:
        pass  # The full check below reports this along with everything else.
    else:
        if about.core and numbers(about.core) > numbers(__version__):
            raise CoreTooOld(about)
    return Manifest.model_validate_json(data)


def load(folder: Path) -> Manifest:
    manifest = read_manifest((folder / "manifest.json").read_bytes())
    programs = {f"backend/{name}" if name.endswith(".py") else name for name in manifest.choices}
    for name in (manifest.entry, *sorted(programs)):
        if not (folder / name).is_file():
            raise ValueError(f"missing {name}")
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
