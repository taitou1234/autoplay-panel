#!/usr/bin/env python3
"""学习通 / 超星（chaoxing.com）平台适配器。

**按 2026-10 真实页面校准过的结构**（不是猜的）：

刷课页（顶层，URL 含 `/mycourse/studentstudy`）：
    目录节点   .posCatalog_select，当前节点 class 带 posCatalog_active
    编号       .posCatalog_sbar            （1.1 / 1.2）
    标题       .posCatalog_name[title]
    未完成标记 .jobUnfinishCount[value]    （hidden input，value=剩余任务点数）
               或 .catalog_points_yi / .orangeNew
    总进度     .chapter_head 里 "已完成任务点: 0/48"
    下一节     #prevNextFocusNext（div.prev_next），旁边还有 #prevNextFocus
    iframe     #iframe → knowledge/cards?... → ananas/modules/video/index.html
    视频       #video_html5_api（video.vjs-tech）
    弹题       .ans-videoquiz / .ans-videoquiz-opt / .ans-videoquiz-submit

课程页（mooc2-ans /mycourse/stu）里的目录用的是另一套 class（.chapter_item[id^=cur]），
所以 cNodes() 两种都认；点任务点会跳到 studentstudy，之后就走上面那套。

视频在第三层 iframe 里，所以视频相关的 JS 全部要发到对应的 executionContext 执行，
driver.py 负责按 context 找过去（needs_iframe = True）。
"""

import json
import re

from .base import Adapter

NAME = "学习通"
KEYWORD = "chaoxing.com"
URL_HINTS = ("chaoxing.com", "edu.cn/star3",)
# 刷课页优先（/mycourse/stu 只是课程门户，没有视频）
PREFER_HINTS = ("studentstudy", "knowledge/cards", "ananas/modules")
# “能刷的课页”长什么样：真正挂着播放器的刷课页/章节页。个人空间(i.chaoxing)、
# 平台首页、以及 2026-10 新版“课程门户 / AI 工作台”（mooc2-ans/mycourse/stu）
# 都不带视频和课程目录，不能算课页 —— 以前把它们算进来，开机就会抱着门户页
# 空等（面板提示“页面不在课程里”），旁边另一家开着真课页也不去刷（2026-10-30）。
BRUSH_RE = r"studentstudy|knowledge/cards|ananas/modules"
GUARD = "__CX_AP"
# 2.0：2026-10 起学习通播放器原生就有"2倍"这一档（官方给的速度，服务端记录不算异常）。
# 早年这里定 1.5 是因为当时 2 倍会被记异常；哪天又变回去了，把这个数改回 1.5 就好。
RATE = 2.0
NEEDS_IFRAME = True
INJECT_FILE = "inject_chx.js"
# 「这一节要不要人工」的判定词表。
# 2026-10-25 去掉了 实验/报告/讨论/实训：名字带这些的绝大多数是**实验课视频**
# （实测 13.3 酶的性质(实验)、13.7 植物组织中可溶性蛋白质的测定(实验) 都是视频课，
#  之前被这一条判成"测验/作业,需要人工处理"，任务表一直挂着、永远不去刷）。
# 真的碰到实验报告那种纯作业节，driver 会分诊出 'work' 并走"跳过/等待人工"，不会卡死。
QUIZ_RE_PATTERN = r"测验|作业|考试|测试|章节练习|问卷|调查"
# 目录翻页时"这一节别自动进"的词表，比上面更窄——只排除确定是测验的。
NEXT_SKIP_PATTERN = r"测验|作业|考试|测试|章节练习|问卷|调查"
# 阅读类任务（拓展阅读/文档）：无视频，靠“把页面养着”走去挂阅读时长，driver 会等待直到平台确认完成
READING_RE_PATTERN = r"阅读|文档"

# 分诊：这一节里实际是什么。视频 frame 自己答 'video'；作业/测验 iframe 答 'work'；
# 文档/PDF 播放器答 'doc'；目录/课程页答 'course'；看不出来回 null（让别的 frame 答）。
TASK_KIND_JS = r"""
(function(){
  try {
    // 有真正的媒体元素（视频或音频）就算媒体任务。音频任务点以前完全认不出来，
    // 页面没 <video> 就被当成"无视频"来回点目录。
    if (document.querySelector('#video_html5_api, video.vjs-tech, video, audio')) return 'video';
    var s = '';
    [].slice.call(document.querySelectorAll('iframe')).forEach(function(f){
      try { s += ' ' + String(f.src || ''); } catch (e) {}
    });
    s += ' ' + String(location.href || '');
    if (/ananas\/modules\/(video|media|audio)|\/video\/|\/audio\//i.test(s)) return 'video';
    if (/doHomeWork|doTest|\/work\/|workPoint|\/exam|homework|vote|questionnaire|live/i.test(s)) return 'work';
    // 只认真正的文档/PDF/PPT 查看器。下载附件（flash/downloadfile/.swf）不算阅读：
    // 以前把它当 doc，驱动会对着一个下载链接挂 12 分钟阅读时长。
    if (/pan-yz|panView|ananas\/modules\/(pdf|doc|ppt|office)|officefile|\/pdf\/|\/doc\//i.test(s)) return 'doc';
    if (document.querySelector('.posCatalog_select, .chapter_item, #chapter')) return 'course';
    return null;
  } catch (e) { return null; }
})()
"""

