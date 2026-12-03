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

    # ---- 数据目录分家 + 老数据自动搬家（2026-11-30 双端打包） ----
    import tempfile, shutil
    tmp_root = tempfile.mkdtemp(prefix="ap_sysplat_test_")
    try:
        legacy = os.path.join(tmp_root, "legacy_app")
        user_root = os.path.join(tmp_root, "user_root")
        os.makedirs(legacy, exist_ok=True)
        os.makedirs(user_root, exist_ok=True)
        with open(os.path.join(legacy, "notify.json"), "w", encoding="utf-8") as fh:
            fh.write('{"bark":{"key":"old_key"}}')
        with open(os.path.join(legacy, "settings.json"), "w", encoding="utf-8") as fh:
            fh.write('{"rate":1.5}')
        dst = os.path.join(user_root, sysplat.APP_LABEL)
        os.makedirs(dst, exist_ok=True)
        with open(os.path.join(dst, "settings.json"), "w", encoding="utf-8") as fh:
            fh.write('{"rate":2.0}')
        n_copied = sysplat._migrate_legacy_data(legacy, dst)
        check("老数据自动迁移只补缺不覆盖", n_copied == 1, n_copied)
        check("notify.json 已迁入用户数据目录",
              os.path.isfile(os.path.join(dst, "notify.json")))
        with open(os.path.join(dst, "settings.json"), encoding="utf-8") as fh:
            check("已有新配置不被旧文件覆盖", "2.0" in fh.read())
        check("源文件保留不删除", os.path.isfile(os.path.join(legacy, "notify.json")))
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    # ---- list_processes / all_app_dirs / 防休眠生命周期（2026-12-02 防孤儿修复） ----
    procs = sysplat.list_processes()
    me = os.getpid()
    check("list_processes 返回当前进程", any(p == me for p, _, _ in procs), len(procs))

    tmp_iso = tempfile.mkdtemp(prefix="ap_iso_test_")
    old_data_env = os.environ.get("AUTOPLAY_DATA_DIR")
    try:
        os.environ["AUTOPLAY_DATA_DIR"] = tmp_iso
        dirs_iso = sysplat.all_app_dirs()
        check("隔离模式下 all_app_dirs 仅返回隔离目录",
              len(dirs_iso) == 1 and os.path.realpath(dirs_iso[0]) == os.path.realpath(tmp_iso),
              dirs_iso)
        if sysplat.IS_MAC and sysplat.shutil.which("caffeinate"):
            ok_sleep = sysplat.prevent_sleep("unit_test")
            st_sleep = sysplat.sleep_state()
            caff_pid = st_sleep.get("pid", 0)
            caff_file = os.path.join(tmp_iso, "caffeinate.pid")
            check("macOS prevent_sleep 启动 caffeinate 并写入 pid 文件",
                  ok_sleep and caff_pid > 0 and sysplat.pid_alive(caff_pid)
                  and os.path.isfile(caff_file)
                  and open(caff_file, encoding="utf-8").read().strip() == str(caff_pid),
                  (ok_sleep, st_sleep, os.path.isfile(caff_file)))
            sysplat.allow_sleep()
            time.sleep(0.2)
            check("macOS allow_sleep 终止 caffeinate 并清理 pid 文件",
                  (not sysplat.sleep_state().get("held"))
                  and (not sysplat.pid_alive(caff_pid))
                  and (not os.path.exists(caff_file)),
                  (sysplat.sleep_state(), sysplat.pid_alive(caff_pid), os.path.exists(caff_file)))
    finally:
        sysplat.allow_sleep()
        if old_data_env is None:
            os.environ.pop("AUTOPLAY_DATA_DIR", None)
        else:
            os.environ["AUTOPLAY_DATA_DIR"] = old_data_env
        shutil.rmtree(tmp_iso, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
