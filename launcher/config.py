"""配置与使用统计的持久化（%APPDATA%\\SoftwareLauncher\\config.json）。"""

from __future__ import annotations

import copy
import json
import os
import sys
import time

APP_NAME = "软件启动器"
APP_ID = "SoftwareLauncher"

# 打开“同时扫描程序文件”后额外识别的扩展名
PROGRAM_EXTENSIONS = {".exe", ".bat", ".cmd", ".msc", ".appref-ms"}

DEFAULTS = {
    "version": 1,
    "folder": "",
    "recursive": True,
    "extensions": [".lnk", ".url"],
    "scan_programs": False,
    "single_click": False,
    "minimize_on_launch": False,
    "theme": "dark",
    "sort": "recent",
    "hover_zoom": 1.15,
    "wallpaper": "",
    "wallpaper_dim": 0.25,
    "wallpaper_blur": 0.5,
    "font_scale": 1.0,
    "font_family": "",
    "font_color": "",
    "window": {"width": 1080, "height": 720, "x": None, "y": None, "zoomed": False},
    "aliases": {},
    "hidden": [],
    "stats": {},
    "icons": {},
    "categories": [],
    "category_of": {},
}


def app_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_ID)
    os.makedirs(path, exist_ok=True)
    return path


def project_dir() -> str:
    # 打包成单文件 exe 后 __file__ 指向临时解包目录，要改用 exe 自己所在的目录
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_apps_dir() -> str:
    """默认监控程序自带的 apps 文件夹，放快捷方式进去即可。"""
    path = os.path.join(project_dir(), "apps")
    os.makedirs(path, exist_ok=True)
    return path


def norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


class Config:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(app_dir(), "config.json")
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    # ------------------------------------------------------------------ #
    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
        except (OSError, ValueError):
            loaded = {}
        if not isinstance(loaded, dict):
            loaded = {}
        for key, value in loaded.items():
            if key == "window" and isinstance(value, dict):
                self.data["window"].update(value)
            elif key in DEFAULTS:
                self.data[key] = value
        if not self.data.get("folder"):
            self.data["folder"] = default_apps_dir()

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def __getitem__(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key, value) -> None:
        self.data[key] = value

    def get(self, key, default=None):
        return self.data.get(key, default)

    @property
    def folder(self) -> str:
        return self.data.get("folder") or default_apps_dir()

    def extensions(self) -> set[str]:
        raw = self.data.get("extensions") or DEFAULTS["extensions"]
        out = set()
        for item in raw:
            item = str(item).strip().lower()
            if not item:
                continue
            out.add(item if item.startswith(".") else "." + item)
        if self.data.get("scan_programs"):
            out |= PROGRAM_EXTENSIONS
        return out or {".lnk"}

    # ------------------------------------------------------------------ #
    # 使用统计
    # ------------------------------------------------------------------ #
    def _meta(self, path: str) -> dict:
        stats = self.data.setdefault("stats", {})
        key = norm(path)
        meta = stats.get(key)
        if not isinstance(meta, dict):
            meta = {}
            stats[key] = meta
        return meta

    def meta(self, path: str) -> dict:
        return self._meta(path)

    def record_launch(self, path: str) -> dict:
        meta = self._meta(path)
        meta["launches"] = int(meta.get("launches", 0)) + 1
        meta["last"] = time.time()
        self.save()
        return meta

    def toggle_pin(self, path: str) -> bool:
        meta = self._meta(path)
        meta["pinned"] = not bool(meta.get("pinned"))
        self.save()
        return bool(meta["pinned"])

    def set_alias(self, path: str, alias: str) -> None:
        aliases = self.data.setdefault("aliases", {})
        key = norm(path)
        alias = (alias or "").strip()
        if alias:
            aliases[key] = alias
        else:
            aliases.pop(key, None)
        self.save()

    def set_hidden(self, path: str, hidden: bool) -> None:
        items = self.data.setdefault("hidden", [])
        key = norm(path)
        if hidden and key not in items:
            items.append(key)
        elif not hidden and key in items:
            items.remove(key)
        self.save()

    def reset_window(self) -> None:
        self.data["window"] = copy.deepcopy(DEFAULTS["window"])
        self.save()

    # ------------------------------------------------------------------ #
    # 自定义图标
    # ------------------------------------------------------------------ #
    def icons(self) -> dict[str, dict]:
        data = self.data.setdefault("icons", {})
        return data if isinstance(data, dict) else {}

    def icon_spec(self, path: str) -> dict | None:
        spec = self.icons().get(norm(path))
        return spec if isinstance(spec, dict) else None

    def set_icon(self, path: str, file: str | None, index: int = 0) -> None:
        """记录某个快捷方式的自定义图标；file=None 表示恢复默认。"""
        data = self.icons()
        key = norm(path)
        if file:
            data[key] = {"file": file, "index": int(index)}
        else:
            data.pop(key, None)
        self.save()

    # ------------------------------------------------------------------ #
    # 分类
    # ------------------------------------------------------------------ #
    def categories(self) -> list[dict]:
        data = self.data.setdefault("categories", [])
        if not isinstance(data, list):
            data = []
            self.data["categories"] = data
        clean = [item for item in data if isinstance(item, dict) and item.get("id")]
        return clean

    def category(self, cid: str) -> dict | None:
        for item in self.categories():
            if item["id"] == cid:
                return item
        return None

    def add_category(self, name: str) -> dict:
        name = (name or "").strip() or "新分类"
        items = self.categories()
        used = {str(item.get("id")) for item in items}
        index = 1
        while f"c{index}" in used:
            index += 1
        item = {"id": f"c{index}", "name": name}
        items.append(item)
        self.data["categories"] = items
        self.save()
        return item

    def rename_category(self, cid: str, name: str) -> None:
        name = (name or "").strip()
        if not name:
            return
        for item in self.categories():
            if item["id"] == cid:
                item["name"] = name
                break
        self.save()

    def remove_category(self, cid: str) -> None:
        self.data["categories"] = [
            item for item in self.categories() if item["id"] != cid
        ]
        mapping = self.category_map()
        for key, value in list(mapping.items()):
            if value == cid:
                mapping.pop(key, None)
        self.save()

    def category_map(self) -> dict[str, str]:
        data = self.data.setdefault("category_of", {})
        if not isinstance(data, dict):
            data = {}
            self.data["category_of"] = data
        return data

    def category_of(self, path: str) -> str | None:
        return self.category_map().get(norm(path))

    def set_category(self, path: str, cid: str | None) -> None:
        mapping = self.category_map()
        key = norm(path)
        if cid and self.category(cid):
            mapping[key] = cid
        else:
            mapping.pop(key, None)
        self.save()
