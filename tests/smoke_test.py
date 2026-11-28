"""开发自检：图标提取、快捷方式扫描、文件签名检测。

用法：python tests/smoke_test.py
"""

from __future__ import annotations

import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from launcher import config as cfgmod  # noqa: E402
from launcher import scanning  # noqa: E402


def main() -> int:
    cfg = cfgmod.Config()
    folder = cfg.folder
    print("监视文件夹:", folder)
    if not os.path.isdir(folder):
        print("RESULT: FAIL - 文件夹不存在")
        return 2

    entries = scanning.scan(
        [folder], extensions=cfg.extensions(), recursive=bool(cfg["recursive"])
    )
    print(f"识别到 {len(entries)} 个快捷方式")
    for entry in entries:
        icon_state = "OK" if entry.icon and os.path.isfile(entry.icon) else "--"
        name = entry.display_name
        pad = " " * max(1, 18 - len(name) * 2)
        print(f"  [{icon_state}] {name}{pad}{entry.ext:<6}{entry.target_hint}")

    signature = scanning.quick_signature(
        [folder], cfg.extensions(), bool(cfg["recursive"])
    )
    print("文件签名:", signature)
    print("RESULT:", "PASS" if entries else "EMPTY")
    return 0 if entries else 2


if __name__ == "__main__":
    raise SystemExit(main())
