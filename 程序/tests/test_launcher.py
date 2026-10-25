#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动器回归：调试端口必须能被后续进程读到（不真开浏览器）。

覆盖 2026-10-25 修的坑：端口是从 cdp-port.txt 读回来的那次，
launcher 没把 AUTOPLAY_CDP_PORT 写进环境变量，看板/驱动退回 9222，
表现成「浏览器开着但驱动找不到标签页」。

用法：python3 tests/test_launcher.py
"""
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import launcher  # noqa: E402
import sysplat  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def main():
    tmp = tempfile.mkdtemp(prefix="launchtest-")
    real = (sysplat.app_dir, launcher.debug_up, launcher._port_busy,
            launcher.sysplat.launch_browser, launcher.has_platform, launcher.open_tab)
    old_env = os.environ.pop("AUTOPLAY_CDP_PORT", None)
    try:
        sysplat.app_dir = lambda: tmp
        launcher.debug_up = lambda port=launcher.PORT: port == 9225   # 9225 上已有调试实例
        launcher._port_busy = lambda port: False
        launcher.sysplat.launch_browser = lambda *a, **k: None
        launcher.has_platform = lambda k, port=launcher.PORT: True
        launcher.open_tab = lambda u, port=launcher.PORT: True

        # 上次换过口：cdp-port.txt 记着 9225
        with open(os.path.join(tmp, "cdp-port.txt"), "w", encoding="utf-8") as f:
            f.write("9225")

        ok = launcher.ensure_browser("uooc")
        check("ensure_browser 成功", ok is True, ok)
        check("端口从记录文件读回 9225", os.environ.get("AUTOPLAY_CDP_PORT") == "9225",
              os.environ.get("AUTOPLAY_CDP_PORT"))
        check("记录文件仍是 9225",
              open(os.path.join(tmp, "cdp-port.txt"), encoding="utf-8").read().strip() == "9225")

        # 端口被别的软件占着 → 自动换口，换完也要写进环境变量
        os.environ.pop("AUTOPLAY_CDP_PORT", None)
        with open(os.path.join(tmp, "cdp-port.txt"), "w", encoding="utf-8") as f:
            f.write("9222")
        launcher.debug_up = lambda port=launcher.PORT: port == 9223
        launcher._port_busy = lambda port: port == 9222
        launcher.sysplat.launch_browser = lambda *a, **k: None
        ok2 = launcher.ensure_browser("uooc")
        check("占用时自动换口的路径仍能成功", ok2 is True, ok2)
        check("换口后环境变量同步 9223", os.environ.get("AUTOPLAY_CDP_PORT") == "9223",
              os.environ.get("AUTOPLAY_CDP_PORT"))
        # ---- 「记住上次那家 + 那一页」+「另一家也开着」 ----
        opened = []
        launcher.has_platform = lambda k, port=launcher.PORT: False
        launcher.open_tab = lambda u, port=launcher.PORT: (opened.append(u), True)[1]
        launcher.debug_up = lambda port=launcher.PORT: True
        course = ("https://mooc1.chaoxing.com/mycourse/studentstudy?"
                  "chapterId=1212250729&courseId=265876361&clazzid=151649446&enc=x")
        with open(os.path.join(tmp, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"platform_key": "chaoxing", "tab_url_full": course,
                       "ts": time.time()}, f)

        os.environ.pop("AUTOPLAY_CDP_PORT", None)
        os.environ.pop("AUTOPLAY_RESTORE_KEY", None)
        launcher.ensure_browser(None)          # 不带平台 = 按上次记录恢复
        check("恢复到上次那一页（地址没被截断）", course in opened, opened)
        check("另一家首页也开着", any("uooc.net.cn" in u for u in opened), opened)
        check("恢复时给驱动打上 RESTORE_KEY",
              os.environ.get("AUTOPLAY_RESTORE_KEY") == "chaoxing",
              os.environ.get("AUTOPLAY_RESTORE_KEY"))

        # 显式指定平台：不听记录，且不打 RESTORE_KEY
        opened2 = []
        launcher.open_tab = lambda u, port=launcher.PORT: (opened2.append(u), True)[1]
        os.environ.pop("AUTOPLAY_RESTORE_KEY", None)
        launcher.ensure_browser("uooc")
        check("显式指定平台时不恢复 chaoxing",
              not any("chaoxing" in u and "studentstudy" in u for u in opened2), opened2)
        check("显式指定平台时不打 RESTORE_KEY",
              os.environ.get("AUTOPLAY_RESTORE_KEY") in (None, ""),
              os.environ.get("AUTOPLAY_RESTORE_KEY"))

        # 记录太旧（超过 24 小时）就不恢复
        opened3 = []
        launcher.open_tab = lambda u, port=launcher.PORT: (opened3.append(u), True)[1]
        with open(os.path.join(tmp, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"platform_key": "chaoxing", "tab_url_full": course,
                       "ts": time.time() - 26 * 3600}, f)
        launcher.ensure_browser(None)
        check("旧记录不恢复（退到平台首页）",
              not any("studentstudy" in u for u in opened3), opened3)
    finally:
        (sysplat.app_dir, launcher.debug_up, launcher._port_busy,
         launcher.sysplat.launch_browser, launcher.has_platform, launcher.open_tab) = real
        os.environ.pop("AUTOPLAY_CDP_PORT", None)
        if old_env is not None:
            os.environ["AUTOPLAY_CDP_PORT"] = old_env
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
