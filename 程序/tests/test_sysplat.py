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

    import tempfile, shutil
    tmp_prof_launch = tempfile.mkdtemp(prefix="ap_launch_prof_")
    real_popen = sysplat.subprocess.Popen
    real_mode_env = os.environ.get("AUTOPLAY_BROWSER_PROFILE")
    try:
        os.environ["AUTOPLAY_BROWSER_PROFILE"] = "isolated"
        sysplat.subprocess.Popen = fake_popen
        sysplat.launch_browser("https://example.com/", port=9222,
                               profile=tmp_prof_launch, exe="/bin/echo")
    finally:
        sysplat.subprocess.Popen = real_popen
        if real_mode_env is None:
            os.environ.pop("AUTOPLAY_BROWSER_PROFILE", None)
        else:
            os.environ["AUTOPLAY_BROWSER_PROFILE"] = real_mode_env
        shutil.rmtree(tmp_prof_launch, ignore_errors=True)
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

    # ---- Windows 微信接收目录 / 超长路径自动回退到系统用户数据目录 ----
    real_win2 = sysplat.IS_WIN
    try:
        sysplat.IS_WIN = True
        check("识别新版微信目录 xwechat_files 为高风险目录",
              sysplat._is_risky_data_dir(r"C:\Users\GGC\Documents\xwechat_files\wxid_123\msg\file\挂机助手\程序"))
        check("识别旧版微信目录 WeChat Files 为高风险目录",
              sysplat._is_risky_data_dir(r"D:\Documents\WeChat Files\wxid_123\FileStorage\File\挂机助手\程序"))
        check("识别超长 Windows 路径为高风险目录",
              sysplat._is_risky_data_dir("C:\\" + "a" * 125))
        check("普通桌面短路径不触发高风险回退",
              not sysplat._is_risky_data_dir(r"C:\Users\GGC\Desktop\挂机助手\程序"))
        sysplat.IS_WIN = False
        check("非 Windows 平台不误判高风险目录",
              not sysplat._is_risky_data_dir("/Users/mac/xwechat_files/挂机助手/程序"))
    finally:
        sysplat.IS_WIN = real_win2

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

    # ---- _SafeStream 防终端断开 [Errno 5] Input/output error ----
    class _BrokenStream:
        def write(self, _s):
            raise OSError(5, "Input/output error")

        def flush(self):
            raise OSError(5, "Input/output error")

    safe_s = sysplat._SafeStream(_BrokenStream())
    try:
        n_w = safe_s.write("hello")
        safe_s.flush()
        check("_SafeStream 吞掉 EIO 写入与 flush 异常不崩", n_w == 5, n_w)
    except Exception as e:
        check("_SafeStream 吞掉 EIO 写入与 flush 异常不崩", False, repr(e))

    # ---- 启动前清理旧会话/崩溃标记/失效锁 + 运行中严格保护 ----
    import json as _json
    import sqlite3 as _sqlite3
    tmp_prof = tempfile.mkdtemp(prefix="ap_clean_prof_")
    try:
        def_dir = os.path.join(tmp_prof, "Default")
        sess_dir = os.path.join(def_dir, "Sessions")
        os.makedirs(sess_dir, exist_ok=True)
        with open(os.path.join(sess_dir, "Session_1001"), "wb") as fh:
            fh.write(b"old_session")
        with open(os.path.join(sess_dir, "Tabs_1001"), "wb") as fh:
            fh.write(b"old_tabs")
        with open(os.path.join(def_dir, "Current Session"), "wb") as fh:
            fh.write(b"legacy")
        prefs_p = os.path.join(def_dir, "Preferences")
        with open(prefs_p, "w", encoding="utf-8") as fh:
            _json.dump({"profile": {"exit_type": "Crashed"}, "session": {"restore_on_startup": 1}}, fh)
        # 1) 指向存活进程（当前测试 PID）的 SingletonLock：必须严格保护，什么都不动
        if not sysplat.IS_WIN:
            os.symlink("localhost-%d" % os.getpid(), os.path.join(tmp_prof, "SingletonLock"))
            check("运行中 profile 被 _profile_in_use 识别", sysplat._profile_in_use(tmp_prof))
            check("运行中 profile 不执行清理", not sysplat._clean_profile_for_launch(tmp_prof))
            check("运行中 Sessions 未被误删", os.path.isfile(os.path.join(sess_dir, "Session_1001")))
            os.remove(os.path.join(tmp_prof, "SingletonLock"))
            # 2) 指向已死亡 PID 的失效锁：应清理锁、旧会话并复位 Preferences
            os.symlink("localhost-999999", os.path.join(tmp_prof, "SingletonLock"))
        did_clean = sysplat._clean_profile_for_launch(tmp_prof)
        check("离线 profile 执行清理成功", did_clean)
        check("失效 SingletonLock 已清理", not os.path.lexists(os.path.join(tmp_prof, "SingletonLock")))
        check("旧 Sessions/Session_* 已清理", not os.path.exists(os.path.join(sess_dir, "Session_1001")))
        check("旧 Sessions/Tabs_* 已清理", not os.path.exists(os.path.join(sess_dir, "Tabs_1001")))
        check("旧 Current Session 已清理", not os.path.exists(os.path.join(def_dir, "Current Session")))
        with open(prefs_p, "r", encoding="utf-8") as fh:
            pd = _json.load(fh)
        check("Preferences exit_type 已复位 Normal",
              (pd.get("profile") or {}).get("exit_type") == "Normal", pd.get("profile"))
        check("Preferences restore_on_startup 已设为 5",
              (pd.get("session") or {}).get("restore_on_startup") == 5, pd.get("session"))
    finally:
        shutil.rmtree(tmp_prof, ignore_errors=True)

    # ---- 日常浏览器平台 Cookie 增量同步（只同步优课/学习通，且只新不旧） ----
    tmp_ck = tempfile.mkdtemp(prefix="ap_ck_test_")
    try:
        src_p = os.path.join(tmp_ck, "user_edge")
        dst_p = os.path.join(tmp_ck, "debug_edge")
        os.makedirs(os.path.join(src_p, "Default"), exist_ok=True)
        os.makedirs(os.path.join(dst_p, "Default"), exist_ok=True)

        def _init_ck_db(db_path, rows):
            c = _sqlite3.connect(db_path)
            c.execute(
                "CREATE TABLE cookies ("
                "host_key TEXT, name TEXT, path TEXT, top_frame_site_key TEXT, "
                "value TEXT, creation_utc INTEGER, last_access_utc INTEGER, last_update_utc INTEGER)"
            )
            c.executemany(
                "INSERT INTO cookies VALUES (?,?,?,?,?,?,?,?)", rows
            )
            c.commit()
            c.close()

        _init_ck_db(os.path.join(src_p, "Default", "Cookies"), [
            (".uooc.net.cn", "sid", "/", "", "new_uooc_token", 100, 500, 500),
            (".chaoxing.com", "UID", "/", "", "old_cx_token", 100, 200, 200),
            (".example.com", "track", "/", "", "ignore_me", 100, 999, 999),
        ])
        _init_ck_db(os.path.join(dst_p, "Default", "Cookies"), [
            (".uooc.net.cn", "sid", "/", "", "old_uooc_token", 100, 300, 300),
            (".chaoxing.com", "UID", "/", "", "newer_cx_token", 100, 600, 600),
        ])
        merged = sysplat.sync_platform_cookies_from_user(profile=dst_p, src_profile=src_p)
        check("增量同步仅写入较新的优课 Cookie（共 1 条）", merged == 1, merged)
        c_chk = _sqlite3.connect(os.path.join(dst_p, "Default", "Cookies"))
        got = {(r[0], r[1]): r[2] for r in c_chk.execute("SELECT host_key, name, value FROM cookies").fetchall()}
        c_chk.close()
        check("优课旧 Cookie 已更新为日常浏览器新值",
              got.get((".uooc.net.cn", "sid")) == "new_uooc_token", got)
        check("学习通较新 Cookie 保留不被日常旧值覆盖",
              got.get((".chaoxing.com", "UID")) == "newer_cx_token", got)
        check("无关站点 Cookie 不被同步",
              (".example.com", "track") not in got, got)

        # Windows Local State 密钥不同时安全跳过
        with open(os.path.join(src_p, "Local State"), "w", encoding="utf-8") as fh:
            _json.dump({"os_crypt": {"encrypted_key": "AAA"}}, fh)
        with open(os.path.join(dst_p, "Local State"), "w", encoding="utf-8") as fh:
            _json.dump({"os_crypt": {"encrypted_key": "BBB"}}, fh)
        _init_ck_db(os.path.join(src_p, "Default", "Cookies2"), [])
        check("os_crypt 密钥不一致时安全跳过合并",
              sysplat.sync_platform_cookies_from_user(profile=dst_p, src_profile=src_p) == 0)
    finally:
        shutil.rmtree(tmp_ck, ignore_errors=True)

    # ---- macOS .app 走原生 open -na 拉起（避免窗口焦点异常点不动） ----
    if sysplat.IS_MAC:
        tmp_app = tempfile.mkdtemp(prefix="ap_macapp_")
        tmp_p3 = tempfile.mkdtemp(prefix="ap_macprof_")
        calls_mac = []
        real_p = sysplat.subprocess.Popen
        real_env = os.environ.get("AUTOPLAY_BROWSER_PROFILE")
        try:
            fake_exe = os.path.join(tmp_app, "FakeEdge.app", "Contents", "MacOS", "FakeEdge")
            os.makedirs(os.path.dirname(fake_exe), exist_ok=True)
            with open(fake_exe, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.environ["AUTOPLAY_BROWSER_PROFILE"] = "isolated"
            sysplat.subprocess.Popen = lambda a, **k: (calls_mac.append(list(a)), None)[1]
            sysplat.launch_browser("http://127.0.0.1:8787/", port=9222, profile=tmp_p3, exe=fake_exe)
            cmd_m = calls_mac[-1] if calls_mac else []
            check("macOS .app 使用 open -na <bundle> --args 启动",
                  cmd_m[:4] == ["open", "-na", os.path.join(tmp_app, "FakeEdge.app"), "--args"],
                  cmd_m[:5])
            check("macOS open -na 完整传递调试端口与防遮挡参数",
                  "--remote-debugging-port=9222" in cmd_m
                  and any("WebContentsOcclusion" in x for x in cmd_m),
                  cmd_m)
        finally:
            sysplat.subprocess.Popen = real_p
            if real_env is None:
                os.environ.pop("AUTOPLAY_BROWSER_PROFILE", None)
            else:
                os.environ["AUTOPLAY_BROWSER_PROFILE"] = real_env
            shutil.rmtree(tmp_app, ignore_errors=True)
            shutil.rmtree(tmp_p3, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
