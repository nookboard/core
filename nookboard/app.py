"""HTTP app: what the display shows, and the admin page."""

import asyncio
import hashlib
import json
import secrets
import socket
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import segno
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .access import CODE_LIFETIME, Devices, Pairing, is_lan, is_local_name, is_loopback, lan_address, screen_token
from .backends import Backend, Backends, Choice, ChoicesError, Launch, find_choices
from .calibration import Calibration, CalibrationError
from .config import Config, ConfigStore, Placement
from .connection import Connection
from .device import DeviceControl, DeviceError, facts, reachable
from .install import MAX_UPLOAD, InstallError, back, install, installed, previous_versions, remove
from .local import HEADER, TOKEN
from .native.board import EMPTY
from .night import Night
from .plugins import Plugin, Registry, discover
from .preview import PictureError, Preview
from .samples import FILE as SAMPLES
from .samples import find_sample
from .screen import Screen, ScreenControl, ScreenError
from .store import STORE_URL, Store, StoreError
from .updater import Core, UpdateError
from .updates import Updates
from .vault import Vault

STATIC = Path(__file__).parent / "static"
COOKIE = "nookboard_device"
SAMPLE_SIZE = 480, 320
SILENT = 10  # Seconds without a question from the Pi's screen until it counts as gone. It asks every two.


class PairRequest(BaseModel):
    code: str = Field(max_length=16)
    name: str = Field(min_length=1, max_length=60)


class NetworkName(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)


class NetworkLogin(NetworkName):
    password: str | None = Field(default=None, max_length=64)


class Switch(BaseModel):
    on: bool


class NetworkSwitch(NetworkName, Switch):
    pass


class DisplaySettings(BaseModel):
    """What the Pi's screen can change about itself. The rest is on the admin page."""

    loop: bool
    night: Night


class SecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=8192)


class ChoicesRequest(BaseModel):
    settings: dict[str, Any]  # Those that all widgets of the plugin share, maybe not saved yet.
    query: str | None = Field(None, max_length=100)  # For programs that search by themselves.


class Draft(BaseModel):
    pages: list[list[Placement]]
    disabled: list[str]
    plugin_settings: dict[str, dict[str, Any]]


class Shot(Draft):
    """One page of a draft, as a picture."""

    page: int = Field(ge=0)
    width: int = Field(ge=100, le=1920)
    height: int = Field(ge=100, le=1920)


class ConfigUpdate(Draft):
    revision: str
    loop: bool
    screen: Screen | None
    night: Night


class ShowPage(BaseModel):
    """A page of the saved settings with this revision, to be put on the Pi's screen."""

    revision: str
    page: int = Field(ge=0)


def effective_pages(config: Config, registry: Registry) -> list[list[Placement]]:
    if config.pages is not None:
        return config.pages
    return [
        [Placement(plugin=p.manifest.id, widget=w.id)]
        for p in registry.plugins.values()
        for w in p.manifest.widgets
    ]


def displayed_pages(config: Config, registry: Registry) -> list[int]:
    """Which pages reach the display. Empty ones and those of switched-off plugins do not."""
    return [
        index for index, page in enumerate(effective_pages(config, registry))
        if any(item.plugin not in config.disabled for item in page)
    ]


def shown_pages(config: Config, registry: Registry, find: Callable[[str], Backend]) -> list[list[dict[str, Any]]]:
    """What the display draws: for every widget its view, or a message instead of one."""
    seen: Counter[str] = Counter()  # Counts widgets in the same order as wanted_backends().

    def show(item: Placement) -> dict[str, Any]:
        widget = registry.widget(item.plugin, item.widget)
        if widget is None:
            return {"message": f"{item.plugin}/{item.widget}: 설치되어 있지 않습니다"}
        backend, index = find(item.plugin), seen[item.plugin]
        seen[item.plugin] += 1
        if view := backend.views.get(index):
            return {"view": view, "stale": backend.status != "running"}
        if backend.error:
            return {"message": backend.error}
        return {"message": f"{widget.name}: 불러오는 중", "loading": True}

    pages = effective_pages(config, registry)
    return [
        [show(item) for item in pages[index] if item.plugin not in config.disabled]
        for index in displayed_pages(config, registry)
    ]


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


def plugin_secrets(plugin: Plugin, vault: Vault) -> tuple[dict[str, str], list[str]]:
    """The stored secrets that a plugin asks for now, and what to say about those that are missing."""
    wanted = plugin.manifest.secrets  # An older version may have used others.
    stored = {name: value for name, value in vault.values(plugin.manifest.id).items() if name in wanted}
    missing = [
        f"비밀값이 필요합니다: {info.title}" for name, info in wanted.items() if info.required and name not in stored
    ]
    return stored, missing


