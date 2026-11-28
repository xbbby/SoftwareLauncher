"""启动器自己的窗口图标：线框风格。

透明底 + 蓝色圆角方框描边 + 蓝色圆角三角描边，4×4 超采样抗锯齿，
纯标准库完成（不依赖 Pillow）：既能渲染成 .ico（任务栏 / 标题栏），
也能渲染成 RGBA / PNG 给界面里的品牌位用。
"""

from __future__ import annotations

import ctypes
import os
import struct
import threading

from . import icons as iconmod

ACCENT = (66, 108, 245)          # 线框颜色
SIZES = (16, 24, 32, 48, 64, 128, 256)
# 冷启动先用这几个尺寸快速出一张 ico（~130ms），大尺寸留给后台线程补
QUICK_SIZES = (16, 24, 32, 48)

# 三角顶点（相对边长），略偏右一点视觉上更居中
TRI = ((0.375, 0.275), (0.375, 0.725), (0.735, 0.50))
# 极小尺寸下把三角放大并填实，否则线框会糊成一团
TRI_SMALL = ((0.33, 0.24), (0.33, 0.76), (0.79, 0.50))


def _rounded_rect(x: float, y: float, size: float, inset: float) -> bool:
    """inset 距离处的圆角方框（inset=0 是外轮廓）。"""
    radius = max(0.0, size * 0.26 - inset)
    lo, hi = inset, size - inset
    if not (lo <= x <= hi and lo <= y <= hi):
        return False
    cx = min(max(x, lo + radius), hi - radius)
    cy = min(max(y, lo + radius), hi - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length <= 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    qx, qy = ax + t * dx, ay + t * dy
    return ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5


def _tri_inside(x: float, y: float, size: float, points) -> bool:
    pts = [(size * px, size * py) for px, py in points]
    (x1, y1), (x2, y2), (x3, y3) = pts

    def sign(ax, ay, bx, by, px_, py_):
        return (px_ - bx) * (ay - by) - (ax - bx) * (py_ - by)

    d1 = sign(x1, y1, x2, y2, x, y)
    d2 = sign(x2, y2, x3, y3, x, y)
    d3 = sign(x3, y3, x1, y1, x, y)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def _tri_edges(x: float, y: float, size: float, points) -> float:
    pts = [(size * px, size * py) for px, py in points]
    (x1, y1), (x2, y2), (x3, y3) = pts
    return min(
        _seg_dist(x, y, x1, y1, x2, y2),
        _seg_dist(x, y, x2, y2, x3, y3),
        _seg_dist(x, y, x3, y3, x1, y1),
    )


def _samples_for(size: int) -> int:
    if size <= 64:
        return 4
    if size <= 128:
        return 3
    return 2


def _coverage(size: int, samples: int = 4, filled=None):
    """每个像素返回线框覆盖率（0–1）。"""
    small = (size <= 20) if filled is None else bool(filled)
    inset = size * (0.05 if small else 0.055)
    stroke = max(1.2, size * (0.085 if small else 0.075))
    tri_stroke = max(1.4, size * 0.055)
    tri_points = TRI_SMALL if small else TRI
    step = 1.0 / samples
    total = samples * samples
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            hits = 0
            for sy in range(samples):
                for sx in range(samples):
                    x = px + (sx + 0.5) * step
                    y = py + (sy + 0.5) * step
                    ink = False
                    if (_rounded_rect(x, y, size, inset)
                            and not _rounded_rect(x, y, size, inset + stroke)):
                        ink = True
                    elif small and _tri_inside(x, y, size, tri_points):
                        ink = True
                    elif _tri_edges(x, y, size, tri_points) <= tri_stroke / 2.0:
                        ink = True
                    if ink:
                        hits += 1
            row.append(hits / total)
        rows.append(row)
    return rows


def render_rgba(size: int, samples: int = 0, filled=None) -> bytes:
    """渲染成 RGBA 字节串（透明底，只画线框）。"""
    if samples <= 0:
        samples = _samples_for(size)
    rows = _coverage(size, samples=samples, filled=filled)
    red, green, blue = ACCENT
    raw = bytearray(size * size * 4)
    for y in range(size):
        row = rows[y]
        for x in range(size):
            cov = row[x]
            if cov <= 0:
                continue
            index = (y * size + x) * 4
            raw[index] = red
            raw[index + 1] = green
            raw[index + 2] = blue
            raw[index + 3] = int(round(255 * min(1.0, cov)))
    return bytes(raw)


def _image_bytes(size: int):
    """生成 .ico 里一张图的数据：32bpp BGRA 位图 + AND 掩码。"""
    samples = _samples_for(size)
    rows = _coverage(size, samples=samples)
    red, green, blue = ACCENT
    xor = bytearray()
    for y in range(size - 1, -1, -1):  # DIB 自下而上
        for x in range(size):
            alpha = int(round(255 * min(1.0, rows[y][x])))
            xor += bytes((blue, green, red, alpha))

    mask_stride = ((size + 31) // 32) * 4
    mask = bytearray()
    for y in range(size - 1, -1, -1):
        bits = bytearray(mask_stride)
        for x in range(size):
            if rows[y][x] <= 0.5:
                bits[x // 8] |= 0x80 >> (x % 8)
        mask += bits
    return bytes(xor), bytes(mask)


def write_ico(path: str, sizes=SIZES) -> str:
    entries = []
    images = []
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        xor, mask = _image_bytes(size)
        header = struct.pack(
            "<IiiHHIIiiII",
            40,                 # biSize
            size,               # biWidth
            size * 2,           # biHeight（含掩码，双倍）
            1,                  # biPlanes
            32,                 # biBitCount
            0,                  # biCompression = BI_RGB
            len(xor) + len(mask),
            0, 0, 0, 0,
        )
        blob = header + xor + mask
        entries.append(
            struct.pack(
                "<BBBBHHII",
                size if size < 256 else 0,
                size if size < 256 else 0,
                0, 0, 1, 32, len(blob), offset,
            )
        )
        images.append(blob)
        offset += len(blob)

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(struct.pack("<HHH", 0, 1, len(sizes)))
        for entry in entries:
            fh.write(entry)
        for blob in images:
            fh.write(blob)
    os.replace(tmp, path)
    return path


_full_lock = threading.Lock()
_full_started = False


def _full_marker(path: str) -> str:
    return path + ".full"


def _write_full_icon(path: str) -> None:
    """后台补全大尺寸图标：先写临时文件，成功后再原子替换。"""
    tmp = path + ".full.tmp"
    try:
        write_ico(tmp, SIZES)
        os.replace(tmp, path)
        with open(_full_marker(path), "wb"):
            pass
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def ensure_icon() -> str:
    """返回应用图标路径；不存在时生成。

    冷启动要逐像素超采样渲染 7 个尺寸，实测要 ~1.1s，全压在窗口出现之前不值。
    所以先用 4 个小尺寸快速出一张 ico（~130ms）让窗口立刻有图标，剩下的
    大尺寸交给后台线程补，补完写标记，下次启动直接用完整版。
    """
    global _full_started
    path = os.path.join(iconmod.icon_cache_dir(), "app.ico")
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < 1000:
            write_ico(path, QUICK_SIZES)
    except OSError:
        return ""
    if not os.path.isfile(_full_marker(path)):
        with _full_lock:
            spawn = not _full_started
            _full_started = True
        if spawn:
            threading.Thread(target=_write_full_icon, args=(path,),
                             name="sl-appicon", daemon=True).start()
    return path


def write_preview_png(path: str, size: int = 96) -> str:
    """把图标渲染成 PNG，方便肉眼检查（仅调试用）。"""
    data = iconmod._png_bytes(size, size, render_rgba(size))
    with open(path, "wb") as fh:
        fh.write(data)
    return path


# --- 任务栏 / 标题栏图标 -----------------------------------------------------

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
GA_ROOT = 2
GCLP_HICON = -14
GCLP_HICONSM = -34

_ICON_HANDLES: dict = {}


def _load_icon(path: str, size: int):
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    return user32.LoadImageW(None, ctypes.c_wchar_p(path), IMAGE_ICON,
                             size, size, LR_LOADFROMFILE)


def set_window_icon(window) -> bool:
    """把生成的 .ico 真正塞进窗口的 ICON_BIG / ICON_SMALL。

    Tk 的 `iconbitmap` 在某些环境只设了小图标，任务栏按钮仍会显示 python 的
    图标；这里直接发 WM_SETICON，任务栏按钮和 Alt-Tab 都用我们自己的图。
    """
    path = ensure_icon()
    if not path:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.SendMessageW.restype = ctypes.c_long
        hwnd = user32.GetAncestor(int(window.winfo_id()), GA_ROOT)
        if not hwnd:
            return False
        ok = False
        for key, size in ((ICON_BIG, 32), (ICON_SMALL, 16)):
            hicon = _load_icon(path, size)
            if not hicon:
                continue
            user32.SendMessageW(ctypes.c_void_p(hwnd), WM_SETICON,
                                ctypes.c_size_t(key), ctypes.c_void_p(hicon))
            _ICON_HANDLES[key] = hicon  # 句柄要留着，否则图标会被释放
            # 再设一次窗口类图标：老式任务栏 / 部分 Dock 读的是 class icon
            try:
                user32.SetClassLongPtrW.restype = ctypes.c_size_t
                user32.SetClassLongPtrW(ctypes.c_void_p(hwnd),
                                        GCLP_HICON if key == ICON_BIG else GCLP_HICONSM,
                                        ctypes.c_void_p(hicon))
            except Exception:
                pass
            ok = True
        return ok
    except Exception:
        return False
