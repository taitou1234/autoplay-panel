#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键退出（程序/exit.py）离线回归：假驱动 + 假看板 + 临时数据目录。

绝不碰 8787 / 9222 上真在跑的服务：所有 pid、端口、数据都放在临时目录。
覆盖：优雅停驱动（先送 stop 再退）、pid 复用不误杀、停看板、重复触发、
失败汇总、用户数据保留、双实例没跑时不误报。

用法：python3 tests/test_exit.py
"""
import http.server
import importlib.util
import json
import os
import shutil
import socket
import socketserver
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name,
                        ("  -> " + str(detail)) if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


TMP = tempfile.mkdtemp(prefix="autoplay-exit-test-")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
PORT, CDP = free_port(), free_port()
os.environ["AUTOPLAY_DATA_DIR"] = DATA
os.environ["AUTOPLAY_PORT"] = str(PORT)
os.environ["AUTOPLAY_CDP_PORT"] = str(CDP)

import sysplat  # noqa: E402

spec = importlib.util.spec_from_file_location("autoplay_exit", os.path.join(ROOT, "exit.py"))
ex = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ex)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def fake_proc(name, body):
    path = os.path.join(TMP, name)
    write(path, body)
    p = sysplat.popen_detached([sys.executable, path], cwd=TMP)
    return p


class Control(http.server.BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        Control.hits.append(self.path)
        # 真看板收到 stop 会写 control.json，假看板照做，驱动才读得到
        if "cmd=stop" in self.path:
            with open(os.path.join(DATA, "control.json"), "w", encoding="utf-8") as f:
                json.dump({"cmd": "stop", "ts": int(time.time())}, f)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


httpd = None
try:
    # 假看板：只接收 /control?cmd=stop
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), Control)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    write(os.path.join(DATA, "panel-url.txt"), "http://127.0.0.1:%d/" % PORT)
    write(os.path.join(DATA, "cdp-port.txt"), str(CDP))

    # 1) 用户数据先放好，跑完必须还在
    write(os.path.join(DATA, "progress.json"), '{"done": 42}')
    write(os.path.join(DATA, "memory.json"), '{"x": 1}')
    write(os.path.join(DATA, "courses.json"), '[{"id": "c1"}]')
    write(os.path.join(DATA, "settings.json"), '{"rate": 1.5}')

    # 2) 假驱动：像真驱动一样每 0.2 秒读一次 control.json，收到 stop 自己退
    dp = fake_proc("driver.py",
                   "import json,os,time\n"
                   "p=%r\n"
                   "end=time.time()+12\n"
                   "while time.time()<end:\n"
                   "    try:\n"
                   "        if json.load(open(p)).get('cmd')=='stop': break\n"
                   "    except Exception: pass\n"
                   "    time.sleep(0.2)\n" % os.path.join(DATA, "control.json"))
    write(os.path.join(DATA, "driver.pid"), str(dp.pid))
    # 父进程不 wait 的话子进程退出后会变僵尸，pid_alive 对它仍报活着
    threading.Thread(target=lambda: dp.wait(), daemon=True).start()
    time.sleep(0.6)
    ok, err = ex.stop_driver()
    check("优雅停驱动并先把 stop 送给看板",
          not err and "/control?cmd=stop" in " ".join(Control.hits), (ok, err, Control.hits))
    check("驱动进程已退出", not sysplat.pid_alive(dp.pid), dp.pid)
    check("driver.pid 已清掉", not os.path.exists(os.path.join(DATA, "driver.pid")))
    ok2, err2 = ex.stop_driver()
    check("重复停驱动不报错", not err2 and "没在跑" in ok2, (ok2, err2))

    # 3) pid 复用：pid 活着但命令行不是 driver —— 绝不能杀
    intruder = fake_proc("not_driver.py", "import time\ntime.sleep(30)\n")
    write(os.path.join(DATA, "driver.pid"), str(intruder.pid))
    time.sleep(0.5)
    ok3, err3 = ex.stop_driver()
    check("pid 被复用时不误杀别的进程", not err3 and sysplat.pid_alive(intruder.pid),
          (ok3, err3, sysplat.pid_alive(intruder.pid)))
    ex._unlink(os.path.join(DATA, "driver.pid"))
    sysplat.kill_pid(intruder.pid)

    # 4) 假看板/启动器：命令行含 launcher.py 才允许杀
    pp = fake_proc("launcher.py", "import time\ntime.sleep(90)\n")
    write(os.path.join(DATA, "panel.pid"), str(pp.pid))
    threading.Thread(target=lambda: pp.wait(), daemon=True).start()
    time.sleep(0.6)
    ok4, err4 = ex.stop_panel()
    check("看板/启动器被停掉", not err4 and not sysplat.pid_alive(pp.pid), (ok4, err4))
    check("panel.pid 已清掉", not os.path.exists(os.path.join(DATA, "panel.pid")))

    # 5) 失败汇总：kill 失败要说出来，不能假装成功
    pp2 = fake_proc("launcher.py", "import time\ntime.sleep(90)\n")
    write(os.path.join(DATA, "panel.pid"), str(pp2.pid))
    time.sleep(0.5)
    orig_kill = sysplat.kill_pid
    sysplat.kill_pid = lambda pid, tree=True: False
    try:
        ok5, err5 = ex.stop_panel()
    finally:
        sysplat.kill_pid = orig_kill
    check("停不掉时给出失败原因", bool(err5) and "pid" in err5, (ok5, err5))
    orig_kill(pp2.pid)

    # 6) 孤儿扫描兜底：没有 driver.pid 时通过进程表兜底清理孤儿驱动，绝不误杀无关脚本
    os.environ["AUTOPLAY_SCAN_ROOT"] = TMP
    ex._unlink(os.path.join(DATA, "control.json"))
    orphan_drv = fake_proc("driver.py",
                           "import json,os,time\n"
                           "p=%r\n"
                           "end=time.time()+20\n"
                           "while time.time()<end:\n"
                           "    try:\n"
                           "        if json.load(open(p)).get('cmd')=='stop': break\n"
                           "    except Exception: pass\n"
                           "    time.sleep(0.2)\n" % os.path.join(DATA, "control.json"))
    bystander = fake_proc("not_driver.py", "import time\ntime.sleep(30)\n")
    threading.Thread(target=lambda: orphan_drv.wait(), daemon=True).start()
    threading.Thread(target=lambda: bystander.wait(), daemon=True).start()
    time.sleep(0.5)
    # 故意不写 driver.pid，确认孤儿驱动确实在跑，再验证进程扫描兜底
    ex._unlink(os.path.join(DATA, "driver.pid"))
    alive_before = sysplat.pid_alive(orphan_drv.pid)
    ok_orph, err_orph = ex.stop_driver()
    check("无 driver.pid 时进程扫描兜底停掉孤儿驱动",
          alive_before and not err_orph and ("已停" in ok_orph or "强制结束" in ok_orph)
          and not sysplat.pid_alive(orphan_drv.pid), (alive_before, ok_orph, err_orph))
    check("进程扫描兜底不误杀同名后缀无关脚本", sysplat.pid_alive(bystander.pid))
    sysplat.kill_pid(bystander.pid)

    # 6.2) 孤儿看板扫描兜底 + exclude_pids 不误杀自己
    orphan_panel = fake_proc("serve.py", "import time\ntime.sleep(60)\n")
    keep_panel = fake_proc("launcher.py", "import time\ntime.sleep(60)\n")
    threading.Thread(target=lambda: orphan_panel.wait(), daemon=True).start()
    threading.Thread(target=lambda: keep_panel.wait(), daemon=True).start()
    time.sleep(0.5)
    ex._unlink(os.path.join(DATA, "panel.pid"))
    ok_op, err_op = ex.stop_panel(exclude_pids={keep_panel.pid})
    check("无 panel.pid 时进程扫描兜底停掉孤儿看板",
          not err_op and not sysplat.pid_alive(orphan_panel.pid), (ok_op, err_op))
    check("exclude_pids 保护当前看板不被误杀", sysplat.pid_alive(keep_panel.pid))
    sysplat.kill_pid(keep_panel.pid)

    # 6.3) 跨数据目录残留清理（模拟源码版与打包版混跑后的两个数据目录）
    DATA2 = os.path.join(TMP, "data_packaged")
    os.makedirs(DATA2, exist_ok=True)
    cross_drv = fake_proc("driver.py", "import time\ntime.sleep(60)\n")
    threading.Thread(target=lambda: cross_drv.wait(), daemon=True).start()
    write(os.path.join(DATA2, "driver.pid"), str(cross_drv.pid))
    orig_app_dirs = ex._app_dirs
    os.environ.pop("AUTOPLAY_SCAN_ROOT", None)
    ex._app_dirs = lambda: [DATA, DATA2]
    try:
        time.sleep(0.4)
        ok_cd, err_cd = ex.stop_driver()
        check("跨数据目录 driver.pid 也能停掉并清理",
              not err_cd and not sysplat.pid_alive(cross_drv.pid)
              and not os.path.exists(os.path.join(DATA2, "driver.pid")),
              (ok_cd, err_cd))
    finally:
        ex._app_dirs = orig_app_dirs

    # 6.4) caffeinate 清理：关联本程序驱动的 caffeinate 被清，用户无关 caffeinate 不动
    if sysplat.IS_MAC and shutil.which("caffeinate"):
        # a) caffeinate.pid 指向非 caffeinate 进程时不误杀
        innocent = fake_proc("sleep_other.py", "import time\ntime.sleep(30)\n")
        threading.Thread(target=lambda: innocent.wait(), daemon=True).start()
        write(os.path.join(DATA, "caffeinate.pid"), str(innocent.pid))
        time.sleep(0.4)
        ok_c0, err_c0 = ex.stop_caffeinate()
        check("caffeinate.pid 被复用为无关进程时不误杀",
              not err_c0 and sysplat.pid_alive(innocent.pid), (ok_c0, err_c0))
        sysplat.kill_pid(innocent.pid)

        # b) 无 caffeinate.pid 但关联 _SEEN_PIDS 的 caffeinate -dims -w <pid> 被清理；用户手动 caffeinate -d 不动
        import subprocess as _sp
        holder = fake_proc("holder.py", "import time\ntime.sleep(30)\n")
        threading.Thread(target=lambda: holder.wait(), daemon=True).start()
        our_caff = _sp.Popen(["caffeinate", "-dims", "-w", str(holder.pid)],
                             stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
        user_caff = _sp.Popen(["caffeinate", "-d", "-t", "30"],
                              stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
        threading.Thread(target=lambda: our_caff.wait(), daemon=True).start()
        threading.Thread(target=lambda: user_caff.wait(), daemon=True).start()
        time.sleep(0.4)
        ex._SEEN_PIDS.add(holder.pid)
        try:
            ok_c1, err_c1 = ex.stop_caffeinate()
            check("关联本程序的 caffeinate 无 pid 文件也能清理",
                  not err_c1 and not sysplat.pid_alive(our_caff.pid), (ok_c1, err_c1))
            check("用户手动开的 caffeinate 绝不误杀", sysplat.pid_alive(user_caff.pid))
        finally:
            ex._SEEN_PIDS.discard(holder.pid)
            sysplat.kill_pid(user_caff.pid, tree=False)
            sysplat.kill_pid(our_caff.pid, tree=False)
            sysplat.kill_pid(holder.pid)

    # 6.5) 打包态与源码态命令行边界识别（macOS .app / Windows .exe / 防路径名误匹配）
    old_iso_env = os.environ.pop("AUTOPLAY_DATA_DIR", None)
    try:
        check("识别 macOS 打包版驱动",
              ex._is_driver_cmd("/Applications/挂机助手.app/Contents/MacOS/挂机助手 --driver", strict=True))
        check("识别 Windows 打包版驱动",
              ex._is_driver_cmd(r"C:\Program Files\挂机助手\挂机助手.exe --driver", strict=True))
        check("识别 macOS 打包版看板",
              ex._is_panel_cmd("/Applications/挂机助手.app/Contents/MacOS/挂机助手", strict=True))
        check("打包版驱动不被误判为看板",
              not ex._is_panel_cmd("/Applications/挂机助手.app/Contents/MacOS/挂机助手 --driver", strict=True))
        check("源码目录名含「挂机助手」的无关脚本不被误判为看板",
              not ex._is_panel_cmd("python3 /Users/mac/Projects/挂机助手/程序/not_driver.py", strict=True))
        check("外项目 driver.py 不被全机扫描误判",
              not ex._is_driver_cmd("python3 /Users/mac/other_project/driver.py", strict=True))
    finally:
        if old_iso_env is not None:
            os.environ["AUTOPLAY_DATA_DIR"] = old_iso_env

    # 6.6) driver.py 自保逻辑单元测试（孤儿退出、Windows 热重载换 panel.pid 跟随、被新驱动取代）
    import driver as drv_mod
    old_dp, old_pp = drv_mod.DRIVER_PID_PATH, drv_mod.PANEL_PID_PATH
    drv_mod.DRIVER_PID_PATH = os.path.join(DATA, "driver.pid")
    drv_mod.PANEL_PID_PATH = os.path.join(DATA, "panel.pid")
    try:
        # 归属看板死亡：宽限期内不退，超过宽限期触发 orphan
        g = {"panel_pid": 999999, "missing_since": 0.0, "grace": 5.0}
        ex._unlink(drv_mod.DRIVER_PID_PATH)
        ex._unlink(drv_mod.PANEL_PID_PATH)
        r1, _ = drv_mod._check_self_guard(g, now=100.0)
        r2, _ = drv_mod._check_self_guard(g, now=103.0)
        r3, _ = drv_mod._check_self_guard(g, now=106.0)
        check("驱动孤儿检测：宽限期内等待，超时触发退出",
              r1 is None and r2 is None and r3 == "orphan", (r1, r2, r3))

        # 看板热重载换了新 PID：panel.pid 指向活看板时自动跟随，不误退
        live_p = fake_proc("launcher.py", "import time\ntime.sleep(30)\n")
        threading.Thread(target=lambda: live_p.wait(), daemon=True).start()
        write(drv_mod.PANEL_PID_PATH, str(live_p.pid))
        time.sleep(0.3)
        g2 = {"panel_pid": 999999, "missing_since": 100.0, "grace": 5.0}
        r_follow, _ = drv_mod._check_self_guard(g2, now=120.0)
        check("看板热重载换 PID 时驱动自动跟随不误退",
              r_follow is None and g2["panel_pid"] == live_p.pid, (r_follow, g2))
        sysplat.kill_pid(live_p.pid)
        ex._unlink(drv_mod.PANEL_PID_PATH)

        # 被新驱动取代：driver.pid 指向另一个存活驱动时自动退出
        new_d = fake_proc("driver.py", "import time\ntime.sleep(30)\n")
        threading.Thread(target=lambda: new_d.wait(), daemon=True).start()
        write(drv_mod.DRIVER_PID_PATH, str(new_d.pid))
        time.sleep(0.3)
        g3 = {"panel_pid": 0, "missing_since": 0.0, "grace": 5.0}
        r_rep, _ = drv_mod._check_self_guard(g3, now=200.0)
        check("driver.pid 被新驱动接管时旧驱动自保退出", r_rep == "replaced", r_rep)
        sysplat.kill_pid(new_d.pid)
        ex._unlink(drv_mod.DRIVER_PID_PATH)
    finally:
        drv_mod.DRIVER_PID_PATH, drv_mod.PANEL_PID_PATH = old_dp, old_pp

    # 7) 整体重复触发：什么都没在跑，返回 0
    write(os.path.join(DATA, "cdp-port.txt"), str(free_port()))
    rc = ex.main(["--quiet"])
    check("没在跑时重复触发仍返回 0", rc == 0, rc)

    # 8) 用户数据没被碰
    check("进度数据保留", os.path.exists(os.path.join(DATA, "progress.json"))
          and json.load(open(os.path.join(DATA, "progress.json")))["done"] == 42)
    check("记忆数据保留", os.path.exists(os.path.join(DATA, "memory.json")))
    check("课程数据保留", os.path.exists(os.path.join(DATA, "courses.json")))
    check("设置数据保留", os.path.exists(os.path.join(DATA, "settings.json")))

    # 9) 退出记录留了一行
    logp = os.path.join(DATA, "退出记录.txt")
    check("退出记录已写", os.path.exists(logp) and os.path.getsize(logp) > 0)

    print()
    print("结果：通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：", "、".join(FAIL))
    sys.exit(0 if not FAIL else 1)
finally:
    try:
        httpd.shutdown()
    except Exception:
        pass
    shutil.rmtree(TMP, ignore_errors=True)
