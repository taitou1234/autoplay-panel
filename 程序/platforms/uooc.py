#!/usr/bin/env python3
"""优课（uooc.net.cn）平台适配器。

页面 JS 与选择器全部原样搬自改造前的 driver.py（v2），行为零变更。
页面结构：Angular 单页，左侧 `.basic` 列表（chapter / complete / uncomplete），
播放器 video.js（.vjs-*），弹题层 `.quizLayer` 挂在 layui 里。
"""
import json
import re

from .base import Adapter


NAME = "优课"
KEYWORD = "uooc.net.cn"
URL_HINTS = ("uooc.net.cn",)
# 优课是 hash 路由的单页应用：进到某门课里 URL 形如 #/826159103/…
# 平台首页（www.uooc.net.cn/）和登录页没有这种 hash → 不算“能刷的课页”
BRUSH_RE = r"#/\d"
GUARD = "__UOOC_AP"
RATE = 2.0
NEEDS_IFRAME = False
INJECT_FILE = "inject.js"
# 什么类型的小节一律不自动进（要人工）。NEXT_JS / CLICK_FIRST_SECTION_JS 里的
# 判定都用这一份词表（json 塞进 new RegExp），跟 driver 侧的 Quiz 判定同源，
# 三处各写一套必然跑偏——“报告”类小节就是当年漏的（2026-10-24 统一）
QUIZ_RE_PATTERN = r"测验|作业|考试|测试|问卷|调查|实训|实验|讨论|报告"

# 分诊：这一节里实际是什么。优课是 Angular 单页：有 <video> 就是视频页，
# 有 .quizLayer 是弹题层，只剩 .basic 目录行就是课程目录页。
TASK_KIND_JS = r"""
(function(){
  try {
    if (document.querySelector('video')) return 'video';
    if (document.querySelector('.quizLayer')) return 'quiz';
    if (document.querySelector('.basic')) return 'course';
    return null;
  } catch (e) { return null; }
})()
"""


STATUS_JS = ("(function(){var v=document.querySelector('video'); if(!v) return null; "
             "return {paused:v.paused,ended:v.ended,t:Math.round(v.currentTime),"
             "d:Math.round(v.duration||0),rate:v.playbackRate,muted:v.muted,"
             "sig:(location.hash||'').split('/')[1]||'',hash:location.hash,href:location.href.slice(-30)};})()")


QUIZ_STATUS_JS = ("(function(){var q=document.querySelector('.quizLayer');"
                  "if(q&&q.offsetParent!==null){var t=q.textContent||'';"
                  "return {active:true,kind:/正确答案|答案解析|回答正确|回答错误/.test(t)?'answer':'question'};}"
                  "return {active:false,kind:null};})()")


LOGIN_JS = ("(function(){var b=(document.body&&document.body.innerText)||'';"
            "return /用户名密码登录|验证码登录|扫码登录|账号登录|第三方账号直接登录/.test(b)"
            " || (document.title||'').indexOf('登录')>=0;})()")


PROGRESS_JS = r"""
(function(){
  var rows=[].slice.call(document.querySelectorAll('.basic'));
  var secs=[], chapters=[];
  rows.forEach(function(e){
    var c=e.classList; if(!c) return;
    if(c.contains('ng-scope')) return;
    if(c.contains('chapter')){ chapters.push(e); return; }
    if(c.contains('complete')||c.contains('uncomplete')) secs.push(e);
  });
  var secsDone=secs.filter(function(e){return e.classList.contains('complete');}).length;
  var ai=-1; for(var i=0;i<rows.length;i++){ if(/active/.test((rows[i].className||'').toString())){ai=i;break;} }
  var curSec='';
  for(var j=ai;j>=0;j--){ var c=rows[j].classList; if(c&&!c.contains('ng-scope')&&!c.contains('chapter')&&(c.contains('complete')||c.contains('uncomplete'))){ curSec=(rows[j].textContent||'').trim().replace(/\s+/g,' ').slice(0,26); break; } }
  var curCh=0, curChTitle='';
  for(var k=ai;k>=0;k--){ var c2=rows[k].classList; if(c2&&c2.contains('chapter')){ var nm=(rows[k].textContent||'').trim(); var mm=nm.match(/^\s*(\d+)/); curCh=mm?parseInt(mm[1],10):0; curChTitle=nm.replace(/^\s*\d+\s*/,'').slice(0,18); break; } }
  var totalCh=chapters.length;
  var frac=(totalCh>0)?((Math.max(0,curCh-1)+(secs.length>0?secsDone/secs.length:0))/totalCh):0;
  return JSON.stringify({chapters_total:totalCh,current_chapter:curCh,current_chapter_title:curChTitle,chapters_left:Math.max(0,totalCh-curCh),sections_total:secs.length,sections_done:secsDone,current_section:curSec,overall_pct:Math.round(frac*100)});
})()
"""


