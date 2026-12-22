"""HTTP app: the kiosk display, the admin page and the plugin files they load."""

import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import segno
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field

from .access import CODE_LIFETIME, Devices, Pairing, is_lan, is_local_name, is_loopback, lan_address
from .config import Config, ConfigStore, Placement
from .plugins import Registry, discover

STATIC = Path(__file__).parent / "static"
COOKIE = "nookboard_device"


class PairRequest(BaseModel):
    code: str = Field(max_length=16)
    name: str = Field(min_length=1, max_length=60)


class ConfigUpdate(BaseModel):
    revision: str
    pages: list[list[Placement]]
    disabled: list[str]


def effective_pages(config: Config, registry: Registry) -> list[list[Placement]]:
    if config.pages is not None:
        return config.pages
    return [
        [Placement(plugin=p.manifest.id, widget=w.id)]
        for p in registry.plugins.values()
        for w in p.manifest.widgets
    ]


def layout(config: Config, registry: Registry) -> list[list[dict[str, Any]]]:
    """Resolve pages for the display, leaving out disabled plugins and empty pages."""
    pages = [
        [resolve(item, registry) for item in page if item.plugin not in config.disabled]
        for page in effective_pages(config, registry)
    ]
    return [page for page in pages if page]


def resolve(item: Placement, registry: Registry) -> dict[str, Any]:
    widget = registry.widget(item.plugin, item.widget)
    base = {"plugin": item.plugin, "widget": item.widget}
    if widget is None:
        return base | {"error": "not available"}
    return base | {
        "module": f"/plugins/{item.plugin}/{widget.module}",
        "settings": widget.defaults() | item.settings,
    }


def settings_errors(pages: list[list[Placement]], registry: Registry) -> list[str]:
    errors = []
    for number, page in enumerate(pages, 1):
        for item in page:
            # A missing plugin may come back later, so its settings are kept as they are.
            widget = registry.widget(item.plugin, item.widget)
            if widget is None:
                continue
            settings = widget.defaults() | item.settings
            for error in Draft202012Validator(widget.settings).iter_errors(settings):
                field = ".".join(map(str, error.path))
                errors.append(f"{number}페이지 {widget.name}: {field} {error.message}")
    return errors


def denied(request: Request, devices: Devices) -> str | None:
    """Return why a request is refused, or None. Paths not listed here need a paired device."""
    client = request.client.host if request.client else ""
    if not is_lan(client) or not is_local_name(request.url.hostname or ""):
        return "local network only"
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return "cross-origin request"

    path = request.scope["path"]
    if path in ("/", "/admin", "/api/pair") or path.startswith("/static/"):
        return None
    if is_loopback(client) and (path == "/display" or path.startswith(("/api/display/", "/plugins/"))):
        return None
    request.state.device = devices.find(request.cookies.get(COOKIE))
    return None if request.state.device else "device not paired"


def create_app(
    plugins_dir: Path,
    config_path: Path,
    port: int = 8080,
    restart: Callable[[], None] = lambda: None,
) -> FastAPI:
    registry = discover(plugins_dir)
    store = ConfigStore(config_path)
    devices = Devices(config_path.with_name("devices.json"))
    pairing = Pairing()
    boot = secrets.token_hex(4)
    reloads = 0

    app = FastAPI(title="Nookboard", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        reason = denied(request, devices)
        if reason:
            response = JSONResponse({"detail": reason}, 401 if reason == "device not paired" else 403)
        else:
            response = await call_next(request)
        # Always revalidate, or updated plugins would keep running from the browser cache.
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Handlers are async so they all run on one thread and never race on the state above.

    @app.get("/")
    async def index(request: Request):
        return RedirectResponse("/display" if is_loopback(request.client.host) else "/admin")

    @app.get("/display")
    async def display():
        return FileResponse(STATIC / "display.html")

    @app.get("/admin")
    async def admin():
        csp = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
        return FileResponse(STATIC / "admin.html", headers={"Content-Security-Policy": csp})

    @app.get("/api/display/state")
    async def display_state():
        return {
            "boot": f"{boot}-{reloads}",
            "revision": store.config.revision,
            "pages": layout(store.config, registry),
            "paired": bool(devices.items),
            "pairing": pairing.id,
        }

    @app.post("/api/display/pairing")
    async def open_pairing():
        address = lan_address()
        if address is None:
            raise HTTPException(503, "네트워크에 연결되어 있지 않습니다")
        code = pairing.open()
        url = f"http://{address}:{port}/admin"
        return {
            "id": pairing.id,
            "code": code,
            "url": url,
            "qr": segno.make(f"{url}#{code}", error="m").svg_data_uri(scale=4, border=3, light="#fff"),
            "expires_in": CODE_LIFETIME,
        }

    @app.delete("/api/display/pairing", status_code=204)
    async def close_pairing():
        pairing.close()

    @app.post("/api/pair", status_code=204)
    async def pair(body: PairRequest, response: Response):
        if not pairing.redeem(body.code):
            raise HTTPException(403, "코드가 맞지 않거나 만료되었습니다")
        response.set_cookie(
            COOKIE, devices.add(body.name), max_age=365 * 86400, httponly=True, samesite="strict"
        )

    def admin_view(request: Request) -> dict[str, Any]:
        return {
            "boot": boot,
            "revision": store.config.revision,
            "pages": effective_pages(store.config, registry),
            "disabled": store.config.disabled,
            "can_undo": store.can_undo,
            "config_error": store.error,
            "plugins": [p.manifest for p in registry.plugins.values()],
            "plugin_errors": registry.errors,
            "devices": [
                d.model_dump(exclude={"token_hash"}) | {"current": d is request.state.device}
                for d in devices.items
            ],
        }

    @app.get("/api/admin/state")
    async def admin_state(request: Request):
        return admin_view(request)

    @app.put("/api/admin/config")
    async def save_config(body: ConfigUpdate, request: Request):
        if body.revision != store.config.revision:
            raise HTTPException(409, "다른 기기에서 설정을 먼저 바꿨습니다")
        errors = settings_errors(body.pages, registry)
        if errors:
            raise HTTPException(422, "\n".join(errors))
        store.save(Config(pages=body.pages, disabled=body.disabled))
        return admin_view(request)

    @app.post("/api/admin/undo")
    async def undo(request: Request):
        try:
            store.undo()
        except (OSError, ValueError):
            raise HTTPException(409, "되돌릴 설정이 없습니다") from None
        return admin_view(request)

    @app.delete("/api/admin/devices/{device_id}", status_code=204)
    async def remove_device(device_id: str):
        if not devices.remove(device_id):
            raise HTTPException(404, "이미 해제된 기기입니다")

    @app.post("/api/admin/reload", status_code=204)
    async def reload_display():
        nonlocal reloads
        reloads += 1

    @app.post("/api/admin/restart", status_code=204)
    async def restart_server():
        restart()

    # Only ui/ is served, so other plugin files never reach the browser.
    for plugin in registry.plugins.values():
        app.mount(f"/plugins/{plugin.manifest.id}", StaticFiles(directory=plugin.path / "ui"))
    app.mount("/static", StaticFiles(directory=STATIC))
    return app
