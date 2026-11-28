"""从 Windows 提取文件图标并转换成 PNG。

只使用标准库：
  SHGetImageList / SHGetFileInfo -> HICON -> GetDIBits -> RGBA -> PNG(zlib)

PNG 结果会缓存到 %LOCALAPPDATA%\\SoftwareLauncher\\icons，键由路径+mtime+尺寸决定，
这样快捷方式换了图标也能自动刷新。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import zlib
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)


# --------------------------------------------------------------------------- #
# Win32 结构体 / 常量
# --------------------------------------------------------------------------- #

SHGFI_ICON = 0x000000100
SHGFI_LARGEICON = 0x000000000
SHGFI_SMALLICON = 0x000000001
SHGFI_USEFILEATTRIBUTES = 0x000000010
SHGFI_SYSICONINDEX = 0x000004000

SHIL_LARGE = 0
SHIL_SMALL = 1
SHIL_EXTRALARGE = 2
SHIL_JUMBO = 4

ILD_TRANSPARENT = 0x00000001
DI_NORMAL = 0x0003

BI_RGB = 0


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(data1: int, data2: int, data3: int, tail: bytes) -> GUID:
    g = GUID()
    g.Data1 = data1
    g.Data2 = data2
    g.Data3 = data3
    for i, b in enumerate(tail):
        g.Data4[i] = b
    return g


# {46EB5926-582E-4017-9FDF-E8998DAA0950}
IID_IImageList = _guid(0x46EB5926, 0x582E, 0x4017, b"\x9f\xdf\xe8\x99\x8d\xaa\x09\x50")

# {00021401-0000-0000-C000-000000000046}
CLSID_ShellLink = _guid(0x00021401, 0x0000, 0x0000, b"\xc0\x00\x00\x00\x00\x00\x00\x46")
# {000214F9-0000-0000-C000-000000000046}
IID_IShellLinkW = _guid(0x000214F9, 0x0000, 0x0000, b"\xc0\x00\x00\x00\x00\x00\x00\x46")
# {0000010b-0000-0000-C000-000000000046}
IID_IPersistFile = _guid(0x0000010B, 0x0000, 0x0000, b"\xc0\x00\x00\x00\x00\x00\x00\x46")


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", ctypes.c_void_p),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", wintypes.DWORD),
        ("szDisplayName", ctypes.c_wchar * 260),
        ("szTypeName", ctypes.c_wchar * 80),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


# --------------------------------------------------------------------------- #
# 函数签名
# --------------------------------------------------------------------------- #

shell32.SHGetFileInfoW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(SHFILEINFOW),
    ctypes.c_uint,
    ctypes.c_uint,
]
shell32.SHGetFileInfoW.restype = ctypes.c_size_t

_SHLGetImageList = shell32[727]  # 只有序号导出
_SHLGetImageList.restype = ctypes.c_long
_SHLGetImageList.argtypes = [ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]

user32.DestroyIcon.argtypes = [ctypes.c_void_p]
user32.DestroyIcon.restype = wintypes.BOOL
user32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = wintypes.BOOL

gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.GetDIBits.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(BITMAPINFOHEADER),
    wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int

ole32.CoInitialize.argtypes = [ctypes.c_void_p]
ole32.CoInitialize.restype = ctypes.c_long


# --------------------------------------------------------------------------- #
# PNG 编码
# --------------------------------------------------------------------------- #

def _png_bytes(width: int, height: int, rgba: bytes) -> bytes:
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


# --------------------------------------------------------------------------- #
# HICON -> RGBA
# --------------------------------------------------------------------------- #

def _mask_to_alpha(width: int, height: int, mask: bytes) -> bytearray:
    """1bpp AND 掩码：bit=1 表示透明。"""
    stride = ((width + 31) // 32) * 4
    alpha = bytearray(b"\xff" * (width * height))
    for y in range(height):
        row = mask[y * stride:(y + 1) * stride]
        for x in range(width):
            byte = row[x >> 3]
            bit = (byte >> (7 - (x & 7))) & 1
            if bit:
                alpha[y * width + x] = 0
    return alpha


def _hicon_to_rgba(hicon: int) -> tuple[int, int, bytes]:
    info = ICONINFO()
    if not user32.GetIconInfo(ctypes.c_void_p(hicon), ctypes.byref(info)):
        raise OSError("GetIconInfo 失败")

    hdc = None
    try:
        if info.hbmColor:
            bm = BITMAP()
            if not gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm)):
                raise OSError("GetObject 失败")
            width, height = int(bm.bmWidth), int(bm.bmHeight)
        else:
            width = height = 32

        if width <= 0 or height <= 0:
            raise OSError("图标尺寸异常")

        hdc = gdi32.CreateCompatibleDC(None)
        if not hdc:
            raise OSError("CreateCompatibleDC 失败")

        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = BI_RGB

        color_buf = (ctypes.c_ubyte * (width * height * 4))()
        ok = gdi32.GetDIBits(
            hdc, info.hbmColor, 0, height, color_buf, ctypes.byref(header), 0
        )
        if ok == 0:
            raise OSError("GetDIBits(color) 失败")

        rgba = bytearray(width * height * 4)
        has_alpha = False
        for i in range(0, len(color_buf), 4):
            b, g, r, a = color_buf[i], color_buf[i + 1], color_buf[i + 2], color_buf[i + 3]
            rgba[i] = r
            rgba[i + 1] = g
            rgba[i + 2] = b
            rgba[i + 3] = a
            if a:
                has_alpha = True

        if not has_alpha and info.hbmMask:
            # 老式 32bpp 图标没有 alpha 通道，用 AND 掩码推算透明度
            mask_stride = ((width + 31) // 32) * 4
            mask_buf = (ctypes.c_ubyte * (mask_stride * height))()
            mheader = BITMAPINFOHEADER()
            mheader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            mheader.biWidth = width
            mheader.biHeight = -height
            mheader.biPlanes = 1
            mheader.biBitCount = 1
            mheader.biCompression = BI_RGB
            if gdi32.GetDIBits(
                hdc, info.hbmMask, 0, height, mask_buf, ctypes.byref(mheader), 0
            ):
                alpha = _mask_to_alpha(width, height, bytes(mask_buf))
                for idx in range(width * height):
                    rgba[idx * 4 + 3] = alpha[idx]

        return width, height, bytes(rgba)
    finally:
        if hdc:
            gdi32.DeleteDC(hdc)
        if info.hbmColor:
            gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            gdi32.DeleteObject(info.hbmMask)
        user32.DestroyIcon(ctypes.c_void_p(hicon))


# --------------------------------------------------------------------------- #
# 取图标句柄
# --------------------------------------------------------------------------- #

def _icon_from_imagelist(shil: int, index: int) -> int | None:
    listp = ctypes.c_void_p()
    try:
        hr = _SHLGetImageList(shil, ctypes.byref(IID_IImageList), ctypes.byref(listp))
    except OSError:
        return None
    if hr != 0 or not listp:
        return None

    try:
        vtable = ctypes.cast(
            listp, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
        ).contents
        prot = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
        )
        get_icon = prot(vtable[10])  # HRESULT IImageList::GetIcon(int, UINT, HICON*)
        hicon = ctypes.c_void_p()
        hr = get_icon(listp, index, ILD_TRANSPARENT, ctypes.byref(hicon))
        proc = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        proc(listp)
        if hr != 0 or not hicon.value:
            return None
        return int(hicon.value)
    except Exception:
        return None


def _icon_from_shfileinfo(path: str) -> int | None:
    info = SHFILEINFOW()
    flags = SHGFI_ICON | SHGFI_LARGEICON
    res = shell32.SHGetFileInfoW(
        path, 0, ctypes.byref(info), ctypes.sizeof(info), flags
    )
    if not res or not info.hIcon:
        return None
    return int(info.hIcon)


def _icon_index(path: str) -> int | None:
    info = SHFILEINFOW()
    res = shell32.SHGetFileInfoW(
        path, 0, ctypes.byref(info), ctypes.sizeof(info), SHGFI_SYSICONINDEX
    )
    if not res:
        return None
    return int(info.iIcon)


user32.PrivateExtractIconsW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
    wintypes.UINT,
]
user32.PrivateExtractIconsW.restype = wintypes.UINT


def count_icons(path: str) -> int:
    """返回文件内可用图标数量（.ico/.exe/.dll）。"""
    if not path or not os.path.isfile(path):
        return 0
    try:
        return int(user32.PrivateExtractIconsW(path, -1, 0, 0, None, None, 0, 0))
    except Exception:
        return 0


def _icon_from_file(path: str, index: int, size: int = 48) -> int | None:
    hicon = ctypes.c_void_p()
    try:
        count = user32.PrivateExtractIconsW(
            path, int(index), size, size, ctypes.byref(hicon), None, 1, 0
        )
    except Exception:
        return None
    if not count or not hicon.value:
        return None
    return int(hicon.value)


def extract_at(path: str, index: int = 0, size: int = 48):
    """按 (文件, 序号, 尺寸) 取图标，返回 (宽, 高, RGBA)；失败返回 None。"""
    hicon = _icon_from_file(path, index, size)
    if hicon:
        try:
            return _hicon_to_rgba(hicon)
        except Exception:
            pass
    # 退回整文件默认图标
    return extract_hicon(path)


def extract_hicon(path: str, prefer_large: bool = True) -> tuple[int, int, bytes] | None:
    """返回 (宽, 高, RGBA 像素)。优先使用 48px 系统图像列表，失败退回 32px。"""
    try:
        ole32.CoInitialize(None)
    except Exception:
        pass

    index = _icon_index(path)
    if index is not None and prefer_large:
        hicon = _icon_from_imagelist(SHIL_EXTRALARGE, index)
        if hicon:
            try:
                return _hicon_to_rgba(hicon)
            except Exception:
                pass

    hicon = _icon_from_shfileinfo(path)
    if hicon:
        try:
            return _hicon_to_rgba(hicon)
        except Exception:
            pass
    return None


# --------------------------------------------------------------------------- #
# 对外接口：缓存 PNG
# --------------------------------------------------------------------------- #

def icon_cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "SoftwareLauncher", "icons")
    os.makedirs(path, exist_ok=True)
    return path


def _mark_missing(marker: str) -> None:
    """记录「这个文件这一版没有可提取的图标」，避免每次扫描重复付出代价。"""
    try:
        with open(marker, "wb"):
            pass
    except OSError:
        pass


def get_icon_png(path: str, cache_dir: str | None = None) -> str | None:
    """返回 PNG 图标路径；提取失败返回 None。"""
    return get_icon_png_at(path, 0, cache_dir=cache_dir)


def get_icon_png_at(path: str, index: int = 0, size: int = 48,
                    cache_dir: str | None = None) -> str | None:
    """从指定文件的第 index 个图标导出一张 PNG 并返回路径。"""
    if not path:
        return None
    if not os.path.isfile(path):
        return None
    if path.lower().endswith(".png"):
        return path  # 本身就是图片，直接用

    cache_dir = cache_dir or icon_cache_dir()
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except OSError:
        return None
    try:
        st = os.stat(path)
        stamp = f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        stamp = "missing"

    key = f"{os.path.normcase(path)}|{stamp}|{index}|{size}"
    digest = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:24]
    target = os.path.join(cache_dir, digest + ".png")
    if os.path.exists(target):
        return target
    # 提取失败也记一笔，免得每次扫描都重新去问 Shell（有的 exe 就是没有图标）
    missing = os.path.join(cache_dir, digest + ".none")
    if os.path.exists(missing):
        return None

    try:
        result = extract_at(path, index, size) if index or size != 48 else extract_hicon(path)
    except Exception:
        _mark_missing(missing)
        return None
    if not result:
        _mark_missing(missing)
        return None

    width, height, rgba = result
    data = _png_bytes(width, height, rgba)
    tmp = target + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, target)
    return target


def read_png(path: str) -> tuple[int, int, bytes]:
    """读取 PNG（8 位、RGB 或 RGBA、非隔行）为 RGBA 字节串。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("不是 PNG 文件")
    pos = 8
    width = height = 0
    channels = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, depth, color, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if depth != 8 or color not in (2, 6) or interlace:
                raise ValueError("只支持 8 位 RGB/RGBA 非隔行 PNG")
            channels = 4 if color == 6 else 3
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    out = bytearray(width * height * 4)
    prev = bytearray(stride)
    off = 0
    for y in range(height):
        filter_type = raw[off]
        off += 1
        line = bytearray(raw[off:off + stride])
        off += stride
        if filter_type == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = prev[i]
                upleft = prev[i - channels] if i >= channels else 0
                p = left + up - upleft
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upleft)
                if pa <= pb and pa <= pc:
                    predict = left
                elif pb <= pc:
                    predict = up
                else:
                    predict = upleft
                line[i] = (line[i] + predict) & 0xFF
        prev = line
        base = y * width * 4
        if channels == 4:
            out[base:base + width * 4] = line
        else:
            for x in range(width):
                src = x * 3
                dst = base + x * 4
                out[dst] = line[src]
                out[dst + 1] = line[src + 1]
                out[dst + 2] = line[src + 2]
                out[dst + 3] = 255
    return width, height, bytes(out)


