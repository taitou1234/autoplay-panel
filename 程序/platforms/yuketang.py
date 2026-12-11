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

LOGIN_JS = (
    "(function(){"
    "var u=(location.href||'').toLowerCase();"
    "if(u.indexOf('/login')>=0||u.indexOf('passport')>=0) return true;"
    "var b=(document.body&&document.body.innerText)||'';"
    "return /微信扫码登录|请使用微信扫一扫|手机号登录|验证码登录/.test(b)"
    " || (document.title||'').indexOf('登录')>=0;"
    "})()"
)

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
    function getPptTitle() {
      var sels = ['.layout-header .title', '.ppt_main .title', '.lesson-title', 'h1', 'h2'];
      for (var i = 0; i < sels.length; i++) {
        var el = document.querySelector(sels[i]);
        var t = el ? (el.textContent || '').trim().replace(/\s+/g, ' ') : '';
        if (t && t.length >= 2 && t !== '雨课堂') return t.slice(0, 36);
      }
      var m = ((document.body && document.body.innerText) || '').match(/返回\s+([^\n]+?)\s+发布时间/);
      if (m && m[1]) return m[1].trim().slice(0, 36);
      return (document.title || '雨课堂课件').slice(0, 36);
    }

    var slides = [].slice.call(document.querySelectorAll('.pptThumbsSwiper .swiper-slide'));
    if (slides.length > 0) {
      if (!window.__YKT_PPT_STATE || window.__YKT_PPT_STATE.url !== hrefNow) {
        window.__YKT_PPT_STATE = { cur: 1, total: slides.length, unread: slides.length, done: false, title: getPptTitle(), url: hrefNow };
        window.__YKT_SKIP_PAGES = {};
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
      try { clickEl.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch (e) { try { clickEl.scrollIntoView(); } catch (e2) {} }
      try { clickEl.click(); } catch (e) {}
      var unreadAfter = Math.max(0, unreadList.length - 1);
      window.__YKT_PPT_STATE = {
        cur: pick + 1,
        total: total,
        unread: unreadAfter,
        done: unreadAfter === 0,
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
    if (!window.__YKT_PPT_STATE || window.__YKT_PPT_STATE.url !== hrefNow) {
      window.__YKT_PPT_STATE = { cur: 0, total: items.length, unread: items.length, done: false, title: getPptTitle(), url: hrefNow };
      window.__YKT_PPT_IDX = 0;
    }
    if (items.length === 0) {
      try {
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', keyCode: 40, bubbles: true }));
      } catch (e) {}
      return 'ppt:key-next';
    }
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
    var st = window.__YKT_PPT_STATE || {};
    var slides = document.querySelectorAll('.pptThumbsSwiper .swiper-slide');
    var total = slides.length || st.total || 0;
    var unread = slides.length ? document.querySelectorAll('.pptThumbsSwiper .swiper-slide .flag.noRead').length : (st.unread || 0);
    var doneCnt = total > 0 ? Math.max(0, total - unread) : 0;
    var pct = total > 0 ? Math.round((doneCnt / total) * 100) : 0;
    var curSec = st.title || (document.title || '').slice(0, 26);
    return JSON.stringify({
      chapters_total: 1,
      current_chapter: 1,
      current_chapter_title: '雨课堂课件',
      chapters_left: 0,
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
    var st = window.__YKT_PPT_STATE || {};
    var slides = document.querySelectorAll('.pptThumbsSwiper .swiper-slide');
    var unread = slides.length ? document.querySelectorAll('.pptThumbsSwiper .swiper-slide .flag.noRead').length : null;
    var txt = (document.body && document.body.innerText) || '';
    var m = txt.match(/学习进度：\s*(\d+)\s*\/\s*(\d+)/);
    var doneByText = !!(m && parseInt(m[1], 10) >= parseInt(m[2], 10) && parseInt(m[2], 10) > 0);
    var done = Boolean(st.done) || (slides.length > 0 && unread === 0) || doneByText;
    var cur = st.title || (document.title || '').slice(0, 26);
    var secs = cur ? [{ n: cur, done: done }] : [];
    return JSON.stringify({ current: cur, current_done: done, sections: secs, ts: Date.now() });
  } catch (e) {
    return null;
  }
})()"""

_QUIZ_WORDS_JS = json.dumps(QUIZ_RE_PATTERN, ensure_ascii=False)

NEXT_JS = (
    "(function(){"
    "var skipRe=new RegExp(" + _QUIZ_WORDS_JS + ");"
    "var btns=[].slice.call(document.querySelectorAll('a,button,[role=\"button\"],[class*=\"next\"]'));"
    "for(var i=0;i<btns.length;i++){"
    "  var b=btns[i];"
    "  var t=(b.innerText||b.getAttribute('title')||'').trim();"
    "  if(!t||t.length>24) continue;"
    "  if(/下一节|下一个|下一章|下一讲|next/i.test(t)&&!/下一页/.test(t)){"
    "    var r=b.getBoundingClientRect();"
    "    if(r.width>0&&r.height>0) return {x:r.left+r.width/2,y:r.top+r.height/2,info:t};"
    "  }"
    "}"
    "var items=[].slice.call(document.querySelectorAll('.activity__wrap,[class*=\"leaf\"],[class*=\"lesson\"],[class*=\"section\"]'));"
    "for(var j=0;j<items.length;j++){"
    "  var it=items[j];"
    "  var itTxt=(it.innerText||'').trim().replace(/\\s+/g,' ');"
    "  if(!itTxt||itTxt.length>80||skipRe.test(itTxt)) continue;"
    "  if(/学习进度/.test(itTxt)&&!/(\\d+)\\/\\1/.test(itTxt)){"
    "    var ir=it.getBoundingClientRect();"
    "    if(ir.width>0&&ir.height>0) return {x:ir.left+ir.width/2,y:ir.top+ir.height/2,info:itTxt.slice(0,30)};"
    "  }"
    "}"
    "return null;"
    "})()"
)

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
