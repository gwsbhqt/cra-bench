"""Zero-dependency pure-stdlib PNG renderers for ApexArena vision scenarios.

Renders telemetry line charts, thermal heatmaps, and toolbar icons strictly on the
server so raw data arrays, hotspot coordinates, and icon action names are never
embedded in frontend JavaScript or DOM attributes.
"""

from __future__ import annotations

import math
import struct
import zlib
from typing import Any

# Compact 5x7 ASCII bitmap font (each row is a 5-bit mask, MSB on left).
_FONT_5X7: dict[str, tuple[int, ...]] = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "!": (4, 4, 4, 4, 4, 0, 4),
    "%": (25, 25, 2, 4, 8, 19, 19),
    "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8),
    "+": (0, 4, 4, 31, 4, 4, 0),
    "-": (0, 0, 0, 31, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 12, 12),
    "/": (1, 1, 2, 4, 8, 16, 16),
    ":": (0, 12, 12, 0, 12, 12, 0),
    "<": (2, 4, 8, 16, 8, 4, 2),
    "=": (0, 0, 31, 0, 31, 0, 0),
    ">": (8, 4, 2, 1, 2, 4, 8),
    "~": (0, 8, 21, 2, 0, 0, 0),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15),
    "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),
    "Z": (31, 1, 2, 4, 8, 16, 31),
}


def _hex_rgb(color: str) -> tuple[int, int, int]:
    c = color.strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


