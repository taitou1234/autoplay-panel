#!/usr/bin/env python3
"""雨课堂（yuketang.cn / yuketang.com）平台适配器。

基于真实页面实测（2026-12-11）：
1. PPT 课件页 URL 形如 /v2/web/studentCards/{cid}/{cwid}/{actid}/ppt
2. 左侧缩略图列表为 .pptThumbsSwiper .swiper-slide，未读角标为 .flag.noRead，
   已读后变为 .flag（隐藏），点击内部 .thumbImg-container 即可翻页并上报进度。
3. 兼顾视频课件（<video>）与各高校子域（pro/changjiang/www）。
"""
import json
import re

from .base import Adapter


NAME = "雨课堂"
KEYWORD = "yuketang"
URL_HINTS = ("yuketang.cn", "yuketang.com")
PREFER_HINTS = ("studentcards", "courseware", "video-student", "studentlog", "/lms/")
BRUSH_RE = r"(?i)/(?:v2/web/(?:xcloud/video-student|cloud/student|studentCards|studentLog|lms|courseware)|pro/lms|lms/|courseware|cards|slide|leaf)"
GUARD = "__YKT_AP"
RATE = 1.5
NEEDS_IFRAME = False
INJECT_FILE = "inject_ykt.js"
DOC_STEP_SEC = 3.0
READING_RE_PATTERN = r"课件|PPT|幻灯片|图文|文档|讲义|阅读|资料|预习"
QUIZ_RE_PATTERN = r"测验|作业|考试|测试|试卷|习题|问卷|讨论|互评"

LOGIN_JS = r"""(function(){
  // 判据顺序铁律：登录信号优先，业务路径最后兜底。
  // 2026-12-12 现场：会话过期后页面落到 https://www.yuketang.cn/web/?next=/v2/web/studentCards/...
  // 旧逻辑用 location.href 匹配业务路径，正好命中 query 里 next= 嵌的 /v2/web/studentCards，
  // 于是登录页被判成「已登录」(LOGIN_JS=false) → 驱动永不暂停，会一直刷一个存不了量的页面。
  // 所以下面一律用 location.pathname 判业务路径，登录信号放最前面。
  var p = (location.pathname || '').toLowerCase();
  var t = (document.title || '').trim();
  var b = (document.body && document.body.innerText) || '';

  // 1) 硬信号：密码框 / 二维码 / 登录表单容器
  try {
    if (document.querySelector('input[type=password],.login-qrcode,#qrcode,[class*=login-form],[class*=LoginForm],[class*=loginForm],[class*=qrcode],[class*=Qrcode]')) return true;
  } catch (e) {}

  // 2) URL 自身就是登录/认证页
  if (p.indexOf('/login') >= 0 || p.indexOf('passport') >= 0) return true;

  // 3) 短页面 + 登录文案（登录页实测约 200 字；课页/首页普遍上千字，
  //    角落里就算有「手机号登录」入口也不会误伤）
  if (b.length > 0 && b.length < 500
      && /扫码登录|账号登录|微信快捷登录|手机号登录|验证码登录|二维码失效|登录已过期|请重新登录/.test(b)) return true;

  // 4) 标题「以登录结尾」才算登录页（雨课堂实测「雨课堂网页版-登录」）。
  //    不能用「标题含登录」：课程名完全可能是「登录系统设计 - 雨课堂」，
  //    那样整门课都会被判成失效（2026-12-12 fixture 实测复现）。
  if (t.length > 0 && t.length <= 40 && /(?:^|[-|_—\s])登录\s*$/.test(t)) return true;

  // 5) 业务路径 → 已登录。只看 pathname，绝不用 href：query 里的 next= 会骗人。
  if (/(^|\/)v2\/web\/(index|studentlog|studentcards|video-student)/.test(p) || /\/lms\//.test(p)) return false;

  return false;
})()"""

TASK_KIND_JS = r"""(function(){
  try {
    var v = document.querySelector('video');
    if (v && (v.offsetWidth > 0 || v.offsetHeight > 0 || v.readyState > 0)) return 'video';
    var u = (location.href || '').toLowerCase();
    if (document.querySelector('.pptThumbsSwiper,.thumbImg-container,.ppt_item,.slide-item,[class*="thumbImg"],[class*="slide-list"]')
        || /studentcards|courseware|\/ppt\b/.test(u)) {
      return 'doc';
    }
    if (/quiz|homework|exam|exercise/.test(u)) return 'work';
    var txt = ((document.body && document.body.innerText) || '').slice(0, 1200);
    if (/提交作业|交卷|答题卡/.test(txt)) return 'work';
    if (/studentlog|studycontent|\/lms\//.test(u)
        || document.querySelector('.activity__wrap,[class*="study-content"],[class*="log-list"],[class*="chapter-list"],.el-tree')) {
      return 'course';
    }
    return null;
  } catch (e) {
    return null;
  }
})()"""

