"""用 Windows 自带的 WIC 解码图片（jpg / png / bmp / gif 都能读），不依赖 Pillow。"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_int, c_uint, c_uint32, c_void_p, c_wchar_p

from . import icons as iconmod

ole32 = ctypes.OleDLL("ole32")
GENERIC_READ = 0x80000000
WICDecodeMetadataCacheOnLoad = 0
COINIT_APARTMENTTHREADED = 0x2
CLSCTX_INPROC_SERVER = 1


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_uint32),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, text: str = ""):
        super().__init__()
        if not text:
            return
        text = text.strip("{}")
        parts = text.split("-")
        self.Data1 = int(parts[0], 16)
        self.Data2 = int(parts[1], 16)
        self.Data3 = int(parts[2], 16)
        rest = (parts[3] + parts[4]).replace(" ", "")
        for index in range(8):
            self.Data4[index] = int(rest[index * 2:index * 2 + 2], 16)


CLSID_WICImagingFactory = GUID("{CACAF262-9370-4615-A13B-9F5539DA4C0A}")
IID_IWICImagingFactory = GUID("{EC5EC8A9-C395-4314-9C77-54D7A935FF70}")
GUID_WICPixelFormat32bppBGRA = GUID("{6FDDC324-4E03-4BFE-B185-3D77768DC90F}")

WICBitmapInterpolationModeFant = 3


def _proto(restype, *argtypes):
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)


def _method(pointer, index, restype, *argtypes):
    vtable = ctypes.cast(
        ctypes.cast(pointer, POINTER(c_void_p))[0], POINTER(c_void_p)
    )
    func = _proto(restype, *argtypes)(vtable[index])
    return func


def _release(pointer):
    if not pointer:
        return
    func = _method(pointer, 2, ctypes.c_ulong)
    func(pointer)


def _co_initialize():
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    return hr in (0, 1)


def decode(path: str, max_width: int = 0, max_height: int = 0,
           allow_upscale: bool = False):
    """解码任意 WIC 支持的图片，返回 (width, height, RGBA bytes)。"""
    if not _co_initialize():
        raise OSError("CoInitializeEx 失败")

    factory = c_void_p()
    ole32.CoCreateInstance(
        byref(CLSID_WICImagingFactory), None, CLSCTX_INPROC_SERVER,
        byref(IID_IWICImagingFactory), byref(factory),
    )
    if not factory:
        raise OSError("无法创建 WIC 工厂")

    decoder = c_void_p()
    frame = c_void_p()
    scaler = c_void_p()
    converter = c_void_p()
    try:
        hr = _method(factory, 3, ctypes.c_long, c_wchar_p, c_void_p, c_uint,
                     c_int, POINTER(c_void_p))(
            factory, path, None, GENERIC_READ,
            WICDecodeMetadataCacheOnLoad, byref(decoder))
        if hr != 0 or not decoder:
            raise OSError(f"无法解码图片：{path}")

        hr = _method(decoder, 13, ctypes.c_long, c_uint,
                     POINTER(c_void_p))(decoder, 0, byref(frame))
        if hr != 0 or not frame:
            raise OSError("无法读取图片帧")

        width = c_uint()
        height = c_uint()
        _method(frame, 3, ctypes.c_long, POINTER(c_uint),
                POINTER(c_uint))(frame, byref(width), byref(height))
        src_w, src_h = int(width.value), int(height.value)
        if src_w <= 0 or src_h <= 0:
            raise OSError("图片尺寸无效")

        target_w, target_h = src_w, src_h
        if max_width and max_height:
            if allow_upscale:
                scale = min(max_width / src_w, max_height / src_h)
            else:
                scale = min(max_width / src_w, max_height / src_h, 1.0)
            target_w = max(1, int(round(src_w * scale)))
            target_h = max(1, int(round(src_h * scale)))

        source = frame
        if (target_w, target_h) != (src_w, src_h):
            hr = _method(factory, 11, ctypes.c_long,
                         POINTER(c_void_p))(factory, byref(scaler))
            if hr != 0 or not scaler:
                raise OSError("无法创建缩放器")
            hr = _method(scaler, 8, ctypes.c_long, c_void_p, c_uint, c_uint,
                         c_int)(scaler, frame, target_w, target_h,
                                WICBitmapInterpolationModeFant)
            if hr != 0:
                raise OSError("缩放图片失败")
            source = scaler

        hr = _method(factory, 10, ctypes.c_long,
                     POINTER(c_void_p))(factory, byref(converter))
        if hr != 0 or not converter:
            raise OSError("无法创建格式转换器")
        hr = _method(converter, 8, ctypes.c_long, c_void_p,
                     POINTER(GUID), c_int, c_void_p, ctypes.c_double, c_int)(
            converter, source, byref(GUID_WICPixelFormat32bppBGRA), 0, None,
            0.0, 0)
        if hr != 0:
            raise OSError("转换像素格式失败")

        out_w = c_uint()
        out_h = c_uint()
        _method(converter, 3, ctypes.c_long, POINTER(c_uint),
                POINTER(c_uint))(converter, byref(out_w), byref(out_h))
        width_value, height_value = int(out_w.value), int(out_h.value)
        stride = width_value * 4
        buffer = ctypes.create_string_buffer(stride * height_value)
        hr = _method(converter, 7, ctypes.c_long, c_void_p, c_uint,
                     c_uint, c_void_p)(
            converter, None, stride, len(buffer), buffer)
        if hr != 0:
            raise OSError("读取像素失败")

        raw = bytearray(buffer.raw)
        raw[0::4], raw[2::4] = raw[2::4], raw[0::4]  # BGRA -> RGBA
        return width_value, height_value, bytes(raw)
    finally:
        for pointer in (converter, scaler, frame, decoder, factory):
            try:
                _release(pointer)
            except Exception:
                pass


def _resize(rgba, src_w: int, src_h: int, width: int, height: int) -> bytes:
    """双线性缩放，任意目标尺寸。"""
    out = bytearray(width * height * 4)
    x_ratio = src_w / width if width else 1.0
    y_ratio = src_h / height if height else 1.0
    for y in range(height):
        sy = (y + 0.5) * y_ratio - 0.5
        sy = 0.0 if sy < 0 else sy
        y0 = int(sy)
        y1 = min(src_h - 1, y0 + 1)
        fy = sy - y0
        row0 = y0 * src_w * 4
        row1 = y1 * src_w * 4
        o_row = y * width * 4
        for x in range(width):
            sx = (x + 0.5) * x_ratio - 0.5
            sx = 0.0 if sx < 0 else sx
            x0 = int(sx)
            x1 = min(src_w - 1, x0 + 1)
            fx = sx - x0
            i00 = row0 + x0 * 4
            i01 = row0 + x1 * 4
            i10 = row1 + x0 * 4
            i11 = row1 + x1 * 4
            o_index = o_row + x * 4
            for channel in range(3):
                top = rgba[i00 + channel] * (1 - fx) + rgba[i01 + channel] * fx
                bottom = rgba[i10 + channel] * (1 - fx) + rgba[i11 + channel] * fx
                value = top * (1 - fy) + bottom * fy
                out[o_index + channel] = int(value + 0.5)
            out[o_index + 3] = 255
    return bytes(out)


def size(path: str) -> tuple[int, int]:
    """只读图片尺寸，不解码像素。"""
    if not _co_initialize():
        raise OSError("CoInitializeEx 失败")
    factory = c_void_p()
    ole32.CoCreateInstance(
        byref(CLSID_WICImagingFactory), None, CLSCTX_INPROC_SERVER,
        byref(IID_IWICImagingFactory), byref(factory),
    )
    if not factory:
        raise OSError("无法创建 WIC 工厂")
    decoder = c_void_p()
    frame = c_void_p()
    try:
        hr = _method(factory, 3, ctypes.c_long, c_wchar_p, c_void_p, c_uint,
                     c_int, POINTER(c_void_p))(
            factory, path, None, GENERIC_READ,
            WICDecodeMetadataCacheOnLoad, byref(decoder))
        if hr != 0 or not decoder:
            raise OSError(f"无法解码图片：{path}")
        hr = _method(decoder, 13, ctypes.c_long, c_uint,
                     POINTER(c_void_p))(decoder, 0, byref(frame))
        if hr != 0 or not frame:
            raise OSError("无法读取图片帧")
        width = c_uint()
        height = c_uint()
        _method(frame, 3, ctypes.c_long, POINTER(c_uint),
                POINTER(c_uint))(frame, byref(width), byref(height))
        return int(width.value), int(height.value)
    finally:
        for pointer in (frame, decoder, factory):
            try:
                _release(pointer)
            except Exception:
                pass


def cover(path: str, width: int, height: int):
    """按“铺满”方式缩放并居中裁剪，返回 (width, height, RGBA)。"""
    src_w, src_h = size(path)
    if src_w <= 0 or src_h <= 0:
        raise OSError("图片尺寸无效")
    scale = max(width / src_w, height / src_h)
    cover_w = max(width, int(round(src_w * scale)))
    cover_h = max(height, int(round(src_h * scale)))
    wide, tall, rgba = decode(path, cover_w, cover_h)
    left = max(0, (wide - width) // 2)
    top = max(0, (tall - height) // 2)
    out = bytearray(width * height * 4)
    for y in range(height):
        src_y = min(tall - 1, top + y)
        start = (src_y * wide + left) * 4
        out[y * width * 4:(y + 1) * width * 4] = rgba[start:start + width * 4]
    return width, height, bytes(out)
