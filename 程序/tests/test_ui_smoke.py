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
        # 「任务」已并入「课程」（v1.15.0）：courses 展开后就是逐节任务清单，
        # 单独 dTab='tasks' 不再有分支，这里一并去掉
        for tab, sel in (("courses", "#dList li.row"), ("logs", "#dList li.row"),
                         ("risk", "#riskBox")):
            n = ev("(function(){try{dTab=%r;renderDetail();renderRiskPane();"
                   "return document.querySelectorAll(%r).length}catch(e){return 'ERR:'+e.message}})()"
                   % (tab, sel))
            check("页签「%s」能渲染" % tab, isinstance(n, int) and n > 0, n)

        # 课程页合并了任务：课程行展开后要有小节行，筛选「要人工」只剩命中项
        ev("dTab='courses'; tFilter='all'; detailJumped=''; renderDetail(); 1")
        time.sleep(0.5)
        # 先全部收起，再点第一门（点标题是展开/收起切换，不能假设初始是收着的）
        ev("cTouched.clear(); "
           "COURSES.forEach(function(c){cTouched.set(String(c.id||c.name), false)}); "
           "renderDetail(); 1")
        time.sleep(0.4)
        sub = ev("(function(){var c=document.querySelector('#dList .crow');"
                 "if(!c) return 'no-course'; c.click();"
                 "return document.querySelectorAll('#dList .crow-sub').length})()")
        check("课程行能展开出小节", isinstance(sub, int) and sub > 0, sub)
        man = ev("(function(){var b=[].slice.call(document.querySelectorAll('#tFilters button'))"
                 ".filter(function(x){return x.textContent.indexOf('要人工')===0})[0];"
                 "if(!b) return 'no-btn'; b.click();"
                 "var st=[].slice.call(document.querySelectorAll('#dList .crow-sub .st'));"
                 "if(!st.length) return 'no-row';"
                 "return st.every(function(x){return x.textContent==='要人工'})})()")
        check("筛选「要人工」只剩要人工的行", man is True, man)
        ev("tFilter='all'; cTouched.clear(); renderDetail(); 1")

        # 设置弹层：打开 → 点倍速 → 关掉（不点保存，不动真配置）
        ok = ev("(function(){try{document.querySelector('#btnSet').click();"
                "var open=!document.querySelector('#sDlg').hidden;"
                "var b=document.querySelector('#sDlg [data-rate]'); if(b) b.click();"
                "document.querySelector('#sClose').click();"
                "return open && document.querySelector('#sDlg').hidden?'ok':'bad'}catch(e){return 'ERR:'+e.message}})()")
        check("设置弹层能开能关", ok == "ok", ok)

        # 宽屏重排（纯电脑端：760/390 那两条移动端断言已随 v1.14.1 方向调整删除）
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

        # ---- 讨论回复独立页签（2026-11-11 拆出来，2026-11-12 重排成三层）----
        ok = ev("(function(){try{"
                "var t=document.querySelector('[data-dt=discuss]'); if(!t) return 'no-tab'; t.click();"
                "var dp=document.querySelector('#discussPane'), qp=document.querySelector('#quizPane');"
                "var q=document.querySelector('#qs4');"
                "return [!dp.hidden, qp.hidden, dp.contains(q), q.dataset.state==='active',"
                "!!document.querySelector('#dsGrades'),!!document.querySelector('#dsMode'),"
                "!!document.querySelector('#dsLeft'),!!document.querySelector('#dsCycle'),"
                "!!document.querySelector('#dsGradeBox'),!!document.querySelector('#dsRunBox')].join(',')}"
                "catch(e){return 'ERR:'+e.message}})()")
        check("「讨论」页签独立、一屏三层齐全",
              ok == "true,true,true,true,true,true,true,true,true,true", ok)
        # 只剩一个「开始」入口：老的标题行按钮、刷到满按钮都不能再回来
        once = ev("(function(){return [document.querySelectorAll('#discussPane .qbtn-main').length,"
                  "!!document.querySelector('#dsGo'),!!document.querySelector('#dsFull')].join(',')})()")
        check("只有一个实底开始按钮（旧的三个入口不再存在）", once == "1,false,false", once)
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
        cnt = ev("document.querySelectorAll('#dsRunBox .dpRun').length")
        check("执行流水能列出记录", isinstance(cnt, int) and cnt >= 1, cnt)
        # 默认折两行摘要：答案在 DOM 里但不铺满，点一下才展开（2026-11-12 改）
        folded = ev("(function(){var r=document.querySelector('#dsRunBox .dpRun');"
                    "if(!r) return 'none'; var a=r.querySelector('.dpRun-ans');"
                    "var lc=getComputedStyle(a).webkitLineClamp;"
                    "return [!r.classList.contains('open'), a.textContent.length > 20,"
                    "lc].join(',')})()")
        check("记录默认折成两行摘要", folded.split(",")[:2] == ["true", "true"], folded)
        opened = ev("(function(){var r=document.querySelector('#dsRunBox .dpRun');"
                    "r.click(); return [r.classList.contains('open'),"
                    "getComputedStyle(r.querySelector('.dpRun-ans')).webkitLineClamp].join(',')})()")
        check("点一下展开答案全文", opened == "true,none", opened)
        okp = ev("(function(){return [!!document.querySelector('#dsProgFill'),"
                 "!!document.querySelector('#dsOrder'),"
                 "!!document.querySelector('#dsDirection'),"
                 "!!document.querySelector('#dsCycle'),"
                 "!!document.querySelector('#dsLeft')].join(',')})()")
        check("进度条与方式/顺序/方向控件齐全", okp == "true,true,true,true,true", okp)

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

        # 纯电脑端：不再测 390px 手机视口（v1.14.1 起本项目不做移动端）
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