STATUS_JS = (
    "(function(){"
    "var v=document.querySelector('video');"
    "if(!v) return null;"
    "var m=(location.pathname||'').match(/\\/(?:studentLog|video-student|studentCards|lms\\/[^/]+)\\/(\\d+)/i);"
    "return {paused:v.paused,ended:v.ended,t:Math.round(v.currentTime),"
    "d:Math.round(v.duration||0),rate:v.playbackRate,muted:v.muted,"
    "sig:m?m[1]:'',href:location.href.slice(-40)};"
    "})()"
)

SCROLL_PDF_JS = r"""(function(){
  try {
    var hrefNow = location.href || '';
    // 状态容错：兜底分支可能只建了 __YKT_PPT_STATE 却没建跳过表，之后主分支因为
    // url 相同不再初始化，__YKT_SKIP_PAGES[idx] 直接抛 TypeError → 整个脚本永远返回
    // ppt:err，课件再也不会推进（2026-12-11 现场：199 页只剩 1 页却卡死 20 分钟）。
    if (!window.__YKT_SKIP_PAGES || typeof window.__YKT_SKIP_PAGES !== 'object') {
      window.__YKT_SKIP_PAGES = {};
    }
    function getPptTitle() {
      var sels = ['.layout-header .title', '.ppt_main .title', '.lesson-title',
                  '.content-box .title', '.studentCard .title', 'h1', 'h2'];
      for (var i = 0; i < sels.length; i++) {
        var el = document.querySelector(sels[i]);
        var t = el ? (el.textContent || '').trim().replace(/\s+/g, ' ') : '';
        if (t && t.length >= 2 && t !== '雨课堂') return t.slice(0, 36);
      }
      var m = ((document.body && document.body.innerText) || '').match(/返回\s+([^\n]+?)\s+发布时间/);
      if (m && m[1]) return m[1].trim().slice(0, 36);
      // document.title 在雨课堂永远是「雨课堂」，拿它当节名会让阅读计时、跳过记录
      // 全糊在同一条上（2026-12-11 现场 99 次）。退到 URL 里的课件号，至少能区分。
      var wm = hrefNow.match(/\/studentCards\/\d+\/(\d+)/);
      return (wm ? ('雨课堂课件-' + wm[1]) : '雨课堂课件').slice(0, 36);
    }

    var slides = [].slice.call(document.querySelectorAll('.pptThumbsSwiper .swiper-slide'));
    if (slides.length > 0) {
      // total 为 0 的 state 是兜底分支留下的毒化状态（页面当时还没渲染出缩略图），
      // 缩略图已经回来就必须重建，否则 cur/unread 会一直按 0 算。
      var _prev = window.__YKT_PPT_STATE;
      var _urlChanged = !_prev || _prev.url !== hrefNow;
      if (_urlChanged || !(_prev.total > 0)) {
        window.__YKT_PPT_STATE = { cur: 1, total: slides.length, unread: slides.length, done: false, title: getPptTitle(), url: hrefNow };
        window.__YKT_SKIP_PAGES = {};
        // 换课件必须把「上一份课件的点击记忆」全部清掉：雨课堂是 SPA，点目录切课件
        // 不重建页面，这些变量会跨课件残留。残留后新课件同序号的那一页会被
        // __YKT_LAST_PICK 直接判成「点过没消」丢进跳过表，一轮都没点就标完成
        // （2026-12-11 夹具 S2 复现：课件 B 的第 4 页从未点击，直接 done-with-quiz）。
        // 只在 url 真的变了才清：同一份课件内因 total 毒化重建时若也清，
        // 「点过仍不消」的判定会被重置，同一页会被无限重点。
        if (_urlChanged) {
          window.__YKT_LAST_PICK = -1;
          window.__YKT_LAST_TRY = 0;
          window.__YKT_NO_THUMB_N = 0;
        }
      }
      var total = slides.length;
      var unreadList = [];
      for (var i = 0; i < total; i++) {
        var isUnread = !!slides[i].querySelector('.flag.noRead, .unread, .red-dot');
        if (isUnread) unreadList.push(i);
      }
      // 剔除点击过仍为未读的随堂习题页，避免死卡在题目页
      var candList = unreadList.filter(function(idx){ return !window.__YKT_SKIP_PAGES[idx]; });
      if (candList.length === 0) {
        var allDone = unreadList.length === 0;
        window.__YKT_PPT_STATE = {
          cur: total,
          total: total,
          unread: unreadList.length,
          done: true,
          title: getPptTitle(),
          url: hrefNow
        };
        return allDone ? ('ppt:all-done(' + total + '/' + total + ')') : ('ppt:done-with-quiz(' + (total - unreadList.length) + '/' + total + ')');
      }
      var pick = candList[0];
      // 如果上一轮点的就是 pick，且它依然还是未读（多半是随堂选择题必须作答才消红点），则记入跳过表并转到下一页
      if (window.__YKT_LAST_PICK === pick && (window.__YKT_LAST_TRY || 0) >= 1) {
        window.__YKT_SKIP_PAGES[pick] = true;
        if (candList.length > 1) pick = candList[1];
        else {
          window.__YKT_PPT_STATE = { cur: total, total: total, unread: unreadList.length, done: true, title: getPptTitle(), url: hrefNow };
          return 'ppt:done-with-quiz(' + (total - unreadList.length) + '/' + total + ')';
        }
      }
      window.__YKT_LAST_TRY = (window.__YKT_LAST_PICK === pick) ? ((window.__YKT_LAST_TRY || 0) + 1) : 1;
      window.__YKT_LAST_PICK = pick;

      var sEl = slides[pick];
      var clickEl = sEl.querySelector('.thumbImg-container') || sEl.querySelector('.container') || sEl;
      // 缩略图是纵向 swiper（overflow:hidden + transform 位移），绝不能用 scrollIntoView：
      // 它会把容器的 scrollTop 改掉（实测爬到 7483），而 swiper 自己的 translate 同时在推，
      // 两者叠加把整条列表送到视口上方一万多像素，元素的 getBoundingClientRect().top 变成
      // 负几千 → 驱动按这个坐标点，实际点到的是别的东西（空白或已读页），
      // 表现成「有的页怎么点都不消」：2026-12-11 现场第五节 77 页只认 9 页、第十章 270 页只认 80 页。
      // 正确做法：把容器 scrollTop 归零，只让 swiper 自己定位（实测 reset 后 top 回到容器顶 82px）。
      try {
        var _box = slides[pick] && slides[pick].parentElement && slides[pick].parentElement.parentElement;
        if (_box && typeof _box.scrollTop === 'number' && _box.scrollTop !== 0) _box.scrollTop = 0;
        var _sw = document.querySelector('.pptThumbsSwiper') && document.querySelector('.pptThumbsSwiper').swiper;
        if (_sw && typeof _sw.slideTo === 'function') {
          if (_sw.activeIndex !== pick) _sw.slideTo(pick, 0);
        } else {
          try { clickEl.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch (e) { try { clickEl.scrollIntoView(); } catch (e2) {} }
        }
      } catch (e) {}
      try { clickEl.click(); } catch (e) {}
      var unreadAfter = Math.max(0, unreadList.length - 1);
      window.__YKT_PPT_STATE = {
        cur: pick + 1,
        total: total,
        unread: unreadAfter,
        // 不能凭「刚点过一页」就把 done 置真。点击会被遮挡/懒加载吞掉，未读角标
        // 根本没消，但这里乐观减 1 后 done 直接为 true，而 MEMORY_JS 又让
        // Boolean(st.done) 一票通过 → 平台仍显示 X/Y，驱动却认定这一节刷完了
        // （2026-12-11 夹具 S1：单页课件点击是空操作，仍返回 done=true）。
        // 完成只认 MEMORY_JS 里的真实 DOM（slides.length>0 && unread===0）或页面
        // 自己写的「学习进度：X/Y」；点击无效那种确实点不掉的，由下面跳过表 +
        // done-with-quiz 分支收口。
        done: false,
        title: getPptTitle(),
        url: hrefNow
      };
      return 'ppt:' + (pick + 1) + '/' + total;
    }

    // 兜底：兼容其他版本雨课堂缩略图类名
    var sels = ['.thumbImg-container', '.ppt_item', '.slide-item', '[class*="thumbImg"]', '[class*="slide-item"]'];
    var items = [];
    for (var s = 0; s < sels.length; s++) {
      var list = [].slice.call(document.querySelectorAll(sels[s]));
      if (list.length > 0) { items = list; break; }
    }
    // 兜底分支也要处理「主分支留下的 total>0 毒化态」：若上一轮主分支建过
    // total>0，这一轮缩略图消失（切了课件/页面重渲染），只判 url 相同就不重建，
    // __YKT_PPT_IDX 会接着旧值跑，表现成「从头再点一遍」。条件与主分支对齐。
    // 注意：items 为空时 state.total 必然是 0，下一轮还会走进来重建 —— 这条路径
    // 上绝不能清 __YKT_NO_THUMB_N，否则「连续 3 次才判 no-thumbs」永远数不到 3。
    var _prev2 = window.__YKT_PPT_STATE;
    var _urlChanged2 = !_prev2 || _prev2.url !== hrefNow;
    if (_urlChanged2 || !(_prev2.total > 0)) {
      window.__YKT_PPT_STATE = { cur: 0, total: items.length, unread: items.length, done: false, title: getPptTitle(), url: hrefNow };
      window.__YKT_PPT_IDX = 0;
      if (_urlChanged2) {
        window.__YKT_LAST_PICK = -1;
        window.__YKT_LAST_TRY = 0;
        window.__YKT_NO_THUMB_N = 0;
      }
      if (!window.__YKT_SKIP_PAGES || typeof window.__YKT_SKIP_PAGES !== 'object') {
        window.__YKT_SKIP_PAGES = {};
      }
    }
    if (items.length === 0) {
      // 没有缩略图也没有备用条目：给两轮容错（懒加载/切页抖动），
      // 第三次直接明说 no-thumbs 交给驱动跳过。以前这里每 3 秒空按一次方向键，
      // 一挂就是 12 分钟（2026-12-11 现场累计 261 次）。
      window.__YKT_NO_THUMB_N = (window.__YKT_NO_THUMB_N || 0) + 1;
      if (window.__YKT_NO_THUMB_N < 3) return 'ppt:wait';
      return 'ppt:no-thumbs';
    }
    window.__YKT_NO_THUMB_N = 0;
    var idx = typeof window.__YKT_PPT_IDX === 'number' ? window.__YKT_PPT_IDX : 0;
    if (idx < items.length) {
      var el = items[idx];
      window.__YKT_PPT_IDX = idx + 1;
      try { el.scrollIntoView({ block: 'center' }); } catch (e) {}
      try { el.click(); } catch (e) {}
      window.__YKT_PPT_STATE = { cur: idx + 1, total: items.length, unread: Math.max(0, items.length - idx - 1), done: idx + 1 >= items.length, title: getPptTitle(), url: hrefNow };
      return 'ppt:' + (idx + 1) + '/' + items.length;
    }
    window.__YKT_PPT_STATE = { cur: items.length, total: items.length, unread: 0, done: true, title: getPptTitle(), url: hrefNow };
    return 'ppt:all-done(' + items.length + '/' + items.length + ')';
  } catch (e) {
    return 'ppt:err';
  }
})()"""