# 本节的任务点清单（学习通 knowledge/cards 里的 .ans-attach-ct）。
# 比"页面上有几个 <video>"准：同一个视频可能被老师挂成多个任务点
# （13.7 实测 3 个同 objectid、不同 jobid 的视频，平台要求逐个看完），
# 也可能同一个任务点在页面里渲染出多份 DOM 副本。
# 返回数组；driver 用它判断还剩哪些非视频任务、每个视频任务点是否已完成。
TASK_POINTS_JS = r"""
(function(){
  function vis(e){
    try { return !!(e && e.offsetParent !== null && e.getBoundingClientRect().width > 0); }
    catch (x) { return false; }
  }
  function kindOf(e, f, name){
    var s = String((f && f.src) || '');
    var cls = String((e && e.className) || '') + ' ' + String((f && f.className) || '');
    if (/ananas\/modules\/(video|media)|\/video\//i.test(s) || /videoContainer|ans-job-video/i.test(cls)) return 'video';
    if (/ananas\/modules\/audio|\/audio\//i.test(s)) return 'audio';
    if (/ananas\/modules\/(work|exam)|doHomeWork|doTest|vote|questionnaire|\/work\/|\/live\//i.test(s)) return 'work';
    if (/pan-yz|panView|ananas\/modules\/(pdf|doc|ppt|office)|officefile|\/pdf\/|\/doc\//i.test(s)) return 'doc';
    if (/\.(pdf|docx?|pptx?|xlsx?)(\?|$)/i.test(String(name || ''))) return 'doc';
    return 'unknown';
  }
  var out = [], seen = {};
  var cards = document.querySelectorAll('.ans-attach-ct');
  for (var i = 0; i < cards.length; i++) {
    var e = cards[i], f = e.querySelector('iframe');
    var meta = {};
    try { meta = JSON.parse(f ? (f.getAttribute('data') || '{}') : '{}'); } catch (x) {}
    var jobid = String((meta && (meta._jobid || meta.jobid)) || '');
    var name = String((meta && meta.name) || '');
    var objid = String((meta && meta.objectid) || '');
    var workid = String((meta && meta.workid) || '');
    // 真正的"同一个任务点"用 jobid 认；没有 jobid 才退回 objectid/workid。
    var key = jobid || (objid + '|' + workid + '|' + name);
    if (!key || key === '||') key = 'card-' + i;
    var icon = e.querySelector('.ans-job-icon');
    var aria = icon ? String(icon.getAttribute('aria-label') || '') : '';
    var kind = kindOf(e, f, name);
    // 只收真正的任务点。下载附件（.swf/PPT 文件）和普通作业卡片没有
    // .ans-job-icon，也没挂 jobid，不能算"还剩任务"，否则会误报要人工。
    if (!icon && !(jobid && (kind === 'video' || kind === 'audio'))) continue;
    var finished = /已完成/.test(aria) ? true
                 : (/未完成/.test(aria) ? false
                 : /ans-job-finished/.test(String(e.className || '')));
    var r = e.getBoundingClientRect();
    var item = {
      i: i, key: key, jobid: jobid, objectid: objid, workid: workid,
      name: name.slice(0, 80), kind: kind,
      done: finished, vis: vis(e),
      src: f ? String(f.src || '').slice(-100) : '',
      x: r.left + r.width / 2, y: r.top + r.height / 2
    };
    // 同一个 jobid 渲染出多份：留可见的那份；都不可见就留"已完成"的那份。
    if (seen[key] !== undefined) {
      var old = out[seen[key]];
      if ((item.vis && !old.vis) || (item.vis === old.vis && item.done && !old.done)) out[seen[key]] = item;
      continue;
    }
    seen[key] = out.length;
    out.push(item);
  }
  return out.length ? JSON.stringify(out) : null;
})()
"""

STATUS_JS = r"""
(function(){
  // 视频和音频都算任务媒体。学习通的音频任务点没有 <video>，以前整节都认不出来。
  // 但不能见 <audio> 就当任务：knowledge/cards 页里挂着一个隐藏的提示音，
  // 之前把它报成"本节视频"，驱动会对着一个 0 秒的隐藏音频空转。
  function isTaskFrame(){
    try {
      var fe = window.frameElement;
      var d = fe ? (fe.getAttribute('data') || '') : '';
      if (d && /"(_?jobid|objectid|workid)"/.test(d)) return true;
    } catch (e) {}
    return /ananas\/modules\/(video|media|audio)|\/video\/|\/audio\//i.test(location.href || '');
  }
  var v = document.querySelector('#video_html5_api') || document.querySelector('video.vjs-tech');
  if (!v) {
    var _vs = document.querySelectorAll('video');
    for (var _i = 0; _i < _vs.length; _i++) {
      var _vv = _vs[_i];
      if (isTaskFrame() || _vv.offsetParent !== null) { v = _vv; break; }
    }
  }
  if (!v) {
    var _as = document.querySelectorAll('audio');
    for (var _j = 0; _j < _as.length; _j++) {
      var _aa = _as[_j];
      if (isTaskFrame() || (_aa.offsetParent !== null && (_aa.duration || 0) > 0)) { v = _aa; break; }
    }
  }
  if (!v) return null;
  var d = Math.round(v.duration || 0), t = Math.round(v.currentTime || 0);
  // 给这个媒体元素发一个一次性身份证（写在 DOM 属性上，不是 JS 变量）。
  // 学习通播放器嵌在多层同源 iframe 里，不同执行环境看到的是同一个 DOM 节点；
  // 但 JS expando（v.__cx_uid）在隔离世界里各存一份，跨世界对不上号。
  // 属性挂在 DOM 上才是全局同一份，多视频去重、按住/放开都靠它。
  var uid = '';
  try {
    uid = v.getAttribute('data-cx-vid') || '';
    if (!uid) {
      uid = 'v' + Math.random().toString(36).slice(2, 8);
      v.setAttribute('data-cx-vid', uid);
    }
  } catch (e) {}
  var sig = '';
  try {
    var u = (window.top && window.top.location) ? window.top.location.href : location.href;
    var m = u.match(/courseId=(\d+)/i) || u.match(/courseid=(\d+)/i);
    if (m) sig = m[1];
  } catch (e) {}
  // 任务点身份/完成状态：从包住这个播放器的 .ans-attach-ct 上读。
  // 同一个视频被挂成多个任务点时，jobid 不同（要逐个看）；
  // 同一个任务点渲染出多份 DOM 时，jobid 相同（只能算一个）。
  var jobid = '', att = '', aname = '', done = null, vis = null;
  try {
    var r = v.getBoundingClientRect();
    vis = !!(v.offsetParent !== null && r.width > 0);
  } catch (e) {}
  try {
    var fe = window.frameElement;
    if (fe) {
      var data = fe.getAttribute('data');
      if (data) {
        var j = JSON.parse(data) || {};
        jobid = String(j._jobid || j.jobid || '');
        att = String(j.objectid || '');
        aname = String(j.name || '');
      }
      var card = fe.closest ? fe.closest('.ans-attach-ct') : null;
      if (card) {
        var icon = card.querySelector('.ans-job-icon');
        var aria = icon ? String(icon.getAttribute('aria-label') || '') : '';
        if (/已完成/.test(aria)) done = true;
        else if (/未完成/.test(aria)) done = false;
        else done = /ans-job-finished/.test(String(card.className || ''));
      }
    }
  } catch (e) {}
  if (!jobid) { try { jobid = String(window.videoJobId || window.jobid || window._jobid || ''); } catch (e) {} }
  // 当前小节编号：播放器所在父页（knowledge/cards）的 knowledgeid 最准，
  // 它不会跟着顶层的 AJAX 换节马上变；换节瞬间旧视频帧还能被认出来并丢掉。
  var chapter = '';
  try {
    var pu = '';
    try { pu = window.parent.location.href; } catch (e) { pu = (window.top.location.href || ''); }
    var cm = pu.match(/knowledgeid=(\d+)/i) || pu.match(/chapterId=(\d+)/i);
    if (cm) chapter = cm[1];
  } catch (e) {}
  return {
    paused: !!v.paused,
    ended: !!v.ended || (d > 0 && t >= d - 1),
    t: t, d: d,
    rate: v.playbackRate || 1,
    muted: !!v.muted,
    // vid 是 DOM 上的稳定身份证（同元素同号、不同元素不同号），driver 靠它去重/按住。
    vid: uid,
    kind: (v.tagName || '').toLowerCase() === 'audio' ? 'audio' : 'video',
    // 任务点信息：job/att/name/done；vis 表示当前这份 DOM 是不是显示着的。
    jobid: jobid,
    att: att,
    name: aname.slice(0, 80),
    done: done,
    vis: vis,
    hold: v.getAttribute('data-cx-hold') === '1',
    chapter: chapter,
    src: (v.currentSrc || v.src || '').slice(-70),
    sig: sig,
    hash: location.hash || '',
    href: location.href.slice(-40)
  };
})()
"""

