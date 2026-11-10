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
  <div class="msg"><div class="ds-markdown">上一轮的回答：信息茧房是指……（旧答案）</div></div>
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
document.getElementById("send").addEventListener("click", function () {
  window.__sentText = document.getElementById("chat-input").value;
  var box = document.createElement("div");
  box.className = "msg";
  var md = document.createElement("div");
  md.className = "ds-markdown";
  md.textContent = "算法推荐确实改变了信息获取方式，我认为……（新回答）";
  box.appendChild(md);
  document.getElementById("chat").appendChild(box);
});
document.getElementById("think").addEventListener("click", function () { window.__thought = 1; });

function run() {
  var D = window.__UCDS;
  check("discuss_ds 已加载", !!D && typeof D.last === "function", D && Object.keys(D));

  var el = D.inputEl();
  check("输入框命中 #chat-input", !!el && el.id === "chat-input", el && el.id);

  var s = D.setText("请针对这个话题写一条讨论回复");
  check("写入 textarea 成功", s.ok && /话题/.test(document.getElementById("chat-input").value), s);

  var b = D.sendBtn();
  check("发送按钮命中「发送」，不是「深度思考」",
        !!b && b.id === "send" && b.id !== "think", b && { id: b.id, label: b.getAttribute("aria-label") });

  var before = D.last();
  check("发送前能读到已有回答", before.count === 1 && /信息茧房/.test(before.text), { n: before.count, len: before.len });
  check("发送前不在生成态", before.streaming === false, before.streaming);

  var r = D.send();
  check("发送动作成功", r.ok === true, r);
  check("发出去的是我们写的文字", /讨论回复/.test(String(window.__sentText)), window.__sentText);
  check("没有误触「深度思考」", !window.__thought, window.__thought);

  var after = D.last();
  check("发送后读到新的最后一条回答",
        after.count === 2 && /新回答/.test(after.text), { n: after.count, text: after.text.slice(0, 20) });
  check("取的是最后一条（旧的不会被返回）", after.text.indexOf("旧答案") < 0, after.text.slice(0, 20));

  var d = D.dump();
  check("dump 含 input/send/answers", !!(d.input && d.send && typeof d.answers === "number"), Object.keys(d));

  out.push("DONE");
  document.getElementById("out").textContent = out.join("\n");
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
    txt = t1 + t2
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
