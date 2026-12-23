"""What opens over the board: the settings of the device itself, and pairing.

The settings work without a network, which is when they are needed most.
"""

import json
import threading
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from gi.repository import Gdk, GLib, Gtk, Pango

from ..local import Server
from .keyboard import Keyboard
from .settings import WATCH, Action, Row, Settings
from .widgets import button, label, menu_row, note, qr_code

IDLE = 120
RESTART = 60
TIMEOUT = 30
MIN_PASSWORD, MAX_PASSWORD = 8, 64
HEADER_PX, ROW_PX = 56, 52  # Five rows fit on a 480x320 screen.
LINE_PX, ACTIONS_PX = 26, 80

Choice = tuple[str, Action | None]  # The text of a button and what it does. Without that it is disabled.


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


@dataclass
class Place:
    """A screen on the way from the first one to the one that is open."""

    draw: Action
    page: int = 0


class Panels(Gtk.Box):
    def __init__(self, server: Server, closed: Action, switch_off: Action):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.add_css_class("panel")
        self.server, self.closed = server, closed
        self.settings = Settings(self, switch_off)
        self.places: list[Place] = []
        self.known: dict[str, Any] = {}  # The last answers, to show at once when a screen opens again.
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

    def open_settings(self) -> None:
        self.start(self.settings.root)

    def open_pairing(self) -> None:
        self.start(self.pair)

    # Moving between screens

    def start(self, screen: Action) -> None:
        self.places.clear()
        self.go(screen)

    def go(self, screen: Action) -> None:
        self.places.append(Place(screen))
        screen()

    def back(self) -> None:
        self.places.pop()
        self.redraw()

    def back_to(self, screen: Action) -> None:
        while self.places and self.places[-1].draw != screen:
            self.places.pop()
        self.redraw()

    def redraw(self) -> None:
        if self.places:
            self.places[-1].draw()
        else:
            self.close()

    def close(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.places.clear()
        self.known.clear()
        self.clear()  # Leaves no typed password behind.
        self.set_visible(False)
        self.closed()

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

    def open(self, *content: Gtk.Widget) -> None:
        self.clear()
        for child in content:
            self.append(child)
        self.set_visible(True)
        self.stay()

    def show_screen(
        self, title: str, *content: Gtk.Widget, tools: tuple[Gtk.Widget, ...] = (), back: Action | None = None
    ) -> None:
        header = Gtk.Box(spacing=6, margin_start=6, margin_end=6)
        header.set_size_request(-1, HEADER_PX)
        if back:
            header.append(button("닫기" if len(self.places) == 1 else "뒤로", back, valign=Gtk.Align.CENTER))
        header.append(label(title, "title", wrap=False, hexpand=True, margin_start=5))
        for tool in tools:
            tool.set_valign(Gtk.Align.CENTER)
            header.append(tool)
        self.open(header, *content)

    def follow(self, boot: str | None, pairing: str | None) -> None:
        """Called with every answer of the server."""
        self.server_boot = boot
        if self.boot and boot != self.boot:
            self.close()
        # An answer from before the code was made may still arrive, so the first difference does not count.
        self.unknown = self.unknown + 1 if self.pairing and pairing != self.pairing else 0
        if self.unknown > 1:
            self.back()

    def room(self) -> tuple[int, int]:
        """The size of the whole window, which is known even before this opens."""
        return self.get_root().get_width(), self.get_root().get_height()

    def choice(self, choice: Choice) -> Gtk.Button:
        text, action = choice
        return button(text, action or (lambda: None), sensitive=action is not None)

    def actions(self, *choices: Choice) -> Gtk.Box:
        """Large buttons that share the width, or below each other on a narrow screen."""
        width, height = self.room()
        across = height <= width or len(choices) < 3
        row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL,
            spacing=10, homogeneous=True, margin_top=12, margin_start=16, margin_end=16,
        )
        for one in map(self.choice, choices):
            one.set_size_request(-1, 56)
            row.append(one)
        return row

    # What the settings are made of

    def menu(self, title: str, rows: list[Row], tool: Choice | None = None, empty: str = "") -> None:
        # The touchscreen may act as a mouse, which cannot drag a list, so the list has pages.
        place = self.places[-1]
        size = max(1, (self.room()[1] - HEADER_PX) // ROW_PX)
        last = max(0, -(-len(rows) // size) - 1)
        listed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        def turn(step: int) -> None:
            place.page = min(max(place.page + step, 0), last)
            before.set_sensitive(place.page > 0)
            after.set_sensitive(place.page < last)
            while child := listed.get_first_child():
                listed.remove(child)
            for row in rows[place.page * size:(place.page + 1) * size]:
                listed.append(menu_row(row))
            if not rows:
                listed.append(note(empty))

        before, after = button("▲", lambda: turn(-1)), button("▼", lambda: turn(1))
        turn(0)
        tools = ([self.choice(tool)] if tool else []) + ([before, after] if last else [])
        self.show_screen(title, listed, tools=tuple(tools), back=self.back)

    def message(
        self, title: str, text: str, *choices: Choice, tool: Choice | None = None, big: bool = False,
        back: Action | None = None,
    ) -> None:
        content = [label(text, "big", halign=Gtk.Align.CENTER, margin_top=16) if big else note(text)]
        if choices:
            content.append(self.actions(*choices))
        self.show_screen(title, *content, tools=(self.choice(tool),) if tool else (), back=back or self.back)

    def lines(self, title: str, lines: list[str], *choices: Choice, tool: Choice | None = None) -> None:
        room = max(1, (self.room()[1] - HEADER_PX - ACTIONS_PX) // LINE_PX)
        if len(lines) > room:
            lines = [*lines[:room - 1], f"외 {len(lines) - room + 1}개"]
        content = [label(line, wrap=len(lines) < room, margin_start=16, margin_end=16, margin_top=4) for line in lines]
        if choices:
            content.append(self.actions(*choices))
        self.show_screen(title, *content, tools=(self.choice(tool),) if tool else (), back=self.back)

    def wait(self, title: str, text: str) -> None:
        """Nobody can leave this screen before something else replaces it."""
        self.show_screen(title, note(text))
        self.busy = True

    def password(self, title: str, join: Callable[[str], None], problem: str = "", typed: str = "") -> None:
        entry = Gtk.Entry(
            text=typed, visibility=False, max_length=MAX_PASSWORD, placeholder_text="비밀번호 (8자 이상)", hexpand=True
        )
        entry.get_delegate().set_cursor(Gdk.Cursor.new_from_name("none"))
        entry.get_delegate().set_input_purpose(Gtk.InputPurpose.PASSWORD)

        def finish() -> None:
            if len(entry.get_text()) >= MIN_PASSWORD:
                join(entry.get_text())

        def changed(*_) -> None:
            connect.set_sensitive(len(entry.get_text()) >= MIN_PASSWORD)
            self.stay()

        def toggle() -> None:
            entry.set_visibility(not entry.get_visibility())
            reveal.set_label("숨김" if entry.get_visibility() else "보기")

        connect = button("연결", finish, sensitive=len(typed) >= MIN_PASSWORD)
        reveal = button("보기", toggle, focusable=False)
        entry.connect("changed", changed)
        entry.connect("activate", lambda _: finish())
        line = Gtk.Box(spacing=6, margin_start=6, margin_end=6)
        line.append(entry)
        line.append(reveal)
        error = label(problem, "error", wrap=False, margin_start=13, margin_end=13)
        error.set_size_request(-1, 22)
        self.show_screen(title, line, error, Keyboard(entry), tools=(connect,), back=self.back)
        entry.grab_focus()
        entry.set_position(-1)

    # Talking to the server. An answer is dropped if another screen is open by then.

    def ask(
        self, path: str, then: Callable[[Any, str | None], None], body: Any = None, method: str | None = None,
        timeout: float = TIMEOUT,
    ) -> None:
        self.ask_all([path], lambda answers: then(*answers[0]), body, method, timeout)

    def ask_all(
        self, paths: list[str], then: Callable[[list[tuple[Any, str | None]]], None], body: Any = None,
        method: str | None = None, timeout: float = TIMEOUT,
    ) -> None:
        shown = self.shown

        def finish(answers: list[tuple[Any, str | None]]) -> bool:
            if shown == self.shown:
                then(answers)
            return GLib.SOURCE_REMOVE

        def work() -> None:
            GLib.idle_add(finish, [request(self.server, path, body, method, timeout) for path in paths])

        threading.Thread(target=work, daemon=True).start()

    def later(self, seconds: int, action: Action) -> None:
        shown = self.shown

        def run() -> bool:
            if shown == self.shown:
                action()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add_seconds(seconds, run)

    def load(
        self, title: str, draw: Callable[..., None], *paths: str, partial: bool = False, fresh: bool = False,
        watch: Callable[..., bool] | None = None, then: Action | None = None,
    ) -> None:
        """Draw what is known at once, and again if the answers differ.

        A partial screen can do without some answers, and gets None for them. A fresh one does not show old ones.
        While watch says so, it asks again and again.
        """
        def known() -> list[Any]:
            return [self.known.get(path) for path in paths]

        def show(answers: list[tuple[Any, str | None]]) -> None:
            problem = next((problem for _, problem in answers if problem), None)
            if problem and not (partial and any(problem is None for _, problem in answers)):
                self.message(title, problem, ("다시 시도", self.redraw))
                return
            before = known()
            self.known |= {path: answer for path, (answer, _) in zip(paths, answers)}
            if not drawn or known() != before:
                draw(*known())
            if watch and watch(*known()):
                self.later(WATCH, look)
            if then:
                then()

        def look() -> None:
            nonlocal drawn
            drawn = True
            self.ask_all(list(paths), show)

        drawn = not fresh and all(path in self.known for path in paths)
        if drawn:
            draw(*known())
        else:
            self.show_screen(title, note("확인하는 중…"), back=self.back)
        self.ask_all(list(paths), show)

    def refresh(self, title: str, draw: Callable[[Any], None], path: str, query: str) -> None:
        """Ask for something better than what is known, which stays on the screen until then."""
        def show(answer: Any, problem: str | None) -> None:
            if problem:
                self.message(title, problem, ("다시 시도", self.redraw))
                return
            self.known[path] = answer
            draw(answer)

        self.ask(path + query, show)

    def act(
        self, title: str, progress: str, path: str, body: Any = None, method: str = "POST",
        then: Callable[..., None] | None = None, failed: Callable[[str], None] | None = None, timeout: float = TIMEOUT,
    ) -> None:
        """Do something that takes a while. An answer with content goes on to the next step."""
        def done(answer: Any, problem: str | None) -> None:
            self.known.clear()
            if problem:
                (failed or (lambda problem: self.message(title, problem, back=self.redraw)))(problem)
            elif answer is None:
                (then or self.redraw)()
            else:
                then(answer)

        self.wait(title, progress)
        self.ask(path, done, body, method, timeout)

    def change(self, title: str, path: str, body: Any) -> None:
        """Do something that is quick enough to stay on the screen."""
        def done(_, problem: str | None) -> None:
            if problem:
                self.message(title, problem, back=self.redraw)
            else:
                self.redraw()

        self.ask(path, done, body, "PUT")

    def restart(self, title: str, path: str, progress: str) -> None:
        boot = self.server_boot  # Before asking: the server may be back sooner than its answer.

        def done(_, problem: str | None) -> None:
            if problem:
                self.message(title, problem, back=self.redraw)
                return
            self.busy, self.boot = False, boot
            self.stay(RESTART)

        self.wait(title, progress)
        self.ask(path, done, {})

    # Pairing

    def pair(self) -> None:
        self.open(note("등록 코드를 만드는 중…"))
        self.ask("display/pairing", self.show_code, method="POST")

    def show_code(self, info: Any, problem: str | None) -> None:
        first = len(self.places) == 1
        if problem:
            # Without a network there is nothing to pair with, so offer the way to get one.
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, vexpand=True)
            text.append(note(problem))
            settings = [("기기 설정", self.open_settings)] if first else []
            text.append(self.actions(*settings, ("닫기" if first else "뒤로", self.back)))
            self.open(text)
            return
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
        width, height = self.room()
        upright = height > width
        text.append(label("폰 카메라로 찍거나 주소를 여세요"))
        address = label(info["url"].removeprefix("http://"), "muted")
        address.set_wrap_mode(Pango.WrapMode.CHAR)
        text.append(address)
        text.append(label(info["code"], "code", wrap=False))
        text.append(button("닫기" if first else "뒤로", self.end_pairing, halign=Gtk.Align.START))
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
        self.back()