# 视频模块自己报的加载/转码错误（不是"还没加载好"）。
# 2026-10-26 16.4.1「呼吸链的概念」现场：iframe 里没有 <video>，
# 可见的 #note1-wrap 写着「视频加载失败，请稍后再试【9004】」，
# 驱动只看"有没有 video"会把它当成阅读/无视频，白等十几分钟。
VIDEO_ERROR_JS = r"""
(function(){
  function vis(e){
    try { return !!(e && e.offsetParent !== null && e.getBoundingClientRect().width > 0); }
    catch (x) { return false; }
  }
  var sels = ['#note1-wrap', '#note', '.vjs-error-display', '.ans-video-error', '.video-error'];
  for (var i = 0; i < sels.length; i++) {
    var e = document.querySelector(sels[i]);
    if (!e || !vis(e)) continue;
    var t = String(e.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t) continue;
    if (!/9004|9005|视频加载失败|视频转码失败/.test(t)) continue;
    var m = t.match(/【(\d{4})】/) || t.match(/(9004|9005)/);
    return {code: m ? m[1] : '', text: t.slice(0, 160)};
  }
  return null;
})()
"""

# 视频模块报 9004 时重载一次 iframe（同源，隔离世界里也能操作）。
VIDEO_RELOAD_JS = r"""
(function(){
  var f = document.querySelector('.ans-attach-ct iframe.ans-insertvideo-online,'
        + ' .ans-attach-ct iframe[src*="ananas/modules/video"]');
  if (!f) return '';
  try { f.contentWindow.location.reload(); return 'reload'; } catch (e) {}
  try { var s = f.src; f.src = s; return 'src'; } catch (e) {}
  return '';
})()
"""

# 问平台"这个视频还在不在"。返回 [{id, st}]，st 是 HTTP 状态码。
# 9004 的真因就在这里：播放器要播视频，先向平台要地址
# （/ananas/status/<objectId>），视频被删/转码失败/源文件丢了，这一步直接 404，
# 播放器只能显示「视频加载失败，请稍后再试【9004】」。
# 2026-10-29 实测（基础生物化学）：16.4.1 呼吸链的概念、22.11.1 模板链、
# 22.11.2 编码链 三个 objectId 全部 404；同课程正常节（3 密码子的基本性质、
# 蛋白质的翻译后加工）全部 200 带 duration。所以这种节 reload 和换线路都没用。
# objectId 挂在 cards 页视频 iframe 的 objectid 属性上（跨层的，得逐 frame 收）。
VIDEO_STATUS_JS = r"""
(async function(){
  var ids = [];
  function collect(doc){
    try {
      var els = doc.querySelectorAll('[objectid],[data-objectid]');
      for (var i = 0; i < els.length; i++) {
        var v = els[i].getAttribute('objectid') || els[i].getAttribute('data-objectid');
        if (v && /^[0-9a-f]{16,}$/i.test(v) && ids.indexOf(v) < 0) ids.push(v);
      }
    } catch (e) {}
  }
  collect(document);
  if (!ids.length) return null;
  var out = [];
  for (var i = 0; i < ids.length; i++) {
    try {
      var r = await fetch('/ananas/status/' + ids[i] + '?_dc=' + Date.now(),
                          {credentials: 'include'});
      out.push({id: ids[i], st: r.status});
    } catch (e) { out.push({id: ids[i], st: -1}); }
  }
  return out;
})()
"""

QUIZ_STATUS_JS = r"""
(function(){
  function vis(e){ return e && e.offsetParent !== null && e.getBoundingClientRect().width > 0; }
  var box = document.querySelector('.ans-videoquiz');
  if (box && vis(box)) {
    var t = box.textContent || '';
    return {active: true, kind: /正确答案|回答正确|回答错误|答对|答错/.test(t) ? 'answer' : 'question'};
  }
  return {active: false, kind: null};
})()
"""

