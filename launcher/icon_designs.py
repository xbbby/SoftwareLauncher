"""图标方案草稿：几个更简洁的版本，用来给用户挑。

每个方案都是一个函数，输入边长、输出 RGBA bytes；4×4 超采样抗锯齿。
"""

from __future__ import annotations

import math

SAMPLES = 4


def _mask_rounded(size, radius, inset=0.0):
    r = max(0.0, radius - inset)
    x0 = y0 = inset
    x1 = y1 = size - inset
    cx0, cy0 = x0 + r, y0 + r
    cx1, cy1 = x1 - r, y1 - r

    def test(x, y):
        if x < x0 or x > x1 or y < y0 or y > y1:
            return False
        if x < cx0 and y < cy0:
            return (x - cx0) ** 2 + (y - cy0) ** 2 <= r * r
        if x > cx1 and y < cy0:
            return (x - cx1) ** 2 + (y - cy0) ** 2 <= r * r
        if x < cx0 and y > cy1:
            return (x - cx0) ** 2 + (y - cy1) ** 2 <= r * r
        if x > cx1 and y > cy1:
            return (x - cx1) ** 2 + (y - cy1) ** 2 <= r * r
        return True

    return test


def _mask_circle(size, radius):
    c = size / 2.0
    def test(x, y):
        return (x - c) ** 2 + (y - c) ** 2 <= radius * radius
    return test


def _mask_triangle(size, points):
    ax, ay = points[0]
    bx, by = points[1]
    cx, cy = points[2]

    def edge(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    def test(x, y):
        d1 = edge(ax, ay, bx, by, x, y)
        d2 = edge(bx, by, cx, cy, x, y)
        d3 = edge(cx, cy, ax, ay, x, y)
        has_neg = d1 < 0 or d2 < 0 or d3 < 0
        has_pos = d1 > 0 or d2 > 0 or d3 > 0
        return not (has_neg and has_pos)

    return test


def _dist_to_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    if length <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _mask_triangle_round(size, points, round_r):
    """圆角三角形：点到三条边的距离 ≤ 圆角半径。"""
    p1, p2, p3 = points

    def test(x, y):
        d = min(
            _dist_to_segment(x, y, p1[0], p1[1], p2[0], p2[1]),
            _dist_to_segment(x, y, p2[0], p2[1], p3[0], p3[1]),
            _dist_to_segment(x, y, p3[0], p3[1], p1[0], p1[1]),
        )
        # 点在三角形内部也算
        def edge(ax, ay, bx, by, rx, ry):
            return (bx - ax) * (ry - ay) - (by - ay) * (rx - ax)
        d1 = edge(p1[0], p1[1], p2[0], p2[1], x, y)
        d2 = edge(p2[0], p2[1], p3[0], p3[1], x, y)
        d3 = edge(p3[0], p3[1], p1[0], p1[1], x, y)
        inside = not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))
        return inside or d <= round_r

    return test


def _ring(outer, inner):
    def test(x, y):
        return outer(x, y) and not inner(x, y)
    return test


def _render(size, layers, samples=SAMPLES):
    """layers = [(test, (r, g, b), alpha), ...]，按顺序叠。"""
    out = bytearray(size * size * 4)
    step = 1.0 / samples
    for py in range(size):
        for px in range(size):
            acc_r = acc_g = acc_b = acc_a = 0.0
            for sy in range(samples):
                for sx in range(samples):
                    x = px + (sx + 0.5) * step
                    y = py + (sy + 0.5) * step
                    r = g = b = a = 0.0
                    for test, color, alpha in layers:
                        if test(x, y):
                            r, g, b = color
                            a = max(a, alpha) if a > 0 else alpha
                            # 覆盖式叠加：后面的层盖住前面的
                            break
                    acc_r += r * a
                    acc_g += g * a
                    acc_b += b * a
                    acc_a += a
            total = samples * samples
            alpha = acc_a / total
            index = (py * size + px) * 4
            if alpha > 0:
                # 用「按 alpha 加权」还原颜色，避免边缘发黑
                out[index] = int(round(acc_r / acc_a))
                out[index + 1] = int(round(acc_g / acc_a))
                out[index + 2] = int(round(acc_b / acc_a))
                out[index + 3] = int(round(alpha * 255))
            else:
                out[index:index + 4] = b"\x00\x00\x00\x00"
    return bytes(out)


