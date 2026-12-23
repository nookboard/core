"""The parts that the panels are made of, and how they look."""

from collections.abc import Callable

from gi.repository import Gdk, Gtk, Pango

from .painter import keep_words
from .settings import Row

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
.panel .line { min-height: 51px; padding: 0 16px; border: 0 solid #2c3740; border-top-width: 1px; border-radius: 0; }
.panel .big { font-size: 48px; font-weight: 600; }
.panel switch { min-width: 46px; min-height: 26px; border: 0; border-radius: 13px; background: #4a5963; box-shadow: none; }
.panel switch:checked { background: #f0b35a; }
.panel switch slider {
  min-width: 20px; min-height: 20px; margin: 3px; border: 0; border-radius: 10px; background: #f2f4f5; box-shadow: none;
}
.panel switch image { color: transparent; }
.panel entry {
  min-height: 42px; padding: 0 12px; border: 1px solid #9aa5ad; border-radius: 8px;
  background: none; box-shadow: none; outline: none; color: inherit; caret-color: #f2f4f5;
}
.panel .keyboard button { min-width: 0; min-height: 0; padding: 0; border: 0; background: #232c33; font-size: 18px; }
.panel .keyboard button:active { background: #4a5963; }
"""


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


def menu_row(row: Row) -> Gtk.Widget:
    line = Gtk.Box(spacing=12)
    line.append(label(row.title, wrap=False, hexpand=True))
    if row.value:
        line.append(label(row.value, "muted", "small", wrap=False))
    if row.signal is not None:
        line.append(signal_bars(row.signal))
    if row.on is not None:
        # The whole row is the button, so the switch itself takes no touches.
        line.append(Gtk.Switch(active=row.on, can_target=False, focusable=False, valign=Gtk.Align.CENTER))
    elif row.action:
        line.append(label("›", "muted", wrap=False))
    if row.action is None:
        line.add_css_class("line")
        return line
    made = button("", row.action)
    made.set_child(line)
    made.add_css_class("line")
    return made
