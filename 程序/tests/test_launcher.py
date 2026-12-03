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
        # ---- 简洁启动：传 start_url 且 open_platforms=False 时只开控制台、不开任何平台页 ----
        opened_clean = []
        launched_urls = []
        real_find_edge = launcher.sysplat.find_edge
        launcher.sysplat.find_edge = lambda: "/fake/msedge"
        launcher.has_platform = lambda k, port=launcher.PORT: False
        launcher.open_tab = lambda u, port=launcher.PORT: (opened_clean.append(u), True)[1]
        launcher.debug_up = lambda port=launcher.PORT: False
        def _fake_launch(u, port=9222, **kw):
            launched_urls.append(u)
            launcher.debug_up = lambda port=launcher.PORT: True
            return None
        launcher.sysplat.launch_browser = _fake_launch
        os.environ.pop("AUTOPLAY_CDP_PORT", None)
        try:
            ok_clean = launcher.ensure_browser(None, start_url="http://127.0.0.1:8787/", open_platforms=False)
        finally:
            launcher.sysplat.find_edge = real_find_edge
        check("简洁启动只打开控制台", ok_clean is True and launched_urls == ["http://127.0.0.1:8787/"],
              (ok_clean, launched_urls))
        check("简洁启动不自动开任何课程平台页", opened_clean == [], opened_clean)

        # ---- 显式开启平台恢复（open_platforms=True）：只开所选/上次那 1 家，不再顺手补开另一家 ----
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
        launcher.ensure_browser(None, open_platforms=True)
        # 记录里是深链接，恢复时必须收敛成课程入口（深链接的 enc 会过期）
        want = ("https://mooc1.chaoxing.com/visit/stucoursemiddle"
                "?courseid=265876361&clazzid=151649446&vc=1")
        check("恢复到上次那门课（收敛成稳定入口）", want in opened, opened)
        check("单线程策略：不再顺手补开另一家首页",
              not any("uooc.net.cn" in u for u in opened), opened)
        check("恢复时给驱动打上 RESTORE_KEY",
              os.environ.get("AUTOPLAY_RESTORE_KEY") == "chaoxing",
              os.environ.get("AUTOPLAY_RESTORE_KEY"))

        # 显式指定平台：不听记录，且不打 RESTORE_KEY
        opened2 = []
        launcher.open_tab = lambda u, port=launcher.PORT: (opened2.append(u), True)[1]
        os.environ.pop("AUTOPLAY_RESTORE_KEY", None)
        launcher.ensure_browser("uooc", open_platforms=True)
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
        launcher.ensure_browser(None, open_platforms=True)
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

    # ---- 9) 恢复地址必须是"能反复打开"的课程入口 ----
    # 深链接（带 enc）会「enc校验失败」，登录页会「用户未登录」，
    # 两者都是 2026-10-25 实测到的"怎么都登录不上"的成因。
    deep = ("https://mooc1.chaoxing.com/mooc-ans/mycourse/studentstudy?"
            "chapterId=1212250729&courseId=265876361&clazzid=151387633&enc=2bcbb6b8")
    ent = launcher._to_course_entry(deep)
    check("深链接收敛成课程入口",
          ent == ("https://mooc1.chaoxing.com/visit/stucoursemiddle"
                  "?courseid=265876361&clazzid=151387633&vc=1"), ent)
    check("登录页不许当恢复地址",
          launcher._to_course_entry(
              "https://passport2.chaoxing.com/login?refer=https%3A%2F%2Fmooc1") == "")
    check("缺 clazzid 的残缺地址不认",
          launcher._to_course_entry(
              "https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId=1&courseId=265876361") == "")
    check("已经是入口的地址原样保留", launcher._to_course_entry(ent) == ent)

    # 旧 status.json 里存的是深链接时，last_session 也要收敛
    tmp2 = tempfile.mkdtemp(prefix="launch2-")
    real_dir = sysplat.app_dir
    try:
        with open(os.path.join(tmp2, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"platform_key": "chaoxing", "tab_url_full": deep,
                       "ts": time.time()}, f)
        sysplat.app_dir = lambda: tmp2
        k, u = launcher.last_session()
        check("旧记录里的深链接被收敛后再恢复", k == "chaoxing" and u == ent, (k, u))
        with open(os.path.join(tmp2, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"platform_key": "chaoxing",
                       "tab_url_full": "https://passport2.chaoxing.com/login?refer=x",
                       "ts": time.time()}, f)
        k2, u2 = launcher.last_session()
        check("记录只剩登录页时不恢复（交给首页兜底）", (k2, u2) == ("", ""), (k2, u2))
    finally:
        sysplat.app_dir = real_dir
        import shutil
        shutil.rmtree(tmp2, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
