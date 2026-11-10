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
import threading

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

  /* 5. 发表按钮：命中「发表」，不能是「取消」 */
  var b = U.submitBtn();
  check("找到「发表」按钮", !!b && b.text === "发表", b && { text: b.text, tag: b.el.tagName });
  check("没有点发表（只是找）", window.__sent === 0, window.__sent);

  /* 6. 冷却消失后解析为 0 */
  document.getElementById("toast").style.display = "none";
  check("提示消失后冷却归零", U.cooldown().left === 0, U.cooldown());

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
  check("discuss_ds 已加载（v2）", !!D && typeof D.read === "function" && D.version === "2.0",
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

    g = discuss.AnswerGate(40)
    ck("流式中（字在涨）一律不判完成",
       [g.feed(n, True, False) for n in (10, 20, 30)] == [False, False, False])
    ck("刚读到完整长度的那一轮不算完成", g.feed(60, False, False) is False)
    a, b2, c2 = g.feed(60, False, False), g.feed(60, False, False), g.feed(60, False, False)
    ck("无操作条：稳定 2 轮还不够，第 3 轮才认",
       (a, b2, c2) == (False, False, True), (a, b2, c2))

    g2 = discuss.AnswerGate(40)
    g2.prev, g2.stable = 200, 0
    ck("有操作条时稳定 2 轮就认",
       [g2.feed(200, False, False), g2.feed(200, False, True)] == [False, True])

    g3 = discuss.AnswerGate(40)
    g3.feed(200, False, False)          # prev=200
    ck("字数变少=容器被重建，稳定计数清零",
       g3.feed(50, False, True) is False and g3.stable == 0, g3.stable)

    g4 = discuss.AnswerGate(40)
    g4.prev = 10
    ck("字数低于下限不判完成", g4.feed(10, False, True) is False)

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
    finally:
        discuss.HISTORY_PATH, discuss.STATE_PATH = old

    return "\n".join(lines), fails


def main():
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
    txt = t1 + t2 + gt + ft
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


if __name__ == "__main__":
    sys.exit(main())
