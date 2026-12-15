#!/usr/bin/env python3
"""学习通适配器离线验证。

思路：本地起一个 http 服务托管模拟学习通三层 iframe 的页面，headless Edge 打开 harness.html，
把 platforms/chaoxing.py 里每段 JS 在**真实的对应 frame** 里跑一遍，结果写进 DOM，
最后由 `--dump-dom` 抓回来。不依赖 CDP（这里只需要验证选择器/JS 逻辑）。

用法：python3 tests/test_chaoxing.py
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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixture")
sys.path.insert(0, ROOT)

from platforms.chaoxing import ChaoxingAdapter as CX  # noqa: E402
import sysplat  # noqa: E402

# 2026-10-25：Edge 路径改为跨平台定位（Windows 上原来写死 Mac 路径跑不了），
# 找不到时退回原 Mac 默认路径。
EDGE = (sysplat.find_edge()
        or "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")

ATTRS = ["STATUS_JS", "QUIZ_STATUS_JS", "LOGIN_JS", "PROGRESS_JS", "MEMORY_JS", "NEXT_JS",
         "CLICK_VIDEO_JS", "CLICK_FIRST_SECTION_JS", "PROMPT_JS", "RESUME_JS", "QUIZ_JS",
         "TASK_POINTS_JS", "VIDEO_ERROR_JS"]

HARNESS = r"""<!doctype html><html><head><meta charset="utf-8"><title>cx-test</title>
<style>body{font:14px/1.5 -apple-system,monospace}#out{white-space:pre}</style></head><body>
<pre id="out">running…</pre>
<div class="prev_ul"><ul><li class="on">1.1 视频</li><li>文档</li><li>章节测验</li></ul></div>
<div class="chapter_head"><h2 class="xs_head_name">已完成任务点: <span>1</span>/3</h2></div>
<div id="coursetree">
  <div class="posCatalog_level">第一讲</div>
  <div class="posCatalog_select" id="cur1">
    <span class="posCatalog_name" title="绪论"><em class="posCatalog_sbar">1.1</em> 绪论</span>
  </div>
  <div class="posCatalog_select posCatalog_active" id="cur2">
    <span class="posCatalog_name" title="基本概念"><em class="posCatalog_sbar">1.2</em> 基本概念</span>
    <input type="hidden" value="1" class="jobUnfinishCount">
    <span class="catalog_points_yi"><span class="orangeNew">1</span></span>
  </div>
  <div class="posCatalog_select" id="cur3">
    <span class="posCatalog_name" title="章节测验"><em class="posCatalog_sbar">1.3</em> 章节测验</span>
    <input type="hidden" value="1" class="jobUnfinishCount">
    <span class="catalog_points_yi"><span class="orangeNew">1</span></span>
  </div>
</div>
<div id="prevNextFocus" class="prevNextFocus clearfix"><div id="prevNextFocusNext" class="prev_next next">下一节</div></div>
<iframe id="iframe" src="mid.html" style="width:900px;height:520px"></iframe>
<script>
var JS = __JS__;
var out = [], fails = 0, dones = 0;
function say(ok, name, detail) {
  if (!ok) fails++;
  out.push((ok ? "PASS  " : "FAIL  ") + name + (detail === undefined ? "" : "  -> " + JSON.stringify(detail)));
  document.getElementById("out").textContent = out.join("\n");
}
function check(name, ok, detail) { say(ok, name, detail); }
function r(win, expr) { return win.eval("(" + expr + ")"); }
function run(win, code) { return win.eval(code); }
function getFrame(win, sel) {
  var f = win.document.querySelector(sel);
  return f ? f.contentWindow : null;
}
function clickAt(doc, x, y) {
  var el = doc.elementFromPoint(x, y);
  if (!el) return null;
  (el.closest("div,span,a,i") || el).click();
  return el.id || el.className || el.tagName;
}

