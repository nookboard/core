"""What opens over the board: the settings of the device itself, and pairing.

The settings work without a network, which is when they are needed most.
"""

import json
import threading
import urllib.error
from collections.abc import Callable
from typing import Any

from gi.repository import Gdk, GLib, Gtk, Pango

from ..local import Server
from .keyboard import Keyboard
from .painter import keep_words

IDLE = 120
RESTART = 60
TIMEOUT = 30
UPDATE_TIMEOUT = 120  # For checking or installing plugins; the core reports how it goes.
CONNECT_TIMEOUT = 150  # Joining a network can fail and then go back to the previous one.
MIN_PASSWORD, MAX_PASSWORD = 8, 64
HEADER_PX, ROW_PX = 56, 52  # Four rows fit on a 480x320 screen.
LINE_PX, ACTIONS_PX = 26, 80
QUIET = 3  # Empty modules around a QR code.

CSS = """
.panel { background: #101418; color: #f2f4f5; font: 400 16px "Pretendard Variable", "Noto Sans KR"; }
.panel button {
  min-width: 22px; min-height: 46px; padding: 0 12px; border: 1px solid #9aa5ad; border-radius: 8px;
  background: none; box-shadow: none; text-shadow: none; color: inherit; font-weight: 400;
}
.panel button:active { background: #2c3740; }
.panel button:disabled { opacity: .35; }
.panel .title { font-size: 18px; font-weight: 700; }
.panel .muted { color: #9aa5ad; }
.panel .small { font-size: 13px; }
.panel .error { color: #ff9d9d; font-size: 14px; }
.panel .code { font-size: 35px; font-weight: 600; letter-spacing: 3px; }
.panel .network { min-height: 51px; border-width: 1px 0 0; border-color: #2c3740; border-radius: 0; }
.panel entry {
  min-height: 42px; padding: 0 12px; border: 1px solid #9aa5ad; border-radius: 8px;
  background: none; box-shadow: none; outline: none; color: inherit; caret-color: #f2f4f5;
}
.panel .keyboard button { min-width: 0; min-height: 0; padding: 0; border: 0; background: #232c33; font-size: 18px; }
.panel .keyboard button:active { background: #4a5963; }
"""


def request(
    server: Server, path: str, body: Any = None, method: str | None = None, timeout: float = TIMEOUT
) -> tuple[Any, str | None]:
    """The answer, and what went wrong if there is none."""
    try:
        with server.open(path, body, method, timeout) as response:
            text = response.read()
            return json.loads(text) if text else None, None
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc)["detail"]
        except (ValueError, KeyError, TypeError):
            detail = None
        return None, detail if isinstance(detail, str) else "요청을 처리하지 못했습니다"
    except (OSError, ValueError):
        return None, "서버에 연결할 수 없습니다"


def use_style() -> None:
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def label(text: str, *classes: str, wrap: bool = True, **more) -> Gtk.Label:
    made = Gtk.Label(label=text, xalign=0, **more)
    if wrap:
        attrs = Pango.AttrList()
        keep_words(attrs, text)
        made.set_attributes(attrs)
        made.set_wrap(True)
    else:
        made.set_ellipsize(Pango.EllipsizeMode.END)
    for name in classes:
        made.add_css_class(name)
    return made


def button(text: str, action: Callable[[], None], **more) -> Gtk.Button:
    made = Gtk.Button(label=text, **more)
    made.connect("clicked", lambda _: action())
    return made


def note(text: str) -> Gtk.Label:
    return label(text, margin_top=16, margin_start=16, margin_end=16)


def signal_bars(signal: int) -> Gtk.DrawingArea:
    def draw(_, ctx, width: int, height: int) -> None:
        for i in range(4):
            ctx.set_source_rgb(*((0.95, 0.96, 0.96) if signal > i * 25 else (0.23, 0.27, 0.31)))
            tall = height * (i + 1) / 4
            ctx.rectangle(i * 6, height - tall, 4, tall)
            ctx.fill()

    area = Gtk.DrawingArea(content_width=22, content_height=18, valign=Gtk.Align.CENTER)
    area.set_draw_func(draw)
    return area


