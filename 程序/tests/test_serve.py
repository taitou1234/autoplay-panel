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
import tempfile
import threading
import unittest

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
    PASS.clear()
    FAIL.clear()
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
        check("/ui/index.css 已移除（样式全内联）", st == 404, "HTTP %s, %d bytes" % (st, len(body)))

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

        # --- 7) 端口顺延不掩盖旧看板：同端口是本程序看板时直接复用，外人占用才顺延 ---
        import tempfile as _tf
        import shutil as _sh
        srv_cls = socketserver.ThreadingTCPServer
        old_app_dir = serve.APP_DIR
        empty_dir = _tf.mkdtemp(prefix="serve_empty_")
        serve.APP_DIR = empty_dir
        try:
            st_reuse, val_reuse = serve._bind_or_reuse_panel(srv_cls, port)
            if st_reuse == "bound":
                val_reuse[0].server_close()
            check("目标端口已是本程序看板时返回 reuse 不顺延",
                  st_reuse == "reuse" and val_reuse == ("http://127.0.0.1:%d/" % port),
                  (st_reuse, val_reuse))
        finally:
            serve.APP_DIR = old_app_dir
            _sh.rmtree(empty_dir, ignore_errors=True)

        import socket as _sock
        foreign = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
        foreign.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
        foreign.bind(("127.0.0.1", 0))
        foreign.listen(1)
        fport = foreign.getsockname()[1]
        # 设为隔离模式，避免去查真实端口进程或扫描宿主机端口
        old_iso = os.environ.get("AUTOPLAY_DATA_DIR")
        os.environ["AUTOPLAY_DATA_DIR"] = serve.APP_DIR
        try:
            st_shift, val_shift = serve._bind_or_reuse_panel(srv_cls, fport)
            if st_shift == "bound":
                srv2, p2 = val_shift
                srv2.server_close()
                check("外部软件占端口时才顺延到下一个空端口", p2 > fport, (fport, p2))
            else:
                check("外部软件占端口时才顺延到下一个空端口", False, (st_shift, val_shift))
        finally:
            if old_iso is None:
                os.environ.pop("AUTOPLAY_DATA_DIR", None)
            else:
                os.environ["AUTOPLAY_DATA_DIR"] = old_iso
            foreign.close()

        # --- 8) 待机态 restart_driver 不误拉空转驱动；_cdp_port 环境变量优先 ---
        old_standby, old_stopped = serve.STANDBY["v"], serve.STOPPED["v"]
        old_alive, old_tabs, old_spawn = serve.driver_alive, serve._live_platform_tabs, serve.spawn_driver
        spawned_cnt = [0]
        try:
            serve.STANDBY["v"] = True
            serve.STOPPED["v"] = True
            serve.driver_alive = lambda: False
            serve._live_platform_tabs = lambda: {}
            serve.spawn_driver = lambda *a, **kw: (spawned_cnt.__setitem__(0, spawned_cnt[0] + 1) or 12345)
            r_sb = serve.restart_driver()
            check("待机无平台页时 restart_driver 不拉驱动且保持待机",
                  r_sb == 0 and spawned_cnt[0] == 0 and serve.STANDBY["v"] and serve.STOPPED["v"],
                  (r_sb, spawned_cnt[0], serve.STANDBY["v"], serve.STOPPED["v"]))
        finally:
            serve.STANDBY["v"], serve.STOPPED["v"] = old_standby, old_stopped
            serve.driver_alive, serve._live_platform_tabs, serve.spawn_driver = old_alive, old_tabs, old_spawn

        old_env_cdp = os.environ.get("AUTOPLAY_CDP_PORT")
        try:
            os.environ["AUTOPLAY_CDP_PORT"] = "9333"
            check("_cdp_port 优先读取 AUTOPLAY_CDP_PORT 环境变量", serve._cdp_port() == 9333, serve._cdp_port())
        finally:
            if old_env_cdp is None:
                os.environ.pop("AUTOPLAY_CDP_PORT", None)
            else:
                os.environ["AUTOPLAY_CDP_PORT"] = old_env_cdp

        # --- 9) /discuss/log 只读路由 & /discuss/state 进度与当前课字段 ---
        import discuss
        td_log = tempfile.mkdtemp(prefix="disc-log-")
        old_log_path = discuss.LOG_PATH
        old_live_c = serve._live_uooc_course
        try:
            discuss.LOG_PATH = os.path.join(td_log, "discuss.log")
            st_empty, b_empty, _ = req(port, "/discuss/log")
            check("/discuss/log 无日志文件时返回友好中文提示",
                  st_empty == 200 and "暂无讨论日志" in b_empty.decode("utf-8"),
                  (st_empty, b_empty.decode("utf-8")[:40]))
            with open(discuss.LOG_PATH, "w", encoding="utf-8") as lf:
                for i in range(1, 31):
                    lf.write("12:00:%02d [测试] 第 %d 行\n" % (i, i))
            st_log, b_log, _ = req(port, "/discuss/log?lines=20")
            txt_log = b_log.decode("utf-8")
            check("/discuss/log?lines=20 返回最后 20 行",
                  st_log == 200 and "第 30 行" in txt_log and "第 11 行" in txt_log and "第 10 行" not in txt_log,
                  (st_log, len(txt_log.splitlines())))
            st_cors, _, _ = req(port, "/discuss/log", headers={"Origin": "http://evil.example"})
            check("跨站 GET /discuss/log 被拒", st_cors == 403, "HTTP %s" % st_cors)

            serve._live_uooc_course = lambda: {"course_id": "1249260683", "name": "环境化学",
                                               "url": "https://www.uooc.net.cn/home/course/1249260683#/discusscom",
                                               "is_discuss": True}
            st_ds, b_ds, _ = req(port, "/discuss/state")
            j_ds = json.loads(b_ds.decode("utf-8"))
            check("/discuss/state 带 current_course 与 needs_login 字段",
                  st_ds == 200 and (j_ds.get("current_course") or {}).get("course_id") == "1249260683"
                  and "needs_login" in j_ds,
                  (st_ds, j_ds.get("current_course")))
        finally:
            discuss.LOG_PATH = old_log_path
            serve._live_uooc_course = old_live_c
            try:
                if os.path.exists(os.path.join(td_log, "discuss.log")):
                    os.remove(os.path.join(td_log, "discuss.log"))
                os.rmdir(td_log)
            except Exception:
                pass
    finally:
        srv.shutdown()

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


class TestServe(unittest.TestCase):
    def test_all(self):
        self.assertEqual(main(), 0)


if __name__ == "__main__":
    sys.exit(main())
