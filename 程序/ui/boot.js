/* ---------- 启动：能连上驱动就是实盘，连不上就是演示 ---------- */
(async () => {
  let ok = false;
  try{
    const r = await fetch('/status.json?t=' + Date.now(), {cache:'no-store'});
    ok = r.ok;
  }catch(e){}
  MODE = ok ? 'live' : 'demo';
  scnsRow.hidden = ok;
  if (ok){
    liveLoop();
  } else {
    applyDemo('chaoxing');
  }
  /* 书签直达各板块：实盘模式不走 applyDemo，统一在这里按 hash 切换 */
  const want = (location.hash || '').slice(1);
  if (['courses','logs','discuss','quiz','grades','hw','academic','notify','pref','feedback'].includes(want)){
    setDT(want);
  }
  /* 没进作业板块也要把侧栏那个「24 小时内」的红点算出来 —— 不然得点进去才知道 */
  setTimeout(()=>document.dispatchEvent(new CustomEvent('hw:open')), 1500);
})();

/* ---------- 打开页面后把浏览器窗口撑到能完整放下界面 ----------
   浏览器不允许普通标签页自己 resizeTo（只有 window.open 出来的才给），
   所以请后端通过 CDP 改真实窗口尺寸。只在窗口比目标小时才动，
   你把窗口拖大了不会被压回去；全屏/最大化也不碰（serve.fit_board_window 里有判断）。
   每次加载都检查一次 —— 拖小了再刷新就又撑回来。 */
setTimeout(()=>{
  try{
    const availW = (screen && screen.availWidth) || 1440;
    const availH = (screen && screen.availHeight) || 900;
    /* 界面 max-width 1560、三列布局要 1360 才不挤；同时不许超出屏幕（小屏老笔记本） */
    const W = Math.min(availW, Math.max(900, Math.min(1560, availW - 30)));
    const H = Math.min(availH, Math.max(640, Math.min(1000, availH - 70)));
    /* 差 40px 以内算“已经够大”，别为几十像素来回折腾窗口 */
    if (window.outerWidth >= W - 40 && window.outerHeight >= H - 40) return;
    fetch('/fit-window?w=' + W + '&h=' + H, {cache:'no-store'})
      .then(r => r.json())
      .then(d => { if (d && d.changed && window.FLOG) window.FLOG.push('state', '[窗口] ' + d.msg); })
      .catch(()=>{});
  }catch(e){}
}, 1000);

/* ===== 排版收口：单行截断的文本自动补全文提示（2026-11-14）=====
   只监听 childList，不监听 attributes —— 改 title 不会再触发自己。
   已有 title 的元素不覆盖（课程列表 .cn 用的是全名，不是缩略名）。 */
const ELLIPSIS_SEL = '.cn,.fk-c,.pill .tt,.he-item span:last-child,.drows .row .t1,'
  + '.drows .row .tval,.drows.log .row .tt,.qs-h .qstat,.dpRow-l1 b,.dpRun-l1 b,'
  + '.gc-l1 b,.gi .n,.hw-n .nm,.hw-meta,#hwHeroT .u,.dlg-list li .on,#toast,'
  + '#fdbg .fmeta,.qd-list li .qd-name,.dpRun-ans,#bTime,#bSt';
function syncEllipsisTitles(){
  let list = [];
  try { list = document.querySelectorAll(ELLIPSIS_SEL); } catch(_) { return; }
  list.forEach(el => {
    if (el.dataset.titleFull) return;
    const t = (el.textContent || '').trim();
    if (!t) return;
    /* 隐藏板块宽高是 0，量不出是否截断；长文本一律补，切过去时立刻就有全文。
       没截断的元素多一个同文 tooltip，比漏掉强 */
    const cut = el.scrollWidth > el.clientWidth + 1
      || el.classList.contains('dpRun-ans') || t.length > 12;
    /* 内容换了就跟着换，别留着上一次的旧 title */
    if (cut && el.getAttribute('title') !== t) el.setAttribute('title', t);
  });
}
let _ellipsisTimer = 0;
new MutationObserver(() => {
  clearTimeout(_ellipsisTimer);
  _ellipsisTimer = setTimeout(syncEllipsisTitles, 120);
}).observe(document.body, {childList:true, subtree:true});
/* 切板块是 hidden 属性变化，不算 childList，observer 看不见：点击后主动补一次。
   数据晚到或只改文本的场景另用定时兜底 */
document.addEventListener('click', () => { setTimeout(syncEllipsisTitles, 150); }, true);
setInterval(syncEllipsisTitles, 2000);
syncEllipsisTitles();

/* 刷课任务树：向下滚时顶部收成小标题，列表因此变高；向上滚回顶部再展开。
   状态轮询会重建任务树、把 scrollTop 归零，所以以滚轮方向为准，
   只在「用户正在滚」时才用 scrollTop 判断回顶，免得被重建抖掉。 */
(()=>{
  const list = document.querySelector('#dList'), sec = document.querySelector('#p-work');
  if (!list || !sec) return;
  let userScrolling = false, idleTimer = 0;
  const setCompact = on => sec.classList.toggle('compact', on);
  list.addEventListener('wheel', e=>{
    if (!e.deltaY) return;
    if (e.deltaY > 0 && list.scrollHeight <= list.clientHeight + 8) return;
    userScrolling = true;
    clearTimeout(idleTimer);
    idleTimer = setTimeout(()=>{ userScrolling = false; }, 500);
    setCompact(e.deltaY > 0);
  }, {passive:true});
  list.addEventListener('scroll', ()=>{
    if (userScrolling && list.scrollTop <= 12) setCompact(false);
  }, {passive:true});
})();

