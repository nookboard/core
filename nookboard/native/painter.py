"""Draws checked views with Cairo and Pango. Knows nothing about windows, so it can also make pictures.

Runs on the system's Python, where the bindings are, so it uses only the standard library besides them.
"""

import logging
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from ..fonts import FAMILIES  # noqa: E402
from ..notation import path_steps, rgba  # noqa: E402
from .board import Node, text_of  # noqa: E402

log = logging.getLogger(__name__)

FALLBACK = "Noto Sans KR"
STALE_OPACITY = 0.45
FONTS = Path.home() / ".local/share/nookboard/fonts"  # Filled by deploy/native.sh.
P = Pango.SCALE


def use_fonts(folder: Path, runtime: Path) -> None:
    """Draw with the fonts in this folder only. Has to run before GTK is imported or text is drawn."""
    config = runtime / "nookboard-fonts.conf"
    text = f"""<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><dir>{folder}</dir><cachedir prefix="xdg">fontconfig</cachedir></fontconfig>"""
    # The display and the preview share this file, so do not empty it while the other may be reading.
    if not config.exists() or config.read_text() != text:
        config.write_text(text)
    os.environ["FONTCONFIG_FILE"] = str(config)


def missing_fonts() -> list[str]:
    found = {family.get_name() for family in PangoCairo.FontMap.get_default().list_families()}
    return sorted(set(FAMILIES.values()) - found)


def keep_words(attrs: Pango.AttrList, text: str) -> None:
    """Break Korean words only at spaces. Pango would break them after any syllable."""
    for word in re.finditer(rb"[^\s]+", text.encode()):
        whole = Pango.attr_allow_breaks_new(False)
        whole.start_index, whole.end_index = word.span()
        attrs.insert(whole)


