"""Fullscreen, single-touch calibration. Read the named panel before compositor mapping."""

import fcntl
import json
import math
import os
from pathlib import Path
import statistics
import struct
import sys
import time

DEVICE = "ADS7846 Touchscreen"
TARGETS = ((.12, .15), (.88, .15), (.88, .85), (.12, .85), (.5, .5))
EVENT = struct.Struct("@llHHi")
ABS = struct.Struct("6i")
BTN_TOUCH = 330
EVIOCGRAB = 0x40044590


def device():
    names = Path("/sys/class/input").glob("event*/device/name")
    devices = [p.parents[1].name for p in names if p.read_text().strip() == DEVICE]
    if len(devices) != 1:
        raise ValueError("ADS7846 터치스크린 한 대를 연결하세요.")
    return Path("/dev/input") / devices[0]


def axis(fd, number):
    current, low, high, *_ = ABS.unpack(fcntl.ioctl(fd, 0x80184540 + number, bytes(ABS.size)))
    if high <= low:
        raise ValueError("터치 장치가 좌표 범위를 제공하지 않습니다.")
    return current, low, high


class Press:
    """Collect complete event frames until release. Ignore short bounce between targets."""

    def __init__(self, axes):
        self.axes = axes
        self.xy = [value for value, _, _ in axes]
        self.down = False
        self.after = 0
        self.frames = []

    def feed(self, event, code, value, now):
        if event == 3 and code in (0, 1):  # EV_ABS
            self.xy[code] = value
        elif event == 1 and code == BTN_TOUCH:
            self.down = bool(value) and now >= self.after
        elif event == 0 and code == 3:  # SYN_DROPPED
            self.down = False
            self.frames.clear()
        elif event == 0 and code == 0:  # SYN_REPORT
            if self.down:
                self.frames.append(tuple((v-lo)/(hi-lo) for v, (_, lo, hi) in zip(self.xy, self.axes)))
            elif self.frames:
                frames, self.frames = self.frames, []
                self.after = now + .3
                point = tuple(statistics.median(axis) for axis in zip(*frames))
                if max(math.dist(p, point) for p in frames) < .075:
                    return point
        return None


def run(fd, output):
    os.environ.setdefault("GSK_RENDERER", "cairo")
    os.environ.setdefault("GDK_DEBUG", "no-vsync")
    os.environ.setdefault("GTK_A11Y", "none")
    from .painter import FONTS, use_fonts
    use_fonts(FONTS, Path(os.environ["XDG_RUNTIME_DIR"]))
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gdk

    display = Gdk.Display.get_default()
    monitor = next((m for m in display.get_monitors() if m.get_connector() == output), None) if display else None
    if monitor is None:
        raise ValueError("SPI 화면을 찾지 못했습니다.")
    window = Gtk.Window(title="Nookboard 터치 보정")
    window.fullscreen_on_monitor(monitor)
    window.set_cursor(Gdk.Cursor.new_from_name("none"))
    layer = Gtk.Overlay()
    area = Gtk.DrawingArea()
    layer.set_child(area)
    title = Gtk.Label(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, wrap=True, justify=Gtk.Justification.CENTER)
    layer.add_overlay(title)
    window.set_child(layer)
    loop = GLib.MainLoop()
    window.connect("close-request", lambda *_: loop.quit())
    step = 0

    def draw(_, ctx, width, height):
        ctx.set_source_rgb(.063, .078, .094)
        ctx.paint()
        x, y = TARGETS[step]
        ctx.translate(x * width, y * height)
        ctx.set_source_rgb(.94, .70, .35)
        ctx.set_line_width(2.5)
        ctx.arc(0, 0, 19, 0, math.tau)
        ctx.stroke()
        ctx.arc(0, 0, 4, 0, math.tau)
        ctx.fill()
        for _ in range(4):
            ctx.move_to(9, 0)
            ctx.line_to(26, 0)
            ctx.stroke()
            ctx.rotate(math.pi / 2)

    def show():
        title.set_valign(Gtk.Align.START if step == 4 else Gtk.Align.CENTER)
        title.set_margin_top(18 if step == 4 else 0)
        title.set_markup(f'<span foreground="#f0b35a" weight="bold">{step + 1} / 5</span>  '
                         '<span foreground="#f2f4f5">표시된 점의 중심을 눌렀다 떼세요</span>')
        area.queue_draw()

    press = Press([axis(fd, i) for i in range(2)])
    fcntl.ioctl(fd, EVIOCGRAB, 1)

    def read():
        nonlocal step
        try:
            data = os.read(fd, EVENT.size * 128)
        except BlockingIOError:
            return True
        except OSError:
            loop.quit()
            return False
        if not data:
            loop.quit()
            return False
        for _, _, kind, code, value in EVENT.iter_unpack(data):
            point = press.feed(kind, code, value, time.monotonic())
            if point:
                print(json.dumps(point), flush=True)
                step += 1
                if step == len(TARGETS):
                    loop.quit()
                    return False
                show()
        return True

    area.set_draw_func(draw)
    show()
    window.present()
    GLib.timeout_add(16, read)
    GLib.timeout_add_seconds(120, loop.quit)
    loop.run()
    if step != len(TARGETS):
        raise ValueError("보정이 중단되었습니다. 다시 시작하세요.")


if __name__ == "__main__":
    try:
        with device().open("rb", buffering=0) as touch:
            os.set_blocking(touch.fileno(), False)
            run(touch.fileno(), sys.argv[1])
    except ValueError as error:
        print(json.dumps(str(error)))
    except OSError:
        print(json.dumps("터치 장치를 열 수 없습니다. 사용 권한과 다른 보정 프로그램을 확인하세요."))
