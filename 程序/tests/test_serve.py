#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板服务（serve.py）离线回归：只测不依赖驱动/浏览器的部分。

覆盖 2026-10-25 修的三处：
  · read_ui 只发 ui/ 下的静态资源（/ui/notify.json 必须读不到）
  · Host 只认 127.0.0.1/localhost + 本进程端口（挡 DNS rebinding）
  · /control 带跨站 Origin 一律 403
另外顺手验 keep-alive（HTTP/1.1）和 tail() 的回读结果。

用法：python3 tests/test_serve.py
"""
import http.client
import json
import os
import socketserver
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import serve  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def start_server():
    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), serve.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def req(port, path, method="GET", headers=None, body=None, conn=None):
    c = conn or http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": "127.0.0.1:%d" % port}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    return r.status, data, c


def main():
    srv, port = start_server()
    try:
        # --- 1) 静态资源白名单 ---
        st, body, _ = req(port, "/ui/notify.json")
        check("/ui/notify.json 已拒绝", st == 404, "HTTP %s" % st)
        st, body, _ = req(port, "/ui/cdp.py")
        check("/ui/cdp.py 已拒绝", st == 404, "HTTP %s" % st)
        st, body, _ = req(port, "/ui/../notify.json")
        check("/ui/../notify.json 已拒绝", st == 404, "HTTP %s" % st)
        st, body, _ = req(port, "/ui/index.css")
        check("/ui/index.css 仍可读", st == 200 and len(body) > 0, "HTTP %s, %d bytes" % (st, len(body)))

        # --- 2) Host 校验 ---
        st, body, _ = req(port, "/status.json", headers={"Host": "evil.example:%d" % port})
        check("伪造 Host 被拒", st == 403, "HTTP %s" % st)
        st, body, _ = req(port, "/status.json")
        check("正常 Host 可读状态", st == 200, "HTTP %s" % st)
        st, body, _ = req(port, "/status.json", headers={"Host": "localhost:%d" % port})
        check("localhost Host 可读", st == 200, "HTTP %s" % st)

        # --- 3) /control 跨站拦截 ---
        st, body, _ = req(port, "/control?cmd=__probe__", headers={"Origin": "http://evil.example"})
        check("跨站 GET /control 被拒", st == 403, "HTTP %s" % st)
        st, body, _ = req(port, "/control?cmd=__probe__")
        check("本机 GET /control 放行(未知命令 400)", st == 400, "HTTP %s" % st)
        st, body, _ = req(port, "/notify", method="POST",
                          headers={"Origin": "http://evil.example",
                                   "Content-Type": "application/json"},
                          body=json.dumps({"enabled": True}))
        check("跨站 POST /notify 被拒", st == 403, "HTTP %s" % st)

        # --- 4) keep-alive：一条连接连发两个请求 ---
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        st1, _, c = req(port, "/version", conn=c)
        st2, b2, c = req(port, "/version", conn=c)
        check("HTTP/1.1 keep-alive 复用连接", st1 == 200 and st2 == 200, "%s/%s" % (st1, st2))
        c.close()

        # --- 4.5) 原有接口没被改坏（回归）---
        st, body, _ = req(port, "/")
        check("首屏 / 返回 HTML", st == 200 and b"<!doctype" in body[:200].lower(), "HTTP %s" % st)
        for path in ("/status.json", "/tasks.json", "/settings", "/version"):
            st, body, _ = req(port, path)
            check("接口 %s 正常" % path, st == 200, "HTTP %s" % st)
        st, body, _ = req(port, "/platforms")
        ok = False
        try:
            ok = bool(json.loads(body.decode("utf-8")).get("ok"))
        except Exception:
            ok = False
        check("接口 /platforms 正常", st == 200 and ok, "HTTP %s" % st)

        # --- 4.6) /discuss/grades 的 max_age 透传（2026-11-12 去重复用）---
        # 前端开页发 ?max_age=1800 复用缓存、点「重读成绩」不带参数强制重读；
        # serve 必须把这个参数原样交给 grades，并把抓取时间回给界面。
        import grades
        seen = []
        real = grades.all_courses

        def fake_all(port=None, ids=None, max_age=None):
            seen.append(max_age)
            return [{"course_id": "1", "course": "测试课", "discuss": None}]

        try:
            grades.all_courses = fake_all
            st, body, _ = req(port, "/discuss/grades?max_age=1800")
            j1 = json.loads(body.decode("utf-8"))
            st2, body2, _ = req(port, "/discuss/grades")
            j2 = json.loads(body2.decode("utf-8"))
            st3, body3, _ = req(port, "/discuss/grades?max_age=abc")
            check("max_age 原样传给 grades", seen == [1800, None, None], seen)
            check("带 max_age 有响应", st == 200 and st2 == 200 and st3 == 200,
                  "%s/%s/%s" % (st, st2, st3))
            check("响应带 courses", bool(j1.get("courses")) and bool(j2.get("courses")))
            check("响应带抓取时间字段",
                  "cached_at" in j1 and "reused" in j1 and "cached_age" in j1,
                  sorted(j1.keys()))
            check("非法 max_age 当作没传（不 500）", st3 == 200, "HTTP %s" % st3)
        finally:
            grades.all_courses = real

        # --- 5) tail() 与整文件最后一行一致 ---
        p = os.path.join(serve.APP_DIR, "driver.log")
        if os.path.isfile(p):
            want = ""
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    pass
                want = line
            got = serve.tail("driver.log", 1)
            check("tail(1) 命中最后一行", got == want or got.strip() == want.strip(),
                  repr(got[-40:]))
        else:
            print("SKIP  tail(): 没有 driver.log")

        # --- 6) 控制纸条带 desired 字段（复活继承暂停用）---
        import tempfile
        tmpd = tempfile.mkdtemp(prefix="servetest-")
        old_ctl = serve.CONTROL_PATH
        serve.CONTROL_PATH = os.path.join(tmpd, "control.json")
        try:
            serve.write_control("pause")
            d1 = json.load(open(serve.CONTROL_PATH, encoding="utf-8"))
            check("pause 纸条带 desired=paused", d1.get("desired") == "paused", d1.get("cmd"))
            serve.write_control("resume")
            d2 = json.load(open(serve.CONTROL_PATH, encoding="utf-8"))
            check("resume 纸条带 desired=running", d2.get("desired") == "running", d2.get("cmd"))
            serve.write_control("stop")
            d3 = json.load(open(serve.CONTROL_PATH, encoding="utf-8"))
            check("stop 纸条带 desired=running", d3.get("desired") == "running")
        finally:
            serve.CONTROL_PATH = old_ctl
            import shutil
            shutil.rmtree(tmpd, ignore_errors=True)
    finally:
        srv.shutdown()

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
