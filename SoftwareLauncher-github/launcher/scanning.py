"""扫描文件夹，识别快捷方式/可执行文件，并解析 .lnk 的真实目标。"""

from __future__ import annotations

import ctypes
import os
import re
from dataclasses import dataclass, field
from ctypes import wintypes

from . import icons as _icons

ole32 = ctypes.WinDLL("ole32", use_last_error=True)
ole32.CoInitialize.argtypes = [ctypes.c_void_p]
ole32.CoInitialize.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(_icons.GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_icons.GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long

CLSCTX_INPROC_SERVER = 1
STGM_READ = 0
STGM_READWRITE = 2
MAX_PATH_LEN = 1024

DEFAULT_EXTENSIONS = (".lnk", ".exe", ".url", ".bat", ".cmd", ".msc", ".appref-ms")

# 扫描时忽略的文件
IGNORED_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
IGNORED_PREFIXES = ("~$", "._")
MAX_DEPTH = 4


@dataclass
class AppEntry:
    path: str
    name: str
    ext: str
    folder: str
    target: str = ""
    args: str = ""
    workdir: str = ""
    icon_location: str = ""
    mtime: float = 0.0
    size: int = 0
    icon: str = ""          # 已缓存 PNG 的路径
    launches: int = 0
    last_launched: float = 0.0
    pinned: bool = False
    alias: str = ""
    hidden: bool = False
    icon_custom: bool = False
    icon_ref: tuple = ()   # (图标来源文件, 序号)，用于按需渲染更大的图标

    @property
    def key(self) -> str:
        return os.path.normcase(os.path.abspath(self.path))

    @property
    def display_name(self) -> str:
        return self.alias or self.name

    @property
    def target_hint(self) -> str:
        if self.target:
            return self.target
        if self.ext == ".url":
            return self.url
        return self.path

    url: str = ""


# --------------------------------------------------------------------------- #
# .lnk 解析（IShellLinkW + IPersistFile）
# --------------------------------------------------------------------------- #

def _com_method(punk: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(
        punk, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    ).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtable[index])


class ShortcutResolver:
    """解析 .lnk：目标、参数、工作目录、自定义图标。"""

    def __init__(self) -> None:
        self.available = True
        try:
            ole32.CoInitialize(None)
        except Exception:
            self.available = False

    def resolve(self, path: str) -> dict[str, str]:
        if not self.available:
            return self._fallback(path)

        link = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(_icons.CLSID_ShellLink),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(_icons.IID_IShellLinkW),
            ctypes.byref(link),
        )
        if hr != 0 or not link.value:
            return self._fallback(path)

        persist = ctypes.c_void_p()
        result: dict[str, str] = {}
        try:
            query = _com_method(
                link,
                0,
                ctypes.c_long,
                ctypes.POINTER(_icons.GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )
            hr = query(
                link,
                ctypes.byref(_icons.IID_IPersistFile),
                ctypes.byref(persist),
            )
            if hr != 0 or not persist.value:
                return self._fallback(path)

            load = _com_method(persist, 5, ctypes.c_long, ctypes.c_wchar_p, wintypes.DWORD)
            if load(persist, path, STGM_READ) != 0:
                return self._fallback(path)

            get_path = _com_method(
                link,
                3,
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_wchar),
                ctypes.c_int,
                ctypes.c_void_p,
                wintypes.DWORD,
            )
            buf = ctypes.create_unicode_buffer(MAX_PATH_LEN)
            if get_path(link, buf, MAX_PATH_LEN, None, 0) == 0:
                result["target"] = buf.value

            get_args = _com_method(
                link, 10, ctypes.c_long, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int
            )
            if get_args(link, buf, MAX_PATH_LEN) == 0:
                result["args"] = buf.value

            get_wd = _com_method(
                link, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int
            )
            if get_wd(link, buf, MAX_PATH_LEN) == 0:
                result["workdir"] = buf.value

            get_icon = _com_method(
                link,
                16,
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_wchar),
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
            )
            icon_index = ctypes.c_int(0)
            if get_icon(link, buf, MAX_PATH_LEN, ctypes.byref(icon_index)) == 0:
                if buf.value:
                    result["icon_location"] = buf.value
        except Exception:
            return self._fallback(path)
        finally:
            vtable_release = None
            if persist.value:
                try:
                    vtable_release = _com_method(persist, 2, wintypes.ULONG)
                    vtable_release(persist)
                except Exception:
                    pass
            if link.value:
                try:
                    vtable_release = _com_method(link, 2, wintypes.ULONG)
                    vtable_release(link)
                except Exception:
                    pass
        return result or self._fallback(path)

    @staticmethod
    def _fallback(path: str) -> dict[str, str]:
        """COM 失败时，从二进制里挖出驱动盘路径做兜底。"""
        try:
            with open(path, "rb") as fh:
                data = fh.read(16384)
        except OSError:
            return {}
        candidates = re.findall(rb"[A-Za-z]:\\[^\x00]{2,240}?\.(?:exe|com|bat|cmd)", data)
        if candidates:
            text = candidates[0].decode("mbcs", "ignore")
            return {"target": text}
        return {}


