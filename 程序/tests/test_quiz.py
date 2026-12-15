#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""答题助手（quiz_core.js）离线验证。

思路同 test_chaoxing.py：本地 http 托管一个模拟学习通测验页（含同源 iframe），
headless Edge 打开 → 页面里直接跑 quiz_core.js → 抓题 / 解析答案 / 填入逐条断言
→ --dump-dom 取回结果。

覆盖 2026-10-27 修的三处：
  · parseAnswers 一行多题（"1.B 2.ACD 3.对"）之前只认第一题
  · 中文填空答案之前被正则丢掉（只认字母 / 对错）
  · 判断题「不正确」之前被当成「对」

注意：选择器是按公开 DOM 结构写的模拟页，真实测验页命中率仍需实测一次。

用法：python3 tests/test_quiz.py
"""
import http.server
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import shutil
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixture")
sys.path.insert(0, ROOT)

import sysplat  # noqa: E402

EDGE = (sysplat.find_edge()
        or "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>quiz-test</title>
<style>body{font:13px/1.5 -apple-system,monospace}li{display:block;padding:2px 0}</style>
</head><body>
<pre id="out">running…</pre>

<!-- 题干：.Zy_TItle 里带 .fontLabel 题型标签（学习通 mooc-ans 的写法） -->
<div class="TiMu" data-q="1">
  <div class="Zy_TItle"><div class="clearfix"><i class="fl">1.</i>
    <span class="fontLabel">（单选题）</span><span>下列哪个是哺乳动物？</span></div></div>
  <ul class="Zy_ulTop">
    <li data-k="1A"><span class="answer_p">A. 鲨鱼</span></li>
    <li data-k="1B"><span class="answer_p">B. 鲸鱼</span></li>
    <li data-k="1C"><span class="answer_p">C. 鳄鱼</span></li>
  </ul>
</div>

<div class="TiMu" data-q="2">
  <div class="Zy_TItle"><div class="clearfix"><i class="fl">2.</i>
    <span class="fontLabel">（多选题）</span><span>下列哪些属于爬行动物？</span></div></div>
  <ul class="Zy_ulTop">
    <li data-k="2A"><span class="answer_p">A. 蜥蜴</span></li>
    <li data-k="2B"><span class="answer_p">B. 青蛙</span></li>
    <li data-k="2C"><span class="answer_p">C. 蛇</span></li>
    <li data-k="2D"><span class="answer_p">D. 龟</span></li>
  </ul>
</div>

<div class="TiMu" data-q="3">
  <div class="Zy_TItle"><div class="clearfix"><i class="fl">3.</i>
    <span class="fontLabel">（判断题）</span><span>鲸鱼是鱼。</span></div></div>
  <ul class="Zy_ulTop">
    <li data-k="3对"><span class="answer_p">对</span></li>
    <li data-k="3错"><span class="answer_p">错</span></li>
  </ul>
</div>

<div class="TiMu" data-q="4">
  <div class="Zy_TItle"><div class="clearfix"><i class="fl">4.</i>
    <span class="fontLabel">（填空题）</span><span>细胞进行呼吸作用的主要场所是____。</span></div></div>
  <ul class="Zy_ulTk">
    <li><input type="text" data-k="4a"></li>
    <li><input type="text" data-k="4b"></li>
  </ul>
</div>

<button id="submitBtn">提交</button>
<iframe id="fr" src="quiz-frame.html?workId=222" style="width:760px;height:260px"></iframe>
<!-- 切节残留的旧测验区：学习通留着旧 iframe，用负位移藏起来（宽高都还在，
     看宽高分不出来）。它有自己的 workId，抓题时必须整片丢掉，不能跟新题合并。 -->
<iframe id="frOld" src="quiz-frame-old.html?workId=111"
        style="position:absolute;left:-3000px;top:0;width:760px;height:260px"></iframe>

<script>
var out = [], fails = 0;
function check(name, ok, detail) {
  if (!ok) fails++;
  out.push((ok ? "PASS  " : "FAIL  ") + name + (detail === undefined ? "" : "  -> " + JSON.stringify(detail)));
  document.getElementById("out").textContent = out.join("\n");
}
window.__clicks = [];
window.__submitted = 0;
document.getElementById("submitBtn").addEventListener("click", function(){ window.__submitted++; });
function hookClicks(win) {
  [].slice.call(win.document.querySelectorAll("li")).forEach(function (li) {
    li.addEventListener("click", function () {
      window.__clicks.push(li.getAttribute("data-k") || "?");
      // 模拟学习通：点一下选中（加 answerBg），再点一下取消。
      // 单选 / 判断题同一组内互斥（选新的自动取消旧的），多选题可多选。
      var box = li.closest(".TiMu,.questionLi");
      var single = box && /判断|单选/.test(box.innerText || "");
      if (single) {
        [].slice.call(li.parentNode.children).forEach(function (sib) {
          sib.className = String(sib.className || "").replace(/\s*answerBg/g, "");
        });
      }
      if (/(^|\s)answerBg(\s|$)/.test(li.className)) {
        li.className = li.className.replace(/\s*answerBg/g, "");
      } else {
        li.className = li.className + " answerBg";
      }
    });
  });
}
// 两个 iframe（新题区 + 残留的旧题区）都加载完再跑，否则旧题区还没解析出来，
// 「旧题不能混进来」那条断言等于没测。
var pending = 2, started = false;
function ready() {
  if (--pending > 0) return;
  if (!started) { started = true; run(); }
}
var frEl = document.getElementById("fr");
frEl.addEventListener("load", function () {
  try { hookClicks(frEl.contentWindow); } catch (e) {}
  ready();
});
document.getElementById("frOld").addEventListener("load", ready);
setTimeout(function () { if (!started) { started = true; run(); } }, 4000);
hookClicks(window);

function run() {
  var Q = window.__CX_QUIZ;
  check("quiz_core 已加载并暴露 API",
        !!Q && ["extract", "extractDeep", "format", "fill", "parseAnswers"].every(function (k) { return typeof Q[k] === "function"; }),
        Q && Object.keys(Q));

  /* ---------- 1. 填答案文本解析 ---------- */
  var p1 = Q.parseAnswers("1.B 2.ACD 3.对");
  check("一行多题：1.B 2.ACD 3.对 → 三题都解析出来",
        p1["1"] === "B" && p1["2"] === "ACD" && p1["3"] === "对", p1);
  var p2 = Q.parseAnswers("1.B\n2.ACD\n3.错");
  check("换行分题", p2["1"] === "B" && p2["2"] === "ACD" && p2["3"] === "错", p2);
  var p3 = Q.parseAnswers("1.Ｂ 2.ＡＣ");
  check("全角字母转半角", p3["1"] === "B" && p3["2"] === "AC", p3);
  var p4 = Q.parseAnswers("1. 答案：B\n2. 答案：ABCD");
  check("去掉「答案：」前缀", p4["1"] === "B" && p4["2"] === "ABCD", p4);
  var p5 = Q.parseAnswers("1.B\n2.光合作用");
  check("中文填空答案不被丢", p5["2"] === "光合作用", p5);

  /* ---------- 1b. 2026-11-16 修的解析边界 ---------- */
  // AI 答简答常写「4.xxx」然后换行「1. 2. 3.」分点。老实现把分点当题号，
  // 直接覆盖前面第 1~3 题的选择题答案（实测 1=物质运输 / 2=信息传递）。
  var p6 = Q.parseAnswers("1.B\n2.C\n3.对\n4.简述细胞膜的功能：\n1.物质运输\n2.信息传递\n3.细胞识别");
  check("简答分点不当题号，前面的选择题答案不被覆盖",
        p6["1"] === "B" && p6["2"] === "C" && p6["3"] === "对", p6);
  check("简答分点拼回本题正文", /物质运输/.test(p6["4"] || ""), p6["4"]);
  var p7 = Q.parseAnswers("1.B\n2.cell membrane");
  check("英文答案不被大写吞空格", p7["2"] === "cell membrane", p7["2"]);
  var p8 = Q.parseAnswers("4.答案如下\n（1）物质运输\n（2）信息传递");
  check("括号分点保留在简答正文里", /物质运输/.test(p8["4"] || ""), p8["4"]);
  var p9 = Q.parseAnswers("5.B");
  check("只补答一题（题号不从 1 开始）也能认", p9["5"] === "B", p9);

  /* ---------- 2. 抓题 ---------- */
  var r = Q.extractDeep();
  check("跨 iframe 抓到 7 题（4 主文档 + iframe 3 题）", r.count === 7, r.count);
  // 旧题区（负位移藏起来的上一套）不能混进来：混进来就会变成 9 题，
  // 而用户拿去问 AI 得到的就是「上一套的答案」。
  var hasOld = (r.questions || []).some(function (q) {
    return String(q.stem || "").indexOf("旧题") >= 0;
  });
  check("旧题区（残留的上一套 iframe）没有混进来", !hasOld && r.count === 7,
        { count: r.count, dropped: r.dropped });
  // 填空的空数只能数真的空：UEditor 那道题页面上有 2 个 hidden input，
  // 原来会报「共 2 个空」，AI 按 2 段回，填的时候对不上（第 16 题实测）。
  var q7 = (r.questions || []).filter(function (q) { return q.num === "7"; })[0];
  check("UEditor 填空题只算 1 个空（hidden input 不算）",
        q7 && q7.type === "blank" && q7.blankCount === 1,
        q7 && [q7.type, q7.blankCount]);
  var byNum = {};
  (r.questions || []).forEach(function (q) { byNum[q.num] = q; });
  check("第1题识别为单选", byNum["1"] && byNum["1"].type === "single", byNum["1"] && byNum["1"].type);
  check("第1题 3 个选项且字母 A/B/C",
        byNum["1"] && byNum["1"].options.map(function (o) { return o.letter; }).join("") === "ABC",
        byNum["1"] && byNum["1"].options);
  check("第2题识别为多选", byNum["2"] && byNum["2"].type === "multi", byNum["2"] && byNum["2"].type);
  check("第3题识别为判断", byNum["3"] && byNum["3"].type === "judge", byNum["3"] && byNum["3"].type);
  check("第4题识别为填空且 2 个空",
        byNum["4"] && byNum["4"].type === "blank" && byNum["4"].blankCount === 2,
        byNum["4"] && [byNum["4"].type, byNum["4"].blankCount]);
  check("题干不含题型标签", byNum["1"] && byNum["1"].stem.indexOf("单选题") < 0, byNum["1"] && byNum["1"].stem);

  /* ---------- 3. 格式化文本 ---------- */
  var txt = Q.format(r);
  check("格式化带题型与选项", /1\. \[单选\]/.test(txt) && /B\. 鲸鱼/.test(txt), txt.slice(0, 60));
  check("多空填空有提示", /共 2 个空/.test(txt));

  /* ---------- 4. 填入 ---------- */
  var f = Q.fill("1.B 2.ACD 3.错 4.线粒体|细胞质 5.A 6.B 7.甲");
  check("7 题全部填入", f.filled === 7, { filled: f.filled, count: f.count, results: f.results });
  // UEditor 那道：必须走 UE.setContent 写进去（直接改 iframe body 页面不认）
  var fw = document.getElementById("fr").contentWindow;
  check("UEditor 填空题写进了编辑器", /甲/.test(String(fw.__edWrite || "")),
        { write: fw.__edWrite, fired: fw.__edFired });
  var got = window.__clicks.slice().sort().join(",");
  check("点中的选项正确（1B 2A2C2D 3错 + iframe 两道）",
        got === ["1B", "2A", "2C", "2D", "3错", "5甲", "6乙"].sort().join(","), got);
  var blanks = [].slice.call(document.querySelectorAll("ul.Zy_ulTk input")).map(function (i) { return i.value; });
  check("填空题按 | 分空写入", blanks[0] === "线粒体" && blanks[1] === "细胞质", blanks);
  check("没有点提交按钮", window.__submitted === 0, window.__submitted);

  /* ---------- 5. 判断题误判回归 ---------- */
  var f2 = Q.fill("1.B 2.AC 3.不正确");
  var j3 = (f2.results || []).filter(function (x) { return x.num === "3"; })[0];
  check("「不正确」判成错，不判成对", j3 && /错/.test(j3.msg || ""), j3);

  /* ---------- 6. 判断题回字母（AI 常这么答） ---------- */
  var f4 = Q.fill("1.B 2.AC 3.A");
  var j4 = (f4.results || []).filter(function (x) { return x.num === "3"; })[0];
  check("判断题回 A 认成「对」", j4 && j4.ok && /对/.test(j4.msg || ""), j4);
  var f5 = Q.fill("1.B 2.AC 3.B");
  var j5 = (f5.results || []).filter(function (x) { return x.num === "3"; })[0];
  check("判断题回 B 认成「错」", j5 && j5.ok && /错/.test(j5.msg || ""), j5);

  /* ---------- 7. 连续用：同一份答案填两次不能把选项点掉 ---------- */
  // 用户会反复点「填入答案」，第二次若还去点已选中的 li，多选题会把选项取消、
  // 判断题会把选中态点没（学习通点击是 toggle）。
  Q.fill("1.B 2.AC 3.对");
  var before = window.__clicks.length;
  var again = Q.fill("1.B 2.AC 3.对");
  var added = window.__clicks.length - before;
  check("连填两次：第二次一次都不点", added === 0, {added: added});
  // 页面有 6 题、这份答案只有 3 题，4-6 会报「没有这道题的答案」，只看前 3 题
  var first3 = (again.results || []).filter(function (x) { return "123".indexOf(x.num) >= 0; });
  check("连填两次：前 3 题仍报成功", first3.length === 3 && first3.every(function (x) { return x.ok; }),
        first3);
  var stillOn = [].slice.call(document.querySelectorAll("li.answerBg")).map(function (li) {
    return li.getAttribute("data-k");
  });
  // 2D 是前面「2.ACD」那次留下的：多选不自动反选（见下一条断言），这里只要确认
  // 这次填的 4 个没被第二次点击取消掉。
  var keep = ["1B", "2A", "2C", "3对"].every(function (k) { return stillOn.indexOf(k) >= 0; });
  check("连填两次：选中态没被点掉", keep, stillOn.sort());
  check("没有点提交按钮（连填两次后）", window.__submitted === 0, window.__submitted);

  /* ---------- 8. 多选：页面上多选的项要提示，不能悄悄留着 ---------- */
  Q.fill("2.ABC");                       // 先多选 A B C
  var f6 = Q.fill("2.A");                // 再把答案改成只有 A
  var m2 = (f6.results || []).filter(function (x) { return x.num === "2"; })[0];
  check("多选答案变少时提示「还多选了」", m2 && /多选/.test(m2.msg || ""), m2);
  // 界面靠 need 把「填上了但会判错」的题标红；只有 msg 的话会被埋在绿字里。
  check("多选残留同时标 need（界面标红）", m2 && m2.need === true, m2 && m2.need);
  check("fill 汇总 need 数", f6.need >= 1, {need: f6.need, filled: f6.filled});

  out.push("DONE");
  document.getElementById("out").textContent = out.join("\n");
}
</script>
</body></html>
"""