def qr_code(modules: list[str], size: int) -> Gtk.DrawingArea:
    count = len(modules) + 2 * QUIET
    dot = max(1, size // count)  # Whole pixels keep the edges sharp for a camera.

    def draw(_, ctx, width: int, height: int) -> None:
        ctx.set_source_rgb(1, 1, 1)
        ctx.paint()
        ctx.set_source_rgb(0, 0, 0)
        for y, line in enumerate(modules):
            for x, dark in enumerate(line):
                if dark == "1":
                    ctx.rectangle((x + QUIET) * dot, (y + QUIET) * dot, dot, dot)
        ctx.fill()

    area = Gtk.DrawingArea(
        content_width=dot * count, content_height=dot * count, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER
    )
    area.set_draw_func(draw)
    return area


def updatable(found: dict[str, Any]) -> list[str]:
    """The names of what can be updated here, without a decision that needs the admin page."""
    core = ["Nookboard"] if found["core"]["version"] and not found["core"]["returned"] else []
    return core + [
        p["name"] for p in found["plugins"] if not (p["blocked"] or p["new_permissions"] or p["returned"])
    ]


def update_lines(found: dict[str, Any]) -> list[str]:
    core, returned = found["core"], " (되돌렸던 버전)"
    lines = [f"Nookboard {core['current']}" + (f" → {core['version']}" if core["version"] else "")]
    lines[0] += returned if core["returned"] else ""
    for plugin in found["plugins"]:
        why = " (새 코어 필요)" if plugin["blocked"] else " (웹에서 권한 확인)" if plugin["new_permissions"] else ""
        why = why or (returned if plugin["returned"] else "")
        lines.append(f"{plugin['name']} {plugin['current']} → {plugin['version']}{why}")
    lines += found.get("problems", [])
    if core["progress"] and core["progress"]["state"] == "failed":
        lines.append(core["progress"]["message"])
    if found["error"]:
        lines += found["error"].splitlines()
    elif not core["version"] and not found["plugins"]:
        lines.append("모두 최신 버전입니다" if found["checked"] else "아직 확인하지 않았습니다")
    return lines


class Panels(Gtk.Box):
    def __init__(self, server: Server, closed: Callable[[], None], switch_off: Callable[[], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.add_css_class("panel")
        self.server, self.closed, self.switch_off = server, closed, switch_off
        self.shown = 0  # Grows with every screen, so a late answer cannot replace a newer one.
        self.busy = False
        self.timer = 0
        self.server_boot: str | None = None  # Changes when the server restarts.
        self.boot: str | None = None  # The old one, as long as we wait for that.
        self.pairing: str | None = None
        self.unknown = 0
        touched = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        touched.connect("pressed", lambda *_: self.stay())
        self.add_controller(touched)

    # Every screen

    def stay(self, seconds: int = IDLE) -> None:
        """Close after this long without a touch."""
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add_seconds(seconds, self.expire)

    def expire(self) -> bool:
        self.timer = 0
        if self.busy:
            self.stay()
        elif not self.pairing:  # Pairing ends when the server says so.
            self.close()
        return GLib.SOURCE_REMOVE

    def clear(self) -> None:
        self.shown += 1
        self.busy, self.boot, self.pairing = False, None, None
        while child := self.get_first_child():
            self.remove(child)

    def close(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.clear()  # Leaves no typed password behind.
        self.set_visible(False)
        self.closed()

    def open(self, *content: Gtk.Widget) -> None:
        self.clear()
        for child in content:
            self.append(child)
        self.set_visible(True)
        self.stay()

    def show_screen(
        self, title: str, back: Callable[[], None] | None, *content: Gtk.Widget, tools: tuple[Gtk.Widget, ...] = ()
    ) -> None:
        header = Gtk.Box(spacing=6, margin_start=6, margin_end=6)
        header.set_size_request(-1, HEADER_PX)
        if back:
            header.append(button("닫기" if back == self.close else "뒤로", back, valign=Gtk.Align.CENTER))
        header.append(label(title, "title", wrap=False, hexpand=True, margin_start=5))
        for tool in tools:
            tool.set_valign(Gtk.Align.CENTER)
            header.append(tool)
        self.open(header, *content)

    def ask(
        self, path: str, then: Callable[[Any, str | None], None], body: Any = None, method: str | None = None,
        timeout: float = TIMEOUT,
    ) -> None:
        """Ask the server without blocking. The answer is dropped if another screen is open by then."""
        shown = self.shown

        def finish(answer: Any, problem: str | None) -> bool:
            if shown == self.shown:
                then(answer, problem)
            return GLib.SOURCE_REMOVE

        def work() -> None:
            GLib.idle_add(finish, *request(self.server, path, body, method, timeout))

        threading.Thread(target=work, daemon=True).start()

    def follow(self, boot: str | None, pairing: str | None) -> None:
        """Called with every answer of the server."""
        self.server_boot = boot
        if self.boot and boot != self.boot:
            self.close()
        # An answer from before the code was made may still arrive, so the first difference does not count.
        self.unknown = self.unknown + 1 if self.pairing and pairing != self.pairing else 0
        if self.unknown > 1:
            self.close()

    def room(self) -> tuple[int, int]:
        """The size of the whole window, which is known even before this opens."""
        return self.get_root().get_width(), self.get_root().get_height()

    def actions(self, *buttons: Gtk.Button) -> Gtk.Box:
        """Large buttons that share the width, or below each other on a narrow screen."""
        width, height = self.room()
        across = height <= width or len(buttons) < 3
        row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL,
            spacing=10, homogeneous=True, margin_top=12, margin_start=16, margin_end=16,
        )
        for one in buttons:
            one.set_size_request(-1, 56)
            row.append(one)
        return row

    # Pairing

    def open_pairing(self) -> None:
        self.open(note("등록 코드를 만드는 중…"))
        self.ask("display/pairing", self.show_pairing, method="POST")

    def show_pairing(self, info: Any, problem: str | None) -> None:
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
        if problem:
            # Without a network there is nothing to pair with, so offer the way to get one.
            text.append(label(problem))
            text.append(self.actions(button("기기 설정", self.open_settings), button("닫기", self.close)))
            text.set_vexpand(True)
            text.set_margin_start(16)
            text.set_margin_end(16)
            self.open(text)
            return
        width, height = self.room()
        upright = height > width
        text.append(label("폰 카메라로 찍거나 주소를 여세요"))
        address = label(info["url"].removeprefix("http://"), "muted")
        address.set_wrap_mode(Pango.WrapMode.CHAR)
        text.append(address)
        text.append(label(info["code"], "code", wrap=False))
        text.append(button("닫기", self.end_pairing, halign=Gtk.Align.START))
        size = min(width * 0.7, height * 0.45) if upright else min(width * 0.45, height * 0.8)
        both = Gtk.Box(
            spacing=20, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, vexpand=True, margin_start=16, margin_end=16,
            orientation=Gtk.Orientation.VERTICAL if upright else Gtk.Orientation.HORIZONTAL,
        )
        both.append(qr_code(info["modules"], int(size)))
        both.append(text)
        self.open(both)
        self.pairing, self.unknown = info["id"], 0

    def end_pairing(self) -> None:
        self.ask("display/pairing", lambda *_: None, method="DELETE")
        self.close()

    # Device settings

    def open_settings(self) -> None:
        status = Gtk.Grid(column_spacing=16, row_spacing=6, margin_top=8, margin_start=16, margin_end=16)

        def fill(rows: list[tuple[str, str]]) -> None:
            while child := status.get_first_child():
                status.remove(child)
            for i, (name, value) in enumerate(rows):
                status.attach(label(name, "muted", wrap=False), 0, i, 1, 1)
                status.attach(label(value, wrap=False, hexpand=True), 1, i, 1, 1)

        def show_device(device: Any, problem: str | None) -> None:
            if problem:
                return fill([("상태", problem)])

            def show_all(networks: Any, _) -> None:
                active = next((n["ssid"] for n in networks or [] if n["active"]), "연결 안 됨")
                fill([
                    ("와이파이", active),
                    ("인터넷", "연결됨" if device["internet"] else "연결 안 됨"),
                    ("주소", device["address"] or "없음"),
                    ("기기 이름", device["name"]),
                ])

            self.ask("device/networks", show_all)

        def count_updates(found: Any, _) -> None:
            if count := len(updatable(found)) if found else 0:
                updates.set_label(f"업데이트 {count}")

        updates = button("업데이트", self.show_updates)
        fill([("상태", "확인 중…")])
        self.show_screen("기기 설정", self.close, status, self.actions(
            button("와이파이", self.show_networks),
            button("앱 재시작", lambda: self.confirm("앱 재시작", "Nookboard를 다시 시작할까요?", "restart")),
            button("기기 재부팅", lambda: self.confirm(
                "기기 재부팅", "기기를 재부팅할까요? 1분 정도 걸립니다.", "reboot")),
            button("전원 끄기", lambda: self.confirm(
                "전원 끄기", "기기의 전원을 끌까요? 다시 켜려면 전원 케이블을 뽑았다가 꽂으세요.", "poweroff",
                "전원을 끄는 중… 초록색 불이 더 깜빡이지 않으면 케이블을 뽑아도 됩니다.",
                button("화면만 끄기", self.screen_off))),
        ), tools=(updates,))
        self.ask("device/status", show_device)
        self.ask("device/updates", count_updates)

    def screen_off(self) -> None:
        self.close()
        self.switch_off()

    def confirm(
        self, title: str, question: str, path: str, progress: str = "다시 시작하는 중…", *others: Gtk.Button
    ) -> None:
        boot = None

        def go() -> None:
            nonlocal boot
            boot = self.server_boot  # Before asking: the server may be back sooner than its answer.
            self.show_screen(title, None, note(progress))
            self.busy = True
            self.ask(f"device/{path}", done, {})

        def done(_, problem: str | None) -> None:
            if problem:
                self.show_screen(title, self.open_settings, note(problem))
                return
            self.busy, self.boot = False, boot
            self.stay(RESTART)

        self.show_screen(title, self.open_settings, note(question), self.actions(
            button("취소", self.open_settings), *others, button(title, go)))

    # Updates

    def show_updates(self) -> None:
        self.show_screen("업데이트", self.open_settings, note("불러오는 중…"))
        self.ask("device/updates", self.list_updates)

    def check_updates(self) -> None:
        self.show_screen("업데이트", self.open_settings, note("새 버전을 확인하는 중…"))
        self.ask("device/updates?refresh=true", self.list_updates, timeout=UPDATE_TIMEOUT)

    def list_updates(self, found: Any, problem: str | None) -> None:
        refresh = button("↻", self.check_updates)
        if problem:
            self.show_screen("업데이트", self.open_settings, note(problem), tools=(refresh,))
            return
        progress = found["core"]["progress"] or {}
        if progress.get("state") == "running":
            self.watch_update(progress["message"])
            return
        lines = update_lines(found)
        room = max(1, (self.room()[1] - HEADER_PX - ACTIONS_PX) // LINE_PX)
        if len(lines) > room:
            lines = [*lines[:room - 1], f"외 {len(lines) - room + 1}개"]
        content = [label(line, wrap=len(lines) < room, margin_start=16, margin_end=16, margin_top=4) for line in lines]
        if updatable(found):
            content.append(self.actions(button("모두 업데이트", self.update_everything)))
        self.show_screen("업데이트", self.open_settings, *content, tools=(refresh,))

    def update_everything(self) -> None:
        self.show_screen("업데이트", None, note("업데이트하는 중…"))
        self.busy = True
        self.ask("device/update", self.list_updates, {}, timeout=UPDATE_TIMEOUT)

    def watch_update(self, message: str) -> None:
        """Until the update of the core restarts this display, or fails before that."""
        text = note(message)

        def ask() -> bool:
            self.ask("device/updates", show)
            return GLib.SOURCE_REMOVE

        def show(found: Any, _) -> None:
            progress = found["core"]["progress"] if found else None  # The server may be stopped already.
            if progress and progress["state"] != "running":
                self.show_screen("업데이트", self.open_settings, note(progress["message"]))
                return
            if progress:
                text.set_label(progress["message"])
            GLib.timeout_add_seconds(2, ask)

        self.show_screen("업데이트", None, text, note("전원을 끄지 마세요. 끝나면 화면이 다시 시작됩니다."))
        self.busy = True
        ask()

    def show_networks(self) -> None:
        # The touchscreen may act as a mouse, which cannot drag a list, so the list has pages.
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        networks: list[dict[str, Any]] | None = None
        page = 0

        def fill(*children: Gtk.Widget) -> None:
            while child := rows.get_first_child():
                rows.remove(child)
            for child in children:
                rows.append(child)

        def turn(step: int) -> None:
            nonlocal page
            size = max(1, (self.room()[1] - HEADER_PX) // ROW_PX)
            last = max(0, -(-len(networks) // size) - 1)
            page = min(max(page + step, 0), last)
            before.set_sensitive(page > 0)
            after.set_sensitive(page < last)
            fill(*map(self.network_row, networks[page * size:(page + 1) * size]))
            if not networks:
                fill(note("주변에 와이파이가 없습니다"))

        def load(rescan: bool, then: Callable[[], None] = lambda: None) -> None:
            def show(found: Any, problem: str | None) -> None:
                nonlocal networks, page
                refresh.set_sensitive(True)
                if problem is None:
                    networks, page = found, 0
                    turn(0)
                elif networks is None:
                    fill(note(problem))
                then()

            refresh.set_sensitive(False)
            self.ask(f"device/networks?rescan={str(rescan).lower()}", show)

        refresh = button("↻", lambda: load(True))
        before = button("▲", lambda: turn(-1), sensitive=False)
        after = button("▼", lambda: turn(1), sensitive=False)
        fill(note("찾는 중…"))
        self.show_screen("와이파이", self.open_settings, rows, tools=(refresh, before, after))
        load(False, lambda: load(True))  # What is already known shows at once; a scan takes a few seconds.

    def network_row(self, network: dict[str, Any]) -> Gtk.Button:
        state = "" if network["secured"] else "비밀번호 없음"
        state = "연결됨" if network["active"] else "저장됨" if network["saved"] else state
        line = Gtk.Box(spacing=12)
        line.append(label(network["ssid"], wrap=False, hexpand=True))
        line.append(label(state, "muted", "small", wrap=False))
        line.append(signal_bars(network["signal"]))
        row = button("", lambda: self.show_network(network))
        row.set_child(line)
        row.add_css_class("network")
        return row

    def show_network(self, network: dict[str, Any]) -> None:
        ssid = network["ssid"]
        if not network["supported"]:
            self.show_screen(ssid, self.show_networks, note("이 와이파이의 보안 방식은 지원하지 않습니다"))
            return
        if network["secured"] and not network["saved"]:
            self.show_password(network)
            return

        def forgotten(_, problem: str | None) -> None:
            if problem:
                self.show_screen(ssid, self.show_networks, note(problem))
            else:
                self.show_networks()

        buttons = []
        if not network["active"]:
            buttons.append(button("연결", lambda: self.connect_to(network)))
        if network["secured"]:
            buttons.append(button("비밀번호 변경", lambda: self.show_password(network)))
        if network["saved"] and not network["active"]:
            buttons.append(button("저장 삭제", lambda: self.ask("device/forget", forgotten, {"ssid": ssid})))
        state = "저장된 와이파이입니다" if network["saved"] else "비밀번호가 없는 와이파이입니다"
        state = "연결되어 있습니다" if network["active"] else state
        self.show_screen(ssid, self.show_networks, note(state), self.actions(*buttons))

    def show_password(self, network: dict[str, Any], problem: str = "", typed: str = "") -> None:
        entry = Gtk.Entry(
            text=typed, visibility=False, max_length=MAX_PASSWORD, placeholder_text="비밀번호 (8자 이상)", hexpand=True
        )
        entry.get_delegate().set_cursor(Gdk.Cursor.new_from_name("none"))
        entry.get_delegate().set_input_purpose(Gtk.InputPurpose.PASSWORD)

        def join() -> None:
            if len(entry.get_text()) >= MIN_PASSWORD:
                self.connect_to(network, entry.get_text())

        def changed(*_) -> None:
            connect.set_sensitive(len(entry.get_text()) >= MIN_PASSWORD)
            self.stay()

        def toggle() -> None:
            entry.set_visibility(not entry.get_visibility())
            reveal.set_label("숨김" if entry.get_visibility() else "보기")

        connect = button("연결", join, sensitive=len(typed) >= MIN_PASSWORD)
        reveal = button("보기", toggle, focusable=False)
        entry.connect("changed", changed)
        entry.connect("activate", lambda _: join())
        line = Gtk.Box(spacing=6, margin_start=6, margin_end=6)
        line.append(entry)
        line.append(reveal)
        error = label(problem, "error", wrap=False, margin_start=13, margin_end=13)
        error.set_size_request(-1, 22)
        self.show_screen(network["ssid"], self.show_networks, line, error, Keyboard(entry), tools=(connect,))
        entry.grab_focus()
        entry.set_position(-1)

    def connect_to(self, network: dict[str, Any], password: str | None = None) -> None:
        def done(_, problem: str | None) -> None:
            if not problem:
                self.open_settings()
            elif network["secured"]:
                self.show_password(network, problem, password or "")
            else:
                self.show_screen(network["ssid"], self.show_networks, note(problem))

        self.show_screen(network["ssid"], None, note("연결하는 중… 1분 넘게 걸릴 수 있습니다"))
        self.busy = True
        self.ask("device/connect", done, {"ssid": network["ssid"], "password": password}, timeout=CONNECT_TIMEOUT)
