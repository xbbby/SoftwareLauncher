"""软件启动器入口。双击 / 运行 `python main.py` 即可。"""

from __future__ import annotations

import ctypes
import os
import sys
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

APP_ID = "SoftwareLauncher.App.1"
WINDOW_TITLE = "软件启动器"


def _prepare_windows() -> None:
    """开启 DPI 感知（字体更清晰），并设置任务栏归属。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    # 任务栏按钮的图标要靠「显式 AUMID + 同 AUMID、带我们自己图标的开始菜单快捷方式」，
    # 只用窗口 WM_SETICON 的话任务栏还是显示 pythonw.exe 的图标。
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass
    try:
        from launcher import appicon

        icon = appicon.ensure_icon()
        if icon:
            import winreg

            key_path = r"Software\Classes\AppUserModelId\%s" % APP_ID
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                                     winreg.KEY_WRITE)
            try:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ,
                                  WINDOW_TITLE)
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, icon)
            finally:
                key.Close()
    except Exception:
        pass


def _deferred_shortcut() -> None:
    """后台补开始菜单快捷方式。

    快捷方式既是任务栏图标的来源，也是「固定到任务栏」的目标，但读写它要初始化
    COM，第一次要 ~180ms；这个成本不该挡在窗口出现之前，所以放到窗口起来后。
    """
    def work() -> None:
        try:
            from launcher import shortcut

            shortcut.ensure_start_menu_shortcut()
        except Exception:
            pass

    threading.Thread(target=work, name="sl-shortcut", daemon=True).start()


MUTEX_NAME = "SoftwareLauncher.SingleInstance.v1"
WINDOW_TITLE = "软件启动器"


def _already_running() -> bool:
    """命名互斥量检测多开；已经在跑就把旧窗口叫到最前面。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return False
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() != ERROR_ALREADY_EXISTS:
        # 让互斥量句柄跟着进程活着，退出时由系统回收
        globals()["_MUTEX_HANDLE"] = handle
        return False
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, WINDOW_TITLE)
    if hwnd:
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    return True


def main() -> int:
    if os.name != "nt":
        print("这个程序依赖 Windows 的快捷方式与图标接口。")
        return 1
    if _already_running():
        print("软件启动器已经在运行了，已把窗口叫到前台。")
        return 0
    _prepare_windows()
    from launcher.ui import LauncherApp

    app = LauncherApp()
    app.root.after(300, _deferred_shortcut)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
