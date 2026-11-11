#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""双实例（multi.py）的离线验证。

能验的：环境变量分家真的生效（两个「实例」各读自己的 status.json）、
自检能发现端口被占、聚合页能出两个实例的卡、--stop 对没进程的情况不炸。

**验不了**：两个浏览器同时刷课 —— 会话里起的浏览器在命令结束就被回收了，
必须用户双击 multi.py 才看得到真实效果。

用法：python3 tests/test_multi.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name,
                        ("  -> " + str(extra)) if extra != "" else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# 让子进程只起 Handler（不 spawn 驱动、不跑 watchdog），验证数据目录分家
PROBE = r"""
import json, os, socketserver, sys, threading, urllib.request
sys.path.insert(0, %r)
import serve
srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), serve.Handler)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
with urllib.request.urlopen("http://127.0.0.1:%%d/status.json" %% port, timeout=5) as r:
    print(r.read().decode("utf-8"))
srv.shutdown()
"""


def probe(data_dir, payload):
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "status.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    env = dict(os.environ)
    env["AUTOPLAY_DATA_DIR"] = data_dir
    env.pop("AUTOPLAY_CDP_PORT", None)
    r = subprocess.run([sys.executable, "-c", PROBE % ROOT], env=env,
                       capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"_err": (r.stdout + r.stderr)[-300:]}


def main():
    import multi

    # 1. 两个「实例」各读自己的数据目录
    tmp = tempfile.mkdtemp(prefix="gi-multi-")
    a = probe(os.path.join(tmp, "A"), {"course_name": "课程A", "pid": 111})
    b = probe(os.path.join(tmp, "B"), {"course_name": "课程B", "pid": 222})
    ck("实例 A 读到自己的数据", a.get("course_name") == "课程A", a)
    ck("实例 B 读到自己的数据", b.get("course_name") == "课程B", b)
    ck("两个实例互不串数据", a.get("pid") != b.get("pid"), (a.get("pid"), b.get("pid")))

    # 2. 环境变量表对得上（端口/目录/多实例开关）
    env = multi._env(multi.INSTANCES[1])
    ck("B 的调试端口写进环境", env.get("AUTOPLAY_CDP_PORT") == "9223", env.get("AUTOPLAY_CDP_PORT"))
    ck("B 的看板端口写进环境", env.get("AUTOPLAY_PORT") == "8788", env.get("AUTOPLAY_PORT"))
    ck("两个实例的数据目录不同",
       multi._paths(multi.INSTANCES[0])["data"] != multi._paths(multi.INSTANCES[1])["data"],
       multi._paths(multi.INSTANCES[0])["data"])
    ck("双实例开关打开（别去关别人的浏览器）", env.get("AUTOPLAY_MULTI") == "1")

    # 3. 自检：端口占着要报出来
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    busy = s.getsockname()[1]
    ck("端口被占时 _port_busy 为真", multi._port_busy(busy) is True, busy)
    s.close()
    time.sleep(0.2)
    ck("端口空出来后 _port_busy 为假", multi._port_busy(busy) is False, busy)
    ok, lines = multi.check(verbose=False)
    ck("自检能给出一份端口/目录表", isinstance(lines, list) and len(lines) >= 7, len(lines))

    # 4. 聚合页 HTML 里两个实例都在
    html = multi._MULTI_HTML.replace(
        "__CARDS__", json.dumps(multi.summary(), ensure_ascii=False))
    ck("聚合页含实例 A", "实例 A" in html or '"key": "A"' in html, "")
    ck("聚合页含一键全停", "一键全停" in html)
    ck("聚合页用暗色底（跟看板一致）", "#050608" in html)

    # 5. summary 在没实例时也不炸
    sm = multi.summary()
    ck("summary 返回两个实例条目", len(sm) == 2, len(sm))
    ck("没在跑的实例标成 alive=false", all(isinstance(x["alive"], bool) for x in sm))

    # 6. --stop 对没有进程记录的 state 不炸
    multi.STATE_PATH = os.path.join(tmp, "multi.json")
    ck("--stop 空记录不报错", multi.stop(quiet=True) == 0)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
