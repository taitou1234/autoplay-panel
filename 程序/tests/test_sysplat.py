#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨平台支撑层回归（不真的弹窗、不真的发通知）。

覆盖 2026-10-25 修的 Windows 弹窗转义：正文只走环境变量，不拼进 PowerShell 串。

用法：python3 tests/test_sysplat.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import sysplat  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def main():
    calls = []
    real_run = sysplat.subprocess.run
    real_win, real_mac = sysplat.IS_WIN, sysplat.IS_MAC

    def fake_run(args, **kw):
        calls.append((list(args), dict(kw.get("env") or {})))

        class R(object):
            returncode = 0
            stdout = ""
            stderr = ""

        return R()

    try:
        sysplat.IS_WIN, sysplat.IS_MAC = True, False
        sysplat.subprocess.run = fake_run
        title = '标题带"引号"'
        msg = '第一行 " ; Start-Process calc; "\n第二行 & 符号'
        sysplat.alert_dialog(title, msg)
        for _ in range(50):
            if calls:
                break
            time.sleep(0.05)
        check("Windows 弹窗确实起了子进程", len(calls) == 1, len(calls))
        if calls:
            args, env = calls[0]
            joined = " ".join(args)
            check("命令串里没有正文", "Start-Process" not in joined and "第一行" not in joined, joined[-60:])
            check("命令串里没有标题", "标题带" not in joined)
            check("正文走环境变量", env.get("AP_MSG", "").startswith("第一行"), env.get("AP_MSG", "")[:30])
            check("换行被压成一行", "\n" not in env.get("AP_MSG", ""), repr(env.get("AP_MSG", ""))[:40])
            check("标题走环境变量", env.get("AP_TITLE") == title, env.get("AP_TITLE"))
    finally:
        sysplat.subprocess.run = real_run
        sysplat.IS_WIN, sysplat.IS_MAC = real_win, real_mac
        try:
            sysplat._dialog_lock.release()      # 万一线程没跑到 finally，别让后面的用例卡死
        except Exception:
            pass

    # ---- 浏览器启动参数：必须带"别把被遮挡的窗口当后台"的那几个开关 ----
    # 少了 WebContentsOcclusion，macOS 上视频被别的窗口挡住就会冻住不动
    # （2026-10-25 按 [卡死] 现场 + Chromium 源码定位）。
    calls2 = []

    def fake_popen(args, **kw):
        calls2.append(list(args))

        class R(object):
            returncode = 0

        return R()

    real_popen = sysplat.subprocess.Popen
    try:
        sysplat.subprocess.Popen = fake_popen
        sysplat.launch_browser("https://example.com/", port=9222, exe="/bin/echo")
    finally:
        sysplat.subprocess.Popen = real_popen
    # 取最后一次 Popen：launch_browser 里会先跑一遍 quit_browser_gracefully
    # （内部是 pgrep -f xxx），第一个调用不是浏览器本身。
    # 以前固定取 calls2[0]，抓到的是 pgrep，四项断言永远红 —— 不是功能回归，
    # 是这条测试自己看错了地方（2026-10-27 修）。
    joined = " ".join(calls2[-1]) if calls2 else ""
    check("拿到了浏览器自己的启动参数（不是 pgrep）",
          "--remote-debugging-port" in joined, joined[:80])
    check("启动参数含 WebContentsOcclusion(macOS 遮挡判定)",
          "WebContentsOcclusion" in joined, joined[-160:])
    check("启动参数含 CalculateNativeWinOcclusion(Windows 同款)",
          "CalculateNativeWinOcclusion" in joined)
    check("启动参数含 --disable-backgrounding-occluded-windows",
          "--disable-backgrounding-occluded-windows" in joined)
    check("启动参数含 --disable-renderer-backgrounding",
          "--disable-renderer-backgrounding" in joined)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