PROGRESS_JS = r"""(function(){
  try {
    var u = (location.href || '').toLowerCase();
    if (/studentlog|studycontent/.test(u) && !document.querySelector('.pptThumbsSwiper')) return null;
    var st = window.__YKT_PPT_STATE || {};
    var slides = document.querySelectorAll('.pptThumbsSwiper .swiper-slide');
    var total = slides.length || st.total || 0;
    var unread = slides.length ? document.querySelectorAll('.pptThumbsSwiper .swiper-slide .flag.noRead').length : (st.unread || 0);
    var doneCnt = total > 0 ? Math.max(0, total - unread) : 0;
    var pct = total > 0 ? Math.round((doneCnt / total) * 100) : 0;
    var curSec = st.title || '';
    // 登录页上绝不能采小节名：那一刻 h1/h2 是「手机找回密码」这类登录文案，
    // 采进去会污染 status.json / tasks.json / progress.json 三个文件
    // （2026-12-12 真机：会话过期后看板列表第一行冒出「手机找回密码」并标成执行中）。
    // 返回 null 让上层保留上一次的数据，比给一条假数据好。
    try {
      var _lb = (document.body && document.body.innerText) || '';
      if (document.querySelector('input[type=password]')) return null;
      if (_lb.length > 0 && _lb.length < 500
          && /扫码登录|账号登录|找回密码|微信快捷登录|验证码登录/.test(_lb)) return null;
    } catch (e) {}
    if (!curSec) {
      var sels = ['.layout-header .title', '.ppt_main .title', '.lesson-title',
                  '.content-box .title', '.studentCard .title', 'h1', 'h2'];
      for (var i = 0; i < sels.length; i++) {
        var el = document.querySelector(sels[i]);
        var t = el ? (el.textContent || '').trim().replace(/\s+/g, ' ') : '';
        if (t && t.length >= 2 && t !== '雨课堂') { curSec = t.slice(0, 36); break; }
      }
      if (!curSec) {
        var bm = ((document.body && document.body.innerText) || '').match(/返回\s+([^\n]+?)\s+发布时间/);
        if (bm && bm[1]) curSec = bm[1].trim().slice(0, 36);
      }
    }
    if (!curSec) {
      var um = u.match(/studentcards\/\d+\/(\d+)/);
      curSec = um ? ('雨课堂课件-' + um[1]) : '雨课堂课件';
    }
    // 章号从课件标题解析（目录/接口都没有 chapter 字段，2026-12-12 实测）。
    // NEXT_DOC_JS 挑课件时会把整门的章节数写进 __YKT_CH，这里优先用它。
    var chM = curSec.match(/第\s*([一二三四五六七八九十百\d]{1,4})\s*[章讲]/);
    var CN_NUM = {'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,
      '十':10,'十一':11,'十二':12,'十三':13,'十四':14,'十五':15,'十六':16,
      '十七':17,'十八':18,'十九':19,'二十':20,'二十一':21,'二十二':22,
      '二十三':23,'二十四':24,'二十五':25,'二十六':26,'二十七':27,
      '二十八':28,'二十九':29,'三十':30};
    var chNo = 0;
    if (chM) {
      var tok = chM[1];
      chNo = /^\d+$/.test(tok) ? (parseInt(tok, 10) || 0) : (CN_NUM[tok] || 0);
    }
    var chInfo = window.__YKT_CH || {};
    return JSON.stringify({
      chapters_total: chInfo.total || 0,
      current_chapter: chNo,
      current_chapter_title: chNo ? ('第' + (chM ? chM[1] : chNo) + '章') : '',
      chapters_left: (chInfo.total && chNo) ? Math.max(0, chInfo.total - chNo) : 0,
      sections_total: total,
      sections_done: doneCnt,
      current_section: curSec,
      overall_pct: pct
    });
  } catch (e) {
    return null;
  }
})()"""