LOGIN_JS = r"""
(function(){
  var u = location.href || '';
  if (/passport|login|sso/i.test(u) && !/mycourse|studentstudy|knowledge|mooc-ans|mooc2-ans/i.test(u)) return true;
  var b = (document.body && document.body.innerText) || '';
  // 「用户未登录」是学习通最常用的一句：地址栏还是 studentstudy（所以上面的 URL 规则
  // 认不出来），页面上只有一张写着「温馨提示 / 用户未登录」的空壳。缺 clazzid、enc 过期、
  // 会话被踢都会落到这个页面（2026-10-25 实测三种都能复现）。以前漏了这一句，
  // 驱动就以为页面正常，在空壳上一直点、一直等，表现是「登录不上、也不开刷」。
  if (/用户未登录|请先登录|手机号登录|账号登录|扫码登录|用户名登录/.test(b)) return true;
  return !!(document.querySelector('#loginBox, .login-box, #phone'));
})()
"""

# 风控拦截探测。超星的反爬页地址是固定的 /antispiderShowVerify.ac，
# 命中任何请求都会被 302 到那里，页面写「【9010】操作异常，请输入图片中的验证码」。
# 认 URL 比认文字可靠得多；文字只作兜底，且只用「操作异常」这种登录页不会出现的词，
# 避免把登录页的图形验证码误判成风控。
ALERT_JS = r"""
(function(){
  try {
    var u = location.href || '';
    if (/antispiderShowVerify|processVerify/i.test(u)) {
      return {kind:'verify', code:'9010', text:'操作异常，需要输入图片验证码', url:u.slice(0,140)};
    }
    var b = '';
    // textContent 不触发样式/布局计算（innerText 会把整页排版算完再拼字符串），
    // 风控关键词匹配结果完全一致（2026-12-13 效率审查 P1-5）。
    try { b = ((document.body && document.body.textContent) || '').slice(0, 3000); } catch(e) {}
    if (/操作异常|操作过于频繁|访问过于频繁/.test(b) && /验证码/.test(b)) {
      return {kind:'verify', code:'9010', text:'操作异常，需要输入图片验证码', url:u.slice(0,140)};
    }
    if (/学习状态异常|学习时长异常|检测到异常行为/.test(b)) {
      return {kind:'state', code:'', text:'平台提示学习状态异常', url:u.slice(0,140)};
    }
    return null;
  } catch(e) { return null; }
})()
"""

# 目录解析：同时支持 studentstudy（.posCatalog_select）和 mooc2-ans 课程页（.chapter_item）
CATALOG_HELPER = r"""
  function cNodes(){
    var out = [], seen = {};
    var list = [].slice.call(document.querySelectorAll('.posCatalog_select'));
    if (!list.length) list = [].slice.call(document.querySelectorAll('.chapter_item[id^="cur"]'));
    // 新版课程首页（mooc-ans）：.timeline > .units > .leveltwo > h3.clearfix > a[href*=studentstudy]。
    // 每个 h3 就是一节，a 上带完整参数（含有效 enc），点它等于手动点目录。
    // 不加这段的话，从课程首页恢复过来的会话"点不动任何节"，只能空转
    // （2026-10-25 实测：414 个 h3，旧选择器一个都匹配不到）。
    if (!list.length) list = [].slice.call(document.querySelectorAll('.timeline h3.clearfix'));
    // 新版学生页（2026-10 起 A/B 上线）：目录节点是 h4/h5[id="cur<chapterId>"]，
    // 里面是 a[href*=getTeacherAjax]；老选择器一个都匹配不到，表现成"找不到当前节/翻不动页"。
    if (!list.length) list = [].slice.call(document.querySelectorAll('h4[id^="cur"], h5[id^="cur"]'));
    list.forEach(function(e){
      var nm = e.querySelector('.posCatalog_name, .catalog_name, .articlename');
      var bar = e.querySelector('.posCatalog_sbar, .catalog_sbar, .chapterNumber');
      var a0 = e.querySelector('a[aria-label]');
      var t = ((nm ? nm.textContent : (a0 ? a0.getAttribute('aria-label') : e.textContent)) || '')
                .replace(/\s+/g, ' ').trim();
      if (!t || t.length < 2) return;
      // 章标题：class 带 firstLayer，且名字用 .posCatalog_title（不是 .posCatalog_name）
      if (/firstlayer/i.test(e.className || '')) return;
      var isNewNode = /^H[45]$/.test(e.tagName) && /^cur/.test(e.id || '');
      if (!isNewNode && !e.querySelector('.posCatalog_name, .catalog_name, .articlename, a[aria-label]')) return;
      var k = (bar ? bar.textContent.trim() : '') + '|' + t.slice(0, 16);
      if (seen[k]) return;
      seen[k] = 1;
      out.push(e);
    });
    return out;
  }
  function cDone(e){
    if (/complete|finish|done/i.test(e.className || '')) return true;
    // 新版目录里 noJob 表示这一节没有任务点（不是没刷完）
    if (e.querySelector('.roundpointStudent.noJob')) return true;
    // 新版（mooc-ans）：span.icon 里的 em 就是完成状态 —— orange 是"还剩几个任务点"，
    // blank 才是真的刷完；input.knowledgeJobCount 是同一个数字的隐藏字段。
    // openlock（未开放）按"没刷完"算：点进去看到底有没有内容，比在外面猜准。
    var em = e.querySelector('span.icon em');
    if (em) {
      var ec = em.className || '';
      if (/blank|complete|finish|done/i.test(ec)) return true;
      if (/orange|red/i.test(ec)) return false;
    }
    var k = e.querySelector('input.knowledgeJobCount');
    if (k) {
      var kv = parseInt(k.value || '0', 10);
      if (!isNaN(kv)) return kv === 0;
    }
    var h = e.querySelector('.jobUnfinishCount');
    if (h) {
      var v = parseInt(h.value || '0', 10);
      if (!isNaN(v)) return v === 0;
    }
    if (e.querySelector('.orangeNew, .catalog_points_yi')) return false;
    return true;
  }
  function cName(e){
    // 新版目录：名字在 a[href*=getTeacherAjax] 里；h4 的 textContent 会混进任务点数字
    var ajaxA = e.querySelector('a[href*="getTeacherAjax"]');
    if (ajaxA){
      var at = ((ajaxA.innerText || ajaxA.textContent || '') || '').replace(/\s+/g, ' ').trim();
      if (at) return at.slice(0, 26);
    }
    var nm = e.querySelector('.posCatalog_name, .catalog_name, .articlename');
    if (nm) return ((nm.textContent || '') || '').replace(/\s+/g, ' ').trim().slice(0, 26);
    var a0 = e.querySelector('a[aria-label]');
    if (a0) return ((a0.getAttribute('aria-label') || '') || '').replace(/\s+/g, ' ').trim().slice(0, 26);
    return ((e.textContent || '') || '').replace(/\s+/g, ' ').trim().slice(0, 26);
  }
  function cActive(e){
    return /active|current/i.test(e.className || '');
  }
"""