class Painter:
    def __init__(self, ctx: cairo.Context, width: float, height: float, now: datetime):
        self.ctx, self.now = ctx, now
        self.w, self.h = width, height
        self.u = min(width / 100, height * 1.5 / 100)
        # Parents ask for the sizes of everything inside them, at every level again.
        self._sizes: dict[tuple[int, float | None], tuple[float, float]] = {}

    def draw(self, view: Node) -> None:
        self.place(view, 0, 0, self.w, self.h)

    # Measuring

    def layout(self, node: Node, width: float | None, fit: bool = False):
        layout = PangoCairo.create_layout(self.ctx)
        font = Pango.FontDescription()
        font.set_family(f"{FAMILIES[node['font']]},{FALLBACK}")
        font.set_weight(node["weight"])
        size = node["size"] * self.u
        font.set_absolute_size(size * P)
        layout.set_font_description(font)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_font_features_new("tnum=1"))
        if spacing := node["spacing"]:
            attrs.insert(Pango.attr_letter_spacing_new(round(spacing * size * P)))
        value = text_of(node, self.now)
        if node["wrap"]:
            keep_words(attrs, value)
        layout.set_attributes(attrs)
        layout.set_text(value, -1)
        if node["wrap"] and width is not None:
            layout.set_width(math.ceil(width) * P)
            layout.set_wrap(Pango.WrapMode.WORD)
        elif fit and width is not None:
            layout.set_width(math.ceil(width) * P)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        return layout, size * node["line"]

    def size(self, node: Node, width: float | None = None) -> tuple[float, float]:
        key = id(node), width
        if key not in self._sizes:
            self._sizes[key] = self._measure(node, width)
        return self._sizes[key]

    def _measure(self, node: Node, width: float | None) -> tuple[float, float]:
        kind = node["type"]
        if "w" in node:
            width = node["w"] * self.u
        if kind == "text":
            layout, line = self.layout(node, width)
            w, h = layout.get_size()[0] / P, line * layout.get_line_count()
        elif kind == "icon":
            w = h = node["size"] * self.u
        elif kind == "dots":
            columns = sum(len(g[0]) for g in self.glyphs(node)) + len(self.glyphs(node)) - 1
            w = width if width is not None else 90 * self.u
            h = w / columns * 7
        elif kind == "bar":
            w, h = width or 0, 0
        else:
            pad_x, pad_y = self.pad(node)
            inner = None if width is None else width - 2 * pad_x
            sizes = [self.size(c, inner) for c in node["children"]]
            gaps = node["gap"] * self.u * max(0, len(sizes) - 1)
            ws, hs = [s[0] for s in sizes] or [0], [s[1] for s in sizes] or [0]
            w = (sum(ws) + gaps if kind == "row" else max(ws)) + 2 * pad_x
            h = (sum(hs) + gaps if kind == "column" else max(hs)) + 2 * pad_y
        return node["w"] * self.u if "w" in node else w, node["h"] * self.u if "h" in node else h

    def baseline(self, node: Node, height: float) -> float:
        """How far below its top the first line of a text stands. Other elements stand on their lower edge."""
        if node["type"] != "text":
            return height
        layout, line = self.layout(node, None)
        box = layout.get_line_readonly(0).get_extents()[1]
        return (line - box.height / P) / 2 - box.y / P

    def pad(self, node: Node) -> tuple[float, float]:
        pad = node["pad"]
        x, y = pad if isinstance(pad, (list, tuple)) else (pad, pad)
        return x * self.u, y * self.u

    # Drawing

    def place(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        if "bg" in node:
            self.background(node, x, y, w, h)
        kind = node["type"]
        if kind in ("row", "column", "stack"):
            pad_x, pad_y = self.pad(node)
            getattr(self, "_stack" if kind == "stack" else "_flex")(
                node, x + pad_x, y + pad_y, w - 2 * pad_x, h - 2 * pad_y)
        else:
            getattr(self, "_" + kind)(node, x, y, w, h)

    def background(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        ctx = self.ctx
        self.rounded(x, y, w, h, node["radius"] * self.u)
        if node["shadow"]:
            self.shadow(x, y, w, h)
        if isinstance(node["bg"], dict):
            # As in CSS: 180 runs from top to bottom, and the ends reach the corners.
            angle = math.radians(node["bg"]["angle"])
            dx, dy = math.sin(angle), -math.cos(angle)
            half = (abs(w * dx) + abs(h * dy)) / 2
            cx, cy = x + w / 2, y + h / 2
            fill = cairo.LinearGradient(cx - dx * half, cy - dy * half, cx + dx * half, cy + dy * half)
            for at, color in node["bg"]["stops"]:
                fill.add_color_stop_rgba(at, *rgba(color))
            ctx.set_source(fill)
        else:
            ctx.set_source_rgba(*rgba(node["bg"]))
        ctx.fill()

    def rounded(self, x: float, y: float, w: float, h: float, r: float) -> None:
        r = max(0, min(r, w / 2, h / 2))
        self.ctx.new_sub_path()
        left, right, top, bottom = x + r, x + w - r, y + r, y + h - r
        for cx, cy, a in ((right, top, -90), (right, bottom, 0), (left, bottom, 90), (left, top, 180)):
            self.ctx.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        self.ctx.close_path()

    def shadow(self, x: float, y: float, w: float, h: float) -> None:
        """Soft edges from a few faint layers, as Cairo has no blur. Keeps the current path."""
        path = self.ctx.copy_path()
        for step in range(6):
            grow = (step - 2) * .35 * self.u
            self.ctx.new_path()
            self.rounded(x - grow, y - grow + .8 * self.u, w + 2 * grow, h + 2 * grow, 2.4 * self.u + grow)
            self.ctx.set_source_rgba(0, 0, 0, .025)
            self.ctx.fill()
        self.ctx.new_path()
        self.ctx.append_path(path)

    def _bar(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        ctx, r = self.ctx, node["radius"] * self.u
        ctx.save()
        if segment := node.get("segment", 0) * self.u:
            at = x
            while at < x + w:
                ctx.rectangle(at, y, segment, h)
                at += segment * 1.3
            ctx.clip()
        self.rounded(x, y, w, h, r)
        ctx.clip()
        ctx.set_source_rgba(*rgba(node["track"]))
        ctx.paint()
        if node["value"] > 0:
            self.rounded(x, y, w * node["value"], h, r)
            ctx.set_source_rgba(*rgba(node["color"]))
            ctx.fill()
        ctx.restore()

    def _stack(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        """Children on top of each other. "at" is a position from 0 to 1 per axis, or null to fill it."""
        for child in node["children"]:
            at_x, at_y = child.get("at", [None, None])
            cw, ch = self.size(child, w)
            cw, ch = w if at_x is None else cw, h if at_y is None else ch
            self.place(child, x + (w - cw) * (at_x or 0), y + (h - ch) * (at_y or 0), cw, ch)

    def _flex(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        row, children = node["type"] == "row", node["children"]
        main, cross = (w, h) if row else (h, w)
        gap = node["gap"] * self.u
        sizes = [self.size(c, None if row else w) for c in children]
        lengths = [0 if "grow" in c else s[0 if row else 1] for c, s in zip(children, sizes)]
        free = main - sum(lengths) - gap * (len(children) - 1)
        if grow := sum(c.get("grow", 0) for c in children):
            lengths = [n + max(0, free) * c.get("grow", 0) / grow for n, c in zip(lengths, children)]
            free = 0
        justify = node["justify"]
        at = {"center": free / 2, "end": free, "evenly": free / (len(children) + 1)}.get(justify, 0)
        gap += {"between": free / max(1, len(children) - 1), "evenly": free / (len(children) + 1)}.get(justify, 0)
        aligns = [child.get("cross", node["align"]) for child in children]
        stands = [
            self.baseline(c, size[1]) if row and align == "baseline" else 0
            for c, size, align in zip(children, sizes, aligns)
        ]
        for child, size, length, align, stand in zip(children, sizes, lengths, aligns, stands):
            other = cross if align == "stretch" else size[1 if row else 0]
            off = (cross - other) * {"center": .5, "end": 1}.get(align, 0)
            if align == "baseline":
                off = max(stands) - stand
            self.place(child, *((x + at, y + off, length, other) if row else (x + off, y + at, other, length)))
            at += length + gap

    def _text(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        layout, line = self.layout(node, w, fit=True)
        self.ctx.set_source_rgba(*rgba(node["color"]))
        for i in range(layout.get_line_count()):
            part = layout.get_line_readonly(i)
            box = part.get_extents()[1]
            up, high, wide = -box.y / P, box.height / P, box.width / P
            left = x + (w - wide) * {"center": .5, "right": 1}.get(node["align"], 0)
            self.ctx.move_to(left, y + i * line + (line - high) / 2 + up)
            PangoCairo.show_layout_line(self.ctx, part)

    def glyphs(self, node: Node) -> list[list[str]]:
        return [node["glyphs"][c].split() for c in text_of(node, self.now)]

    def _dots(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        glyphs = self.glyphs(node)
        cell = w / (sum(len(g[0]) for g in glyphs) + len(glyphs) - 1)
        column = 0
        for i, glyph in enumerate(glyphs):
            on = node["accent" if i in node["accent_at"] else "color"]
            for r, bits in enumerate(glyph):
                for c, bit in enumerate(bits):
                    self.ctx.arc(x + (column + c + .5) * cell, y + (r + .5) * cell, .42 * cell, 0, math.tau)
                    self.ctx.set_source_rgba(*rgba(on if bit == "1" else node["off"]))
                    self.ctx.fill()
            column += len(glyph[0]) + 1

    def _icon(self, node: Node, x: float, y: float, w: float, h: float) -> None:
        ctx = self.ctx
        ctx.save()
        ctx.translate(x, y)
        ctx.scale(w / 24, w / 24)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        for part in node["paths"]:
            ctx.set_line_width(part.get("width", node["stroke"]))
            ctx.set_source_rgba(*rgba(node["accent"] if part["accent"] else node["color"]))
            svg_path(ctx, part["d"])
            ctx.stroke()
        ctx.restore()


def svg_path(ctx: cairo.Context, d: str) -> None:
    ctx.new_path()
    for command, n in path_steps(d):
        kind = command.lower()
        if kind == "z":
            ctx.close_path()
            continue
        x0, y0 = ctx.get_current_point()
        dx, dy = (x0, y0) if command.islower() else (0, 0)
        if kind == "m":
            ctx.move_to(n[0] + dx, n[1] + dy)
        elif kind == "l":
            ctx.line_to(n[0] + dx, n[1] + dy)
        elif kind == "h":
            ctx.line_to(n[0] + dx, y0)
        elif kind == "v":
            ctx.line_to(x0, n[0] + dy)
        else:
            arc(ctx, x0, y0, n[0], bool(n[3]), bool(n[4]), n[5] + dx, n[6] + dy)


def arc(ctx: cairo.Context, x0, y0, r, large, sweep, x1, y1) -> None:
    """A circular SVG arc, from its end points."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if not d:
        return
    r = max(r, d / 2)
    k = math.sqrt(max(0, r * r - d * d / 4)) / d * (1 if large == sweep else -1)
    cx, cy = (x0 + x1) / 2 + dy * k, (y0 + y1) / 2 - dx * k
    a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    (ctx.arc if sweep else ctx.arc_negative)(cx, cy, r, a0, a1)


def _message(text: str, color: str) -> Node:
    label = {
        "type": "text", "value": text, "size": 5, "color": color, "font": "body", "weight": 400, "line": 1.4,
        "spacing": 0, "align": "center", "wrap": True,
    }
    return {
        "type": "column", "children": [label], "gap": 0, "pad": (6, 1), "align": "stretch", "justify": "center",
        "radius": 0, "shadow": False,
    }


def draw_page(ctx: cairo.Context, items: list[dict[str, Any]], width: int, height: int, now: datetime) -> None:
    """Draw widgets next to each other. One that cannot be drawn does not stop the others."""
    ctx.set_source_rgba(*rgba("bg"))
    ctx.paint()
    share = width / len(items)
    for i, item in enumerate(items):
        # A surface of its own, so that an unfinished drawing cannot disturb the rest.
        surface = ctx.get_target().create_similar(cairo.CONTENT_COLOR_ALPHA, math.ceil(share), height)
        view = item["view"] if "view" in item else _message(item["message"], "muted")
        try:
            Painter(cairo.Context(surface), share, height, now).draw(view)
        except Exception:
            log.exception("a widget could not be drawn")
        ctx.set_source_surface(surface, i * share, 0)
        ctx.paint_with_alpha(STALE_OPACITY if item.get("stale") else 1)


def draw_notice(ctx: cairo.Context, text: str, width: int, height: int, color: str = "#7a2e2e") -> None:
    """A band along the bottom of the screen."""
    painter = Painter(ctx, width, height, datetime.now())
    band = _message(text, "fg") | {"bg": color}
    tall = painter.size(band, width)[1]
    painter.place(band, 0, height - tall, width, tall)
