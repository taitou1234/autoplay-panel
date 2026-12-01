#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键整理根目录：将旧版源码启动脚本归档到 scripts/ 并自动修正相对路径。

在项目根目录执行：
    python3 scripts/organize_root.py
"""
import os
import shutil
import stat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")

LEGACY_FILES = (
    "一键刷课.command",
    "一键退出.command",
    "一键刷课.bat",
    "一键退出.bat",
    "出问题点这个.bat",
    "start.bat",
)


def _patch_command(path):
    """移进 scripts/ 后，ROOT 指向项目根目录（dirname 的上一级）。"""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    old = 'ROOT="$(cd "$(dirname "$0")" && pwd)"'
    new = 'ROOT="$(cd "$(dirname "$0")/.." && pwd)"'
    if old in text:
        text = text.replace(old, new)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def _patch_bat(path):
    """移进 scripts/ 后，%~dp0 指向 scripts\\，把工作目录和路径切回上一级根目录。"""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if 'set "ROOT=' in text:
        return
    text = text.replace('cd /d "%~dp0"', 'for %%I in ("%~dp0..") do set "ROOT=%%~fI\\"\r\ncd /d "%ROOT%"')
    text = text.replace("%~dp0", "%ROOT%")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _chmod_x(path):
    if not os.path.isfile(path):
        return
    try:
        st = os.stat(path)
        os.chmod(path, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except Exception:
        pass


def main():
    os.makedirs(SCRIPTS, exist_ok=True)
    moved = []
    for name in LEGACY_FILES:
        src = os.path.join(ROOT, name)
        dst = os.path.join(SCRIPTS, name)
        if os.path.isfile(src):
            shutil.move(src, dst)
            if name.endswith(".command"):
                _patch_command(dst)
                _chmod_x(dst)
            elif name.endswith(".bat"):
                _patch_bat(dst)
            moved.append(name)

    for exe_sh in (
        os.path.join(ROOT, "build_mac.command"),
        os.path.join(SCRIPTS, "mac_unlock.command"),
    ):
        _chmod_x(exe_sh)

    if moved:
        print("[整理] 已将 %d 个旧脚本归档到 scripts/：%s" % (len(moved), "、".join(moved)))
    else:
        print("[整理] 根目录已是整洁状态，无需移动旧脚本。")
    print("[整理] 已为 build_mac.command 与 scripts/*.command 补齐可执行权限。")


if __name__ == "__main__":
    main()
