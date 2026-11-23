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

    # 6) 整体重复触发：什么都没在跑，返回 0
    write(os.path.join(DATA, "cdp-port.txt"), str(free_port()))
    rc = ex.main(["--quiet"])
    check("没在跑时重复触发仍返回 0", rc == 0, rc)

    # 7) 用户数据没被碰
    check("进度数据保留", os.path.exists(os.path.join(DATA, "progress.json"))
          and json.load(open(os.path.join(DATA, "progress.json")))["done"] == 42)
    check("记忆数据保留", os.path.exists(os.path.join(DATA, "memory.json")))

    # 8) 退出记录留了一行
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