MEMORY_JS = r"""
(function(){
  var rows=[].slice.call(document.querySelectorAll('.basic'));
  var secs=[];
  rows.forEach(function(e){
    var cl=e.classList; if(!cl) return;
    if(cl.contains('ng-scope')||cl.contains('chapter')) return;
    if(!(cl.contains('complete')||cl.contains('uncomplete'))) return;
    secs.push({n:(e.textContent||'').trim().replace(/\s+/g,' ').slice(0,24), done:cl.contains('complete')});
  });
  var ai=-1; for(var i=0;i<rows.length;i++){ if(/active/.test((rows[i].className||'').toString())){ai=i;break;} }
  var cur='', curDone=false;
  for(var j=ai;j>=0;j--){ var c=rows[j].classList; if(c&&!c.contains('ng-scope')&&!c.contains('chapter')&&(c.contains('complete')||c.contains('uncomplete'))){ cur=(rows[j].textContent||'').trim().replace(/\s+/g,' ').slice(0,24); curDone=c.contains('complete'); break; } }
  return JSON.stringify({current:cur,current_done:curDone,sections:secs,ts:Date.now()});
})()
"""


NEXT_JS = r"""
(function(){
  function c(e){try{e.scrollIntoView({block:'center'});}catch(x){}var r=e.getBoundingClientRect();return{x:r.left+r.width/2,y:r.top+r.height/2};}
  function isTask(el){
    try{ if(window.angular){ var sc=angular.element(el).scope(); if(sc&&sc.sectionItem){ return String(sc.sectionItem.learn_task_cnt)!=='0'; } } }catch(x){}
    var cl=el.classList; return !!(cl&&(cl.contains('complete')||cl.contains('uncomplete')));
  }
  var QUIZ=new RegExp(__QUIZ_WORDS__);
  var SKIP=(typeof window!=='undefined' && Array.isArray(window.__cxSkipNames)) ? window.__cxSkipNames : [];
  function isSkipped(txt){
    if(!txt || !SKIP.length) return false;
    var s24 = txt.replace(/\s+/g,' ').trim().slice(0,24);
    return SKIP.indexOf(txt) >= 0 || SKIP.indexOf(s24) >= 0;
  }
  var rows=[].slice.call(document.querySelectorAll('.basic'));
  var ai=-1; for(var i=0;i<rows.length;i++){ if(/active/.test((rows[i].className||'').toString())){ai=i;break;} }
  if(ai < 0 && document.querySelector('video')) return null;
  for(var j=ai+1;j<rows.length;j++){
    var cl=rows[j].classList; if(!cl) continue;
    if(cl.contains('ng-scope')) continue;
    var tx=(rows[j].textContent||'').trim();
    if(cl.contains('chapter')){ var p=c(rows[j]); p.info='next-chapter:'+tx.slice(0,14); return p; }
    if(isTask(rows[j]) && !cl.contains('complete') && !QUIZ.test(tx) && !isSkipped(tx)){
      var q=c(rows[j]); q.info='next-section:'+tx.slice(0,16); return q;
    }
  }
  return null;
})()
""".replace("__QUIZ_WORDS__", json.dumps(QUIZ_RE_PATTERN, ensure_ascii=False))


CLICK_VIDEO_JS = r"""
(function(){
  var b=(document.body&&document.body.innerText)||'';
  if(b.indexOf('请选择课程资源')<0) return null;
  var rows=[].slice.call(document.querySelectorAll('.basic.ng-scope')).filter(function(e){return e.offsetParent!==null;});
  for(var i=0;i<rows.length;i++){
    var t=(rows[i].textContent||'').trim();
    if(t==='视频' || (t.indexOf('视频')>=0 && t.length<=4)){
      rows[i].scrollIntoView({block:'center'});
      var r=rows[i].getBoundingClientRect();
      return {x:r.left+r.width/2,y:r.top+r.height/2};
    }
  }
  return null;
})()
"""


