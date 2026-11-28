"""软件启动器主界面（tkinter 实现）。"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import math
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, font as tkfont

from . import appicon
from . import autostart
from . import config as cfgmod
from . import icons as iconmod
from . import raster, scanning, theme
from . import taskbar as taskbarmod
from . import wic
from . import __version__ as APP_VERSION

TILE_W = 100
TILE_H = 98
CHIP = 56
ICON = 48
MAX_ICON = 62
GAP = 16
PAD = 24
SEARCH_H = 38
RADIUS = 12


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #

def _shade(color: str, factor: float) -> str:
    """把 #rrggbb 变亮(>1)或变暗(<1)。"""
    color = color.lstrip("#")
    try:
        r, g, b = (int(color[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#" + color
    r = max(0, min(255, int(r * factor)))
    g = max(0, min(255, int(g * factor)))
    b = max(0, min(255, int(b * factor)))
    return f"#{r:02x}{g:02x}{b:02x}"


def _round_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, fill,
                outline="", width=1, stipple=""):
    """画真正的圆角矩形：四角用圆弧点采样，圆角大小才是真的 radius。"""
    extra = {"stipple": stipple} if stipple else {}
    r = max(0.0, min(float(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r < 0.6:
        return canvas.create_polygon(
            [x1, y1, x2, y1, x2, y2, x1, y2],
            fill=fill, outline=outline, width=width, **extra
        )
    steps = max(4, min(20, int(r)))
    pts: list[float] = []
    for cx, cy, start in (
        (x1 + r, y1 + r, 180.0),
        (x2 - r, y1 + r, 270.0),
        (x2 - r, y2 - r, 0.0),
        (x1 + r, y2 - r, 90.0),
    ):
        for index in range(steps + 1):
            angle = math.radians(start + 90.0 * index / steps)
            pts.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return canvas.create_polygon(
        pts, smooth=False, fill=fill, outline=outline, width=width, **extra
    )


def _folder_glyph(canvas: tk.Canvas, x, y, size, fill):
    """画一个小文件夹图标。

    以前这里用 emoji「📁」，但进程里第一次排版带 emoji 的文本会触发彩色字体
    初始化，实测一次性要 ~200ms，正好卡在首帧顶栏绘制上；用几何图形画出来就没有
    这笔开销。
    """
    w = float(size)
    h = w * 0.84
    tab = w * 0.44
    return canvas.create_polygon(
        [x, y + h, x, y, x + tab, y, x + tab + 2, y + 3,
         x + w, y + 3, x + w, y + h],
        fill=fill, outline="", smooth=False,
    )


def _parent_bg(widget) -> str:
    """取父容器背景色，让 Canvas 看起来没有边框。"""
    try:
        return widget.cget("bg")
    except (tk.TclError, AttributeError):
        return "#14161b"


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _hex_rgb(color: str) -> tuple[int, int, int]:
    color = str(color).lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def _is_color(value: str) -> bool:
    if not value or not value.startswith("#") or len(value) != 7:
        return False
    try:
        int(value[1:], 16)
    except ValueError:
        return False
    return True


_brand_cache: dict = {}
_brand_rgba_cache: dict = {}


def _brand_rgba(size: int, samples: int = 4) -> bytes:
    """品牌图标的原始 RGBA（只跟尺寸有关，画一次就够，别每次重绘都重算）。"""
    key = (size, samples)
    rgba = _brand_rgba_cache.get(key)
    if rgba is None:
        rgba = appicon.render_rgba(size, samples=samples, filled=False)
        _brand_rgba_cache[key] = rgba
    return rgba


def _brand_photo(master, size: int, bg_color: str, backdrop=None,
                 origin=(0, 0)):
    """抗锯齿的品牌图标（圆角方块 + 播放三角）。

    传 backdrop=(w, h, rgba) 时，把图标按像素合成到那块背景上（origin 为左上角
    在 backdrop 里的坐标），这样圆角外侧的颜色和玻璃完全一致，不会出现灰方块。
    """
    key = (size, bg_color, None if backdrop is None else origin, id(backdrop))
    cached = _brand_cache.get(key)
    if cached is not None:
        return cached
    rgba = _brand_rgba(size, samples=4)
    bg = _hex_rgb(bg_color)
    dims = None
    data = None
    if backdrop is not None:
        bw, bh, data = backdrop
        dims = (bw, bh)
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            i = (y * size + x) * 4
            r, g, b, a = rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]
            alpha = a / 255.0
            br, bgc, bb = bg
            if data is not None:
                bx = origin[0] + x
                by = origin[1] + y
                if 0 <= bx < dims[0] and 0 <= by < dims[1]:
                    j = (by * dims[0] + bx) * 4
                    br, bgc, bb = data[j], data[j + 1], data[j + 2]
            row.append("#%02x%02x%02x" % (
                int(round(r * alpha + br * (1 - alpha))),
                int(round(g * alpha + bgc * (1 - alpha))),
                int(round(b * alpha + bb * (1 - alpha))),
            ))
        rows.append(" ".join(row))
    img = tk.PhotoImage(master=master, width=size, height=size)
    img.put("{" + "} {".join(rows) + "}")
    _brand_cache[key] = img
    return img


def _blend(color_a: str, color_b: str, amount: float) -> str:
    """把 color_a 按 amount 比例混到 color_b 上。"""
    amount = max(0.0, min(1.0, float(amount)))
    a = _hex_rgb(color_a)
    b = _hex_rgb(color_b)
    return "#%02x%02x%02x" % tuple(
        int(round(a[i] * amount + b[i] * (1 - amount))) for i in range(3)
    )


def _luminance(color) -> float:
    if isinstance(color, str):
        color = _hex_rgb(color)
    r, g, b = color[0] / 255.0, color[1] / 255.0, color[2] / 255.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _dim_rgba(rgba: bytes, dim: float) -> bytes:
    """整体压暗（用查表 + 切片，速度足够）。"""
    factor = 1.0 - max(0.0, min(0.85, float(dim or 0.0)))
    if factor >= 0.999:
        return rgba
    table = bytes(int(value * factor) for value in range(256))
    out = bytearray(rgba)
    out[0::4] = rgba[0::4].translate(table)
    out[1::4] = rgba[1::4].translate(table)
    out[2::4] = rgba[2::4].translate(table)
    return bytes(out)


def _frost_rgba(rgba: bytes, color: str, amount: float) -> bytes:
    """把整张图按 amount 比例蒙上一层 color（磨砂玻璃）。"""
    amount = max(0.0, min(1.0, float(amount)))
    target = _hex_rgb(color)
    tables = []
    for channel in range(3):
        goal = target[channel]
        tables.append(bytes(
            int(round(value * (1 - amount) + goal * amount))
            for value in range(256)
        ))
    out = bytearray(rgba)
    for channel, table in enumerate(tables):
        out[channel::4] = rgba[channel::4].translate(table)
    return bytes(out)


def _rgba_photo(master, width: int, height: int, rgba: bytes) -> tk.PhotoImage:
    png = iconmod._png_bytes(width, height, rgba)
    return tk.PhotoImage(master=master, data=base64.b64encode(png))


def _downscale_rgba(rgba: bytes, width: int, height: int,
                    sw: int, sh: int) -> bytes:
    """块平均降采样（采样步长 2，够代表一块的颜色）。"""
    sw = max(1, sw)
    sh = max(1, sh)
    fx = width / sw
    fy = height / sh
    small = bytearray(sw * sh * 4)
    for sy in range(sh):
        y0 = int(sy * fy)
        y1 = min(height, max(y0 + 1, int((sy + 1) * fy)))
        for sx in range(sw):
            x0 = int(sx * fx)
            x1 = min(width, max(x0 + 1, int((sx + 1) * fx)))
            r = g = b = count = 0
            for py in range(y0, y1, 2):
                base = py * width
                for px in range(x0, x1, 2):
                    index = (base + px) * 4
                    r += rgba[index]
                    g += rgba[index + 1]
                    b += rgba[index + 2]
                    count += 1
            out = (sy * sw + sx) * 4
            if count:
                small[out] = r // count
                small[out + 1] = g // count
                small[out + 2] = b // count
            small[out + 3] = 255
    return bytes(small)


def _blur_smooth(rgba: bytes, width: int, height: int, factor: int = 12) -> bytes:
    """平滑模糊：块平均降采样后用 WIC 的高质量缩放放大回去。

    比纯 Python 双线性快得多（放大交给系统 C 代码），而且不会出现马赛克方块。
    """
    factor = max(2, int(factor))
    sw = max(1, width // factor)
    sh = max(1, height // factor)
    if sw < 2 or sh < 2:
        return bytes(rgba)
    small = _downscale_rgba(rgba, width, height, sw, sh)
    try:
        tmp = os.path.join(_tmp_dir(), "launcher_blur.png")
        with open(tmp, "wb") as fh:
            fh.write(iconmod._png_bytes(sw, sh, small))
        w2, h2, up = wic.decode(tmp, width, height, allow_upscale=True)
        if (w2, h2) == (width, height):
            return up
        if w2 > 0 and h2 > 0:
            stride = w2 * 4
            rows = [up[y * stride:(y + 1) * stride] for y in range(h2)]
            while len(rows) < height:
                rows.append(rows[-1])
            rows = rows[:height]
            out = bytearray(width * height * 4)
            for y, row in enumerate(rows):
                if w2 == width:
                    out[y * width * 4:(y + 1) * width * 4] = row
                elif w2 > width:
                    out[y * width * 4:(y + 1) * width * 4] = row[:width * 4]
                else:
                    padded = row + row[-4:] * (width - w2)
                    out[y * width * 4:(y + 1) * width * 4] = padded[:width * 4]
            return bytes(out)
    except (OSError, ValueError):
        pass
    return _blur_rgba(rgba, width, height, factor)


def _tmp_dir() -> str:
    path = os.path.join(os.environ.get("TEMP", os.getcwd()), "SoftwareLauncher")
    os.makedirs(path, exist_ok=True)
    return path


# --- 壁纸 / 玻璃底磁盘缓存 --------------------------------------------------- #
# 壁纸要解码 → 压暗 → 模糊 → 编码 PNG，一次几百毫秒；窗口尺寸没变的话下次启动
# 结果完全一样，所以把成品落到磁盘，下次只读文件。

def _cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "SoftwareLauncher", "cache")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return ""
    return path


def _cache_token(*parts) -> str:
    text = "|".join(str(part) for part in parts)
    return hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()[:20]


def _wallpaper_stamp(path: str) -> tuple:
    """壁纸文件的版本指纹（路径 + 修改时间 + 大小），换壁纸后缓存自然失效。"""
    try:
        info = os.stat(path)
    except OSError:
        return (os.path.normcase(path), 0, 0)
    return (os.path.normcase(path), info.st_mtime_ns, info.st_size)


def _cache_read(path: str):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _cache_write(path: str, data: bytes) -> None:
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _cache_prune(prefix: str, keep: int = 4) -> None:
    """同一种缓存只留最近几张（窗口尺寸/壁纸换得多了不至于把磁盘撑大）。"""
    folder = _cache_dir()
    if not folder:
        return
    try:
        names = [name for name in os.listdir(folder) if name.startswith(prefix)]
    except OSError:
        return
    if len(names) <= keep:
        return
    files = [os.path.join(folder, name) for name in names]
    try:
        files.sort(key=lambda item: os.path.getmtime(item))
    except OSError:
        return
    for old in files[:len(files) - keep]:
        try:
            os.unlink(old)
        except OSError:
            pass


def _blur_rgba(rgba: bytes, width: int, height: int, factor: int = 12) -> bytes:
    """毛玻璃：先按 factor 做块平均降采样，再按块放大回原尺寸。

    纯 Python 里这是最省的做法——两次都是整行/整块拷贝，没有逐像素的浮点运算。
    """
    factor = max(2, int(factor))
    sw = max(1, width // factor)
    sh = max(1, height // factor)
    small = bytearray(sw * sh * 4)
    step = 2  # 降采样时在块内稀疏取样，够代表这一块的颜色
    for sy in range(sh):
        y0 = sy * factor
        for sx in range(sw):
            x0 = sx * factor
            r = g = b = count = 0
            for py in range(y0, min(height, y0 + factor), step):
                base = py * width
                for px in range(x0, min(width, x0 + factor), step):
                    index = (base + px) * 4
                    r += rgba[index]
                    g += rgba[index + 1]
                    b += rgba[index + 2]
                    count += 1
            if count:
                out = (sy * sw + sx) * 4
                small[out] = r // count
                small[out + 1] = g // count
                small[out + 2] = b // count
                small[out + 3] = 255
    # 放大：把每个小块横向复制 factor 次、纵向重复 factor 行
    line_cache = {}
    out = bytearray(width * height * 4)
    for sx in range(sw):
        chunk = bytes(small[(sx * 4):(sx * 4) + 4]) * factor
        line_cache[sx] = chunk
    for sy in range(sh):
        src_row = sy * sw
        row = b"".join(line_cache[sx] for sx in range(sw))
        if len(row) < width * 4:
            last = row[-4:] if len(row) >= 4 else b"\x00\x00\x00\xff"
            row += last * (((width * 4 - len(row)) // 4) + 1)
        row = row[:width * 4]
        y0 = sy * factor
        y1 = min(height, y0 + factor)
        for py in range(y0, y1):
            out[py * width * 4:(py + 1) * width * 4] = row
    return bytes(out)


def _area_average(rgba: bytes, width: int, height: int,
                  x: int, y: int, w: int, h: int):
    """取一块区域的平均颜色（稀疏采样，够用）。"""
    r = g = b = count = 0
    step = 6
    for py in range(max(0, y), min(height, y + h), step):
        row = py * width
        for px in range(max(0, x), min(width, x + w), step):
            index = (row + px) * 4
            r += rgba[index]
            g += rgba[index + 1]
            b += rgba[index + 2]
            count += 1
    if not count:
        return (128, 128, 128)
    return (r // count, g // count, b // count)


_AA_CACHE: dict = {}


def _aa_photo(master, key, width: int, height: int, bg: str, layers):
    """带缓存的抗锯齿小图标（复选框 / 单选框）。"""
    cached = _AA_CACHE.get(key)
    if cached is not None:
        return cached
    photo = raster.photo(master, width, height, bg, layers)
    if len(_AA_CACHE) > 400:
        _AA_CACHE.clear()
    _AA_CACHE[key] = photo
    return photo


def _short_folder(path: str) -> str:
    """只保留路径最后两段，前面用省略号代替。"""
    parts = [piece for piece in str(path).replace("/", "\\").split("\\") if piece]
    if not parts:
        return str(path)
    if len(parts) <= 2:
        return "\\".join(parts)
    return "…\\" + "\\".join(parts[-2:])


def _load_image(master, png: str, target: int = ICON):
    """读一张 PNG 并缩放到接近 target 的尺寸（Tk 只能整数倍缩小）。"""
    try:
        image = tk.PhotoImage(master=master, file=png)
    except (tk.TclError, OSError):
        return None
    longest = max(image.width(), image.height())
    if longest > target + 6:
        factor = max(1, (longest + target - 1) // target)
        image = image.subsample(factor, factor)
    return image


_ICON_RGBA: dict = {}
_ICON_PHOTOS: dict = {}


def _icon_rgba(entry, size: int):
    """把条目的图标取成 size 见方的 RGBA（内存缓存）。"""
    ref = getattr(entry, "icon_ref", ()) or ()
    key = (ref, getattr(entry, "icon", ""), size)
    cached = _ICON_RGBA.get(key)
    if cached is not None:
        return cached
    rgba = None
    if ref:
        try:
            rgba = iconmod.extract_at(ref[0], ref[1], size)
        except Exception:
            rgba = None
    if rgba is None and getattr(entry, "icon", ""):
        try:
            width, height, data = iconmod.read_png(entry.icon)
            rgba = (width, height, data)
        except Exception:
            rgba = None
    if len(_ICON_RGBA) > 400:
        _ICON_RGBA.clear()
    _ICON_RGBA[key] = rgba
    return rgba


def _scaled_icon(master, entry, px: int):
    """按 px 尺寸渲染图标，带缓存，供悬停放大动画使用。"""
    ref = getattr(entry, "icon_ref", ()) or ()
    key = (ref, getattr(entry, "icon", ""), px)
    cached = _ICON_PHOTOS.get(key)
    if cached is not None:
        return cached
    rgba = _icon_rgba(entry, max(ICON + 16, px))
    if rgba is None:
        return None
    width, height, data = rgba
    if (width, height) != (px, px):
        data = iconmod.resize_rgba(data, width, height, px)
    png = iconmod._png_bytes(px, px, data)
    try:
        photo = tk.PhotoImage(master=master, data=base64.b64encode(png))
    except tk.TclError:
        return None
    if len(_ICON_PHOTOS) > 900:
        _ICON_PHOTOS.clear()
    _ICON_PHOTOS[key] = photo
    return photo


class FlatButton(tk.Canvas):
    """圆角按钮（用 Canvas 画，四角是真正圆滑的）。"""

    def __init__(self, master, text, command=None, palette=None,
                 font=None, kind="ghost", padx=12, pady=5, radius=9, **kwargs):
        palette = palette or {}
        self.palette = palette
        self.command = command
        self.font = font or ("Microsoft YaHei UI", 9)
        self.text = text
        self.padx, self.pady = padx, pady
        self.radius = radius
        self.hovered = False
        if kind == "primary":
            fill = palette.get("accent", "#4c8dff")
            fg = palette.get("accent_text", "#ffffff")
            hover = _shade(fill, 1.12)
        elif kind == "quiet":
            fill = palette.get("panel", "#1b1e25")
            fg = palette.get("text_dim", "#9aa1b2")
            hover = palette.get("card_hover", "#2b303b")
        elif kind == "tag":
            fill = palette.get("card", "#22262f")
            fg = palette.get("text_dim", "#9aa1b2")
            hover = palette.get("card_hover", "#2b303b")
        else:
            fill = palette.get("card", "#22262f")
            fg = palette.get("text_dim", "#9aa1b2")
            hover = palette.get("card_hover", "#2b303b")
        self.fill, self.fg, self.hover = fill, fg, hover
        super().__init__(master, width=10, height=10, bg=_parent_bg(master),
                         highlightthickness=0, bd=0, cursor="hand2", **kwargs)
        self._draw()
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._on_click)

    def refresh_palette(self, tint: str, fg: str):
        """跟随玻璃底色更新自己画的圆角底板。"""
        self.glass_tint = tint
        self._draw()

    def _draw(self):
        self.delete("all")
        measure = tkfont.Font(font=self.font)
        w = measure.measure(self.text) + self.padx * 2
        h = measure.metrics("linespace") + self.pady * 2
        self.configure(width=w, height=h)
        fill = self.hover if self.hovered else self.fill
        if getattr(self, "glass_tint", None):
            base = self.hover if self.hovered else self.glass_tint
            if self.fill != self.palette.get("accent"):
                fill = base
        _round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, self.radius, fill)
        self.create_text(w / 2, h / 2, text=self.text, font=self.font,
                         fill=self.fg)

    def set_text(self, text: str):
        if text != self.text:
            self.text = text
            self._draw()

    def _enter(self, _event=None):
        self.hovered = True
        self._draw()

    def _leave(self, _event=None):
        self.hovered = False
        self._draw()

    def _on_click(self, _event=None):
        if self.command:
            self.command()
        return "break"


class Pill(tk.Canvas):
    """圆角胶囊样式的筛选按钮。"""

    def __init__(self, master, palette, font, text, command, active=False):
        self.palette = palette
        self.command = command
        self._font = font
        self.active = False
        self.hovered = False
        self.drop = False
        self._cat_id = None
        self._ph = tkfont.Font(font=font).metrics("linespace") + 16
        self._pw = tkfont.Font(font=font).measure(text) + 30
        super().__init__(master, width=self._pw, height=self._ph,
                         bg=_parent_bg(master), highlightthickness=0, bd=0,
                         cursor="hand2")
        self._shape = _round_rect(self, 1, 1, self._pw - 1, self._ph - 1,
                                  self._ph // 2, palette["card"])
        self._text = self.create_text(self._pw // 2, self._ph // 2, text=text,
                                      font=font, fill=palette["text_dim"])
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.set_active(active)

    def _click(self, _event=None):
        self.command()
        return "break"

    def _enter(self, _event=None):
        self.hovered = True
        self._paint()

    def _leave(self, _event=None):
        self.hovered = False
        self._paint()

    def refresh_palette(self, tint: str, fg: str):
        self.glass_tint = tint
        self.glass_fg = fg
        self._paint()

    def _paint(self):
        p = self.palette
        tint = getattr(self, "glass_tint", None)
        if self.active:
            fill, fg = p["accent_soft"], p["accent"]
        elif self.hovered or self.drop:
            fill, fg = (tint or p["card_hover"]), (getattr(self, "glass_fg", None) or p["text"])
        else:
            fill, fg = (tint or p["card"]), (getattr(self, "glass_fg", None) or p["text_dim"])
        outline = p["accent"] if self.drop else p["border"]
        self.itemconfigure(self._shape, fill=fill, outline=outline,
                           width=2 if self.drop else 1)
        self.itemconfigure(self._text, fill=fg)

    def set_drop(self, active: bool):
        if active != self.drop:
            self.drop = active
            self._paint()

    def set_active(self, active: bool):
        self.active = active
        self._paint()

    def set_text(self, text: str):
        current = self.itemcget(self._text, "text")
        if current != text:
            measure = tkfont.Font(font=self._font)
            width = measure.measure(text) + 30
            if width != self._pw:
                self._pw = width
                self.configure(width=width)
                self.delete(self._shape)
                self._shape = _round_rect(self, 1, 1, width - 1, self._ph - 1,
                                          self._ph // 2, self.palette["card"])
                self.tag_lower(self._shape)
                self.coords(self._text, width // 2, self._ph // 2)
            self.itemconfigure(self._text, text=text)
        self._paint()


class Slider(tk.Canvas):
    """自绘的圆角滑块，浅色/深色主题下都清晰可见。"""

    def __init__(self, master, palette, font, from_=1.0, to=1.3, step=0.05,
                 value=1.0, length=210, command=None):
        super().__init__(master, width=length, height=26, bg=_parent_bg(master),
                         highlightthickness=0, bd=0, cursor="hand2")
        self.palette = palette
        self.font = font
        self.from_ = float(from_)
        self.to = float(to)
        self.step = float(step)
        self.length = int(length)
        self.command = command
        self.value = self._snap(value)
        self._dragging = False
        self._track = None
        self._fill_part = None
        self._knob = None
        self._text = None

        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", lambda e: self._draw())
        self.bind("<Leave>", lambda e: self._draw())
        self._draw()

    # ------------------------------------------------------------------ #
    def _pad(self) -> int:
        return 10

    def _snap(self, value) -> float:
        steps = round((float(value) - self.from_) / self.step)
        snapped = self.from_ + steps * self.step
        return round(min(self.to, max(self.from_, snapped)), 2)

    def _ratio(self) -> float:
        span = self.to - self.from_ or 1.0
        return (self.value - self.from_) / span

    def _x_for(self, value: float) -> float:
        pad = self._pad()
        usable = max(1, self.length - pad * 2)
        return pad + usable * ((value - self.from_) / (self.to - self.from_ or 1.0))

    def _value_for(self, x: float) -> float:
        pad = self._pad()
        usable = max(1, self.length - pad * 2)
        ratio = (x - pad) / usable
        return self._snap(self.from_ + ratio * (self.to - self.from_))

    def _draw(self):
        p = self.palette
        self.delete("all")
        width = self.winfo_width() or self.length
        cy = 13
        track_h = 6
        left = self._pad()
        right = width - self._pad()
        if right <= left:
            right = left + 1

        self._track = _round_rect(self, left, cy - track_h / 2, right, cy + track_h / 2,
                                  track_h / 2, p["border"])
        knob_x = self._x_for(self.value)
        if knob_x > left + 2:
            self._fill_part = _round_rect(self, left, cy - track_h / 2, knob_x,
                                          cy + track_h / 2, track_h / 2, p["accent"])
        radius = 8 if self._dragging else 7
        self._knob = self.create_oval(knob_x - radius, cy - radius,
                                      knob_x + radius, cy + radius,
                                      fill=p["accent"], outline=p["panel"], width=2)

    def _press(self, event):
        self._dragging = True
        self.set(self._value_for(event.x))

    def _drag(self, event):
        self.set(self._value_for(event.x))

    def _release(self, _event=None):
        self._dragging = False
        self._draw()

    # ------------------------------------------------------------------ #
    def get(self) -> float:
        return self.value

    def set(self, value, notify: bool = True):
        snapped = self._snap(value)
        changed = snapped != self.value
        self.value = snapped
        self._draw()
        if notify and self.command is not None and changed:
            self.command(self.value)


class CheckBox(tk.Canvas):
    """自绘的圆角复选框：勾选时填充主题色，未勾选时只有描边。"""

    def __init__(self, master, palette, font, text: str, value: bool = False,
                 command=None, box: int = 17):
        self.palette = palette
        self.font = font
        self.text = text
        self.value = bool(value)
        self.command = command
        self.box = box
        self._hovered = False

        measure = tkfont.Font(font=font)
        width = measure.measure(text) + box + 10
        height = max(box + 8, measure.metrics("linespace") + 8)
        super().__init__(master, width=width, height=height,
                         bg=_parent_bg(master), highlightthickness=0, bd=0,
                         cursor="hand2")
        self._width = width
        self._height = height
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._draw()

    # ------------------------------------------------------------------ #
    def _enter(self, _event=None):
        self._hovered = True
        self._draw()

    def _leave(self, _event=None):
        self._hovered = False
        self._draw()

    def _toggle(self, _event=None):
        self.set(not self.value)
        if self.command is not None:
            self.command(self.value)
        return "break"

    def _draw(self):
        p = self.palette
        self.delete("all")
        size = self.box
        top = (self._height - size) / 2
        left = 1
        if self.value:
            state = "on"
            layers = [
                (raster.rounded_rect(size, size, 5), p["accent"]),
                (raster.polyline(
                    [(size * 0.26, size * 0.52),
                     (size * 0.43, size * 0.70),
                     (size * 0.76, size * 0.30)], max(1.8, size * 0.13)),
                 p["accent_text"]),
            ]
        elif self._hovered:
            state = "hover"
            layers = [
                (raster.rounded_rect(size, size, 5), p["accent"]),
                (raster.rounded_rect(size, size, 5, inset=1), p["card_hover"]),
            ]
        else:
            state = "off"
            layers = [
                (raster.rounded_rect(size, size, 5), p["border"]),
                (raster.rounded_rect(size, size, 5, inset=1), p["card"]),
            ]
        key = ("checkbox", state, size, p["accent"], p["card"], p["card_hover"],
               p["border"], p["accent_text"], p["panel"])
        photo = _aa_photo(self, key, size, size, p["panel"], layers)
        self.create_image(left, top, anchor="nw", image=photo)
        self.create_text(left + size + 9, self._height // 2, text=self.text,
                         anchor="w", fill=p["text"] if self.value else p["text_dim"],
                         font=self.font)

    def get(self) -> bool:
        return self.value

    def set(self, value: bool):
        self.value = bool(value)
        self._draw()


class RadioButtons(tk.Frame):
    """自绘的单选组：圆环 + 圆点，选中时都是主题色。"""

    def __init__(self, master, palette, font, options, variable, command=None):
        super().__init__(master, bg=_parent_bg(master))
        self.palette = palette
        self.font = font
        self.var = variable
        self.command = command
        self.options = list(options)
        self._hovered: str | None = None
        self._canvases: dict[str, tk.Canvas] = {}

        measure = tkfont.Font(font=font)
        height = measure.metrics("linespace") + 8
        for value, text in self.options:
            canvas = tk.Canvas(
                self, width=measure.measure(text) + 32, height=height,
                bg=_parent_bg(master), highlightthickness=0, bd=0,
                cursor="hand2",
            )
            canvas.pack(side="left", padx=(0, 14))
            canvas.bind("<Button-1>", lambda e, v=value: self._choose(v))
            canvas.bind("<Enter>", lambda e, v=value: self._hover(v, True))
            canvas.bind("<Leave>", lambda e, v=value: self._hover(v, False))
            self._canvases[value] = canvas

        self._trace = variable.trace_add("write", lambda *a: self._paint())
        self._paint()

    # ------------------------------------------------------------------ #
    def _choose(self, value: str):
        self.var.set(value)
        if self.command is not None:
            self.command(value)

    def _hover(self, value: str, active: bool):
        self._hovered = value if active else None
        self._paint()

    def _paint(self):
        p = self.palette
        current = self.var.get()
        bg = _parent_bg(self)
        size = 16
        for value, text in self.options:
            canvas = self._canvases[value]
            active = current == value
            hovered = self._hovered == value
            height = int(canvas.cget("height"))
            cy = height // 2
            x = 1
            if active:
                state = "on"
                layers = [
                    (raster.circle(size, size, 7), p["accent"]),
                    (raster.circle(size, size, 5.2), bg),
                    (raster.circle(size, size, 3.2), p["accent"]),
                ]
            elif hovered:
                state = "hover"
                layers = [
                    (raster.circle(size, size, 7), p["accent"]),
                    (raster.circle(size, size, 5.9), bg),
                ]
            else:
                state = "off"
                layers = [
                    (raster.circle(size, size, 7), p["border"]),
                    (raster.circle(size, size, 5.9), bg),
                ]
            key = ("radio", state, size, bg, p["accent"], p["border"])
            photo = _aa_photo(canvas, key, size, size, bg, layers)
            canvas.delete("all")
            canvas.create_image(x, cy - size / 2, anchor="nw", image=photo)
            canvas.create_text(x + size + 8, cy, text=text, anchor="w",
                               fill=p["text"] if active else p["text_dim"],
                               font=self.font)



class SearchBox(tk.Frame):
    """圆角搜索框：放大镜 + 输入框 + 清空按钮。"""

    def __init__(self, master, palette, font, on_change, placeholder="搜索程序（Ctrl+F）"):
        super().__init__(master, bg=palette["panel"], height=SEARCH_H)
        self.pack_propagate(False)
        self.palette = palette
        self.font = font
        self.placeholder_text = placeholder
        self._on_change = on_change
        self._focused = False
        self._shape = None
        self._glyph: list[int] = []

        self.canvas = tk.Canvas(self, bg=palette["panel"], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.var = tk.StringVar()
        self.entry = tk.Entry(
            self.canvas, textvariable=self.var, bd=0, relief="flat",
            bg=palette["card"], fg=palette["text"],
            insertbackground=palette["text"], font=font,
            highlightthickness=0, width=1,
        )
        self._entry_id = self.canvas.create_window(0, 0, window=self.entry,
                                                   anchor="w", height=22)
        self._clear = self.canvas.create_text(0, 0, text="✕", anchor="e",
                                              fill=palette["text_mute"], font=font,
                                              state="hidden")
        self.canvas.tag_bind(self._clear, "<Button-1>", self._clear_clicked)
        self.canvas.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.canvas.bind("<Configure>", self._layout)
        self.var.trace_add("write", lambda *a: self._on_type())
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False))

        # 占位文字用 Label 覆盖在输入框上（画布上的文字会被 Entry 挡住）
        self.placeholder = tk.Label(self, text=placeholder, bg=palette["card"],
                                    fg=palette["text_mute"], font=font,
                                    cursor="xterm")
        self.placeholder.place(x=38, rely=0.5, anchor="w")
        self.placeholder.bind("<Button-1>", lambda e: self.entry.focus_set())

    # ------------------------------------------------------------------ #
    def set_base(self, tint: str):
        """玻璃模式下把输入框底色换成玻璃色，避免出现一块纯色矩形。"""
        self.glass_tint = tint
        try:
            self.canvas.configure(bg=tint)
            self.entry.configure(bg=tint)
            self.placeholder.configure(bg=tint)
        except tk.TclError:
            pass
        if self._shape is not None:
            self.canvas.itemconfigure(self._shape, fill=self._fill())

    def _fill(self) -> str:
        view = self.palette["card_hover"] if self._focused else self.palette["card"]
        tint = getattr(self, "glass_tint", None)
        if tint:
            return _blend(view, tint, 0.35)
        return view

    def _layout(self, _event=None):
        p = self.palette
        width = max(120, self.canvas.winfo_width())
        height = SEARCH_H
        if self._shape is not None:
            self.canvas.delete(self._shape)
        self._shape = _round_rect(self.canvas, 1, 1, width - 1, height - 1,
                                  (height - 2) // 2, self._fill())
        self.canvas.tag_lower(self._shape)
        for item in self._glyph:
            self.canvas.delete(item)
        cy = height // 2
        self._glyph = [
            self.canvas.create_oval(16, cy - 5, 26, cy + 5, outline=p["text_mute"], width=2),
            self.canvas.create_line(25, cy + 4, 30, cy + 9, fill=p["text_mute"],
                                    width=2, capstyle="round"),
        ]
        self.canvas.coords(self._entry_id, 38, cy)
        self.canvas.itemconfigure(self._entry_id, width=max(30, width - 38 - 34))
        self.canvas.coords(self._clear, width - 16, cy)

    def _set_focus(self, focused: bool):
        self._focused = focused
        if self._shape is not None:
            self.canvas.itemconfigure(self._shape, fill=self._fill())
        self.placeholder.configure(bg=self._fill())
        self._sync_placeholder()

    def _sync_placeholder(self):
        if self.var.get() or self._focused:
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=38, rely=0.5, anchor="w")

    def _on_type(self):
        text = self.var.get()
        self.canvas.itemconfigure(self._clear, state="normal" if text else "hidden")
        self._sync_placeholder()
        self._on_change(text)

    def _clear_clicked(self, _event=None):
        self.clear()
        self.entry.focus_set()
        return "break"

    def get(self) -> str:
        return self.var.get()

    def clear(self):
        self.var.set("")

    def focus(self):
        self.entry.focus_set()
        self.entry.select_range(0, "end")


class Tile(tk.Canvas):
    """一个程序图标：48px 图标 + 下面一行名字，圆角高亮。"""

    def __init__(self, master, entry, palette, font, image, app):
        self.base_bg = _parent_bg(master)
        super().__init__(master, width=TILE_W, height=TILE_H, bg=self.base_bg,
                         highlightthickness=0, bd=0, cursor="hand2",
                         takefocus=0)
        self.app = app
        self.entry = entry
        self.palette = palette
        self.font = font
        self.image = image
        self.selected = False
        self.hovered = False
        self.dragging = False
        self._press = None
        self._moved = False
        self.bg_item = None
        self.bg_avg = None
        self.has_wallpaper = False
        self.forced_text = None

        self.card = _round_rect(self, 1, 1, TILE_W - 1, TILE_H - 1, RADIUS + 5,
                                self.base_bg)
        self._has_image = image is not None
        self._photo = image
        self._icon_px = ICON
        self._anim = None
        self._cx = TILE_W / 2
        # 图标中心固定，给放大留出上下空间（最大 62px + 8 底衬 = 70px）
        self._cy = 44
        self.chip_shape = None
        self._draw_chip(ICON)
        if self._has_image:
            self.icon_item = self.create_image(self._cx, self._cy, image=image)
        else:
            letter = (entry.display_name or "?")[:1].upper()
            self.icon_item = self.create_text(self._cx, self._cy, text=letter,
                                              fill=palette["accent"],
                                              font=(self.font[0], 20, "bold"))

        name = entry.display_name
        try:
            meter = tkfont.Font(font=self.font)
            limit = TILE_W - 10
            if meter.measure(name) > limit:
                trimmed = name
                while trimmed and meter.measure(trimmed + "…") > limit:
                    trimmed = trimmed[:-1]
                name = (trimmed + "…") if trimmed else name[:1]
        except tk.TclError:
            if len(name) > 9:
                name = name[:8] + "…"
        self.label = self.create_text(self._cx, 80, text=name,
                                      width=TILE_W - 12, anchor="n",
                                      justify="center", fill=palette["text_dim"],
                                      font=self.font)

        self.pin = None
        if entry.pinned:
            self.pin = self.create_text(TILE_W - 8, 6, text="★",
                                        anchor="ne", fill=palette["accent"],
                                        font=(self.font[0], 8))

        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_motion)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Double-Button-1>", self._on_double)
        self.bind("<Button-3>", self._on_right)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    # ------------------------------------------------------------------ #
    def _on_press(self, event):
        self.app.select(self)
        self._press = (event.x_root, event.y_root)
        self._moved = False
        return "break"

    def _on_motion(self, event):
        if self._press is None:
            return "break"
        dx = abs(event.x_root - self._press[0])
        dy = abs(event.y_root - self._press[1])
        if dx > 6 or dy > 6:
            self._moved = True
            self.app.begin_drag(self, event)
            self.app.drag_motion(event)
        return "break"

    def _on_release(self, event):
        self._press = None
        if self._moved:
            self._moved = False
            self.app.finish_drag(self, event)
        elif self.app.cfg["single_click"]:
            self.app.launch(self.entry)
        return "break"

    def _on_double(self, _event=None):
        if not self.app.cfg["single_click"]:
            self.app.launch(self.entry)
        return "break"

    def _on_right(self, event):
        self.app.select(self)
        self.app.show_menu(self.entry, event.x_root, event.y_root)
        return "break"

    def _on_enter(self, _event=None):
        self.hovered = True
        self._paint()
        try:
            zoom = float(self.app.cfg["hover_zoom"] or 1.0)
        except (TypeError, ValueError):
            zoom = 1.0
        if zoom > 1.005:
            self._animate_to(round(ICON * zoom))

    def _on_leave(self, _event=None):
        self.hovered = False
        self._paint()
        self._animate_to(ICON)

    # ------------------------------------------------------------------ #
    # 悬停放大
    # ------------------------------------------------------------------ #
    def _draw_chip(self, px: int):
        chip = px + 8
        if self.chip_shape is not None:
            self.delete(self.chip_shape)
        if self.has_wallpaper:
            # 有壁纸时底衬做成半透明磨砂效果（用抖动点阵模拟），避免白方块太扎眼
            fill, stipple = "#ffffff", "gray25"
            outline = ""
        else:
            fill, stipple = self.palette["chip"], ""
            outline = self.palette.get("chip_border", "")
        self.chip_shape = _round_rect(
            self, self._cx - chip / 2, self._cy - chip / 2,
            self._cx + chip / 2, self._cy + chip / 2, RADIUS + 5,
            fill, outline=outline, width=1, stipple=stipple,
        )
        self.tag_lower(self.chip_shape)
        self.tag_lower(self.card)
        if self.dragging:
            self.itemconfigure(self.chip_shape, state="hidden")

    def _set_icon_px(self, px: int):
        px = max(ICON, min(MAX_ICON, int(px)))
        if px == self._icon_px:
            return
        if not self._has_image:
            return
        photo = _scaled_icon(self.app.root, self.entry, px)
        if photo is None:
            return
        self._icon_px = px
        self._photo = photo
        self._draw_chip(px)
        self.itemconfigure(self.icon_item, image=photo)

    def _animate_to(self, target: int):
        if self._anim is not None:
            try:
                self.after_cancel(self._anim)
            except (tk.TclError, ValueError):
                pass
            self._anim = None
        start = self._icon_px
        target = max(ICON, min(MAX_ICON, int(target)))
        if target == start:
            return
        frames = 12
        step_ms = 14

        def tick(index):
            progress = index / frames
            eased = 1 - (1 - progress) ** 3
            self._set_icon_px(round(start + (target - start) * eased))
            if index < frames:
                self._anim = self.after(step_ms, lambda: tick(index + 1))
            else:
                self._anim = None

        tick(0)

    def _paint(self):
        palette = self.palette
        base = self.base_bg
        if self.has_wallpaper and self.bg_avg:
            base = "#%02x%02x%02x" % tuple(self.bg_avg)
        if self.selected:
            fill = _blend(palette["accent_soft"], base, 0.72) if self.has_wallpaper \
                else palette["accent_soft"]
            outline, width = palette["accent"], 1
        elif self.hovered:
            fill = _blend(palette["card_hover"], base, 0.78) if self.has_wallpaper \
                else palette["card_hover"]
            outline, width = palette["border"], 1
        else:
            fill = "" if self.has_wallpaper else base
            outline, width = "", 0
        if self.forced_text:
            fg = self.forced_text
        elif self.has_wallpaper and self.bg_avg:
            # 壁纸上直接按局部亮度选深/浅字，才能保证任何主题下都看得清
            fg = "#1b1e25" if _luminance(self.bg_avg) > 0.55 else "#f7f9fc"
        else:
            fg = palette["text_dim"]
        if self.selected and not self.forced_text and not self.has_wallpaper:
            fg = palette["text"]
        self.itemconfigure(self.card, fill=fill, outline=outline, width=width)
        self.itemconfigure(self.label, fill=fg)
        if self.pin:
            self.itemconfigure(self.pin, state="normal" if not self.dragging else "hidden")

    def set_background(self, photo, offset=(0, 0), avg=None, text_color=None):
        """铺一张壁纸切片当自己的背景（配合画布上的整张壁纸，看起来就是透明的）。"""
        self.has_wallpaper = photo is not None
        self.bg_avg = avg
        self.forced_text = text_color
        if photo is None:
            if self.bg_item is not None:
                self.delete(self.bg_item)
                self.bg_item = None
            self.configure(bg=self.base_bg)
        else:
            if self.bg_item is None:
                self.bg_item = self.create_image(offset[0], offset[1],
                                                 anchor="nw", image=photo)
            else:
                self.itemconfigure(self.bg_item, image=photo)
                self.coords(self.bg_item, offset[0], offset[1])
            self.tag_lower(self.bg_item)
            self.tag_lower(self.card)
            self.configure(bg="#%02x%02x%02x" % tuple(avg) if avg else self.base_bg)
        self._draw_chip(self._icon_px)
        self._paint()

    def set_text_color(self, color):
        self.forced_text = color
        self._paint()

    def set_selected(self, value: bool):
        self.selected = value
        self._paint()

    def set_dragging(self, value: bool):
        self.dragging = value
        self.itemconfigure(self.card, fill="" if self.has_wallpaper else self.base_bg,
                           outline="", width=0)
        if value and self._anim is not None:
            try:
                self.after_cancel(self._anim)
            except (tk.TclError, ValueError):
                pass
            self._anim = None
        if value:
            self._set_icon_px(ICON)
        self.itemconfigure(self.chip_shape,
                           state="hidden" if value else "normal")
        self._paint()


# --------------------------------------------------------------------------- #
# 设置窗口
# --------------------------------------------------------------------------- #

class SettingsWindow(tk.Toplevel):
    def __init__(self, app: "LauncherApp"):
        super().__init__(app.root)
        self.app = app
        self.cfg = app.cfg
        self.palette = app.palette
        self.fonts = app.fonts
        self.title("设置")
        self.configure(bg=self.palette["panel"])
        self.resizable(False, False)
        self.transient(app.root)
        self._build()
        self.grab_set()

    def _build(self):
        p, f = self.palette, self.fonts
        wrap = tk.Frame(self, bg=p["panel"])
        wrap.pack(fill="both", expand=True, padx=20, pady=14)

        tk.Label(wrap, text="设置", bg=p["panel"], fg=p["text"],
                 font=(f["title"][0], 12, "bold"), anchor="w").pack(fill="x")

        # 两列排布，窗口才不至于长到屏幕一半以上
        body = tk.Frame(wrap, bg=p["panel"])
        body.pack(fill="x", pady=(6, 0))
        c1 = tk.Frame(body, bg=p["panel"])
        c1.pack(side="left", fill="y", anchor="n")
        c2 = tk.Frame(body, bg=p["panel"])
        c2.pack(side="left", fill="y", anchor="n", padx=(26, 0))

        # --- 左列：文件夹 / 选项 / 外观 / 排序 ---
        tk.Label(c1, text="快捷方式文件夹", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(8, 3))
        row = tk.Frame(c1, bg=p["border"])
        row.pack(fill="x")
        self.folder_var = tk.StringVar(value=self.cfg.folder)
        entry = tk.Entry(row, textvariable=self.folder_var, bd=0, relief="flat",
                         bg=p["card"], fg=p["text"], insertbackground=p["text"],
                         font=f["body"], width=24)
        entry.pack(side="left", fill="x", expand=True, padx=(1, 0), pady=1)
        entry.configure(highlightthickness=0)
        FlatButton(row, "浏览…", command=self._browse, palette=p, font=f["body"],
                   padx=10, pady=4).pack(side="right", padx=1, pady=1)

        self.recursive_var = tk.BooleanVar(value=bool(self.cfg["recursive"]))
        self.single_var = tk.BooleanVar(value=bool(self.cfg["single_click"]))
        self.minimize_var = tk.BooleanVar(value=bool(self.cfg["minimize_on_launch"]))
        self.programs_var = tk.BooleanVar(value=bool(self.cfg["scan_programs"]))
        self.autostart_var = tk.BooleanVar(value=autostart.is_enabled())
        self._boxes: dict[str, CheckBox] = {}
        for text, var, key in (
            ("包含子文件夹中的快捷方式", self.recursive_var, "recursive"),
            ("单击图标直接启动（默认双击）", self.single_var, "single"),
            ("启动程序后最小化本窗口", self.minimize_var, "minimize"),
            ("同时识别 .exe / .bat 等程序文件", self.programs_var, "programs"),
            ("开机自动启动", self.autostart_var, "autostart"),
        ):
            box = CheckBox(c1, p, f["body"], text, bool(var.get()),
                           command=lambda value, v=var: v.set(value))
            box.pack(fill="x", pady=(6, 0))
            self._boxes[key] = box

        tk.Label(c1, text="外观", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(10, 2))
        theme_row = tk.Frame(c1, bg=p["panel"])
        theme_row.pack(fill="x")
        self.theme_var = tk.StringVar(value=self.cfg["theme"])
        RadioButtons(theme_row, p, f["body"],
                     (("dark", "深色"), ("light", "浅色")),
                     self.theme_var).pack(side="left")

        tk.Label(c1, text="排序方式", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(10, 2))
        sort_row = tk.Frame(c1, bg=p["panel"])
        sort_row.pack(fill="x")
        self.sort_var = tk.StringVar(value=self.cfg["sort"])
        RadioButtons(sort_row, p, f["body"],
                     (("recent", "最近打开"), ("name", "名称"), ("freq", "打开次数")),
                     self.sort_var).pack(side="left")

        # --- 右列：壁纸 / 字体 / 悬停放大 ---
        tk.Label(c2, text="壁纸", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(8, 2))
        wall_row = tk.Frame(c2, bg=p["panel"])
        wall_row.pack(fill="x")
        FlatButton(wall_row, "选择图片…", command=self._pick_wallpaper,
                   palette=p, font=f["small"], padx=10, pady=4).pack(side="left")
        FlatButton(wall_row, "清除壁纸", command=self._clear_wallpaper,
                   palette=p, font=f["small"], padx=10, pady=4).pack(side="left",
                                                                   padx=(8, 0))
        self.wall_label = tk.Label(c2, text="", bg=p["panel"],
                                   fg=p["text_mute"], font=f["tiny"], anchor="w")
        self.wall_label.pack(fill="x", pady=(4, 0))
        self._sync_wall_label()

        dim_row = tk.Frame(c2, bg=p["panel"])
        dim_row.pack(fill="x", pady=(8, 0))
        self.dim_label = tk.Label(dim_row, text="", bg=p["panel"],
                                  fg=p["text"], font=f["small"], width=5,
                                  anchor="w")
        self.dim_label.pack(side="left", padx=(0, 6))
        self.dim_slider = Slider(dim_row, p, f["small"], from_=0.0, to=0.75,
                                 step=0.05, value=float(self.cfg["wallpaper_dim"] or 0.0),
                                 length=150, command=self._on_dim)
        self.dim_slider.pack(side="left")
        tk.Label(dim_row, text="压暗", bg=p["panel"],
                 fg=p["text_mute"], font=f["small"]).pack(side="left", padx=(8, 0))
        self._on_dim(self.dim_slider.get())

        blur_row = tk.Frame(c2, bg=p["panel"])
        blur_row.pack(fill="x", pady=(6, 0))
        self.blur_label = tk.Label(blur_row, text="", bg=p["panel"],
                                   fg=p["text"], font=f["small"], width=5,
                                   anchor="w")
        self.blur_label.pack(side="left", padx=(0, 6))
        self.blur_slider = Slider(blur_row, p, f["small"], from_=0.0, to=1.0,
                                  step=0.05,
                                  value=float(self.cfg["wallpaper_blur"]
                                              if self.cfg["wallpaper_blur"] is not None
                                              else 0.5),
                                  length=150, command=self._on_blur)
        self.blur_slider.pack(side="left")
        tk.Label(blur_row, text="玻璃模糊", bg=p["panel"],
                 fg=p["text_mute"], font=f["small"]).pack(side="left", padx=(8, 0))
        self._on_blur(self.blur_slider.get())

        tk.Label(c2, text="字体", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(10, 2))
        font_row = tk.Frame(c2, bg=p["panel"])
        font_row.pack(fill="x")
        self.font_label = tk.Label(font_row, text="", bg=p["panel"],
                                   fg=p["text"], font=f["small"], width=5,
                                   anchor="w")
        self.font_label.pack(side="left", padx=(0, 6))
        self.font_slider = Slider(font_row, p, f["small"], from_=0.85, to=1.45,
                                  step=0.05, value=float(self.cfg["font_scale"] or 1.0),
                                  length=150, command=self._on_font)
        self.font_slider.pack(side="left")
        tk.Label(font_row, text="字号", bg=p["panel"],
                 fg=p["text_mute"], font=f["small"]).pack(side="left", padx=(8, 0))
        self._on_font(self.font_slider.get())

        color_row = tk.Frame(c2, bg=p["panel"])
        color_row.pack(fill="x", pady=(6, 0))
        tk.Label(color_row, text="文字颜色", bg=p["panel"], fg=p["text_dim"],
                 font=f["small"]).pack(side="left")
        self.color_swatch = tk.Canvas(color_row, width=40, height=18, bd=0,
                                      highlightthickness=0, bg=p["panel"])
        self.color_swatch.pack(side="left", padx=(8, 6))
        FlatButton(color_row, "选择颜色…", command=self._pick_color,
                   palette=p, font=f["small"], padx=8, pady=3).pack(side="left")
        FlatButton(color_row, "自动", command=self._auto_color,
                   palette=p, font=f["small"], padx=8, pady=3).pack(side="left",
                                                                   padx=(6, 0))
        self._sync_swatch()

        family_row = tk.Frame(c2, bg=p["panel"])
        family_row.pack(fill="x", pady=(6, 0))
        tk.Label(family_row, text="全局字体", bg=p["panel"], fg=p["text_dim"],
                 font=f["small"]).pack(side="left")
        self.family_btn = FlatButton(family_row, self._family_text(),
                                     command=self._pick_font, palette=p,
                                     font=f["small"], padx=8, pady=3)
        self.family_btn.pack(side="left", padx=(8, 6))
        tk.Label(family_row, text="整个界面", bg=p["panel"],
                 fg=p["text_mute"], font=f["small"]).pack(side="left")

        tk.Label(c2, text="悬停放大", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(10, 2))
        zoom_row = tk.Frame(c2, bg=p["panel"])
        zoom_row.pack(fill="x")
        self.zoom_label = tk.Label(zoom_row, text="", bg=p["panel"],
                                   fg=p["text"], font=f["small"], width=5,
                                   anchor="w")
        self.zoom_label.pack(side="left", padx=(0, 6))
        self.zoom_slider = Slider(zoom_row, p, f["small"], from_=1.0, to=1.3,
                                  step=0.05, value=float(self.cfg["hover_zoom"] or 1.0),
                                  length=150, command=self._on_zoom)
        self.zoom_slider.pack(side="left")
        tk.Label(zoom_row, text="1.00 = 不放大", bg=p["panel"],
                 fg=p["text_mute"], font=f["small"]).pack(side="left", padx=(8, 0))
        self._on_zoom(self.zoom_slider.get())

        # --- 底部：已隐藏项 / 关于 / 信息 / 按钮 ---
        hidden = list(self.cfg.get("hidden") or [])
        if hidden:
            hidden_row = tk.Frame(wrap, bg=p["panel"])
            hidden_row.pack(fill="x", pady=(10, 0))
            tk.Label(hidden_row, text=f"已隐藏 {len(hidden)} 个快捷方式",
                     bg=p["panel"], fg=p["text_mute"], font=f["small"],
                     anchor="w").pack(side="left")
            FlatButton(hidden_row, "恢复全部", command=self._restore_hidden,
                       palette=p, font=f["small"], padx=10, pady=3).pack(side="right")

        about = tk.Frame(wrap, bg=p["border"], height=1)
        about.pack(fill="x", pady=(10, 0))
        tk.Label(wrap, text="关于", bg=p["panel"], fg=p["text_dim"],
                 font=f["body"], anchor="w").pack(fill="x", pady=(6, 2))
        tk.Label(wrap, text=f"软件启动器 v{APP_VERSION} · 纯 Python 标准库 + tkinter",
                 bg=p["panel"],
                 fg=p["text"], font=f["small"], anchor="w",
                 justify="left").pack(fill="x")
        tk.Label(wrap, text=f"配置：{cfgmod.app_dir()}", bg=p["panel"],
                 fg=p["text_mute"], font=f["tiny"], anchor="w",
                 justify="left").pack(fill="x", pady=(2, 0))
        about_row = tk.Frame(wrap, bg=p["panel"])
        about_row.pack(fill="x", pady=(6, 0))
        FlatButton(about_row, "打开配置文件夹", command=self._open_config,
                   palette=p, font=f["small"], padx=10, pady=3).pack(side="left")
        FlatButton(about_row, "创建开始菜单快捷方式", command=self._make_shortcut,
                   palette=p, font=f["small"], padx=10, pady=3).pack(side="left",
                                                                  padx=(8, 0))

        # 信息
        self.hint = tk.Label(wrap, text="", bg=p["panel"], fg=p["danger"],
                             font=f["small"], anchor="w", justify="left",
                             wraplength=600)
        self.hint.pack(fill="x", pady=(6, 0))

        btns = tk.Frame(wrap, bg=p["panel"])
        btns.pack(fill="x", pady=(10, 0))
        FlatButton(btns, "保存", command=self._save, palette=p,
                   font=f["body"], kind="primary", padx=20, pady=6).pack(side="right")
        FlatButton(btns, "取消", command=self.destroy, palette=p,
                   font=f["body"], padx=16, pady=6).pack(side="right", padx=(0, 8))
        FlatButton(btns, "打开文件夹", command=lambda: self._open_folder(),
                   palette=p, font=f["body"], padx=12, pady=6).pack(side="left")

        self.update_idletasks()
        self._fit()
        self.after(60, self._fit)

    def _fit(self):
        try:
            self.update_idletasks()
            width = max(560, self.winfo_reqwidth())
            height = self.winfo_reqheight()
            limit = max(480, self.winfo_screenheight() - 120)
            height = min(height, limit)
            x = self.app.root.winfo_rootx() + (self.app.root.winfo_width() - width) // 2
            y = self.app.root.winfo_rooty() + (self.app.root.winfo_height() - height) // 3
            self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    def _on_zoom(self, value):
        try:
            zoom = float(value)
        except (tk.TclError, ValueError):
            zoom = 1.0
        self.zoom_label.configure(text="关闭" if zoom <= 1.005 else f"×{zoom:.2f}")

    def _browse(self):
        folder = filedialog.askdirectory(
            title="选择放快捷方式的文件夹",
            initialdir=self.folder_var.get() or os.path.expanduser("~"),
            parent=self,
        )
        if folder:
            self.folder_var.set(os.path.normpath(folder))

    def _open_folder(self):
        folder = self.folder_var.get()
        if os.path.isdir(folder):
            os.startfile(folder)

    def _open_config(self):
        folder = cfgmod.app_dir()
        try:
            os.startfile(folder)
        except OSError:
            self.hint.configure(text=f"打不开配置目录：{folder}")

    def _make_shortcut(self):
        try:
            from . import shortcut as shortcutmod
            ok, info = shortcutmod.create_start_menu_shortcut()
        except Exception as exc:  # 兜底，别让设置窗口挂掉
            ok, info = False, str(exc)
        if ok:
            self.hint.configure(text=f"已创建：{info}")
            self.app.toast("已创建开始菜单快捷方式，可以从那里固定到任务栏")
        else:
            self.hint.configure(text=f"创建失败：{info}")

    def _restore_hidden(self):
        self.cfg["hidden"] = []
        self.cfg.save()
        self.destroy()
        self.app.apply_settings()
        self.app.toast("已恢复所有隐藏的快捷方式")

    # -- 壁纸 ---------------------------------------------------------- #
    def _pick_wallpaper(self):
        current = str(self.cfg["wallpaper"] or "")
        folder = os.path.dirname(current) if current else os.path.expanduser("~")
        path = filedialog.askopenfilename(
            title="选择壁纸图片",
            initialdir=folder if os.path.isdir(folder) else os.path.expanduser("~"),
            filetypes=[("图片", "*.jpg *.jpeg *.png *.bmp *.gif *.tif *.tiff *.webp"),
                       ("所有文件", "*.*")],
            parent=self,
        )
        if not path:
            return
        try:
            wic.size(path)
        except (OSError, ValueError) as exc:
            self.hint.configure(text=f"这张图片读不出来：{exc}")
            return
        self.cfg["wallpaper"] = os.path.normpath(path)
        self._sync_wall_label()
        self.preview_wallpaper()

    def _clear_wallpaper(self):
        self.cfg["wallpaper"] = ""
        self._sync_wall_label()
        self.preview_wallpaper()

    def _sync_wall_label(self):
        path = str(self.cfg["wallpaper"] or "")
        if path and os.path.isfile(path):
            try:
                width, height = wic.size(path)
                text = f"{os.path.basename(path)}  {width}×{height}"
            except (OSError, ValueError):
                text = os.path.basename(path)
        else:
            text = "未设置（用主题背景色）"
        self.wall_label.configure(text=text)

    def _on_dim(self, value):
        try:
            dim = float(value)
        except (tk.TclError, ValueError):
            dim = 0.0
        self.cfg["wallpaper_dim"] = round(dim, 2)
        self.dim_label.configure(text=f"{int(round(dim * 100))}%")
        self._defer_preview()

    def _on_blur(self, value):
        try:
            blur = float(value)
        except (tk.TclError, ValueError):
            blur = 0.5
        self.cfg["wallpaper_blur"] = round(blur, 2)
        self.blur_label.configure(text=f"{int(round(blur * 100))}%")
        self._defer_preview()

    def _defer_preview(self):
        if getattr(self, "_preview_job", None) is not None:
            try:
                self.after_cancel(self._preview_job)
            except (tk.TclError, ValueError):
                pass
        self._preview_job = self.after(260, self._do_preview)

    def _do_preview(self):
        self._preview_job = None
        self.preview_wallpaper()

    def preview_wallpaper(self):
        """设置窗口里改壁纸时，主窗口立即重绘。"""
        self.app.apply_background()

    # -- 字体 ---------------------------------------------------------- #
    def _on_font(self, value):
        try:
            scale = float(value)
        except (tk.TclError, ValueError):
            scale = 1.0
        self.cfg["font_scale"] = round(scale, 2)
        self.font_label.configure(text=f"{int(round(scale * 100))}%")
        self.app.apply_fonts()

    def _pick_color(self):
        initial = self.cfg["font_color"] or self.palette["text"]
        rgb, hex_color = colorchooser.askcolor(color=initial, title="选择文字颜色",
                                               parent=self)
        if not hex_color:
            return
        self.cfg["font_color"] = hex_color
        self._sync_swatch()
        self.app.apply_text_style()

    def _auto_color(self):
        self.cfg["font_color"] = ""
        self._sync_swatch()
        self.app.apply_text_style()

    def _family_text(self):
        family = str(self.cfg["font_family"] or "").strip()
        return family or "默认（自动）"

    def _pick_font(self):
        dialog = FontPickerDialog(self.app, str(self.cfg["font_family"] or ""))
        self.wait_window(dialog)
        if dialog.result is None:
            return
        self.cfg["font_family"] = dialog.result
        self.family_btn.set_text(self._family_text())
        self.app.apply_fonts()

    def _sync_swatch(self):
        color = str(self.cfg["font_color"] or "")
        self.color_swatch.delete("all")
        if _is_color(color):
            fill = color
            self.color_swatch.create_rectangle(1, 1, 43, 19, outline=self.palette["border"],
                                               fill=fill, width=1)
        else:
            px = 3
            for row in range(0, 20, px):
                for col in range(0, 44, px):
                    shade = self.palette["card"] if (row // px + col // px) % 2 else self.palette["card_hover"]
                    self.color_swatch.create_rectangle(col, row, col + px, row + px,
                                                       outline=shade, fill=shade)
            self.color_swatch.create_rectangle(1, 1, 43, 19, outline=self.palette["border"])
        self.color_swatch.configure(bg=self.palette["bg"])

    def _save(self):
        folder = self.folder_var.get().strip().strip('"')
        if not folder or not os.path.isdir(folder):
            self.hint.configure(text="文件夹不存在，请重新选择。")
            return
        self.cfg["folder"] = os.path.normpath(folder)
        self.cfg["recursive"] = bool(self.recursive_var.get())
        self.cfg["single_click"] = bool(self.single_var.get())
        self.cfg["minimize_on_launch"] = bool(self.minimize_var.get())
        self.cfg["scan_programs"] = bool(self.programs_var.get())
        want_autostart = bool(self.autostart_var.get())
        if want_autostart != autostart.is_enabled():
            ok, message = autostart.set_enabled(want_autostart)
            if not ok:
                self.hint.configure(text=message)
                state = autostart.is_enabled()
                self.autostart_var.set(state)
                self._boxes["autostart"].set(state)
                return
        self.cfg["theme"] = self.theme_var.get()
        self.cfg["sort"] = self.sort_var.get()
        try:
            self.cfg["hover_zoom"] = round(float(self.zoom_slider.get()), 2)
        except (tk.TclError, ValueError):
            self.cfg["hover_zoom"] = 1.15
        try:
            self.cfg["font_scale"] = round(float(self.font_slider.get()), 2)
        except (tk.TclError, ValueError):
            self.cfg["font_scale"] = 1.0
        try:
            self.cfg["wallpaper_dim"] = round(float(self.dim_slider.get()), 2)
        except (tk.TclError, ValueError):
            self.cfg["wallpaper_dim"] = 0.25
        try:
            self.cfg["wallpaper_blur"] = round(float(self.blur_slider.get()), 2)
        except (tk.TclError, ValueError):
            self.cfg["wallpaper_blur"] = 0.5
        color = str(self.cfg["font_color"] or "")
        self.cfg["font_color"] = color if _is_color(color) else ""
        self.cfg.save()
        self.destroy()
        self.app.apply_settings()


class TextDialog(tk.Toplevel):
    """轻量输入框（用于重命名）。"""

    def __init__(self, app: "LauncherApp", title: str, initial: str, hint: str = ""):
        super().__init__(app.root)
        self.app = app
        self.palette = app.palette
        self.p, self.f = self.palette, app.fonts
        self.result: str | None = None
        self.title(title)
        self.configure(bg=self.palette["panel"])
        self.resizable(False, False)
        self.transient(app.root)

        wrap = tk.Frame(self, bg=self.palette["panel"])
        wrap.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(wrap, text=title, bg=self.palette["panel"], fg=self.palette["text"],
                 font=(self.f["title"][0], 11, "bold"), anchor="w").pack(fill="x")
        if hint:
            tk.Label(wrap, text=hint, bg=self.palette["panel"], fg=self.palette["text_mute"],
                     font=self.f["small"], anchor="w", justify="left",
                     wraplength=380).pack(fill="x", pady=(4, 0))

        border = tk.Frame(wrap, bg=self.palette["border"])
        border.pack(fill="x", pady=(10, 0))
        self.var = tk.StringVar(value=initial)
        entry = tk.Entry(border, textvariable=self.var, bd=0, relief="flat",
                         bg=self.palette["card"], fg=self.palette["text"],
                         insertbackground=self.palette["text"], font=self.f["body"])
        entry.pack(fill="x", padx=1, pady=1, ipady=5, ipadx=6)
        entry.focus_set()
        entry.select_range(0, "end")
        entry.bind("<Return>", lambda e: self._ok())
        entry.bind("<Escape>", lambda e: self.destroy())

        btns = tk.Frame(wrap, bg=self.palette["panel"])
        btns.pack(fill="x", pady=(14, 0))
        FlatButton(btns, "确定", command=self._ok, palette=self.p,
                   font=self.f["body"], kind="primary", padx=18, pady=5).pack(side="right")
        FlatButton(btns, "取消", command=self.destroy, palette=self.p,
                   font=self.f["body"], padx=14, pady=5).pack(side="right", padx=(0, 8))

        self.grab_set()
        self.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_width()) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _ok(self):
        self.result = self.var.get().strip()
        self.destroy()


class FontPickerDialog(tk.Toplevel):
    """挑一个全局字体。"""

    def __init__(self, app: "LauncherApp", current: str = ""):
        super().__init__(app.root)
        self.app = app
        self.palette = app.palette
        self.p, self.f = self.palette, app.fonts
        self.result: str | None = None
        self.title("选择字体")
        self.configure(bg=self.palette["panel"])
        self.resizable(False, False)
        self.transient(app.root)

        wrap = tk.Frame(self, bg=self.palette["panel"])
        wrap.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(wrap, text="全局字体", bg=self.palette["panel"],
                 fg=self.palette["text"], font=(self.f["title"][0], 11, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(wrap, text="选中后界面所有文字都用这个字体显示",
                 bg=self.palette["panel"], fg=self.palette["text_mute"],
                 font=self.f["small"], anchor="w").pack(fill="x", pady=(2, 8))

        body = tk.Frame(wrap, bg=self.palette["border"])
        body.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(
            body, bg=self.palette["card"], fg=self.palette["text"],
            selectbackground=self.palette["accent_soft"],
            selectforeground=self.palette["accent"],
            bd=0, relief="flat", highlightthickness=0, activestyle="none",
            font=self.f["body"], height=14, width=34, exportselection=False)
        sb = tk.Scrollbar(body, orient="vertical", command=self.listbox.yview,
                          width=10, bd=0, relief="flat",
                          troughcolor=self.palette["panel"],
                          bg=self.palette["scroll"], highlightthickness=0)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True, padx=1, pady=1)
        sb.pack(side="right", fill="y", padx=(0, 1), pady=1)

        families = sorted((f for f in tkfont.families(app.root)
                           if not f.startswith("@")), key=lambda s: s.lower())
        self.families = [""] + families
        for name in self.families:
            self.listbox.insert("end", name or "默认（自动选择）")
        try:
            index = self.families.index(current)
        except ValueError:
            index = 0
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(index)
        self.listbox.activate(index)
        self.listbox.yview_moveto(0)
        self.listbox.see(index)
        self.listbox.bind("<Double-Button-1>", lambda e: self._ok())
        self.listbox.bind("<Return>", lambda e: self._ok())
        self.listbox.bind("<Escape>", lambda e: self.destroy())

        btns = tk.Frame(wrap, bg=self.palette["panel"])
        btns.pack(fill="x", pady=(12, 0))
        FlatButton(btns, "确定", command=self._ok, palette=self.p,
                   font=self.f["body"], kind="primary", padx=18,
                   pady=5).pack(side="right")
        FlatButton(btns, "取消", command=self.destroy, palette=self.p,
                   font=self.f["body"], padx=14, pady=5).pack(
            side="right", padx=(0, 8))

        self.grab_set()
        self.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_width()) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _ok(self):
        sel = self.listbox.curselection()
        self.result = self.families[sel[0]] if sel else ""
        self.destroy()


class IconPickerDialog(tk.Toplevel):
    """给某个快捷方式挑图标：可以来自 .ico / .exe / .dll / .png。"""

    MAX_ICONS = 120

    def __init__(self, app: "LauncherApp", entry: scanning.AppEntry):
        super().__init__(app.root)
        from . import icons as iconsmod

        self.app = app
        self.entry = entry
        self.palette = app.palette
        self.p, self.f = self.palette, app.fonts
        self.result: tuple[str, int, bool] | None = None
        self._icons = iconsmod
        self._images: list = []
        self._tiles: list[dict] = []
        self.selected = -1

        spec = app.cfg.icon_spec(entry.path) or {}
        self.file = spec.get("file") or self._initial_file()
        self.index = int(spec.get("index") or 0)

        self.title("更换图标")
        self.configure(bg=self.palette["panel"])
        self.transient(app.root)
        self.resizable(True, True)
        self.minsize(520, 420)

        self._build()
        self._reload_tiles()
        self.grab_set()

        self.update_idletasks()
        try:
            width, height = 600, 470
            x = app.root.winfo_rootx() + (app.root.winfo_width() - width) // 2
            y = app.root.winfo_rooty() + (app.root.winfo_height() - height) // 3
            self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ #
    def _initial_file(self) -> str:
        entry = self.entry
        if entry.icon_location:
            path = entry.icon_location.strip('"').split(",")[0]
            if os.path.isfile(path):
                return path
            if os.path.isfile(path + ".ico"):
                return path + ".ico"
        if entry.target and os.path.isfile(entry.target):
            return entry.target
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        candidate = os.path.join(system_root, "System32", "imageres.dll")
        return candidate if os.path.isfile(candidate) else ""

    def _build(self):
        p, f = self.p, self.f
        wrap = tk.Frame(self, bg=p["panel"])
        wrap.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(wrap, text=f"更换「{self.entry.display_name}」的图标",
                 bg=p["panel"], fg=p["text"],
                 font=(f["title"][0], 12, "bold"), anchor="w").pack(fill="x")
        tk.Label(wrap, text="选一个图标文件（.ico / .exe / .dll / .png），或直接点下面的图标",
                 bg=p["panel"], fg=p["text_mute"], font=f["small"],
                 anchor="w").pack(fill="x", pady=(4, 0))

        row = tk.Frame(wrap, bg=p["border"])
        row.pack(fill="x", pady=(10, 0))
        self.file_var = tk.StringVar(value=self.file)
        entry = tk.Entry(row, textvariable=self.file_var, bd=0, relief="flat",
                         bg=p["card"], fg=p["text"], insertbackground=p["text"],
                         font=f["small"])
        entry.pack(side="left", fill="x", expand=True, padx=(1, 0), pady=1, ipady=4)
        entry.configure(highlightthickness=0)
        entry.bind("<Return>", lambda e: self._reload_tiles())
        FlatButton(row, "系统图标库", command=self._use_system_icons, palette=p,
                   font=f["body"], padx=8, pady=4).pack(side="right", padx=(0, 1), pady=1)
        FlatButton(row, "浏览…", command=self._browse, palette=p, font=f["body"],
                   padx=10, pady=4).pack(side="right", padx=1, pady=1)

        # 图标网格
        grid_wrap = tk.Frame(wrap, bg=p["border"])
        grid_wrap.pack(fill="both", expand=True, pady=(12, 0))
        self.canvas = tk.Canvas(grid_wrap, bg=p["panel"], highlightthickness=0, bd=0)
        self.scrollbar = tk.Scrollbar(grid_wrap, orient="vertical",
                                      command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True, padx=1, pady=1)
        self.inner = tk.Frame(self.canvas, bg=p["panel"])
        self._inner_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._inner_id, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

        self.hint = tk.Label(wrap, text="", bg=p["panel"], fg=p["text_mute"],
                             font=f["small"], anchor="w")
        self.hint.pack(fill="x", pady=(8, 0))

        footer = tk.Frame(wrap, bg=p["panel"])
        footer.pack(fill="x", pady=(10, 0))
        FlatButton(footer, "恢复默认", command=self._reset, palette=p,
                   font=f["body"], padx=10, pady=5).pack(side="left")
        FlatButton(footer, "确定", command=self._ok, palette=p, font=f["body"],
                   kind="primary", padx=20, pady=5).pack(side="right")
        FlatButton(footer, "取消", command=self.destroy, palette=p, font=f["body"],
                   padx=14, pady=5).pack(side="right", padx=(0, 8))

        entry_is_lnk = self.entry.ext == ".lnk"
        self.write_var = tk.BooleanVar(value=entry_is_lnk)
        self.write_box = CheckBox(
            footer, p, f["small"], "同时写进快捷方式本身", entry_is_lnk,
            command=lambda value: self.write_var.set(value),
        )
        if entry_is_lnk:
            self.write_box.pack(side="left", padx=(12, 0))

        self.bind("<Escape>", lambda e: self.destroy())

    # ------------------------------------------------------------------ #
    def _on_wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def _browse(self):
        initial = os.path.dirname(self.file) if self.file else os.path.expanduser("~")
        path = filedialog.askopenfilename(
            title="选择图标来源",
            initialdir=initial or os.path.expanduser("~"),
            filetypes=[
                ("图标 / 程序文件", "*.ico;*.exe;*.dll;*.png"),
                ("图标文件", "*.ico"),
                ("程序文件", "*.exe"),
                ("图片", "*.png"),
                ("所有文件", "*.*"),
            ],
            parent=self,
        )
        if path:
            self.file = os.path.normpath(path)
            self.file_var.set(self.file)
            self._reload_tiles()

    def _use_system_icons(self):
        path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                            "System32", "imageres.dll")
        if not os.path.isfile(path):
            self.hint.configure(text="系统图标库不可用", fg=self.palette["danger"])
            return
        self.file = path
        self.file_var.set(path)
        self._reload_tiles()

    def _reload_tiles(self):
        path = self.file_var.get().strip().strip('"')
        if path and not os.path.isfile(path):
            self.hint.configure(text="找不到这个文件，换一个试试", fg=self.palette["danger"])
            return
        self.file = path
        for child in self.inner.winfo_children():
            child.destroy()
        self._tiles.clear()
        self._images.clear()
        self.selected = -1

        if not path:
            self.hint.configure(text="还没有选择图标文件", fg=self.palette["text_mute"])
            return

        is_png = path.lower().endswith(".png")
        count = 1 if is_png else self._icons.count_icons(path)
        count = min(count, self.MAX_ICONS)
        if count <= 0:
            self.hint.configure(text="这个文件里没有可用图标", fg=self.palette["danger"])
            return

        cols = 6
        for index in range(count):
            png = self._icons.get_icon_png_at(path, index)
            image = _load_image(self.app.root, png) if png else None
            if image is None:
                continue
            self._images.append(image)
            cell = tk.Canvas(
                self.inner, width=ICON + 20, height=ICON + 20, bd=0,
                bg=self.palette["card"], highlightthickness=2,
                highlightbackground=self.palette["card"], highlightcolor=self.palette["accent"],
                cursor="hand2",
            )
            self._draw_checker(cell)
            cell.create_image((ICON + 20) // 2, (ICON + 20) // 2, image=image)
            cell.grid(row=len(self._tiles) // cols, column=len(self._tiles) % cols,
                      padx=6, pady=6, ipadx=10, ipady=10)
            cell.bind("<Button-1>", lambda e, i=index: self._select(i))
            cell.bind("<Double-Button-1>", lambda e, i=index: (self._select(i), self._ok()))
            self._tiles.append({"widget": cell, "index": index})

        if not self._tiles:
            self.hint.configure(text="图标读取失败", fg=self.palette["danger"])
            return

        self.hint.configure(
            text=f"共 {len(self._tiles)} 个图标可选 · 双击直接确定",
            fg=self.palette["text_mute"],
        )
        default = next((t for t in self._tiles if t["index"] == self.index), self._tiles[0])
        self._select(default["index"])

    def _draw_checker(self, canvas):
        size = ICON + 20
        step = size // 4
        a = self.p.get("checker_a", "#ffffff")
        b = self.p.get("checker_b", "#e8ebf2")
        for row in range(0, size, step):
            for col in range(0, size, step):
                fill = a if ((row // step) + (col // step)) % 2 == 0 else b
                canvas.create_rectangle(col, row, col + step, row + step,
                                        fill=fill, outline="")

    def _select(self, index: int):
        self.selected = index
        self.index = index
        for tile in self._tiles:
            active = tile["index"] == index
            tile["widget"].configure(
                highlightbackground=self.palette["accent"] if active else self.palette["card"],
                bg=self.palette["card_sel"] if active else self.palette["card"],
            )

    def _reset(self):
        self.result = ("", 0, bool(self.write_var.get()))
        self.destroy()

    def _ok(self):
        if not self.file:
            self.hint.configure(text="先选一个图标文件", fg=self.palette["danger"])
            return
        self.result = (self.file, int(self.index), bool(self.write_var.get()))
        self.destroy()


# --------------------------------------------------------------------------- #
# 主程序
# --------------------------------------------------------------------------- #

class GlassMenu(tk.Toplevel):
    """自绘的玻璃右键菜单：原生 tk.Menu 没法透明，这里整块都是 Canvas。"""

    ROW_H = 30
    SEP_H = 9
    PAD_X = 14
    PAD_Y = 8
    KEY = "#010203"          # 透明色键：窗口四角打成这个色 → 真正圆角

    def __init__(self, app, items, x_root: int, y_root: int):
        super().__init__(app.root)
        self.app = app
        self.palette = app.palette
        self.items = items
        self.result = None
        self._hover = None
        self._font = tkfont.Font(font=app.fonts["body"])
        self._tint = self.palette["panel"]
        self._photo = None
        self._rows: list[dict] = []
        self._mw = 160
        self._mh = 60
        self.overrideredirect(True)
        try:
            self.attributes("-topmost", True)
            self.attributes("-transparentcolor", self.KEY)
        except tk.TclError:
            pass
        self.configure(bg=self.KEY)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=self.KEY)
        self.canvas.pack(fill="both", expand=True)
        self._measure()
        self._place(x_root, y_root)
        self._paint()
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", lambda e: self._close())
        self.canvas.bind("<Button-4>", lambda e: "break")
        self.canvas.bind("<Button-5>", lambda e: "break")
        self.bind("<Escape>", lambda e: self._close())
        self.bind("<FocusOut>", lambda e: self._close())
        self.focus_force()
        self._opened_at = time.time()
        self._watch_job = self.after(40, self._watch_outside)

    # ---- 布局 -------------------------------------------------------- #
    def _visible_rows(self) -> list[dict]:
        rows: list[dict] = []
        for item in self.items:
            rows.append(item)
            if item.get("kind") == "item" and item.get("open") and item.get("expand"):
                for child in item["expand"]:
                    rows.append(child)
        return rows

    def _measure(self):
        rows = self._visible_rows()
        self._rows = rows
        text_w = 0
        for row in rows:
            if row.get("kind") == "sep":
                continue
            label = row.get("label", "")
            text_w = max(text_w, self._font.measure(label))
        width = max(150, min(430, int(text_w) + self.PAD_X * 2 + 40))
        height = self.PAD_Y * 2 + sum(
            self.SEP_H if row.get("kind") == "sep" else self.ROW_H for row in rows
        )
        self._mw, self._mh = int(width), int(height)
        self.canvas.configure(width=self._mw, height=self._mh)
        self.geometry(f"{self._mw}x{self._mh}")

    def _place(self, x_root: int, y_root: int):
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = min(x_root, screen_w - self._mw - 8)
        y = min(y_root, screen_h - self._mh - 48)
        x = max(8, x)
        y = max(8, y)
        self._x, self._y = int(x), int(y)
        self.geometry(f"{self._mw}x{self._mh}+{self._x}+{self._y}")

    # ---- 绘制 -------------------------------------------------------- #
    def _glass(self):
        """取菜单所在位置的模糊壁纸切片，取不到就退回纯色。"""
        source = self.app._glass_source()
        if source is None:
            self._photo = None
            self._tint = self.palette["panel"]
            return
        sw, sh, rgba = source
        try:
            ox = self._x - self.app.root.winfo_rootx()
            oy = self._y - self.app.root.winfo_rooty()
        except tk.TclError:
            ox = oy = 0
        # 菜单可能有一部分落在窗口外：把取样原点夹回窗口内，保证总能取到整块玻璃
        ox = min(max(0, ox), max(0, sw - self._mw))
        oy = min(max(0, oy), max(0, sh - self._mh))
        w = min(self._mw, max(1, sw - ox))
        h = min(self._mh, max(1, sh - oy))
        crop = bytearray(w * h * 4)
        for row in range(h):
            src = ((oy + row) * sw + ox) * 4
            dst = row * w * 4
            crop[dst:dst + w * 4] = rgba[src:src + w * 4]
        total_r = total_g = total_b = 0
        count = 0
        for index in range(0, len(crop) - 3, 4 * 97):
            total_r += crop[index]
            total_g += crop[index + 1]
            total_b += crop[index + 2]
            count += 1
        count = max(1, count)
        self._tint = "#%02x%02x%02x" % (total_r // count, total_g // count,
                                        total_b // count)
        if (w, h) == (self._mw, self._mh):
            self._photo = _rgba_photo(self.app.root, w, h, bytes(crop))
        else:
            self._photo = None

    def _paint(self):
        c = self.canvas
        c.delete("all")
        self._glass()
        tint = self._tint
        light = _luminance(tint) > 0.45
        fg = "#14171d" if light else "#f7f9fc"
        muted = _blend(fg, tint, 0.62)
        radius = 10

        if self._photo is not None:
            c.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            c.create_rectangle(0, 0, self._mw, self._mh, fill=tint, outline="")
        self._round_corners(radius)
        _round_rect(c, 1, 1, self._mw - 1, self._mh - 1, radius,
                    fill="", outline=_blend(tint, "#ffffff", 0.55), width=1)

        y = self.PAD_Y
        for row in self._rows:
            if row.get("kind") == "sep":
                line_y = y + self.SEP_H / 2
                c.create_line(self.PAD_X, line_y, self._mw - self.PAD_X, line_y,
                              fill=_blend(fg, tint, 0.78))
                y += self.SEP_H
                continue
            enabled = row.get("enabled", True)
            if self._hover == row:
                _round_rect(c, 5, y + 1, self._mw - 5, y + self.ROW_H - 1, 7,
                            fill=_blend(tint, self.palette["accent"], 0.72))
            color = fg if enabled else muted
            text_x = self.PAD_X
            if row.get("checked"):
                c.create_text(text_x, y + self.ROW_H / 2, text="●", anchor="w",
                              fill=self.palette["accent"] if enabled else muted,
                              font=self._font)
            c.create_text(text_x + 14, y + self.ROW_H / 2, text=row.get("label", ""),
                          anchor="w", fill=color, font=self._font)
            if row.get("expand") is not None:
                arrow = "▾" if row.get("open") else "▸"
                c.create_text(self._mw - self.PAD_X, y + self.ROW_H / 2, text=arrow,
                              anchor="e", fill=muted, font=self._font)
            y += self.ROW_H

    def _round_corners(self, radius: float):
        """四角用透明色键挖掉，窗口才真正是圆角。"""
        c = self.canvas
        r = radius
        w, h = self._mw, self._mh
        specs = (
            (0, 0, 1, 1, 180.0),
            (w, 0, -1, 1, 270.0),
            (w, h, -1, -1, 0.0),
            (0, h, 1, -1, 90.0),
        )
        for cx, cy, dx, dy, base in specs:
            ox, oy = cx + dx * r, cy + dy * r
            pts = [cx, cy]
            for step in range(9):
                angle = math.radians(base + step * 90.0 / 8.0)
                pts.extend((ox + math.cos(angle) * r, oy + math.sin(angle) * r))
            c.create_polygon(pts, fill=self.KEY, outline=self.KEY)

    # ---- 交互 -------------------------------------------------------- #
    def _row_at(self, y: float):
        cursor = self.PAD_Y
        for row in self._rows:
            height = self.SEP_H if row.get("kind") == "sep" else self.ROW_H
            if cursor <= y < cursor + height:
                return row if row.get("kind") != "sep" else None
            cursor += height
        return None

    def _set_hover(self, row):
        if self._hover is row:
            return
        self._hover = row
        self._paint()

    def _on_motion(self, event):
        self._set_hover(self._row_at(event.y))

    def _on_click(self, event):
        row = self._row_at(event.y)
        if row is None:
            self._close()
            return
        if not row.get("enabled", True):
            return
        if row.get("expand") is not None:
            row["open"] = not row.get("open")
            self._measure()
            self._paint()
            return
        command = row.get("command")
        self.result = command
        self._close()

    # ---- 点外面就取消 ------------------------------------------------ #
    def _cursor(self):
        point = _POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return int(point.x), int(point.y)

    def _inside(self, x: int, y: int) -> bool:
        try:
            left = self.winfo_rootx()
            top = self.winfo_rooty()
        except tk.TclError:
            return False
        return left <= x < left + self._mw and top <= y < top + self._mh

    def _watch_outside(self):
        self._watch_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if time.time() - self._opened_at < 0.12:
            self._watch_job = self.after(40, self._watch_outside)
            return
        try:
            down = bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
            right = bool(ctypes.windll.user32.GetAsyncKeyState(0x02) & 0x8000)
        except OSError:
            down = right = False
        if down or right:
            x, y = self._cursor()
            if not self._inside(x, y):
                self._close()
                return
        self._watch_job = self.after(40, self._watch_outside)

    def _close(self):
        job = getattr(self, "_watch_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            self._watch_job = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


class LauncherApp:
    def __init__(self):
        self.cfg = cfgmod.Config()
        self.palette = theme.get(self.cfg["theme"])
        self._apply_text_color()
        self.root = tk.Tk()
        self.root.title(cfgmod.APP_NAME)
        self.root.withdraw()
        try:
            icon_path = appicon.ensure_icon()
            if icon_path:
                self.root.iconbitmap(default=icon_path)
        except tk.TclError:
            pass
        self.root.configure(bg=self.palette["bg"])
        self.root.minsize(720, 480)

        self.entries: list[scanning.AppEntry] = []
        self.by_key: dict[str, scanning.AppEntry] = {}
        self.visible: list[scanning.AppEntry] = []
        self.tiles: list[Tile] = []
        self.selected_index = -1
        self.filter_mode = "all"
        self.query = ""
        self._images: dict[str, tk.PhotoImage] = {}
        self._scan_gen = 0
        self._scanning = False
        self._pending = False
        self._last_sig = None
        self._cols = 1
        self._queue: queue.Queue = queue.Queue()
        self._search_job = None
        self._toast_widget = None
        self._last_scan_time = ""
        self._drag_tile = None
        self._drag_ghost = None
        self._drop_target = None
        self._drop_all = False
        self._tile_items: list[int] = []
        self._wp_cache: dict = {}
        self._wp_item = None
        self._wp_photo = None
        self._wp_rgba = None
        self._wp_fix_job = None
        self._head_rgba = None
        self._sbar_hover = False
        self._sbar_drag = None
        self._scroll = 0
        self._content_h = 0
        self._empty_items: list[int] = []
        self._glass_key = None
        self._glass_rgba = None
        self._glass_job = None

        self._fonts()
        self._restore_geometry()
        self._build_ui()
        self._bind_keys()
        self.root.after(50, self.reload)
        self.root.after(60, self._poll_queue)
        self.root.after(1500, self._watch)
        self.root.after(260, self._do_glass)
        self.root.bind("<Configure>", self._on_root_configure)
        # 先设图标 / 登记任务栏，再显示窗口：任务栏按钮是在窗口映射时创建的，
        # 之后再改图标它未必会重画，表现就是按钮一直是 python 的图标。
        self._apply_window_icon()
        self.root.deiconify()
        self.root.after(150, self._apply_window_icon)
        self.root.after(1200, self._apply_window_icon)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    def _apply_window_icon(self):
        """任务栏 / Alt-Tab 用我们自己的图标（Tk 的 iconbitmap 只设了小图）。"""
        try:
            appicon.set_window_icon(self.root)
        except Exception:
            pass
        try:
            taskbarmod.register(self.root)
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # 初始化
    # ------------------------------------------------------------------ #
    def _fonts(self):
        families = set(tkfont.families(self.root))
        family = "Microsoft YaHei UI"
        for candidate in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Arial"):
            if candidate in families:
                family = candidate
                break
        wanted = str(self.cfg["font_family"] or "").strip()
        if wanted and wanted in families:
            family = wanted
        try:
            scale = float(self.cfg["font_scale"] or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
        scale = max(0.8, min(1.6, scale))

        def size(base: int) -> int:
            return max(7, int(round(base * scale)))

        self.fonts = {
            "family": family,
            "title": (family, size(13), "bold"),
            "body": (family, size(10)),
            "small": (family, size(9)),
            "tile": (family, size(9)),
            "tiny": (family, size(8)),
        }

    def _restore_geometry(self):
        win = self.cfg["window"] or {}
        width = int(win.get("width") or 1080)
        height = int(win.get("height") or 720)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(width, screen_w - 80)
        height = min(height, screen_h - 120)
        x, y = win.get("x"), win.get("y")
        if x is None or y is None:
            x = (screen_w - width) // 2
            y = max(0, (screen_h - height) // 2 - 20)
        x = max(0, min(int(x), screen_w - width))
        y = max(0, min(int(y), screen_h - height))
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        if win.get("zoomed"):
            try:
                self.root.state("zoomed")
            except tk.TclError:
                pass

    def _draw_brand(self, parent, size: int = 34):
        """左上角的品牌图标：四角圆润、边缘抗锯齿。"""
        p = self.palette
        photo = _brand_photo(self.root, size, p["panel"])
        label = tk.Label(parent, image=photo, bg=p["panel"], bd=0,
                         highlightthickness=0)
        label.image = photo
        label.pack(side="left")
        return label

    def _build_ui(self):
        p, f = self.palette, self.fonts
        self.root.configure(bg=p["bg"])

        # ---------------- 顶部：一条玻璃带（整块画布，只有输入框是真控件） ----------------
        self._head_hits: list[tuple[str, float, float, float, float]] = []
        self._head_hover = ""
        self._head_fg = p["text"]
        self._head_tint = p["panel"]
        self.head_row_h = [64, 44, 40]
        self.head = tk.Canvas(self.root, height=sum(self.head_row_h),
                              bg=p["panel"], highlightthickness=0, bd=0)
        self.head.pack(side="top", fill="x")
        self._head_glass = None

        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(
            self.head, textvariable=self.search_var, bd=0, relief="flat",
            bg=p["field"] if "field" in p else p["card"], fg=p["text"],
            insertbackground=p["text"], font=f["body"], highlightthickness=0,
        )
        self._search_id = self.head.create_window(0, 0, window=self.search_entry,
                                                  anchor="w", height=22)
        self.search_var.trace_add("write", lambda *a: self._on_type())
        self.search_entry.bind("<FocusIn>", lambda e: self._paint_header())
        self.search_entry.bind("<FocusOut>", lambda e: self._paint_header())
        self.head.bind("<Button-1>", self._head_click)
        self.head.bind("<Button-3>", self._head_right_click)
        self.head.bind("<Motion>", self._head_motion)
        self.head.bind("<Leave>", lambda e: self._set_head_hover(""))
        self.head.bind("<Configure>", lambda e: self._paint_header())

        # ---------------- 内容区 ----------------
        main = tk.Frame(self.root, bg=p["bg"])
        main.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(main, bg=p["bg"], highlightthickness=0, bd=0)
        self.scrollbar = None
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<ButtonPress-1>", self._sbar_press)
        self.canvas.bind("<B1-Motion>", self._sbar_motion)
        self.canvas.bind("<ButtonRelease-1>", self._sbar_release)
        self.canvas.bind("<Motion>", self._sbar_motion_hover)
        self.canvas.bind("<Leave>", lambda e: self._set_sbar_hover(False))

        # ---------------- 状态栏（同样是玻璃带） ----------------
        self.status = tk.Canvas(self.root, height=32, bg=p["panel_alt"],
                                highlightthickness=0, bd=0)
        self.status.pack(side="bottom", fill="x")
        self._status_left_id = self.status.create_text(
            24, 16, anchor="w", text="", font=f["small"], fill=p["text_mute"])
        self._status_hint_id = self.status.create_text(
            24, 16, anchor="e", text="双击启动 · 右键更多 · F5 刷新",
            font=f["small"], fill=p["text_mute"])
        self._status_glass = None
        self._status_tint = p["panel_alt"]
        self.status.bind("<Configure>", lambda e: self._paint_status())

        self._update_counts()

    # ------------------------------------------------------------------ #
    # 顶部玻璃带：整块画布自绘（唯一真控件是搜索输入框）
    # ------------------------------------------------------------------ #
    def _head_fonts(self):
        return (tkfont.Font(font=self.fonts["small"]),
                tkfont.Font(font=self.fonts["body"]),
                tkfont.Font(font=self.fonts["tiny"]))

    def _head_chip(self, x, y, w, h, text, tag, font, fill="", fg="",
                   outline="", width=1, radius=None):
        c = self.head
        r = radius if radius is not None else min(10, h / 2)
        _round_rect(c, x, y, x + w, y + h, r, fill, outline, width)
        c.create_text(x + w / 2, y + h / 2, text=text, font=font,
                      fill=fg or self._head_fg, tags=(tag,))
        self._head_hits.append((tag, x, y, x + w, y + h))
        return w

    def _paint_header(self):
        c = self.head
        if c is None:
            return
        width = max(1, c.winfo_width())
        if width <= 1:
            return
        small, body, tiny = self._head_fonts()
        p = self.palette
        line_body = body.metrics("linespace")
        line_small = small.metrics("linespace")
        r1 = max(58, line_body + 38)
        r2 = max(38, line_small + 20)
        r3 = max(36, line_small + 18)
        total = r1 + r2 + r3
        if int(c.cget("height")) != total:
            c.configure(height=total)
        self.head_row_h = [r1, r2, r3]

        c.delete("all")
        self._head_hits = []
        try:
            photo, tint = self._head_glass_photo(width, total)
        except Exception:
            photo, tint = None, self.palette["panel"]
        self._head_tint = tint
        self._head_fg = self._forced_text or (
            "#14171d" if _luminance(tint) > 0.45 else "#f4f7fb")
        if photo is not None:
            self._head_glass = photo
            c.create_image(0, 0, image=photo, anchor="nw")
            # 只在底部留一条很淡的内阴影做边界，不再画任何浅色线
            c.create_line(0, total - 1, width, total - 1,
                          fill=_blend(tint, "#000000", 0.86))
        else:
            c.create_rectangle(0, 0, width, total, fill=tint, outline="")

        hover_fill = _blend(tint, "#ffffff", 0.86)
        soft_line = _blend(tint, "#000000", 0.86)
        muted = _blend(self._head_fg, tint, 0.64)
        shadow = _blend(tint, "#ffffff" if _luminance(tint) < 0.55 else "#000000", 0.18)

        # --- 第一行：品牌 + 数量 + 搜索 + 操作 ---
        cy1 = r1 / 2
        brand = _brand_photo(self.root, 32, tint,
                             backdrop=getattr(self, "_head_rgba", None),
                             origin=(24, int(round(cy1)) - 16))
        self._head_brand = brand
        c.create_image(24, cy1, image=brand, anchor="w")
        summary = getattr(self, "_head_summary", "") or ""
        c.create_text(68, cy1, text=summary, font=body, fill=muted, anchor="w")

        actions = (("folder", "打开文件夹"), ("settings", "设置"), ("refresh", "刷新"))
        gap = 8
        aw = [small.measure(t) + 28 for _, t in actions]
        right = width - 24
        ax = right - sum(aw) - gap * (len(aw) - 1)

        field_x = 66 + body.measure(summary) + 26
        field_h = 36
        room = ax - gap - 14 - field_x
        field_w = room if room >= 80 else 80
        field_fill = _blend(tint, "#ffffff" if _luminance(tint) < 0.55 else "#000000", 0.86)
        fy = cy1 - field_h / 2
        _round_rect(c, field_x, fy, field_x + field_w, fy + field_h, 10,
                    field_fill, soft_line, 1)
        self._head_hits.append(("search", field_x, fy, field_x + field_w, fy + field_h))
        gx = field_x + 18
        c.create_oval(gx - 6, cy1 - 6, gx + 4, cy1 + 4, outline=muted, width=2,
                      tags=("search",))
        c.create_line(gx + 3, cy1 + 3, gx + 8, cy1 + 8, fill=muted, width=2,
                      tags=("search",))
        text_now = self.search_var.get()
        focused = self.root.focus_get() is self.search_entry
        if not text_now and not focused:
            c.create_text(field_x + 40, cy1, text="搜索程序（Ctrl+F）",
                          font=body, fill=muted, anchor="w", tags=("search",))
        if text_now:
            cx = field_x + field_w - 16
            c.create_text(cx, cy1, text="✕", font=small, fill=muted,
                          tags=("search_clear",))
            self._head_hits.append(("search_clear", cx - 10, cy1 - 10,
                                    cx + 10, cy1 + 10))
        # 输入框是画布里的 window item，delete("all") 会把它一起删掉，
        # 所以这里判断一下：还活着就挪位置，被删了就重新挂回去。
        entry_w = max(60, field_w - 68)
        try:
            alive = bool(c.type(self._search_id))
        except tk.TclError:
            alive = False
        if alive:
            c.coords(self._search_id, field_x + 40, cy1)
            c.itemconfigure(self._search_id, width=entry_w, height=22)
        else:
            self._search_id = c.create_window(
                field_x + 40, cy1, window=self.search_entry, anchor="w",
                height=22, width=entry_w)
        c.tag_raise(self._search_id)
        try:
            self.search_entry.configure(bg=field_fill, fg=self._head_fg,
                                        insertbackground=self._head_fg)
        except tk.TclError:
            pass

        for (key, text), w in zip(actions, aw):
            tag = f"act:{key}"
            fill = hover_fill if self._head_hover == tag else ""
            self._head_chip(ax, cy1 - 14, w, 28, text, tag, small,
                            fill=fill, fg=self._head_fg if fill else muted)
            ax += w + gap

        # --- 第二行：筛选胶囊 + 当前文件夹 ---
        cy2 = r1 + r2 / 2
        counts = getattr(self, "_head_counts", {}) or {}
        filters = (("all", "全部程序"), ("pin", "常用"), ("recent", "最近使用"))
        x = 24
        for key, label in filters:
            n = counts.get(key)
            text = f"{label} {n}" if n not in (None, "") else label
            w = small.measure(text) + 30
            tag = f"pill:{key}"
            if self.filter_mode == key:
                fill, fg = self.palette["accent_soft"], self.palette["accent"]
            elif self._head_hover == tag:
                fill, fg = hover_fill, self._head_fg
            else:
                fill, fg = "", muted
            self._head_chip(x, cy2 - 14, w, 28, text, tag, small,
                            fill=fill, fg=fg, outline="" if fill else soft_line)
            x += w + 8

        folder = _short_folder(self.cfg.folder)
        cw = 30 + small.measure(folder) + 12
        chip_x = width - 24 - cw
        chip_fill = hover_fill if self._head_hover == "chip" else ""
        _round_rect(c, chip_x, cy2 - 14, chip_x + cw, cy2 + 14, 10, chip_fill,
                    soft_line, 1)
        _folder_glyph(c, chip_x + 12, cy2 - 5, 12, muted)
        c.create_text(chip_x + 30, cy2, anchor="w", font=small, fill=muted,
                      text=folder, tags=("chip",))
        self._head_hits.append(("chip", chip_x, cy2 - 14, chip_x + cw, cy2 + 14))

        # --- 第三行：自定义分类 ---
        cy3 = r1 + r2 + r3 / 2
        add_text = "＋ 新建分类"
        add_w = small.measure(add_text) + 26
        self._head_chip(width - 24 - add_w, cy3 - 13, add_w, 26, add_text,
                        "catadd", small,
                        fill=hover_fill if self._head_hover == "catadd" else "",
                        fg=muted)
        cx = 24
        limit = width - 24 - add_w - 16
        cats = self.cfg.categories()
        if not cats:
            c.create_text(cx, cy3, anchor="w", font=tiny, fill=muted,
                          text="还没有分类：点「＋ 新建分类」，再把图标拖到分类上")
        for cat in cats:
            cid = cat["id"]
            n = counts.get(cid, 0)
            text = f"{cat.get('name') or cid} {n}"
            w = small.measure(text) + 26
            if cx + w > limit:
                c.create_text(cx, cy3, anchor="w", font=small, fill=muted,
                              text="…")
                break
            tag = f"cat:{cid}"
            if self._drop_target == cid:
                fill, fg, outline, lw = self.palette["accent_soft"], self.palette["accent"], self.palette["accent"], 2
            elif self.filter_mode == tag:
                fill, fg, outline, lw = self.palette["accent_soft"], self.palette["accent"], soft_line, 1
            elif self._head_hover == tag:
                fill, fg, outline, lw = hover_fill, self._head_fg, soft_line, 1
            else:
                fill, fg, outline, lw = "", muted, soft_line, 1
            self._head_chip(cx, cy3 - 13, w, 26, text, tag, small,
                            fill=fill, fg=fg, outline=outline, width=lw)
            cx += w + 8

        c.create_line(0, total - 1, width, total - 1, fill=soft_line)

    def _strip_photo(self, source, top, w, h):
        """从玻璃底里裁一条出来做成 PhotoImage。

        顶栏/状态栏每次重绘都会要同一条，PNG 编码不便宜，所以按
        (玻璃底版本, 起点, 宽, 高) 缓存，顺带缓存条带的 rgba 和均色。
        """
        cache = getattr(self, "_strip_cache", None)
        if cache is None:
            cache = self._strip_cache = {}
        key = (getattr(self, "_glass_key", None), top, w, h)
        hit = cache.get(key)
        if hit is not None:
            return hit
        sw = source[0]
        rgba = source[2]
        crop = b"".join(rgba[(y * sw) * 4:(y * sw + w) * 4]
                        for y in range(top, top + h))
        avg = _area_average(crop, w, h, 0, 0, w, h)
        # 完全透明：不加任何底色雾，只保留模糊后的壁纸本身
        tint = "#%02x%02x%02x" % avg
        item = (_rgba_photo(self.root, w, h, crop), tint, (w, h, crop))
        if len(cache) > 8:
            cache.clear()
        cache[key] = item
        return item

    def _head_glass_photo(self, width, height):
        source = self._glass_source()
        if source is None:
            return None, self.palette["panel"]
        sw, sh, rgba = source
        w = min(width, sw)
        h = min(height, sh)
        if w < 2 or h < 2:
            return None, self.palette["panel"]
        # 壁纸整体上移了「顶栏高度」，所以顶栏看到的是 image 行 chrome_top 开始的那一段
        top = min(max(0, self._chrome_top()), max(0, sh - h))
        photo, tint, band = self._strip_photo(source, top, w, h)
        self._head_rgba = band
        return photo, tint

    def _status_glass_photo(self, width, height):
        """状态栏用壁纸底部那一条做玻璃底。"""
        source = self._glass_source()
        base = self.palette["panel_alt"]
        if source is None:
            return None, base
        sw, sh, rgba = source
        w = min(max(1, width), sw)
        h = min(max(1, height), sh)
        if w < 2 or h < 2:
            return None, base
        top = self._chrome_top() + max(0, self.root.winfo_height() - h)
        top = max(0, min(top, max(0, sh - h)))
        photo, tint, _band = self._strip_photo(source, top, w, h)
        # 与顶栏一致：不加雾，直接透出模糊壁纸
        return photo, tint

    def _paint_status(self):
        c = getattr(self, "status", None)
        if c is None:
            return
        width = max(1, c.winfo_width())
        height = max(1, c.winfo_height())
        if width <= 1:
            return
        c.delete("bg")
        try:
            photo, tint = self._status_glass_photo(width, height)
        except Exception:
            photo, tint = None, self.palette["panel_alt"]
        self._status_tint = tint
        if photo is not None:
            self._status_glass = photo
            c.create_image(0, 0, image=photo, anchor="nw", tags=("bg",))
            fg = self._forced_text or (
                "#14171d" if _luminance(tint) > 0.45 else "#f4f7fb")
            strong = _blend(fg, tint, 0.86)
            weak = _blend(fg, tint, 0.62)
            c.create_line(0, 0, width, 0, fill=_blend(tint, "#000000", 0.88),
                          tags=("bg",))
            c.tag_lower("bg")
        else:
            c.configure(bg=tint)
            fg = self.palette["text_dim"]
            strong = self.palette["text_dim"]
            weak = self.palette["text_mute"]
        c.coords(self._status_left_id, 24, height / 2)
        c.coords(self._status_hint_id, width - 24, height / 2)
        c.itemconfigure(self._status_left_id,
                        text=getattr(self, "_status_text", ""),
                        fill=strong if getattr(self, "_status_strong", False) else weak)
        c.itemconfigure(self._status_hint_id, fill=weak)
        c.tag_raise(self._status_left_id)
        c.tag_raise(self._status_hint_id)

    def _head_item_at(self, x, y):
        for tag, x1, y1, x2, y2 in reversed(self._head_hits):
            if x1 <= x <= x2 and y1 <= y <= y2:
                return tag
        return ""

    def _head_click(self, event):
        tag = self._head_item_at(event.x, event.y)
        if tag == "act:folder":
            self.open_folder()
        elif tag == "act:settings":
            self.open_settings()
        elif tag == "act:refresh":
            self.reload(force=True)
        elif tag == "chip":
            self.open_folder()
        elif tag == "catadd":
            self.new_category()
        elif tag == "search_clear":
            self.search_var.set("")
            self.search_entry.focus_set()
        elif tag == "search":
            self.search_entry.focus_set()
        elif tag.startswith("pill:"):
            self.set_filter(tag.split(":", 1)[1])
        elif tag.startswith("cat:"):
            self.set_filter(tag)
        return "break"

    def _head_right_click(self, event):
        tag = self._head_item_at(event.x, event.y)
        if tag.startswith("cat:"):
            self._category_menu(tag.split(":", 1)[1], event)
        return "break"

    def _head_motion(self, event):
        tag = self._head_item_at(event.x, event.y)
        if tag.startswith("search"):
            self._set_head_hover("")
            return
        self._set_head_hover(tag)

    def _set_head_hover(self, tag):
        if (tag or "") == (self._head_hover or ""):
            return
        self._head_hover = tag or ""
        self._paint_header()

    def _on_type(self):
        self._paint_header()
        self._on_search(self.search_var.get())

    def _bind_keys(self):
        r = self.root
        r.bind("<F5>", lambda e: self.reload(force=True))
        r.bind("<Control-f>", self._focus_search)
        r.bind("<Control-F>", self._focus_search)
        r.bind("<Control-o>", lambda e: self.open_folder())
        r.bind("<Control-O>", lambda e: self.open_folder())
        r.bind("<Escape>", self._on_escape)
        r.bind("<Return>", self._on_enter)
        r.bind("<KP_Enter>", self._on_enter)
        r.bind("<Up>", lambda e: self._move_selection(-1))
        r.bind("<Down>", lambda e: self._move_selection(1))
        r.bind("<Left>", self._on_left)
        r.bind("<Right>", self._on_right)
        r.bind("<MouseWheel>", self._on_wheel)
        self.search_entry.bind("<Up>", lambda e: self._move_selection(-1))
        self.search_entry.bind("<Down>", lambda e: self._move_selection(1))
        self.search_entry.bind("<Return>", self._on_enter)
        self.search_entry.bind("<KP_Enter>", self._on_enter)

    def _build_categories(self):
        self._paint_header()

    # ------------------------------------------------------------------ #
    # 分类
    # ------------------------------------------------------------------ #
    def new_category(self):
        dialog = TextDialog(self, "新建分类", "", "输入分类名称，例如「办公」「游戏」")
        self.root.wait_window(dialog)
        if not dialog.result:
            return
        cat = self.cfg.add_category(dialog.result)
        self._build_categories()
        self.toast(f"已新建分类「{cat.get('name')}」，把图标拖到它上面即可归类")

    def _rename_category(self, cid: str):
        cat = self.cfg.category(cid) or {}
        dialog = TextDialog(self, "重命名分类", cat.get("name", ""),
                            "留空则保持原名")
        self.root.wait_window(dialog)
        if not dialog.result:
            return
        self.cfg.rename_category(cid, dialog.result)
        self._build_categories()
        self._render()

    def _delete_category(self, cid: str):
        cat = self.cfg.category(cid) or {}
        self.cfg.remove_category(cid)
        if self.filter_mode == f"cat:{cid}":
            self.filter_mode = "all"
        self._build_categories()
        self._render()
        self.toast(f"已删除分类「{cat.get('name', cid)}」，其中的程序回到「全部程序」")

    def _category_menu(self, cid: str, event):
        cat = self.cfg.category(cid) or {}
        items = [
            {"kind": "item",
             "label": f"重命名「{cat.get('name', cid)}」…",
             "command": lambda: self._rename_category(cid)},
            {"kind": "item", "label": "删除分类",
             "command": lambda: self._delete_category(cid)},
        ]
        self._run_menu(items, event.x_root, event.y_root)

    # ------------------------------------------------------------------ #
    # 拖拽归类
    # ------------------------------------------------------------------ #
    def _category_at(self, x_root: int, y_root: int):
        try:
            x = x_root - self.head.winfo_rootx()
            y = y_root - self.head.winfo_rooty()
        except tk.TclError:
            return None
        tag = self._head_item_at(x, y)
        if tag.startswith("cat:"):
            return tag.split(":", 1)[1]
        return None

    def begin_drag(self, tile: Tile, event):
        if self._drag_ghost is not None:
            return
        self._drag_tile = tile
        tile.set_dragging(True)
        size = 64
        ghost = tk.Toplevel(self.root)
        ghost.overrideredirect(True)
        ghost.attributes("-topmost", True)
        try:
            ghost.attributes("-alpha", 0.88)
        except tk.TclError:
            pass
        ghost.configure(bg=self.palette["bg"])
        canvas = tk.Canvas(ghost, width=size, height=size,
                           bg=self.palette["bg"], highlightthickness=0, bd=0)
        canvas.pack()
        if tile.image is not None:
            canvas.create_image(size / 2, size / 2, image=tile.image)
        else:
            letter = (tile.entry.display_name or "?")[:1].upper()
            canvas.create_text(size / 2, size / 2, text=letter,
                               fill=self.palette["accent"],
                               font=(self.fonts["family"], 20, "bold"))
        ghost.geometry(f"{size}x{size}+{event.x_root - size // 2}+{event.y_root - size // 2}")
        self._drag_ghost = ghost
        self.drag_motion(event)

    def drag_motion(self, event):
        if self._drag_ghost is None:
            return
        size = 64
        try:
            self._drag_ghost.geometry(
                f"{size}x{size}+{event.x_root - size // 2}+{event.y_root - size // 2}")
        except tk.TclError:
            pass
        target = self._category_at(event.x_root, event.y_root)
        if target == self._drop_target:
            return
        self._drop_target = target
        self._paint_header()

    def finish_drag(self, tile, event):
        target = self._category_at(event.x_root, event.y_root)
        self._end_drag()
        if tile is not None and target is not None:
            self._assign(tile.entry, target)

    def _end_drag(self):
        if self._drop_target is not None:
            self._drop_target = None
            self._paint_header()
        if self._drag_ghost is not None:
            try:
                self._drag_ghost.destroy()
            except tk.TclError:
                pass
            self._drag_ghost = None
        if self._drag_tile is not None:
            self._drag_tile.set_dragging(False)
            self._drag_tile = None

    def _assign(self, entry: scanning.AppEntry, cid: str | None):
        self.cfg.set_category(entry.path, cid)
        if cid is None:
            self.toast(f"已把「{entry.display_name}」移出分类")
        else:
            cat = self.cfg.category(cid) or {}
            self.toast(f"已把「{entry.display_name}」归到「{cat.get('name', cid)}」")
        self._update_counts()
        if self.filter_mode.startswith("cat:"):
            self._render()

    # ------------------------------------------------------------------ #
    # 事件
    # ------------------------------------------------------------------ #
    def _focus_search(self, _event=None):
        self.search_entry.focus_set()
        return "break"

    def _on_escape(self, _event=None):
        if self.search_var.get():
            self.search_var.set("")
            self.search_entry.focus_set()
        return "break"

    def _on_enter(self, _event=None):
        if self.visible:
            index = self.selected_index if 0 <= self.selected_index < len(self.visible) else 0
            self.launch(self.visible[index])
        return "break"

    def _on_left(self, _event=None):
        if self.root.focus_get() is self.search_entry:
            return None
        self._move_selection(-self._cols)
        return "break"

    def _on_right(self, _event=None):
        if self.root.focus_get() is self.search_entry:
            return None
        self._move_selection(self._cols)
        return "break"

    def _on_wheel(self, event):
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        while widget is not None:
            if widget is self.canvas:
                self._set_scroll(self._scroll - int(event.delta / 120) * 60)
                return "break"
            widget = getattr(widget, "master", None)
        return None

    def _on_search(self, text: str):
        self.query = text.strip()
        if self._search_job:
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(120, self._render)

    def _view_height(self) -> int:
        return max(1, self.canvas.winfo_height())

    def _max_scroll(self) -> int:
        return max(0, self._content_h - self._view_height())

    def _set_scroll(self, value: int):
        value = max(0, min(int(value), self._max_scroll()))
        if value == self._scroll:
            self._paint_scrollbar()
            return
        self._scroll = value
        self._apply_scroll()

    def _on_scrollbar(self, *args):
        if not args:
            return
        if args[0] == "moveto":
            self._set_scroll(float(args[1]) * max(1, self._content_h))
        elif args[0] == "scroll":
            amount = int(args[1])
            if args[2] == "pages":
                amount *= max(1, self._view_height() - TILE_H)
            else:
                amount *= 60
            self._set_scroll(self._scroll + amount)

    def _sbar_geo(self):
        """返回滚动条轨道区 (top, bottom, span)，不需要滚动时返回 None。"""
        view = self._view_height()
        total = max(1, self._content_h)
        if total <= view + 8:
            return None
        top = 10
        bottom = view - 10
        if bottom - top < 60:
            return None
        return top, bottom, bottom - top

    def _sbar_rect(self):
        """滑块矩形 (x0, y0, x1, y1)。"""
        geo = self._sbar_geo()
        if geo is None:
            return None
        top, bottom, span = geo
        view = self._view_height()
        total = max(1, self._content_h)
        first = self._scroll / total
        last = min(1.0, (self._scroll + view) / total)
        y0 = top + span * first
        y1 = top + span * last
        min_len = 54
        if y1 - y0 < min_len:
            mid = (y0 + y1) / 2.0
            y0, y1 = mid - min_len / 2.0, mid + min_len / 2.0
        y0 = max(top, min(y0, bottom - min_len))
        y1 = min(bottom, max(y1, y0 + min_len))
        width = max(1, self.canvas.winfo_width())
        x1 = width - 5
        x0 = x1 - 12
        return x0, y0, x1, y1

    def _sbar_tint(self) -> str:
        """滑块颜色取自右侧那一条壁纸的平均色，跟背景对得上。"""
        rgba = self._wp_rgba
        win_w = max(1, self.root.winfo_width())
        win_h = max(1, self.root.winfo_height())
        if rgba and len(rgba) >= win_w * win_h * 4:
            view = self._view_height()
            avg = _area_average(rgba, win_w, win_h, max(0, win_w - 24), 0,
                                min(20, win_w), view)
            return "#%02x%02x%02x" % avg
        return self.palette["bg"]

    def _paint_scrollbar(self):
        c = self.canvas
        c.delete("sbar")
        rect = self._sbar_rect()
        if rect is None:
            return
        x0, y0, x1, y1 = rect
        tint = self._sbar_tint()
        active = self._sbar_hover or self._sbar_drag is not None
        fill = _blend(tint, "#ffffff", 0.66 if active else 0.46)
        radius = (x1 - x0) / 2.0
        item = _round_rect(c, x0, y0, x1, y1, radius, fill=fill, outline="")
        if isinstance(item, (list, tuple)):
            for one in item:
                c.addtag_withtag("sbar", one)
        else:
            c.addtag_withtag("sbar", item)
        c.tag_raise("sbar")

    def _set_sbar_hover(self, value: bool):
        if getattr(self, "_sbar_hover", False) == value:
            return
        self._sbar_hover = value
        self._paint_scrollbar()

    def _sbar_hit(self, x, y) -> bool:
        rect = self._sbar_rect()
        if rect is None:
            return False
        x0, y0, x1, y1 = rect
        width = max(1, self.canvas.winfo_width())
        return x >= width - 24 and y0 - 4 <= y <= y1 + 4

    def _sbar_press(self, event):
        rect = self._sbar_rect()
        if rect is None:
            return
        x0, y0, x1, y1 = rect
        geo = self._sbar_geo()
        top, _, span = geo
        width = max(1, self.canvas.winfo_width())
        if event.x < width - 24:
            return
        if y0 <= event.y <= y1:
            self._sbar_drag = event.y - y0
            self._paint_scrollbar()
            return
        # 点轨道空白处：直接翻一屏
        total = max(1, self._content_h)
        ratio = (event.y - top - 27) / max(1, span - 54)
        self._set_scroll(ratio * total)

    def _sbar_motion(self, event):
        if self._sbar_drag is None:
            return
        geo = self._sbar_geo()
        if geo is None:
            return
        top, _, span = geo
        usable = max(1, span - 54)
        total = max(1, self._content_h)
        ratio = (event.y - self._sbar_drag - top) / usable
        self._set_scroll(ratio * total)

    def _sbar_release(self, event):
        if self._sbar_drag is not None:
            self._sbar_drag = None
            self._paint_scrollbar()

    def _sbar_motion_hover(self, event):
        self._set_sbar_hover(self._sbar_hit(event.x, event.y))

    def _apply_scroll(self):
        """只移动瓦片（和它们各自的壁纸裁剪），壁纸本身钉死不动。"""
        photo, rgba = self._wp_photo, self._wp_rgba
        top = self._chrome_top()
        win_w = max(1, self.root.winfo_width())
        win_h = max(1, self.root.winfo_height())
        cols = max(1, getattr(self, "_cols", 1))
        text_color = self._text_color()
        for index, tile in enumerate(self.tiles):
            row, col = divmod(index, cols)
            x = PAD + col * (TILE_W + GAP)
            y = PAD + row * (TILE_H + GAP) - self._scroll
            if index < len(self._tile_items):
                self.canvas.coords(self._tile_items[index], x, y)
            if photo is None:
                continue
            window_y = y + top
            avg = None
            if rgba is not None:
                avg = _area_average(rgba, win_w, win_h, x, window_y,
                                    TILE_W, TILE_H)
            tile.set_background(photo, (-x, -window_y), avg, text_color)
        self._paint_scrollbar()

    def _on_inner_configure(self, _event=None):
        self._layout_tiles()

    def _on_canvas_configure(self, event):
        self._layout_tiles()

    # ------------------------------------------------------------------ #
    # 扫描
    # ------------------------------------------------------------------ #
    def reload(self, force: bool = False):
        if self._scanning:
            self._pending = True
            return
        folder = self.cfg.folder
        exts = self.cfg.extensions()
        recursive = bool(self.cfg["recursive"])
        if not os.path.isdir(folder):
            self.entries = []
            self._last_sig = None
            self._render()
            self._set_status("文件夹不存在")
            return

        self._scanning = True
        self._scan_gen += 1
        gen = self._scan_gen
        self._set_status("正在扫描…")
        aliases = dict(self.cfg.get("aliases") or {})
        stats = dict(self.cfg.get("stats") or {})
        hidden = set(self.cfg.get("hidden") or [])
        icon_overrides = dict(self.cfg.icons())

        def work():
            try:
                sig = scanning.quick_signature([folder], exts, recursive)
                entries = scanning.scan(
                    [folder], extensions=exts, recursive=recursive,
                    aliases=aliases, stats=stats, hidden=hidden,
                    icon_overrides=icon_overrides,
                )
                self._queue.put(("scanned", gen, entries, sig, None))
            except Exception as exc:  # pragma: no cover - 防御性
                self._queue.put(("scanned", gen, [], None, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _poll_queue(self):
        try:
            while True:
                kind, gen, entries, sig, error = self._queue.get_nowait()
                if kind == "scanned" and gen == self._scan_gen:
                    self._scanning = False
                    if error:
                        self._set_status(f"扫描失败：{error}")
                    else:
                        self.entries = entries
                        self.by_key = {e.key: e for e in entries}
                        self._last_sig = sig
                        self._last_scan_time = time.strftime("%H:%M")
                        self._render()
                    if self._pending:
                        self._pending = False
                        self.reload()
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _watch(self):
        try:
            if not self._scanning and self.entries is not None:
                folder = self.cfg.folder
                if os.path.isdir(folder):
                    sig = scanning.quick_signature(
                        [folder], self.cfg.extensions(), bool(self.cfg["recursive"])
                    )
                    if self._last_sig is not None and sig != self._last_sig:
                        self._set_status("检测到变化，正在刷新…")
                        self.reload()
        except Exception:
            pass
        finally:
            self.root.after(2000, self._watch)

    # ------------------------------------------------------------------ #
    # 渲染
    # ------------------------------------------------------------------ #
    def _visible_entries(self) -> list[scanning.AppEntry]:
        items = [e for e in self.entries if not e.hidden]
        mode = self.filter_mode
        if mode == "pin":
            items = [e for e in items if e.pinned]
        elif mode == "recent":
            items = [e for e in items if e.last_launched > 0]
        elif mode.startswith("cat:"):
            cid = mode[4:]
            mapping = self.cfg.category_map()
            items = [e for e in items if mapping.get(e.key) == cid]

        query = self.query.lower()
        if query:
            scored = []
            for entry in items:
                name = entry.display_name.lower()
                if query in name:
                    score = (0, len(name), name)
                elif self._subsequence(query, name):
                    score = (1, len(name), name)
                elif query in (entry.target or "").lower():
                    score = (2, len(name), name)
                else:
                    continue
                scored.append((score, entry))
            scored.sort(key=lambda pair: pair[0])
            return [entry for _score, entry in scored]

        sort = self.cfg["sort"]
        if mode == "recent" or sort == "recent":
            # 最近打开过的排前面；没打开过的按名字排在后面
            return sorted(
                items,
                key=lambda e: (0, -e.last_launched, e.display_name.lower())
                if e.last_launched > 0
                else (1, 0.0, e.display_name.lower()),
            )
        if sort == "freq":
            return sorted(items, key=lambda e: (-e.launches, e.display_name.lower()))
        return sorted(items, key=lambda e: e.display_name.lower())

    @staticmethod
    def _subsequence(query: str, text: str) -> bool:
        it = iter(text)
        return all(ch in it for ch in query)

    def _wallpaper_path(self) -> str:
        path = str(self.cfg["wallpaper"] or "").strip()
        return path if path and os.path.isfile(path) else ""

    def _wallpaper_photo(self, width: int, height: int):
        """整块内容区（含滚动部分）的壁纸，返回 (photo, rgba)。"""
        path = self._wallpaper_path()
        if not path or width < 2 or height < 2:
            return None, None
        try:
            dim = float(self.cfg["wallpaper_dim"] or 0.0)
        except (TypeError, ValueError):
            dim = 0.0
        key = (path, width, height, round(dim, 2))
        cached = self._wp_cache.get(key)
        if cached is not None:
            return cached
        token = _cache_token("wall", *_wallpaper_stamp(path), width, height,
                             round(dim, 2))
        folder = _cache_dir()
        png_path = os.path.join(folder, "wall-%s.png" % token) if folder else ""
        raw_path = os.path.join(folder, "wall-%s.rgba" % token) if folder else ""
        photo = None
        rgba = None
        if png_path and os.path.isfile(png_path):
            try:
                photo = tk.PhotoImage(master=self.root, file=png_path)
            except (tk.TclError, OSError):
                photo = None
            if photo is not None:
                rgba = _cache_read(raw_path) if raw_path else None
                if rgba is not None and len(rgba) < width * height * 4:
                    rgba = None
        if photo is None or rgba is None:
            try:
                cw, ch, raw = wic.cover(path, width, height)
            except (OSError, ValueError):
                return None, None
            rgba = _dim_rgba(raw, dim)
            png = iconmod._png_bytes(cw, ch, rgba)
            if png_path:
                _cache_write(png_path, png)
                _cache_write(raw_path, rgba)
                _cache_prune("wall-", 4)
            photo = tk.PhotoImage(master=self.root, data=base64.b64encode(png))
        if len(self._wp_cache) > 4:
            self._wp_cache.clear()
        self._wp_cache[key] = (photo, rgba)
        return photo, rgba

    def _clear_tiles(self):
        for item in self._tile_items:
            try:
                self.canvas.delete(item)
            except tk.TclError:
                pass
        self._tile_items = []
        for tile in self.tiles:
            try:
                tile.destroy()
            except tk.TclError:
                pass
        self.tiles = []
        try:
            self.canvas.delete("empty")
        except tk.TclError:
            pass
        self._empty_items = []

    def _layout_tiles(self):
        width = max(1, self.canvas.winfo_width())
        view_h = max(1, self.canvas.winfo_height())
        win_w = max(1, self.root.winfo_width())
        win_h = max(1, self.root.winfo_height())
        top = self._chrome_top()
        if not self.tiles:
            self.canvas.delete("empty")
            self._content_h = max(view_h, 320)
            self._scroll = 0
            photo, rgba = self._wallpaper_photo(win_w, win_h)
            self._paint_wallpaper(photo, rgba)
            self._paint_scrollbar()
            return
        cols = max(1, (width - 2 * PAD) // (TILE_W + GAP))
        self._cols = cols
        rows = (len(self.tiles) + cols - 1) // cols
        self._content_h = max(view_h, PAD * 2 + rows * (TILE_H + GAP))
        photo, rgba = self._wallpaper_photo(win_w, win_h)
        self._paint_wallpaper(photo, rgba)
        self._scroll = max(0, min(self._scroll, self._max_scroll()))
        for index, tile in enumerate(self.tiles):
            if index >= len(self._tile_items):
                self._tile_items.append(self.canvas.create_window(
                    PAD, PAD, anchor="nw", window=tile,
                    width=TILE_W, height=TILE_H))
        while len(self._tile_items) > len(self.tiles):
            self.canvas.delete(self._tile_items.pop())
        self._apply_scroll()

    def _start_y(self) -> int:
        """内容区已经滚了多少像素。"""
        return int(getattr(self, "_scroll", 0))

    def _chrome_top(self) -> int:
        """顶栏高度：壁纸要从窗口最顶端开始铺，多出来的这段藏在玻璃后面。"""
        try:
            return max(0, int(self.head.winfo_height()))
        except (tk.TclError, AttributeError):
            return 0

    def _wallpaper_photo_full(self):
        """整窗壁纸（窗口宽 × 窗口高），顶栏/状态栏共用同一张图。"""
        return self._wallpaper_photo(max(1, self.root.winfo_width()),
                                     max(1, self.root.winfo_height()))

    def _refresh_tile_bg(self):
        self._apply_scroll()

    def _fix_wallpaper(self):
        """壁纸钉在视口里：只有瓦片滚动，背景永远不动。"""
        if self._wp_item is not None and self._wp_photo is not None:
            try:
                if self.canvas.type(self._wp_item) == "image":
                    self.canvas.coords(self._wp_item, 0, -self._chrome_top())
                    self.canvas.tag_lower(self._wp_item)
            except tk.TclError:
                self._wp_item = None

    def _paint_wallpaper(self, photo, rgba=None):
        self._wp_photo = photo
        self._wp_rgba = rgba
        if photo is None:
            if self._wp_item is not None:
                try:
                    self.canvas.delete(self._wp_item)
                except tk.TclError:
                    pass
                self._wp_item = None
            return
        oy = -self._chrome_top()
        if self._wp_item is None:
            self._wp_item = self.canvas.create_image(0, oy, anchor="nw",
                                                     image=photo)
        else:
            try:
                if self.canvas.type(self._wp_item) != "image":
                    raise tk.TclError("stale item")
                self.canvas.itemconfigure(self._wp_item, image=photo)
                self.canvas.coords(self._wp_item, 0, oy)
            except tk.TclError:
                self._wp_item = self.canvas.create_image(0, oy, anchor="nw",
                                                         image=photo)
        self.canvas.tag_lower(self._wp_item)

    def _text_color(self):
        color = str(self.cfg["font_color"] or "").strip()
        return color if _is_color(color) else ""

    def _apply_text_color(self):
        """把「全局文字颜色」写进调色板，界面所有文字随之改变。"""
        color = self._text_color()
        if color:
            self._forced_text = color
            base = self.palette.get("bg", "#ffffff")
            self.palette["text"] = color
            self.palette["text_dim"] = _blend(color, base, 0.82)
            self.palette["text_mute"] = _blend(color, base, 0.58)
        else:
            self._forced_text = ""

    def _render(self):
        self._clear_tiles()
        self.visible = self._visible_entries()
        self._update_counts()

        if not self.visible:
            self.selected_index = -1
            self._layout_tiles()
            self._show_empty()
            self._update_status()
            return

        for entry in self.visible:
            tile = Tile(self.canvas, entry, self.palette, self.fonts["tile"],
                        self._image_for(entry), self)
            self.tiles.append(tile)

        self._layout_tiles()
        if self.selected_index < 0 or self.selected_index >= len(self.visible):
            self.selected_index = 0
        self._apply_selection()

    def _image_for(self, entry: scanning.AppEntry):
        png = entry.icon
        if not png:
            return None
        image = self._images.get(png)
        if image is None:
            image = _load_image(self.root, png)
            self._images[png] = image
        return image

    def _show_empty(self):
        p, f = self.palette, self.fonts
        self.canvas.delete("empty")
        width = max(1, self.canvas.winfo_width())
        folder = self.cfg.folder
        exists = os.path.isdir(folder)
        if self.query:
            title = "没有匹配的程序"
            sub = "试试别的关键词，或按 Esc 清空搜索"
        elif not exists:
            title = "文件夹不存在"
            sub = folder
        else:
            title = "这个文件夹里还没有快捷方式"
            sub = "把 .lnk 快捷方式拖进文件夹，界面会自动刷新"

        text_color = self._text_color()
        line = 150
        self.canvas.create_text(width / 2, line, text="▦", fill=p["border"],
                                font=(f["family"], 40), tags="empty")
        self.canvas.create_text(width / 2, line + 62, text=title,
                                fill=text_color or p["text_dim"],
                                font=(f["family"], 12), tags="empty")
        self.canvas.create_text(width / 2, line + 92, text=sub,
                                fill=text_color or p["text_mute"],
                                font=f["small"], width=460, tags="empty")
        if not self.query:
            row = tk.Frame(self.canvas, bg=p["bg"])
            FlatButton(row, "打开文件夹", command=self.open_folder, palette=p,
                       font=f["body"]).pack(side="left", padx=4)
            FlatButton(row, "更换文件夹", command=self.open_settings, palette=p,
                       font=f["body"]).pack(side="left", padx=4)
            item = self.canvas.create_window(width / 2, line + 134, window=row,
                                             tags="empty")
            self._empty_items = [item]

    def _update_counts(self):
        items = [e for e in self.entries if not e.hidden]
        counts = {
            "all": len(items),
            "pin": len([e for e in items if e.pinned]),
            "recent": len([e for e in items if e.last_launched > 0]),
        }
        mapping = self.cfg.category_map()
        for cid in [c["id"] for c in self.cfg.categories()]:
            counts[cid] = len([e for e in items if mapping.get(e.key) == cid])
        self._head_counts = counts
        self._head_summary = f"{counts['all']} 个程序"
        self._paint_header()

    def _set_status(self, text: str):
        self._status_text = text
        self._status_strong = False
        self._paint_status()

    def _update_status(self):
        """默认显示当前选中项的目标路径。"""
        entry = None
        if 0 <= self.selected_index < len(self.visible):
            entry = self.visible[self.selected_index]
        if entry is None:
            folder = self.cfg.folder
            hint = folder if os.path.isdir(folder) else f"{folder}（不存在）"
            self._status_text = f"监视中：{hint}"
            self._status_strong = False
        else:
            target = entry.target or entry.url or entry.path
            self._status_text = f"{entry.display_name}    {target}"
            self._status_strong = True
        self._paint_status()

    # ------------------------------------------------------------------ #
    # 选择
    # ------------------------------------------------------------------ #
    def select(self, tile: Tile, index: int | None = None):
        if index is None:
            try:
                index = self.tiles.index(tile)
            except ValueError:
                index = -1
        self.selected_index = index
        self._apply_selection()

    def _apply_selection(self):
        for index, tile in enumerate(self.tiles):
            tile.set_selected(index == self.selected_index)
        self._update_status()

    def _move_selection(self, delta: int):
        if not self.tiles:
            return "break"
        index = self.selected_index + delta
        index = max(0, min(index, len(self.tiles) - 1))
        self.selected_index = index
        self._apply_selection()
        self._ensure_visible(index)
        return "break"

    def _ensure_visible(self, index: int):
        if not (0 <= index < len(self.tiles)):
            return
        cols = max(1, getattr(self, "_cols", 1))
        row = index // cols
        y = PAD + row * (TILE_H + GAP)
        view_h = self._view_height()
        if y < self._scroll:
            self._set_scroll(y - 12)
        elif y + TILE_H + GAP > self._scroll + view_h:
            self._set_scroll(y + TILE_H + GAP - view_h + 12)

    # ------------------------------------------------------------------ #
    # 启动
    # ------------------------------------------------------------------ #
    def launch(self, entry: scanning.AppEntry):
        if entry is None:
            return
        path = os.path.abspath(entry.path)
        if not os.path.exists(path):
            self.toast("文件已不存在，正在刷新列表")
            self.reload(force=True)
            return
        try:
            os.startfile(path)
        except OSError as exc:
            self.toast(f"启动失败：{exc}")
            return
        self.cfg.record_launch(path)
        meta = self.cfg.meta(path)
        entry.launches = int(meta.get("launches", 0))
        entry.last_launched = float(meta.get("last", 0))
        self.toast(f"已启动：{entry.display_name}")
        if self.filter_mode == "recent" and self.cfg["sort"] != "name":
            self._render()
        if self.cfg["minimize_on_launch"]:
            self.root.iconify()

    def open_folder(self):
        folder = self.cfg.folder
        if os.path.isdir(folder):
            os.startfile(folder)
        else:
            self.toast("文件夹不存在，请在设置里重新选择")
            self.open_settings()

    def open_settings(self):
        SettingsWindow(self)

    def _blur_factor(self) -> int:
        try:
            value = float(self.cfg["wallpaper_blur"] if self.cfg["wallpaper_blur"] is not None else 0.5)
        except (TypeError, ValueError):
            value = 0.5
        value = max(0.0, min(1.0, value))
        return max(2, int(round(3 + 29 * value)))

    def _glass_source(self):
        """整窗壁纸的模糊版本，按窗口尺寸缓存（毛玻璃底）。"""
        path = self._wallpaper_path()
        if not path:
            return None
        width = max(1, self.root.winfo_width())
        height = max(1, self.root.winfo_height())
        try:
            dim = round(float(self.cfg["wallpaper_dim"] or 0.0), 2)
        except (TypeError, ValueError):
            dim = 0.0
        blur = self._blur_factor()
        key = (path, width, height, dim, blur)
        if self._glass_key == key:
            return self._glass_rgba
        token = _cache_token("glass", *_wallpaper_stamp(path), width, height,
                             dim, blur)
        folder = _cache_dir()
        raw_path = os.path.join(folder, "glass-%s.rgba" % token) if folder else ""
        raw = _cache_read(raw_path) if raw_path else None
        if raw is not None and len(raw) == width * height * 4:
            self._glass_key = key
            self._glass_rgba = (width, height, raw)
            return self._glass_rgba
        try:
            w, h, rgba = wic.cover(path, width, height)
        except (OSError, ValueError):
            return None
        rgba = _dim_rgba(rgba, min(0.7, dim + 0.25))
        blurred = _blur_smooth(rgba, w, h, blur)
        if raw_path and (w, h) == (width, height):
            _cache_write(raw_path, blurred)
            _cache_prune("glass-", 4)
        self._glass_key = key
        self._glass_rgba = (w, h, blurred)
        return self._glass_rgba

    def _glass_for(self, bar):
        """取某一行对应的壁纸切片 + 一个和它接近的底色。"""
        source = self._glass_source()
        if source is None:
            return None, self.palette["panel"]
        width, height, rgba = source
        try:
            x0 = max(0, bar.winfo_rootx() - self.root.winfo_rootx())
            y0 = max(0, bar.winfo_rooty() - self.root.winfo_rooty())
        except tk.TclError:
            return None, self.palette["panel"]
        bar_w = min(max(1, bar.winfo_width()), width - x0)
        bar_h = min(max(1, bar.winfo_height()), height - y0)
        if bar_w < 2 or bar_h < 2:
            return None, self.palette["panel"]
        rows = []
        for y in range(y0, y0 + bar_h):
            start = (y * width + x0) * 4
            rows.append(rgba[start:start + bar_w * 4])
        crop = b"".join(rows)
        avg = _area_average(crop, bar_w, bar_h, 0, 0, bar_w, bar_h)
        tint = _blend("#%02x%02x%02x" % avg, self.palette["panel"], 0.45)
        return _rgba_photo(self.root, bar_w, bar_h, crop), tint

    def _paint_bar(self, bar):
        photo, tint = self._glass_for(bar)
        bar.set_glass(photo, tint)
        fg = "#f4f7fb" if _luminance(tint) < 0.55 else "#14171d"
        for child in bar.winfo_children():
            self._tint_tree(child, tint, fg)

    def _tint_tree(self, widget, tint, fg):
        if isinstance(widget, tk.Entry):
            return
        try:
            widget.configure(bg=tint)
        except tk.TclError:
            pass
        if isinstance(widget, tk.Label):
            try:
                widget.configure(fg=fg)
            except tk.TclError:
                pass
        if isinstance(widget, (Pill, FlatButton)):
            callback = getattr(widget, "refresh_palette", None)
            if callback is not None:
                callback(tint, fg)
            return
        if isinstance(widget, SearchBox):
            widget.set_base(tint)
            return
        for child in widget.winfo_children():
            self._tint_tree(child, tint, fg)

    def _refresh_glass(self):
        self._paint_header()

    def _schedule_glass(self):
        if self._glass_job is not None:
            try:
                self.root.after_cancel(self._glass_job)
            except (tk.TclError, ValueError):
                pass
        self._glass_job = self.root.after(220, self._do_glass)

    def _do_glass(self):
        self._glass_job = None
        self._refresh_glass()

    def _on_root_configure(self, event):
        if event.widget is not self.root:
            return
        self._schedule_glass()

    def apply_background(self):
        """壁纸 / 压暗 / 文字颜色变化后立刻重绘，不重新扫描。"""
        self._wp_cache.clear()
        self._glass_key = None
        self._layout_tiles()
        for tile in self.tiles:
            tile.set_text_color(self._text_color())
        self._refresh_glass()
        self._update_status()

    def apply_fonts(self):
        """字号变化时只更新已有瓦片的字体，不重建界面。"""
        self._fonts()
        for tile in self.tiles:
            try:
                tile.itemconfigure(tile.label, font=self.fonts["tile"])
            except tk.TclError:
                pass
        self._paint_header()
        self._paint_status()

    def apply_text_style(self):
        """全局文字颜色变化：换掉调色板里的文字色，就地重绘。"""
        self.palette = theme.get(self.cfg["theme"])
        self._apply_text_color()
        for tile in self.tiles:
            tile.palette = self.palette
            tile.set_text_color(self._text_color())
        self._paint_header()
        self._paint_status()

    def apply_settings(self):
        new_theme = theme.get(self.cfg["theme"])
        theme_changed = new_theme["bg"] != self.palette["bg"]
        old_fonts = dict(self.fonts)
        self.palette = new_theme
        self._fonts()
        font_changed = self.fonts != old_fonts
        self._wp_cache.clear()
        if theme_changed or font_changed:
            self._rebuild()
        self._images.clear()
        self.reload(force=True)

    def _rebuild(self):
        for child in self.root.winfo_children():
            child.destroy()
        # 旧画布上的 item id 全部作废，重建前必须清掉，否则会拿旧 id 去配置新画布
        self._wp_item = None
        self._tile_items = []
        self._empty_items = []
        self._head_glass = None
        self._head_rgba = None
        self._status_glass = None
        self.palette = theme.get(self.cfg["theme"])
        self._apply_text_color()
        self.root.configure(bg=self.palette["bg"])
        self._build_ui()
        self._bind_keys()

    # ------------------------------------------------------------------ #
    # 右键菜单
    # ------------------------------------------------------------------ #
    def show_menu(self, entry: scanning.AppEntry, x_root: int, y_root: int):
        cats = self.cfg.categories()
        current = self.cfg.category_of(entry.path)

        cat_items = []
        if cats:
            for cat in cats:
                cid = cat["id"]
                cat_items.append({
                    "kind": "item",
                    "label": cat.get("name") or cid,
                    "checked": cid == current,
                    "command": lambda c=cid: self._assign(entry, c),
                })
            cat_items.append({"kind": "sep"})
            cat_items.append({
                "kind": "item",
                "label": "移出分类",
                "enabled": bool(current),
                "command": lambda: self._assign(entry, None),
            })
        else:
            cat_items.append({"kind": "item", "label": "（还没有分类）",
                              "enabled": False})
        cat_items.append({"kind": "sep"})
        cat_items.append({"kind": "item", "label": "新建分类…",
                          "command": self.new_category})

        items = [
            {"kind": "item", "label": "启动", "command": lambda: self.launch(entry)},
            {"kind": "item", "label": "打开文件所在位置",
             "command": lambda: self._reveal(entry.path)},
            {"kind": "sep"},
            {"kind": "item",
             "label": "取消常用" if entry.pinned else "添加到常用",
             "command": lambda: self._toggle_pin(entry)},
            {"kind": "item", "label": "重命名…", "command": lambda: self._rename(entry)},
            {"kind": "item", "label": "更换图标…",
             "command": lambda: self._change_icon(entry)},
        ]
        if entry.icon_custom:
            items.append({"kind": "item", "label": "恢复默认图标",
                          "command": lambda: self._reset_icon(entry)})
        items.extend([
            {"kind": "item", "label": "归类到", "expand": cat_items},
            {"kind": "sep"},
            {"kind": "item", "label": "查看目标路径",
             "command": lambda: self.toast(entry.target_hint, 5000)},
            {"kind": "item", "label": "复制路径",
             "command": lambda: self._copy(entry.target_hint)},
            {"kind": "sep"},
            {"kind": "item", "label": "从列表隐藏",
             "command": lambda: self._hide(entry)},
        ])
        self._run_menu(items, x_root, y_root)

    def _run_menu(self, items, x_root: int, y_root: int):
        """弹出玻璃菜单，等它关闭后执行选中的动作。"""
        menu = GlassMenu(self, items, x_root, y_root)
        try:
            self.root.wait_window(menu)
        except tk.TclError:
            return
        command = menu.result
        if command is not None:
            self.root.after(10, command)

    def _reveal(self, path: str):
        try:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.abspath(path)])
        except OSError as exc:
            self.toast(f"无法打开位置：{exc}")

    def _copy(self, text: str):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.toast("已复制到剪贴板")
        except tk.TclError:
            pass

    def _toggle_pin(self, entry: scanning.AppEntry):
        pinned = self.cfg.toggle_pin(entry.path)
        entry.pinned = pinned
        self.toast("已添加到常用" if pinned else "已移出常用")
        self._render()

    def _rename(self, entry: scanning.AppEntry):
        dialog = TextDialog(self, "重命名显示名称", entry.display_name,
                            "留空则恢复为文件名")
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        self.cfg.set_alias(entry.path, dialog.result)
        entry.alias = dialog.result
        self._render()

    def _hide(self, entry: scanning.AppEntry):
        self.cfg.set_hidden(entry.path, True)
        entry.hidden = True
        self.toast("已从列表隐藏（设置里可恢复）")
        self.reload(force=True)

    # ------------------------------------------------------------------ #
    # 图标
    # ------------------------------------------------------------------ #
    def _change_icon(self, entry: scanning.AppEntry):
        dialog = IconPickerDialog(self, entry)
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        self._apply_icon(entry, *dialog.result)

    def _apply_icon(self, entry: scanning.AppEntry, file: str, index: int,
                    write_lnk: bool = False):
        if not file:
            self._reset_icon(entry)
            return

        self.cfg.set_icon(entry.path, file, index)
        message = f"已更换「{entry.display_name}」的图标"
        if write_lnk and entry.ext == ".lnk":
            ok = scanning.set_shortcut_icon(entry.path, file, index)
            message += "，并写进快捷方式" if ok else "（写入快捷方式失败）"
        self.toast(message, 3600)
        self._images.clear()
        self.reload(force=True)

    def _reset_icon(self, entry: scanning.AppEntry):
        self.cfg.set_icon(entry.path, None)
        if entry.ext == ".lnk":
            scanning.set_shortcut_icon(entry.path, "", 0)
        self.toast("已恢复默认图标")
        self._images.clear()
        self.reload(force=True)

    # ------------------------------------------------------------------ #
    # 杂项
    # ------------------------------------------------------------------ #
    def toast(self, text: str, duration: int = 2600):
        if self._toast_widget is not None:
            try:
                self._toast_widget.destroy()
            except tk.TclError:
                pass
        p, f = self.palette, self.fonts
        font = f["small"]
        measure = tkfont.Font(font=font)
        max_w = 520
        lines, cur = [], ""
        for ch in text:
            if cur and measure.measure(cur + ch) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
        line_h = measure.metrics("linespace")
        width = max(measure.measure(line) for line in lines) + 34
        height = line_h * len(lines) + 22

        canvas = tk.Canvas(self.root, width=width, height=height, bg=p["bg"],
                           highlightthickness=0, bd=0)
        _round_rect(canvas, 1, 1, width - 1, height - 1, 10, p["panel"],
                    outline=p["border"], width=1)
        for index, line in enumerate(lines):
            canvas.create_text(width / 2, 11 + line_h * index + line_h / 2,
                               text=line, fill=p["text_dim"], font=font)
        canvas.place(relx=0.5, rely=1.0, y=-44, anchor="s")
        try:
            canvas.tk.call("raise", str(canvas))
        except tk.TclError:
            pass
        self._toast_widget = canvas
        self.root.after(duration, lambda: self._destroy_toast(canvas))

    def _destroy_toast(self, widget):
        try:
            widget.destroy()
        except tk.TclError:
            pass
        if self._toast_widget is widget:
            self._toast_widget = None

    def set_filter(self, mode: str):
        self.filter_mode = mode
        self.selected_index = -1
        self._update_counts()
        self._render()

    def _save_geometry(self):
        try:
            zoomed = self.root.state() == "zoomed"
        except tk.TclError:
            zoomed = False
        if not zoomed:
            self.cfg["window"] = {
                "width": self.root.winfo_width(),
                "height": self.root.winfo_height(),
                "x": self.root.winfo_x(),
                "y": self.root.winfo_y(),
                "zoomed": False,
            }
        else:
            self.cfg["window"] = {
                "width": self.cfg["window"].get("width", 1080),
                "height": self.cfg["window"].get("height", 720),
                "x": self.cfg["window"].get("x"),
                "y": self.cfg["window"].get("y"),
                "zoomed": True,
            }
        self.cfg.save()

    def quit(self):
        # 退出时统一落盘：窗口大小位置 + 全部配置（分类、图标、使用统计等）
        try:
            self._save_geometry()
        except Exception:  # noqa: BLE001 - 关闭阶段不允许阻塞退出
            pass
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self):
        self.root.mainloop()