class _RgbaCanvas:
    """Minimal software RGBA canvas serialized to PNG with stdlib zlib."""

    def __init__(self, width: int, height: int, bg: tuple[int, int, int, int] = (255, 255, 255, 255)) -> None:
        self.w = int(width)
        self.h = int(height)
        self.buf = bytearray(bytes(bg) * (self.w * self.h))

    def blend_px(self, x: int, y: int, rgb: tuple[int, int, int], alpha: float) -> None:
        if x < 0 or y < 0 or x >= self.w or y >= self.h or alpha <= 0.0:
            return
        idx = (y * self.w + x) * 4
        if alpha >= 0.999:
            self.buf[idx] = rgb[0]
            self.buf[idx + 1] = rgb[1]
            self.buf[idx + 2] = rgb[2]
            self.buf[idx + 3] = 255
            return
        dst_a = self.buf[idx + 3] / 255.0
        out_a = alpha + dst_a * (1.0 - alpha)
        if out_a <= 0.0:
            return
        inv = 1.0 - alpha
        self.buf[idx] = int(min(255, max(0, round((rgb[0] * alpha + self.buf[idx] * dst_a * inv) / out_a))))
        self.buf[idx + 1] = int(min(255, max(0, round((rgb[1] * alpha + self.buf[idx + 1] * dst_a * inv) / out_a))))
        self.buf[idx + 2] = int(min(255, max(0, round((rgb[2] * alpha + self.buf[idx + 2] * dst_a * inv) / out_a))))
        self.buf[idx + 3] = int(min(255, max(0, round(out_a * 255.0))))

    def fill_rect(self, x: float, y: float, w: float, h: float, rgb: tuple[int, int, int], alpha: float = 1.0) -> None:
        x0 = max(0, int(math.floor(x)))
        y0 = max(0, int(math.floor(y)))
        x1 = min(self.w, int(math.ceil(x + w)))
        y1 = min(self.h, int(math.ceil(y + h)))
        for py in range(y0, y1):
            for px in range(x0, x1):
                self.blend_px(px, py, rgb, alpha)

    def stroke_rect(self, x: float, y: float, w: float, h: float, rgb: tuple[int, int, int], width: float = 1.0, alpha: float = 1.0) -> None:
        self.draw_line(x, y, x + w, y, rgb, width, alpha)
        self.draw_line(x + w, y, x + w, y + h, rgb, width, alpha)
        self.draw_line(x + w, y + h, x, y + h, rgb, width, alpha)
        self.draw_line(x, y + h, x, y, rgb, width, alpha)

    def fill_circle(self, cx: float, cy: float, r: float, rgb: tuple[int, int, int], alpha: float = 1.0) -> None:
        x0 = max(0, int(math.floor(cx - r - 1.5)))
        x1 = min(self.w - 1, int(math.ceil(cx + r + 1.5)))
        y0 = max(0, int(math.floor(cy - r - 1.5)))
        y1 = min(self.h - 1, int(math.ceil(cy + r + 1.5)))
        for py in range(y0, y1 + 1):
            dy = py + 0.5 - cy
            for px in range(x0, x1 + 1):
                dx = px + 0.5 - cx
                dist = math.hypot(dx, dy)
                if dist <= r - 0.5:
                    cov = 1.0
                elif dist <= r + 0.5:
                    cov = r + 0.5 - dist
                else:
                    continue
                self.blend_px(px, py, rgb, alpha * cov)

    def stroke_arc(
        self,
        cx: float,
        cy: float,
        r: float,
        a_start: float,
        a_end: float,
        rgb: tuple[int, int, int],
        width: float = 2.0,
        alpha: float = 1.0,
        steps: int = 40,
    ) -> None:
        prev_x = cx + math.cos(a_start) * r
        prev_y = cy + math.sin(a_start) * r
        for i in range(1, steps + 1):
            ang = a_start + (a_end - a_start) * (i / steps)
            nx = cx + math.cos(ang) * r
            ny = cy + math.sin(ang) * r
            self.draw_line(prev_x, prev_y, nx, ny, rgb, width, alpha)
            prev_x, prev_y = nx, ny

    def draw_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        rgb: tuple[int, int, int],
        width: float = 1.5,
        alpha: float = 1.0,
    ) -> None:
        half = max(0.5, width / 2.0)
        x0 = max(0, int(math.floor(min(x1, x2) - half - 1.5)))
        xe = min(self.w - 1, int(math.ceil(max(x1, x2) + half + 1.5)))
        y0 = max(0, int(math.floor(min(y1, y2) - half - 1.5)))
        ye = min(self.h - 1, int(math.ceil(max(y1, y2) + half + 1.5)))
        vx = x2 - x1
        vy = y2 - y1
        seg_len2 = vx * vx + vy * vy
        for py in range(y0, ye + 1):
            cy = py + 0.5
            for px in range(x0, xe + 1):
                cx = px + 0.5
                if seg_len2 <= 1e-6:
                    d = math.hypot(cx - x1, cy - y1)
                else:
                    t = ((cx - x1) * vx + (cy - y1) * vy) / seg_len2
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    d = math.hypot(cx - (x1 + t * vx), cy - (y1 + t * vy))
                if d <= half - 0.5:
                    cov = 1.0
                elif d <= half + 0.5:
                    cov = half + 0.5 - d
                else:
                    continue
                self.blend_px(px, py, rgb, alpha * cov)

    def draw_dashed_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        rgb: tuple[int, int, int],
        width: float = 1.5,
        dash: list[float] | tuple[float, ...] = (),
        alpha: float = 1.0,
    ) -> None:
        if not dash:
            self.draw_line(x1, y1, x2, y2, rgb, width, alpha)
            return
        total = math.hypot(x2 - x1, y2 - y1)
        if total <= 1e-6:
            return
        ux = (x2 - x1) / total
        uy = (y2 - y1) / total
        pos = 0.0
        di = 0
        draw_on = True
        while pos < total:
            seg = float(dash[di % len(dash)])
            if seg <= 0.0:
                di += 1
                continue
            nxt = min(total, pos + seg)
            if draw_on:
                self.draw_line(x1 + ux * pos, y1 + uy * pos, x1 + ux * nxt, y1 + uy * nxt, rgb, width, alpha)
            pos = nxt
            draw_on = not draw_on
            di += 1

    def fill_polygon(self, pts: list[tuple[float, float]], rgb: tuple[int, int, int], alpha: float = 1.0) -> None:
        if len(pts) < 3:
            return
        min_y = max(0, int(math.floor(min(p[1] for p in pts))))
        max_y = min(self.h - 1, int(math.ceil(max(p[1] for p in pts))))
        n = len(pts)
        for py in range(min_y, max_y + 1):
            cy = py + 0.5
            xs: list[float] = []
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                if (y1 <= cy < y2) or (y2 <= cy < y1):
                    t = (cy - y1) / (y2 - y1)
                    xs.append(x1 + t * (x2 - x1))
            xs.sort()
            for j in range(0, len(xs) - 1, 2):
                x_start = max(0, int(math.floor(xs[j])))
                x_end = min(self.w - 1, int(math.ceil(xs[j + 1])))
                for px in range(x_start, x_end + 1):
                    self.blend_px(px, py, rgb, alpha)

    def radial_gradient(
        self,
        cx: float,
        cy: float,
        radius: float,
        stops: list[tuple[float, tuple[int, int, int], float]],
    ) -> None:
        x0 = max(0, int(math.floor(cx - radius)))
        x1 = min(self.w - 1, int(math.ceil(cx + radius)))
        y0 = max(0, int(math.floor(cy - radius)))
        y1 = min(self.h - 1, int(math.ceil(cy + radius)))
        for py in range(y0, y1 + 1):
            dy = py + 0.5 - cy
            for px in range(x0, x1 + 1):
                dx = px + 0.5 - cx
                frac = math.hypot(dx, dy) / radius
                if frac >= 1.0:
                    continue
                rgb = stops[-1][1]
                alpha = stops[-1][2]
                for i in range(len(stops) - 1):
                    p0, c0, a0 = stops[i]
                    p1, c1, a1 = stops[i + 1]
                    if p0 <= frac <= p1:
                        t = 0.0 if p1 <= p0 else (frac - p0) / (p1 - p0)
                        rgb = (
                            int(round(c0[0] + (c1[0] - c0[0]) * t)),
                            int(round(c0[1] + (c1[1] - c0[1]) * t)),
                            int(round(c0[2] + (c1[2] - c0[2]) * t)),
                        )
                        alpha = a0 + (a1 - a0) * t
                        break
                self.blend_px(px, py, rgb, alpha)

    def text_width(self, text: str, scale: int = 2) -> int:
        if not text:
            return 0
        return len(text) * (6 * scale) - scale

    def draw_text(
        self,
        text: str,
        x: float,
        y: float,
        rgb: tuple[int, int, int],
        scale: int = 2,
        align: str = "left",
        bold: bool = False,
        vertical: bool = False,
    ) -> None:
        up = text.upper()
        tw = self.text_width(up, scale)
        if not vertical:
            sx = int(round(x))
            if align == "center":
                sx -= tw // 2
            elif align == "right":
                sx -= tw
            sy = int(round(y))
            for ci, ch in enumerate(up):
                glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
                gx = sx + ci * 6 * scale
                for ry, row in enumerate(glyph):
                    for rx in range(5):
                        if row & (1 << (4 - rx)):
                            self.fill_rect(gx + rx * scale, sy + ry * scale, scale + (1 if bold else 0), scale, rgb)
        else:
            sx = int(round(x))
            sy = int(round(y))
            if align == "center":
                sy += tw // 2
            for ci, ch in enumerate(up):
                glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
                gy_base = sy - ci * 6 * scale
                for ry, row in enumerate(glyph):
                    for rx in range(5):
                        if row & (1 << (4 - rx)):
                            self.fill_rect(sx + ry * scale, gy_base - rx * scale, scale, scale + (1 if bold else 0), rgb)

    def to_png_bytes(self) -> bytes:
        raw = bytearray()
        stride = self.w * 4
        for y in range(self.h):
            raw.append(0)
            start = y * stride
            raw.extend(self.buf[start : start + stride])
        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 6, 0, 0, 0)
        idat = zlib.compress(bytes(raw), level=6)
        return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def render_chart_png(
    *,
    w: int,
    h: int,
    pad_l: int,
    pad_r: int,
    pad_t: int,
    pad_b: int,
    hours: list[str],
    meta: list[dict[str, Any]],
    values: list[list[float | int]],
) -> bytes:
    """Render the 6-series telemetry line chart server-side as a PNG."""
    c = _RgbaCanvas(w, h, (255, 255, 255, 255))
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    c.draw_text("CLUSTER TELEMETRY (00:00 - 15:00)", pad_l, 12, _hex_rgb("#0f172a"), scale=2, align="left", bold=True)

    for li, m in enumerate(meta):
        col = li % 3
        row = li // 3
        lx = pad_l + col * 240
        ly = 38 + row * 19
        color = _hex_rgb(m["color"])
        c.draw_dashed_line(lx, ly + 6, lx + 26, ly + 6, color, width=3.0, dash=m.get("dash") or ())
        c.draw_text(str(m["name"]), lx + 34, ly + 1, _hex_rgb("#1e293b"), scale=1, align="left", bold=True)

    for v in range(0, 101, 10):
        gy = pad_t + (1.0 - v / 100.0) * plot_h
        gcolor = _hex_rgb("#cbd5e1") if v % 20 == 0 else _hex_rgb("#e2e8f0")
        c.draw_line(pad_l, gy, w - pad_r, gy, gcolor, width=1.5 if v == 0 else 1.0)
        c.draw_text(str(v), pad_l - 10, gy - 4, _hex_rgb("#475569"), scale=1, align="right")

    th_y = pad_t + (1.0 - 85.0 / 100.0) * plot_h
    c.draw_dashed_line(pad_l, th_y, w - pad_r, th_y, _hex_rgb("#64748b"), width=1.3, dash=(5, 4), alpha=0.55)

    max_idx = max(1, len(hours) - 1)
    for hi, hr in enumerate(hours):
        gx = pad_l + (hi / max_idx) * plot_w
        c.draw_line(gx, pad_t, gx, h - pad_b, _hex_rgb("#f1f5f9"), width=1.0)
        c.draw_text(str(hr), gx, h - pad_b + 12, _hex_rgb("#475569"), scale=1, align="center")

    c.stroke_rect(pad_l, pad_t, plot_w, plot_h, _hex_rgb("#94a3b8"), width=1.2)
    c.draw_text("HOUR (UTC)", pad_l + plot_w / 2.0, h - 18, _hex_rgb("#334155"), scale=1, align="center", bold=True)
    c.draw_text("UTILIZATION SCORE", 14, pad_t + plot_h / 2.0, _hex_rgb("#334155"), scale=1, align="center", bold=True, vertical=True)

    for si, sm in enumerate(meta):
        vals = values[si]
        color = _hex_rgb(sm["color"])
        dash = sm.get("dash") or ()
        pts = [
            (pad_l + (i / max_idx) * plot_w, pad_t + (1.0 - float(val) / 100.0) * plot_h)
            for i, val in enumerate(vals)
        ]
        for i in range(len(pts) - 1):
            c.draw_dashed_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color, width=2.4, dash=dash)
        for mx, my in pts:
            c.fill_circle(mx, my, 6.2, (255, 255, 255), alpha=1.0)
            c.fill_circle(mx, my, 4.6, color, alpha=1.0)

    return c.to_png_bytes()