CLICK_FIRST_SECTION_JS = r"""
(function(){
  function isTask(el){
    try{ if(window.angular){ var sc=angular.element(el).scope(); if(sc&&sc.sectionItem){ return String(sc.sectionItem.learn_task_cnt)!=='0'; } } }catch(x){}
    var cl=el.classList; return !!(cl&&(cl.contains('complete')||cl.contains('uncomplete')));
  }
  var QUIZ=new RegExp(__QUIZ_WORDS__);
  var SKIP=(typeof window!=='undefined' && Array.isArray(window.__cxSkipNames)) ? window.__cxSkipNames : [];
  function isSkipped(txt){
    if(!txt || !SKIP.length) return false;
    var s24 = txt.replace(/\s+/g,' ').trim().slice(0,24);
    return SKIP.indexOf(txt) >= 0 || SKIP.indexOf(s24) >= 0;
  }
  var rows=[].slice.call(document.querySelectorAll('.basic'));
  var ci=-1;
  for(var i=0;i<rows.length;i++){ var cl=rows[i].classList; if(cl&&cl.contains('chapter')&&/active/.test((rows[i].className||'').toString())){ci=i;} }
  if(ci<0) return null;
  for(var j=ci+1;j<rows.length;j++){
    var c2=rows[j].classList; if(!c2) continue;
    if(c2.contains('chapter')) break;
    if(c2.contains('ng-scope')) continue;
    if(/active/.test((rows[j].className||'').toString())) continue;
    var tx=(rows[j].textContent||'').trim();
    if(isTask(rows[j]) && !c2.contains('complete') && !QUIZ.test(tx) && !isSkipped(tx)){
      rows[j].scrollIntoView({block:'center'});
      var r=rows[j].getBoundingClientRect();
      return {x:r.left+r.width/2,y:r.top+r.height/2,info:tx.slice(0,16)};
    }
  }
  return null;
})()
""".replace("__QUIZ_WORDS__", json.dumps(QUIZ_RE_PATTERN, ensure_ascii=False))


PROMPT_JS = ("(function(){function c(e){var r=e.getBoundingClientRect();return {x:r.left+r.width/2,"
             "y:r.top+r.height/2,info:'prompt:'+(e.innerText||'').trim().slice(0,12)};}"
             "var k=['继续观看','继续播放','确认继续'];"
             "var a=[].slice.call(document.querySelectorAll('button,a,span,div,input'));"
             "for(var i=0;i<a.length;i++){var e=a[i];if(e.offsetParent===null)continue;"
             "var t=(e.innerText||e.value||'').trim();if(t&&k.indexOf(t)>=0&&t.length<12)return c(e);}"
             "return null;})()")


RESUME_JS = ("(function(){var b=document.querySelector('.vjs-big-play-button');"
             "if(b&&b.offsetParent!==null){var r=b.getBoundingClientRect();if(r.width>0)return{x:r.left+r.width/2,y:r.top+r.height/2,info:'bigplay'};}"
             "var c=document.querySelector('.vjs-play-control');"
             "if(c&&c.offsetParent!==null){var r2=c.getBoundingClientRect();if(r2.width>0)return{x:r2.left+r2.width/2,y:r2.top+r2.height/2,info:'playctrl'};}"
             "return null;})()")


SPEED_JS = r"""
(function(){
  var items=[].slice.call(document.querySelectorAll('.vjs-menu-item')).filter(function(e){return e.offsetParent!==null;});
  for(var i=0;i<items.length;i++){ if((items[i].textContent||'').indexOf('2倍')>=0){ var r=items[i].getBoundingClientRect(); if(r.width>0) return {x:r.left+r.width/2,y:r.top+r.height/2,act:'item'}; } }
  var b=document.querySelector('.vjs-playback-rate');
  if(b){ var r2=b.getBoundingClientRect(); if(r2.width>0) return {x:r2.left+r2.width/2,y:r2.top+r2.height/2,act:'btn'}; }
  return null;
})()
"""


QUIZ_JS = r"""
(function(){
  function vis(e){ return e && e.offsetParent !== null && e.getBoundingClientRect().width > 0; }
  function c(e){ try{e.scrollIntoView({block:'center'});}catch(x){} var r=e.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2}; }
  function label(e){ return (e.innerText||e.value||'').trim(); }
  function findBtn(keys, scope){
    var root=scope||document;
    var groups=[root.querySelectorAll('button,input[type=button],input[type=submit]'), root.querySelectorAll('a')];
    for(var g=0;g<groups.length;g++){
      var els=[].slice.call(groups[g]).filter(vis);
      for(var i=0;i<els.length;i++){ var t=label(els[i]); if(!t||t.length>=12) continue; for(var k=0;k<keys.length;k++){ if(t.indexOf(keys[k])>=0) return els[i]; } }
    }
    var els3=[].slice.call(root.querySelectorAll('span,div')).filter(vis);
    for(var j=0;j<els3.length;j++){ var t3=label(els3[j]); if(!t3||t3.length>=12) continue; for(var k2=0;k2<keys.length;k2++){ if(t3===keys[k2]) return els3[j]; } }
    return null;
  }
  var q=document.querySelector('.quizLayer');
  if(q && vis(q)){
    var labels=[].slice.call(q.querySelectorAll('label.ti-a')).filter(vis);
    var radios=[].slice.call(q.querySelectorAll('input[type=radio]')).filter(vis);
    var selected=false; for(var i=0;i<radios.length;i++){ if(radios[i].checked){ selected=true; break; } }
    var ans=/正确答案|答案解析|回答正确|回答错误|答对了|答错了/.test(q.textContent||'');
    if(ans){ try{ var lay=q.closest('.layui-layer')||q; lay.style.display='none'; [].slice.call(document.querySelectorAll('.layui-layer-shade')).forEach(function(s){s.style.display='none';}); }catch(e){} return null; }
    if(labels.length && !selected){ var lab=labels[Math.floor(Math.random()*labels.length)]; return c(lab); }
    var ok=findBtn(['确定','提交','选好了'], q); if(ok) return c(ok);
    return null;
  }
  var body=document.body?document.body.innerText:'';
  if(/正确答案|回答正确|回答错误|答对了|答错了/.test(body)){
    var b2=findBtn(['继续观看','继续','关闭','知道了','确定','下一题']);
    if(b2) return c(b2);
  }
  return null;
})()
"""

