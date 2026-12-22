"""HTTP app: the kiosk display and the plugin files it loads."""

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .plugins import Registry, discover

STATIC = Path(__file__).parent / "static"


class Placement(BaseModel):
    plugin: str
    widget: str
    settings: dict[str, Any] = {}


class Config(BaseModel):
    pages: list[list[Placement]] = []


def load_config(path: Path) -> Config:
    return Config.model_validate_json(path.read_bytes()) if path.exists() else Config()


def layout(config: Config, registry: Registry) -> list[list[dict[str, Any]]]:
    """Resolve pages for the display. With no pages configured, show one widget per page."""
    pages = config.pages or [
        [Placement(plugin=p.manifest.id, widget=w.id)]
        for p in registry.plugins.values()
        for w in p.manifest.widgets
    ]
    return [[resolve(item, registry) for item in page] for page in pages]


def resolve(item: Placement, registry: Registry) -> dict[str, Any]:
    plugin = registry.plugins.get(item.plugin)
    widget = plugin.widget(item.widget) if plugin else None
    base = {"plugin": item.plugin, "widget": item.widget}
    if widget is None:
        return base | {"error": "not available"}
    return base | {
        "module": f"/plugins/{item.plugin}/{widget.module}",
        "settings": widget.defaults() | item.settings,
    }


def create_app(plugins_dir: Path, config_path: Path) -> FastAPI:
    registry = discover(plugins_dir)
    config = load_config(config_path)
    app = FastAPI(title="Nookboard", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", include_in_schema=False)
    def index():
        return RedirectResponse("/display")

    @app.get("/display")
    def display():
        return FileResponse(STATIC / "display.html")

    @app.get("/api/layout")
    def get_layout():
        return {"pages": layout(config, registry)}

    @app.get("/api/plugins")
    def get_plugins():
        return {
            "plugins": [p.manifest.model_dump() for p in registry.plugins.values()],
            "errors": registry.errors,
        }

    # Only ui/ is served, so other plugin files never reach the browser.
    for plugin in registry.plugins.values():
        app.mount(f"/plugins/{plugin.manifest.id}", StaticFiles(directory=plugin.path / "ui"))
    app.mount("/static", StaticFiles(directory=STATIC))
    return app
