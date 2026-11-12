#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板前端冒烟：真浏览器（无头 Edge）+ 真接口，把每个页签/弹层都点一遍。

查的是「有没有 JS 异常」和「列表是不是空的」这类肉眼容易漏的问题：
页签切换、设置弹层、窄屏/宽屏重排、旧版条文案。
不点任何会动状态的东西（开始/暂停/停止/保存/清旧版一律不点）。

用法：python3 tests/test_ui_smoke.py     （没有 Edge/Chrome 时自动跳过）
"""
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import cdp  # noqa: E402
import serve  # noqa: E402
import sysplat  # noqa: E402

PASS, FAIL, SKIP = [], [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    exe = sysplat.find_edge() or sysplat.find_chrome()
    if not exe:
        print("SKIP: 没找到 Edge/Chrome，跳过前端冒烟")
        return 0

    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), serve.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    dport = free_port()
    profile = os.path.join(os.environ.get("TMPDIR", "/tmp"), "ui-smoke-profile")

    proc = subprocess.Popen([exe, "--headless=new", "--no-sandbox", "--disable-gpu",
                             "--no-first-run", "--disable-extensions",
                             "--remote-debugging-port=%d" % dport,
                             "--user-data-dir=" + profile,
                             "--window-size=1440,900",
                             "http://127.0.0.1:%d/" % port],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    errs = []
    try:
        target = None
        for _ in range(40):
            time.sleep(0.5)
            try:
                for t in cdp.list_targets(dport):
                    if (t.get("url") or "").startswith("http://127.0.0.1:%d" % port):
                        target = t
                        break
            except Exception:
                pass
            if target:
                break
        if not target:
            check("无头浏览器打开了看板", False, "连不上调试口")
            return 1

        c = cdp.connect(target["webSocketDebuggerUrl"])
        c.on("Runtime.exceptionThrown",
             lambda p, o=None: errs.append("exception: " + str(
                 ((p or {}).get("exceptionDetails") or {}).get("text") or
                 ((p or {}).get("exceptionDetails") or {}).get("exception", {}).get("description", ""))[:200]))
        c.on("Runtime.consoleAPICalled",
             lambda p, o=None: errs.append("console.%s: %s" % (
                 (p or {}).get("type"),
                 " ".join(str(a.get("value", a.get("description", "")))
                          for a in ((p or {}).get("args") or []))[:200]))
                         if (p or {}).get("type") in ("error", "assert") else None)

        def ev(expr):
            r = c.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            return (r or {}).get("result", {}).get("value")

        c.call("Runtime.enable")
        c.call("Log.enable")
        time.sleep(4)                      # 跑几轮轮询

        check("实盘模式（不是演示数据）", ev("typeof MODE!=='undefined'&&MODE==='live'"), ev("MODE"))
        check("首屏状态词有内容", bool((ev("(document.querySelector('#hState')||{}).textContent") or "").strip()),
              ev("(document.querySelector('#hState')||{}).textContent"))
        check("课程表有数据", (ev("COURSES.length") or 0) > 0, ev("COURSES.length"))

        # 逐个页签
        for tab, sel in (("courses", "#dList li.row"), ("tasks", "#dList li.row"),
                         ("logs", "#dList li.row"), ("risk", "#riskBox")):
            n = ev("(function(){try{dTab=%r;renderDetail();renderRiskPane();"
                   "return document.querySelectorAll(%r).length}catch(e){return 'ERR:'+e.message}})()"
                   % (tab, sel))
            check("页签「%s」能渲染" % tab, isinstance(n, int) and n > 0, n)

        # 设置弹层：打开 → 点倍速 → 关掉（不点保存，不动真配置）
        ok = ev("(function(){try{document.querySelector('#btnSet').click();"
                "var open=!document.querySelector('#sDlg').hidden;"
                "var b=document.querySelector('#sDlg [data-rate]'); if(b) b.click();"
                "document.querySelector('#sClose').click();"
                "return open && document.querySelector('#sDlg').hidden?'ok':'bad'}catch(e){return 'ERR:'+e.message}})()")
        check("设置弹层能开能关", ok == "ok", ok)

        # 窄屏 / 宽屏重排（fitWorkspace 的两条分支）
        c.call("Emulation.setDeviceMetricsOverride",
               {"width": 760, "height": 700, "deviceScaleFactor": 1, "mobile": False})
        time.sleep(0.6)
        narrow = ev("document.documentElement.style.getPropertyValue('--ws-h')")
        check("窄屏不锁高度", narrow in ("", None), repr(narrow))
        c.call("Emulation.setDeviceMetricsOverride",
               {"width": 1600, "height": 950, "deviceScaleFactor": 1, "mobile": False})
        time.sleep(0.8)
        wide = ev("document.documentElement.style.getPropertyValue('--ws-h')")
        check("宽屏锁上高度", bool(wide), repr(wide))
        c.call("Emulation.clearDeviceMetricsOverride")
        time.sleep(0.4)

        # 旧版清理按钮文案（改成废纸篓了，别再写"清掉"）
        label = ev("(document.querySelector('#oldClear')||{}).textContent")
        check("旧版按钮文案是「移到废纸篓」", label == "移到废纸篓", label)

        # ---- 讨论回复独立页签（2026-11-11 从答题第4步拆出来）----
        ok = ev("(function(){try{"
                "var t=document.querySelector('[data-dt=discuss]'); if(!t) return 'no-tab'; t.click();"
                "var dp=document.querySelector('#discussPane'), qp=document.querySelector('#quizPane');"
                "var q=document.querySelector('#qs4');"
                "return [!dp.hidden, qp.hidden, dp.contains(q), q.dataset.state==='active',"
                "!!document.querySelector('#dsGrades'),!!document.querySelector('#dsFull'),"
                "!!document.querySelector('#dsGradeBox'),!!document.querySelector('#dsRunBox')].join(',')}"
                "catch(e){return 'ERR:'+e.message}})()")
        check("「讨论」页签独立、内容恒展开", ok == "true,true,true,true,true,true,true,true", ok)
        back = ev("(function(){document.querySelector('[data-dt=quiz]').click();"
                  "return [document.querySelector('#quizPane').hidden,"
                  "document.querySelector('#discussPane').hidden,"
                  "document.querySelectorAll('#quizPane .qs').length].join(',')})()")
        check("切回「答题」只剩三步", back == "false,true,3", back)
        # 回到讨论页继续验流水
        ev("document.querySelector('[data-dt=discuss]').click(); 1")
        time.sleep(0.6)

        ev("document.querySelector('#dsRuns2').click(); 1")
        time.sleep(1.5)
        cnt = ev("document.querySelectorAll('#dsRunBox .rrow').length")
        check("执行流水能列出记录", isinstance(cnt, int) and cnt >= 1, cnt)
        visible = ev("(function(){var r=document.querySelector('#dsRunBox .rrow');"
                     "if(!r) return 'none'; var a=r.querySelector('.rrow-ans');"
                     "return (a && !a.hidden && a.textContent.length > 20) ? 'ok' : 'bad'})()")
        check("记录默认就显示完整答案", visible == "ok", visible)
        folded = ev("(function(){var r=document.querySelector('#dsRunBox .rrow');"
                    "r.click(); var a=r.querySelector('.rrow-ans');"
                    "return a.hidden ? 'ok' : 'bad'})()")
        check("点一下能收起答案", folded == "ok", folded)
        okp = ev("(function(){return [!!document.querySelector('#dsProgBox'),"
                 "!!document.querySelector('#dsProgFill'),"
                 "!!document.querySelector('#dsOrder'),"
                 "!!document.querySelector('#dsDirection'),"
                 "!!document.querySelector('#dsCycle')].join(',')})()")
        check("发表进度概览与顺序/方向控件齐全", okp == "true,true,true,true,true", okp)

        # 「只读成绩」失败时给的是人话提示：用假响应，跟本机有没有浏览器解耦
        ev("(function(){window.__of=window.fetch; window.fetch=function(u,o){"
           "if(String(u).indexOf('/discuss/grades')===0) return Promise.resolve(new Response("
           "JSON.stringify({ok:false,msg:'测试桩：连不上调试浏览器'}),"
           "{status:200,headers:{'Content-Type':'application/json'}}));"
           "return window.__of(u,o)}; return 1})()")
        ev("document.querySelector('#dsGrades').click(); 1")
        time.sleep(0.8)
        gtxt = ev("(document.querySelector('#dsGradeBox')||{}).innerText||''")
        check("只读成绩失败也有说明", "连不上调试浏览器" in gtxt, gtxt[:60])
        ev("window.fetch=window.__of; 1")

        # 390px（手机宽度）下两块不横向溢出
        c.call("Emulation.setDeviceMetricsOverride",
               {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        time.sleep(0.8)
        over = ev("(function(){var d=document.documentElement;"
                  "var boxes=['#dsGradeBox','#dsRunBox'].map(function(s){"
                  "var e=document.querySelector(s); return e? e.scrollWidth-e.clientWidth : 0});"
                  "return {page: d.scrollWidth-d.clientWidth, box: Math.max.apply(null,boxes)}})()")
        check("390px 下成绩/流水不横向溢出",
              isinstance(over, dict) and over.get("page", 99) <= 1 and over.get("box", 99) <= 1, over)
        c.call("Emulation.clearDeviceMetricsOverride")
        time.sleep(0.4)

        # 页面自己发的同源 GET /control 要放行（Origin 门不能误伤正常按钮）
        st = c.call("Runtime.evaluate",
                    {"expression": "fetch('/control?cmd=__probe__').then(r=>r.status)",
                     "awaitPromise": True, "returnByValue": True})
        code = (st or {}).get("result", {}).get("value")
        check("同源 GET /control 不被 Origin 门误杀", code == 400, code)

        # /ui/ 白名单端到端：页面里也读不到 notify.json
        st2 = c.call("Runtime.evaluate",
                     {"expression": "fetch('/ui/notify.json').then(r=>r.status)",
                      "awaitPromise": True, "returnByValue": True})
        code2 = (st2 or {}).get("result", {}).get("value")
        check("页面里也读不到 /ui/notify.json", code2 == 404, code2)

        check("全程没有 JS 异常/console.error", not errs, errs[:3])
        try:
            c.ws.close()
        except Exception:
            pass
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            pass
        srv.shutdown()

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