def set_shortcut_icon(lnk_path: str, icon_file: str, index: int = 0) -> bool:
    """把自定义图标写进 .lnk 本身，资源管理器里也会显示新图标。"""
    try:
        ole32.CoInitialize(None)
    except Exception:
        pass

    link = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(_icons.CLSID_ShellLink),
        None,
        CLSCTX_INPROC_SERVER,
        ctypes.byref(_icons.IID_IShellLinkW),
        ctypes.byref(link),
    )
    if hr != 0 or not link.value:
        return False

    persist = ctypes.c_void_p()
    ok = False
    try:
        query = _com_method(
            link,
            0,
            ctypes.c_long,
            ctypes.POINTER(_icons.GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        if query(link, ctypes.byref(_icons.IID_IPersistFile), ctypes.byref(persist)) != 0:
            return False
        if not persist.value:
            return False

        load = _com_method(persist, 5, ctypes.c_long, ctypes.c_wchar_p, wintypes.DWORD)
        if load(persist, lnk_path, STGM_READWRITE) != 0:
            return False

        set_icon = _com_method(link, 17, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int)
        if set_icon(link, icon_file, int(index)) != 0:
            return False

        save = _com_method(persist, 6, ctypes.c_long, ctypes.c_wchar_p, wintypes.BOOL)
        ok = save(persist, lnk_path, True) == 0
    except Exception:
        ok = False
    finally:
        for punk in (persist, link):
            if punk.value:
                try:
                    _com_method(punk, 2, wintypes.ULONG)(punk)
                except Exception:
                    pass
    return ok


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _icons.GUID), ("pid", wintypes.DWORD)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("reserved1", wintypes.WORD),
        ("reserved2", wintypes.WORD),
        ("reserved3", wintypes.WORD),
        ("ptr", ctypes.c_void_p),
        ("pad", ctypes.c_void_p),
    ]


_IID_IPropertyStore = _icons._guid(
    0x886D8EEB, 0x8CF2, 0x4446, b"\x8d\x02\xcd\xba\x1d\xbd\xcf\x99")
_PKEY_APP_USER_MODEL_ID = _PROPERTYKEY(
    _icons._guid(0x9F4C2855, 0x9F79, 0x4B39,
                 b"\xa8\xd0\xe1\xd4\x2d\xe1\xd5\xf3"),
    5,
)