# 风控/异常拦截探测。优课没有超星那种固定反爬页，只认"操作异常/频繁"这类提示语。
# 故意不认「验证码」两个字 —— 优课登录页本身就有验证码，认了会天天误报。
ALERT_JS = r"""
(function(){
  try {
    var u = location.href || '';
    var b = '';
    // textContent 免布局计算，中文提示语匹配结果与 innerText 一致（P1-5）
    try { b = ((document.body && document.body.textContent) || '').slice(0, 3000); } catch(e) {}
    if (/操作异常|操作过于频繁|访问过于频繁|异常行为|请稍后再试/.test(b) && !/登录|密码/.test(b)) {
      return {kind:'verify', code:'', text:'平台提示操作异常，可能需要人工验证', url:u.slice(0,140)};
    }
    return null;
  } catch(e) { return null; }
})()
"""



class UoocAdapter(Adapter):
    name = NAME
    keyword = KEYWORD
    url_hints = URL_HINTS
    brush_re = BRUSH_RE
    guard = GUARD
    rate = RATE
    needs_iframe = NEEDS_IFRAME
    inject_file = INJECT_FILE
    quiz_re = QUIZ_RE_PATTERN

    @classmethod
    def tab_sig(cls, url):
        m = re.search(r"#/(\d+)", str(url or ""))
        return m.group(1) if m else ""

    STATUS_JS = STATUS_JS
    QUIZ_STATUS_JS = QUIZ_STATUS_JS
    LOGIN_JS = LOGIN_JS
    PROGRESS_JS = PROGRESS_JS
    MEMORY_JS = MEMORY_JS
    NEXT_JS = NEXT_JS
    CLICK_VIDEO_JS = CLICK_VIDEO_JS
    CLICK_FIRST_SECTION_JS = CLICK_FIRST_SECTION_JS
    PROMPT_JS = PROMPT_JS
    RESUME_JS = RESUME_JS
    SPEED_JS = SPEED_JS
    QUIZ_JS = QUIZ_JS
    TASK_KIND_JS = TASK_KIND_JS
    ALERT_JS = ALERT_JS

    MUTE_JS = "var v=document.querySelector('video'); if(v){v.muted=true;}"
    UNMUTE_JS = "var v=document.querySelector('video'); if(v){v.muted=false;}"
    RATE_JS = "var v=document.querySelector('video'); if(v){v.playbackRate=%s;}"
    # 幂等设计：连按两次暂停不会把包装函数套进包装函数（之前第二次暂停会把
    # v.__uoocPlay 存成旧的 wrapper，恢复时一调用就无限递归，视频永远救不回来）
    PAUSE_JS = ("var v=document.querySelector('video'); window.__UOOC_PAUSED=true; if(v){try{"
                "if(!v.__uoocHold){v.__uoocPlay=v.play; v.__uoocHold=1; "
                "v.play=function(){if(window.__UOOC_PAUSED){return Promise.resolve();} return v.__uoocPlay();};} "
                "v.pause();}catch(e){}}")
    UNPAUSE_JS = ("var v=document.querySelector('video'); window.__UOOC_PAUSED=false; if(v){try{"
                  "if(v.__uoocHold){v.play=v.__uoocPlay; v.__uoocHold=0; v.__uoocPlay=null;} "
                  "v.play();}catch(e){}}")
    # 关掉 layui 遮罩/弹层（优课弹题用 layui）
    CLEAR_OVERLAY_JS = ("try{[].slice.call(document.querySelectorAll('.layui-layer-shade')).forEach(function(s){s.style.display='none';});"
                        "[].slice.call(document.querySelectorAll('.layui-layer')).forEach(function(l){if(l.querySelector('.quizLayer'))"
                        "l.style.display='none';});}catch(e){};1")