def plugin_launch(plugin: Plugin, entry: str, start: dict[str, Any], views: int = 0) -> Launch:
    permissions = plugin.manifest.permissions
    return Launch(
        plugin.path.resolve() / "backend", entry, permissions.network, permissions.system, json.dumps(start),
        plugin.loaded, views,
    )


def wanted_backends(config: Config, registry: Registry, vault: Vault) -> dict[str, Launch | str]:
    """The backends of all widgets on the display: how to run each, or what is wrong with its settings."""
    placed: dict[str, list[Placement]] = {}
    columns: dict[str, list[int]] = {}  # For each of them, how many widgets share its page. See shown_pages().
    for page in effective_pages(config, registry):
        shown = [item for item in page if item.plugin not in config.disabled]
        for item in shown:
            if registry.widget(item.plugin, item.widget):
                placed.setdefault(item.plugin, []).append(item)
                columns.setdefault(item.plugin, []).append(len(shown))

    wanted: dict[str, Launch | str] = {}
    for plugin_id, items in placed.items():
        plugin = registry.plugins[plugin_id]
        manifest = plugin.manifest
        # Saved settings were valid, but an update may have changed what the plugin expects.
        values = {plugin_id: config.plugin_settings.get(plugin_id, {})}
        errors = settings_errors(Draft(pages=[items], disabled=[], plugin_settings=values), registry)
        secrets, missing = plugin_secrets(plugin, vault)
        errors += missing
        if errors:
            wanted[plugin_id] = "\n".join(errors)
            continue
        start = {
            "type": "start",
            "settings": manifest.defaults() | values[plugin_id],
            "secrets": secrets,
            "widgets": [
                {
                    "widget": i.widget, "columns": count,
                    "settings": registry.widget(plugin_id, i.widget).defaults() | i.settings,
                }
                for i, count in zip(items, columns[plugin_id])
            ],
        }
        wanted[plugin_id] = plugin_launch(plugin, manifest.backend.entry, start, len(items))
    return wanted


def denied(request: Request, devices: Devices, token: str) -> str | None:
    """Return why a request is refused, or None. Paths not listed here need a paired device."""
    client = request.client.host if request.client else ""
    if not is_lan(client) or not is_local_name(request.url.hostname or ""):
        return "local network only"
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return "cross-origin request"

    # Plugins may reach this server from the same machine, so the address alone is not enough.
    known = secrets.compare_digest(request.headers.get(HEADER, "").encode(), token.encode())
    on_screen = is_loopback(client) and known
    path = request.scope["path"]
    if path.startswith("/api/device/"):  # Not even for paired devices: only the screen itself.
        return None if on_screen else "only on the device itself"
    if path in ("/", "/admin", "/api/pair") or path.startswith("/static/"):
        return None
    if on_screen and path.startswith("/api/display/"):
        return None
    request.state.device = devices.find(request.cookies.get(COOKIE))
    return None if request.state.device else "device not paired"