def _set_link_app_id(link, app_id: str) -> bool:
    """把 System.AppUserModel.ID 写进正在编辑的 ShellLink 对象。"""
    store = ctypes.c_void_p()
    try:
        query = _com_method(
            link, 0, ctypes.c_long,
            ctypes.POINTER(_icons.GUID),
            ctypes.POINTER(ctypes.c_void_p))
        if query(link, ctypes.byref(_IID_IPropertyStore),
                 ctypes.byref(store)) != 0 or not store.value:
            return False
        buffer = ctypes.create_unicode_buffer(app_id)
        value = _PROPVARIANT()
        value.vt = 31  # VT_LPWSTR
        value.ptr = ctypes.cast(buffer, ctypes.c_void_p)
        set_value = _com_method(
            store, 6, ctypes.c_long,
            ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT))
        commit = _com_method(store, 7, ctypes.c_long)
        if set_value(store, ctypes.byref(_PKEY_APP_USER_MODEL_ID),
                     ctypes.byref(value)) < 0:
            return False
        return commit(store) >= 0
    except Exception:
        return False
    finally:
        if store.value:
            try:
                _com_method(store, 2, wintypes.ULONG)(store)
            except Exception:
                pass


def create_shortcut(lnk_path: str, target: str, arguments: str = "",
                    workdir: str = "", icon_file: str = "",
                    description: str = "", app_id: str = "") -> bool:
    """新建一个 .lnk（目标 / 参数 / 工作目录 / 自定义图标 / 可选 AUMID）。"""
    try:
        ole32.CoInitialize(None)
    except Exception:
        pass

    link = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(_icons.CLSID_ShellLink),
        None,
        CLSCTX_INPROC_SERVER,
        ctypes.byref(_icons.IID_IShellLinkW),
        ctypes.byref(link),
    )
    if hr != 0 or not link.value:
        return False

    persist = ctypes.c_void_p()
    ok = False
    try:
        query = _com_method(
            link,
            0,
            ctypes.c_long,
            ctypes.POINTER(_icons.GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        if query(link, ctypes.byref(_icons.IID_IPersistFile), ctypes.byref(persist)) != 0:
            return False
        if not persist.value:
            return False

        set_path = _com_method(link, 20, ctypes.c_long, ctypes.c_wchar_p)
        set_args = _com_method(link, 11, ctypes.c_long, ctypes.c_wchar_p)
        set_dir = _com_method(link, 9, ctypes.c_long, ctypes.c_wchar_p)
        set_desc = _com_method(link, 7, ctypes.c_long, ctypes.c_wchar_p)
        set_icon = _com_method(link, 17, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int)
        set_show = _com_method(link, 15, ctypes.c_long, ctypes.c_int)

        if set_path(link, target) != 0:
            return False
        if arguments:
            set_args(link, arguments)
        if workdir:
            set_dir(link, workdir)
        if description:
            set_desc(link, description)
        if icon_file:
            set_icon(link, icon_file, 0)
        set_show(link, 1)  # SW_SHOWNORMAL

        if app_id:
            _set_link_app_id(link, app_id)

        save = _com_method(persist, 6, ctypes.c_long, ctypes.c_wchar_p, wintypes.BOOL)
        ok = save(persist, lnk_path, True) == 0
    except Exception:
        ok = False
    finally:
        for punk in (persist, link):
            if punk.value:
                try:
                    _com_method(punk, 2, wintypes.ULONG)(punk)
                except Exception:
                    pass
    return ok


def read_url_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.lower().startswith("url="):
                    return line[4:].strip()
    except OSError:
        pass
    return ""


# --------------------------------------------------------------------------- #
# 扫描
# --------------------------------------------------------------------------- #

def _natural_key(text: str):
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", text)
    ]


def _iter_files(folder: str, recursive: bool, exts: set[str]):
    folder = os.path.abspath(folder)
    base_depth = folder.rstrip("\\/").count(os.sep)
    for root, dirs, files in os.walk(folder):
        depth = root.rstrip("\\/").count(os.sep) - base_depth
        if not recursive:
            dirs[:] = []
        else:
            dirs[:] = [
                d for d in dirs
                if not d.startswith(".") and not d.startswith("~")
                and d.lower() not in {"node_modules", "__pycache__", "$recycle.bin"}
            ]
            if depth >= MAX_DEPTH:
                dirs[:] = []
        for name in files:
            lower = name.lower()
            if lower in IGNORED_NAMES or name.startswith(IGNORED_PREFIXES):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in exts:
                yield os.path.join(root, name)


def quick_signature(folders: list[str], exts: set[str], recursive: bool) -> tuple:
    """轻量签名：文件数 + 最大修改时间，用于判断是否需要重新扫描。"""
    count = 0
    newest = 0.0
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for path in _iter_files(folder, recursive, exts):
            try:
                st = os.stat(path)
            except OSError:
                continue
            count += 1
            newest = max(newest, st.st_mtime)
    return (count, round(newest, 3))


def scan(
    folders: list[str],
    extensions=DEFAULT_EXTENSIONS,
    recursive: bool = True,
    aliases: dict[str, str] | None = None,
    stats: dict[str, dict] | None = None,
    hidden: set[str] | None = None,
    load_icons: bool = True,
    icon_overrides: dict[str, dict] | None = None,
) -> list[AppEntry]:
    """扫描多个文件夹，返回去重后的程序列表（按名称自然排序）。"""
    exts = {e.lower() if e.startswith(".") else "." + e.lower() for e in extensions}
    aliases = aliases or {}
    stats = stats or {}
    hidden = hidden or set()
    overrides = icon_overrides or {}

    entries: dict[str, AppEntry] = {}
    resolver = ShortcutResolver()

    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        for path in _iter_files(folder, recursive, exts):
            key = os.path.normcase(os.path.abspath(path))
            if key in entries:
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue

            name = os.path.splitext(os.path.basename(path))[0]
            ext = os.path.splitext(path)[1].lower()
            entry = AppEntry(
                path=os.path.abspath(path),
                name=name,
                ext=ext,
                folder=os.path.abspath(folder),
                mtime=st.st_mtime,
                size=st.st_size,
            )

            if ext == ".lnk":
                info = resolver.resolve(entry.path)
                entry.target = info.get("target", "")
                entry.args = info.get("args", "")
                entry.workdir = info.get("workdir", "")
                entry.icon_location = info.get("icon_location", "")
            elif ext == ".url":
                entry.url = read_url_file(entry.path)

            meta = stats.get(key, {})
            entry.launches = int(meta.get("launches", 0) or 0)
            entry.last_launched = float(meta.get("last", 0) or 0)
            entry.pinned = bool(meta.get("pinned", False))
            entry.alias = aliases.get(key, "")
            entry.hidden = key in hidden

            if load_icons and not entry.hidden:
                entry.icon = _resolve_icon(entry) or ""

            custom = overrides.get(key)
            if load_icons and isinstance(custom, dict) and custom.get("file"):
                png = None
                index = int(custom.get("index") or 0)
                try:
                    png = _icons.get_icon_png_at(custom["file"], index)
                except Exception:
                    png = None
                if png:
                    entry.icon = png
                    entry.icon_custom = True
                    entry.icon_ref = (custom["file"], index)

            entries[key] = entry

    return sorted(
        entries.values(),
        key=lambda e: (_natural_key(e.display_name), e.ext),
    )


def _icon_source(entry: AppEntry) -> str:
    """优先使用目标程序 / 自定义图标的图标，避免快捷方式小箭头。"""
    if entry.icon_location:
        icon_path = entry.icon_location.strip('"')
        if os.path.isfile(icon_path):
            return icon_path
        if os.path.isfile(icon_path + ".ico"):
            return icon_path + ".ico"
    if entry.target and os.path.isfile(entry.target):
        return entry.target
    return entry.path


def _resolve_icon(entry: AppEntry) -> str | None:
    for candidate in (_icon_source(entry), entry.path):
        if not candidate:
            continue
        try:
            png = _icons.get_icon_png(candidate)
        except Exception:
            png = None
        if png:
            entry.icon_ref = (candidate, 0)
            return png
    return None


def files_in_folder(folder: str) -> list[str]:
    """调试/辅助：列出文件夹里被识别到的文件。"""
    if not os.path.isdir(folder):
        return []
    try:
        exts = {".lnk", ".exe", ".url", ".bat", ".cmd", ".msc", ".appref-ms"}
        return list(_iter_files(folder, True, exts))
    except OSError:
        return []