FRAME = r"""<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="questionLi">
  <h3 class="mark_name">5.（单选题）iframe 里的第一题</h3>
  <div class="questionContent">iframe 里的第一题</div>
  <ul><li data-k="5甲">A. 甲</li><li data-k="5乙">B. 乙</li></ul>
</div>
<div class="questionLi">
  <h3 class="mark_name">6.（单选题）iframe 里的第二题</h3>
  <div class="questionContent">iframe 里的第二题</div>
  <ul><li data-k="6甲">A. 甲</li><li data-k="6乙">B. 乙</li></ul>
</div>

<!-- 填空用 UEditor 富文本的题（学习通新版就是这么写的，第 16 题实测）：
     内容藏在 iframe 里，页面上只有一个 display:none 的 textarea，
     外加两个存答案 / 题型的 hidden input（不能当「空」数）。 -->
<div class="questionLi" data-q="7">
  <h3 class="mark_name">7.（填空题）富文本填空的题。</h3>
  <div class="questionContent">富文本填空的题。</div>
  <ul class="Zy_ulTk">
    <div class="blankItemDiv" data-k="7blank">
      <span class="font14 tiankong">第1空：</span>
      <div class="edui-editor"><iframe id="ued_1"></iframe></div>
      <textarea id="answerEditor777" style="display:none"></textarea>
      <input type="hidden" name="tiankongsize777" value="标准答案">
      <input type="hidden" name="answertype777" value="2">
    </div>
  </ul>
</div>
<script>
// UEditor 的最小替身：页面靠它拿内容，直接改 iframe body 是不算的
window.__eds = {};
window.__edWrite = null;
window.__edFired = 0;
window.UE = { getEditor: function (id) {
  if (!window.__eds[id]) {
    window.__eds[id] = {
      _h: "",
      setContent: function (h) {
        this._h = h; window.__edWrite = h;
        var t = document.getElementById(id); if (t) t.value = h;
      },
      getContent: function () { return this._h; },
      fireEvent: function () { window.__edFired++; }
    };
  }
  return window.__eds[id];
} };
</script>
</body></html>
"""