MEMORY_JS = r"""(function(){
  try {
    var u = (location.href || '').toLowerCase();
    // 课程目录页（studentLog）不做单节完成判定，交给 CLICK_FIRST_SECTION_JS 自动点进下一章
    if (/studentlog|studycontent/.test(u) && !document.querySelector('.pptThumbsSwiper')) return null;
    // 登录页同样不做判定：那一刻 h1/h2 是登录文案，采进 memory.current 会污染
    // status.json / tasks.json（2026-12-12 真机：列表首行变成「手机找回密码」）。
    try {
      var _lb = (document.body && document.body.innerText) || '';
      if (document.querySelector('input[type=password]')) return null;
      if (_lb.length > 0 && _lb.length < 500
          && /扫码登录|账号登录|找回密码|微信快捷登录|验证码登录/.test(_lb)) return null;
    } catch (e) {}
    var st = window.__YKT_PPT_STATE || {};
    var slides = document.querySelectorAll('.pptThumbsSwiper .swiper-slide');
    var unread = slides.length ? document.querySelectorAll('.pptThumbsSwiper .swiper-slide .flag.noRead').length : null;
    var txt = (document.body && document.body.innerText) || '';
    var m = txt.match(/学习进度：\s*(\d+)\s*\/\s*(\d+)/);
    var doneByText = !!(m && parseInt(m[1], 10) >= parseInt(m[2], 10) && parseInt(m[2], 10) > 0);
    var done = Boolean(st.done) || (slides.length > 0 && unread === 0) || doneByText;
    var cur = st.title || '';
    if (!cur) {
      var sels = ['.layout-header .title', '.ppt_main .title', '.lesson-title',
                  '.content-box .title', '.studentCard .title', 'h1', 'h2'];
      for (var i = 0; i < sels.length; i++) {
        var el = document.querySelector(sels[i]);
        var t = el ? (el.textContent || '').trim().replace(/\s+/g, ' ') : '';
        if (t && t.length >= 2 && t !== '雨课堂') { cur = t.slice(0, 36); break; }
      }
      if (!cur) {
        var bm = txt.match(/返回\s+([^\n]+?)\s+发布时间/);
        if (bm && bm[1]) cur = bm[1].trim().slice(0, 36);
      }
    }
    if (!cur) {
      var um = u.match(/studentcards\/\d+\/(\d+)/);
      cur = um ? ('雨课堂课件-' + um[1]) : '雨课堂课件';
    }
    var secs = cur ? [{ n: cur, done: done }] : [];
    return JSON.stringify({ current: cur, current_done: done, sections: secs, ts: Date.now() });
  } catch (e) {
    return null;
  }
})()"""

