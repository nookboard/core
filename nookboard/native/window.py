"""The full-screen window on the Pi's own display."""

import os
import signal
import threading
import time
from datetime import datetime

# A small screen needs no graphics chip, and going without one saves its drivers' memory.
os.environ.setdefault("GSK_RENDERER", "cairo")
# Small SPI screens report nonsense such as 0.007 Hz, and GTK would wait that long before drawing again.
# The board draws about once a second, so it does not need to follow the screen's pace at all.
os.environ.setdefault("GDK_DEBUG", "no-vsync")
# The panels have a keyboard of their own, so the desktop's must not open as well.
os.environ.setdefault("GTK_A11Y", "none")  # A small desktop has no service for it, and GTK would warn.
os.environ.setdefault("GTK_IM_MODULE", "gtk-im-context-simple")

import gi  # noqa: E402

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from ..local import Server  # noqa: E402
from ..night import Sleep, light  # noqa: E402
from ..outputs import spi_output  # noqa: E402
from .board import Board  # noqa: E402
from .painter import draw_notice, draw_page  # noqa: E402
from .panels import Panels, request  # noqa: E402
from .touch import Touch  # noqa: E402
from .widgets import use_style  # noqa: E402

POLL_SECONDS = 2
REFRESH_TIMEOUT = 150  # It may have to join the Wi-Fi again first.
REST = 10  # Between two refreshes, to spare the services the plugins ask.
NOTICE_SECONDS = 3
CALM, ALARM = "#2c3740", "#7a2e2e"


def fetch(server: Server, page: int, dark: bool) -> bytes | None:
    try:
        with server.open(f"display/state?page={page}&dark={str(dark).lower()}") as response:
            return response.read()
    except OSError:
        return None


class Display:
    def __init__(self, app: Gtk.Application, server: Server):
        self.board = Board()
        self.server = server
        self.touch = Touch()
        self.sleep = Sleep()
        self.dark: bool | None = None  # Unknown at first: the last run may have left the backlight off.
        self.waking = False  # The touch that lights the screen must not do anything else.
        self.boot: str | None = None
        self.told = 0, False  # The page and darkness that the server knows.
        self.news = threading.Event()  # They changed, so do not wait to tell.
        self.unpaired = False  # Nobody can change anything yet, so show how to.

        self.notice: tuple[str, str] | None = None  # Text and color.
        self.refreshing = False
        self.rested = 0.0

        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self.draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.press)
        drag.connect("drag-update", self.move)
        drag.connect("drag-end", self.release)
        self.area.add_controller(drag)

        window = Gtk.ApplicationWindow(application=app, title="Nookboard")
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        use_style()
        self.panels = Panels(server, self.area.queue_draw, self.switch_off)
        layers = Gtk.Overlay(child=self.area)
        layers.add_overlay(self.panels)
        window.set_child(layers)
        window.set_cursor(Gdk.Cursor.new_from_name("none"))
        monitors = {monitor.get_connector(): monitor for monitor in window.get_display().get_monitors()}
        if connector := spi_output(monitors):
            window.fullscreen_on_monitor(monitors[connector])
        else:
            window.fullscreen()
        window.present()

        threading.Thread(target=self.poll, daemon=True).start()
        self.tick()

    def poll(self) -> None:
        while True:
            self.news.clear()
            self.told = self.board.page, bool(self.dark)
            GLib.idle_add(self.receive, fetch(self.server, *self.told))
            self.news.wait(POLL_SECONDS)

    def receive(self, raw: bytes | None) -> None:
        self.board.receive(raw)
        self.sleep.night = self.board.night
        if raw is not None:
            if self.boot != self.board.boot:
                self.boot, self.unpaired = self.board.boot, not self.board.paired
            self.panels.follow(self.board.boot, self.board.pairing)
        self.refresh()

    def tick(self) -> None:
        """Wake up just after every full second."""
        self.refresh()
        GLib.timeout_add(1002 - int(time.time() * 1000) % 1000, self.tick)

    def switch_off(self) -> None:
        self.sleep.switch_off(datetime.now())
        self.refresh()

    def darken(self, dark: bool) -> None:
        if dark != self.dark:
            self.dark = dark
            light(not dark)
            self.area.queue_draw()

    def refresh(self) -> None:
        # An open panel is in use, and closes by itself.
        self.darken(not self.panels.get_visible() and self.sleep.dark(datetime.now(), time.monotonic()))
        if self.told != (self.board.page, bool(self.dark)):
            self.news.set()
        if self.panels.get_visible():
            return  # Closing it draws the board again.
        if self.unpaired and self.area.get_width():
            self.unpaired = False
            self.panels.open_pairing()
        elif self.board.outdated(datetime.now()):
            self.area.queue_draw()

    def press(self, _, x: float, y: float) -> None:
        self.waking = bool(self.dark)
        self.sleep.touch(datetime.now(), time.monotonic())
        if self.waking:
            self.refresh()
            return
        self.turn(self.touch.press(x, y, self.area.get_width(), time.monotonic()))

    def move(self, drag: Gtk.GestureDrag, dx: float, dy: float) -> None:
        if self.waking:
            return
        _, x, y = drag.get_start_point()
        self.turn(self.touch.move(x + dx, y + dy))

    def release(self, drag: Gtk.GestureDrag, dx: float, dy: float) -> None:
        if self.waking:
            return
        self.move(drag, dx, dy)
        _, x, y = drag.get_start_point()
        gesture = self.touch.release(x + dx, y + dy, time.monotonic())
        if gesture == "pull":
            self.fetch_again()
        elif gesture == "left":
            self.panels.open_settings()
        elif gesture == "right":
            self.panels.open_pairing()

    def fetch_again(self) -> None:
        """Have the plugins get new data, not just draw what is here again."""
        if self.refreshing or time.monotonic() < self.rested:
            return
        self.refreshing = True
        self.say("새로고침하는 중", CALM)

        def work() -> None:
            _, problem = request(self.server, "device/refresh", {}, timeout=REFRESH_TIMEOUT)
            GLib.idle_add(self.fetched, problem)

        threading.Thread(target=work, daemon=True).start()

    def fetched(self, problem: str | None) -> None:
        self.refreshing, self.rested = False, time.monotonic() + REST
        if problem:
            self.say(problem, ALARM)
        GLib.timeout_add_seconds(NOTICE_SECONDS, self.say, None)

    def say(self, text: str | None, color: str = CALM) -> None:
        self.notice = (text, color) if text else None
        self.area.queue_draw()

    def turn(self, step: int) -> None:
        if step:
            self.board.turn(step)
            self.refresh()

    def draw(self, _, ctx, width: int, height: int) -> None:
        if self.dark:
            ctx.set_source_rgb(0, 0, 0)
            ctx.paint()
            return
        draw_page(ctx, self.board.items, width, height, datetime.now())
        if self.board.offline:
            draw_notice(ctx, "서버 연결 끊김", width, height)
        elif self.notice:
            draw_notice(ctx, self.notice[0], width, height, self.notice[1])


def run(server: Server) -> None:
    app = Gtk.Application(application_id="org.nookboard.Display")
    app.connect("activate", lambda app: Display(app, server))
    # Whatever comes after this display, such as the desktop, needs the light.
    app.connect("shutdown", lambda _: light(True))
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, app.quit)
    app.run()
