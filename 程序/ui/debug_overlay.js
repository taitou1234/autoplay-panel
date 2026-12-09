/* ═══════════════════════════════════════════════════════════════
   前端运行日志 FLOG（测试用，独立于业务渲染）
   记四件事：点了什么 / 状态什么时候变了 / 接口通不通 / JS 有没有报错。
   另外自动挑两种可疑情况：点了没反应、状态来回跳。
   日志存 localStorage，刷新不丢，方便复现完把文本发给开发者。
   控制台可用：FLOG.open() FLOG.check() FLOG.text() FLOG.verbose() FLOG.clear()
   ═══════════════════════════════════════════════════════════════ */
(function(){
  'use strict';
  if (window.FLOG) return;
  var MAX = 600, KEY = 'fdbg.log.v1', KEY_ON = 'fdbg.on.v1', KEY_OPEN = 'fdbg.open.v1';
  var recs = [], on = true, paused = false, verbose = false, filter = 'all', query = '';
  var unread = 0, seq = 0, saveTimer = null, renderTimer = null;
  var netSeq = 0, toastSeq = 0, quietCount = 0, flipTimes = {}, prevSnap = null;
  var stat = {click:0, fetch:0, fail:0, slow:0, error:0, warn:0, noresp:0, flip:0};
  var LV = {click:'点击', state:'状态', net:'接口', warn:'可疑', error:'报错', check:'自检'};
  var $id = function(id){ return document.getElementById(id); };
  var panel = $id('fdbg'), fabWrap = $id('fdbgFab'), fabBtn = $id('fdbgToggle'), box = $id('fdbgList');
  var showFab = /(?:^|[?&])dbg=1(?:&|$)/.test(location.search);
  var bar = panel.querySelector('.fbar'), dot = $id('fdbgDot');
  var rawFetch = window.fetch.bind(window);
  var rawErr = console.error.bind(console);

  function pad(n, w){ return String(n).padStart(w || 2, '0'); }
  function hh(d){ return pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds())+'.'+pad(d.getMilliseconds(),3); }
  function stamp(){ var d=new Date(); return d.getFullYear()+pad(d.getMonth()+1)+pad(d.getDate())+'-'+pad(d.getHours())+pad(d.getMinutes())+pad(d.getSeconds()); }
  function fmt(v){ return (v === undefined || v === null || v === '') ? '空' : String(v); }
  function get(k, dflt){ try{ var v = localStorage.getItem(k); return v === null ? dflt : v; }catch(e){ return dflt; } }
  function set(k, v){ try{ localStorage.setItem(k, v); }catch(e){} }
  function ver(){ try{ return VER; }catch(e){ return '?'; } }
  function short(u){ return String(u).replace(/[?&]t=\d+/g,'').slice(0,110); }
  function curBoard(){
    /* 点击后「有没有反应」靠这组信号判断：导航选中态、页签选中态、当前板块、弹层。
       故意不看整页文字 —— 状态轮询每秒重画，会把时间列的变化误当成点击生效。 */
    var a = [];
    document.querySelectorAll('.nav-i.on, .nav-i[aria-current="page"], .nav-i.active, .ftab.on, .dtab.on, [aria-selected="true"], [aria-current="page"]')
      .forEach(function(x){ a.push(x.id || (x.textContent || '').replace(/\s+/g,' ').trim().slice(0,10)); });
    var p = document.querySelector('.panel:not([hidden])');
    return a.join('|') + '/' + (p ? p.id : '?');
  }
  function visPanels(){
    return Array.prototype.map.call(document.querySelectorAll('.panel'), function(p){ return p.hidden ? '' : p.id; }).filter(Boolean).join(',');
  }
  function overlaySig(){
    return ['.dlg:not([hidden])', '.ndlg:not([hidden])', '.qdrawer.open', '.qs:not([data-state="idle"])']
      .map(function(s){ return document.querySelectorAll(s).length; }).join('/');
  }
  function snap(){
    /* 状态日志只看业务状态。选中态那些拼起来的信号交给 curBoard() 判断点击有没有反应，
       不在这里重复打一条。 */
    var s = {};
    try{ s.mode = MODE; }catch(e){ s.mode = '?'; }
    try{ s.tab = dTab; }catch(e){ s.tab = '?'; }
    try{ s.stale = !!LIVE_STALE; }catch(e){ s.stale = false; }
    try{
      var st = (V && V.s) || {};
      s.running = !!st.running; s.paused = !!st.paused; s.login = !!st.needs_login;
      s.alert = String(st.alert || '').slice(0,60); s.skip = !!st.skip;
    }catch(e){}
    return s;
  }

  /* ---------- 存取 ---------- */
  try{
    var raw = get(KEY, '');
    if (raw){ var a = JSON.parse(raw); if (Array.isArray(a)) recs = a.slice(-MAX); }
    if (get(KEY_ON,'1') === '0') on = false;
    seq = recs.length ? recs[recs.length-1].i : 0;
  }catch(e){ recs = []; }
  function save(){
    if (saveTimer) return;
    saveTimer = setTimeout(function(){
      saveTimer = null;
      set(KEY, JSON.stringify(recs.slice(-MAX)));
    }, 600);
  }
  function badge(){
    if (!dot) return;
    dot.textContent = unread > 99 ? '99+' : String(unread);
    dot.classList.toggle('show', unread > 0 && panel.hidden);
  }
  function meta(){
    var m = $id('fdbgMeta'); if (!m) return;
    m.textContent = 'v'+ver()+' · '+snap().mode+' · '+(paused ? '已暂停' : (on ? '记录中' : '已关闭'));
  }
  function statText(){
    var e = $id('fdbgStat'); if (!e) return;
    e.textContent = '静默轮询 '+quietCount+' · 失败 '+stat.fail+' · 慢 '+stat.slow+' · 报错 '+stat.error+' · 无响应 '+stat.noresp;
  }
  function push(lv, msg, data){
    if (!on || paused) return;
    try{
      var r = {i:++seq, t:Date.now(), h:hh(new Date()), lv:lv, m:String(msg), d:data || null};
      recs.push(r);
      if (recs.length > MAX) recs.splice(0, recs.length - MAX);
      if (lv === 'error') stat.error++;
      if (lv === 'warn') stat.warn++;
      save();
      if (panel.hidden && lv === 'error') unread++;
      badge();
      scheduleRender();
    }catch(e){ /* 日志自己不能把页面搞崩 */ }
  }
  function matches(r){
    if (filter !== 'all' && r.lv !== filter) return false;
    if (!query) return true;
    var extra = '';
    try{ extra = r.d ? JSON.stringify(r.d) : ''; }catch(e){}
    return (r.m + ' ' + extra).toLowerCase().indexOf(query) >= 0;
  }
  function render(){
    if (panel.hidden) { badge(); return; }
    var stick = box.scrollHeight - box.scrollTop - box.clientHeight < 50;
    var list = recs.filter(matches), show = list.slice(-300);
    var frag = document.createDocumentFragment();
    if (!show.length){
      var empty = document.createElement('div'); empty.className = 'fempty';
      empty.textContent = query || filter !== 'all' ? '没有匹配的记录' : '还没有记录 · 随便点几个按钮试试';
      frag.appendChild(empty);
    }
    show.forEach(function(r){
      var row = document.createElement('div');
      row.className = 'fr' + (r.d ? ' detail' : '');
      row.dataset.lv = r.lv; row.dataset.i = r.i;
      var t = document.createElement('span'); t.className = 'ft'; t.textContent = r.h;
      var l = document.createElement('span'); l.className = 'fl'; l.textContent = LV[r.lv] || r.lv;
      var m = document.createElement('span'); m.className = 'fm'; m.textContent = r.m;
      row.appendChild(t); row.appendChild(l); row.appendChild(m);
      frag.appendChild(row);
    });
    box.replaceChildren(frag);
    if (stick) box.scrollTop = box.scrollHeight;
    $id('fdbgCount').textContent = recs.length + ' 条' + (list.length !== recs.length ? '（显示 '+show.length+'）' : '');
    statText(); meta();
  }
  function scheduleRender(){
    if (panel.hidden) { badge(); return; }
    if (renderTimer) return;
    renderTimer = setTimeout(function(){ renderTimer = null; render(); }, 80);
  }
  function flash(msg){
    var e = $id('fdbgStat'); if (!e) return;
    e.textContent = msg;
    setTimeout(statText, 1800);
  }

  /* ---------- 面板操作 ---------- */
  function setOpen(v){
    panel.hidden = !v;
    /* 仅在 URL 带 ?dbg=1 时才在右下角展示悬浮入口；普通模式下始终隐藏 fab，避免干扰普通用户 */
    if (fabWrap){
      fabWrap.hidden = !showFab;
      fabWrap.classList.toggle('hide', v || !showFab);
    }
    if (fabBtn) fabBtn.classList.toggle('on', v);
    if (v){ unread = 0; badge(); render(); }
    else meta();
    set(KEY_OPEN, v ? '1' : '0');
  }
  function setFilter(f){
    filter = f;
    bar.parentNode.querySelectorAll('.ftab').forEach(function(b){ b.classList.toggle('on', b.dataset.f === f); });
    render();
  }
  function text(){
    var head = '挂机台 · 前端运行日志\n导出：'+new Date().toLocaleString('zh-CN')+
      '\n前端版本：'+ver()+' · 模式：'+snap().mode+'\nURL：'+location.href+
      '\nUA：'+navigator.userAgent+'\n共 '+recs.length+' 条 · 统计 '+JSON.stringify(stat)+
      '\n'+'-'.repeat(64)+'\n';
    return head + recs.map(function(r){
      var extra = '';
      try{ extra = r.d ? '\n    '+JSON.stringify(r.d) : ''; }catch(e){}
      return '['+r.h+'] ['+(LV[r.lv]||r.lv)+'] '+r.m+extra;
    }).join('\n');
  }
  function legacyCopy(t){
    var ta = document.createElement('textarea');
    ta.value = t; ta.style.cssText = 'position:fixed;left:-9999px;top:0';
    document.body.appendChild(ta); ta.select();
    var ok = false;
    try{ ok = document.execCommand('copy'); }catch(e){}
    ta.remove();
    flash(ok ? '已复制 '+recs.length+' 条' : '复制不了，点「导出」存文件');
  }
  function copy(){
    var t = text();
    if (navigator.clipboard && navigator.clipboard.writeText){
      navigator.clipboard.writeText(t).then(
        function(){ flash('已复制 '+recs.length+' 条'); },
        function(){ legacyCopy(t); }
      );
    } else legacyCopy(t);
  }
  function exportFile(){
    try{
      var blob = new Blob([text()], {type:'text/plain;charset=utf-8'});
      var a = document.createElement('a');
      var url = URL.createObjectURL(blob);
      a.href = url; a.download = '前端日志-'+stamp()+'.txt';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function(){ URL.revokeObjectURL(url); }, 3000);
      flash('已导出 '+recs.length+' 条');
    }catch(e){ flash('导出失败：'+e.message); }
  }
  function clear(){
    recs = []; seq = 0; unread = 0; prevSnap = null; flipTimes = {}; set(KEY, '[]');
    badge(); render(); flash('已清空（累计统计保留）');
  }

  /* ---------- 自检：把「看得见的疑点」直接列出来 ---------- */
  function check(){
    setFilter('check');
    push('check','自检开始 · 前端 v'+ver()+' · 模式 '+snap().mode+' · '+navigator.userAgent.slice(0,90), null);
    rawFetch('/version?t='+Date.now(), {cache:'no-store'}).then(function(r){ return r.json(); }).then(function(j){
      var be = (j && (j.version || j.v)) || '?';
      if (be !== ver()) push('warn','前后端版本不一致：前端 v'+ver()+' / 后端 v'+be+'（后端是旧进程，重启刷课程序即可）', {front:ver(), back:be});
      else push('check','前后端版本一致 v'+ver(), null);
    }).catch(function(e){ push('check','读不到后端版本：离线打开就是正常的', {err:String(e)}); });
    var seen = {}, dups = [];
    document.querySelectorAll('[id]').forEach(function(el){
      if (seen[el.id]) dups.push(el.id); else seen[el.id] = 1;
    });
    if (dups.length) push('error','页面有重复 id（getElementById 会拿错元素）：'+dups.join(', '), {ids:dups});
    else push('check','id 无重复', null);
    var vis = document.querySelectorAll('.panel:not([hidden])');
    if (vis.length > 1) push('warn','同时有 '+vis.length+' 个板块可见', {ids:Array.prototype.map.call(vis,function(p){return p.id;})});
    else push('check','当前板块：'+(vis.length ? vis[0].id : '无'), null);
    var noresp = recs.filter(function(r){ return r.m.indexOf('界面没反应') >= 0; });
    if (noresp.length) push('warn','有 '+noresp.length+' 次点击后界面没反应：'+noresp.slice(-5).map(function(r){return r.m.replace('点击后 1.2 秒界面没反应 · ','');}).join(' / '), {count:noresp.length});
    var slow = recs.filter(function(r){ return r.m.indexOf('接口慢') >= 0; });
    if (slow.length) push('check','慢接口 '+slow.length+' 次，最近：'+slow.slice(-3).map(function(r){return r.m;}).join(' / '), null);
    var g404 = recs.filter(function(r){
      return r.lv === 'error' && r.m.indexOf('404') >= 0 && r.m.indexOf('/grades/') >= 0;
    });
    if (g404.length) push('warn','成绩接口 404 共 '+g404.length+' 次：看板服务是旧进程，不认识 /grades/*，重启刷课程序后恢复',
      {count:g404.length, fix:'退出旧的 launcher 进程，再双击「一键刷课」'});
    push('check','累计 · 点击 '+stat.click+' / 接口 '+stat.fetch+' / 失败 '+stat.fail+' / 慢 '+stat.slow+' / 报错 '+stat.error+' / 无响应 '+stat.noresp+' / 状态抖动 '+stat.flip, Object.assign({}, stat));
    push('check','自检结束 · 有红/橙条目就说明抓到问题了', null);
  }

  /* ---------- 采集：点击 ---------- */
  function describe(el){
    /* 导航按钮里带徽标数字（"日志 30"），别把数字当按钮名；
       输入框只记占位名，不记 value —— 设置里有推送密钥。 */
    var lbl = el.querySelector('.lbl');
    var isInput = el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA';
    var raw = lbl ? lbl.textContent
      : isInput ? (el.getAttribute('placeholder') || el.getAttribute('aria-label') || el.name || '')
      : (el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || '');
    var txt = raw.replace(/\s+/g,' ').trim().replace(/\s+\d{1,4}$/,'').slice(0,28);
    return '点击 ' + (txt || el.tagName.toLowerCase()) + (el.id ? ' [#'+el.id+']' : '');
  }
  function watchClick(label, before){
    setTimeout(function(){
      var after = {net:netSeq, toast:toastSeq, board:curBoard(), panels:visPanels(),
                   overlay:overlaySig(), hash:location.hash || ''};
      var changed = after.net > before.net || after.toast > before.toast ||
                    after.board !== before.board || after.panels !== before.panels ||
                    after.overlay !== before.overlay || after.hash !== before.hash;
      if (!changed){
        stat.noresp++;
        push('warn','点击后 1.2 秒界面没反应 · '+label,
          {before:before, after:after, hint:'按钮可能没绑事件、动作被静默吞掉，或只是切换了没被计入的信号'});
      }
    }, 1200);
  }
  document.addEventListener('click', function(e){
    if (!on || paused) return;
    var t = e.target;
    if (!(t instanceof Element) || t.closest('#fdbg, #fdbgFab')) return;
    var el = t.closest('button, a, [role="button"], input, select, label, .nav-i, .qmini');
    if (!el) return;
    var label = describe(el);
    stat.click++;
    push('click', label, {
      tag:el.tagName.toLowerCase(), id:el.id || '', cls:String(el.className || '').slice(0,80),
      trusted:!!e.isTrusted, disabled:!!el.disabled, hash:location.hash || '',
      board:curBoard(), x:e.clientX, y:e.clientY, text:(el.innerText||'').replace(/\s+/g,' ').trim().slice(0,40)
    });
    if (!el.disabled && (el.tagName === 'BUTTON' || el.tagName === 'A' || el.getAttribute('role') === 'button')){
      watchClick(label, {net:netSeq, toast:toastSeq, board:curBoard(), panels:visPanels(),
                         overlay:overlaySig(), hash:location.hash || ''});
    }
    /* 连续快点两个页签时，900ms 一轮的状态采样会漏掉中间那一次，补两拍 */
    setTimeout(tickSnap, 80);
    setTimeout(tickSnap, 450);
  }, true);
  var toastEl = $id('toast');
  if (toastEl && window.MutationObserver){
    new MutationObserver(function(){ toastSeq++; }).observe(toastEl,
      {childList:true, characterData:true, subtree:true, attributes:true});
  }

  /* ---------- 采集：接口 ---------- */
  var POLL = /\/status\.json|\/tasks\.json|\/courses\.json|\/memory\.json|\/course_progress|\/progress\.json|\/notify(\?|$)|\/version|\/grades\/stats|\/course_names|\/discuss\/(state|progress|runs)|\/cleanup\/scan/;
  window.fetch = function(input, init){
    var url = (typeof input === 'string') ? input : ((input && input.url) || String(input));
    var method = String((init && init.method) || (input && typeof input === 'object' && input.method) || 'GET').toUpperCase();
    var t0 = Date.now();
    netSeq++; stat.fetch++;
    var p;
    try{ p = rawFetch.apply(window, arguments); }
    catch(e){
      stat.fail++;
      push('error','fetch 直接抛错 '+method+' '+short(url), {url:url, method:method, err:String(e)});
      throw e;
    }
    return p.then(function(r){
      var ms = Date.now() - t0, code = r ? r.status : '?';
      if (!r || !r.ok){
        stat.fail++;
        push('error','接口失败 '+code+' '+method+' '+short(url)+' · '+ms+'ms', {url:url, method:method, status:code, ms:ms});
      } else if (ms > 1500){
        stat.slow++;
        push('warn','接口慢 '+method+' '+short(url)+' · '+ms+'ms', {url:url, method:method, ms:ms});
      } else if (method === 'GET' && POLL.test(url) && !verbose){
        quietCount++;
      } else {
        push('net',method+' '+code+' '+short(url)+' · '+ms+'ms', {url:url, method:method, status:code, ms:ms});
      }
      return r;
    }, function(e){
      var ms = Date.now() - t0, aborted = e && e.name === 'AbortError';
      stat.fail++;
      push(aborted ? 'warn' : 'error', (aborted ? '接口超时被取消 ' : '接口没送出去 ')+method+' '+short(url)+' · '+ms+'ms',
        {url:url, method:method, ms:ms, err:String(e)});
      throw e;
    });
  };

  /* ---------- 采集：JS 异常 ---------- */
  window.addEventListener('error', function(e){
    push('error','JS 异常：'+(e.message || (e.target && e.target.src) || '未知错误'), {
      file:e.filename || '', line:e.lineno || 0, col:e.colno || 0,
      target:e.target && e.target.tagName, stack:String((e.error && e.error.stack) || '').slice(0,600)
    });
  }, true);
  window.addEventListener('unhandledrejection', function(e){
    var r = e.reason;
    push('error','未处理的 Promise 拒绝：'+String((r && r.message) || r || '未知'),
      {stack:String((r && r.stack) || '').slice(0,600)});
  });
  console.error = function(){
    var parts = Array.prototype.map.call(arguments, function(a){
      try{ return typeof a === 'object' ? JSON.stringify(a).slice(0,300) : String(a); }catch(e){ return String(a); }
    });
    push('error','console.error: '+parts.join(' ').slice(0,400), null);
    return rawErr.apply(console, arguments);
  };

  /* ---------- 采集：状态变化（不侵入业务函数，定时 + 点击后补拍比对快照） ---------- */
  function tickSnap(){
    if (!on || paused) return;
    var s = snap();
    if (!prevSnap){
      push('state','页面初始状态 · '+fmt(s.mode)+' · tab='+fmt(s.tab)+' · running='+fmt(s.running), s);
      prevSnap = s; return;
    }
    Object.keys(s).forEach(function(k){
      if (String(prevSnap[k]) === String(s[k])) return;
      push('state',k+'：'+fmt(prevSnap[k])+' → '+fmt(s[k]), {field:k, from:prevSnap[k], to:s[k]});
      var arr = (flipTimes[k] || []).filter(function(t){ return Date.now() - t < 10000; });
      arr.push(Date.now()); flipTimes[k] = arr;
      if (arr.length >= 4){
        stat.flip++;
        push('warn','状态来回跳：'+k+' 在 10 秒内变了 '+arr.length+' 次', {field:k, times:arr.length});
        flipTimes[k] = [];
      }
    });
    prevSnap = s;
  }
  setInterval(tickSnap, 900);

  /* ---------- 面板事件 ---------- */
  fabBtn.addEventListener('click', function(){ setOpen(panel.hidden); });
  $id('fdbgClose').addEventListener('click', function(){ setOpen(false); });
  var pageBtn = $id('btnFdbg');
  if (pageBtn) pageBtn.addEventListener('click', function(){ setOpen(true); });
  $id('fdbgPause').addEventListener('click', function(){
    paused = !paused;
    this.textContent = paused ? '继续记录' : '暂停记录';
    this.classList.toggle('on', paused);
    meta(); flash(paused ? '已暂停记录' : '继续记录');
  });
  $id('fdbgCheck').addEventListener('click', check);
  $id('fdbgCopy').addEventListener('click', copy);
  $id('fdbgSave').addEventListener('click', exportFile);
  $id('fdbgClear').addEventListener('click', clear);
  panel.querySelectorAll('.fbar').forEach(function(b){
    b.addEventListener('click', function(e){
      var t = e.target.closest('.ftab'); if (t) setFilter(t.dataset.f);
    });
  });
  $id('fdbgSearch').addEventListener('input', function(){
    query = this.value.trim().toLowerCase(); render();
  });
  box.addEventListener('click', function(e){
    var row = e.target.closest('.fr.detail'); if (!row) return;
    var next = row.nextElementSibling;
    if (next && next.classList.contains('fmore')){ next.remove(); return; }
    var r = null;
    for (var i = recs.length - 1; i >= 0; i--){ if (String(recs[i].i) === row.dataset.i){ r = recs[i]; break; } }
    if (!r || !r.d) return;
    var d = document.createElement('div'); d.className = 'fmore';
    try{ d.textContent = JSON.stringify(r.d, null, 2); }catch(err){ d.textContent = String(r.d); }
    row.after(d);
  });
  addEventListener('keydown', function(e){
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && String(e.key).toLowerCase() === 'l'){
      e.preventDefault(); setOpen(panel.hidden);
    }
  });

  /* ---------- 对外 API + 启动 ---------- */
  window.FLOG = {
    push:push, open:function(){ setOpen(true); }, close:function(){ setOpen(false); },
    check:check, text:text, clear:clear, stat:function(){ return Object.assign({}, stat); },
    verbose:function(v){ verbose = v === undefined ? !verbose : !!v; return verbose; },
    records:function(){ return recs.slice(); },
    enable:function(v){ on = v === undefined ? !on : !!v; set(KEY_ON, on ? '1' : '0'); meta(); return on; }
  };
  if (fabWrap) fabWrap.hidden = !showFab;
  badge(); meta(); statText();
  push('state','日志已启动 · 记录点击 / 状态 / 接口 / 报错，刷新不丢', {max:MAX, ver:ver()});
  if (showFab || get(KEY_OPEN,'0') === '1') setOpen(true);
})();