BLUE = (66, 108, 245)
BLUE_DARK = (38, 76, 214)
WHITE = (255, 255, 255)


def variant_block(size, samples=SAMPLES):
    """A 纯色圆角方块 + 白色圆角三角。"""
    body = _mask_rounded(size, size * 0.26)
    tri = _mask_triangle_round(size, (
        (size * 0.40, size * 0.285), (size * 0.40, size * 0.715),
        (size * 0.725, size * 0.50)), size * 0.05)
    return _render(size, [(tri, WHITE, 1.0), (body, BLUE, 1.0)], samples)


def variant_circle(size, samples=SAMPLES):
    """B 圆形底 + 白色圆角三角。"""
    body = _mask_circle(size, size * 0.47)
    tri = _mask_triangle_round(size, (
        (size * 0.40, size * 0.29), (size * 0.40, size * 0.71),
        (size * 0.72, size * 0.50)), size * 0.05)
    return _render(size, [(tri, WHITE, 1.0), (body, BLUE, 1.0)], samples)


def variant_outline(size, samples=SAMPLES):
    """C 线框：蓝色描边圆角方框 + 三角描边。"""
    outer = _mask_rounded(size, size * 0.26)
    inner = _mask_rounded(size, size * 0.26, inset=size * 0.085)
    frame = _ring(outer, inner)
    tri_outer = _mask_triangle_round(size, (
        (size * 0.41, size * 0.30), (size * 0.41, size * 0.70),
        (size * 0.71, size * 0.50)), size * 0.03)
    tri_inner = _mask_triangle_round(size, (
        (size * 0.465, size * 0.375), (size * 0.465, size * 0.625),
        (size * 0.645, size * 0.50)), size * 0.02)
    return _render(size, [(frame, BLUE, 1.0), (_ring(tri_outer, tri_inner), BLUE, 1.0)],
                   samples)


def variant_gradient(size, samples=SAMPLES):
    """D 渐变方块（上浅下深）+ 白色圆角三角，没有描边。"""
    body = _mask_rounded(size, size * 0.26)
    tri = _mask_triangle_round(size, (
        (size * 0.41, size * 0.29), (size * 0.41, size * 0.71),
        (size * 0.73, size * 0.50)), size * 0.05)
    out = bytearray(size * size * 4)
    step = 1.0 / samples
    for py in range(size):
        t = py / max(1, size - 1)
        color = tuple(int(round(BLUE[i] * (1 - t) + BLUE_DARK[i] * t)) for i in range(3))
        for px in range(size):
            solid = covered = 0.0
            for sy in range(samples):
                for sx in range(samples):
                    x = px + (sx + 0.5) * step
                    y = py + (sy + 0.5) * step
                    if tri(x, y):
                        solid += 1.0
                    elif body(x, y):
                        covered += 1.0
            total = samples * samples
            white_ratio = solid / total
            body_ratio = covered / total
            alpha = white_ratio + body_ratio
            index = (py * size + px) * 4
            if alpha <= 0:
                out[index:index + 4] = b"\x00\x00\x00\x00"
                continue
            r = (WHITE[0] * white_ratio + color[0] * body_ratio) / alpha
            g = (WHITE[1] * white_ratio + color[1] * body_ratio) / alpha
            b = (WHITE[2] * white_ratio + color[2] * body_ratio) / alpha
            out[index] = int(round(r))
            out[index + 1] = int(round(g))
            out[index + 2] = int(round(b))
            out[index + 3] = int(round(alpha * 255))
    return bytes(out)


VARIANTS = [
    ("A  纯色方块", variant_block),
    ("B  圆形", variant_circle),
    ("C  线框", variant_outline),
    ("D  渐变", variant_gradient),
]