def create_app(
    plugins_dir: Path | None,
    installed_dir: Path,
    config_path: Path,
    core: Core,
    port: int = 8080,
    restart: Callable[[], None] = lambda: None,
    screen: ScreenControl | None = None,
    device: DeviceControl | None = None,
    store_url: str = STORE_URL,
) -> FastAPI:
    """plugins_dir is a development folder: its plugins are loaded in place and never changed."""
    screen = screen or ScreenControl()
    calibration = Calibration(screen)
    device = device or DeviceControl()
    plugin_store = Store(store_url)
    updates = Updates(plugin_store, core)
    roots = [root for root in (plugins_dir, installed_dir) if root]
    registry = discover(*roots)
    store = ConfigStore(config_path)
    devices = Devices(config_path.with_name("devices.json"))
    vault = Vault(config_path.with_name("secrets.json"))
    token = screen_token(config_path.with_name(TOKEN))
    pairing = Pairing()
    backends = Backends()
    pictures = Preview(backends)

    async def online() -> bool:
        host = urlsplit(store_url).hostname
        return bool(lan_address() and host and await reachable(host))

    connection = Connection(device, online, backends.fetch_again)
    boot = secrets.token_hex(4)
    displayed = False  # Whether the Pi's screen has asked for its pages.
    reported: tuple[float, int, bool] | None = None  # When the screen last told its page, and whether it is dark.
    show: dict[str, Any] | None = None  # The last request to turn to a page. Its id tells it from older ones.
    # Changing the screen takes a moment, and no other change may slip in meanwhile.
    changing = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(screen.apply_at_startup(store.config.screen)) if store.config.screen else None
        backends.open()
        pictures.open()
        run_backends()
        checking = asyncio.create_task(updates.keep_checking())
        keeping = asyncio.create_task(connection.keep())
        yield
        checking.cancel()
        keeping.cancel()
        if task:
            task.cancel()
        await calibration.cancel()
        await pictures.close()
        await backends.close()

    app = FastAPI(title="Nookboard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        reason = denied(request, devices, token)
        if reason:
            response = JSONResponse({"detail": reason}, 401 if reason == "device not paired" else 403)
        else:
            response = await call_next(request)
        # Always revalidate, or an old admin page would keep running after an update.
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Handlers are async so they all run on one thread. Those that wait for the screen hold the lock.

    @app.get("/")
    async def index():
        return RedirectResponse("/admin")

    @app.get("/admin")
    async def admin():
        csp = "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'"
        return FileResponse(STATIC / "admin.html", headers={"Content-Security-Policy": csp})

    def backend_status() -> dict[str, dict[str, Any]]:
        found = {id: backends.get(id) for id in registry.plugins}
        return {id: {"status": b.status, "error": b.error} for id, b in found.items()}

    @app.get("/api/display/state")
    async def display_state(page: int | None = None, dark: bool = False):
        nonlocal displayed, reported
        displayed = True
        if page is not None:
            reported = time.monotonic(), page, dark
        return {
            "boot": boot,
            "loop": store.config.loop,
            "night": store.config.night,
            "pages": shown_pages(store.config, registry, backends.get),
            "paired": bool(devices.items),
            "pairing": pairing.id,
            "show": show,
        }

    def on_screen() -> bool:
        return reported is not None and time.monotonic() - reported[0] < SILENT

    @app.get("/api/admin/display")
    async def admin_display():
        """The page on the Pi's screen, as an index into the pages of the saved settings."""
        shown = displayed_pages(store.config, registry)
        page = shown[reported[1]] if on_screen() and 0 <= reported[1] < len(shown) else None
        return {
            "revision": store.config.revision, "online": on_screen(), "page": page,
            "dark": on_screen() and reported[2],
        }

    @app.post("/api/admin/display", status_code=204)
    async def show_page(body: ShowPage):
        nonlocal show
        if body.revision != store.config.revision:
            raise HTTPException(409, "다른 기기에서 설정을 먼저 바꿨습니다")
        shown = displayed_pages(store.config, registry)
        if body.page not in shown:
            raise HTTPException(422, "이 페이지는 Pi 화면에 나오지 않습니다")
        if not on_screen():
            raise HTTPException(503, "Pi 화면이 응답하지 않습니다")
        show = {"id": secrets.token_hex(4), "page": shown.index(body.page)}

    @app.post("/api/display/pairing")
    async def open_pairing():
        address = lan_address()
        if address is None:
            raise HTTPException(503, "네트워크에 연결되어 있지 않습니다")
        code = pairing.open()
        url = f"http://{address}:{port}/admin"
        qr = segno.make(f"{url}#{code}", error="m")
        return {
            "id": pairing.id,
            "code": code,
            "url": url,
            "qr": qr.svg_data_uri(scale=4, border=3, light="#fff"),
            "modules": ["".join(str(int(dark)) for dark in line) for line in qr.matrix],
            "expires_in": CODE_LIFETIME,
        }

    @app.delete("/api/display/pairing", status_code=204)
    async def close_pairing():
        pairing.close()

    @app.get("/api/device/health")
    async def health():
        """For the updater, also that of an older version."""
        return {"version": __version__, "display": displayed}

    @app.get("/api/device/updates")
    @app.get("/api/admin/updates")
    async def get_updates(refresh: bool = False):
        if refresh:
            await updates.check()
        return updates_view()

    @app.post("/api/device/update")
    async def update_everything():
        """All that needs no decision, which new permissions do, and versions that someone went back from."""
        problems = []
        for plugin in updates_view()["plugins"]:
            if not (plugin["blocked"] or plugin["new_permissions"] or plugin["returned"]):
                try:
                    await plugin_store.install(plugin["id"], installed_dir, reserved())
                except (StoreError, InstallError) as exc:
                    problems.append(f"{plugin['name']}: {exc}")
        rescan()
        offered = updates_view()["core"]
        if offered["version"] and not offered["returned"]:
            await launch()
        return updates_view() | {"problems": problems}

    @app.post("/api/admin/core/update", status_code=204)
    async def update_core():
        await launch()

    @app.post("/api/admin/core/back", status_code=204)
    async def return_to_previous_core():
        await launch(to_previous=True)

    @app.get("/api/device/status")
    async def device_status():
        address = lan_address()
        return {
            "name": socket.gethostname(),
            "address": address and f"{address}:{port}",
            "version": __version__,
            "display": {"loop": store.config.loop, "night": store.config.night},
            "devices": [{"id": d.id, "name": d.name, "created": d.created} for d in devices.items],
        }

    @app.get("/api/device/facts")
    async def device_facts():
        return facts()

    @app.put("/api/device/display", status_code=204)
    async def change_display(body: DisplaySettings):
        async with changing:
            config = store.config.model_copy(update={"loop": body.loop, "night": body.night})
            if config != store.config:  # Saving the same again would leave nothing to undo.
                await change_config(config)

    @app.delete("/api/device/devices/{device_id}", status_code=204)
    @app.delete("/api/admin/devices/{device_id}", status_code=204)
    async def remove_device(device_id: str):
        if not devices.remove(device_id):
            raise HTTPException(404, "이미 해제된 기기입니다")

    async def finish(work: Awaitable[Any]) -> Any:
        """Finish even if the screen goes away, or the device could be left without a network."""
        try:
            return await asyncio.shield(work)
        except DeviceError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.get("/api/device/wifi")
    async def wifi():
        return await finish(device.wifi())

    @app.put("/api/device/wifi", status_code=204)
    async def switch_wifi(body: Switch):
        await finish(connection.switch_wifi(body.on))

    @app.get("/api/device/diagnosis")
    async def diagnosis():
        return await finish(connection.diagnose())

    @app.post("/api/device/reconnect", status_code=204)
    async def reconnect():
        await finish(connection.reconnect())

    @app.post("/api/device/disconnect", status_code=204)
    async def disconnect():
        await finish(connection.disconnect())

    @app.put("/api/device/automatic", status_code=204)
    async def set_automatic(body: NetworkSwitch):
        await finish(device.set_automatic(body.ssid, body.on))

    @app.post("/api/device/refresh", status_code=204)
    async def refresh():
        await finish(connection.refresh())

    @app.get("/api/device/networks")
    async def networks(rescan: bool = False):
        return await finish(device.networks(rescan))

    @app.post("/api/device/connect", status_code=204)
    async def connect(body: NetworkLogin):
        await finish(device.connect(body.ssid, body.password))

    @app.post("/api/device/forget", status_code=204)
    async def forget(body: NetworkName):
        await finish(device.forget(body.ssid))

    @app.post("/api/device/restart", status_code=204)
    async def restart_from_screen():
        restart()

    @app.post("/api/device/reboot", status_code=204)
    async def reboot():
        await finish(device.reboot())

    @app.post("/api/device/poweroff", status_code=204)
    async def power_off():
        await finish(device.power_off())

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
            "updates": updates_view(),
            "revision": store.config.revision,
            "pages": effective_pages(store.config, registry),
            "loop": store.config.loop,
            "night": store.config.night,
            "disabled": store.config.disabled,
            "plugin_settings": store.config.plugin_settings,
            "screen": store.config.screen,
            "display": display,
            "display_error": display_error,
            "can_undo": store.can_undo,
            "config_error": store.error,
            "plugins": [p.manifest for p in registry.plugins.values()],
            "plugin_errors": registry.errors,
            "backends": backend_status(),
            "secrets": vault.names(),
            "installed": installed(installed_dir),
            "previous": previous_versions(installed_dir),
            "devices": paired_devices(request),
        }

    def paired_devices(request: Request) -> list[dict[str, Any]]:
        return [
            d.model_dump(exclude={"token_hash"}) | {"current": d is request.state.device} for d in devices.items
        ]

    @app.get("/api/admin/devices")
    async def admin_devices(request: Request):
        """For the page that shows a code, to notice when it was used."""
        return paired_devices(request)

    def updates_view() -> dict[str, Any]:
        return updates.view(registry, installed(installed_dir), previous_versions(installed_dir))

    async def launch(to_previous: bool = False) -> None:
        if not core.runs_here:
            raise HTTPException(409, "개발 폴더에서 실행 중이라 업데이트할 수 없습니다")
        try:
            await asyncio.to_thread(core.launch, to_previous)
        except UpdateError as exc:
            raise HTTPException(409, str(exc)) from None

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
        nonlocal registry
        registry = discover(*roots)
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

    @app.get("/api/admin/plugins/{plugin_id}/choices/{name}")
    async def choices(plugin_id: str, name: str):
        """What a setting with a search can be. Only files that the manifest names."""
        plugin = registry.plugins.get(plugin_id)
        if plugin is None or name not in plugin.manifest.choices or name.endswith(".py"):
            raise HTTPException(404, "선택지가 없습니다")
        return FileResponse(plugin.path / name, media_type="application/json")

    @app.post("/api/admin/plugins/{plugin_id}/choices/{name}")
    async def fresh_choices(plugin_id: str, name: str, body: ChoicesRequest) -> list[Choice]:
        """What a setting with a search can be right now, found by a program of the plugin."""
        plugin = registry.plugins.get(plugin_id)
        if plugin is None or name not in plugin.manifest.choices or not name.endswith(".py"):
            raise HTTPException(404, "선택지가 없습니다")
        stored, missing = plugin_secrets(plugin, vault)
        if errors := plugin.manifest.errors(body.settings) + missing:
            raise HTTPException(422, "\n".join(errors))
        start = {"type": "choices", "settings": plugin.manifest.defaults() | body.settings, "secrets": stored}
        if body.query is not None:
            start["query"] = body.query
        try:
            return await find_choices(plugin_id, plugin_launch(plugin, name, start))
        except ChoicesError as exc:
            raise HTTPException(502, str(exc)) from None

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

    @app.post("/api/admin/picture")
    async def draft_picture(body: Shot, request: Request):
        """One page of an unsaved draft, as the display would draw it."""
        if errors := settings_errors(body, registry):
            raise HTTPException(422, "\n".join(errors))
        config = Config(**body.model_dump(exclude={"page", "width", "height"}))
        try:
            find = pictures.follow(request.state.device.id, wanted_backends(config, registry, vault))
            pages = shown_pages(config, registry, find) or [[EMPTY]]
            items = pages[min(body.page, len(pages) - 1)]
            if pictures.settling and any("loading" in item for item in items):
                return Response(status_code=204)
            return Response(await pictures.draw(items, body.width, body.height), media_type="image/png")
        except PictureError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.get("/api/admin/samples/{plugin_id}/{widget}/{theme}")
    async def sample_picture(plugin_id: str, widget: str, theme: str, request: Request):
        """An example page of a plugin, installed or in the store, in one theme."""
        plugin = registry.plugins.get(plugin_id)
        file = plugin and plugin.path / SAMPLES
        data = file.read_bytes() if file and file.is_file() else plugin_store.file(plugin_id, SAMPLES)
        sample = find_sample(data, widget, theme)
        if sample is None:
            raise HTTPException(404, "예시 화면이 없습니다")
        tag = hashlib.sha256(json.dumps([sample, __version__], sort_keys=True).encode()).hexdigest()
        headers = {"ETag": f'"{tag}"'}
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        try:
            png = await pictures.draw_sample(sample, *SAMPLE_SIZE)
        except PictureError as exc:
            raise HTTPException(503, str(exc)) from None
        return Response(png, media_type="image/png", headers=headers)

    @app.get("/api/admin/calibration")
    async def touch_status():
        return calibration.status()

    @app.post("/api/admin/calibration/{action}")
    async def touch_action(action: Literal["start", "cancel", "apply", "reset"]):
        async with changing:
            try:
                if action == "start":
                    await calibration.start()
                elif action == "cancel":
                    await calibration.cancel()
                else:
                    await calibration.save(reset=action == "reset")
            except (CalibrationError, ScreenError) as exc:
                raise HTTPException(409, str(exc)) from None
            return calibration.status()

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

    @app.get("/api/admin/undo")
    async def undo_target():
        """What undoing leads to, to be shown before doing it."""
        try:
            previous = store.previous()
        except (OSError, ValueError):
            raise HTTPException(409, "되돌릴 설정이 없습니다") from None
        return previous.model_dump() | {"pages": effective_pages(previous, registry)}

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

    @app.post("/api/admin/plugins/{plugin_id}/back")
    async def return_to_previous_plugin(plugin_id: str, request: Request):
        try:
            back(installed_dir, plugin_id)
        except InstallError as exc:
            raise HTTPException(409, str(exc)) from None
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
            # Pages that showed nothing else go along with it.
            pages = config.pages and [
                [i for i in page if i.plugin != plugin_id] for page in config.pages
                if not page or any(i.plugin != plugin_id for i in page)
            ]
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

    @app.post("/api/admin/restart", status_code=204)
    async def restart_server():
        restart()

    app.mount("/static", StaticFiles(directory=STATIC))
    return app
