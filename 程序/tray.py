#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统托盘（Windows）与顶部菜单栏（macOS）常驻控制。

设计原则：
  - 仅依赖 pystray + Pillow（打进 PyInstaller 便携包）；源码裸跑若未安装则自动降级。
  - 必须在主线程调用 run_tray()（macOS Cocoa AppKit 硬性要求主线程跑事件循环）。
  - 菜单保持克制：版本号 / 打开看板(默认) / 重启驱动 / 打开数据目录 / 彻底退出。
"""
import os
import threading

import sysplat

try:
    import pystray
    from PIL import Image, ImageDraw
    _HAS_TRAY = True
except Exception:
    pystray = None
    Image = None
    ImageDraw = None
    _HAS_TRAY = False

_ICON_LOCK = threading.Lock()
_ACTIVE_ICON = None


def available():
    """当前环境是否支持系统托盘/菜单栏。"""
    if os.environ.get("AUTOPLAY_NO_TRAY", "").strip() in ("1", "true", "yes"):
        return False
    return _HAS_TRAY


def _load_icon_image():
    """优先加载打包资源里的专属图标；找不到时动态画一个干净的兜底图标。"""
    res = sysplat.res_dir()
    names = ("tray_mac.png", "tray.png", "app.png") if sysplat.IS_MAC else ("tray.png", "app.png")
    for name in names:
        p = os.path.join(res, "assets", name)
        if os.path.isfile(p):
            try:
                return Image.open(p).convert("RGBA")
            except Exception:
                pass
    # 兜底：64x64 蓝色圆角底 + 白色播放三角
    sz = 64
    img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if sysplat.IS_MAC:
        draw.ellipse((6, 6, 58, 58), outline=(0, 0, 0, 255), width=5)
        draw.polygon([(25, 19), (25, 45), (46, 32)], fill=(0, 0, 0, 255))
    else:
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(37, 99, 235, 255))
        draw.polygon([(24, 18), (24, 46), (46, 32)], fill=(255, 255, 255, 255))
    return img


def stop_tray():
    """从外部线程（如网页端 /app/quit）安全停止托盘，防止任务栏残留幽灵图标。"""
    global _ACTIVE_ICON
    with _ICON_LOCK:
        icon = _ACTIVE_ICON
        _ACTIVE_ICON = None
    if icon is not None:
        try:
            icon.visible = False
        except Exception:
            pass
        try:
            icon.stop()
        except Exception:
            pass


def run_tray(version, on_ready, on_open_panel, on_restart, on_open_data, on_quit):
    """在主线程启动托盘/菜单栏图标（阻塞直到退出）。"""
    global _ACTIVE_ICON
    if not available():
        return False

    def _safe_async(fn):
        def _wrap(_icon=None, _item=None):
            threading.Thread(target=fn, daemon=True).start()
        return _wrap

    def _do_quit(_icon=None, _item=None):
        def _bg():
            stop_tray()
            on_quit()
        threading.Thread(target=_bg, daemon=True, name="tray-quit").start()

    menu = pystray.Menu(
        pystray.MenuItem("挂机助手 v%s" % version, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("打开看板", _safe_async(on_open_panel), default=True),
        pystray.MenuItem("重启后台驱动", _safe_async(on_restart)),
        pystray.MenuItem("打开数据目录", _safe_async(on_open_data)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("彻底退出", _do_quit),
    )

    icon = pystray.Icon(
        "autoplay_panel",
        _load_icon_image(),
        "挂机助手 v%s" % version,
        menu,
    )
    with _ICON_LOCK:
        _ACTIVE_ICON = icon

    def _setup(ic):
        ic.visible = True
        threading.Thread(target=on_ready, daemon=True, name="tray-boot").start()

    try:
        icon.run(setup=_setup)
    finally:
        with _ICON_LOCK:
            if _ACTIVE_ICON is icon:
                _ACTIVE_ICON = None
    return True
