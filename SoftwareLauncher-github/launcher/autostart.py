"""开机自启动（写 HKCU 的 Run 键，不需要管理员权限）。"""

from __future__ import annotations

import os
import sys
import winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "SoftwareLauncher"


def _script_path() -> str:
    """入口脚本：打包成 exe 时就是自己，否则是项目根目录的 main.py。"""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "main.py")


def command() -> str:
    """注册表里要写的命令行。python 用 pythonw 启动，避免黑框。"""
    script = _script_path()
    if getattr(sys, "frozen", False):
        return f'"{script}"'
    exe = sys.executable or "pythonw.exe"
    base, ext = os.path.splitext(exe)
    if os.path.basename(base).lower() == "python":
        windowless = base + "w" + ext
        if os.path.exists(windowless):
            exe = windowless
    return f'"{exe}" "{script}"'


def is_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, APP_NAME)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return bool(value)


def enable() -> tuple[bool, str]:
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command())
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"
    return True, ""


def disable() -> tuple[bool, str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, APP_NAME)
    except FileNotFoundError:
        return True, ""
    except OSError as exc:
        return False, f"删除注册表项失败：{exc}"
    return True, ""


def set_enabled(value: bool) -> tuple[bool, str]:
    return enable() if value else disable()