PROGRESS_JS = r"""
(function(){
__HELPER__
  var nodes = cNodes();
  var done = nodes.filter(cDone).length;
  var sumDone = null, sumTotal = null;
  var head = (document.querySelector('.chapter_head .xs_head_name') || {}).textContent || '';
  var mm = head.replace(/\s+/g, ' ').match(/已完成任务点\s*:?\s*(\d+)\s*\/\s*(\d+)/);
  if (mm) { sumDone = parseInt(mm[1], 10); sumTotal = parseInt(mm[2], 10); }

  var levels = document.querySelectorAll('.posCatalog_select.firstLayer').length;
  if (!levels) levels = document.querySelectorAll('.posCatalog_level, .chapter_unit').length;
  var cur = '', curCh = 0;
  for (var i = 0; i < nodes.length; i++) {
    if (!cActive(nodes[i])) continue;
    cur = cName(nodes[i]);
    var m2 = cur.match(/^\s*(\d+)/);
    curCh = m2 ? parseInt(m2[1], 10) : 0;
    break;
  }
  var pct = (sumTotal ? Math.round(sumDone / sumTotal * 100)
                      : (nodes.length ? Math.round(done / nodes.length * 100) : 0));
  return JSON.stringify({
    chapters_total: levels,
    current_chapter: curCh,
    current_chapter_title: '',
    chapters_left: Math.max(0, levels - curCh),
    sections_total: sumTotal || nodes.length,
    sections_done: (sumDone != null ? sumDone : done),
    current_section: cur,
    overall_pct: Math.min(100, pct)
  });
})()
""".replace("__HELPER__", CATALOG_HELPER)

MEMORY_JS = r"""
(function(){
__HELPER__
  var nodes = cNodes(), secs = [], cur = '', curDone = false;
  // 当前节优先用节点 id 定位：学习通目录节点 id 就是 "cur" + URL 里的 chapterId。
  // active class 在换节瞬间常常还是空的（目录没重渲染完），current 读空会让
  // 「完成后翻页」的判定失灵，表现成卡住不动或乱跳；再用 active 兜底。
  var _hm = (location.href || '').match(/chapterId=(\d+)/i);
  var _cid = _hm ? _hm[1] : '', _idx = -1;
  if (_cid) for (var q = 0; q < nodes.length; q++) { if ((nodes[q].id || '') === 'cur' + _cid) { _idx = q; break; } }
  if (_idx < 0) for (var q2 = 0; q2 < nodes.length; q2++) { if (cActive(nodes[q2])) { _idx = q2; break; } }
  for (var i = 0; i < nodes.length; i++) {
    var nm = cName(nodes[i]), dn = cDone(nodes[i]);
    secs.push({n: nm, done: dn});
    if (i === _idx) { cur = nm; curDone = dn; }
  }
  if (!cur) { var a = document.querySelector('.posCatalog_active .posCatalog_name'); if (a) cur = (a.textContent || '').trim(); }
  return JSON.stringify({current: cur, current_done: curDone, sections: secs, ts: Date.now()});
})()
""".replace("__HELPER__", CATALOG_HELPER)