_QUIZ_WORDS_JS = json.dumps(QUIZ_RE_PATTERN, ensure_ascii=False)

NEXT_JS = r"""(function(){
  try {
    var href = location.href || '';
    var low = href.toLowerCase();
    var skipNames = Array.isArray(window.__cxSkipNames) ? window.__cxSkipNames : [];
    var doneKey = '__ykt_done_titles_v1';
    function getDoneSet() {
      try {
        var arr = JSON.parse(sessionStorage.getItem(doneKey) || '[]');
        return Array.isArray(arr) ? arr : [];
      } catch (e) { return []; }
    }
    function markDone(val) {
      var s = String(val || '').trim();
      if (!s || s === '雨课堂') return;
      try {
        var arr = getDoneSet();
        if (arr.indexOf(s) < 0) {
          arr.push(s);
          if (arr.length > 80) arr = arr.slice(-80);
          sessionStorage.setItem(doneKey, JSON.stringify(arr));
        }
      } catch (e) {}
    }
    function getCurTitle() {
      var st = window.__YKT_PPT_STATE || {};
      if (st.title && st.title !== '雨课堂') return st.title;
      var sels = ['.layout-header .title', '.ppt_main .title', '.lesson-title',
                  '.content-box .title', '.studentCard .title', 'h1', 'h2'];
      for (var i = 0; i < sels.length; i++) {
        var el = document.querySelector(sels[i]);
        var t = el ? (el.textContent || '').trim().replace(/\s+/g, ' ') : '';
        if (t && t.length >= 2 && t !== '雨课堂') return t.slice(0, 36);
      }
      var bm = ((document.body && document.body.innerText) || '').match(/返回\s+([^\n]+?)\s+发布时间/);
      if (bm && bm[1]) return bm[1].trim().slice(0, 36);
      return '';
    }

    // 1) 先找显式的「下一节/下一章/下一讲」按钮（兼容视频课件或 LMS 视图）
    var btns = [].slice.call(document.querySelectorAll('a,button,[role="button"],[class*="next"]'));
    var oldNextMarks = document.querySelectorAll('[data-ap-next]');
    for (var nm = 0; nm < oldNextMarks.length; nm++) oldNextMarks[nm].removeAttribute('data-ap-next');
    for (var i = 0; i < btns.length; i++) {
      var b = btns[i];
      var t = (b.innerText || b.getAttribute('title') || '').trim();
      if (!t || t.length > 24) continue;
      // 只认明确的中文「下一节/下一讲/下一章/下一个」。原来把英文 next 也算进正则，
      // 目录/列表页底部的分页按钮（文本就是 "Next"）会被当成下一节返回坐标，
      // 驱动照着点下去就翻到列表第 2 页（2026-12-11 夹具 S4 复现）。
      if (!/下一节|下一讲|下一章|下一个/.test(t) || /下一页/.test(t)) continue;
      var r = b.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        // 视口外坐标交给驱动的真实鼠标事件会打空，必须带 sel 让它改走页内派发
        b.setAttribute('data-ap-next', '1');
        return { x: r.left + r.width / 2, y: r.top + r.height / 2, info: t,
                 sel: '[data-ap-next="1"]' };
      }
    }

    // 2) 如果当前在单 PPT 课件播放页（studentCards/.../ppt），页面本身没有下一章目录：
    //    记下当前已刷完课件名后，点「返回」或跳回课程目录页 studentLog/{classroom_id}
    var cardM = href.match(/\/v2\/web\/studentCards\/(\d+)/i);
    var isPptPlay = !!document.querySelector('.pptThumbsSwiper');
    // 已经在「课件卡片页」（PPT 播放页的上一层，/studentCards/{cid}/{cwid} 没有 /ppt）：
    // 这里的「返回」只会回到卡片页自己，点多少次都在原地打转（2026-12-11 现场）。
    // 直接去课程目录，目录页才能挑下一个没刷完的课件。
    if (cardM && !isPptPlay) {
      markDone(getCurTitle());
      var cidM = href.match(/[?&]cid=(\d+)/i);
      location.href = location.origin + '/v2/web/studentLog/' + cardM[1]
                    + (cidM ? ('?cid=' + cidM[1]) : '');
      return null;
    }
    if (cardM || isPptPlay) {
      markDone(getCurTitle());
      var backCands = [].slice.call(document.querySelectorAll('a,button,span,div,[class*="back"],[class*="return"]'));
      for (var bi = 0; bi < backCands.length; bi++) {
        var bk = backCands[bi];
        var bt = (bk.innerText || bk.getAttribute('title') || '').trim();
        if (bt === '返回' || bt === '< 返回' || bt === '返回课程' || bt === '返回列表') {
          var br = bk.getBoundingClientRect();
          if (br.width > 0 && br.height > 0 && br.top < 160 && br.left < 320) {
            return { x: br.left + br.width / 2, y: br.top + br.height / 2, info: '返回课程目录' };
          }
        }
      }
      if (cardM && cardM[1]) {
        location.href = location.origin + '/v2/web/studentLog/' + cardM[1];
        return null;
      }
    }

    // 3) 在课程目录页（studentLog / lms）里挑选下一个未完成的课件条目
    var doneSet = getDoneSet().concat(skipNames);
    function isSkipped(txt) {
      for (var si = 0; si < doneSet.length; si++) {
        var k = String(doneSet[si] || '').trim();
        if (!k || k.length < 2 || k === '雨课堂') continue;
        // 必须从条目开头精确匹配。以前是 indexOf(k) >= 0 的纯子串匹配，
        // 「第十三章 生物膜法」会把同课程的「第十三章 生物膜法（2）」一起跳掉，
        // 一个被记成失败的课件会连累同名的那份永久不刷（2026-12-11 夹具 S3；
        // 这门课本就有这两份同名课件）。
        if (txt.indexOf(k) !== 0) continue;
        // 后缀是空格/数字（条目格式「标题 1/10 学习进度」）= 同一份课件；
        // 后缀是「（2）」这类括号 = 另一个课件，不能跳。
        var rest = txt.slice(k.length);
        if (!rest || /^[\s\u3000]/.test(rest) || /^\d/.test(rest)) return true;
      }
      return false;
    }
    var items = [].slice.call(document.querySelectorAll('.activity__wrap,[class*="activity-item"],[class*="leaf"],[class*="lesson"],[class*="section"]'));
    for (var j = 0; j < items.length; j++) {
      var it = items[j];
      var itTxt = (it.innerText || '').trim().replace(/\s+/g, ' ');
      if (!itTxt || itTxt.length > 260) continue;
      if (/去作答|未提交|已提交|已截止|交卷|在线考试|随堂测验|问卷/.test(itTxt)) continue;
      var pm = itTxt.match(/学习进度[：:]\s*(\d+)\s*\/\s*(\d+)/)
            || itTxt.match(/(\d+)\s*\/\s*(\d+)\s*页/)
            // 雨课堂目录条目是「标题 1/10 学习进度」：数字在标签前面、中间夹换行
            // （2026-12-11 实测 DOM），只认「学习进度：x/y」会整页匹配不到。
            || itTxt.match(/(\d+)\s*\/\s*(\d+)[\s\S]{0,12}学习进度/);
      if (!pm) continue;
      var dCnt = parseInt(pm[1], 10), tCnt = parseInt(pm[2], 10);
      if (!(tCnt > 0 && dCnt < tCnt)) continue;
      if (isSkipped(itTxt)) continue;
      try { it.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch (e) {}
      // scrollIntoView 对雨课堂的虚拟/长列表未必生效（父容器 overflow 特殊），
      // 再手动滚一次可滚祖先，别把 1932px 这种视口外坐标交给鼠标事件
      // （2026-12-11 现场：「目标在视口外(818,1932 / 1504x791)」点了 4 次没挪窝）。
      try {
        var sp = it.parentElement;
        while (sp && sp !== document.body) {
          var cs = getComputedStyle(sp);
          if (sp.scrollHeight > sp.clientHeight + 40 && /auto|scroll|overlay/.test(cs.overflowY)) {
            sp.scrollTop = Math.max(0, it.offsetTop - sp.clientHeight / 2);
            break;
          }
          sp = sp.parentElement;
        }
      } catch (e) {}
      var oldMark = document.querySelectorAll('[data-ap-next]');
      for (var oi = 0; oi < oldMark.length; oi++) oldMark[oi].removeAttribute('data-ap-next');
      it.setAttribute('data-ap-next', '1');
      var ir = it.getBoundingClientRect();
      if (ir.width > 0 && ir.height > 0) {
        return { x: ir.left + ir.width / 2, y: ir.top + ir.height / 2, info: itTxt.slice(0, 36),
                 sel: '[data-ap-next="1"]' };
      }
    }
    return null;
  } catch (e) {
    return null;
  }
})()"""

