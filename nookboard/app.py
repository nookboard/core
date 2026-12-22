"""HTTP app: the kiosk display, the admin page and the plugin files they load."""

import asyncio
import hashlib
import json
import secrets
import socket
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import segno
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .access import CODE_LIFETIME, Devices, Pairing, is_lan, is_local_name, is_loopback, lan_address
from .backends import Backends, Launch
from .config import Config, ConfigStore, Placement
from .device import DeviceControl, DeviceError, reachable
from .install import MAX_UPLOAD, InstallError, install, installed, remove
from .plugins import Registry, discover
from .screen import Screen, ScreenControl, ScreenError
from .store import STORE_URL, Store, StoreError
from .vault import Vault

STATIC = Path(__file__).parent / "static"
COOKIE = "nookboard_device"


class PairRequest(BaseModel):
    code: str = Field(max_length=16)
    name: str = Field(min_length=1, max_length=60)


class NetworkName(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)


class NetworkLogin(NetworkName):
    password: str | None = Field(default=None, max_length=64)


class SecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=8192)


class Draft(BaseModel):
    pages: list[list[Placement]]
    disabled: list[str]
    plugin_settings: dict[str, dict[str, Any]]


class ConfigUpdate(Draft):
    revision: str
    loop: bool
    screen: Screen | None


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
        [resolve(item, config, registry) for item in page if item.plugin not in config.disabled]
        for page in effective_pages(config, registry)
    ]
    return [page for page in pages if page]


def resolve(item: Placement, config: Config, registry: Registry) -> dict[str, Any]:
    plugin = registry.plugins.get(item.plugin)
    widget = registry.widget(item.plugin, item.widget)
    base = {"plugin": item.plugin, "widget": item.widget}
    if plugin is None or widget is None:
        return base | {"error": "not available"}
    return base | {
        "module": f"/plugins/{item.plugin}/{widget.module}",
        "settings": widget.defaults() | item.settings,
        "plugin_settings": plugin.manifest.defaults() | config.plugin_settings.get(item.plugin, {}),
    }


def settings_errors(draft: Draft, registry: Registry) -> list[str]:
    # A missing plugin may come back later, so its settings are kept as they are.
    errors = []
    for number, page in enumerate(draft.pages, 1):
        for item in page:
            if widget := registry.widget(item.plugin, item.widget):
                errors += [f"{number}페이지 {widget.name}: {e}" for e in widget.errors(item.settings)]
    for plugin_id, values in draft.plugin_settings.items():
        if plugin := registry.plugins.get(plugin_id):
            errors += [f"{plugin.manifest.name}: {e}" for e in plugin.manifest.errors(values)]
    return errors


def wanted_backends(config: Config, registry: Registry, vault: Vault) -> dict[str, Launch | str]:
    """The backends of all widgets on the display: how to run each, or what is wrong with its settings."""
    placed: dict[str, list[Placement]] = {}
    for item in (item for page in effective_pages(config, registry) for item in page):
        if item.plugin not in config.disabled and registry.widget(item.plugin, item.widget):
            placed.setdefault(item.plugin, []).append(item)

    wanted: dict[str, Launch | str] = {}
    for plugin_id, items in placed.items():
        plugin = registry.plugins[plugin_id]
        manifest, backend = plugin.manifest, plugin.manifest.backend
        if backend is None:
            continue
        # Saved settings were valid, but an update may have changed what the plugin expects.
        values = {plugin_id: config.plugin_settings.get(plugin_id, {})}
        errors = settings_errors(Draft(pages=[items], disabled=[], plugin_settings=values), registry)
        # Only what the plugin asks for now: an older version may have used others.
        secrets = {name: value for name, value in vault.values(plugin_id).items() if name in manifest.secrets}
        errors += [
            f"비밀값이 필요합니다: {info.title}"
            for name, info in manifest.secrets.items() if info.required and name not in secrets
        ]
        if errors:
            wanted[plugin_id] = "\n".join(errors)
            continue
        start = {
            "type": "start",
            "settings": manifest.defaults() | values[plugin_id],
            "secrets": secrets,
            "widgets": [
                {"widget": i.widget, "settings": registry.widget(plugin_id, i.widget).defaults() | i.settings}
                for i in items
            ],
        }
        folder = plugin.path.resolve() / "backend"
        wanted[plugin_id] = Launch(folder, backend.module, backend.network, json.dumps(start), plugin.loaded)
    return wanted