def render_heatmap_png(
    *,
    w: int,
    h: int,
    pad_l: int,
    pad_t: int,
    cell_w: int,
    cell_h: int,
    cols: list[str],
    rows: list[str],
    ambient: list[list[float | int]],
    warm_xy: list[tuple[float, float] | list[float]],
    hot_xy: list[tuple[float, float] | list[float]],
) -> bytes:
    """Render the 6x6 datacenter thermal heatmap server-side as a PNG."""
    c = _RgbaCanvas(w, h, (15, 23, 42, 255))

    for r in range(6):
        for col in range(6):
            tx = pad_l + col * cell_w
            ty = pad_t + r * cell_h
            temp = int(ambient[r][col])
            blue = min(200, 110 + (temp - 24) * 5)
            green = min(115, 42 + (temp - 24) * 3)
            c.fill_rect(tx, ty, cell_w, cell_h, (18, green, blue))

    for pt in warm_xy:
        c.radial_gradient(
            float(pt[0]),
            float(pt[1]),
            40.0,
            [
                (0.0, (254, 240, 138), 0.96),
                (0.32, (245, 158, 11), 0.88),
                (0.68, (217, 119, 6), 0.40),
                (1.0, (180, 83, 9), 0.0),
            ],
        )

    for pt in hot_xy:
        c.radial_gradient(
            float(pt[0]),
            float(pt[1]),
            44.0,
            [
                (0.0, (255, 255, 255), 1.0),
                (0.22, (254, 202, 202), 0.98),
                (0.46, (239, 68, 68), 0.95),
                (0.74, (185, 28, 28), 0.55),
                (1.0, (185, 28, 28), 0.0),
            ],
        )

    grid_rgb = _hex_rgb("#e2e8f0")
    for ci in range(7):
        gx = pad_l + ci * cell_w
        c.draw_line(gx, pad_t, gx, pad_t + 6 * cell_h, grid_rgb, width=1.5, alpha=0.55)
    for ri in range(7):
        gy = pad_t + ri * cell_h
        c.draw_line(pad_l, gy, pad_l + 6 * cell_w, gy, grid_rgb, width=1.5, alpha=0.55)

    for ch_i, ch in enumerate(cols):
        c.draw_text(str(ch), pad_l + ch_i * cell_w + cell_w / 2.0, 14, _hex_rgb("#f8fafc"), scale=2, align="center", bold=True)
    for rh_i, rh in enumerate(rows):
        c.draw_text(str(rh), 28, pad_t + rh_i * cell_h + cell_h / 2.0 - 7, _hex_rgb("#f8fafc"), scale=2, align="center", bold=True)

    c.draw_text("COOL (~30C)", pad_l, h - 14, _hex_rgb("#cbd5e1"), scale=1, align="left")
    c.draw_text("WARM DECOY (~60C)", pad_l + 130, h - 14, _hex_rgb("#cbd5e1"), scale=1, align="left")
    c.draw_text("CRITICAL CRIMSON/WHITE (>=90C)", pad_l + 300, h - 14, _hex_rgb("#cbd5e1"), scale=1, align="left")

    return c.to_png_bytes()