NEXT_JS = r"""
(function(){
__HELPER__
  function c(e){
    // 学习通的“下一节”在页面底部，且可能被放进滚动容器里，普通 scrollIntoView 不生效
    try { if (e.scrollIntoViewIfNeeded) e.scrollIntoViewIfNeeded(true); else e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight || 0;
    if (r.top < 0 || r.top + r.height > vh) {
      try { window.scrollBy(0, r.top - vh / 2); } catch (x) {}
      r = e.getBoundingClientRect();
    }
    // 目录树挂在自己的 overflow 容器里，window.scrollBy 推不动它 —— 实测点 15.2.7 时
    // 返回 y=1010 而视口只有 997，鼠标事件直接落到窗口外，等于没点（2026-10-25 22:57）。
    // 所以越界就往上找可滚动祖先，手动改它的 scrollTop。
    if (r.top < 0 || r.top + r.height > vh) {
      var p = e.parentElement;
      while (p && p !== document.documentElement) {
        if (p.scrollHeight > p.clientHeight + 4) {
          try { p.scrollTop = p.scrollTop + (r.top - vh / 2); } catch (x) {}
          r = e.getBoundingClientRect();
          if (r.top >= 0 && r.top + r.height <= vh) break;
        }
        p = p.parentElement;
      }
    }
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  // 1) 目录里下一个未完成任务点（GitHub 上的成熟脚本都是点这个，底部按钮只在跳测验时用）
  // 认"测验/作业"用模块顶部 QUIZ_RE_PATTERN 单一来源（避免和 driver 侧的 Quiz 判定两套标准跑偏）
  //
  // 当前节点怎么定位：先认节点 id —— 学习通目录节点的 id 就是 "cur" + URL 里的 chapterId
  // （实测 id="cur1212250751" ↔ studentstudy?chapterId=1212250751 一一对应），再用 active class 兜底。
  // 以前只认 active，而换节瞬间目录还没重渲染、active 往往是空的；idx=-1 就从目录**第一个**
  // 未完成节点开始找，于是往回跳到最前面漏刷的小节，表现为"两个视频之间来回跳"
  // （2026-10-25 现场复现：12.5 未完成，来回跳 12.5 ↔ 14.x）。
  var nodes = cNodes(), idx = -1;
  var _hm = (location.href || '').match(/chapterId=(\d+)/i);
  var _cid = _hm ? _hm[1] : '';
  if (_cid) {
    for (var q = 0; q < nodes.length; q++) {
      if ((nodes[q].id || '') === 'cur' + _cid) { idx = q; break; }
    }
  }
  if (idx < 0) for (var j = 0; j < nodes.length; j++) { if (cActive(nodes[j])) { idx = j; break; } }
  var QUIZ = new RegExp(__SKIP_WORDS__);
  var SKIP = (typeof window !== 'undefined' && Array.isArray(window.__cxSkipNames)) ? window.__cxSkipNames : [];
  // 起点：正常是当前节点之后。定位不到当前节点时**绝不从目录头往后找**——
  // 只有真在课程首页（URL 里没有 chapterId）才允许从头开始；
  // 在 studentstudy 页却对不上节点，说明目录状态异常，直接落到官方按钮兜底。
  var _start = idx >= 0 ? idx + 1 : (_cid ? -1 : 0);
  for (var k = _start; k >= 0 && k < nodes.length; k++) {
    if (cDone(nodes[k])) continue;
    var _knm = cName(nodes[k]);
    if (SKIP.indexOf(_knm) >= 0) continue;         // 本轮已确认无法完成/已跳过的小节，绝不再跳进去
    if (QUIZ.test(_knm)) continue;                 // 测验/作业不自动进，交给按钮跳过
    var tgt = nodes[k].querySelector('.posCatalog_name, .catalog_name')
              || nodes[k].querySelector('a[href*="getTeacherAjax"]') || nodes[k];
    var p0 = c(tgt); p0.info = 'next-node:' + _knm;
    // sel 是给 driver 的兜底：坐标万一还落在视口外，直接按 id 在页内 .click()
    p0.sel = nodes[k].id ? '#' + nodes[k].id : '';
    return p0;
  }
  // 2) 官方“下一节”按钮（兜底）
  var btn = document.querySelector('#prevNextFocusNext');
  if (btn && btn.offsetParent !== null && btn.getBoundingClientRect().width > 0) {
    var p = c(btn); p.info = 'next-button'; return p;
  }
  // 2) 文字兜底
  var cands = [].slice.call(document.querySelectorAll('a, div, span')).filter(function(e){
    return e.offsetParent !== null && !e.querySelector('a,button');
  });
  for (var i = 0; i < cands.length; i++) {
    var t = (cands[i].innerText || '').trim();
    if (t === '下一节' || t === '下一章' || t === '下一个任务点') {
      var q = c(cands[i]); q.info = 'next-text'; return q;
    }
  }
  return null;
})()
""".replace("__HELPER__", CATALOG_HELPER).replace("__SKIP_WORDS__", json.dumps(NEXT_SKIP_PATTERN, ensure_ascii=False))

# 顺序刷到没有"下一节"之后，回头找**最早**一个还没完成的小节。
# 为什么需要：一个知识点挂两个视频任务点（8.1 / 12.5 这种）、中途登录掉线、
# 平台没回写完成标记，都会在身后留下 done=False 的节；只往后翻永远补不到。
# __SKIP_NAMES__ 是本轮已经补过的小节名，避免在同一个坏节上来回点。
BACKFILL_JS = r"""
(function(){
__HELPER__
  var SKIP = __SKIP_NAMES__;
  function c(e){
    try { if (e.scrollIntoViewIfNeeded) e.scrollIntoViewIfNeeded(true); else e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight || 0;
    if (r.top < 0 || r.top + r.height > vh) {
      try { window.scrollBy(0, r.top - vh / 2); } catch (x) {}
      r = e.getBoundingClientRect();
    }
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var nodes = cNodes();
  var QUIZ = new RegExp(__SKIP_WORDS__);
  for (var i = 0; i < nodes.length; i++) {
    if (cDone(nodes[i])) continue;
    var nm = cName(nodes[i]);
    if (SKIP.indexOf(nm) >= 0) continue;      // 本轮已经补过，别再点
    if (!nm || QUIZ.test(nm)) continue;       // 测验/作业不自动进
    var tgt = nodes[i].querySelector('.posCatalog_name, .catalog_name')
              || nodes[i].querySelector('a[href*="getTeacherAjax"]') || nodes[i];
    var p = c(tgt); p.info = 'backfill:' + nm; return p;
  }
  return null;
})()
""".replace("__HELPER__", CATALOG_HELPER) \
   .replace("__SKIP_WORDS__", json.dumps(NEXT_SKIP_PATTERN, ensure_ascii=False))

# 任务点页面顶部有“视频/文档/章节测验”标签，没有视频时先点“视频”
CLICK_VIDEO_JS = r"""
(function(){
  function c(e){
    try { e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var tabs = [].slice.call(document.querySelectorAll('.prev_ul li, .switch_absolute li, .tab_li, .chapter_tab li, #prevNextFocus a'))
             .filter(function(e){ return e.offsetParent !== null && e.getBoundingClientRect().width > 0; });
  for (var i = 0; i < tabs.length; i++) {
    var t = (tabs[i].innerText || '').replace(/[\s\d.\u00b7]/g, '');
    if ((t.indexOf('视频') >= 0 || t.indexOf('音频') >= 0) && t.length <= 8) {
      var p = c(tabs[i]); p.info = t.indexOf('音频') >= 0 ? 'tab-audio' : 'tab-video'; return p;
    }
  }
  return null;
})()
"""

