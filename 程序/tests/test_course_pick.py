# -*- coding: utf-8 -*-
"""讨论板块「选课」回归（2026-11-16）：下拉/点行选中、定向重读、定向发表、
合并保留其他课、滚动与分页状态。

用无头 Edge + 假接口（stub fetch）跑交互，不碰真浏览器、不真发帖。
没有 Edge/Chrome 时直接跳过。

用法：python3 tests/test_course_pick.py
"""
import json, os, socket, socketserver, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import cdp, serve, sysplat

PASS, FAIL = [], []
def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

exe = sysplat.find_edge() or sysplat.find_chrome()
if not exe:
    print("SKIP: 没找到 Edge/Chrome，跳过选课回归"); sys.exit(0)
socketserver.TCPServer.allow_reuse_address = True
srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), serve.Handler)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
dport = free_port()
profile = os.path.join(os.environ.get("TMPDIR", "/tmp"), "course-pick-profile")
subprocess.call(["rm", "-rf", profile])
proc = subprocess.Popen([exe, "--headless=new", "--no-sandbox", "--disable-gpu",
                         "--no-first-run", "--disable-extensions",
                         "--remote-debugging-port=%d" % dport,
                         "--user-data-dir=" + profile, "--window-size=1440,900",
                         "http://127.0.0.1:%d/#discuss" % port],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    target = None
    for _ in range(40):
        time.sleep(0.5)
        try:
            for t in cdp.list_targets(dport):
                if (t.get("url") or "").startswith("http://127.0.0.1:%d" % port):
                    target = t; break
        except Exception:
            pass
        if target: break
    if not target:
        print("SKIP: 无头浏览器没起来，跳过选课回归"); sys.exit(0)
    c = cdp.connect(target["webSocketDebuggerUrl"])
    def ev(js, timeout=20):
        r = c.call("Runtime.evaluate", {"expression": js, "returnByValue": True,
                                        "awaitPromise": True}, timeout=timeout)
        if (r or {}).get("exceptionDetails"):
            return "ERR:" + str(r["exceptionDetails"].get("text"))[:200]
        return ((r or {}).get("result") or {}).get("value")
    time.sleep(2.5)
    ev("document.querySelector('[data-board=discuss]').click(); 1")
    time.sleep(0.8)

    # ---- stub：12 门课 + 每门一条流水 ----
    ev("""
    (function(){
      window.__calls = [];
      window.__of = window.fetch;
      function mk(i){return {course_id:String(100+i), course:'课程'+i,
        discuss:{done:i, score:i*10, cap:100, per_post:10, need_posts:10-i,
                 target_posts:10-i, full:i>=10, policy:'full', participate_posts:5,
                 per_post_src:'配置'}};}
      window.__ALL = []; for(var i=0;i<12;i++) window.__ALL.push(mk(i));
      window.__RUNS = []; for(var i=0;i<12;i++) window.__RUNS.push(
        {ts:'2026-11-16 20:0'+i%10+':00', action:'cycle', course_id:String(100+i),
         course:'课程'+i, author:'同学'+i, title:'话题'+i, answer:'答案内容'+i+'-xxxxxxxxxxxxxxxxxxxxxx',
         submitted:true, chars:30});
      function J(o){return Promise.resolve(new Response(JSON.stringify(o),
        {status:200, headers:{'Content-Type':'application/json'}}));}
      window.fetch = function(u,o){
        u = String(u);
        window.__calls.push({u:u, body:(o&&o.body)?String(o.body):''});
        if(u.indexOf('/discuss/progress')===0){
          /* 进度接口也要 stub：不拦的话会读到本机 discuss_progress.json 里的真实课程，
             列表就多出一行，「12 门」的断言跟着挂（测试隔离问题，不是页面 bug）。 */
          return J({ok:true, progress:{total:{},courses:[],scanned_at:''}});
        }
        if(u.indexOf('/discuss/state')===0){
          return J({ok:true, phase:'idle', progress:{total:{},courses:[]}});
        }
        if(u.indexOf('/discuss/runs')===0){
          var m = u.match(/course_id=(\\d+)/), cid = m?m[1]:'';
          var rs = window.__RUNS.filter(function(r){return !cid || r.course_id===cid;});
          return J({ok:true,count:rs.length,runs:rs,has_more:!!window.__hasMore,course_id:cid});
        }
        if(u.indexOf('/discuss/grades')===0){
          var q = u.indexOf('ids=')>=0;
          return J({ok:true,cached_at:'2026-11-16 20:00:00',cached_age:5,
                    courses:q?window.__ALL.slice(0,1):window.__ALL});
        }
        if(u.indexOf('/discuss/run')===0){
          return J({ok:true,msg:'stub started'});
        }
        return window.__of(u,o);
      };
      return 1;
    })()
    """)
    ev("document.querySelector('#dsGrades').click(); 1")
    time.sleep(1.2)

    n_opt = ev("document.querySelectorAll('#dsCourse option').length")
    check("下拉有「全部 + 12 门」", n_opt == 13, n_opt)
    n_row = ev("document.querySelectorAll('#dsGradeBox .dpRow').length")
    check("全局列表 12 门", n_row == 12, n_row)

    # 点课程行选中（第二个入口）
    ev("document.querySelectorAll('#dsGradeBox .dpRow')[2].click(); 1")
    time.sleep(0.6)
    check("点行后只剩这一门", ev("document.querySelectorAll('#dsGradeBox .dpRow').length") == 1)
    check("选中的行有 sel 标记",
          ev("(document.querySelector('#dsGradeBox .dpRow')||{}).className || ''") == "dpRow sel")
    check("下拉同步到该课", ev("document.querySelector('#dsCourse').value") == "102")
    check("标题改成「这门课还差多少」",
          ev("document.querySelector('#dsGradeHd').textContent") == "这门课还差多少")
    check("主按钮改成「发表这门课」",
          ev("document.querySelector('#dsCycle').textContent") == "发表这门课")
    check("流水只剩这门课",
          ev("document.querySelectorAll('#dsRunBox .dpRun').length") == 1)
    check("「看全部」出现", ev("document.querySelector('#dsGradeAll').hidden") == False)
    check("大数字只算这门（10-2=8）", ev("document.querySelector('#dsLeft').textContent") == "8",
          ev("document.querySelector('#dsLeft').textContent"))

    # 定向重读：只读这一门
    ev("document.querySelector('#dsGrades').click(); 1")
    time.sleep(1.0)
    last_url = ev("(function(){var a=window.__calls.filter(function(x){return x.u.indexOf('/discuss/grades')===0});"
                  "return a[a.length-1].u})()")
    check("定向重读只带这一门的 ids", "ids=102" in str(last_url), last_url)
    check("定向重读按钮文案不变", ev("document.querySelector('#dsGrades').textContent") == "重读这门成绩")

    # 切回全部：其他课还在（合并没丢）
    ev("document.querySelector('#dsGradeAll').click(); 1")
    time.sleep(0.6)
    check("切回全部后 12 门都在", ev("document.querySelectorAll('#dsGradeBox .dpRow').length") == 12)
    check("切回全部按钮文案复原", ev("document.querySelector('#dsCycle').textContent") == "开始自动发表")

    # 发表时带 courses
    ev("document.querySelector('[data-board=discuss]').click(); 1")
    ev("document.querySelector('#dsCourse').value='105';"
       "document.querySelector('#dsCourse').dispatchEvent(new Event('change')); 1")
    time.sleep(0.5)
    check("下拉切课也生效", ev("document.querySelectorAll('#dsGradeBox .dpRow').length") == 1)
    ev("document.querySelector('#dsCycle').click(); 1")
    time.sleep(0.6)
    # 有确认弹层：点确认
    ev("(function(){var b=document.querySelector('#cfOk'); if(b){b.click();return 1} return 0})()")
    time.sleep(0.8)
    body = ev("(function(){var a=window.__calls.filter(function(x){return x.u.indexOf('/discuss/run')===0 && x.u.indexOf('/discuss/runs')!==0});"
              "return a.length? a[a.length-1].body : ''})()")
    if body:
        try:
            okc = json.loads(body).get("courses") == ["105"]
        except Exception:
            okc = False
        check("发表只传这一门 courses", okc, body[:120])
    else:
        check("发表只传这一门 courses", False, "没抓到 /discuss/run 请求（确认弹层没点中）")

    # 滚动位置：全局 12 门可滚，记 scrollTop 后重读，位置保持
    ev("document.querySelector('#dsGradeAll').click(); 1")
    time.sleep(0.4)
    ev("var b=document.querySelector('#dsGradeBox'); b.scrollTop=80; 1")
    before = ev("document.querySelector('#dsGradeBox').scrollTop")
    ev("document.querySelector('#dsGrades').click(); 1")
    time.sleep(1.0)
    after = ev("document.querySelector('#dsGradeBox').scrollTop")
    check("重读后滚动位置保持", before == after and before and before > 0, "%s -> %s" % (before, after))

    # 分页：has_more 时出现「再多看 50 条」，点完窗口变 100，切课不重置
    ev("window.__hasMore = true; 1")
    ev("document.querySelector('#dsRuns2').click(); 1")
    time.sleep(0.8)
    check("有更多时出现「再多看 50 条」", bool(ev("!!document.querySelector('#dsRunBox .dpMore')")))
    ev("document.querySelector('#dsRunBox .dpMore').click(); 1")
    time.sleep(0.8)
    u1 = ev("(function(){var a=window.__calls.filter(function(x){return x.u.indexOf('/discuss/runs')===0});return a[a.length-1].u})()")
    check("点了之后一次拉 100 条", "limit=100" in str(u1), u1)
    ev("var s=document.querySelector('#dsCourse'); s.value='105'; s.dispatchEvent(new Event('change')); 1")
    time.sleep(0.8)
    u2 = ev("(function(){var a=window.__calls.filter(function(x){return x.u.indexOf('/discuss/runs')===0});return a[a.length-1].u})()")
    check("切课后分页窗口保持 100", "limit=100" in str(u2) and "course_id=105" in str(u2), u2)

    # 刷新页面后选课还在（localStorage）
    ev("var s=document.querySelector('#dsCourse'); s.value='107';"
       "s.dispatchEvent(new Event('change')); 1")
    time.sleep(0.4)
    ev("location.reload(); 1")
    time.sleep(3.0)
    ev("document.querySelector('[data-board=discuss]').click(); 1")
    time.sleep(0.8)
    check("刷新后仍选中上次那门", ev("document.querySelector('#dsCourse').value") == "107",
          ev("document.querySelector('#dsCourse').value"))
    check("刷新后按钮仍是「发表这门课」",
          ev("document.querySelector('#dsCycle').textContent") == "发表这门课")

    errs = ev("window.__errs||''")
    print()
    print("结果：通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：", "、".join(FAIL))
    sys.exit(0 if not FAIL else 1)
finally:
    try: proc.terminate()
    except Exception: pass
