"""把窗口登记成「任务栏成员」，并确保任务栏按钮用我们自己的图标。

Tk 窗口默认会出现在任务栏，但在某些环境（自定义 Dock、AUMID 不一致、
窗口从 hidden 状态直接 deiconify）下按钮会缺图标或干脆不出现。
这里用 ITaskbarList::AddTab 显式登记，并补上 WS_EX_APPWINDOW。
"""

from __future__ import annotations

import ctypes

GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

CLSID_TaskbarList = "{56FDF344-FD6D-11D0-958A-006097C9A090}"
IID_ITaskbarList = "{56FDF342-FD6D-11D0-958A-006097C9A090}"
CLSCTX_INPROC_SERVER = 1


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    digits = text.strip("{}").replace("-", "")
    data4 = (ctypes.c_ubyte * 8)(*bytes.fromhex(digits[16:32]))
    return _GUID(int(digits[0:8], 16), int(digits[8:12], 16),
                 int(digits[12:16], 16), data4)


def _method(pointer, index, restype, *argtypes):
    vtable = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0],
                         ctypes.POINTER(ctypes.c_void_p))
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtable[index])


def _release(pointer):
    try:
        _method(pointer, 2, ctypes.c_ulong)(pointer)
    except Exception:
        pass


def _co_initialize():
    try:
        hr = ctypes.windll.ole32.CoInitializeEx(None, 0x2)
        return hr in (0, 1, -2147417850)  # S_OK / S_FALSE / RPC_E_CHANGED_MODE
    except Exception:
        return False


def root_hwnd(widget):
    """拿到 Tk 控件所属的顶层窗口句柄。"""
    user32 = ctypes.windll.user32
    user32.GetAncestor.restype = ctypes.c_void_p
    return int(user32.GetAncestor(int(widget.winfo_id()), GA_ROOT) or 0)


def make_app_window(hwnd: int) -> bool:
    """补上 WS_EX_APPWINDOW、去掉 WS_EX_TOOLWINDOW（否则不会出现在任务栏）。"""
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.restype = ctypes.c_long
        ex = user32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
        wanted = (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        if wanted != ex:
            user32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, wanted)
        return True
    except Exception:
        return False


def add_tab(hwnd: int) -> bool:
    """ITaskbarList::AddTab —— 显式把窗口加进任务栏。"""
    if not hwnd or not _co_initialize():
        return False
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.restype = ctypes.c_long
    clsid = _guid(CLSID_TaskbarList)
    iid = _guid(IID_ITaskbarList)
    obj = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_INPROC_SERVER,
                                ctypes.byref(iid), ctypes.byref(obj))
    if hr != 0 or not obj:
        return False
    try:
        _method(obj, 3, ctypes.c_long)(obj)                 # HrInit
        _method(obj, 4, ctypes.c_long, ctypes.c_void_p)(    # AddTab
            obj, ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False
    finally:
        _release(obj)


def register(widget) -> bool:
    """一步完成：取句柄 → 补样式 → 登记任务栏。"""
    try:
        hwnd = root_hwnd(widget)
    except Exception:
        return False
    ok_style = make_app_window(hwnd)
    ok_tab = add_tab(hwnd)
    return bool(hwnd) and (ok_style or ok_tab)