# 本节顶部把多个任务点做成「1 / 2 / 3」切换标签的，点下一个还没完成的那一个。
# 有的节任务点不是一次全挂出来，点了标签才加载视频 —— 那种节光等视频播完永远刷不满。
# 只在「视频都播完了、平台还不认这节完成」时才调，找不到就返回 null，不影响正常翻页。
NEXT_TASK_JS = r"""
(function(){
  function c(e){
    try { e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var tabs = [].slice.call(document.querySelectorAll(
    '.prev_ul li, .switch_absolute li, .tab_li, .chapter_tab li, .prev_next li, .task_point li, .ans-attach-ct .tab'));
  for (var i = 0; i < tabs.length; i++) {
    var e = tabs[i];
    if (!e.offsetParent) continue;
    if (e.getBoundingClientRect().width <= 0) continue;
    var cls = e.className || '';
    if (/active|current/i.test(cls)) continue;                 // 已经是当前任务点
    if (/complete|finish|done/i.test(cls)) continue;           // 已完成
    var em = e.querySelector('span.icon em');
    if (em && /blank|complete|finish|done/i.test(em.className || '')) continue;
    var k = e.querySelector('input.knowledgeJobCount, input.jobUnfinishCount');
    if (k) {
      var kv = parseInt(k.value || '0', 10);
      if (!isNaN(kv) && kv === 0) continue;                    // 这处没有未完成任务
    }
    var txt = (e.innerText || '').replace(/\s+/g, '');
    if (!txt || txt.length > 10) continue;                     // 太长的不像任务点标签
    if (/测验|作业|考试|测试|问卷|调查/.test(txt)) continue;      // 测验作业不自动点
    var p = c(e); p.info = 'task-tab:' + txt; return p;
  }
  return null;
})()
"""

# 阅读类任务（拓展阅读/文档）：不需要翻页——阅读容器整体是一个超长滚动文档。
# 任务点的授予条件：滚到过底部 + 累计阅读时长。滚到底用直接 scrollTop 赋值（smooth 不生效）。
SCROLL_PDF_JS = r"""
(function(){
  var f = document.getElementById('panView');
  if (!f) {
    var ifs = [].slice.call(document.querySelectorAll('iframe'));
    for (var i = 0; i < ifs.length; i++) {
      var id = String(ifs[i].id || '').toLowerCase();
      if (id.indexOf('pan') >= 0) { f = ifs[i]; break; }
    }
  }
  if (!f) return '{act:"no-iframes"}';
  var d; try { d = f.contentDocument; } catch (e) { return '{act:"blocked"}'; }
  if (!d || !d.documentElement) return '{act:"no-doc"}';
  var de = d.documentElement;
  var before = Math.round(de.scrollTop);
  de.scrollTop = de.scrollHeight;
  var after = Math.round(de.scrollTop), total = Math.round(de.scrollHeight);
  var once = (before < after);
  de.scrollTop = de.scrollHeight;
  return '{act:"scrolled",from:' + before + ',to:' + after + ',total:' + total + '}';
})()
"""

CLICK_FIRST_SECTION_JS = r"""
(function(){
__HELPER__
  function c(e){
    try { e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var nodes = cNodes();
  if (!nodes.length) return null;
  // 当前节已经在页面里时，绝不往回跳到前面章节未完成的坏节（如第 4 章某任务点刷不了时，
  // 第 5 章加载慢过 5 秒，以前从 i=0 扫会直接把页面拉回第 4 章，表现成“一直往回跳”）。
  // 规则与 NEXT_JS 一致：URL 带 chapterId 时只允许从当前节点之后往后找；对不上节点就返回 null。
  // 只有真在课程目录首页（无 chapterId）才从头找第一个未完成且非测验的小节。
  var _hm = (location.href || '').match(/chapterId=(\d+)/i);
  var _cur = _hm ? 'cur' + _hm[1] : '';
  var _curIdx = -1;
  if (_cur) {
    for (var q = 0; q < nodes.length; q++) {
      if ((nodes[q].id || '') === _cur) { _curIdx = q; break; }
    }
  }
  if (_curIdx < 0) {
    for (var q2 = 0; q2 < nodes.length; q2++) {
      if (cActive(nodes[q2])) { _curIdx = q2; break; }
    }
  }
  var _start = _curIdx >= 0 ? _curIdx + 1 : (_cur ? -1 : 0);
  if (_start < 0) return null;
  var QUIZ = new RegExp(__SKIP_WORDS__);
  // 本轮已经确认刷不了的节（视频 404、任务点未确认、要人工的测验等）别再点进去。
  var SKIP = (typeof window !== 'undefined' && Array.isArray(window.__cxSkipNames)) ? window.__cxSkipNames : [];
  for (var i = _start; i < nodes.length; i++) {
    if (_cur && (nodes[i].id || '') === _cur) continue;
    if (!cDone(nodes[i])) {
      var _nm = cName(nodes[i]);
      if (SKIP.indexOf(_nm) >= 0) continue;
      if (QUIZ.test(_nm)) continue;
      var _t = nodes[i].querySelector('a[href*="getTeacherAjax"]') || nodes[i];
      var p = c(_t); p.info = _nm; return p;
    }
  }
  return null;
})()
""".replace("__HELPER__", CATALOG_HELPER) \
   .replace("__SKIP_WORDS__", json.dumps(NEXT_SKIP_PATTERN, ensure_ascii=False))

PROMPT_JS = r"""
(function(){
  function vis(e){ return e && e.offsetParent !== null && e.getBoundingClientRect().width > 0; }
  function c(e){
    try { e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var keys = ['继续学习', '继续观看', '继续播放', '继续', '知道了', '确定', '我知道了', '关闭'];
  var els = [].slice.call(document.querySelectorAll('a, button, div, span, input[type=button]')).filter(vis);
  for (var i = 0; i < els.length; i++) {
    if (els[i].querySelector('a,button')) continue;
    var t = (els[i].innerText || els[i].value || '').trim();
    if (!t || t.length > 8) continue;
    for (var k = 0; k < keys.length; k++) {
      if (t === keys[k]) { var p = c(els[i]); p.info = 'prompt:' + t; return p; }
    }
  }
  return null;
})()
"""

RESUME_JS = r"""
(function(){
  function vis(e){ return e && e.offsetParent !== null && e.getBoundingClientRect().width > 0; }
  var b = document.querySelector('.vjs-big-play-button, .vjs-play-control');
  if (vis(b)) {
    var r = b.getBoundingClientRect();
    if (r.width > 0) return {x: r.left + r.width / 2, y: r.top + r.height / 2, info: 'bigplay'};
  }
  var v = document.querySelector('#video_html5_api') || document.querySelector('video') || document.querySelector('audio');
  if (vis(v)) {
    var r2 = v.getBoundingClientRect();
    if (r2.width > 0) return {x: r2.left + r2.width / 2, y: r2.top + r2.height / 2, info: 'video-center'};
  }
  return null;
})()
"""