def resize_rgba(rgba: bytes, width: int, height: int, size: int) -> bytes:
    """把 RGBA 缩放到 size×size：放大用双线性，缩小用区域平均。"""
    if width == size and height == size:
        return rgba
    out = bytearray(size * size * 4)
    if size >= width:
        scale_x = (width - 1) / max(1, size - 1)
        scale_y = (height - 1) / max(1, size - 1)
        for y in range(size):
            sy = y * scale_y
            y0 = int(sy)
            y1 = min(height - 1, y0 + 1)
            wy = sy - y0
            for x in range(size):
                sx = x * scale_x
                x0 = int(sx)
                x1 = min(width - 1, x0 + 1)
                wx = sx - x0
                i00 = (y0 * width + x0) * 4
                i01 = (y0 * width + x1) * 4
                i10 = (y1 * width + x0) * 4
                i11 = (y1 * width + x1) * 4
                dst = (y * size + x) * 4
                for c in range(4):
                    top = rgba[i00 + c] * (1 - wx) + rgba[i01 + c] * wx
                    bottom = rgba[i10 + c] * (1 - wx) + rgba[i11 + c] * wx
                    out[dst + c] = int(round(top * (1 - wy) + bottom * wy))
        return bytes(out)

    step_x = width / size
    step_y = height / size
    for y in range(size):
        y0 = int(y * step_y)
        y1 = max(y0 + 1, min(height, int((y + 1) * step_y)))
        for x in range(size):
            x0 = int(x * step_x)
            x1 = max(x0 + 1, min(width, int((x + 1) * step_x)))
            total = (x1 - x0) * (y1 - y0)
            r = g = b = a = 0
            for sy in range(y0, y1):
                row = sy * width
                for sx in range(x0, x1):
                    i = (row + sx) * 4
                    r += rgba[i]
                    g += rgba[i + 1]
                    b += rgba[i + 2]
                    a += rgba[i + 3]
            dst = (y * size + x) * 4
            out[dst] = r // total
            out[dst + 1] = g // total
            out[dst + 2] = b // total
            out[dst + 3] = a // total
    return bytes(out)


def clear_icon_cache() -> int:
    cache_dir = icon_cache_dir()
    removed = 0
    for name in os.listdir(cache_dir):
        if name.endswith(".png"):
            try:
                os.remove(os.path.join(cache_dir, name))
                removed += 1
            except OSError:
                pass
    return removed