# 目录里挑不到下一份时，直接问接口要。雨课堂的「学习日志」页（studentLog）里
# 每条只是「标题 缺勤/已签到」的考勤流水，根本没有「x/y 页」这种进度文本，
# NEXT_JS 第 3 步（要求学习进度数字）在这页永远匹配不到 → 刷完一份就原地等。
# 这里改成调 /v2/api/web/logs/learn/{cid}：同源、带登录 Cookie，返回体里
# 每份课件都有 courseware_id + id + view.depth/count，直接拼播放页地址。
NEXT_DOC_JS = r"""(async function(){
  try {
    // 课程号在两种页面上都有：课件播放页 /studentCards/{cid}/...，课程日志页
    // /studentLog/{cid}。只在 studentCards 上取的话，刷完回到日志页就永远返回 null
    // （2026-12-11 现场：新驱动停在 studentLog，接口分支一次都没触发）。
    var m = (location.pathname || '').match(/\/(?:studentCards|studentLog)\/(\d+)/i);
    if (!m) return null;
    var cid = m[1];
    var cur = ((location.pathname || '').match(/\/studentCards\/\d+\/\d+\/(\d+)\//i) || [])[1] || '';
    var r = await fetch('/v2/api/web/logs/learn/' + cid + '?actype=-1&page=0&offset=200&sort=-1',
                        { credentials: 'include', headers: { 'xtbz': 'ykt' } });
    if (!r.ok) return null;
    var j = await r.json();
    var d = j.data || {};
    var acts = d.activities || d.list || [];
    // 「第十三章测试题(2)」这类整份都是题目的课件，翻页刷它没有意义，用户也明确
    // 说过那是作业不是课件。挑下一份时直接跳过，留给人工。
    var QUIZ_TITLE = /测试题|测验|习题|作业|考试|试卷|小测/;
    // 章号解析（中文数字 + 阿拉伯数字），按章节顺序推进用。
    var CN_NUM = {'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,
      '十':10,'十一':11,'十二':12,'十三':13,'十四':14,'十五':15,'十六':16,
      '十七':17,'十八':18,'十九':19,'二十':20,'二十一':21,'二十二':22,
      '二十三':23,'二十四':24,'二十五':25,'二十六':26,'二十七':27,
      '二十八':28,'二十九':29,'三十':30};
    function chapterOf(t) {
      var m = String(t || '').match(/第\s*([一二三四五六七八九十百\d]{1,4})\s*[章讲]/);
      if (!m) return 0;
      var tok = m[1];
      return /^\d+$/.test(tok) ? (parseInt(tok, 10) || 0) : (CN_NUM[tok] || 0);
    }
    // 未完成的课件按「章号升序 → 接口原序」排队，章号未知（0）的排最后。
    // 接口返回是时间倒序（sort=-1），直接拿第一份会从最后一章倒着刷。
    var pending = 0;
    var cands = [];
    for (var i = 0; i < acts.length; i++) {
      var a = acts[i];
      if (Number(a.type) !== 2) continue;
      var v = a.view || {};
      var cnt = Number(a.count || 0), dep = Number(v.depth || 0);
      if (v.done || (cnt > 0 && dep >= cnt)) continue;
      if (QUIZ_TITLE.test(a.title || '')) continue;
      pending++;
      if (!a.courseware_id || !a.id) continue;
      // 跳过自己：当前这份如果是因为随堂题点不动而卡住，跳自己会变成死循环
      if (String(a.id) === String(cur)) continue;
      cands.push({ ch: chapterOf(a.title || ''), i: i, a: a });
    }
    cands.sort(function (x, y) { return (x.ch - y.ch) || (x.i - y.i); });
    // 整门章节数（去重）供 PROGRESS_JS 报「第 X / Y 章」
    try {
      var chSet = {};
      for (var ci = 0; ci < acts.length; ci++) {
        var chv = chapterOf(acts[ci].title || '');
        if (chv) chSet[chv] = 1;
      }
      window.__YKT_CH = { total: Object.keys(chSet).length, ts: Date.now() };
    } catch (e) {}
    if (cands.length > 0) {
      var a2 = cands[0].a;
      return location.origin + '/v2/web/studentCards/' + cid + '/' + a2.courseware_id + '/' + a2.id
             + '/ppt?cid=' + cid;
    }
    // 一份未完成的都没有 = 这门课刷完了；只剩自己 = 自己卡住了，交给上层处理
    return pending === 0 ? '__ALL_DONE__' : null;
  } catch (e) {
    return null;
  }
})()"""

