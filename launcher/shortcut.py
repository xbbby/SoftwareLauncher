"""给自己的启动器建一个带正确图标的开始菜单快捷方式。

任务栏按钮的图标来自窗口图标，但如果用户把程序「固定到任务栏」，Windows 用的
是快捷方式的图标——直接固定 pythonw.exe 的话就会显示 Python 的图标。
所以这里生成一条指向 pythonw main.py、图标用我们自己的 app.ico 的快捷方式。
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import POINTER, byref, c_int, c_uint, c_ushort, c_void_p, c_wchar_p

from . import appicon
from . import scanning

APP_ID = "SoftwareLauncher.App.1"

# PKEY_AppUserModel_ID —— 让这条快捷方式和窗口用同一个 AUMID，
# 这样任务栏按钮取的是快捷方式的图标（我们的 .ico），而不是 pythonw.exe 的图标。
_PKEY_AUMID_FMTID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
_PKEY_AUMID_PID = 5
_GUID_IID = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"  # IID_IPropertyStore
_GUID_FMTID = "00000000-0000-0000-C000-000000000046"  # IID_IUnknown 占位


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_uint),
        ("Data2", c_ushort),
        ("Data3", c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    cleaned = text.strip().lstrip("{").rstrip("}")
    parts = cleaned.split("-")
    data4 = bytes.fromhex("".join(parts[3:]))
    return _GUID(
        int(parts[0], 16),
        int(parts[1], 16),
        int(parts[2], 16),
        (ctypes.c_ubyte * 8)(*data4),
    )


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_ulong)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", c_ushort),
        ("wReserved1", c_ushort),
        ("wReserved2", c_ushort),
        ("wReserved3", c_ushort),
        ("pwszVal", c_void_p),
        ("_pad", ctypes.c_ulong),
    ]


def _method(pointer, index, restype, *argtypes):
    vtable = ctypes.cast(
        ctypes.cast(pointer, POINTER(c_void_p))[0], POINTER(c_void_p))
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtable[index])


def set_shortcut_app_id(lnk_path: str, app_id: str = APP_ID) -> bool:
    """把 .lnk 的 System.AppUserModel.ID 设成我们的 AUMID。"""
    try:
        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        ole32.CoInitializeEx(None, 0x2)
        store = c_void_p()
        hr = shell32.SHGetPropertyStoreFromParsingName(
            c_wchar_p(lnk_path), None, c_int(2),  # GPS_READWRITE
            byref(_guid(_GUID_IID)), byref(store))
        if hr != 0 or not store:
            return False
        try:
            key = _PROPERTYKEY(_guid(_PKEY_AUMID_FMTID), _PKEY_AUMID_PID)
            value = _PROPVARIANT()
            value.vt = 31  # VT_LPWSTR
            value.pwszVal = ctypes.cast(c_wchar_p(app_id), c_void_p)
            set_value = _method(store, 6, c_int,
                                POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT))
            commit = _method(store, 7, c_int)
            # S_FALSE(1) 也算成功：值已经是一样的
            if set_value(store, byref(key), byref(value)) < 0:
                return False
            if commit(store) < 0:
                return False
            return True
        finally:
            _method(store, 2, c_ulong)(store)
    except Exception:
        return False


def _pythonw() -> str:
    exe = sys.executable or ""
    if exe.lower().endswith("python.exe"):
        candidate = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.isfile(candidate):
            return candidate
    return exe


def _project_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def start_menu_lnk() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs")
    return os.path.join(folder, "软件启动器.lnk")


def read_app_id(lnk_path: str) -> str:
    """读回快捷方式里的 System.AppUserModel.ID（读不到返回空串）。"""
    try:
        from . import icons as _icons

        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)
        link = c_void_p()
        hr = ole32.CoCreateInstance(
            byref(_icons.CLSID_ShellLink), None, 1,
            byref(_icons.IID_IShellLinkW), byref(link))
        if hr != 0 or not link.value:
            return ""
        try:
            query = scanning._com_method(
                link, 0, c_int, POINTER(_icons.GUID), POINTER(c_void_p))
            persist = c_void_p()
            query(link, byref(_icons.IID_IPersistFile), byref(persist))
            if not persist.value:
                return ""
            try:
                load = scanning._com_method(
                    persist, 5, c_int, c_wchar_p, ctypes.c_ulong)
                load(persist, c_wchar_p(lnk_path), 0)
                store = c_void_p()
                query(link, byref(scanning._IID_IPropertyStore), byref(store))
                if not store.value:
                    return ""
                try:
                    get_value = scanning._com_method(
                        store, 5, c_int,
                        POINTER(scanning._PROPERTYKEY),
                        POINTER(scanning._PROPVARIANT))
                    value = scanning._PROPVARIANT()
                    get_value(store, byref(scanning._PKEY_APP_USER_MODEL_ID),
                              byref(value))
                    if value.vt == 31 and value.ptr:
                        return ctypes.cast(
                            value.ptr, ctypes.c_wchar_p).value or ""
                    return ""
                finally:
                    scanning._com_method(store, 2, ctypes.c_ulong)(store)
            finally:
                scanning._com_method(persist, 2, ctypes.c_ulong)(persist)
        finally:
            scanning._com_method(link, 2, ctypes.c_ulong)(link)
    except Exception:
        return ""


def _shortcut_target(lnk_path: str) -> str:
    """读快捷方式指向的目标（读不到返回空串）。"""
    try:
        info = scanning.ShortcutResolver().resolve(lnk_path)
        return str(info.get("target") or "")
    except Exception:
        return ""


def ensure_start_menu_shortcut() -> tuple[bool, str]:
    """保证开始菜单里有一条带我们 AUMID / 图标的快捷方式（任务栏图标靠它）。"""
    path = start_menu_lnk()
    exe = os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else ""
    if os.path.isfile(path) and read_app_id(path) == APP_ID:
        # 打包成 exe 后，旧快捷方式可能还指向 pythonw + main.py，要改成指向 exe
        if not exe or _same_path(_shortcut_target(path), exe):
            return True, path
    return create_start_menu_shortcut()


def _same_path(a: str, b: str) -> bool:
    return bool(a) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(
        os.path.abspath(b))


def create_start_menu_shortcut() -> tuple[bool, str]:
    """返回 (是否成功, 说明文字)。"""
    project = _project_dir()
    if getattr(sys, "frozen", False):
        target = os.path.abspath(sys.executable)
        arguments = ""
    else:
        entry = os.path.join(project, "main.py")
        if not os.path.isfile(entry):
            return False, "找不到 main.py"
        target = _pythonw()
        arguments = f'"{entry}"'
        if not os.path.isfile(target):
            return False, "找不到 pythonw.exe"
    icon = appicon.ensure_icon() or ""
    path = start_menu_lnk()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ok = scanning.create_shortcut(
        path,
        target,
        arguments=arguments,
        workdir=project,
        icon_file=icon,
        description="快捷方式自动识别启动器",
        app_id=APP_ID,
    )
    if not ok:
        return False, "写入快捷方式失败"
    return True, path