function boot() {
  var top_ = window;
  var mid = getFrame(top_, "#iframe");
  var vid = mid ? getFrame(mid, ".ans-insertvideo-online") : null;
  if (!vid || !vid.document.getElementById("video_html5_api")) {
    document.title = "not-ready"; setTimeout(boot, 300); return;
  }
  try { runAll(top_, mid, vid); } catch (e) { check("脚本异常", false, String(e)); }
  // 倍速纪律要等注入脚本自己绑上（1.5 秒定时器），所以收尾放到异步里
  setTimeout(function () {
    try { rateChecks(vid); } catch (e) { check("倍速纪律用例执行", false, String(e)); }
    document.title = fails ? "FAIL:" + fails : "OK";
    document.getElementById("out").textContent = out.join("\n") + "\nDONE";
  }, 2200);
}

function runAll(top_, mid, vid) {
  // 1 顶层：无视频
  check("顶层 STATUS 返回 null", r(top_, JS.STATUS_JS) === null);
  check("LOGIN_JS = false", r(top_, JS.LOGIN_JS) === false, r(top_, JS.LOGIN_JS));

  // 2 目录树
  var prog = JSON.parse(r(top_, JS.PROGRESS_JS));
  check("sections_total=3", prog.sections_total === 3, prog);
  check("sections_done=1", prog.sections_done === 1, prog);
  check("overall_pct=33", prog.overall_pct === 33, prog);
  var mem = JSON.parse(r(top_, JS.MEMORY_JS));
  check("memory 3 个节点", mem.sections.length === 3, mem.sections);
  check("节点1 done", mem.sections[0].done === true);
  check("节点2 undone", mem.sections[1].done === false);
  check("current 命中 active 节点", mem.current.indexOf("1.2") === 0, mem.current);

  // 3 导航
  var nx = r(top_, JS.NEXT_JS);
  check("NEXT 命中 #prevNextFocusNext", nx && nx.info === "next-button", nx);
  var cv = r(top_, JS.CLICK_VIDEO_JS);
  check("CLICK_VIDEO 命中'视频'标签", cv && cv.info === "tab-video", cv);

  // 4 视频在第三层
  var st = r(vid, JS.STATUS_JS);
  check("最内层 STATUS 有 video", st && typeof st === "object", st);
  if (!st) return;
  ["paused", "ended", "t", "d", "rate", "muted"].forEach(function (k) {
    check("status." + k + " 存在", Object.prototype.hasOwnProperty.call(st, k), st);
  });
  check("duration=600", st.d === 600, st);
  check("ended=false", st.ended === false, st);

  // 5 倍速 / 静音
  run(vid, JS.RATE_JS.replace("%s", "1.5"));
  var st2 = r(vid, JS.STATUS_JS);
  check("playbackRate=1.5", Math.abs(st2.rate - 1.5) < 0.01, st2.rate);

  run(vid, JS.MUTE_JS);
  check("muted=true", r(vid, JS.STATUS_JS).muted === true);

  // 6 弹题
  vid.__showQuiz();
  var qs = r(vid, JS.QUIZ_STATUS_JS);
  check("QUIZ_STATUS active/question", qs.active === true && qs.kind === "question", qs);
  var c1 = r(vid, JS.QUIZ_JS);
  check("第一次给选项坐标", !!(c1 && typeof c1.x === "number"), c1);
  var hit1 = c1 ? clickAt(vid.document, c1.x, c1.y) : null;
  check("坐标落在选项上", (vid.__opts || []).length === 1, { hit: hit1, opts: vid.__opts });
  var c2 = r(vid, JS.QUIZ_JS);
  check("第二次给提交按钮", !!(c2 && typeof c2.x === "number"), c2);
  var hit2 = c2 ? clickAt(vid.document, c2.x, c2.y) : null;
  check("提交被点一次", (vid.__submitted || 0) === 1, { hit: hit2, n: vid.__submitted });
  vid.__hideQuiz();

  // 7 完成判定
  vid.__t = 599;
  check("599/600 判 ended", r(vid, JS.STATUS_JS).ended === true);

  // 8 注入脚本
  try {
    vid.eval(JS.INJECT);
    check("inject_chx.js 在视频 frame 执行成功", vid.__CX_AP === true);
    check("inject 屏蔽了 visibilitychange", (function () {
      try { vid.document.addEventListener("visibilitychange", function () {}); return true; }
      catch (e) { return false; }
    })());
    check("visibilityState 伪装成 visible", vid.document.visibilityState === "visible");
  } catch (e) {
    check("inject_chx.js 执行", false, String(e));
  }

  // 10 新版课程首页目录（mooc-ans 的 .timeline > h3.clearfix）
  //    2026-10-25 之前完全认不出：从课程首页恢复过来的会话一个节都点不动，
  //    空转三轮后被误判成"这门全刷完了"并自动暂停。
  try {
    [].slice.call(top_.document.querySelectorAll('.posCatalog_select, .chapter_item'))
      .forEach(function (e) { e.parentNode.removeChild(e); });
    var tl = top_.document.createElement('div');
    tl.className = 'timeline';
    tl.innerHTML =
      '<div class="units"><div class="leveltwo">' +
      '<h3 class="clearfix"><a href="#a1" aria-label="1.1 已刷完的节"><span class="fl fontCon">' +
        '<span class="chapterNumber">1.1</span>' +
        '<span class="articlename" title="已刷完的节">已刷完的节</span>' +
        '</span><span class="icon"><em class="blank"></em></span></a></h3>' +
      '<h3 class="clearfix"><a href="#a2" aria-label="1.2 还没刷的节"><span class="fl fontCon">' +
        '<span class="chapterNumber">1.2</span>' +
        '<span class="articlename" title="还没刷的节">还没刷的节</span>' +
        '</span><span class="icon"><input type="hidden" class="knowledgeJobCount" value="2">' +
        '<em class="orange">2</em></span></a></h3>' +
      '</div></div>';
    top_.document.body.insertBefore(tl, top_.document.body.firstChild);

    var n1 = r(top_, JS.CLICK_FIRST_SECTION_JS);
    check("新版目录能认出小节并跳过已刷完的",
          n1 && n1.info === "还没刷的节", n1 && n1.info);

    // 把剩下那节也标成 blank（=全刷完），必须返回 null，不能死循环点它
    tl.querySelector('em.orange').className = 'blank';
    tl.querySelector('em.blank').textContent = '';
    var n2 = r(top_, JS.CLICK_FIRST_SECTION_JS);
    check("新版目录全刷完时返回 null（不许反复点）", n2 === null, n2);
  } catch (e) {
    check("新版目录用例执行", false, String(e));
  }

  // 11 换节瞬间的目录定位（2026-10-25 修复点）
  //    active class 在换节那几秒常常还是空的，以前 idx=-1 就从目录**第一个**未完成节点找，
  //    于是往回跳到最前面漏刷的小节 —— 用户看到的就是"两个视频来回跳"。
  //    现在优先用节点 id（"cur"+URL 里的 chapterId）定位；定位不到也绝不回头找。
  try {
    var cat = top_.document.createElement('div');
    cat.id = 'cat2';
    cat.innerHTML =
      '<div class="posCatalog_select" id="cur1"><span class="posCatalog_name">1.1 漏刷的节</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>' +
      '<div class="posCatalog_select" id="cur2"><span class="posCatalog_name">1.2 当前节</span></div>' +
      '<div class="posCatalog_select" id="cur3"><span class="posCatalog_name">1.3 下一节</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>';
    top_.document.body.insertBefore(cat, top_.document.body.firstChild);
    var _oldUrl = top_.location.href;
    // cur2 故意不带 active class：这就是换节那一瞬间的真实状态
    top_.history.replaceState(null, '', '?chapterId=2');

    var n3 = r(top_, JS.NEXT_JS);
    check("换节时按 chapterId 定位当前节点（不往回跳）",
          n3 && n3.info === "next-node:1.3 下一节", n3 && n3.info);

    // 对不上任何节点 = 目录状态异常：宁可交给官方按钮，也不许回头点 1.1
    top_.history.replaceState(null, '', '?chapterId=999');
    var n4 = r(top_, JS.NEXT_JS);
    check("chapterId 对不上时不许往回跳",
          !(n4 && n4.info === "next-node:1.1 漏刷的节"), n4 && n4.info);

    top_.history.replaceState(null, '', _oldUrl);
    cat.parentNode.removeChild(cat);
  } catch (e) {
    check("目录定位用例执行", false, String(e));
  }

  // 11b 防回跳回归（生物第 4 章某任务点刷不了时，在第 5 章加载慢过 5 秒绝不拉回第 4 章）
  try {
    var catBack = top_.document.createElement('div');
    catBack.id = 'catBack';
    catBack.innerHTML =
      '<div class="posCatalog_select" id="cur401"><span class="posCatalog_name">4.1 生物坏任务点</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>' +
      '<div class="posCatalog_select posCatalog_active" id="cur501"><span class="posCatalog_name">5.1 当前第5章</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>' +
      '<div class="posCatalog_select" id="cur502"><span class="posCatalog_name">5.2 后面未刷节</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>';
    top_.document.body.insertBefore(catBack, top_.document.body.firstChild);
    var _oldUrlB = top_.location.href;
    top_.history.replaceState(null, '', '?chapterId=501');

    // 在第 5 章时调 CLICK_FIRST_SECTION_JS：只允许往后找 5.2，绝不能往回点 4.1
    var cb1 = r(top_, JS.CLICK_FIRST_SECTION_JS);
    check("播放页无视频兜底绝不往回跳到前面未完成的第4章",
          cb1 && cb1.info === "5.2 后面未刷节", cb1 && cb1.info);

    // 如果 5.2 已在 __cxSkipNames 跳过名单里，NEXT_JS 必须跳过它而不重复点
    top_.window.__cxSkipNames = ["5.2 后面未刷节"];
    var cb2 = r(top_, JS.NEXT_JS);
    check("NEXT_JS 尊重 __cxSkipNames 跳过已失败小节",
          !(cb2 && cb2.info === "next-node:5.2 后面未刷节"), cb2 && cb2.info);
    top_.window.__cxSkipNames = [];

    // 已经到最后一节（5.2）且第 4 章 4.1 未完成：CLICK_FIRST_SECTION_JS 必须返回 null，绝不拉回 4.1
    top_.history.replaceState(null, '', '?chapterId=502');
    var cb3 = r(top_, JS.CLICK_FIRST_SECTION_JS);
    check("到末节时无视频兜底返回 null（绝不往回拉到第4章）", cb3 === null, cb3);

    top_.history.replaceState(null, '', _oldUrlB);
    catBack.parentNode.removeChild(catBack);
  } catch (e) {
    check("防回跳回归用例执行", false, String(e));
  }

  // 12 目录翻页的跳过词表（2026-10-25 修复点）：
  //    名字带「实验」的多数是实验课视频，按测验跳过等于整章弃刷
  //    （实测 13.3~13.7 全是"(实验)"被跳过，直接窜到 14.6）。
  try {
    var cat2 = top_.document.createElement('div');
    cat2.innerHTML =
      '<div class="posCatalog_select" id="cur10"><span class="posCatalog_name">2.1 当前节</span></div>' +
      '<div class="posCatalog_select" id="cur11"><span class="posCatalog_name">2.2 酶的性质(实验)</span>' +
        '<input type="hidden" class="jobUnfinishCount" value="1"></div>';
    top_.document.body.insertBefore(cat2, top_.document.body.firstChild);
    var _oldUrl2 = top_.location.href;
    top_.history.replaceState(null, '', '?chapterId=10');
    var n5 = r(top_, JS.NEXT_JS);
    check("带「实验」的小节不再被当测验跳过",
          n5 && n5.info === "next-node:2.2 酶的性质(实验)", n5 && n5.info);
    top_.history.replaceState(null, '', _oldUrl2);
    cat2.parentNode.removeChild(cat2);
  } catch (e) {
    check("跳过词表用例执行", false, String(e));
  }

  // 13 任务点清单（2026-10-26）：同一个视频挂多个任务点时 jobid 不同，
  //    必须逐个认出来；同一个任务点渲染出多份 DOM 时只能算一个；
  //    下载附件/普通作业没有 .ans-job-icon，不能算"还剩任务"。
  try {
    var box = mid.document.createElement("div");
    box.id = "fakeTaskPoints";
    box.innerHTML =
      '<div class="ans-attach-ct videoContainer"><div class="ans-job-icon" aria-label="任务点未完成"></div>' +
        '<iframe data=\'{"_jobid":"job-1","objectid":"obj-1","name":"同名视频.mp4"}\' src="about:blank"></iframe></div>' +
      '<div class="ans-attach-ct videoContainer"><div class="ans-job-icon" aria-label="任务点未完成"></div>' +
        '<iframe data=\'{"_jobid":"job-2","objectid":"obj-1","name":"同名视频.mp4"}\' src="about:blank"></iframe></div>' +
      '<div class="ans-attach-ct videoContainer"><div class="ans-job-icon" aria-label="任务点已完成"></div>' +
        '<iframe data=\'{"_jobid":"job-3","objectid":"obj-1","name":"同名视频.mp4"}\' src="about:blank"></iframe></div>' +
      // 同一个 jobid 的重复 DOM：只能留一条
      '<div class="ans-attach-ct videoContainer" style="display:none"><div class="ans-job-icon" aria-label="任务点未完成"></div>' +
        '<iframe data=\'{"_jobid":"job-1","objectid":"obj-1","name":"同名视频.mp4"}\' src="about:blank"></iframe></div>' +
      // 下载附件：没有任务点图标，不算任务
      '<div class="ans-attach-ct"><iframe class="downloadfile" data=\'{"objectid":"file-1","name":"讲义.pdf"}\' src="about:blank"></iframe></div>';
    mid.document.body.appendChild(box);
    var tps = JSON.parse(r(mid, JS.TASK_POINTS_JS));
    check("任务点清单：3 个视频任务点（重复 DOM 合并）", tps.length === 3, tps);
    check("任务点清单：jobid 各不同", tps.map(function (x) { return x.jobid; }).sort().join(",") === "job-1,job-2,job-3", tps);
    check("任务点清单：job-3 已完成", tps.filter(function (x) { return x.jobid === "job-3"; })[0].done === true, tps);
    check("任务点清单：下载附件不算任务点", !tps.some(function (x) { return x.kind === "doc"; }), tps);
    box.parentNode.removeChild(box);
  } catch (e) {
    check("任务点清单用例执行", false, String(e));
  }

  // 16 视频加载失败（9004）识别（2026-10-26 16.4.1 现场）：iframe 里没有 <video>，
  //    可见的 #note1-wrap 写着「视频加载失败，请稍后再试【9004】」。
  try {
    var errBox = vid.document.createElement("div");
    errBox.id = "note1-wrap";
    errBox.style.cssText = "display:block;width:400px;height:40px";
    errBox.textContent = "视频加载失败，请稍后再试【9004】";
    vid.document.body.appendChild(errBox);
    var verr = r(vid, JS.VIDEO_ERROR_JS);
    check("视频 9004 能识别", verr && verr.code === "9004", verr);
    errBox.parentNode.removeChild(errBox);
  } catch (e) {
    check("视频 9004 用例执行", false, String(e));
  }

  // 9 登录失效识别（2026-10-25 实测）：缺 clazzid / enc 过期 / 会话被踢，
  //   学习通都只回一个「温馨提示 / 用户未登录」的空壳，而地址栏还是 studentstudy，
  //   所以 URL 规则认不出来。以前漏了这四个字，驱动就在空壳上一直点一直等，
  //   用户看到的就是"登录不上、也不开刷"。
  try {
    // 顺序不能反：check() 会把用例名写进 #out，而 #out 的文本也算 innerText。
    // 先测"正常页不误判"，再加"用户未登录"的假提示测命中 —— 否则第一条用例名
    // 自己就把第二条喂成阳性了（这里踩过）。
    check("正常课程页不误判为要登录", r(top_, JS.LOGIN_JS) === false,
          top_.document.body.innerText.replace(/\s+/g, " ").slice(0, 90));
    var d = top_.document.createElement("div");
    d.textContent = "温馨提示 用户未登录";
    top_.document.body.appendChild(d);
    check("「用户未登录」判为要登录", r(top_, JS.LOGIN_JS) === true);
  } catch (e) {
    check("登录识别用例执行", false, String(e));
  }
}