CLICK_FIRST_SECTION_JS = NEXT_JS

CLICK_VIDEO_JS = (
    "(function(){"
    "var v=document.querySelector('video');"
    "if(!v) return null;"
    "var r=v.getBoundingClientRect();"
    "if(r.width>0&&r.height>0) return {x:r.left+r.width/2,y:r.top+r.height/2};"
    "return null;"
    "})()"
)

QUIZ_STATUS_JS = "({active:false,kind:null})"
PROMPT_JS = "null"
RESUME_JS = "null"
SPEED_JS = "null"
QUIZ_JS = "null"
ALERT_JS = "null"

# 课程目录/任务列表的判据：目录页是 .studentCard/.activity__wrap（实测 140 条），
# PPT 播放页是 .pptThumbsSwiper。driver 靠它区分「真课程页」和「门户/登录页」。
CATALOG_JS = ("document.querySelectorAll('.activity__wrap,.studentCard,"
              "[class*=\"activity-item\"],.pptThumbsSwiper').length")


class YuketangAdapter(Adapter):
    name = NAME
    keyword = KEYWORD
    url_hints = URL_HINTS
    prefer_hints = PREFER_HINTS
    brush_re = BRUSH_RE
    guard = GUARD
    rate = RATE
    needs_iframe = NEEDS_IFRAME
    inject_file = INJECT_FILE
    doc_first = True
    doc_next_js = NEXT_DOC_JS
    doc_step_sec = DOC_STEP_SEC
    quiz_re = QUIZ_RE_PATTERN
    reading_re = READING_RE_PATTERN

    TASK_KIND_JS = TASK_KIND_JS
    STATUS_JS = STATUS_JS
    QUIZ_STATUS_JS = QUIZ_STATUS_JS
    LOGIN_JS = LOGIN_JS
    PROGRESS_JS = PROGRESS_JS
    MEMORY_JS = MEMORY_JS
    NEXT_JS = NEXT_JS
    CLICK_VIDEO_JS = CLICK_VIDEO_JS
    CLICK_FIRST_SECTION_JS = CLICK_FIRST_SECTION_JS
    SCROLL_PDF_JS = SCROLL_PDF_JS
    CATALOG_JS = CATALOG_JS
    PROMPT_JS = PROMPT_JS
    RESUME_JS = RESUME_JS
    SPEED_JS = SPEED_JS
    QUIZ_JS = QUIZ_JS
    ALERT_JS = ALERT_JS

    @classmethod
    def tab_sig(cls, url):
        u = str(url or "")
        for pat in (
            r"/(?:studentLog|video-student|studentCards|lms/[^/]+)/(\d{4,14})",
            r"[?&](?:classroom_id|course_id|cid)=(\d{4,14})",
        ):
            m = re.search(pat, u, re.I)
            if m:
                return m.group(1)
        return ""