def denied(request: Request, devices: Devices, preview: str) -> str | None:
    """Return why a request is refused, or None. Paths not listed here need a paired device."""
    client = request.client.host if request.client else ""
    if not is_lan(client) or not is_local_name(request.url.hostname or ""):
        return "local network only"
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return "cross-origin request"

    path = request.scope["path"]
    if path.startswith("/api/device/"):  # Not even for paired devices: only the screen itself.
        return None if is_loopback(client) else "only on the device itself"
    if path in ("/", "/admin", "/api/pair") or path.startswith("/static/"):
        return None
    if request.method == "GET" and path.startswith(f"{preview}/"):
        return None
    if is_loopback(client) and (path == "/display" or path.startswith(("/api/display/", "/plugins/"))):
        return None
    request.state.device = devices.find(request.cookies.get(COOKIE))
    return None if request.state.device else "device not paired"


def create_app(
    plugins_dir: Path | None,
    installed_dir: Path,
    config_path: Path,
    port: int = 8080,
    restart: Callable[[], None] = lambda: None,
    screen: ScreenControl | None = None,
    device: DeviceControl | None = None,
    store_url: str = STORE_URL,
) -> FastAPI:
    """plugins_dir is a development folder: its plugins are loaded in place and never changed."""
    screen = screen or ScreenControl()
    device = device or DeviceControl()
    plugin_store = Store(store_url)
    roots = [root for root in (plugins_dir, installed_dir) if root]
    registry = discover(*roots)
    store = ConfigStore(config_path)
    devices = Devices(config_path.with_name("devices.json"))
    vault = Vault(config_path.with_name("secrets.json"))
    pairing = Pairing()
    backends = Backends()
    boot = secrets.token_hex(4)
    reloads = 0
    # Previews run plugin code in a sandboxed frame, which sends no cookies. This path stands in for
    # them and opens only the display page and plugin files, never the admin API.
    preview = f"/preview/{secrets.token_urlsafe(16)}"
    # Changing the screen takes a moment, and no other change may slip in meanwhile.
    changing = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(screen.apply_at_startup(store.config.screen)) if store.config.screen else None
        backends.open()
        run_backends()
        yield
        if task:
            task.cancel()
        await backends.close()

    app = FastAPI(title="Nookboard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        reason = denied(request, devices, preview)
        if reason:
            response = JSONResponse({"detail": reason}, 401 if reason == "device not paired" else 403)
        else:
            response = await call_next(request)
        # Always revalidate, or updated plugins would keep running from the browser cache.
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not reason and request.scope["path"].startswith(("/static/", "/preview/")):
            response.headers["Access-Control-Allow-Origin"] = "*"  # A sandboxed frame has no origin.
        return response

    # Handlers are async so they all run on one thread. Those that wait for the screen hold the lock.

    @app.get("/")
    async def index(request: Request):
        return RedirectResponse("/display" if is_loopback(request.client.host) else "/admin")

    @app.get("/display")
    async def display():
        return FileResponse(STATIC / "display.html")

    @app.get(f"{preview}/display")
    async def preview_display():
        # Also sandboxed when opened outside the admin page's frame.
        csp = "sandbox allow-scripts; frame-ancestors 'self'"
        return FileResponse(STATIC / "display.html", headers={"Content-Security-Policy": csp})

    @app.get("/admin")
    async def admin():
        csp = "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'"
        return FileResponse(STATIC / "admin.html", headers={"Content-Security-Policy": csp})

    def backend_views() -> dict[str, dict[str, Any]]:
        return {id: backends.get(id).view() for id, p in registry.plugins.items() if p.manifest.backend}

    def backend_status() -> dict[str, dict[str, Any]]:
        return {id: {"status": v["status"], "error": v["error"]} for id, v in backend_views().items()}

    @app.get(f"{preview}/backends")
    async def preview_backends():
        """The running backends, which know only the saved settings and not the previewed ones."""
        return backend_views()

    @app.get("/api/display/state")
    async def display_state():
        return {
            "boot": f"{boot}-{reloads}",
            "revision": store.config.revision,
            "pages": layout(store.config, registry),
            "loop": store.config.loop,
            "backends": backend_views(),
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

    @app.get("/api/device/status")
    async def device_status():
        host = urlsplit(store_url).hostname
        address = lan_address()
        return {
            "name": socket.gethostname(),
            "address": address and f"{address}:{port}",
            "internet": bool(address and host and await reachable(host)),
        }

    @app.get("/api/device/networks")
    async def networks(rescan: bool = False):
        try:
            return await device.networks(rescan)
        except DeviceError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/device/connect", status_code=204)
    async def connect(body: NetworkLogin):
        try:
            # Finish even if the page goes away, or the device could be left without a network.
            await asyncio.shield(device.connect(body.ssid, body.password))
        except DeviceError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/device/forget", status_code=204)
    async def forget(body: NetworkName):
        try:
            await device.forget(body.ssid)
        except DeviceError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/device/restart", status_code=204)
    async def restart_from_screen():
        restart()

    @app.post("/api/device/reboot", status_code=204)
    async def reboot():
        try:
            await device.reboot()
        except DeviceError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/pair", status_code=204)
    async def pair(body: PairRequest, response: Response):
        if not pairing.redeem(body.code):
            raise HTTPException(403, "코드가 맞지 않거나 만료되었습니다")
        response.set_cookie(
            COOKIE, devices.add(body.name), max_age=365 * 86400, httponly=True, samesite="strict"
        )

    async def admin_view(request: Request) -> dict[str, Any]:
        try:
            display, display_error = await screen.read(), None
        except ScreenError as exc:
            display, display_error = None, str(exc)
        return {
            "boot": boot,
            "revision": store.config.revision,
            "pages": effective_pages(store.config, registry),
            "loop": store.config.loop,
            "disabled": store.config.disabled,
            "plugin_settings": store.config.plugin_settings,
            "screen": store.config.screen,
            "display": display,
            "display_error": display_error,
            "preview": f"{preview}/display",
            "can_undo": store.can_undo,
            "config_error": store.error,
            "plugins": [p.manifest for p in registry.plugins.values()],
            "plugin_errors": registry.errors,
            "backends": backend_status(),
            "secrets": vault.names(),
            "installed": installed(installed_dir),
            "devices": [
                d.model_dump(exclude={"token_hash"}) | {"current": d is request.state.device}
                for d in devices.items
            ],
        }

    def run_backends() -> None:
        backends.reconcile(wanted_backends(store.config, registry, vault))

    async def change_config(config: Config) -> None:
        """Save a config, once the screen has accepted its part of it."""
        if config.screen and config.screen != store.config.screen:
            try:
                before = (await screen.read()).current
                await screen.apply(config.screen)
            except ScreenError as exc:
                raise HTTPException(503, str(exc)) from None
            if store.config.screen is None:
                # Undo needs to know what the system had before the first change.
                store.config = store.config.model_copy(update={"screen": before})
        store.save(config)
        run_backends()

    def rescan() -> None:
        nonlocal registry, reloads
        registry = discover(*roots)
        reloads += 1  # A page cannot replace a widget it already loaded, so the display must reload.
        run_backends()

    def reserved() -> set[str]:
        """Every folder in the development folder, including one that is broken right now."""
        return {p.name for p in plugins_dir.iterdir() if p.is_dir()} if plugins_dir else set()

    @app.get("/api/admin/state")
    async def admin_state(request: Request):
        return await admin_view(request)

    @app.get("/api/admin/backends")
    async def admin_backends():
        return backend_status()

    @app.put("/api/admin/config")
    async def save_config(body: ConfigUpdate, request: Request):
        async with changing:
            if body.revision != store.config.revision:
                raise HTTPException(409, "다른 기기에서 설정을 먼저 바꿨습니다")
            errors = settings_errors(body, registry)
            if errors:
                raise HTTPException(422, "\n".join(errors))
            await change_config(Config(**body.model_dump(exclude={"revision"})))
        return await admin_view(request)

    @app.post("/api/admin/preview")
    async def preview_pages(body: Draft):
        """Resolve an unsaved draft the same way the display would show it."""
        errors = settings_errors(body, registry)
        if errors:
            raise HTTPException(422, "\n".join(errors))
        return layout(Config(**body.model_dump()), registry)

    @app.get("/api/admin/screen.png")
    async def screen_picture(request: Request):
        """What the physical screen shows right now. An unchanged picture is not sent again."""
        try:
            png = await screen.capture()
        except ScreenError as exc:
            raise HTTPException(503, str(exc)) from None
        headers = {"ETag": f'"{hashlib.sha256(png).hexdigest()}"'}
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return Response(png, media_type="image/png", headers=headers)

    @app.post("/api/admin/undo")
    async def undo(request: Request):
        async with changing:
            try:
                previous = store.previous()
            except (OSError, ValueError):
                raise HTTPException(409, "되돌릴 설정이 없습니다") from None
            await change_config(previous)
        return await admin_view(request)

    @app.post("/api/admin/plugins")
    async def install_plugin(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_UPLOAD:
                raise HTTPException(413, f"ZIP은 {MAX_UPLOAD // 2**20}MB까지 올릴 수 있습니다")
        try:
            install(bytes(data), installed_dir, reserved())
        except InstallError as exc:
            raise HTTPException(422, str(exc)) from None
        rescan()
        return await admin_view(request)

    @app.get("/api/admin/store")
    async def store_plugins(refresh: bool = False):
        try:
            return await plugin_store.plugins(refresh)
        except StoreError as exc:
            raise HTTPException(502, str(exc)) from None

    @app.post("/api/admin/store/{plugin_id}")
    async def install_from_store(plugin_id: str, request: Request):
        try:
            await plugin_store.install(plugin_id, installed_dir, reserved())
        except StoreError as exc:
            raise HTTPException(502, str(exc)) from None
        except InstallError as exc:
            raise HTTPException(422, str(exc)) from None
        rescan()
        return await admin_view(request)

    @app.delete("/api/admin/plugins/{plugin_id}")
    async def remove_plugin(plugin_id: str, request: Request):
        async with changing:
            if not remove(installed_dir, plugin_id):
                raise HTTPException(404, "설치한 플러그인이 아닙니다")
            vault.forget(plugin_id)
            rescan()
            config = store.config
            pages = config.pages and [[i for i in page if i.plugin != plugin_id] for page in config.pages]
            cleaned = config.model_copy(update={
                "pages": pages,
                "disabled": [i for i in config.disabled if i != plugin_id],
                "plugin_settings": {k: v for k, v in config.plugin_settings.items() if k != plugin_id},
            })
            if cleaned != config:
                store.save(cleaned)
        return await admin_view(request)

    # Secrets can be replaced or deleted, but no request ever returns one.
    @app.put("/api/admin/plugins/{plugin_id}/secrets/{name}", status_code=204)
    async def set_secret(plugin_id: str, name: str, body: SecretValue):
        plugin = registry.plugins.get(plugin_id)
        if plugin is None or name not in plugin.manifest.secrets:
            raise HTTPException(404, "플러그인에 없는 비밀값입니다")
        vault.set(plugin_id, name, body.value)
        run_backends()

    @app.delete("/api/admin/plugins/{plugin_id}/secrets/{name}", status_code=204)
    async def remove_secret(plugin_id: str, name: str):
        if not vault.remove(plugin_id, name):
            raise HTTPException(404, "저장된 비밀값이 없습니다")
        run_backends()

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

    @app.get("/plugins/{plugin_id}/{path:path}")
    @app.get(f"{preview}/plugins/{{plugin_id}}/{{path:path}}")
    async def plugin_file(plugin_id: str, path: str, request: Request):
        # Only ui/ is served, so other plugin files never reach the browser.
        plugin = registry.plugins.get(plugin_id)
        if plugin is None:
            raise HTTPException(404)
        return await StaticFiles(directory=plugin.path / "ui").get_response(path, request.scope)

    app.mount("/static", StaticFiles(directory=STATIC))
    return app
