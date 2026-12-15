#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优课讨论 / DeepSeek 网页适配层离线验证（headless Edge）。

思路同 test_quiz.py：本地托管两个模拟页，headless Edge 打开 → 页面里跑
discuss_core.js / discuss_ds.js → 逐条断言 → --dump-dom 取回结果。

**注意**：模拟页是按「常见讨论页/对话框结构」写的，真实优课讨论页和
chat.deepseek.com 的命中率仍要跑一次 `discuss.py --dump` / `--dump-ds` 校准。
这里保证的是：链路逻辑、写入方式、干扰项剔除、冷却解析是对的。

用法：python3 tests/test_discuss.py
"""
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import shutil
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixture")
sys.path.insert(0, ROOT)

import sysplat  # noqa: E402

EDGE = (sysplat.find_edge()
        or "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")

# ---------------------------------------------------------------- 优课讨论页
UOOC_PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>课程讨论</title>
<style>
body{font:13px/1.6 -apple-system,"PingFang SC",monospace;margin:0;padding:16px}
.nav{height:40px}.search{width:200px;height:28px}
#ed{min-height:90px;border:1px solid #ccc;padding:8px;width:520px}
button{height:30px}
</style></head><body>
<pre id="out">running…</pre>

<div class="nav"><input class="search" type="text" placeholder="搜索课程"></div>

<div class="theme-box">
  <h3 class="discuss-title">第三章讨论：如何看待算法推荐对信息获取的影响</h3>
  <div class="discuss-content">
    请结合本章内容，谈谈算法推荐机制对大学生信息获取方式的影响，
    并举例说明你观察到的信息茧房现象。字数不少于 100 字。
  </div>
</div>

<div class="reply-box">
  <div id="ed" class="comment-editor" contenteditable="true"
       data-placeholder="说点什么…"></div>
  <button class="layui-btn layui-btn-primary" id="cancelBtn">取消</button>
  <button class="layui-btn layui-btn-normal" id="sendBtn">发表</button>
</div>

<div class="comment-list">
  <div class="comment-item">
    <div class="author">张三</div>
    <p>我觉得算法推荐挺方便的。</p>
    <button class="layui-btn" id="floorReplyBtn">回复</button>
  </div>
</div>

<div class="toast layui-layer-content" id="toast">发表太频繁，请等待 45 秒后再试</div>

<script>
var out = [], fails = 0;
function check(name, ok, detail) {
  if (!ok) fails++;
  out.push((ok ? "PASS  " : "FAIL  ") + name + (detail === undefined ? "" : "  -> " + JSON.stringify(detail)));
  document.getElementById("out").textContent = out.join("\n");
}
window.__sent = 0;
document.getElementById("sendBtn").addEventListener("click", function () { window.__sent++; });
document.getElementById("cancelBtn").addEventListener("click", function () { window.__cancelled = 1; });

function run() {
  var U = window.__UC;
  check("discuss_core 已加载", !!U && typeof U.topic === "function", U && Object.keys(U));

  /* 1. 输入框：不能命中顶部的搜索框 */
  var c = U.composer();
  check("输入框命中正文编辑器（不是搜索框）",
        !!c && /contenteditable/.test(c.sel) && c.el.id === "ed",
        c && { sel: c.sel, id: c.el && c.el.id, hint: c.hint, score: c.score });

  /* 2. 抓话题：标题 + 正文 */
  var t = U.topic();
  check("抓到讨论标题", /算法推荐/.test(t.title), t.title);
  check("抓到讨论正文（含字数要求）", /信息茧房/.test(t.body) && t.body.length > 40, t.body.slice(0, 40));
  check("正文不含标题重复", t.body.indexOf("第三章讨论") < 0, t.body.slice(0, 20));

  /* 3. 冷却解析：提示里写的是 45 秒 */
  var cd = U.cooldown();
  check("解析出冷却 45 秒", cd.left === 45, cd);

  /* 4. 写入：contenteditable 走 execCommand，写进去要读得回来 */
  var r = U.setText("我觉得算法推荐一方面提高了信息获取效率，另一方面也容易让人困在舒适区。");
  check("写入成功", r.ok === true, r);
  var back = (document.getElementById("ed").innerText || "").trim();
  check("内容真的进了编辑器", /算法推荐/.test(back) && back.length > 20, back.slice(0, 30));
  check("写入方式是 execCommand（框架能收到）", r.method === "execCommand", r.method);

  /* 5. 发表按钮：命中「发表」，不能是「取消」也不能是楼层里的「回复」 */
  var b = U.submitBtn();
  check("找到「发表」按钮且不是楼层回复按钮",
        !!b && b.text === "发表" && b.el.id === "sendBtn",
        b && { text: b.text, id: b.el.id, tag: b.el.tagName });
  check("没有点发表（只是找）", window.__sent === 0, window.__sent);

  /* 5b. 可见提示抓取：notice() 能抓出当前可见的 toast */
  var nt = U.notice();
  check("notice() 抓到页面可见提示", !!nt && /45\s*秒/.test(nt.text), nt);

  /* 6. 冷却消失后解析为 0 */
  document.getElementById("toast").style.display = "none";
  check("提示消失后冷却归零", U.cooldown().left === 0, U.cooldown());

  /* 6b. 输入框在表单内，哪怕按钮文字叫「回复」，也要优先命中输入框内按钮而不是楼层「回复」 */
  document.getElementById("sendBtn").textContent = "回复";
  var b2 = U.submitBtn();
  check("同名「回复」按钮优先命中输入框所属区域（不是楼层回复）",
        !!b2 && b2.el.id === "sendBtn",
        b2 && { text: b2.text, id: b2.el.id, score: b2.score });
  document.getElementById("sendBtn").textContent = "发表";

  /* 7. dump 诊断字段齐全 */
  var d = U.dump();
  check("dump 含 composer/submit/topic 三段",
        !!(d.composer && d.submit && d.topic && typeof d.frames === "number"),
        Object.keys(d));

  out.push("DONE");
  document.getElementById("out").textContent = out.join("\n");
}
run();
</script></body></html>
"""

