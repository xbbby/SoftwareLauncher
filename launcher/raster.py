"""极简抗锯齿光栅化：把形状按 4×4 超采样画成位图，用于复选框 / 单选框这类小图标。

tkinter 的 Canvas 没有抗锯齿，直接画圆和圆角方块边缘会有锯齿，
这里自己按像素覆盖率混合背景色，得到平滑边缘。
"""

from __future__ import annotations

import base64
import math
import tkinter as tk

from . import icons as iconmod

SAMPLES = 4


def _hex_rgb(color: str) -> tuple[int, int, int]:
    color = str(color).lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


# --------------------------------------------------------------------------- #
# 形状：返回 test(x, y) -> bool
# --------------------------------------------------------------------------- #
def rounded_rect(width: float, height: float, radius: float, inset: float = 0.0):
    x1, y1 = inset, inset
    x2, y2 = width - inset, height - inset
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    hx, hy = (x2 - x1) / 2.0 - r, (y2 - y1) / 2.0 - r

    def test(x: float, y: float) -> bool:
        dx = abs(x - cx) - hx
        dy = abs(y - cy) - hy
        if dx <= 0 and dy <= 0:
            return True
        ax = dx if dx > 0 else 0.0
        ay = dy if dy > 0 else 0.0
        return math.hypot(ax, ay) <= r

    return test


def circle(width: float, height: float, radius: float | None = None):
    cx, cy = width / 2.0, height / 2.0
    r = radius if radius is not None else min(width, height) / 2.0

    def test(x: float, y: float) -> bool:
        return math.hypot(x - cx, y - cy) <= r

    return test


def polyline(points, thickness: float):
    segs = list(zip(points, points[1:]))
    half = thickness / 2.0

    def test(x: float, y: float) -> bool:
        for (ax, ay), (bx, by) in segs:
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            if length2 == 0:
                t = 0.0
            else:
                t = ((x - ax) * dx + (y - ay) * dy) / length2
                t = 0.0 if t < 0 else (1.0 if t > 1 else t)
            if math.hypot(x - (ax + t * dx), y - (ay + t * dy)) <= half:
                return True
        return False

    return test


# --------------------------------------------------------------------------- #
# 光栅化
# --------------------------------------------------------------------------- #
def render(width: int, height: int, bg: str, layers,
           samples: int = SAMPLES) -> bytes:
    """layers = [(test, color), ...]，从下往上叠加，返回 RGBA bytes。"""
    bg_rgb = _hex_rgb(bg)
    prepared = [(test, _hex_rgb(color)) for test, color in layers]
    step = 1.0 / samples
    start = step / 2.0
    count = samples * samples
    out = bytearray(width * height * 4)

    for py in range(height):
        for px in range(width):
            total_r = total_g = total_b = 0
            for sy in range(samples):
                y = py + start + sy * step
                for sx in range(samples):
                    x = px + start + sx * step
                    color = bg_rgb
                    for test, rgb in prepared:
                        if test(x, y):
                            color = rgb
                    total_r += color[0]
                    total_g += color[1]
                    total_b += color[2]
            index = (py * width + px) * 4
            out[index] = total_r // count
            out[index + 1] = total_g // count
            out[index + 2] = total_b // count
            out[index + 3] = 255
    return bytes(out)


def photo(master, width: int, height: int, bg: str, layers,
          samples: int = SAMPLES) -> tk.PhotoImage:
    data = render(width, height, bg, layers, samples)
    png = iconmod._png_bytes(width, height, data)
    return tk.PhotoImage(master=master, data=base64.b64encode(png))