def render_icon_png(kind: str, size: int = 72) -> bytes:
    """Render a crisp 2x toolbar icon PNG for an action name (never leaked to JS)."""
    s = size / 36.0
    c = _RgbaCanvas(size, size, (255, 255, 255, 0))
    cx = 18.0 * s
    cy = 18.0 * s
    slate = _hex_rgb("#1e293b")
    slate_mid = _hex_rgb("#334155")
    muted = _hex_rgb("#64748b")

    if kind == "square":
        c.stroke_rect(8 * s, 8 * s, 20 * s, 20 * s, slate, width=3 * s)
    elif kind == "circle":
        c.stroke_arc(cx, cy, 10.5 * s, 0.0, math.pi * 2.0, slate, width=3 * s, steps=48)
    elif kind == "diamond":
        pts = [(cx, 6.5 * s), (29.5 * s, cy), (cx, 29.5 * s), (6.5 * s, cy)]
        for i in range(4):
            c.draw_line(pts[i][0], pts[i][1], pts[(i + 1) % 4][0], pts[(i + 1) % 4][1], slate, width=3 * s)
    elif kind in ("color_red", "color_blue", "color_emerald", "color_amber"):
        fill_map = {
            "color_red": "#dc2626",
            "color_blue": "#2563eb",
            "color_emerald": "#10b981",
            "color_amber": "#d97706",
        }
        rim_map = {
            "color_red": "#991b1b",
            "color_blue": "#1e40af",
            "color_emerald": "#047857",
            "color_amber": "#92400e",
        }
        c.fill_circle(cx, cy, 11.8 * s, _hex_rgb(rim_map[kind]))
        c.fill_circle(cx, cy, 10.0 * s, _hex_rgb(fill_map[kind]))
    elif kind == "rotate_90":
        c.stroke_arc(cx, cy, 9.5 * s, -math.pi * 0.75, math.pi * 0.85, slate, width=2.8 * s, steps=42)
        c.fill_polygon([(27 * s, 13 * s), (20 * s, 7 * s), (20 * s, 17 * s)], slate)
    elif kind == "align_left":
        c.draw_line(6 * s, 5 * s, 6 * s, 31 * s, muted, width=1.8 * s)
        c.fill_rect(8 * s, 9 * s, 22 * s, 4 * s, slate)
        c.fill_rect(8 * s, 16 * s, 14 * s, 4 * s, slate)
        c.fill_rect(8 * s, 23 * s, 19 * s, 4 * s, slate)
    elif kind == "align_center":
        c.draw_dashed_line(cx, 5 * s, cx, 31 * s, muted, width=1.6 * s, dash=(2 * s, 2 * s))
        c.fill_rect(6 * s, 9 * s, 24 * s, 4 * s, slate)
        c.fill_rect(10 * s, 16 * s, 16 * s, 4 * s, slate)
        c.fill_rect(7 * s, 23 * s, 22 * s, 4 * s, slate)
    elif kind == "padlock":
        c.stroke_arc(cx, 13 * s, 6.5 * s, math.pi, math.pi * 2.0, slate, width=2.8 * s, steps=28)
        c.draw_line(24.5 * s, 13 * s, 24.5 * s, 17 * s, slate, width=2.8 * s)
        c.draw_line(11.5 * s, 13 * s, 11.5 * s, 17 * s, slate, width=2.8 * s)
        c.fill_rect(8 * s, 16.5 * s, 20 * s, 13.5 * s, slate_mid)
        c.fill_circle(cx, 22.5 * s, 2.3 * s, _hex_rgb("#f8fafc"))
        c.fill_rect(cx - 1.1 * s, 23.5 * s, 2.2 * s, 3.8 * s, _hex_rgb("#f8fafc"))
    elif kind == "unlock":
        c.stroke_arc(23.5 * s, 11 * s, 5.8 * s, math.pi, math.pi * 2.0, muted, width=2.8 * s, steps=28)
        c.draw_line(17.7 * s, 11 * s, 17.7 * s, 16.5 * s, muted, width=2.8 * s)
        c.fill_rect(7 * s, 16.5 * s, 20 * s, 13.5 * s, muted)
        c.fill_circle(17 * s, 22.5 * s, 2.2 * s, _hex_rgb("#f8fafc"))
        c.fill_rect(15.9 * s, 23.5 * s, 2.2 * s, 3.8 * s, _hex_rgb("#f8fafc"))
    elif kind == "checkmark":
        check_rgb = _hex_rgb("#15803d")
        c.draw_line(7 * s, 19 * s, 15 * s, 27 * s, check_rgb, width=3.8 * s)
        c.draw_line(15 * s, 27 * s, 29 * s, 9 * s, check_rgb, width=3.8 * s)
    elif kind == "bell":
        c.fill_circle(cx, 14 * s, 7.5 * s, slate_mid)
        c.fill_polygon([(10.5 * s, 14 * s), (25.5 * s, 14 * s), (27.5 * s, 24.5 * s), (8.5 * s, 24.5 * s)], slate_mid)
        c.fill_rect(14 * s, 5.5 * s, 8 * s, 3 * s, slate_mid)
        c.fill_circle(cx, 27 * s, 2.8 * s, slate_mid)
    elif kind == "trash":
        c.draw_line(8 * s, 10.5 * s, 28 * s, 10.5 * s, slate_mid, width=2.4 * s)
        c.fill_rect(14 * s, 6.5 * s, 8 * s, 3 * s, slate_mid)
        c.stroke_rect(10.5 * s, 11 * s, 15 * s, 17 * s, slate_mid, width=2.4 * s)
        c.draw_line(15 * s, 15 * s, 15 * s, 24 * s, slate_mid, width=2.2 * s)
        c.draw_line(21 * s, 15 * s, 21 * s, 24 * s, slate_mid, width=2.2 * s)
    elif kind == "star":
        pts = []
        for i in range(10):
            ang = -math.pi / 2.0 + i * (math.pi / 5.0)
            rad = (12.0 if i % 2 == 0 else 5.2) * s
            pts.append((cx + math.cos(ang) * rad, cy + 0.5 * s + math.sin(ang) * rad))
        c.fill_polygon(pts, _hex_rgb("#d97706"))
        for i in range(10):
            c.draw_line(pts[i][0], pts[i][1], pts[(i + 1) % 10][0], pts[(i + 1) % 10][1], _hex_rgb("#92400e"), width=1.6 * s)
    elif kind == "download":
        c.draw_line(cx, 6.5 * s, cx, 21 * s, slate, width=2.8 * s)
        c.draw_line(12 * s, 15.5 * s, cx, 21.5 * s, slate, width=2.8 * s)
        c.draw_line(cx, 21.5 * s, 24 * s, 15.5 * s, slate, width=2.8 * s)
        c.draw_line(7.5 * s, 23 * s, 7.5 * s, 28 * s, slate, width=2.8 * s)
        c.draw_line(7.5 * s, 28 * s, 28.5 * s, 28 * s, slate, width=2.8 * s)
        c.draw_line(28.5 * s, 28 * s, 28.5 * s, 23 * s, slate, width=2.8 * s)
    elif kind == "filter":
        c.fill_polygon(
            [(6.5 * s, 8.5 * s), (29.5 * s, 8.5 * s), (20.5 * s, 19 * s), (20.5 * s, 28 * s), (15.5 * s, 26 * s), (15.5 * s, 19 * s)],
            slate_mid,
        )

    return c.to_png_bytes()