# ---------------------------------------------------------------- DeepSeek 页
DS_PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>DeepSeek</title>
<style>
body{font:13px/1.6 -apple-system,monospace;margin:0;padding:12px}
#chat-input{width:92%;height:60px}
.bar{display:flex;gap:8px;align-items:flex-end}
.tool{width:32px;height:32px;border:1px solid #ccc;display:inline-flex}
.send{width:32px;height:32px;border:1px solid #999;display:inline-flex}
.ds-markdown{margin:10px 0;padding:8px;border-left:3px solid #ddd}
</style></head><body>
<pre id="out">running…</pre>

<div id="chat">
  <div class="msg"><div class="ds-markdown" id="old">上一轮的回答：信息茧房是指……（旧答案）</div></div>
</div>

<div class="bar">
  <button class="tool" id="think" title="深度思考"><svg width="14" height="14"></svg></button>
  <textarea id="chat-input" placeholder="给 DeepSeek 发送消息"></textarea>
  <div role="button" class="send" id="send" aria-label="发送"><svg width="14" height="14"></svg></div>
</div>

<script>
var out = [], fails = 0;
function check(name, ok, detail) {
  if (!ok) fails++;
  out.push((ok ? "PASS  " : "FAIL  ") + name + (detail === undefined ? "" : "  -> " + JSON.stringify(detail)));
  document.getElementById("out").textContent = out.join("\n");
}
window.__sentText = null;
/* 模拟 DeepSeek 的流式回答：先插容器（含思考块/代码块/表格），正文分批长出来，
   最后才挂上「复制」操作条。这三段时序正好对应 Python 侧的三条判据。 */
var FULL = "算法推荐确实改变了信息获取方式，我认为一方面提升了效率，另一方面也让人更容易困在舒适区里，需要主动拓展信息来源。";
function startAnswer() {
  var box = document.createElement("div");
  box.className = "msg";
  var md = document.createElement("div");
  md.className = "ds-markdown";
  var th = document.createElement("div");
  th.className = "ds-think-content";
  th.textContent = "思考：先分析题目要求，再组织语言，避免套话。";
  var p = document.createElement("p");
  var pre = document.createElement("pre");
  var code = document.createElement("code");
  code.className = "language-python";
  code.textContent = "print('demo')";
  pre.appendChild(code);
  var tb = document.createElement("table");
  tb.innerHTML = "<tr><th>维度</th><th>影响</th></tr><tr><td>效率</td><td>提升</td></tr>";
  md.appendChild(th); md.appendChild(p); md.appendChild(pre); md.appendChild(tb);
  box.appendChild(md);
  document.getElementById("chat").appendChild(box);

  var i = 0;
  var iv = setInterval(function () {
    i++;
    p.textContent = FULL.slice(0, Math.ceil(FULL.length * i / 8));
    if (i >= 8) {
      clearInterval(iv);
      var bar = document.createElement("div");
      bar.setAttribute("aria-label", "复制");
      bar.style.cssText = "width:20px;height:20px;display:inline-block";
      md.appendChild(bar);
    }
  }, 130);
}
document.getElementById("send").addEventListener("click", function () {
  window.__sentText = document.getElementById("chat-input").value;
  startAnswer();
});
document.getElementById("think").addEventListener("click", function () { window.__thought = 1; });

function run() {
  var D = window.__UCDS;
  check("discuss_ds 已加载（v2）", !!D && typeof D.read === "function" && D.version === "2.1",
        D && D.version);

  var el = D.inputEl();
  check("输入框命中 #chat-input", !!el && el.id === "chat-input", el && el.id);

  var s = D.setText("请针对这个话题写一条讨论回复");
  check("写入 textarea 成功", s.ok && /话题/.test(document.getElementById("chat-input").value), s);

  var b = D.sendBtn();
  check("发送按钮命中「发送」，不是「深度思考」",
        !!b && b.id === "send", b && { id: b.id, label: b.getAttribute("aria-label") });

  /* 指纹：发送前记下的应该是「旧答案」那一条 */
  var m = D.mark();
  check("发送前 mark 记到 1 条旧回答", m.count === 1 && /旧答案/.test(m.sig), m);
  var r0 = D.read(m);
  check("发送前 read 不认成新回答", r0.found === false, { found: r0.found });

  var sr = D.send();
  check("发送动作成功", sr.ok === true, sr);
  check("没有误触「深度思考」", !window.__thought, window.__thought);

  /* 流式中：容器已经出现，但字还没长完、也没有操作条 */
  setTimeout(function () {
    var r1 = D.read(m);
    check("发送后认出这是新回答（不是旧的那条）", r1.found === true, { found: r1.found, len: r1.len });
    check("流式中不判完成", r1.len < 60 || r1.streaming === true,
          { len: r1.len, streaming: r1.streaming, opsBar: r1.opsBar });
    check("流式中没有操作条", r1.opsBar === false, r1.opsBar);
  }, 320);

  /* 结束后：正文完整、操作条出现 */
  setTimeout(function () {
    var r2 = D.read(m);
    check("结束后读到完整正文", r2.len >= 40 && /算法推荐/.test(r2.text), { len: r2.len });
    check("不再处于生成态", r2.streaming === false, r2.streaming);
    check("见到「复制」操作条", r2.opsBar === true, r2.opsBar);
    check("思考过程没混进正文",
          r2.text.indexOf("先分析题目") < 0 && r2.text.indexOf("思考：") < 0,
          r2.text.slice(0, 40));
    check("代码块被单独提取", (r2.code || []).length === 1 &&
          /print/.test((r2.code[0] || {}).text || ""), r2.code);
    check("表格识别出 2 行", r2.tableRows === 2, r2.tableRows);
    check("旧答案没有被当成本轮结果", r2.text.indexOf("旧答案") < 0, r2.text.slice(0, 30));

    var d = D.dump();
    check("dump 带指纹与风控字段",
          !!(d && d.lastSig && d.risk && typeof d.answers === "number"), Object.keys(d || {}));
    check("正常页面不误报风控", d.risk.hit === false, d.risk);

    out.push("DONE");
    document.getElementById("out").textContent = out.join("\n");
  }, 2600);
}
run();
</script></body></html>
"""


def serve():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=FIXTURE, **kw)

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), Quiet)
    srv.daemon_threads = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def run_page(url, budget=9000):
    proc = subprocess.run(
        [EDGE, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
         "--virtual-time-budget=%d" % budget, "--dump-dom", url],
        capture_output=True, text=True, timeout=90)
    dom = proc.stdout or ""
    m = re.search(r'<pre id="out">(.*?)</pre>', dom, re.S)
    text = (m.group(1) if m else dom)
    for a, b in (("&gt;", ">"), ("&lt;", "<"), ("&amp;", "&"), ("&quot;", '"')):
        text = text.replace(a, b)
    return text, proc


def gate_cases():
    """AnswerGate（完成判定）纯逻辑用例，不需要浏览器。"""
    import discuss
    lines, fails = [], 0

    def ck(name, ok, detail=None):
        nonlocal fails
        if not ok:
            fails += 1
        lines.append(("PASS  " if ok else "FAIL  ") + name +
                     ("" if detail is None else "  -> " + json.dumps(detail)))

    # 2026-11-12 晚：判据从「连续 N 次采样长度不变」改成「最大长度静默 N 秒」。
    # 旧断言（稳定 3 轮才认）已随实现一起废掉 —— 它在真实页面会挂：
    # 流式渲染时字数来回抖 1~3 个字，稳定计数永远归零，只能等 150 秒超时。
    g = discuss.AnswerGate(40)
    ck("流式中（字在涨）一律不判完成",
       [g.feed(n, True, False, now=100.0 + i) for i, n in enumerate((10, 20, 30))]
       == [False, False, False])
    ck("刚读到完整长度的那一轮不算完成", g.feed(60, False, False, now=110.0) is False)
    ck("静默不满 idle_sec 不判完成", g.feed(60, False, False, now=115.0) is False)
    ck("静默满 8 秒才认完成", g.feed(60, False, False, now=118.5) is True)

    g1 = discuss.AnswerGate(40)
    seq = [100, 98, 101, 99, 100, 102] + [101, 100, 99, 100, 98, 99, 100, 97]
    got = [g1.feed(ln, False, False, now=200.0 + i * 1.2) for i, ln in enumerate(seq)]
    ck("长度来回抖（旧实现死穴）仍能判完成", any(got),
       {"first_true_at": got.index(True) + 1 if True in got else None, "best": g1.best})

    g2 = discuss.AnswerGate(40)
    got2 = [g2.feed(ln, False, False, now=300.0 + i * 1.2)
            for i, ln in enumerate(range(50, 2000, 50))]
    ck("一直往上涨的时候绝不提前判完成", not any(got2), {"best": g2.best})

    g3 = discuss.AnswerGate(40)
    ck("有操作条就立刻认（不等静默）", g3.feed(200, False, True, now=400.0) is True)

    g4 = discuss.AnswerGate(40)
    ck("字数低于下限不判完成",
       [g4.feed(10, False, True, now=500.0 + i) for i in range(3)] == [False] * 3)

    g5 = discuss.AnswerGate(40)
    ck("页面还在生成就不判完成（哪怕字数够了）",
       [g5.feed(300, True, False, now=600.0 + i * 10) for i in range(3)] == [False] * 3)

    # 抓题抓到课程导航栏（2026-11-12 19:15 实测 643 字）
    nav = "作业 1周 开始学习 线上成绩进度 课程公告 直播 课程内容 课程文档 课堂笔记 课程讨论 学生提问 随堂讨论 综合讨论"
    ck("导航栏文字判为抓错", discuss.looks_like_nav(nav)[0] is True)
    ck("正常讨论题不误杀",
       discuss.looks_like_nav("为何COD指标依然是重要的有机污染指标？它快、稳、可比性强")[0] is False)
    ck("顺嘴提一个板块名不算导航",
       discuss.looks_like_nav("随堂讨论里老师问的这道题，我理解是让学生自己找例子")[0] is False)

    return "\n".join(lines), fails


def flow_cases():
    """查重 / 停止 / 恢复刷课 三条状态逻辑，不需要浏览器。

    临时把 discuss 的两个 json 路径指到临时目录 —— 这几个函数会写盘，
    直接跑会往真实的 discuss_history.json 里塞测试数据。
    """
    import discuss
    import tempfile
    lines, fails = [], 0

    def ck(name, ok, detail=None):
        nonlocal fails
        if not ok:
            fails += 1
        lines.append(("PASS  " if ok else "FAIL  ") + name +
                     ("" if detail is None else "  -> " + json.dumps(detail)))

    td = tempfile.mkdtemp(prefix="discuss-test-")
    old = (discuss.HISTORY_PATH, discuss.STATE_PATH)
    discuss.HISTORY_PATH = os.path.join(td, "history.json")
    discuss.STATE_PATH = os.path.join(td, "state.json")
    try:
        q = "第三章讨论：如何看待算法推荐对信息获取的影响\n请结合本章内容谈谈你的看法"
        # 1. 指纹：空白不影响，太短的不算题
        ck("指纹忽略空白差异",
           discuss.fp_of(q) == discuss.fp_of(q.replace("\n", "   ")), discuss.fp_of(q))
        ck("短文本不给指纹（>=8 字才算）", discuss.fp_of("讨论") == "")

        # 2. 没答过 → 不拦
        ck("没答过不拦", discuss.dup_check(q, 7200) is None)

        # 3. 答过 → 拦，并带上「已提交/只填未交」
        discuss.history_add(discuss.fp_of(q), "第三章讨论", True)
        hit = discuss.dup_check(q, 7200)
        ck("答过要拦下", bool(hit) and hit["submitted"] is True, hit)
        ck("window=0 等于关闭查重", discuss.dup_check(q, 0) is None)

        # 4. 窗口外不拦
        d = discuss.history_read()
        for it in d["items"].values():
            it["ts"] -= 3 * 3600
        with open(discuss.HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        ck("超过两小时不拦", discuss.dup_check(q, 7200) is None)

        # 5. 停止标记：开一轮清上一轮，点了就停
        discuss.begin_run()
        ck("刚开一轮不算已停止", discuss.stop_requested() is False)
        discuss.request_stop()
        ck("点停止后立即生效", discuss.stop_requested() is True)
        discuss.begin_run()
        ck("下一轮开头会清掉停止标记", discuss.stop_requested() is False)

        # 6. 恢复刷课的四种情形
        ck("本来在跑 + 失败 → 恢复", discuss.should_resume("running", "extract") is True)
        ck("本来在跑 + 已填未交 → 不恢复（别把填好的切走）",
           discuss.should_resume("running", "filled") is False)
        ck("本来就暂停 → 不动", discuss.should_resume("paused", "extract") is False)
        ck("驱动没开 → 不动", discuss.should_resume("", "extract") is False)

        # 7. 记账不会无限增长
        for i in range(discuss.HISTORY_MAX + 25):
            discuss.history_add("fp%04d" % i, "t%d" % i, False)
        ck("历史最多留 %d 条" % discuss.HISTORY_MAX,
           len(discuss.history_read()["items"]) <= discuss.HISTORY_MAX,
           len(discuss.history_read()["items"]))

        # 8. 切课强校验 + 重试 1 次 + 掉登录拦截 + 独立进度不互相覆盖
        old_ev = discuss._ev
        old_sleep = discuss.time.sleep
        old_tabs = discuss._tabs
        old_log = discuss.log
        try:
            discuss.time.sleep = lambda s: None
            discuss.log = lambda *a: None

            # 8a. 切课一直停在旧课 1249260683 → 重试 1 次后抛明确中文错误
            ev_calls = []

            def fake_ev_stuck(port, expr, **kw):
                ev_calls.append(expr)
                if expr == "location.href":
                    return "https://www.uooc.net.cn/home/course/1249260683#/discusscom"
                return ""

            discuss._ev = fake_ev_stuck
            stuck_err = ""
            try:
                discuss.uooc_open_board(9222, "1337647066", "discusscom")
            except RuntimeError as e:
                stuck_err = str(e)
            ck("切课未生效时重试 1 次并抛出明确中文错误",
               "切课失败" in stuck_err and "1337647066" in stuck_err
               and sum(1 for x in ev_calls if "location.href=" in x) == 2,
               (stuck_err, len(ev_calls)))

            # 8b. 切课第 1 次没切过去，第 2 次成功切到目标课 → 正常返回
            href_seq = [
                "https://www.uooc.net.cn/home/course/1249260683#/discusscom",  # 切前
                "https://www.uooc.net.cn/home/course/1249260683#/discusscom",  # 第 1 次切后仍在旧课
                "https://www.uooc.net.cn/home/course/1249260683#/discusscom",  # 第 2 次切前
                "https://www.uooc.net.cn/home/course/1337647066#/discusscom",  # 第 2 次切后成功
            ]
            idx_h = [0]

            def fake_ev_retry_ok(port, expr, **kw):
                if expr == "location.href":
                    v = href_seq[min(idx_h[0], len(href_seq) - 1)]
                    idx_h[0] += 1
                    return v
                return ""

            discuss._ev = fake_ev_retry_ok
            got_u = discuss.uooc_open_board(9222, "1337647066", "discusscom")
            ck("切课第 2 次重试成功时正常返回目标 URL", "1337647066" in got_u, got_u)

            # 8c. 切课/打开话题遇到登录页 → 立即抛 LoginExpired
            discuss._ev = lambda port, expr, **kw: (
                "https://www.uooc.net.cn/user/login" if expr == "location.href" else ""
            )
            login_hit = False
            try:
                discuss.uooc_open_board(9222, "1249260683", "discusscom")
            except discuss.LoginExpired:
                login_hit = True
            ck("切课跳回 /user/login 立刻抛 LoginExpired", login_hit)

            login_hit2 = False
            try:
                discuss.uooc_open_topic(9222, "#/discussdetail/com/1", expected_course_id="1249260683")
            except discuss.LoginExpired:
                login_hit2 = True
            ck("打开话题跳回 /user/login 立刻抛 LoginExpired", login_hit2)

            # 8d. 所有优课标签都是登录页 → uooc_tab 直接抛 LoginExpired
            discuss._tabs = lambda port: [{"url": "https://www.uooc.net.cn/user/login", "type": "page"}]
            tab_login = False
            try:
                discuss.uooc_tab(9222)
            except discuss.LoginExpired:
                tab_login = True
            ck("优课标签全在登录页时 uooc_tab 抛 LoginExpired", tab_login)

            # 8e. detect_open_course 识别当前打开课程，忽略登录页
            cur_c = discuss.detect_open_course([
                {"type": "page", "url": "https://www.uooc.net.cn/user/login"},
                {"type": "page", "url": "https://www.uooc.net.cn/home/course/1249260683#/discusscom"},
            ], names={"1249260683": "环境化学"})
            ck("detect_open_course 识别出当前打开的讨论课程",
               bool(cur_c) and cur_c["course_id"] == "1249260683"
               and cur_c["is_discuss"] is True and cur_c["name"] == "环境化学",
               cur_c)

            # 8f. 独立进度字段：write_step 不覆盖外层任务进度
            discuss.write_state(task_course="环境化学", task_item="第 3/10 条",
                                task_done=3, task_total=10, task_pct=30)
            st_after = discuss.write_step("ask", "ask", "问 DeepSeek")
            ck("write_step 不覆盖 task_course / task_done / task_total",
               st_after.get("task_course") == "环境化学"
               and st_after.get("task_done") == 3
               and st_after.get("task_total") == 10
               and st_after.get("step_msg") == "问 DeepSeek"
               and "环境化学" in st_after.get("msg", "")
               and "问 DeepSeek" in st_after.get("msg", ""),
               st_after)
        finally:
            discuss._ev = old_ev
            discuss.time.sleep = old_sleep
            discuss._tabs = old_tabs
            discuss.log = old_log
    finally:
        discuss.HISTORY_PATH, discuss.STATE_PATH = old

    return "\n".join(lines), fails


def _run():
    os.makedirs(FIXTURE, exist_ok=True)
    ucore = open(os.path.join(ROOT, "discuss_core.js"), encoding="utf-8").read()
    dcore = open(os.path.join(ROOT, "discuss_ds.js"), encoding="utf-8").read()
    with open(os.path.join(FIXTURE, "discuss-uooc.html"), "w", encoding="utf-8") as f:
        f.write(UOOC_PAGE.replace("<script>", "<script>\n" + ucore + "\n", 1))
    with open(os.path.join(FIXTURE, "discuss-ds.html"), "w", encoding="utf-8") as f:
        f.write(DS_PAGE.replace("<script>", "<script>\n" + dcore + "\n", 1))

    srv, port = serve()
    try:
        t1, p1 = run_page("http://127.0.0.1:%d/discuss-uooc.html" % port)
        t2, p2 = run_page("http://127.0.0.1:%d/discuss-ds.html" % port)
    finally:
        srv.shutdown()

    print("=== 优课讨论页 ===")
    print(t1)
    print("\n=== DeepSeek 页 ===")
    print(t2)
    gt, gf = gate_cases()
    print("\n=== 回答完成判定（Python）===")
    print(gt)
    ft, ff = flow_cases()
    print("\n=== 查重 / 停止 / 恢复刷课（Python）===")
    print(ft)
    txt = "\n".join((t1, t2, gt, ft))
    fails = len(re.findall(r"^FAIL", txt, re.M))
    if txt.count("DONE") < 2:
        print("\n!! harness 没跑完（页面没加载出来）")
        for p in (p1, p2):
            if p.stderr:
                print(p.stderr[:300])
        return 2
    print("\n结果：%s" % ("全部通过（%d 项）" % len(re.findall(r"^PASS", txt, re.M))
                        if fails == 0 else "失败 %d 项" % fails))
    return 0 if fails == 0 else 1


class TestDiscuss(unittest.TestCase):
    def test_all(self):
        self.assertEqual(main(), 0)


def main():
    """fixture 拷到临时目录再跑：测试生成物不写回仓库里被 git 跟踪的文件。"""
    global FIXTURE
    if not os.path.isfile(EDGE):
        print("SKIP: 没找到 Edge/Chrome，跳过")
        return 0
    orig = FIXTURE
    td = tempfile.mkdtemp(prefix="fixture-")
    try:
        shutil.copytree(orig, td, dirs_exist_ok=True)
    except Exception:
        pass
    FIXTURE = td
    try:
        return _run()
    finally:
        FIXTURE = orig
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