# 学习通不弹倍速菜单，直接改 playbackRate 最稳（走 iframe 内的 context）
SPEED_JS = "null"

QUIZ_JS = r"""
(function(){
  function vis(e){ return e && e.offsetParent !== null && e.getBoundingClientRect().width > 0; }
  function c(e){
    try { e.scrollIntoView({block: 'center'}); } catch (x) {}
    var r = e.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  var st = window.__CXQ || (window.__CXQ = {picked: false});
  var box = document.querySelector('.ans-videoquiz');
  if (box && vis(box)) {
    var txt = box.textContent || '';
    var sub = document.querySelector('.ans-videoquiz-submit');
    if (/正确答案|回答正确|回答错误|答对|答错/.test(txt)) {
      var close = document.querySelector('.ans-videoquiz-close, .ans-job-close, .popup_close');
      st.picked = false;
      if (vis(close)) return c(close);
      if (vis(sub)) return c(sub);
      return null;
    }
    var opts = [].slice.call(document.querySelectorAll('.ans-videoquiz-opt')).filter(vis);
    if (opts.length && !st.picked) {
      var o = opts[Math.floor(Math.random() * opts.length)];
      st.picked = true;
      return c(o);
    }
    if (vis(sub)) { st.picked = false; return c(sub); }
    return null;
  }
  var tip = [].slice.call(document.querySelectorAll('.layui-layer, .popup, .maskDiv, .popWrap')).filter(vis);
  for (var i = 0; i < tip.length; i++) {
    var t2 = tip[i].textContent || '';
    if (/未完成|请先完成|继续学习|已学完|阅读时长/.test(t2)) {
      var ok = [].slice.call(tip[i].querySelectorAll('a,button,span,div')).filter(vis).filter(function(e){
        var s = (e.innerText || '').trim();
        return s && s.length <= 6 && /确定|继续|知道了|关闭/.test(s);
      })[0];
      if (ok) return c(ok);
    }
  }
  return null;
})()
"""


class ChaoxingAdapter(Adapter):
    name = NAME
    keyword = KEYWORD
    url_hints = URL_HINTS
    prefer_hints = PREFER_HINTS
    brush_re = BRUSH_RE
    guard = GUARD
    rate = RATE
    needs_iframe = NEEDS_IFRAME
    inject_file = INJECT_FILE
    quiz_re = QUIZ_RE_PATTERN
    reading_re = READING_RE_PATTERN

    @classmethod
    def tab_sig(cls, url):
        u = str(url or "")
        m = re.search(r"courseId=(\d+)", u, re.I)
        return m.group(1) if m else ""

    SCROLL_PDF_JS = SCROLL_PDF_JS
    STATUS_JS = STATUS_JS
    QUIZ_STATUS_JS = QUIZ_STATUS_JS
    LOGIN_JS = LOGIN_JS
    PROGRESS_JS = PROGRESS_JS
    MEMORY_JS = MEMORY_JS
    NEXT_JS = NEXT_JS
    BACKFILL_JS = BACKFILL_JS
    NEXT_TASK_JS = NEXT_TASK_JS
    CLICK_VIDEO_JS = CLICK_VIDEO_JS
    CLICK_FIRST_SECTION_JS = CLICK_FIRST_SECTION_JS
    PROMPT_JS = PROMPT_JS
    RESUME_JS = RESUME_JS
    SPEED_JS = SPEED_JS
    QUIZ_JS = QUIZ_JS
    TASK_KIND_JS = TASK_KIND_JS
    TASK_POINTS_JS = TASK_POINTS_JS
    VIDEO_ERROR_JS = VIDEO_ERROR_JS
    VIDEO_RELOAD_JS = VIDEO_RELOAD_JS
    VIDEO_STATUS_JS = VIDEO_STATUS_JS
    ALERT_JS = ALERT_JS
    # 学习通同一个知识点可能挂多个视频任务点，需要按视频元素逐个按住/放开
    MULTI_MEDIA_HOLD = True

    # 媒体元素统一带上 audio：音频任务点没有 <video>，只认 video 会整节空转。
    _MEDIA = ("document.querySelector('#video_html5_api')||document.querySelector('video.vjs-tech')"
              "||document.querySelector('video')||document.querySelector('audio')")
    MUTE_JS = "var v=%s; if(v){v.muted=true;}" % _MEDIA
    UNMUTE_JS = "var v=%s; if(v){v.muted=false;}" % _MEDIA
    RATE_JS = "var v=%s; if(v){try{v.playbackRate=%%s;}catch(e){}}" % _MEDIA
    # 手动暂停要“双保险”标记：window.__CX_HOLD 只在本 JS 世界可见，
    # data-cx-hold 属性挂在 <video> 的 DOM 上，任何世界的脚本都能读到。
    # （真实事故：调试工具创建的隔离世界收到暂停命令后，主世界的自动续播脚本
    #   看不到 __CX_HOLD，800ms 内就把视频点回去了。）
    PAUSE_JS = ("window.__CX_HOLD=true; var v=%s; "
                "if(v){try{v.setAttribute('data-cx-hold','1'); v.pause();}catch(e){}}" % _MEDIA)
    UNPAUSE_JS = ("window.__CX_HOLD=false; var v=%s; "
                  "if(v){try{v.removeAttribute('data-cx-hold'); v.play();}catch(e){}}" % _MEDIA)
    PLAY_JS = ("(function(){var v=%s; if(!v) return 'novideo';"
               "try{window.__CX_HOLD=false;window.__UOOC_PAUSED=false;}catch(e){}"
               "try{v.removeAttribute('data-cx-hold');}catch(e){}"
               "try{v.muted=true;v.play();}catch(e){return 'err:'+e.message;}"
               "return v.paused?'still-paused':'playing';})()" % _MEDIA)
    CLEAR_OVERLAY_JS = ("try{var b=document.querySelector('.ans-videoquiz'); if(b) b.style.display='none';"
                        "[].slice.call(document.querySelectorAll('.layui-layer-shade,.maskDiv')).forEach(function(s){s.style.display='none';});}"
                        "catch(e){};1")