# 上一套题（切节残留的旧 iframe）。题目文字带「旧题」两字，方便断言有没有混进来。
FRAME_OLD = r"""<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="questionLi">
  <h3 class="mark_name">1.（单选题）旧题：上一套的第一题</h3>
  <div class="questionContent">旧题：上一套的第一题</div>
  <ul><li data-k="旧1A">A. 甲</li><li data-k="旧1B">B. 乙</li></ul>
</div>
<div class="questionLi">
  <h3 class="mark_name">2.（单选题）旧题：上一套的第二题</h3>
  <div class="questionContent">旧题：上一套的第二题</div>
  <ul><li data-k="旧2A">A. 甲</li><li data-k="旧2B">B. 乙</li></ul>
</div>
</body></html>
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


def _run():
    core = open(os.path.join(ROOT, "quiz_core.js"), encoding="utf-8").read()
    with open(os.path.join(FIXTURE, "quiz-frame.html"), "w", encoding="utf-8") as f:
        f.write(FRAME)
    with open(os.path.join(FIXTURE, "quiz-frame-old.html"), "w", encoding="utf-8") as f:
        f.write(FRAME_OLD)
    html = PAGE.replace("<script>", "<script>" + core + "\n", 1)
    with open(os.path.join(FIXTURE, "quiz.html"), "w", encoding="utf-8") as f:
        f.write(html)

    srv, port = serve()
    url = "http://127.0.0.1:%d/quiz.html" % port
    try:
        proc = subprocess.run(
            [EDGE, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
             "--virtual-time-budget=12000", "--dump-dom", url],
            capture_output=True, text=True, timeout=90)
    finally:
        srv.shutdown()

    dom = proc.stdout or ""
    m = re.search(r'<pre id="out">(.*?)</pre>', dom, re.S)
    text = (m.group(1) if m else dom).replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")
    print(text)
    fails = len(re.findall(r"^FAIL", text, re.M))
    if "DONE" not in text:
        print("\n!! harness 没跑完（页面或 iframe 没加载出来）")
        if proc.stderr:
            print(proc.stderr[:300])
        return 2
    print("\n结果：%s" % ("全部通过" if fails == 0 else "失败 %d 项" % fails))
    return 0 if fails == 0 else 1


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