// 5.1 注入脚本的倍速纪律（2026-10-25 修复点）：
//   没交代目标倍速时不许自己改，交代了才按目标值纠正。
//   以前写死 `window.__CX_RATE || 2`，看板里选 1.5 会被它按回 2 倍。
//   注入脚本靠 1.5 秒定时器 bind() 才挂上 ratechange 监听，所以这段必须异步跑。
function rateChecks(vid) {
  var vel = vid.document.querySelector("#video_html5_api") || vid.document.querySelector("video");
  if (!vel) { check("倍速纪律：找到 video", false); return; }
  vel.playbackRate = 1.5;
  vel.dispatchEvent(new Event("ratechange"));
  check("未设目标倍速时不强改", Math.abs(vel.playbackRate - 1.5) < 0.01, vel.playbackRate);
  vid.__CX_RATE = 1.0;
  vel.dispatchEvent(new Event("ratechange"));
  check("设了目标倍速就按目标纠正", Math.abs(vel.playbackRate - 1.0) < 0.01, vel.playbackRate);
  vid.__CX_RATE = undefined;
  try { vel.playbackRate = 1.5; } catch (e) {}
}

window.addEventListener("load", function () { setTimeout(boot, 1200); });
</script></body></html>
"""


def serve():
    os.chdir(FIXTURE)
    handler = http.server.SimpleHTTPRequestHandler

    class Quiet(handler):
        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), Quiet)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def _run():
    payload = {a: getattr(CX, a) for a in ATTRS}
    payload["RATE_JS"] = CX.RATE_JS
    payload["MUTE_JS"] = CX.MUTE_JS
    payload["INJECT"] = open(os.path.join(ROOT, "inject_chx.js"), encoding="utf-8").read()
    html = HARNESS.replace("__JS__", json.dumps(payload, ensure_ascii=False))
    with open(os.path.join(FIXTURE, "harness.html"), "w", encoding="utf-8") as f:
        f.write(html)

    srv, port = serve()
    url = "http://127.0.0.1:%d/harness.html" % port
    proc = subprocess.run([EDGE, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
                           "--virtual-time-budget=12000", "--dump-dom", url],
                          capture_output=True, text=True, timeout=90)
    srv.shutdown()
    dom = proc.stdout or ""
    m = re.search(r"<pre id=\"out\">(.*?)</pre>", dom, re.S)
    text = (m.group(1) if m else dom).replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")
    print(text)
    fails = len(re.findall(r"^FAIL", text, re.M))
    if "DONE" not in text:
        print("\n!! harness 没跑完（页面可能没加载出来）")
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
