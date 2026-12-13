const $ = s => document.querySelector(s);
/* 首屏入场动画只在开头 1.2 秒内挂 body[data-boot]，之后摘掉，
   免得每 3 秒的状态轮询重建列表时又闪一遍 */
setTimeout(()=>document.body.removeAttribute('data-boot'),1200);

/* ═══════════════════════════════════════════════════════════════
   模式开关：本文件一身两职——
   · 通过 http://127.0.0.1:8787/ 打开（驱动服务） = 实盘模式
     读 /status.json /tasks.json /courses.json /memory.json，
     按钮走 /control?cmd=start|pause|resume|stop
   · 从文件直接打开（file://）或读到不到状态 = 演示模式
     用 DEMOS 假数据 + 情节按钮，供看版式
   一个页面两种命，共用同一套渲染函数。
   ═══════════════════════════════════════════════════════════════ */
let MODE = 'demo';            // 'demo' | 'live'
let LIVE_STALE = false;       // 实盘：状态 15 秒没换新 = 驱动不上报了
let LIVE_LAST = null;         // 最后一次读到的状态（stale 时靠它继续显示，别把界面刷成一片「—」）
let _staleCount = 0;          // 连续拿不到状态的起始时刻（0=没有失败的轮次）
/* 驱动不上报 ≠ 连接中断。用户按了「停止」，status.json 就再也不会更新，
   这时必须显示「已停止」并且「开始刷课」要能点 —— 否则等于把人锁死在面板外面。
   只有「上一次状态说还在跑、但已经不刷新了」才是真掉线。 */
function liveDead(){ return MODE === 'live' && LIVE_STALE; }
function liveStopped(){ return liveDead() && (!LIVE_LAST || !LIVE_LAST.running); }
const ADAPTER = {             // 真实 adapter 字段 → 平台卡键名
  'chaoxing.com': 'chaoxing',
  'uooc.net.cn': 'uooc',
  'yuketang': 'yuketang',
  'yuketang.cn': 'yuketang',
  'yuketang.com': 'yuketang'
};
const liveData = {            // 实盘补充数据（课程名册 + 记忆进度 + 手工登记的课名）
  courses: null, coursesAt: 0,
  tasks: null, tasksAt: 0,      // 任务表缓存（3 秒一拉，别每秒整份重拉）
  memory: null, memoryAt: 0,
  progress: null                // 学习通「任务点进度」（服务端缓存，10 分钟一刷）
};
const scnsRow = $('#scns');

/* ------------------------------------------------------------
   平台注册表：一套界面适配所有平台
   （真实接入时由驱动 /platforms 下发，字段对齐 platforms.describe()）
   ------------------------------------------------------------ */
const PLATS = {
  uooc:      {name:'优课',   color:'#2f81f7', rate:2.0, icon:'video'},
  chaoxing:  {name:'学习通', color:'#39c5cf', rate:1.5, icon:'star'},
  zhihuishu: {name:'智慧树', color:'#d29922', rate:1.0, icon:'tree',  planned:true},
  yuketang:  {name:'雨课堂', color:'#db61a2', rate:1.5, icon:'drop'}
};
/* 图标：官方 lucide（github.com/lucide-icons/lucide，ISC 许可）的 24×24 线描，
   只抄 path、外壳仍走我们的 svgOf（1.7 描边）。此前为手描近似版，逐个换成官方版本；
   键名不动（video/star/tree/drop/book/done/prog/pend/x/next），新增 login/refresh。 */
const ICONS = {
  video:  '<path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/>',
  star:   '<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z"/>',
  tree:   '<path d="M8 19a4 4 0 0 1-2.24-7.32A3.5 3.5 0 0 1 9 6.03V6a3 3 0 1 1 6 0v.04a3.5 3.5 0 0 1 3.24 5.65A4 4 0 0 1 16 19Z"/><path d="M12 19v3"/>',
  drop:   '<path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/>',
  book:   '<path d="M12 5v16"/><path d="M20.001 19A2 2 0 0022 17V5a2 2 0 00-1.999-2L16 3.002A5 5 0 0012 5a5 5 0 00-4-2H4a2 2 0 00-2 2v12a2 2 0 001.999 2H8a5 5 0 014 2 5 5 0 014-2z"/>',
  done:   '<path d="M20 6 9 17l-5-5"/>',
  prog:   '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  pend:   '<circle cx="12" cy="12" r="10"/>',
  x:      '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  next:   '<path d="m9 18 6-6-6-6"/>',
  login:  '<path d="m10 17 5-5-5-5"/><path d="M15 12H3"/><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/>',
  refresh:'<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  alert:  '<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>'
};
const svgOf = (k,size)=>'<svg width="'+(size||16)+'" height="'+(size||16)+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+(ICONS[k]||ICONS.pend)+'</svg>';

/* 课程库：真实接入时来自 courses.json + memory.json 汇总 */
const COURSES = [
  {plat:'chaoxing', name:'2026-2027-1 中华民族共同体概论', teacher:'陈博言', done:31, total:40, st:'paused',  upd:'10-22'},
  {plat:'chaoxing', name:'毛概',                          teacher:'颜善俊', done:9,  total:36, st:'pending', upd:'还没开始'},
  {plat:'chaoxing', name:'形势与政策20260901',             teacher:'丁黎',   done:12, total:12, st:'done',    upd:'10-20 完成'},
  {plat:'chaoxing', name:'基础生物化学',                   teacher:'黄宏霞', done:0,  total:28, st:'pending', upd:'还没开始'},
  {plat:'chaoxing', name:'国家安全教育2025-2026（二）',     teacher:'郑敏慧', done:9,  total:14, st:'pending', upd:'10-18'},
  {plat:'uooc',     name:'计算机网络',                     teacher:'—',      done:54, total:61, st:'paused',  upd:'10-22'},
  {plat:'uooc',     name:'Python 程序设计',                teacher:'—',      done:3,  total:26, st:'pending', upd:'10-21'},
  {plat:'zhihuishu',name:'大学生心理健康',                 teacher:'—',      done:0,  total:0,  st:'pending', upd:'未接入'}
];
const STATE_W = {running:'播放中', done:'已完成', pending:'待刷', paused:'已暂停', failed:'失败'};
const RUNNING_COURSE = {chaoxing:'2026-2027-1 中华民族共同体概论', uooc:'计算机网络'};

/* 两套演示数据：字段名 = 真实 status.json（驱动端换数据源即是真面板） */
const DEMOS = {
  chaoxing: {
    plat:'chaoxing',
    s:{
      running:true, paused:false, needs_login:false, pid:2237, os:'macos',
      tab_url:'https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=265454404',
      rate_target:1.5,
      last_action:'12.1 已完成确认 · 排队切到 12.2',
      session:{elapsed_sec:1164, videos_done:9, switched:11},
      video:{exists:true, paused:false, ended:false, t:963, d:1802, rate:1.5},
      quiz:{active:false, kind:null},
      course:{current_chapter:12, chapters_total:16, chapters_left:4, sections_done:7,
        sections_total:9, overall_pct:78, current_section:'12.2 Thread类与线程的创建',
        current_chapter_title:'泛型与集合框架'},
      ts_str:'2026-10-23 15:07:15',
      tasks:[
        {name:'12.1 Java多线程机制', state:'done'},
        {name:'12.2 Thread类与线程的创建', state:'in_progress'},
        {name:'12.3 第12章测验', state:'manual', reason:'测验/作业,需要人工处理'},
        {name:'12.4 泛型', state:'pending'},
        {name:'13.1 Collection接口与List集合', state:'pending'},
        {name:'13.2 堆栈、队列、Set和Map集合', state:'pending'},
        {name:'13.3 第13章测验', state:'pending'}
      ],
      events:[
        {t:'15:07:02', a:'12.1 Java多线程机制 · 已完成确认'},
        {t:'15:06:31', a:'弹题出现 · 自动选择答案并提交'},
        {t:'15:04:58', a:'暂停检测 · 已自动恢复播放 (1.5x)'},
        {t:'15:01:10', a:'12.1 JDBC与数据库的连接 · 已播完'},
        {t:'14:58:46', a:'系统休眠防护已开启 (caffeinate)'},
        {t:'14:46:13', a:'连接 Edge 成功 · 识别平台「学习通」'}
      ]
    }
  },
  uooc: {
    plat:'uooc',
    s:{
      running:true, paused:false, needs_login:false, pid:1188, os:'macos',
      tab_url:'https://www.uooc.net.cn/learning/course/...',
      rate_target:2.0,
      last_action:'6.2 文件传送协议 · 播完切到 6.3',
      session:{elapsed_sec:742, videos_done:2, switched:2},
      video:{exists:true, paused:false, ended:false, t:511, d:1420, rate:2.0},
      quiz:{active:true, kind:'answer'},
      course:{current_chapter:6, chapters_total:8, chapters_left:2, sections_done:5,
        sections_total:7, overall_pct:88, current_section:'6.3 简单网络管理协议SNMP',
        current_chapter_title:'网络安全'},
      ts_str:'2026-10-23 15:09:40',
      tasks:[
        {name:'5.2 用户数据报协议UDP', state:'done'},
        {name:'5.3 传输控制协议TCP概述', state:'done'},
        {name:'6.1 域名系统DNS', state:'done'},
        {name:'6.2 文件传送协议', state:'done'},
        {name:'6.3 简单网络管理协议SNMP', state:'in_progress'},
        {name:'6.4 第6章测验', state:'manual', reason:'测验/作业,需要人工处理'},
        {name:'7.1 网络安全概述', state:'pending'}
      ],
      events:[
        {t:'15:08:12', a:'6.2 文件传送协议 · 已完成确认 (2x)'},
        {t:'15:07:05', a:'弹题出现 · 正在自动显示答案'},
        {t:'15:02:44', a:'6.1 域名系统DNS · 切节完成'},
        {t:'14:57:30', a:'倍速菜单点击「2倍」成功'},
        {t:'14:56:12', a:'连接 Edge 成功 · 识别平台「优课」'}
      ]
    }
  }
};

/* ----------
   情节（演示用）：真实生活里不总是一帆风顺，把三种典型状况都演出来——
   normal  一切正常（上面两套演示数据）
   login   登录过期：驱动停住等你，界面要清楚说"等你登录"
   fail    某几节页面打不开：自动跳过并继续，界面要报告"跳过了几节"
   切情节时从干净的底稿重建数据，来回切不串味。
   ---------- */
const SCENES = [
  {id:'normal', w:'正常'},
  {id:'login',  w:'需登录'},
  {id:'fail',   w:'页面打不开'}
];
const BASE = JSON.parse(JSON.stringify(DEMOS));

function buildView(k, scene){
  const S = JSON.parse(JSON.stringify(BASE[k]));
  const s = S.s;

  if (scene === 'login'){
    s.running = false; s.paused = false; s.needs_login = true;
    s.video = { exists:false };
    s.quiz = { active:false, kind:null };
    s.last_action = '登录过期 · 驱动已停在这里等你';
    s.ts_str = '2026-10-23 15:18:02';
    s.tasks = (s.tasks||[]).map(t =>
      t.state==='in_progress' ? {name:t.name, state:'pending'} : t);
    s.events = [
      {t:'15:17:40', a:'节页面跳到了登录页 · 判定为登录过期'},
      {t:'15:17:40', a:'已停止切节 · 等待登录，进度已记住'},
      {t:'15:02:44', a:'连接 Edge 成功 · 识别平台「'+PLATS[k].name+'」'}
    ];
  }

  if (scene === 'fail'){
    s.video = { exists:false };
    s.skip = 2;
    s.quiz = { active:false, kind:null };
    s.last_action = '2 节页面打不开 · 已自动跳过，继续后面的';
    s.ts_str = '2026-10-23 15:16:31';
    let failed = 0;
    s.tasks = (s.tasks||[]).map(t => {
      if (failed < 2 && (t.state==='in_progress' || t.state==='pending')){
        failed++;
        return {name:t.name, state:'failed', reason:'页面加载失败 · 已自动跳过'};
      }
      return t;
    });
    s.events = [
      {t:'15:16:31', a:'节页面 25 秒打不开 · 自动回退并跳过'},
      {t:'15:16:29', a:'重试 1 次仍打不开 · 标记跳过，继续排后面的'},
      {t:'15:16:05', a:'进入下一节 · 页面开始加载'}
    ];
  }
  return S;
}

/* ---------- 主题 ---------- */
const THEMES = ['dark','light','auto'];
let themePref = 'dark';
try{ themePref = localStorage.getItem('uop-theme') || 'dark'; }catch(e){}
const darkMQ = matchMedia ? matchMedia('(prefers-color-scheme: dark)') : {matches:true};
function applyTheme(t){
  themePref = THEMES.includes(t) ? t : 'dark';
  const eff = themePref==='auto' ? (darkMQ.matches?'dark':'light') : themePref;
  document.documentElement.dataset.theme = eff;
  try{ localStorage.setItem('uop-theme', themePref); }catch(e){}
}
applyTheme(themePref);
if (darkMQ.addEventListener) darkMQ.addEventListener('change',()=>applyTheme(themePref));
$('#themeBtn').onclick = ()=>applyTheme(THEMES[(THEMES.indexOf(themePref)+1)%THEMES.length]);

/* ---------- 工具 ---------- */
function fmt(sec){
  sec = Math.max(0, Math.round(sec||0));
  const m = Math.floor(sec/60), s = sec%60, h = Math.floor(m/60), mm = m%60;
  return (h?h+':':'') + String(h?mm:m).padStart(h?2:1,'0') + ':' + String(s).padStart(2,'0');
}
const shortName = n => (n||'').replace(/^\d+(\.\d+)*\s*/,'').slice(0,60) || n || '—';
const useful = n => { const x = shortName(n||''); return x.replace(/[\d.\s]/g,'').length>=2 ? x : ''; };
/* 预计完成：打样口径=平均一节约 15 分钟 ÷ 平台倍速；真实接入后按平台历史均值算 */
const AVG_SECTION_MIN = 15;
function predClock(minutes){
  return new Date(Date.now()+minutes*60000).toTimeString().slice(0,5);
}
/* 剩余时长口语化：59 分以内用分，往上“X 小时 Y 分”，避免“125 分”这种读着累的 */
function fmtLeft(min){
  min = Math.max(1, Math.round(min||0));
  if (min < 60) return '约 ' + min + ' 分';
  const h = Math.floor(min/60), mm = min%60;
  return '约 ' + h + ' 小时' + (mm ? ' ' + mm + ' 分' : '');
}
function logLevel(txt){
  if(/失败|错误|异常|超时/.test(txt)) return ' lv-err';
  if(/完成|成功|已播完|确认完成/.test(txt)) return ' lv-ok';
  if(/等待|确认|弹题|人工|提示/.test(txt)) return ' lv-warn';
  return '';
}

/* ---------- 提示框 ---------- */
let toastT = 0;
function toast(msg){
  const t = $('#toast');
  t.textContent = msg;
  t.style.opacity = '1';
  t.style.transform = 'translateX(-50%) translateY(0)';
  clearTimeout(toastT);
  toastT = setTimeout(()=>{ t.style.opacity='0'; t.style.transform='translateX(-50%) translateY(8px)'; }, 2600);
}

/* 停止确认：用面板自己的弹窗，不用浏览器自带 confirm（样式和主题对不上，
   按钮还会写成 OK / Cancel）。支持两按钮（askConfirm）与三按钮选择（askChoice）。 */
let cfResolve = null;
function askConfirm(opt){
  return new Promise(res=>{
    cfResolve = res;
    $('#cfTitle').textContent = opt.title || '确认一下';
    $('#cfDesc').textContent = opt.desc || '';
    const cancel = $('#cfCancel');
    if (cancel) cancel.textContent = opt.cancel || '再想想';
    const alt = $('#cfAlt');
    if (alt) alt.hidden = true;
    const ok = $('#cfOk');
    ok.textContent = opt.ok || '确定';
    ok.className = 'btn-main' + (opt.danger ? ' danger' : '');
    $('#cfDlg').hidden = false;
    setTimeout(()=>{ try{ ok.focus(); }catch(e){} }, 30);
  });
}
function askChoice(opt){
  return new Promise(res=>{
    cfResolve = res;
    $('#cfTitle').textContent = opt.title || '请选择';
    $('#cfDesc').textContent = opt.desc || '';
    const cancel = $('#cfCancel');
    if (cancel) cancel.textContent = opt.cancel || '取消';
    const alt = $('#cfAlt');
    if (alt){
      alt.textContent = opt.alt || '';
      alt.hidden = !opt.alt;
    }
    const ok = $('#cfOk');
    ok.textContent = opt.ok || '确定';
    ok.className = 'btn-main' + (opt.danger ? ' danger' : '');
    $('#cfDlg').hidden = false;
    setTimeout(()=>{ try{ ok.focus(); }catch(e){} }, 30);
  });
}
function closeCf(v){
  const d = $('#cfDlg');
  if (!d || d.hidden) return;
  d.hidden = true;
  const alt = $('#cfAlt');
  if (alt) alt.hidden = true;
  const r = cfResolve; cfResolve = null;
  if (r) r(v);
}
$('#cfOk').onclick = ()=>closeCf(true);
if ($('#cfAlt')) $('#cfAlt').onclick = ()=>closeCf('alt');
$('#cfCancel').onclick = ()=>closeCf(false);
$('#cfScrim').onclick = ()=>closeCf(false);
document.addEventListener('keydown', e=>{
  if (e.key === 'Escape' && $('#cfDlg') && !$('#cfDlg').hidden) closeCf(false);
});
function renderPills(cur){
  const row = $('#pills');
  /* 实盘：驱动或待机状态会告诉我们哪几家平台开着标签页（V.s.tabs） */
  const tabs = (MODE === 'live' && V && V.s && V.s.tabs) || {};
  /* 被拦截状态也要进签名，否则缓存命中、灯不会从绿转红 */
  const pal = (MODE === 'live' && V && V.s && V.s.alert) || null;
  /* 驱动不上报也要进签名，否则平台灯一直绿着"运行中"，跟底下"已停止"打架 */
  const dead = liveDead(), stopped = liveStopped();
  const _vs = (V && V.s) || {};
  const standby = MODE === 'live' && !!_vs.standby;
  const holdWarn = !!(_vs.needs_login ||
    (_vs.paused && _vs.pause_reason && _vs.pause_reason !== '手动暂停'));
  const hold = holdWarn || !!_vs.paused;
  /* 内容没变就不重建：按钮每秒被拆装会让你点击落空 */
  const sig = 'pills2|' + MODE + '|' + cur + '|' + (standby ? 'SB' : '') + '|' + (pal ? 'AL' : '')
    + '|' + (dead ? (stopped ? 'S' : 'D') : '') + '|' + (holdWarn ? 'W' : (hold ? 'P' : '')) + '|' + Object.keys(PLATS).map(k=>{
    const P = PLATS[k];
    return (k===cur ? '*' : '') + k + P.name + (P.planned ? 'x' : '') + (tabs[k] ? 't' : '');
  }).join(',');
  if (row.dataset.sig === sig) return;
  row.dataset.sig = sig;
  row.innerHTML = '<span class="cap">平台</span>';
  Object.keys(PLATS).forEach(k=>{
    const P = PLATS[k];
    /* 实盘里还没接入的平台（智慧树/雨课堂）不占位置，纯噪音 */
    if (MODE === 'live' && P.planned) return;
    const running = !standby && k === cur;
    const opened = !!tabs[k];
    const al = pal;
    const blocked = running && al;
    const b = document.createElement(P.planned ? 'span' : 'button');
    if (!P.planned) b.type = 'button';
    b.className = 'pill' + (P.planned ? ' nix' : ' plat-btn') + (running
        ? (blocked ? ' err' : (dead ? ' off' : (holdWarn ? ' warn' : (hold ? ' off' : ' on'))))
        : '')
      + (!running && !P.planned && MODE === 'live' && !opened ? ' off' : '');
    b.innerHTML = '<i></i>' + P.name + '<small></small>';
    /* 按钮上只写平台名，不再挂「打开并切换 / 运行中」这类说明：
       一是三个按钮长度会随状态变来变去、看着不齐，
       二是「运行中」和顶部 hero 的状态重复、纯噪音。
       只保留必须让用户知道的异常态（等登录 / 被拦截 / 已暂停 / 没响应 / 已停止），
       正常时的运行状态交给绿点 + 绿边表达；操作提示交给 title（悬停可见）。 */
    b.querySelector('small').textContent =
      running ? (blocked ? '被拦截'
                : dead ? (stopped ? '已停止' : '没响应')
                : _vs.needs_login ? '等登录'
                : _vs.paused ? '已暂停'
                : '')
      : P.planned ? '规划中'
      : '';
    if (!P.planned){
      b.title = running
        ? (dead ? '点击重新启动「' + P.name + '」' : '当前正在接管「' + P.name + '」')
        : ('点击' + (opened ? '切换到「' : '在当前窗口打开「') + P.name + '」（单线程运行，旧平台标签保留不关）');
      b.onclick = ()=>{
        if (MODE === 'live'){
          if (running && !dead && !standby){
            toast('当前已选中「' + P.name + '」');
            return;
          }
          switchTo(k);
        } else {
          if (k !== cur) applyDemo(k, scene);
        }
      };
    }
    row.appendChild(b);
  });
}

/* 实盘选择/切平台：按需同窗打开所选平台标签并接管（旧平台标签保留不关） */
let _switching = false;
async function switchTo(k){
  if (_switching) return;
  _switching = true;
  const P = PLATS[k] || {name:k};
  toast('正在打开「'+P.name+'」…');
  try{
    const r = await fetch('/control?cmd=switch&platform=' + encodeURIComponent(k) + '&t=' + Date.now(),
                          {cache:'no-store'});
    const d = await r.json();
    if (!d || !d.ok) toast('打开失败：' + ((d && d.msg) || '驱动没响应'));
    else toast(d.msg || ('已切到「' + P.name + '」'));
  }catch(e){
    toast('打开失败：连不上本机服务');
  }finally{
    _switching = false;
  }
}

/* “要刷哪页”：同一平台开了不止一个课程页时才出现，点一下指定刷哪个。
   按 GitHub 上同类工具（OCS 网课助手 / UOOC_automate 等）的常识来：
   · 页面用“课程名”标注，不拿窗口标题糊弄人；
   · 个人空间、平台首页这种非课程页不进入候选；
   · 只有一个课程页时整行不出现（没得挑就别问）。 */
function renderTabs(S){
  const row = $('#tabrow');
  if (!row) return;
  const list = ((MODE === 'live' && S && S.s && S.s.tab_list) || [])
    .filter(t => t.key === cur && t.brush !== false);
  if (list.length < 2){ row.hidden = true; row.dataset.sig = ''; return; }
  row.hidden = false;
  const sig = 'tabs|' + cur + '|' + list.map(t=>t.id + (t.current?'*':'') + (t.label||'')).join(',');
  if (row.dataset.sig === sig) return;
  row.dataset.sig = sig;
  row.innerHTML = '<span class="cap">要刷哪页</span>';
  list.forEach(t=>{
    const b = document.createElement('button');
    b.className = 'pill' + (t.current ? ' on' : '');
    b.style.maxWidth = '220px';
    /* 当前页带“正在刷”角标；其余不带平台后缀（平台行已经写过了） */
    b.innerHTML = t.current ? '<i></i><span class="tt"></span><small>正在刷</small>'
                            : '<i></i><span class="tt"></span>';
    const tt = b.querySelector('.tt');
    tt.textContent = (t.label || t.title || '课程页');
    tt.style.cssText = 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:170px';
    b.title = t.url || '';
    b.onclick = ()=>{ if (!t.current) selectTab(t.id); };
    row.appendChild(b);
  });
}

async function selectTab(id){
  toast('正在接管你选的那个标签页…');
  try{
    const r = await fetch('/control?cmd=select&target=' + encodeURIComponent(id),
                          {cache:'no-store'});
    const d = await r.json();
    if (!d || !d.ok) toast('切换失败：' + ((d && d.msg) || '驱动没响应'));
  }catch(e){
    toast('切换失败：连不上本机驱动');
  }
}

/* 情节按钮单独一行，不跟平台状态挤在一起 */
function renderScns(){
  const row = $('#scns');
  row.innerHTML = '<span class="cap">不顺利时</span>';
  SCENES.forEach(sc=>{
    const b = document.createElement('button');
    b.className = 'pill scn' + (scene===sc.id ? ' on' : '');
    b.innerHTML = '<b>'+sc.w+'</b>';
    b.onclick = ()=>{ if (scene!==sc.id) applyDemo(cur, sc.id); };
    row.appendChild(b);
  });
}

/* 状态词统一出口：只信驱动实测的 play_state，不再拿 paused/倍速去猜
   （小窗 pipTick 也走这里，两处口径必须一致 —— 以前小窗少了"休息中"这一档，
   大卡写休息中、小窗写播放中，看着像两个程序）*/
function playWord(S){
  const s = (S && S.s) || {}, v = s.video || {};
  const PS = s.play_state || '';
  if (s.alert) return '被平台拦住了';
  if (s.needs_login) return '等你登录';
  if (!s.running) return '已停止';
  if (s.rest_until && Date.now()/1000 < s.rest_until) return '休息中';
  if (s.paused) return '已暂停';
  if (PS === 'playing') return '播放中';
  if (PS === 'stalled') return '画面卡住';
  if (PS === 'loading') return '视频加载中';
  if (PS === 'ended') return '本节播完';
  if (PS === 'paused') return '视频被暂停';
  if (PS === 'novideo') return '没有视频';
  return v.exists ? '播放中' : '等待中';   /* 老驱动没 play_state 时的兜底 */
}

/* 「现在正在干什么」的唯一出口：左侧状态卡、主区、置顶小窗都读这里。
   驱动是单线程，一次只干一件事（刷课 / 讨论 / 做题），所以永远只有一件在跑，
   谁在干就把主位给谁 —— 不再把刷课钉死在主位、把别的事塞成小字。
   返回 {who, what, tone, detail, pct, extra}：
     tone = ok(在跑) / warn(要人处理) / off(没在跑)
     pct  = -1 表示这档没有进度可看（卡片上进度条收起，高度不变） */
window.TASK_EXTRA = null;   // 前端短任务（答题抓题/填入）临时占位，几秒后自动失效
function markTask(who, what, detail){
  window.TASK_EXTRA = {who: who, what: what, detail: detail || '', until: Date.now() + 30000};
}
function clearTask(){ window.TASK_EXTRA = null; }
function currentTask(S){
  const s = (S && S.s) || {}, v = s.video || {}, c = s.course || {}, se = s.session || {};
  const pn = ({chaoxing:'学习通', uooc:'优课', yuketang:'雨课堂', zhihuishu:'智慧树'})[S && S.plat] || (S && S.plat) || '挂机台';
  const rest = s.rest_until ? Math.max(0, s.rest_until - Date.now()/1000) : 0;
  const disc = window.DISC_STATE || {};
  const ex = window.TASK_EXTRA;
  const exOk = ex && ex.until > Date.now();
  let who = pn, what = '', tone = 'off', detail = '', pct = -1, countText = '';

  /* 顺序按「谁更该被看见」：要人动手的 > 正在跑的任务 > 待机/空档 */
  if (s.standby && !disc.busy && !disc.needs_login){
    who = '挂机台'; what = '待机中'; tone = 'off';
    detail = '请选择课程平台';
  } else if (s.alert){
    what = '被拦截'; tone = 'warn';
    detail = (s.alert.code ? s.alert.code + ' · ' : '') + '要你输验证码';
  } else if (disc.busy){
    who = '讨论';
    const dNeedLogin = !!(disc.needs_login || disc.phase === 'login');
    what = dNeedLogin ? '要登录' : (disc.phase === 'refresh' ? '读成绩' : '发表中');
    tone = dNeedLogin ? 'warn' : 'ok';
    const dTot = Number(disc.total || 0), dDone = Number(disc.done || 0);
    if (dTot > 0){
      pct = Math.max(0, Math.min(100, Math.round(dDone * 100 / dTot)));
      countText = dDone + '/' + dTot + ' 条';
    } else if (disc.pct !== undefined && disc.pct !== null && Number(disc.pct) >= 0){
      pct = Math.max(0, Math.min(100, Math.round(Number(disc.pct))));
    }
    const parts = [];
    if (dTot > 0) parts.push(dDone + '/' + dTot);
    if (disc.course) parts.push(disc.course);
    if (disc.step) parts.push(disc.step);
    detail = parts.length ? parts.join(' · ') : (disc.msg || '正在发帖');
  } else if (disc.needs_login && !s.running){
    who = '讨论'; what = '要登录'; tone = 'warn';
    detail = disc.msg || '优课登录已失效，请先在浏览器重新登录';
  } else if (liveDead()){
    what = liveStopped() ? '已停止' : '连接中断'; tone = 'off';
    detail = liveStopped() ? '驱动没在跑' : '状态 15 秒没更新';
  } else if (s.needs_login){
    what = '要登录'; tone = 'warn';
    detail = '刷课已停手，登录后自动续上';
  } else if (exOk){
    who = ex.who; what = ex.what; tone = 'ok'; detail = ex.detail || '正在处理';
  } else if (s.paused){
    /* 自己按的暂停 = 灰（没事）；驱动自己停的（登录失效等）= 橙（要你处理）。
       驱动每轮把原话写进 pause_reason，手动那档固定是「手动暂停」 */
    what = '已暂停';
    tone = (s.pause_reason && s.pause_reason !== '手动暂停') ? 'warn' : 'off';
    detail = s.pause_reason || '手动暂停';
  } else if (!s.running){
    what = '未开始'; tone = 'off';
    detail = '点「开始刷课」';
  } else if (rest > 0){
    what = '休息中'; tone = 'off';
    detail = '节间歇一口气 · 还剩 ' + (rest >= 60
      ? Math.ceil(rest/60) + ' 分' : Math.round(rest) + ' 秒');
  } else {
    const ppt = (!v.exists && s.ppt && s.ppt.active && s.ppt.total > 0) ? s.ppt : null;
    if (ppt){
      const pptDoneCnt = Math.max(0, ppt.total - (ppt.unread || 0));
      what = ppt.done ? 'PPT 已读完' : '刷 PPT 中';
      tone = 'ok';
      pct = Math.min(100, Math.round((pptDoneCnt / ppt.total) * 100));
      /* 与 hero 同口径：「已读 X / Y 页」（ppt.cur 会因跳过表往回跳，别拿它） */
      countText = '已读 ' + pptDoneCnt + '/' + ppt.total + ' 页';
      detail = (ppt.title ? ppt.title + ' · ' : '') + '已读 ' + pptDoneCnt + '/' + ppt.total + ' 页';
    } else {
      what = playWord(S); tone = (s.play_state === 'playing') ? 'ok' : 'off';
      if (v.exists && v.d > 0) pct = Math.min(100, Math.round(v.t / v.d * 100));
      detail = '本次 ' + fmt(se.elapsed_sec || 0);
    }
  }
  return {who: who, what: what, tone: tone, detail: detail, pct: pct, countText: countText,
          plat: pn, section: useful(c.current_section) || '', extra: exOk ? ex : null};
}

function renderHero(S){
  const s = S.s, c = s.course || {}, v = s.video || {}, se = s.session || {};
  const standby = MODE === 'live' && !!s.standby;
  const P = PLATS[S.plat] || {name:'挂机台', color:'#2f81f7', rate:1};
  document.documentElement.style.setProperty('--plat', P.color);

  /* 状态行：只认驱动实测的 play_state（paused/倍速都会骗人，currentTime 不会）
     被平台拦截优先级最高：那时 play_state 往往是空的，按后面的分支会显示成"没有视频" */
  const PS = s.play_state || '';
  const xs = +s.x_speed || 0;
  const st = $('#hState');
  let word='已停止', cls='off', restNote='';
  const ppt = (!v.exists && s.ppt && s.ppt.active && s.ppt.total > 0) ? s.ppt : null;
  if (standby){ word='待机中'; cls='off'; }
  else if (s.alert){ word='被平台拦住了'; cls='warn'; }
  else if (liveStopped()){ word='已停止'; cls='off'; }
  else if (liveDead()){ word='连接中断'; cls='off'; }
  else if (s.needs_login){ word='已停手'; cls='paused'; }
  else if (!s.running){ word='已停止'; cls='off'; }
  else if (s.rest_until && Date.now()/1000 < s.rest_until){
    /* 节间随机停顿：这是正常的挂机节奏，不是故障。给名字 + 剩余时间，
       以前这时还写"播放中"，用户盯着进度条不动以为卡了 */
    restNote = '节间歇一口气 · 还剩 ' +
      (Math.max(1, Math.round(s.rest_until - Date.now()/1000)) >= 60
        ? Math.ceil((s.rest_until - Date.now()/1000)/60) + ' 分'
        : Math.round(s.rest_until - Date.now()/1000) + ' 秒');
    word='休息中'; cls='off';
  }
  else if (s.paused){ word='已暂停'; cls='paused'; }
  else if (ppt){ word = ppt.done ? 'PPT 已读完' : '刷 PPT 中'; cls = ppt.done ? 'done' : 'live'; }
  else if (PS === 'playing'){ word='播放中'; cls='live'; }
  else if (PS === 'stalled'){ word='画面卡住'; cls='paused'; }
  else if (PS === 'loading'){ word='视频加载中'; cls='paused'; }
  else if (PS === 'ended'){ word='本节播完'; cls='done'; }
  else if (PS === 'paused'){ word='视频被暂停'; cls='paused'; }
  else if (PS === 'novideo'){ word='没有视频'; cls='off'; }
  else if (v.exists){ word='播放中'; cls='live'; }   /* 老驱动没这个字段时的兜底 */
  else { word='没有视频'; cls='off'; }
  /* 词没变就别重写/别播动画：轮询每 2 秒都会走这里 */
  if (st.dataset.word !== word) st.textContent = word;
  st.dataset.word = word;
  if (st.dataset.cls !== cls){
    st.dataset.cls = cls;
    st.className = 'h-state ' + cls + ' bump';
    setTimeout(()=>st.classList.remove('bump'), 240);
  }

  /* 倍速只在真的在播时才报；报的是实测速度，不是设定值 */
  const note = [];
  if (standby){
    note.push('选择下方平台开始');
  } else {
    if (restNote) note.push(restNote);
    if (s.alert) note.push('已停手 · 弄好会自动继续');
    if (PS === 'playing' && s.rate_target){
      note.push(Math.abs(xs - s.rate_target) > 0.35 && xs > 0
        ? '实测 ' + xs.toFixed(1) + 'x'
        : s.rate_target + 'x 倍速');
    } else if (PS === 'stalled'){
      note.push('时间轴没走');
    }
    note.push(P.name);
  }
  $('#hNote').textContent = note.filter(Boolean).join(' · ');

  /* 课程行 + 大标题。拦截时大标题直接换成"要你干什么" ——
     hero 中间那块平时写"暂无正在播放的小节"，出事时看着像没事发生。 */
  /* 驱动没认出课名时兜底词是「当前课程」，和栏目名重复：这时只显示章号 */
  const _cn0 = RUNNING_COURSE[S.plat] || '';
  $('#hCourse').textContent = standby
    ? '未选择平台'
    : ((_cn0 && _cn0 !== '当前课程' ? _cn0 : '') + (c.chapters_total ?
      (' · 第 '+c.current_chapter+' / '+c.chapters_total+' 章') : ''));
  /* 大标题只在内容真变了才重播入场：换节、换课、进告警 —— 轮询重写同一句不播 */
  const taskEl = $('#hTask');
  const taskTxt = standby
    ? '请选择要开始的课程平台'
    : s.alert
    ? ((s.alert.code ? s.alert.code + ' ' : '') + '去刷课浏览器里输验证码')
    : s.needs_login ? '等你登录'
    : (useful(c.current_section) || (ppt && ppt.title) || '暂无正在播放的小节');
  if (taskEl.textContent !== taskTxt){
    taskEl.textContent = taskTxt;
    taskEl.classList.remove('tick');
    void taskEl.offsetWidth;        // 强制重排，同名动画才能重播
    taskEl.classList.add('tick');
  }

  /* 大进度条 + 数字 */
  /* 大进度条 + 数字（没有视频且没有 PPT 时给个明白的空态） */
  const bar = $('#bar');
  const hasProg = !!(v.exists || ppt);
  /* 空态换一套排版：隐藏 28px 的「—」和空轨道（见 CSS .hero.novideo），
     由 renderHero 每次刷新同步，避免停在空态后又切回有视频时样式不还原。 */
  $('#pane-hero').classList.toggle('novideo', !hasProg);
  $('#pane-hero').classList.toggle('standby', !!standby);
  $('#pane-hero').classList.toggle('blocked', !!(s.alert || s.needs_login));
  const lblEl = $('#vprogLbl');
  if (lblEl) lblEl.textContent = ppt ? 'PPT 进度' : '本节进度';
  /* 底色只认"真的在跑"：停了/断连时留一条绿进度，读起来像还在刷 */
  let bcls='bigtrack';
  if (v.exists && s.running){ bcls += (v.ended ? ' done' : ' live'); }
  else if (ppt && s.running){ bcls += (ppt.done ? ' done' : ' live'); }
  bar.className = bcls;
  const d = v.d||0, t = v.t||0;
  const pptDoneCnt = ppt ? Math.max(0, ppt.total - (ppt.unread || 0)) : 0;
  const pptPct = ppt ? Math.min(100, Math.round((pptDoneCnt / ppt.total) * 100)) : 0;
  $('#barFill').style.width = ppt ? (pptPct + '%') : ((d>0 ? Math.min(100, t/d*100) : 0)+'%');
  /* 本节大数字只说一遍"本节"；右侧给"还剩"，完整时间挪进悬停提示。
     剩余时间按实测速度折算（实测没读到时用目标倍速兜底），2x 下 10 分钟的视频就报 5 分钟 */
  const _sp = (PS === 'playing' && xs > 0.3) ? xs : (s.rate_target || P.rate || 1);
  $('#vpct').textContent = ppt
    ? ('PPT ' + pptPct + '%')
    : ((v.exists && d>0) ? ('本节 ' + Math.round(t/d*100) + '%') : '—');
  const _rem = d>0 ? (d - t)/Math.max(0.5, _sp) : 0;
  const vtEl = $('#vtime');
  if (ppt){
    // 别写「第 73 / 169 页」：ppt.cur 是「当前正在处理的那一页」，遇到跳过表会往回跳，
    // 和旁边 98% / 165 页已读直接打架，用户会以为才刷到 73 页（2026-12-12 现场截图）。
    // 统一成「已读 X / Y」，与条形百分比同源（都是 total - unread）。
    vtEl.textContent = ppt.done
      ? ('PPT 已全部读完（' + ppt.total + ' / ' + ppt.total + ' 页）')
      : ('已读 ' + pptDoneCnt + ' / ' + ppt.total + ' 页 · 还剩 ' + ppt.unread + ' 页');
    vtEl.title = '当前正在处理第 ' + ppt.cur + ' 页';
  } else if (!v.exists){
    vtEl.textContent = standby ? '点下方平台打开课程页' : '当前无播放中的视频';
  } else if (d>0){
    vtEl.textContent = (v.ended || t>=d) ? '本节到头了' : ('还剩 ' + fmt(_rem));
    vtEl.title = fmt(t) + ' / ' + fmt(d) + '（按 ' + _sp.toFixed(1) + 'x 实测折算）';
  } else {
    vtEl.textContent = t>0 ? ('已到 '+fmt(t)+' · 总时长没读出来') : '总时长没读出来';
    vtEl.title = '';
  }

  /* 侧栏全局状态卡：显示「现在正在干的那一件事」（刷课 / 讨论 / 做题）
     驱动单线程，一次只跑一件，所以主位永远只有一件 —— 判定统一走 currentTask()，
     置顶小窗读同一个函数，两处不会再各写一套、互相打架（2026-11-14） */
  try{
    const _bp = $('#bPlat'), _bs = $('#bSt'), _bd = $('#bDot'),
          _bf = $('#bFill'), _bn = $('#bPct'), _bt = $('#bTime'),
          _sep = $('#bSep'), _prog = $('#bProg');
    if (_bp){
      const T = currentTask(S);
      _bp.textContent = T.who;
      _bs.textContent = T.what;
      _bs.className = T.tone;
      _bd.className = 'dot' + (T.tone === 'warn' ? ' warn' : (T.tone === 'ok' ? '' : ' idle'));
      /* 进度条只在「刷课真在播」时有意义；别的档收起，但占位保留，卡片高度不跳 */
      const _showBar = (T.pct >= 0);
      _prog.classList.toggle('off', !_showBar);
      _bn.hidden = !_showBar;
      _sep.hidden = !_showBar;
      if (_showBar){ _bf.style.width = T.pct + '%'; _bn.textContent = T.pct + '%'; }
      _bt.textContent = T.detail;
    }
    /* 侧栏板块行的小状态点：真在播才绿；被拦/等登录/自动停转橙；手动暂停与停止转灰。
       以前只看 running，暂停了还亮绿点，和状态卡打架（2026-11-14 修）。
       2026-11-16：驱动没响应/已停止也要转灰（原来只看 s.running 残留值，绿灯能一直挂着）；
       再给灯一句 title，颜色之外不用猜它到底是什么意思。 */
    const _bw = $('#bNWork');
    if (_bw){
      const _hw = !!s.needs_login ||
        !!(s.paused && s.pause_reason && s.pause_reason !== '手动暂停');
      const _dead = liveDead(), _stopped = liveStopped();
      const _cl = (s.alert || _hw) ? ' warn'
        : (_dead ? ' idle' : ((s.running && !s.paused) ? '' : ' idle'));
      _bw.className = 'bn dot' + _cl;
      _bw.title = s.alert ? '被平台拦住了，需要你处理'
        : (s.needs_login ? '登录失效，需要重新登录'
        : (_hw ? '自动暂停中，等一下会接着刷'
        : (_stopped ? '刷课已停止'
        : (_dead ? '驱动没响应，看板数据可能旧了'
        : ((s.running && !s.paused) ? '正在刷课' : '没在刷课')))));
    }
    const _bq = $('#bNQuiz');
    if (_bq){
      const _curPlat = S && S.plat;
      const _platCourses = _curPlat ? COURSES.filter(x => x && x.plat === _curPlat) : [];
      const _n = _platCourses.length
        ? _platCourses.reduce((acc, x) => acc + (Number(x.manual) || 0), 0)
        : (s.tasks || []).filter(t => t && t.state === 'manual').length;
      _bq.hidden = !_n;
      if (_n){
        _bq.textContent = String(_n);
        _bq.title = P.name + '有 ' + _n + ' 项测验/作业需人工处理';
      } else {
        _bq.title = '';
      }
    }
  }catch(_){}

  /* 统计行：口径单一化——
     · 小节 = 这门课的进度记忆（已完成小节/总小节），节和章绝不再混用；
       任务点那种"sections"口径只配当悬停解释，不进主显示；
     · 本次 = 这一轮驱动跑了多久/刷完几节，"已刷"这个词只给课程整体用不到它；
     · 还需 = 剩余小节数 × 平均一节 ÷ 倍速，说清是估算 */
  const _memSecs = ((s.memory||{}).sections||[]).filter(x=>x && (x.n || x.title));
  const _stSectWrap = $('#stSectWrap');
  if (_memSecs.length){
    const _dn = _memSecs.filter(x=>x.done).length;
    $('#stSect').textContent = _dn + ' / ' + _memSecs.length;
    _stSectWrap.hidden = false;
  } else {
    _stSectWrap.hidden = true;
  }
  const _sessW = $('#stSessWrap');
  const _sessLive = (se.elapsed_sec||0) > 0 || !!(se.videos_done);
  if (_sessW){
    _sessW.hidden = !_sessLive;
    $('#stElapsed').textContent = fmt(se.elapsed_sec||0);
    $('#stSessDone').textContent = String(se.videos_done||0);
  }

  /* 待人工：统计数字不再单独占位（橙色告警条 + 课程页签角标已经说清），
     这里的按钮和它的点击都删了，避免留一个点不动的死元素 */

  const etaWrap = $('#stEtaWrap');
  if (_memSecs.length){
    const _leftSec = _memSecs.filter(x=>!x.done).length;
    if (_leftSec > 0 && s.running && !s.paused){
      etaWrap.hidden = false;
      $('#stEta').textContent = fmtLeft(_leftSec*AVG_SECTION_MIN/(P.rate||1));
    } else etaWrap.hidden = true;
  } else etaWrap.hidden = true;

  /* 事件提示条：出事就不要让人翻页面找。
     三档 = info(自动处理中，别慌) / warn(要人动手) / err(出事已兜底)；
     图标跟着档位走：登录过期用 log-in，其余用 circle-alert。 */
  const man = (s.tasks||[]).filter(t=>t.state==='manual').length;
  const ab = $('#alertBar'), aj = $('#alertJump');
  /* 致命拦截走置顶大条（超星 9010 / 学习状态异常），其余常规提示留在底部 */
  const at = $('#alertTop');
  const ah = $('#alertHelp');
  /* 拦截和登录过期都要给下一步：三步指引填住焦点卡中间，别只剩左边一坨字 */
  const helpOn = !!(s.alert || s.needs_login);
  if (ah){
    ah.hidden = !helpOn;
    const hb = $('#helpBlock'), hl = $('#helpLogin');
    if (hb) hb.hidden = !s.alert;
    if (hl) hl.hidden = !!s.alert || !s.needs_login;
  }
  $('#pane-hero').classList.toggle('has-help', helpOn);
  if (at){
    if (s.alert){
      at.hidden = false;
      $('#alertTopText').textContent = (s.alert.code ? s.alert.code + ' · ' : '') + '被平台拦下来了';
      $('#alertTopSub').textContent = (s.alert.text || '平台要求人工处理')
        + ' · 驱动已停手，处理完会自动继续';
    } else {
      at.hidden = true;
    }
  }
  let tone = 'info';
  if (s.needs_login) tone = 'warn';
  if (man) tone = 'warn';
  if (s.skip) tone = 'err';
  const msgs = [];
  if (s.needs_login) msgs.push('登录过期 · 驱动已停下，登录好了点下面的继续');
  if (s.skip) msgs.push(s.skip+' 个小节页面打不开，已自动跳过并继续后面的');
  if (s.quiz && s.quiz.active) msgs.push(s.quiz.kind==='answer' ? '弹题出现 · 正在自动显示答案' : '弹题出现 · 等待作答');
  if (man) msgs.push(man+' 项测验/作业要你人工处理');
  if (msgs.length){
    ab.hidden = false;
    ab.className = 'alert-bar ' + tone;
    const icoK = s.needs_login ? 'login' : 'alert';
    $('#aico').innerHTML =
      '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+(ICONS[icoK]||ICONS.alert)+'</svg>';
    $('#alertText').textContent = msgs.join(' · ');
    aj.hidden = !(man || s.skip);      /* 有要人处理的/有跳过的 → 都能跳去看具体哪几节 */
  } else ab.hidden = true;

  /* 主按钮 = 唯一的强操作：开始 / 暂停 / 继续。
     不再把"正在刷课"写进按钮：那是状态，上面 h-kick 已经写了。
     做成一个点不动又占着按钮位的假胶囊，只会和下面的停止/小窗挤成一坨。 */
  const primary = $('#btnPrimary');
  let tw, mk, act;
  if (standby){ tw = '请先选择平台'; mk = 'ghost'; act = ''; }
  /* 停了就让人能再开始：/control?cmd=start 自己会把驱动拉起来 */
  else if (liveStopped()){ tw = '开始刷课'; mk = 'start'; act = 'start'; }
  /* 真掉线：也让按钮能点 —— /control?cmd=start 会自己判断"已在运行"还是重新拉起 */
  else if (liveDead()){ tw = '重启刷课程序'; mk = 'warn'; act = 'start'; }
  else if (s.alert){ tw = '等待人工处理'; mk = 'err'; act = ''; }
  else if (s.needs_login){ tw = '登录好了 · 继续'; mk = 'warn'; act = 'resume'; }
  else if (s.running && s.paused){ tw = '继续刷课'; mk = 'warn'; act = 'resume'; }
  else if (s.running){ tw = '暂停'; mk = 'pause'; act = 'pause'; }
  else { tw = '开始刷课'; mk = 'start'; act = 'start'; }
  primary.disabled = !act;
  primary.className = 'cta ' + mk;
  const pH = (mk === 'pause' ? '<span class="pi"></span>' : (mk === 'ghost' ? '' : '<span class="d"></span>'))
    + '<span class="tw">' + tw + '</span>';
  if (primary.innerHTML !== pH) primary.innerHTML = pH;
  if (MODE === 'live'){
    primary.onclick = act ? (()=>ctl(act)) : null;
  } else {
    primary.onclick = act ? (()=>{
      if (act === 'pause') toast('演示版：真实版本在这里暂停视频并记住位置');
      else if (act === 'resume') toast('演示版：继续会经 /control?cmd=resume 下发');
      else toast('演示版：开始会经 /control?cmd=start 拉起驱动');
    }) : null;
  }

  /* 辅按钮动态给：跑=暂停/停止/小窗，暂停=停止/小窗，停=小窗。
     按钮没变就一并不动，避免你正要点的时候按钮被换掉。 */
  const wrap = $('#chips');
  const chipSig = 'chips|' + MODE +
    (s.skip ? '|retry' : '') + ((s.needs_login || s.running) ? '|stop' : '') + '|pip';
  if (wrap.dataset.sig !== chipSig){
    wrap.dataset.sig = chipSig;
    wrap.innerHTML = '';
  const add = (label, act, danger)=>{
    const b = document.createElement('button');
    b.className = 'chip' + (danger ? ' danger' : '') + (act==='retry' ? ' retry' : '');
    b.textContent = label;
    b.onclick = ()=>{
      if (MODE === 'live'){
        if (act === 'pause') ctl('pause');
        else if (act === 'stop'){
          askConfirm({
            title: '停止刷课？',
            desc: '停止后可以用「开始刷课」重新启动，本节课已经播的进度会保留。',
            ok: '停止刷课', danger: true
          }).then(ok => { if (ok) ctl('stop'); });
        }
        else if (act === 'retry') ctl('retry');
        else if (act === 'pip') toggleMini();
        return;
      }
      if (act==='pause') toast('演示版：真实版本在这里暂停视频并记住位置');
      else if (act==='stop') toast('演示版：停止会经 /control?cmd=stop 下发');
      else if (act==='retry') toast('演示版：重试会重新打开刚跳过的节，经 /control?cmd=retry 下发');
      else if (act==='pip') toggleMini();
    };
    wrap.appendChild(b);
  };
  /* 暂停已经收进主按钮，这里只留真正次要的：重试 / 停止 / 小窗 */
  if (s.skip) add('重试','retry');
  if (s.needs_login || s.running) add('停止','stop',true);
  add('小窗','pip');
  }

  /* 门头：连接状态点 + 状态词带色（未连接灰 / 已连接绿 / 等登录橙）
     暂停时仍然是「已连接」（进程还连着），但点要转灰 —— 绿点会让人以为在跑 */
  const OSNAME = {macos:'macOS', windows:'Windows', linux:'Linux'};
  const _mPaused = !!s.paused;
  const mconn = standby ? ['待机', 'off']
    : liveDead() ? (liveStopped() ? ['已停止', 'off'] : ['断连', 'warn'])
    : s.needs_login ? ['等登录', 'warn']
    : s.running ? ['已连接', (_mPaused ? 'off' : 'live')] : ['未连接', 'off'];
  const mastPlat = standby ? '未选择平台' : P.name;
  const mastHtml = '<i class="mdot ' + mconn[1] + '"></i><span class="mk ' + mconn[1] + '">' + mconn[0] + '</span> · ' + mastPlat + ' · 运行在' + (OSNAME[s.os] || '本机');
  if ($('#mastLink').innerHTML !== mastHtml) $('#mastLink').innerHTML = mastHtml;
  document.title = standby ? '挂机台' : (P.name + '挂机 · 挂机台');
  renderTabs(S);
  renderCourseNav();
}

/* 侧栏课程导航：按平台分组（学习通 / 优课），每门课都带任务点进度。
   数据源两份：COURSES 提供课程名与已刷节数，liveData.progress 提供学习通官方的
   「任务点进度」（页面上没有这条线的课 = 没有任务点，标「不计进度」）。 */
function navGroups(){
  const order = ['chaoxing', 'uooc', 'yuketang', 'zhihuishu'];
  const buckets = {};
  COURSES.forEach(x=>{
    const k = x.plat || 'chaoxing';
    (buckets[k] = buckets[k] || []).push(x);
  });
  const out = [];
  order.forEach(k=>{
    if (!buckets[k] || !buckets[k].length) return;
    /* 组内排序跟右侧课程页完全同一套（正在刷 → 未满进度升序 → 已满 → …），
       否则左侧看是 A 顺序、点开右侧是 B 顺序 */
    const rows = sortCourses(buckets[k]);
    const P = PLATS[k] || {name: k, color: '#8b919c'};
    out.push({key: k, name: P.name, color: P.color, rows});
  });
  return out;
}
async function refreshCourseProgress(){
  const btn = document.querySelector('#gCourseBox .gref, #courseNav .gref');
  if (btn) btn.classList.add('loading');
  try{
    const r = await (await fetch('/course_progress?force=1&t=' + Date.now(), {cache:'no-store'})).json();
    if (r && r.ok) toast(r.note || '正在统计任务点进度，几秒后自动更新');
    else toast('统计没成功：' + ((r && r.err) || '面板服务没响应'));
  }catch(e){ toast('统计请求没发出去 · 检查面板服务'); }
  /* 让下一次轮询把新结果带回来 */
  setTimeout(()=>{ liveData.coursesAt = 0; loadSide(); }, 1500);
}
/* 右侧课程详情：刷到哪就自动滚到哪，不用每次自己翻章节。
   只在“刚打开课程”和“当前小节变了”时跳，平时用户自己滚动不会被反复拽走。 */
let detailJumped = '';
function jumpDetailNow(key){
  if (!key || detailJumped === key) return;
  requestAnimationFrame(()=>{
    const ul = $('#dList');
    if (!ul) return;
    const now = ul.querySelector('.row.now-row') || ul.querySelector('.chap-hd.now');
    /* 数据还没到位时先别记账：等当前小节的行真的出现，再跳一次 */
    if (!now) return;
    detailJumped = key;
    const ur = ul.getBoundingClientRect(), nr = now.getBoundingClientRect();
    const top = ul.scrollTop + (nr.top - ur.top) - ul.clientHeight / 2 + nr.height / 2;
    ul.scrollTop = Math.max(0, top);
    /* 记住这次自动定位的位置：轮询末尾的 keepRestore 原本会拿旧位置把它拽回顶部 */
    if (typeof keepMap !== 'undefined') keepMap.set(ul, ul.scrollTop);
  });
}
/* 左侧只做课程列表：一行课名 + 百分比 + 细条 + 摘要。
   点一下在右侧展开这门课的逐节清单（合并后不再有独立详情页）。 */
/* 左栏摘要的预计时间：大数只留一位小数，别写成“33 小时 38 分”挤满一行 */
function navEta(min){
  min = Math.max(1, Math.round(min || 0));
  if (min < 60) return '约 ' + min + ' 分';
  const h = min / 60;
  if (h < 10) return '约 ' + (Math.round(h * 10) / 10) + ' 小时';
  return '约 ' + Math.round(h) + ' 小时';
}
function navMeta(x){
  const done = x.done || 0;
  const total = x.total || 0;
  const leftSec = total ? Math.max(0, total - done) : null;
  const ptDone = x.ptDone || 0;
  const ptTotal = x.ptTotal || 0;
  const leftPt = x.ptCounted ? Math.max(0, ptTotal - ptDone) : null;
  /* 当前课用页面上实际跑着的倍速；别的课用平台默认倍速 */
  const rate = ((x.plat === cur && V && V.s && V.s.video && V.s.video.rate)
    || (PLATS[x.plat] && PLATS[x.plat].rate) || 1);
  let eta = '';
  if (leftSec) eta = navEta(leftSec * AVG_SECTION_MIN / rate).replace(/^约\s*/, '');
  let stats;
  if (x.ptCounted){
    stats = [
      {v: ptDone + '/' + ptTotal, k: '任务点'},
      {v: leftPt ? ('剩 ' + leftPt) : '已刷完', k: '未完成'},
      {v: eta || '—', k: '预计'}
    ];
  } else if (total){
    stats = [
      {v: done + '/' + total, k: '已完成'},
      {v: String(leftSec), k: '剩余节'},
      {v: eta || '—', k: '预计'}
    ];
  } else if (done){
    stats = [{v: String(done), k: '已刷节'}, {v: '—', k: '剩余节'}, {v: '—', k: '预计'}];
  } else {
    stats = [{v: '—', k: '已完成'}, {v: '—', k: '剩余节'}, {v: '—', k: '预计'}];
  }
  return {stats, failed: x.failed || 0, manual: x.manual || 0, absent: x.absent || 0, fresh: x.fresh || ''};
}
/* 平台课名后面常挂一长串备注：
     「计算机网络 (2026秋季-湖工公选课) (业余学习，不提供学分)」
   侧栏卡片只有一行半宽，整串铺开会把主名挤掉，显示成
   「计算机网络（2026秋季…」，读的人还得猜这是哪门课。
   侧栏只留主名，完整名放 title；明细页有空间，仍用全名。 */
function shortCourseName(n){
  const s = String(n || '').trim();
  if (!s) return '课程';
  const i = s.search(/[（(]/);
  return i >= 2 ? (s.slice(0, i).trim() || s) : s;
}
function navScanned(x){
  /* 有任务点统计、有节数、或已经有刷课记录的，都算“扫描过” */
  return x.ptCounted === true || x.ptCounted === false
    || x.total != null || (x.done || 0) > 0;
}
function navProgress(x){
  if (x.ptCounted === true) return Math.max(0, Math.min(100, x.ptPct || 0));
  if (x.total) return Math.round((x.done || 0) / x.total * 100);
  return -1;
}
function navNeedsBrush(x){
  if (x.ptCounted === true) return (x.ptPct || 0) < 100;   // 刷满了就不用刷
  if (x.ptCounted === false) return false;                  // 没有任务点
  if (x.total != null) return (x.done || 0) < x.total;      // 有节数就按节数
  return true;   // 真没数据的按“未扫描”单独折叠，不再混进主列表
}
function navRowEl(x){
  const isRun = x.plat === cur && x.name === RUNNING_COURSE[cur];
  /* 左栏只给「最近点过」的那门课一个选中态：展开了 13 门时
     不能 13 张卡同时撑开显示统计，那样整栏没法看 */
  /* 选中态只认 focusCid，不再限定板块：成绩页点了课，原来只手动加 .sel，
     一旦列表因为别的数据变化重建，class 就没了，选中态凭空消失 */
  const isSel = focusCid === String(x.id || x.name);
  const counted = x.ptCounted === true;
  /* 还没有任务点统计（演示版 / 还没刷过的课）但有节数时，退回节进度 */
  const secPct = x.total ? Math.round((x.done||0) / x.total * 100) : null;
  const showSec = !counted && x.ptCounted == null && secPct != null;
  const noCount = x.ptCounted === false;
  const unknown = !counted && !showSec && !noCount;
  const pct = counted ? Math.max(0, Math.min(100, x.ptPct || 0)) : (showSec ? secPct : 0);
  const li = document.createElement('li');
  li.dataset.cid = String(x.id);
  li.className = 'cnav-i' + (isRun ? ' on' : '') + (isSel ? ' sel' : '') +
    (counted || showSec ? '' : (unknown ? ' unknown' : ' nocount')) +
    ((counted || showSec) && pct >= 100 ? ' finished' : '');
  /* 课名 / 百分比 / 失败角标必须包在 .cnav-top 里排一行（以前直接挂 li，
     li 是 column flex，于是课名、75%、进度条、角标各占一行，角标还被拉成满宽色带） */
  li.innerHTML = '<div class="cnav-top"><i class="cdot"></i><span class="cn"></span>'
    + '<span class="cnum"></span></div>'
    + '<div class="cbar"><i></i></div><div class="cdet"></div>';
  const cnEl = li.querySelector('.cn');
  cnEl.textContent = shortCourseName(x.name);
  cnEl.title = x.name || '';   /* 用全名，别用缩略名 */
  cnEl.dataset.titleFull = '1'; /* 全名 title 不许被通用补写覆盖 */
  li.title = x.name || '';
  const num = li.querySelector('.cnum');
  const det = li.querySelector('.cdet');
  if (counted || showSec){
    num.textContent = pct + '%';
    li.querySelector('.cbar > i').style.width = pct + '%';
  } else if (unknown){
    num.textContent = '—';
  } else {
    num.textContent = '不计进度';
  }
  /* 每门课都先把摘要建好，点中时能立即原地展开，不用等下一轮重画 */
  const meta = navMeta(x);
  det.innerHTML = '';
  {
    const stats = document.createElement('div');
    stats.className = 'cstats';
    meta.stats.forEach(st=>{
      const cell = document.createElement('div');
      cell.className = 'cstat';
      const val = document.createElement('b');
      val.textContent = st.v;
      const lab = document.createElement('span');
      lab.textContent = st.k;
      cell.appendChild(val);
      cell.appendChild(lab);
      stats.appendChild(cell);
    });
    det.appendChild(stats);
  }
  /* 失败/需人工只留课名右边的小数字，不再单独占一行 */
  const flags = [];
  if (meta.failed) flags.push(['err', meta.failed, '失败 ' + meta.failed + ' 节']);
  if (meta.manual) flags.push(['warn', meta.manual, '需人工 ' + meta.manual + ' 项']);
  flags.forEach(([cls, n, tip])=>{
    const f = document.createElement('span');
    f.className = 'cflag ' + cls;
    f.textContent = n;
    f.title = tip;
    num.parentNode.insertBefore(f, num);
  });
  const titleBits = [x.name || '课程',
    (PLATS[x.plat] ? PLATS[x.plat].name : x.plat)]
    .concat(meta.stats.map(st=>st.k + ' ' + st.v))
    .concat([meta.failed ? ('失败 ' + meta.failed) : '',
      meta.manual ? ('需人工 ' + meta.manual) : '', meta.fresh,
      (x.teacher && x.teacher !== '—' ? x.teacher : ''),
      (document.body.dataset.board === 'work' ? '点一下在右侧看章节' : '')
    ]).filter(Boolean);
  li.title = titleBits.join(' · ');
  li.onclick = ()=>{
    const cid = String(x.id || x.name);
    const nav = $('#courseNav');
    /* 这个列表现在住在「成绩」板块：点了只做选中，别把人甩到刷课页去
       （详情在右边成绩列里，跳走反而丢上下文） */
    if (document.body.dataset.board !== 'work'){
      focusCid = cid;
      if (nav){
        nav.querySelectorAll('.cnav-i.sel').forEach(el=>{ if (el !== li) el.classList.remove('sel'); });
        li.classList.add('sel');
      }
      return;
    }
    /* 右侧已展开这门课：收起它（再点一下就是折叠，跟课程页里的标题同一个手势） */
    const alreadyOpen = (dTab === 'courses') &&
      (cTouched.has(cid) ? !!cTouched.get(cid) : false);
    if (alreadyOpen){
      cTouched.set(cid, false);
      renderDetail();
      return;
    }
    if (nav){
      nav.querySelectorAll('.cnav-i.sel').forEach(el=>{ if (el !== li) el.classList.remove('sel'); });
      li.classList.add('sel');
    }
    requestAnimationFrame(()=>focusCourse(x));
  };
  kbdRow(li);
  return li;
}
/* 三个折叠开关默认 null=按内容自动判断；一门要刷的都没有时自动展开 */
let navDoneOpen = null;    // 已刷完的课
let navNoNeedOpen = null;  // 不计进度的课
let navUnknownOpen = null;
let _lastCourseSig = '';
function renderCourseNav(){
  /* 同步通知成绩板块：COURSES 或扫描状态变化时刷新合并后的课程进度视图 */
  const scanning = !!(liveData.progress && liveData.progress.scanning);
  const sig = 'nav5|' + (scanning ? '1' : '0') + '|' + dTab + '|' +
    COURSES.map(x => [String(x.id||''), x.done||0, x.total||0, x.ptDone, x.ptTotal,
      x.ptPct, x.ptCounted, x.plat, x.failed||0, x.manual||0, x.fresh||'',
      x.current||'', (x.plat === cur && x.name === RUNNING_COURSE[cur] ? 'r' : '')].join(':')).join('.');
  if (sig !== _lastCourseSig){
    _lastCourseSig = sig;
    document.dispatchEvent(new CustomEvent('courses:updated'));
  }
  const ul = $('#courseNav');
  if (!ul) return;
  if (ul.dataset.sig === sig) return;
  const keepY = ul.scrollTop;
  ul.dataset.sig = sig;
  ul.innerHTML = '';
  /* 没读到课程时给兜底，别让左列整块空白 */
  if (!COURSES.length){
    ul.innerHTML = '<li style="padding:16px 13px;font-size:12px;color:var(--fg3);line-height:var(--lh-2)">'
      + '还没有课程数据 · 等面板连上后自动出现，或点右上角「刷新成绩」</li>';
    return;
  }
  const groups = navGroups();
  const hasNeed = groups.some(g=>g.rows.some(x=>navScanned(x) && navNeedsBrush(x)));
  const hasRest = groups.some(g=>g.rows.some(x=>navScanned(x) && !navNeedsBrush(x)));
  const hasUnknown = groups.some(g=>g.rows.some(x=>!navScanned(x)));
  /* 一门要刷的都没有时，其它分组默认展开，别让整屏只剩一行折叠标题 */
  const autoOpen = !hasNeed;
  const openDone   = navDoneOpen   === null ? autoOpen : !!navDoneOpen;
  const openSkip   = navNoNeedOpen === null ? autoOpen : !!navNoNeedOpen;
  const openUnk    = navUnknownOpen === null ? (!hasNeed && !hasRest) : !!navUnknownOpen;
  ul.classList.remove('folded','ufolded');
  /* 折叠体：grid 0fr → 1fr，浏览器能对 fr 插值，不用 JS 量高度（和 .crow-wrap 同一套）。
     点击时**不重建 DOM**，只切 class —— 一重建动画就没了（新节点直接从收起态开始）。 */
  const foldGroup = (label, n, open, title, setOpen, rows, cls)=>{
    const wrap = document.createElement('li');
    wrap.className = 'cnav-sub' + (open ? '' : ' closed');
    const inner = document.createElement('ul');
    rows.forEach(x=>{
      const li = navRowEl(x);
      if (cls) li.classList.add(cls);
      inner.appendChild(li);
    });
    wrap.appendChild(inner);
    const fh = document.createElement('li');
    fh.className = 'cnav-fold' + (open ? '' : ' closed');
    fh.innerHTML = '<span class="fchev">' + svgOf('next', 12) + '</span>'
      + '<span class="fname"></span><span class="fnum"></span>';
    fh.querySelector('.fname').textContent = label;
    fh.querySelector('.fnum').textContent = n + ' 门';
    fh.title = title;
    fh.onclick = ()=>{
      /* 必须读 DOM 的实时状态，不能用渲染时的闭包变量 open ——
         不重建 DOM 的话 open 永远停在第一次渲染的值，第二次点就点不动了 */
      const nowOpen = !wrap.classList.contains('closed');
      setOpen(!nowOpen);
      wrap.classList.toggle('closed', nowOpen);
      fh.classList.toggle('closed', nowOpen);
      fh.title = title + '；点一下' + (nowOpen ? '展开' : '收起');
    };
    return [fh, wrap];
  };
  groups.forEach(g=>{
    const hd = document.createElement('li');
    hd.className = 'cnav-grp';
    hd.innerHTML = '<i class="gdot"></i><span class="gnm"></span><span class="gn"></span>';
    hd.querySelector('.gdot').style.background = g.color;
    hd.querySelector('.gnm').textContent = g.name;
    hd.querySelector('.gn').textContent = g.rows.length;
    if (g.key === 'chaoxing'){
      const btn = document.createElement('button');
      btn.className = 'gref' + (scanning ? ' loading' : '');
      btn.title = scanning ? '正在统计任务点进度…' : '重新统计任务点进度（后台开一个标签页，约 3 秒）';
      btn.innerHTML = svgOf('refresh', 12);
      btn.onclick = e=>{ e.stopPropagation(); refreshCourseProgress(); };
      hd.appendChild(btn);
    }
    ul.appendChild(hd);
    const scanned = g.rows.filter(navScanned);
    const unknown = g.rows.filter(x=>!navScanned(x));
    const need = scanned.filter(navNeedsBrush);
    const rest = scanned.filter(x=>!navNeedsBrush(x));
    /* 「不用刷」原来把两类课混在一个折叠里，含义完全不同：
       已刷完 = 这门刷到 100% 了（成绩上有分）；不用刷 = 压根没有任务点（不计进度）。
       放一起会让人以为「100% 那门也不用管」，所以拆成两组 */
    const isDone = x=>{
      if (x.ptCounted === true) return (x.ptPct || 0) >= 100;
      if (x.total) return (x.done || 0) >= x.total;
      return false;   // 没任务点又没节数 → 属于「不用刷」
    };
    const doneRows = rest.filter(isDone);
    const skipRows = rest.filter(x=>!isDone(x));
    /* 主列表：当前课最前，然后是有进度的课，最后才是 0% 的已扫描课。
       未扫描的课不混进来，单独折叠到“未扫描的课”。 */
    need.sort((a, b)=>{
      const ar = (a.plat === cur && a.name === RUNNING_COURSE[cur]) ? 0 : 1;
      const br = (b.plat === cur && b.name === RUNNING_COURSE[cur]) ? 0 : 1;
      if (ar !== br) return ar - br;
      const ap = navProgress(a), bp = navProgress(b);
      const ah = ap > 0 ? 1 : 0, bh = bp > 0 ? 1 : 0;
      if (ah !== bh) return bh - ah;
      return 0;
    });
    need.forEach(x=>ul.appendChild(navRowEl(x)));
    if (doneRows.length){
      const [fh, wrap] = foldGroup('已刷完的课', doneRows.length, openDone,
        '进度已到 100%，不会再安排刷', v=>{ navDoneOpen = v; }, doneRows, 'cnav-done-row');
      ul.appendChild(fh); ul.appendChild(wrap);
    }
    if (skipRows.length){
      const [fh, wrap] = foldGroup('不用刷的课', skipRows.length, openSkip,
        '没有任务点 / 不计进度，刷不到分数', v=>{ navNoNeedOpen = v; }, skipRows, 'cnav-unneeded');
      ul.appendChild(fh); ul.appendChild(wrap);
    }
    if (unknown.length){
      const [fh, wrap] = foldGroup('未扫描的课', unknown.length, openUnk,
        '还没有任务点/节数数据', v=>{ navUnknownOpen = v; }, unknown, 'cnav-unknown-row');
      ul.appendChild(fh); ul.appendChild(wrap);
    }
  });
  ul.scrollTop = keepY;
  cnavFollow(ul);
  cnavEdges(ul);
}

/* ------------------------------------------------------------
   左侧课程列表的滚动行为（2026-11-11）
   1) follow：只有「正在刷的课」换了才自动滚到可视区。没换就绝不动 ——
      用户手动滚到别处看别的课时，不能被 3 秒一次的轮询拽回去。
   2) edges：两端渐隐只在真能滚的那一侧出现；整页装得下时一点都不遮。
   3) 键盘：容器可聚焦，↑↓ 走一行、PgUp/PgDn 翻一屏、Home/End 到两端。
   ------------------------------------------------------------ */
let navRunKey = null;
function cnavFollow(ul){
  const key = cur + '|' + (RUNNING_COURSE[cur] || '');
  if (key === navRunKey) return;
  navRunKey = key;
  const row = ul.querySelector('.cnav-i.on') || ul.querySelector('.cnav-i.sel');
  if (row){
    try{ row.scrollIntoView({block:'nearest', inline:'nearest', behavior:'smooth'}); }
    catch(e){ row.scrollIntoView(false); }
  }
}

function cnavEdges(ul){
  const vert = ul.scrollHeight - ul.clientHeight;
  let e = 'none';
  if (vert > 2){
    const y = ul.scrollTop;
    e = y <= 1 ? 'down' : (y >= vert - 1 ? 'up' : 'mid');
  }
  if (ul.dataset.edge !== e) ul.dataset.edge = e;
}

(function bindCnavScroll(){
  const ul = $('#courseNav');
  if (!ul) return;
  let raf = 0;
  ul.addEventListener('scroll', ()=>{
    if (raf) return;
    raf = requestAnimationFrame(()=>{ raf = 0; cnavEdges(ul); });
  }, {passive:true});
  addEventListener('resize', ()=>cnavEdges(ul), {passive:true});
  ul.addEventListener('keydown', e=>{
    const vert = ul.scrollHeight - ul.clientHeight;
    const step = 58;                                    // 一行高（含 2px gap）
    if (vert <= 0) return;
    const page = Math.max(step, ul.clientHeight - step);
    let d = null;
    if (e.key === 'ArrowDown') d = step;
    else if (e.key === 'ArrowUp') d = -step;
    else if (e.key === 'PageDown') d = page;
    else if (e.key === 'PageUp') d = -page;
    else if (e.key === 'Home') d = -vert;
    else if (e.key === 'End') d = vert;
    if (d === null) return;
    e.preventDefault();
    ul.scrollTop = Math.max(0, Math.min(vert, ul.scrollTop + d));
    cnavEdges(ul);
  });
})();

/* ------------------------------------------------------------
   DETAIL 渲染：courses / tasks / logs
   ------------------------------------------------------------ */
/* 「课程」与「任务」合并成一个页签后：
   dTab 只剩 courses / quiz / discuss / logs
   tFilter  = 全部|要人工|失败|已忽略
   cTouched = 每门课的展开状态（用户点过才记，没点过的走默认：正在刷的那门展开） */
let dTab = 'courses', tFilter = 'all';
/* 课程页的排列与筛选：cSort=排序方式，cPlat=平台筛选（'' = 全部） */
let cSort = 'default';
let cPlat = '';
/* 课程列表视图：icon=课程卡网格（默认）/ list=逐行任务树。
   选择存在 localStorage，重启面板还是上次那个。图标模式只做总览，
   点卡弹出课程详情——逐节/章节/开刷入口都不复制第二套。
   键名用 dview2：老版本存过 dview=list，不能让它把新默认顶掉。 */
let dView = 'icon';
try { if (localStorage.getItem('dview2') === 'list') dView = 'list'; } catch(e){}
/* 用户主动切视图/筛/排序后，下一次重画播一遍入场动画。
   只在这个标志为真时播——2 秒轮询也会重画，不加区分的话整面墙会一直闪。 */
let animOnce = false;
/* 图标视图里正在原地展开的那门课（点卡=展开/收起，不跳列表） */
let courseDlgCid = '';             // 图标视图弹出层正在看哪门课（'' = 没开）
/* 下一次课程列表重绘要保住滚动锚点：筛选/排序把内容变短时，
   不要整面墙「啪」地弹回顶部，而是让原先顶上看得到的那张卡留在原地 */
let anchorNext = false;
const cTouched = new Map();
let focusCid = '';          // 左栏高亮的课 = 最近点过的那门
let animOpenCid = '';       // 这一轮渲染要给哪门课播展开动画
let collapseTimer = 0;      // 收起动画的定时器（连点两下别叠着跑）
/* 演示日志的粗分色：真实接入后以驱动的 level 字段为准 */
/* 演示日志色 + 演示数据保留；humanDur 已由 fmtLeft 接管，这里仍留作演示页用 */
function humanDur(m){
  m = Math.max(1, Math.round(m||0));
  const h = Math.floor(m/60), mm = m%60;
  if (!h) return '约 '+mm+' 分钟';
  return '约 '+h+' 小时'+(mm ? ' '+mm+' 分' : '');
}

/* 状态词统一：课程展开层、过滤小条共用一套叫法 */
const SEC_W = {done:['已完成','done'], in_progress:['执行中','running'],
  pending:['待执行',''], manual:['要人工','manual'], failed:['失败','err'],
  more:['',''], none:['','']};
/* 什么算“要人工”的小节：和 driver 侧判定同源（比驱动那份还宽一点，
   多认“章节练习”，纯粹用于展示兜底） */
const MANUAL_RE = /测验|作业|考试|测试|问卷|调查|实训|实验|讨论|报告|章节练习/;
function fakeSections(c){
  if (!c.total) return [{name:'等平台适配后，这里会列出该课的小节', state:'none'}];
  const runningCourse = c.plat===cur && c.name===RUNNING_COURSE[cur];
  const rows = [];
  for (let i=1;i<=Math.min(c.total,14);i++){
    let st='pending', reason='';
    if (i<=c.done){ st='done'; }
    else if (i===c.done+1){
      if (runningCourse && scene==='fail'){ st='failed'; reason='页面加载失败 · 已自动跳过'; }
      else if (runningCourse && scene!=='login'){ st='in_progress'; }
    }
    else if (i%6===0){ st='manual'; reason='测验/作业 · 要人工'; }
    rows.push({name:'第 '+i+' 节 · '+(st==='manual'?'测验':'视频'), state:st, reason});
  }
  if (c.total>14){
    rows.push({name:'… 其余 '+(c.total-14)+' 节照常排着', state:'more'});
  }
  return rows;
}

/* 实盘的分节清单：两个数据源合成一份，不再分「课程详情」和「任务清单」两套。
   骨架优先用当前课的 memory.sections（全清单、页面顺序、含未开始的节），
   状态优先用 tasks.json 的任务单（驱动单源判定，带 reason）。
   没有 memory 的课（没在刷的那几门）就用任务表本身。 */
let _secCache = new Map();     // 一轮渲染内复用：同一门课的清单别算三遍
function courseSections(c){
  const ck = String(c.id || c.name || '');
  if (_secCache.has(ck)) return _secCache.get(ck);
  const st = (V && V.s) || {};
  const isCur = c.plat === cur && c.name === RUNNING_COURSE[cur];
  const memAll = (liveData.memory && liveData.memory.courses) || {};
  const mem = memAll[ck] || memAll[String(c.id)] || {};
  const fails = isCur ? (st.failures || {}) : (mem.failures || {});
  const tks = (c.tasks || []).filter(x => x && x.name);
  const tmap = new Map(tks.map(t => [t.name, t]));

  let rows = [];
  const memSecs = (isCur && st.memory && st.memory.sections) || [];
  if (memSecs.length){
    const curName = (st.memory || {}).current || '';
    rows = memSecs.map(x=>{
      const hit = tmap.get(x.n);
      const fr = fails[x.n];
      let s2 = hit ? hit.state
        : (x.done ? 'done' : (x.n === curName ? 'in_progress' : 'pending'));
      /* 有失败记录、又没刷完的节就是失败，别还挂着“执行中” */
      if (fr && !x.done) s2 = 'failed';
      if (s2 === 'pending' && MANUAL_RE.test(x.n)) s2 = 'manual';
      return {name:x.n, state:s2, reason: fr || (hit && hit.reason) ||
        (s2==='manual' ? '测验/作业 · 要人工' : '')};
    });
    /* 任务表里有、目录里还没出现的节（刚换课／目录没刷新）补在后面，别丢条目 */
    tks.forEach(t=>{
      if (!rows.some(r => r.name === t.name))
        rows.push({name:t.name, state:t.state || 'pending', reason:t.reason || ''});
    });
  } else if (tks.length){
    rows = tks.map(t=>({name:t.name, state:t.state || 'pending', reason:t.reason || ''}));
  } else {
    rows = Object.keys(mem.done_sections || {}).map(n => ({name:n, state:'done'}));
    Object.keys(fails).forEach(n=>{
      if (!rows.some(r => r.name === n)) rows.push({name:n, state:'failed', reason:fails[n]});
    });
  }
  if (!rows.length){
    rows = [{name: MODE==='live'
      ? '这门课还没读到小节清单 · 开它跑一轮就会列出来'
      : '等平台适配后，这里会列出该课的小节', state:'none'}];
  }
  _secCache.set(ck, rows);
  return rows;
}
/* 课程列表顺序：先按平台（种类）分组，组内按进度排。
   以前直接用 courses.json 的原序：学习通和优课混着、上一门课的尾巴夹在中间，
   一眼看不出「哪门该先刷」。现在的口径：
     正在刷的那门 → 平台（当前平台排第一）→ 组内 未满进度升序 → 已满 → 不计进度 → 未扫描。
   左右两栏共用这一个排序，避免侧栏和右侧两个顺序。 */
const PLAT_ORDER = ['chaoxing', 'uooc', 'zhihuishu', 'yuketang'];
function coursePctOf(x){
  if (x.ptCounted === true) return Math.max(0, Math.min(100, x.ptPct || 0));
  if (x.total) return Math.round((x.done || 0) / x.total * 100);
  return -1;                      // 没有分母，排不进百分比
}
function courseRank(x){
  const running = (x.plat === cur && x.name === RUNNING_COURSE[cur]) ? 0 : 1;
  const pct = coursePctOf(x);
  let bucket;
  if (running === 0) bucket = 0;
  else if (PLATS[x.plat] && PLATS[x.plat].planned) bucket = 5;
  else if (x.ptCounted === false) bucket = 3;
  else if (pct < 0) bucket = 4;
  else if (pct >= 100) bucket = 2;
  else bucket = 1;
  /* 未满的按进度升序（欠得多的先刷）；已满的按 100-pct 也等于 0，无所谓 */
  const within = pct < 0 ? 0 : pct;
  return [running, bucket, within];
}
function sortCourses(arr){
  return arr.slice().sort((a, b)=>{
    const pa = PLAT_ORDER.indexOf(a.plat), pb = PLAT_ORDER.indexOf(b.plat);
    const ga = a.plat === cur ? -1 : (pa < 0 ? 9 : pa);
    const gb = b.plat === cur ? -1 : (pb < 0 ? 9 : pb);
    if (ga !== gb) return ga - gb;
    const ra = courseRank(a), rb = courseRank(b);
    for (let i = 0; i < ra.length; i++) if (ra[i] !== rb[i]) return ra[i] - rb[i];
    return String(a.name || '').localeCompare(String(b.name || ''), 'zh');
  });
}
/* 向上找真正在滚的容器（先看自己，再往上找 overflowY 可滚且内容确实溢出的）；找不到就是页面本身 */
function scrollBoxFor(el){
  let p = el;
  while (p && p !== document.body && p !== document.documentElement){
    const cs = getComputedStyle(p);
    if (/auto|scroll/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 2) return p;
    p = p.parentElement;
  }
  return document.scrollingElement || document.documentElement;
}
/* 课程页排序：默认（当前平台优先 + 进度近）/ 按进度（最欠的在前）/ 按平台 / 最近更新 */
function orderCourses(arr, statOf){
  const base = arr.slice();
  if (cSort === 'recent'){
    return base.sort((a, b)=>String(b.upd || '').localeCompare(String(a.upd || '')));
  }
  if (cSort === 'platform'){
    return base.sort((a, b)=>{
      const pa = PLAT_ORDER.indexOf(a.plat), pb = PLAT_ORDER.indexOf(b.plat);
      if (pa !== pb) return (pa < 0 ? 9 : pa) - (pb < 0 ? 9 : pb);
      return String(a.name || '').localeCompare(String(b.name || ''), 'zh');
    });
  }
  if (cSort === 'progress'){
    /* 完成度低的排前面：最欠账的先刷；同完成度按剩余多的在前。
       口径必须和卡片/行上显示的百分比一致（任务点优先），否则排序看起来是乱的 */
    const pctOf = x=>{
      /* 和行上/卡片上写的百分比用同一个公式，避免"看着 100% 却排在 0% 前面" */
      if (x.ptCounted === true) return Math.min(100, x.ptPct || 0);
      if (x.total) return Math.round((x.done || 0) * 100 / x.total);
      return 101;   /* 没读到进度的排最后 */
    };
    return base.sort((a, b)=>{
      const pa = pctOf(a), pb = pctOf(b);
      if (pa !== pb) return pa - pb;
      const ra = (a.total || 0) - (a.done || 0), rb = (b.total || 0) - (b.done || 0);
      if (ra !== rb) return rb - ra;
      return String(a.name || '').localeCompare(String(b.name || ''), 'zh');
    });
  }
  return sortCourses(arr);
}
/* 一门课是否命当前筛选（平台 + 任务状态） */
function courseHits(x, stat){
  if (cPlat && x.plat !== cPlat) return false;
  if (tFilter === 'manual' && !(stat && stat.manual)) return false;
  if (tFilter === 'fail' && !(stat && stat.failed)) return false;
  if (tFilter === 'junk' && !(stat && stat.ignored)) return false;
  if (tFilter === 'absent' && !x.absent) return false;
  return true;
}
/* 演示模式没有真实任务表：用 fakeSections 造一份同结构的，渲染/统计一条路走 */
function statOfCourse(c){
  if (MODE !== 'live'){
    const rows = fakeSections(c);
    const real = rows.filter(r=>r.state!=='ignored');
    return {rows, real, done: real.filter(r=>r.state==='done').length,
      manual: real.filter(r=>r.state==='manual').length,
      failed: real.filter(r=>r.state==='failed').length, ignored:0, total:real.length};
  }
  return courseStat(c);
}
/* 一门课的汇总：分母只算真实任务（已忽略的垃圾条目不进分母） */
function courseStat(c){
  const rows = courseSections(c);
  const real = rows.filter(r => r.state !== 'ignored');
  return {
    rows,
    real,
    done: real.filter(r => r.state === 'done').length,
    manual: real.filter(r => r.state === 'manual').length,
    failed: real.filter(r => r.state === 'failed').length,
    ignored: rows.filter(r => r.state === 'ignored').length,
    total: real.length
  };
}

/* ---------- 章节层级：1.1 / 1.2 归到「第 1 章」 ----------
   414 节全平铺太长；按名字前缀分章，章节头可点开/收起。
   用户点过的章节记在 chapTouched，轮询重画不会把展开状态冲掉。 */
const chapTouched = new Map();
const CN_NUM = {'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,
  '十':10,'十一':11,'十二':12,'十三':13,'十四':14,'十五':15,'十六':16,
  '十七':17,'十八':18,'十九':19,'二十':20,'二十一':21,'二十二':22,
  '二十三':23,'二十四':24,'二十五':25,'二十六':26,'二十七':27,
  '二十八':28,'二十九':29,'三十':30};
function chapOf(name){
  const s = String(name || '');
  let m = s.match(/^\s*(\d+)\s*[.．、]/);
  if (m) return m[1];
  /* 「1 第一讲 …」「第2讲 …」这种也认：先取开头的数字，再取“第N讲” */
  m = s.match(/^\s*(\d+)\b/);
  if (m) return m[1];
  m = s.match(/^\s*第\s*(\d+)\s*[讲章节]/);
  if (m) return String(parseInt(m[1], 10) || m[1]);
  /* 雨课堂课件名是「第十二章 生物膜法」「第十三章测试题(2)」——中文数字章号。
     以前这里只认阿拉伯数字，整门课全掉进「其他」一组（2026-12-12）。 */
  m = s.match(/第\s*([一二三四五六七八九十]{1,3})\s*[讲章节]/);
  if (m && CN_NUM[m[1]]) return String(CN_NUM[m[1]]);
  return '';
}
function chapOpen(ownerKey, ch, defOpen){
  const k = ownerKey + '|' + ch;
  return chapTouched.has(k) ? !!chapTouched.get(k) : !!defOpen;
}
function chapToggle(ownerKey, ch, defOpen){
  const k = ownerKey + '|' + ch;
  const wasOpen = chapOpen(ownerKey, ch, defOpen);
  chapTouched.set(k, !wasOpen);
  const ul = $('#dList');
  if (ul) ul.dataset.sig = '';
  renderDetail();
  /* 展开时这一章的条目按顺序落下来；收起是即时收起，不做假动画 */
  if (!wasOpen){
    const rows = [...document.querySelectorAll('#dList li[data-chap="' + ch + '"]')];
    rows.slice(0, 16).forEach((li, i)=>{
      if (!li.classList.contains('chap-in')){
        li.classList.add('chap-in');
        li.style.animationDelay = (i * 16) + 'ms';
      }
    });
  }
}
/* 键盘可达：li 行原本只能鼠标点。给可点行补 tabindex + Enter/Space 触发，
   监听随节点销毁（每次重画都是新建节点），不会堆积。 */
function kbdRow(el){
  if (!el || (el.tagName !== 'LI' && el.tagName !== 'DIV')) return el;
  el.tabIndex = 0;
  el.setAttribute('role', 'button');
  el.addEventListener('keydown', ev=>{
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    ev.preventDefault();
    el.click();
  });
  return el;
}
function chapHeadEl(ownerKey, ch, doneN, totalN, defOpen, extra, unit, flags){
  const open = chapOpen(ownerKey, ch, defOpen);
  const allDone = !!(flags && flags.allDone);
  const manualN = (flags && flags.manual) || 0;
  const failN = (flags && flags.failed) || 0;
  /* 第四章一节只留一个标记：现在刷到这里 > 要人工 > 失败 > 已完成 */
  let bcls = '', btxt = '';
  if (extra){ bcls = 'now'; btxt = extra; }
  else if (manualN){ bcls = 'manual'; btxt = '要人工 ' + manualN; }
  else if (failN){ bcls = 'fail'; btxt = '失败 ' + failN; }
  /* 整章刷完不再每行挂一个绿点“已完成”：右边完成数变绿就够了，
     否则一屏十几行全是重复的绿字，反而看不出重点。 */
  const li = document.createElement('li');
  li.className = 'row ghost chap-hd' + (open ? '' : ' closed') +
    (allDone ? ' all-done' : '') + (extra ? ' now' : '');
  li.innerHTML = '<span class="chchev">' + svgOf('next', 12) + '</span>'
    + '<span class="cht"></span><span class="chc"></span>'
    + '<span class="chb' + (bcls ? ' ' + bcls : '') + '"></span>';
  li.querySelector('.cht').textContent = ch ? ('第 ' + ch + ' 章') : '其他';
  li.querySelector('.chc').textContent = doneN + ' / ' + totalN + ' ' + (unit || '节');
  li.querySelector('.chb').textContent = btxt;
  li.title = (open ? '收起这一章' : '展开这一章') +
    (manualN ? ' · 要人工 ' + manualN : '') + (failN ? ' · 失败 ' + failN : '');
  li.onclick = ()=>chapToggle(ownerKey, ch, defOpen);
  kbdRow(li);
  return {li, open};
}

/* 侧边隐藏区：条目直接读原行的文案，按 DOM 顺序呈现，点击触发原行本身的 onclick。
   不搬 DOM、不改数据、不改文案，主视图只是把 .quiet 行藏起来。 */
function syncQuietDrawer(){
  const tog = $('#quietToggle'), cnt = $('#quietCount'), list = $('#quietList');
  if (!tog || !cnt || !list) return;
  const rows = [...document.querySelectorAll('#dList .row.quiet')];
  const nix = [...document.querySelectorAll('#pills .pill.nix')];
  cnt.textContent = String(rows.length + nix.length);
  tog.hidden = (rows.length + nix.length) === 0;
  list.innerHTML = '';
  /* 规划中的平台：纯状态灯，本来也不可点，抽屉里只列出来不伪造交互 */
  nix.forEach(b=>{
    const item = document.createElement('li');
    item.className = 'qd-static';
    const n = document.createElement('span'); n.className = 'qd-name';
    const sm = b.querySelector('small');
    n.textContent = b.textContent.replace((sm ? sm.textContent : '') || '', '').trim();
    const st = document.createElement('span'); st.className = 'qd-st';
    st.textContent = sm ? sm.textContent : '';
    item.appendChild(n); item.appendChild(st);
    list.appendChild(item);
  });
  rows.forEach(li=>{
    const item = document.createElement('li');
    item.tabIndex = 0;
    const n = document.createElement('span'); n.className = 'qd-name';
    n.textContent = (li.querySelector('.t1') || {}).textContent || '';
    const st = document.createElement('span'); st.className = 'qd-st';
    st.textContent = (li.querySelector('.st') || {}).textContent || '';
    item.appendChild(n); item.appendChild(st);
    const go = ()=>{ closeQuiet(); li.click(); };
    item.onclick = go;
    item.onkeydown = e=>{ if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); go(); } };
    list.appendChild(item);
  });
}
function openQuiet(){
  const d = $('#quietDrawer'), t = $('#quietToggle');
  if (!d) return;
  syncQuietDrawer();
  d.classList.add('open'); d.setAttribute('aria-hidden','false');
  if (t) t.setAttribute('aria-expanded','true');
  const c = $('#quietClose'); if (c) c.focus();
}
function closeQuiet(){
  const d = $('#quietDrawer'), t = $('#quietToggle');
  if (!d) return;
  d.classList.remove('open'); d.setAttribute('aria-hidden','true');
  if (t) t.setAttribute('aria-expanded','false');
}
function renderDetail(){
  /* 手机通知 / 刷课偏好是独立整屏页，不参与右侧列表渲染；
     状态轮询每 2 秒会走这里，不早退会白刷一遍还可能动到隐藏列表 */
  if (dTab === 'notify' || dTab === 'pref') return;
  const S = V || DEMOS[cur];
  /* 四板块各一屏：overview=课程总览（完成度+最近动作）、courses=任务树、
     quiz/discuss 各自面板、logs=日志面板（概览 + 时间轴） */
  const inQuiz = dTab === 'quiz';
  const inDiscuss = dTab === 'discuss';
  const riskTotal = (S.s.risk && S.s.risk.total) || 0;
  $('#riskPane').hidden = dTab !== 'logs' || !(riskTotal > 0);
  $('#quizPane').hidden = !inQuiz;
  const _qEmpty = $('#quizEmpty');
  if (_qEmpty) _qEmpty.hidden = inQuiz;
  $('#discussPane').hidden = !inDiscuss;
  $('#taskView').hidden = dTab !== 'courses';
  const ul = dTab === 'logs' ? $('#logList') : $('#dList');
  ul.hidden = !(dTab === 'courses' || dTab === 'logs');
  /* 图标模式只作用于课程列表；日志页仍是时间轴。
     二级页（点卡进入的课程详情）走普通块布局，不再铺卡片网格。 */
  ul.classList.toggle('gridmode', dTab === 'courses' && dView === 'icon');
  $('#dLead').hidden = dTab !== 'courses';
  renderViewSeg();
  /* 内容没变就不清空重画：避免你点击的行在中途被换掉（滚动位置另有保护） */
  let sig = 'd|' + dTab;
  if (dTab === 'courses'){
    /* 展开状态也算内容：点了展开/收起必须立刻重画。
       注意要带上 false 的那些键 —— 只拼 true 的话，「收起全部」之后
       签名跟「一个都没点过」一样，画面不刷新，第一门课还张着。 */
    sig += '/' + tFilter + '/' + dView + '/' + cPlat + '/' + cSort + '|' +
      [...cTouched].map(([k, v]) => k + (v ? '1' : '0')).join(',');
    sig += '|' + COURSES.map(x=>String(x.id)+':'+x.done+':'+(x.total||0)+':'+
      (x.ptPct==null?'':x.ptPct)+':'+(x.ptCounted==null?'?':(x.ptCounted?1:0))+':'+
      (x.tasks?x.tasks.length:0)+':'+
      ((x.plat===cur && x.name===RUNNING_COURSE[x.plat]) ? 'r' : '')).join('.');
    /* 当前课的逐节状态（memory）变了也要重画，否则展开的清单停在上一轮 */
    if (V && V.s && V.s.memory && V.s.memory.sections)
      sig += '|m' + V.s.memory.current + ':' + V.s.memory.sections.length + ':' +
        V.s.memory.sections.filter(x=>x.done).length;
  } else if (dTab === 'logs'){
    const discEvs = (window.DISC_STATE && Array.isArray(window.DISC_STATE.events))
      ? window.DISC_STATE.events : [];
    sig += '|' + (S.s.events||[]).map(e=>(e.t||'')+(e.a||'')).join('¦') +
      '|' + discEvs.map(e=>(e.t||'')+(e.msg||'')).join('¦') +
      '|' + JSON.stringify(S.s.risk || {});
  }
  if (ul.dataset.sig === sig){ animOnce = false; return; }
  ul.dataset.sig = sig;
  /* 抓滚动锚点（课程页）：缓存第一张露头的卡/行 + 它离「真正在滚的那个容器」顶的距离。
     注意滚动不一定发生 #dList：矮窗口下外层 .panel 会连 hero 一起滚，
     筛选让内容变短时它的 scrollTop 被夹回，整页就往上弹。 */
  let anchor = null;
  if (dTab === 'courses' && anchorNext){
    anchorNext = false;
    const sc = scrollBoxFor(ul);
    const scTop = sc.getBoundingClientRect ? sc.getBoundingClientRect().top : 0;
    const first = [...ul.querySelectorAll('.ccard, .crow')]
      .find(el=>el.getBoundingClientRect().bottom > scTop + 4);
    if (first && first.dataset.cid){
      anchor = { cid: first.dataset.cid, sc,
                 off: Math.round(first.getBoundingClientRect().top - scTop) };
    }
  }
  ul.innerHTML = '';
  /* 入场动画：交互触发的那一次才加，渲染完就摘掉（600ms 足够最长那条播完） */
  if (animOnce){
    animOnce = false;
    ul.classList.add('anim-in');
    clearTimeout(ul._animT);
    ul._animT = setTimeout(()=>ul.classList.remove('anim-in'), 600);
  }
  /* 日志页走时间轴样式（.log .row），别的页签恢复普通列表行 */
  ul.classList.toggle('log', dTab === 'logs');

  if (dTab === 'courses'){
    /* 一门课 = 一张可展开的卡：收起时看进度，展开就是逐节任务清单。
       以前「课程」和「任务」是两个页签，同一门课要左右对照着看。 */
    _secCache.clear();
    const want = tFilter==='manual' ? 'manual' : tFilter==='fail' ? 'failed'
      : tFilter==='junk' ? 'ignored' : null;
    const statOf = new Map();
    COURSES.forEach(x=>statOf.set(String(x.id || x.name), statOfCourse(x)));
    /* 排序 + 筛选只算一次，列表和图标墙共用同一份结果 */
    const ordered = orderCourses(COURSES, statOf);
    const vis = ordered.filter(x=>courseHits(x, statOf.get(String(x.id || x.name))));
    let sumDone = 0, sumAll = 0, sumManual = 0, sumFail = 0, sumJunk = 0;
    vis.forEach(x=>{
      const s = statOf.get(String(x.id || x.name)) || {};
      sumDone += s.done || 0; sumAll += s.total || 0;
      sumManual += s.manual || 0; sumFail += s.failed || 0; sumJunk += s.ignored || 0;
    });
    /* 顶上那行说清「现在在看哪一坨」：平台 / 任务状态 + 门数与完成度 */
    const fNames = [];
    if (cPlat) fNames.push((PLATS[cPlat] || {}).name || cPlat);
    if (want) fNames.push(want === 'manual' ? '要人工' : want === 'fail' ? '失败' : '已忽略');
    if (tFilter === 'absent') fNames.push('有缺勤');
    $('#dLead').textContent = (fNames.length ? fNames.join(' · ') + ' · ' : '') +
      (vis.length + ' 门课 · 完成 ' + sumDone + ' / ' + sumAll);
    /* 「要人工 / 失败」不再在这行重复一遍：下面筛选条上已经各有一个数字，
       同一屏里三处报同一个数，读者要花力气确认它们是不是一回事。 */
    /* 默认展开哪门：正在刷的那门；没有在跑的（刚开面板 / 已停止）就展开第一门还欠任务的，
       否则一进来全是收起状态，等于把「任务」这个信息藏起来了。 */
    const runAny = vis.some(x => x.plat===cur && x.name===RUNNING_COURSE[cur]);
    /* 按渲染顺序（平台分组 + 进度）取第一门还欠账的：
       用 COURSES 原序取会撞上「默认展开的那门其实排在列表第 4 个」 */
    const firstOpenCid = runAny ? '' : (()=>{
      const f = vis.find(x=>{
        const s = statOf.get(String(x.id || x.name));
        return s && s.total > s.done;
      });
      return f ? String(f.id || f.name) : '';
    })();
    if (dView === 'icon') renderCourseCards(ul, { want, statOf, list: vis });
    else vis.forEach(x=>{
      const CP = PLATS[x.plat];
      const isRunning = x.plat===cur && x.name===RUNNING_COURSE[cur];
      const cid = String(x.id || x.name);
      const stat = statOf.get(cid);
      const hitN = want ? stat.rows.filter(r=>r.state===want).length : 0;
      const open = want ? true
        : (cTouched.has(cid) ? !!cTouched.get(cid)
          : (isRunning || (!runAny && cid === firstOpenCid)));
      const li = document.createElement('li');
      li.className = 'row crow' + (open ? ' open' : '');
      li.dataset.cid = cid;
      /* 没有进度记录 / 还没启用的课：主视图不摆，按原顺序收进侧边隐藏区 */
      const _quiet = !want && ((x.ptCounted === false) || CP.planned ||
        (!x.ptCounted && !x.total && !x.done && !stat.total));
      li.classList.toggle('quiet', _quiet);
      li.style.cursor = 'pointer';
      li.innerHTML =
        '<div class="ico">'+svgOf('book')+'</div>' +
        '<div class="txt"><div class="t1"></div>' +
          '<div class="t2"><span class="ptag"><i></i><span class="nm"></span></span><span class="tval"></span></div>' +
          '<div class="mini"><div class="track"><i></i></div><b></b></div>' +
        '</div>' +
        '<div class="side"><span class="hit"></span><span class="st"></span>' +
          '<span class="chev">'+svgOf('next',14)+'</span></div>';
      if (want) li.querySelector('.hit').textContent = hitN + ' 项';
      li.querySelector('.t1').textContent = x.name;
      const ptag = li.querySelector('.ptag');
      ptag.style.color = CP.planned ? 'var(--fg-3)' : CP.color;
      ptag.querySelector('i').style.background = CP.planned ? 'var(--fg-3)' : CP.color;
      ptag.querySelector('.nm').textContent = CP.name;
      const tvalEl = li.querySelector('.tval');
      tvalEl.textContent = (x.teacher && x.teacher!=='—' ? x.teacher + ' · ' : '') + x.upd;
      if (x.absent){
        const ab = document.createElement('b');
        ab.className = 'tabs';
        ab.textContent = ' · 缺勤 ' + x.absent + ' 次';
        tvalEl.appendChild(ab);
      }
      /* 课程进度优先用学习通官方「任务点进度」；没有任务点的课直接说清楚，
         别拿"已刷 0 节"糊弄成 0%。 */
      const hasPt = x.ptCounted === true;
      const pct = hasPt ? Math.min(100, x.ptPct || 0)
        : (x.total ? Math.min(100, Math.round(x.done/x.total*100)) : 0);
      li.querySelector('.mini .track i').style.width = pct+'%';
      /* 没有分母的课不画空轨道：一条灰线横在行里像分隔线，反而添乱 */
      li.classList.toggle('nobar', !(hasPt || x.total));
      /* 没有任务点的课右侧已经写了「不计进度」，行里不再重复一行小字 */
      li.classList.toggle('noline', x.ptCounted === false);
      /* 同上：绿色进度条 = 真在跑。停了还留一条绿，跟右边的"已停止"打架 */
      li.querySelector('.mini .track').className = 'track' +
        (isRunning && V && V.s && V.s.running && !V.s.paused && !liveDead() ? ' live'
          : (x.st==='done' ? ' done' : ''));
      /* 剩余时间：按平台倍速折算，让人一眼看出先刷哪门 */
      const rem = Math.max(0, (x.total||0) - x.done);
      li.querySelector('.mini b').textContent = hasPt
        ? ('任务点 ' + (x.ptDone||0) + '/' + (x.ptTotal||0) + ' · ' + pct + '%')
        : (x.ptCounted === false ? '无任务点 · 不计进度'
          : (!x.total
              ? (MODE==='live'
                  ? (x.done ? '已刷完 ' + x.done + (x.plat==='yuketang' ? ' 份' : ' 节') : '还没开始刷')
                  : '未接入')
              : (rem>0 ? '剩 '+rem+(x.plat==='yuketang'?' 份':' 节')+' · '+fmtLeft(rem*AVG_SECTION_MIN/CP.rate)
                       : (x.done+'/'+x.total+(x.plat==='yuketang'?' 份':' 节')+' · 齐了'))));
      const stEl = li.querySelector('.st');
      /* 当前课的灯跟主状态走：驱动停了就不能给绿色"已停止" */
      const runningNow = isRunning && V && V.s && V.s.running && !liveDead();
      if (x.ptCounted === false){ stEl.textContent = '不计进度'; stEl.className = 'st off'; }
      else if (x.ptCounted === true && (x.ptPct || 0) >= 100){ stEl.textContent = '已刷完'; stEl.className = 'st done'; }
      else {
        stEl.textContent = isRunning ? playWord(V) : (STATE_W[x.st]||'待刷');
        stEl.className = 'st ' + (isRunning ? (runningNow ? 'running' : 'off') : x.st);
      }
      li.onclick = ()=>{
        if (CP.planned){ toast('「'+CP.name+'」下一批接入'); return; }
        /* 筛选态下不翻折：展开的是命中项，收起/展开交给筛选条 */
        if (want) return;
        focusCid = cid;
        detailJumped = '';
        /* 收起：先把高度过渡到 0，再重画（直接重画会让动画来不及跑） */
        const body = li.nextElementSibling;
        if (open && body && body.classList.contains('crow-wrap')){
          body.classList.remove('open');
          clearTimeout(collapseTimer);
          collapseTimer = setTimeout(()=>{
            cTouched.set(cid, false);
            detailJumped = '';
            renderDetail();
          }, 190);
          return;
        }
        clearTimeout(collapseTimer);
        animOpenCid = cid;              // 告诉渲染：这一门要做入场
        cTouched.set(cid, true);
        renderDetail();
      };
      kbdRow(li);
      ul.appendChild(li);
      if (!open) return;

      /* ---- 展开层：按 1.x / 2.x 分章，章节可再折叠 ----
         外面包一层 .crow-wrap：0fr → 1fr 做高度过渡，收起时也有动画。
         animOpenCid 命中才从 0 起播，否则直接 open ——
         不然每秒轮询重画时，展开的课会一直重播入场。 */
      const animateIn = (animOpenCid === cid);
      if (animateIn) animOpenCid = '';
      const wrapEl = document.createElement('li');
      wrapEl.className = 'crow-wrap' + (animateIn ? '' : ' open');
      const inner = document.createElement('ul');
      inner.className = 'crow-body';
      wrapEl.appendChild(inner);
      /* 雨课堂：一键选定这门课按章节刷（把标签跳到该课目录并交给驱动接管） */
      if (x.plat === 'yuketang' && MODE === 'live'){
        const bar = document.createElement('li');
        bar.className = 'row crow-sub pick-bar';
        const pbtn = document.createElement('button');
        pbtn.className = 'btn pick-btn';
        pbtn.textContent = '▶ 按章节刷这门';
        pbtn.title = '跳到这门课的目录，按章节顺序自动刷 PPT；测验/考试会标出来留给你手动做';
        pbtn.onclick = (ev)=>{
          ev.stopPropagation();
          pbtn.disabled = true;
          pbtn.textContent = '正在切换…';
          fetch('/control?cmd=pick_course&target=' + encodeURIComponent(cid))
            .then(r=>r.json()).then(j=>{
              toast((j && j.msg) || ((j && j.ok) ? '已开始刷这门课' : '切换失败'));
              if (!(j && j.ok)){ pbtn.disabled = false; pbtn.textContent = '▶ 按章节刷这门'; }
            }).catch(()=>{
              toast('切换失败：看板服务没响应');
              pbtn.disabled = false;
              pbtn.textContent = '▶ 按章节刷这门';
            });
        };
        bar.appendChild(pbtn);
        if (x.absent){
          const ab = document.createElement('span');
          ab.className = 'st fail';
          ab.textContent = '缺勤 ' + x.absent + ' 次 / 考勤 ' + (x.attend || '?');
          ab.title = '课堂考勤有缺勤，去成绩页看明细';
          bar.appendChild(ab);
        }
        inner.appendChild(bar);
      }
      ul.appendChild(wrapEl);
      const secs = stat.rows.filter(r=>!want || r.state===want);
      const curSecName = isRunning && MODE==='live'
        ? (((V.s.memory || {}).current) || ((V.s.course || {}).current_section) || '')
        : '';
      const curCh = chapOf(curSecName);
      const _chMap = new Map();
      secs.forEach(t=>{
        if (t.state === 'ignored' && !want) return;   // 垃圾条目只在「已忽略」里露
        const ch = chapOf(t.name);
        if (!_chMap.has(ch)) _chMap.set(ch, {ch, rows: [], names: new Set()});
        const grp = _chMap.get(ch);
        /* 状态里偶尔会把同一节报两遍（驱动换节/重连）：同名只留第一条 */
        if (t.name && grp.names.has(t.name)) return;
        if (t.name) grp.names.add(t.name);
        grp.rows.push(t);
      });
      const chapters = [..._chMap.values()].sort((a, b)=>{
        const av = a.ch === '' ? 1e9 : parseInt(a.ch, 10);
        const bv = b.ch === '' ? 1e9 : parseInt(b.ch, 10);
        return av - bv;
      });
      const ownerKey = 'c:' + cid;
      /* 默认展开哪一章：进度所在的那一章，而不是永远开第一章。
         以前固定开第一章，遇到「第一章全刷完」的课，展开后一屏全是绿色已完成，
         真正要处理的下一章反而收着，等于没展开。 */
      const undoneCh = (()=>{
        const hit = chapters.find(cp=>cp.rows.some(t=>t.state!=='done'));
        return hit ? hit.ch : '';
      })();
      chapters.forEach((chp, chIdx)=>{
        const doneN = chp.rows.filter(t=>t.state==='done').length;
        const manualN = chp.rows.filter(t=>t.state==='manual').length;
        const failN = chp.rows.filter(t=>t.state==='failed').length;
        const hasFail = failN > 0;
        const allDone = chp.rows.length > 0 && doneN === chp.rows.length && isRunning;
        /* 当前课：开正在刷的那章；别的课：开第一个还有欠账的章；失败章一律开着。
           筛选态全开，免得「能看到几条」还要再点两下 */
        const defOpen = want ? true
          : (chapters.length <= 1 ? true
            : (chp.ch === curCh || hasFail || chp.ch === undoneCh));
        if (chapters.length > 1){
          /* 雨课堂的粒度是「份课件」不是「节」，单位跟着平台走 */
          const unit = x.plat === 'yuketang' ? '份' : '节';
          const h = chapHeadEl(ownerKey, chp.ch, doneN, chp.rows.length, defOpen,
            chp.ch === curCh ? '现在这里' : '', unit,
            {allDone, manual: manualN, failed: failN});
          h.li.classList.add('crow-sub');
          inner.appendChild(h.li);
          if (!h.open) return;
        }
        chp.rows.forEach(t=>{
          let w = SEC_W[t.state] || ['待执行',''];
          /* 「执行中」必须真的在刷：进程活着但被暂停（等你登录/手动暂停）时，
             标成执行中会让人以为还在推进（2026-12-12 真机：登录过期后
             列表整排挂着「执行中」，hero 却写着「等你登录」）。 */
          const liveNow = !!(isRunning && V && V.s && V.s.running
                             && !V.s.paused && !V.s.needs_login && !liveDead());
          if (!liveNow && t.state === 'in_progress') w = ['未完成',''];
          const row = document.createElement('li');
          row.className = 'row crow-sub s-' + String(t.state || 'pending').replace('_', '-');
          row.dataset.chap = chp.ch;
          /* 只标真正在刷的那一节；老失败记录别也亮成“当前”。
             雨课堂任务名带「（12/108页）」后缀而 current_section 是纯标题，
             精确相等永远匹配不上（2026-12-12 前端调研）——比对前先剥页码后缀 */
          const stripPages = n => String(n || '').replace(/（\s*\d+\s*\/\s*\d+\s*页?\s*）\s*$/, '').trim();
          const nowRow = liveNow && ((curSecName && (t.name === curSecName
              || stripPages(t.name) === stripPages(curSecName)
              || stripPages(t.name).startsWith(stripPages(curSecName))))
            || (!curSecName && t.state === 'in_progress'));
          if (nowRow){
            row.classList.add('now-row');
            /* 目录状态可能还没跟上，但这一节确实在刷：
               别在“执行中”的行右侧写“待执行”，自己打自己 */
            if (!['done','manual','failed'].includes(t.state)) w = ['执行中','running'];
          }
          /* 要人工的测验/作业，右侧给一个「打开」：点了直接在浏览器里点开那一节 */
          const canOpen = t.state === 'manual' && /测验|作业|考试/.test(t.name || '');
          /* 雨课堂的任务名自带「（12/108页）」：拆出来单独成列，
             名字不再又长又挤，右侧也有一列可读的数字（2026-12-12） */
          const pgM = String(t.name || '').match(/（\s*(\d+)\s*\/\s*(\d+)\s*页?\s*）\s*$/);
          const dispName = pgM ? String(t.name).replace(pgM[0], '').trim() : t.name;
          row.innerHTML =
            '<div class="ico">'+svgOf(t.state==='done'?'done':(t.state==='in_progress'?'prog':(t.state==='failed'?'x':'pend')))+'</div>' +
            '<div class="txt"><div class="t1"></div>' + (t.reason?'<div class="t2"><span class="tval"></span></div>':'') + '</div>' +
            '<span class="pg">' + (pgM ? pgM[1] + ' / ' + pgM[2] + ' 页' : '') + '</span>' +
            '<div class="side">' + (canOpen?'<button class="topen" type="button">打开</button>':'') +
              '<span class="st"></span></div>';
          row.querySelector('.t1').textContent = dispName;
          row.querySelector('.t1').title = t.name;
          if (t.reason) row.querySelector('.tval').textContent = t.reason;
          row.querySelector('.st').textContent = w[0] || (t.state==='more'?'—':(t.state==='none'?'—':''));
          row.querySelector('.st').className = 'st ' + w[1];
          /* 「还没读到清单」的占位行不是真小节：右侧那个孤零零的「—」看着像加载失败 */
          if (t.state === 'none'){
            row.classList.add('ph');
            row.querySelector('.side').hidden = true;
          }
          if (canOpen){
            const ob = row.querySelector('.topen');
            ob.onclick = (ev)=>{ ev.stopPropagation(); openQuizItem(t.name, ob); };
          }
          inner.appendChild(row);
        });
      });
      if (want && !secs.length){
        const e = document.createElement('li');
        e.className = 'row ghost crow-sub';
        e.textContent = '这门课没有要人工的';
        inner.appendChild(e);
      }
      /* 入场：先把 0fr 这个起点刷进样式计算，再切到 1fr，过渡才有起点。
         少了这次强制 reflow，插入和改类同属一次样式计算，浏览器直接跳到终态 */
      if (animateIn){
        void wrapEl.offsetHeight;
        requestAnimationFrame(()=>wrapEl.classList.add('open'));
      }
    });
    syncQuietDrawer();
  }

  else if (dTab === 'logs'){
    $('#dLead').textContent = '运行记录';
    /* 拦截记录和驱动动作同级同卡片：统一换成时间戳排序，新在上 */
    const evs = (S.s.events||[]).map(e=>{
      const st = S.s.ts ? new Date(S.s.ts*1000) : new Date();
      const p = (e.t||'0:0:0').split(':').map(n=>+n||0);
      const ts = new Date(st.getFullYear(), st.getMonth(), st.getDate(), p[0]||0, p[1]||0, p[2]||0).getTime()/1000;
      return {ts, t: e.t||'', a: e.a||''};
    });
    const PNAME = {chaoxing: '学习通', uooc: '优课'};
    (S.s.risk&&S.s.risk.records||[]).forEach(r=>{
      const bits = [(PNAME[r.plat]||r.plat||'平台') + '拦下来了 · ' + (r.rate!=null?r.rate:'?') + ' 倍速'];
      if (r.gap_min != null) bits.push('离上次 ' + (r.gap_min>=60 ? Math.floor(r.gap_min/60)+' 小时 '+Math.round(r.gap_min%60)+' 分' : Math.round(r.gap_min)+' 分'));
      bits.push(r.handling_min != null ? ('你 '+r.handling_min+' 分搞定') : '还没处理完');
      const d = new Date(r.ts*1000);
      const today = S.s.ts && new Date(S.s.ts*1000).toDateString() === d.toDateString();
      const md = ('0'+(d.getMonth()+1)).slice(-2)+'-'+('0'+d.getDate()).slice(-2)+' ';
      evs.push({ts: r.ts, t: (today ? '' : md) + ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2)+':'+('0'+d.getSeconds()).slice(-2),
                a: '被平台拦截（9010 验证）· ' + bits.join(' · ')});
    });
    const discEvs = (window.DISC_STATE && Array.isArray(window.DISC_STATE.events))
      ? window.DISC_STATE.events : [];
    discEvs.forEach(e=>{
      if (!e || !e.msg) return;
      const lv = e.level === 'err' ? ' lv-err'
        : (e.level === 'warn' ? ' lv-warn' : (e.level === 'ok' ? ' lv-ok' : ''));
      evs.push({ts: Number(e.ts || 0), t: e.t || '', a: '【讨论】' + e.msg, lv});
    });
    evs.sort((x,y)=>y.ts-x.ts);
    evs.forEach(e=>{
      const li = document.createElement('li');
      li.className = 'row' + (e.lv !== undefined ? e.lv
        : (e.a.indexOf('被平台拦截')===0 ? ' lv-err' : logLevel(e.a)));
      li.innerHTML = '<span class="th"></span><span class="tt"></span>';
      li.querySelector('.th').textContent = e.t;
      li.querySelector('.tt').textContent = e.a;
      ul.appendChild(li);
    });
    /* 一条都没有时给个空态，别让用户对着白板猜是坏了还是没开工 */
    if (!evs.length){
      ul.innerHTML = '<li class="row ghost">暂无记录</li>';
    }
  }
  /* 筛选/排序后：把原先顶上看得到的那张卡放回同样的屏幕位置 */
  if (anchor){
    const hit = [...ul.querySelectorAll('.ccard, .crow')]
      .find(el=>el.dataset.cid === anchor.cid);
    if (hit){
      const sc = anchor.sc;
      const scTop = sc.getBoundingClientRect ? sc.getBoundingClientRect().top : 0;
      const dy = hit.getBoundingClientRect().top - scTop;
      sc.scrollTop = Math.max(0, sc.scrollTop + dy - anchor.off);
    }
    /* 锚点被筛掉了就不动它：让浏览器自己夹到合法范围，别强行归零再弹一次 */
  }
  /* 统一按“当前真正画出来的那一行”定位：
     不再依赖分组里有没有 current 字段，数据晚到、切页签都能补上。 */
  if (dTab === 'courses' && !anchor) jumpListToNow();
  renderTF(S);
  requestAnimationFrame(()=>markScroll(ul));
}
function jumpListToNow(){
  const ul = $('#dList');
  if (!ul) return;
  const now = ul.querySelector('.row.now-row') || ul.querySelector('.chap-hd.now');
  if (!now) return;
  const t1 = now.querySelector('.t1');
  const cht = now.querySelector('.cht');
  jumpDetailNow('dom|' + dTab + '|' + (t1 ? t1.textContent : (cht ? cht.textContent : '')));
}

/* 列表还有更多时底部渐隐。
   之前最后一张卡被容器下沿硬切一半，看着像没渲染完；淡出读作"下面还有"。 */
function markScroll(el){
  if (!el) return;
  const over = el.scrollHeight - el.clientHeight > 6;
  el.classList.toggle('scrollable', over);
  el.classList.toggle('atend', over && (el.scrollHeight - el.scrollTop - el.clientHeight) < 8);
}
/* 任务页过滤小条：全部 / 要人工 / 失败 / 已忽略 + 课程下拉，点了立刻只看这一路。
   垃圾判定/去重在驱动那边做完（数据只有一处真相），这里只负责显示。 */
function groupNameOf(g){
  const reg = liveData.names && liveData.names[String(g.key||'')];
  if (reg) return reg;
  if (g.name) return g.name;
  const sc = (liveData.courses && liveData.courses.scanned) || [];
  const hit = sc.find(x => String(x.courseid) === String(g.key||''));
  return (hit && (hit.name || hit.course_name)) || ('课程 ' + (g.key || ''));
}
function taskGroupsOf(st){
  let gs = [];
  if ((st.task_groups||[]).length) gs = st.task_groups;
  else if ((st.tasks||[]).length){
    gs = [{name: st.course_name || RUNNING_COURSE[cur] || '当前课程',
           platform: st.platform || (PLATS[cur]||{}).name || '',
           tasks: st.tasks}];
  }
  /* 同一个平台会把同一门课同时写成真实课程 id 和 default/当前课程 两份，
     两份的小节几乎一样，界面上就会多出一门“当前课程”，进度还是旧的。
     按小节名重合度去重，保留带真实 key 的那份。 */
  const out = [];
  gs.forEach(g=>{
    const names = new Set((g.tasks||[]).map(x=>x.name).filter(Boolean));
    const generic = String(g.key||'') === 'default' || String(g.name||'') === '当前课程';
    let dupAt = -1;
    out.forEach((o, i)=>{
      if (dupAt >= 0) return;
      if (String(o.key||'') === String(g.key||'')) { dupAt = i; return; }
      const on = new Set((o.tasks||[]).map(x=>x.name).filter(Boolean));
      if (!names.size || !on.size) return;
      let hit = 0;
      names.forEach(n=>{ if (on.has(n)) hit++; });
      if (hit >= Math.min(names.size, on.size) * 0.9) dupAt = i;
    });
    if (dupAt < 0){ out.push(g); return; }
    /* 真实课程 id 优先于 default / “当前课程” 这份占位数据 */
    const oldGeneric = String(out[dupAt].key||'') === 'default'
      || String(out[dupAt].name||'') === '当前课程';
    if (generic && !oldGeneric) return;
    if (!generic && oldGeneric) out[dupAt] = g;
  });
  return out;
}
/* 课程页的过滤小条：全部 / 要人工 / 失败 / 已忽略 + 展开/收起。
   以前「任务」页才有这条，课程页只能一门一门点进去看；合并后它是课程页的一部分。
   垃圾判定/去重在驱动那边做完（数据只有一处真相），这里只负责显示。 */
function renderTF(S){
  const bar = $('#tFilters');
  if (dTab !== 'courses'){ bar.hidden = true; bar.dataset.sig = ''; return; }

  /* 排序下拉只绑一次；值跟着 cSort 走 */
  const sel = $('#cSortSel');
  if (sel){
    if (!sel.dataset.wired){
      sel.dataset.wired = '1';
      sel.onchange = ()=>{
        cSort = sel.value || 'default';
        detailJumped = '';
        animOnce = true;
        anchorNext = true;    /* 排序换了也保持原位 */
        renderDetail();
      };
    }
    if (sel.value !== cSort) sel.value = cSort;
  }

  /* 计数按「其它维度」算：平台数忽略平台本身，状态数带上平台筛选 */
  const stats = new Map();
  COURSES.forEach(c=>stats.set(String(c.id || c.name), statOfCourse(c)));
  const countPlat = (p)=>{
    let n = 0;
    COURSES.forEach(c=>{
      if (c.plat !== p) return;
      const st = stats.get(String(c.id || c.name)) || {};
      if (tFilter === 'manual' && !st.manual) return;
      if (tFilter === 'fail' && !st.failed) return;
      if (tFilter === 'junk' && !st.ignored) return;
      if (tFilter === 'absent' && !c.absent) return;
      n++;
    });
    return n;
  };
  const inPlat = COURSES.filter(c=>!cPlat || c.plat === cPlat)
    .map(c=>({ c, st: stats.get(String(c.id || c.name)) || {} }));
  const sum = k => inPlat.reduce((n, o)=>n + (o.st[k] || 0), 0);
  const cAll = sum('total'), cMan = sum('manual'), cFail = sum('failed'), cJunk = sum('ignored');
  /* 「全部」是清空所有筛选，它的数字永远看全局，不跟着平台筛选缩小 */
  const gAll = [...stats.values()].reduce((n, st)=>n + (st.total || 0), 0);
  const cAbsent = inPlat.filter(o=>o.c.absent).length;
  const platKeys = PLAT_ORDER.filter(p=>PLATS[p]).slice().sort((a, b)=>{
    if (a === cur) return -1;
    if (b === cur) return 1;
    return countPlat(b) - countPlat(a);
  });

  const sig = ['tf', dView, cPlat, tFilter, cAll, cMan, cFail, cJunk, cAbsent,
    platKeys.map(p=>p + countPlat(p)).join('.')].join('|');
  if (bar.dataset.sig === sig) return;
  bar.dataset.sig = sig;
  bar.hidden = false;
  bar.innerHTML = '';

  const chip = (label, n, on, fn, cls)=>{
    const b = document.createElement('button');
    b.className = (on ? 'on ' : '') + (cls || '');
    b.innerHTML = label + (n == null ? '' : '<span class="n"></span>');
    if (n != null) b.querySelector('.n').textContent = n;
    b.onclick = fn;
    return b;
  };
  const group = (lab)=>{
    const g = document.createElement('span');
    g.className = 'tf-group';
    if (lab){
      const l = document.createElement('span');
      l.className = 'tf-lab';
      l.textContent = lab;
      g.appendChild(l);
    }
    return g;
  };
  const pick = (plat, task)=>{
    cPlat = plat || '';
    tFilter = task || 'all';
    detailJumped = '';
    animOnce = true;
    anchorNext = true;      /* 筛选变化后保持滚动位置，不弹回顶部 */
    renderDetail();
  };

  /* 状态组：全部 / 要人工 / 失败 / 已忽略 / 有缺勤（点亮的再点一次 = 取消） */
  const gs = group('状态');
  gs.appendChild(chip('全部', gAll, !cPlat && tFilter === 'all', ()=>pick('', 'all')));
  if (cMan) gs.appendChild(chip('要人工', cMan, tFilter === 'manual',
    ()=>pick(cPlat, tFilter === 'manual' ? 'all' : 'manual')));
  if (cFail) gs.appendChild(chip('失败', cFail, tFilter === 'fail',
    ()=>pick(cPlat, tFilter === 'fail' ? 'all' : 'fail')));
  if (cJunk) gs.appendChild(chip('已忽略', cJunk, tFilter === 'junk',
    ()=>pick(cPlat, tFilter === 'junk' ? 'all' : 'junk')));
  if (cAbsent) gs.appendChild(chip('缺勤', cAbsent + ' 门', tFilter === 'absent',
    ()=>pick(cPlat, tFilter === 'absent' ? 'all' : 'absent'), 'tf-warn'));
  bar.appendChild(gs);

  /* 平台组：只有真有几门才出，避免一排 0 */
  const gp = group('平台');
  let platShown = 0;
  platKeys.forEach(p=>{
    const n = countPlat(p);
    if (!n && cPlat !== p) return;
    const CP = PLATS[p];
    platShown++;
    const b = chip(CP.name, n, cPlat === p, ()=>pick(cPlat === p ? '' : p, tFilter));
    b.style.setProperty('--chip', CP.color);
    b.className += ' tf-plat';
    gp.appendChild(b);
  });
  if (platShown) bar.appendChild(gp);

  if (cPlat || tFilter !== 'all'){
    bar.appendChild(chip('清除筛选', null, false, ()=>pick('', 'all'), 'tf-clear'));
  }

  /* 展开/收起全部：挂在第一行（和排序/视图一排），筛选行保持干净。
     图标视图没有展开概念，直接不出 */
  const wb = bar.parentElement;
  if (wb) wb.querySelectorAll('.tf-acts').forEach(n=>n.remove());
  if (dView !== 'icon' && wb){
    const acts = document.createElement('span');
    acts.className = 'tf-acts';
    const exp = document.createElement('button');
    exp.className = 'tf-allbtn';
    exp.textContent = '展开';
    exp.onclick = ()=>{
      COURSES.forEach(c=>cTouched.set(String(c.id || c.name), true));
      detailJumped = '';
      renderDetail();
    };
    const col = document.createElement('button');
    col.className = 'tf-allbtn';
    col.textContent = '收起';
    col.onclick = ()=>{
      COURSES.forEach(c=>cTouched.set(String(c.id || c.name), false));
      detailJumped = '';
      renderDetail();
    };
    acts.appendChild(exp); acts.appendChild(col);
    wb.appendChild(acts);
  }
}
/* 视图切换（列表 / 图标）：只在课程页出现。
   点了不重画整页，只让签名带上 dView 后走 renderDetail，滚动位置重置到顶部。 */
function renderViewSeg(){
  wireCourseDlg();
  const seg = $('#dViewSeg');
  if (!seg) return;
  const show = dTab === 'courses';
  seg.hidden = !show;
  if (!show) return;
  if (!seg.dataset.wired){
    seg.dataset.wired = '1';
    /* Esc 收起原地展开的卡（卡片自身失焦时也能用） */
    document.addEventListener('keydown', e=>{
      if (e.key === 'Escape' && courseDlgCid) closeCourseDlg();
    });
    seg.addEventListener('click', e=>{
      const b = e.target.closest('button[data-v]');
      if (!b || b.dataset.v === dView) return;
      dView = b.dataset.v === 'icon' ? 'icon' : 'list';
      try { localStorage.setItem('dview2', dView); } catch(err){}
      detailJumped = '';
      const dl = $('#dList');
      if (dl) dl.scrollTop = 0;
      animOnce = true;
      renderDetail();
    });
  }
  seg.querySelectorAll('button[data-v]').forEach(b=>{
    const on = b.dataset.v === dView;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}
/* 图标视图：一屏多看的课程卡。
   点卡进入「二级页」——整页换成这门课的详情（返回 / 进度 / 章节折叠清单），
   不往卡片墙里插块，也不跳去列表；要用原列表就在详情里点「在列表里打开」。
   环 40px 贴着字号走（<64px 不往环里塞百分比文字，数字放环左侧做主读数）。 */
function renderCourseCards(ul, ctx){
  const { want, statOf } = ctx;
  const list = (ctx.list || sortCourses(COURSES)).filter(x=>{
    const CP = PLATS[x.plat] || {};
    const stat = statOf.get(String(x.id || x.name));
    /* 和列表同一条隐藏规则：没进度记录 / 还没接入的课，主视图不摆
       （排序和平台/状态筛选已由 renderDetail 统一算好传进来） */
    const quiet = !want && ((x.ptCounted === false) || CP.planned ||
      (!x.ptCounted && !x.total && !x.done && !(stat && stat.total)));
    return !quiet;
  });
  ul.innerHTML = '';
  if (!list.length){
    const g = document.createElement('li');
    g.className = 'row ghost';
    const filtered = !!(want || cPlat || tFilter !== 'all');
    g.textContent = filtered ? '这个筛选下没有课' : '还没读到课程数据 · 开一轮刷课就会列出来';
    ul.appendChild(g);
    return;
  }
  /* 入场时逐张错开 16ms（最多 15 张），像"铺开"而不是一次性弹出来；
     轮询重画的那些次没有 anim-in，不设 delay，不会迟滞 */
  const stagger = ul.classList.contains('anim-in');
  list.forEach((x, i)=>{
    const stat = statOf.get(String(x.id || x.name)) ||
      { rows: [], done: 0, total: 0, manual: 0, failed: 0, ignored: 0 };
    const el = iconCardEl(x, stat);
    if (stagger){
      const d = Math.min(i, 14) * 16;
      el.style.animationDelay = d + 'ms';
      paintRingIn(el, d);        // 环跟着卡片一起长出来
    }
    ul.appendChild(el);
  });
}
/* 一门课在图标视图里的口径（卡片和二级页共用，避免两边各说各话） */
function courseBrief(x, stat, CP){
  const isRunning = x.plat === cur && x.name === RUNNING_COURSE[cur];
  const runningNow = isRunning && V && V.s && V.s.running && !V.s.paused && !liveDead();
  const hasPt = x.ptCounted === true;
  const pct = hasPt ? Math.min(100, x.ptPct || 0)
    : (x.total ? Math.min(100, Math.round(x.done / x.total * 100)) : 0);
  const doneAll = hasPt ? pct >= 100 : (x.total > 0 && x.done >= x.total);
  /* 课件齐但还有作业/测验没做，不能报「已刷完」——那是"永远到不了 100%"的老毛病 */
  const cleanDone = doneAll && !stat.manual && !stat.failed;
  const doneCnt = hasPt ? (x.ptDone || 0) : (x.done || 0);
  const allCnt = hasPt ? (x.ptTotal || 0) : (x.total || 0);
  const unit = x.plat === 'yuketang' ? '份' : '节';
  const rem = Math.max(0, allCnt - doneCnt);

  /* 语义色：绿=运行/完成，橙=要人工/缺勤，红=出错，灰=没开刷；
     有进度但没在跑也没出事的用强调蓝。优先级 失败 > 正在跑 > 待办 > 齐了。 */
  let tone = 'info', word = '待刷', pulse = false;
  if (stat.failed){ tone = 'err'; word = stat.failed + ' 项失败'; }
  else if (isRunning){
    const w = playWord(V);
    word = w;
    if (w === '播放中'){ tone = 'ok'; pulse = true; }
    else if (w === '已停止'){ tone = 'off'; }
    else { tone = 'warn'; }
  }
  else if (stat.manual){ tone = 'warn'; word = stat.manual + ' 项要人工'; }
  else if (cleanDone){ tone = 'ok'; word = '已刷完'; }
  else if (x.absent){ tone = 'warn'; word = '缺勤 ' + x.absent + ' 次'; }
  else if (x.st === 'paused'){ tone = 'warn'; word = '已暂停'; }
  else if (!allCnt){ tone = 'off'; word = '没读到进度'; }

  const ringStroke = tone === 'ok' ? 'url(#gOkG)'
    : tone === 'warn' ? 'url(#gWarnG)'
      : tone === 'err' ? 'var(--err)'
        : tone === 'off' ? 'var(--fg3)' : 'var(--info)';
  return { isRunning, runningNow, pct, doneAll, cleanDone, doneCnt, allCnt,
           unit, rem, tone, word, pulse, ringStroke };
}
/* 环形进度的一段 SVG（尺寸/线宽成对给，环径跟字号走） */
function ringSvgHtml(size, strokeW, pct, ringStroke){
  const R = (size - strokeW) / 2;
  const C = 2 * Math.PI * R;
  const off = (C * (1 - pct / 100)).toFixed(1);
  const cap = (pct > 0 && pct < 10) ? ' butt' : '';
  return '<svg width="' + size + '" height="' + size + '" viewBox="0 0 ' + size + ' ' + size + '">' +
    '<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + R +
      '" fill="none" stroke="var(--track)" stroke-width="' + strokeW + '"/>' +
    '<circle class="arc' + cap + '" cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + R +
      '" fill="none" stroke="' + ringStroke + '" stroke-width="' + strokeW +
      '" stroke-linecap="round" stroke-dasharray="' + C.toFixed(1) +
      '" stroke-dashoffset="' + off + '"/>' +
    '</svg>';
}
/* 环入场：先把 dashoffset 拉成整段长度（看起来 0%），下一帧放回目标值，
   靠 .arc 自带的 0.55s transition 把弧"画"出来。
   只在用户交互那一次调用——轮询重画不调，否则每 2 秒所有环都重长一遍。 */
function paintRingIn(root, delay){
  if (!root) return;
  try { if (matchMedia('(prefers-reduced-motion: reduce)').matches) return; } catch(e){}
  const arcs = root.querySelectorAll('.cc-ring .arc, .cdlg-gauge .arc');
  arcs.forEach(a=>{
    const full = a.getAttribute('stroke-dasharray');
    const target = a.getAttribute('stroke-dashoffset');
    if (!full || target == null) return;
    const d = delay || 0;
    a.style.transitionDelay = d + 'ms';
    a.style.strokeDashoffset = full;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      a.style.strokeDashoffset = target;
      setTimeout(()=>{
        a.style.transitionDelay = '';
        a.style.strokeDashoffset = '';   // 回落属性值，跟内联同一个数，不会跳
      }, 700 + d);
    }));
  });
}
function iconCardEl(x, stat){
  const CP = PLATS[x.plat] || { name: x.plat || '—', color: '#94a3b8', rate: 1 };
  const cid = String(x.id || x.name);
  const b = courseBrief(x, stat, CP);
  const card = document.createElement('li');
  card.className = 'ccard' + (b.runningNow ? ' live' : '');
  card.dataset.cid = cid;
  card.tabIndex = 0;
  card.setAttribute('role', 'button');
  card.setAttribute('aria-label', x.name + ' 进度 ' + b.pct + '% ' + b.word + '，进入详情');

  const metaBits = [];
  if (x.teacher && x.teacher !== '—') metaBits.push(x.teacher);
  if (b.allCnt) metaBits.push(b.doneCnt + '/' + b.allCnt + ' ' + b.unit);

  card.innerHTML =
    '<div class="cc-top">' +
      '<div class="cc-id">' +
        '<span class="cc-plat"><i></i><span class="nm"></span></span>' +
        '<div class="cc-name"></div>' +
        '<div class="cc-meta"></div>' +
      '</div>' +
      '<div class="cc-gauge">' +
        (b.cleanDone
          ? '<div class="ccb"><svg viewBox="0 0 24 24"><path d="M4 12.5l5.2 5.2L20 6.5"/></svg></div>'
          : '<div class="cc-pv">' + b.pct + '<span class="pc">%</span></div>') +
        '<div class="cc-ring">' + ringSvgHtml(40, 4, b.pct, b.ringStroke) + '</div>' +
      '</div>' +
    '</div>' +
    '<div class="cc-div"></div>' +
    '<div class="cc-foot">' +
      '<span class="cc-st ' + b.tone + (b.pulse ? ' cc-pulse' : '') + '"><i></i><span class="w"></span></span>' +
      '<span class="cc-eta"></span>' +
    '</div>';

  const platEl = card.querySelector('.cc-plat');
  platEl.style.color = CP.planned ? 'var(--fg-3)' : CP.color;
  platEl.querySelector('.nm').textContent = CP.name;
  const nameEl = card.querySelector('.cc-name');
  nameEl.textContent = x.name;
  nameEl.title = x.name;
  card.querySelector('.cc-meta').textContent = metaBits.join(' · ') || '—';
  card.querySelector('.cc-st .w').textContent = b.word;
  card.querySelector('.cc-eta').textContent = b.allCnt && b.rem > 0
    ? ('剩 ' + b.rem + ' ' + b.unit + ' · ' + fmtLeft(b.rem * AVG_SECTION_MIN / (CP.rate || 1)))
    : '';
  if (x.ptCounted === false) card.querySelector('.cc-eta').textContent = '不计进度';

  const enter = ()=>{
    if (CP.planned){ toast('「' + CP.name + '」下一批接入'); return; }
    openCourseDlg(cid, card);
  };
  card.onclick = enter;
  card.onkeydown = e=>{
    if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); enter(); }
  };
  return card;
}
/* 弹出式课程详情：卡片墙还在后面，关掉回原处。
   head 放平台 + 课名；body = 进度环 + 数字带 + 操作 + 章节折叠目录。
   弹层用 <details> 折叠章节，状态在 DOM 里；轮询不重画它，开合不会被打断。 */
function openCourseDlg(cid, fromEl){
  const x = COURSES.find(c=>String(c.id || c.name) === cid);
  if (!x) return;
  const stat = statOfCourse(x);
  const CP = PLATS[x.plat] || { name: x.plat || '—', color: '#94a3b8', rate: 1 };
  courseDlgCid = cid;

  const platEl = $('#cdPlat');
  platEl.style.color = CP.planned ? 'var(--fg-3)' : CP.color;
  platEl.querySelector('i').style.background = 'currentColor';
  $('#cdPlatNm').textContent = CP.name;
  $('#cdTitle').textContent = x.name;
  $('#cdTitle').title = x.name;

  /* 进度环放进标题行（右侧），下面正文从 meta 开始，不再有一段 70px 空心 */
  const gauge = $('#cdGauge');
  if (gauge){
    const gb = courseBrief(x, stat, CP);
    gauge.innerHTML = (gb.cleanDone ? '' : '<span class="cdlg-pv">' + gb.pct +
      '<span class="pc">%</span></span>') + ringSvgHtml(56, 6, gb.pct, gb.ringStroke);
    paintRingIn(gauge, 60);      // 详情环从 0 画到进度，跟弹窗上浮错开一点
  }
  const body = $('#cdBody');
  body.innerHTML = '';
  body.appendChild(courseDetailEl(x, stat, CP));

  const dlg = $('#courseDlg');
  dlg.hidden = false;
  const box = dlg.querySelector('.dlg-box');
  if (box) box.scrollTop = 0;
  if (box && box.focus) box.focus({ preventScroll: true });

  /* 关掉后焦点回到原来那张卡，键盘用户不会掉进虚空 */
  dlg.dataset.from = fromEl ? (fromEl.dataset.cid || '') : '';
  courseDlgReturn = fromEl || null;
}
let courseDlgReturn = null;
function closeCourseDlg(){
  const dlg = $('#courseDlg');
  if (!dlg || dlg.hidden) return;
  dlg.hidden = true;
  courseDlgCid = '';
  const back = courseDlgReturn;
  courseDlgReturn = null;
  if (back && back.isConnected && back.focus){
    back.focus();
  } else if (dlg.dataset.from){
    const hit = [...document.querySelectorAll('#dList .ccard')]
      .find(n=>n.dataset.cid === dlg.dataset.from);
    if (hit && hit.focus) hit.focus();
  }
}

/* 详情内容：标题区（百分比+环）/ 数字带 / 操作 / 章节目录 */
function courseDetailEl(x, stat, CP){
  const cid = String(x.id || x.name);
  const b = courseBrief(x, stat, CP);
  const rows = stat.rows.filter(r=>r.state !== 'ignored');
  const wrap = document.createElement('div');
  wrap.className = 'cdlg';
  wrap.innerHTML =
    '<div class="cdlg-meta"></div>' +
    '<div class="drill-stats"></div>' +
    '<div class="drill-acts"></div>' +
    '<div class="cdlg-sec"><span>章节目录</span><span class="n"></span></div>' +
    '<div class="drill-list"></div>';

  /* 标题行只放「谁/多少份/什么状态」，已刷数留给下面数字带，别报两遍 */
  const meta = wrap.querySelector('.cdlg-meta');
  const bits = [];
  if (x.teacher && x.teacher !== '—') bits.push(x.teacher);
  if (b.allCnt) bits.push('共 ' + b.allCnt + ' ' + b.unit);
  meta.textContent = bits.join(' · ');
  const st = document.createElement('span');
  st.className = 'cdlg-st ' + b.tone;
  st.textContent = b.word;
  if (bits.length) meta.appendChild(document.createTextNode(' · '));
  meta.appendChild(st);

  const stats = wrap.querySelector('.drill-stats');
  const mkStat = (val, label, cls)=>{
    const d = document.createElement('div');
    d.className = 'dstat';
    d.innerHTML = '<b class="' + (cls || '') + '"></b><span></span>';
    d.querySelector('b').textContent = val;
    d.querySelector('span').textContent = label;
    stats.appendChild(d);
  };
  mkStat(String(b.doneCnt), '已刷（' + b.unit + '）', 'ok');
  mkStat(String(b.rem), '还剩（' + b.unit + '）');
  if (b.rem > 0) mkStat(fmtLeft(b.rem * AVG_SECTION_MIN / (CP.rate || 1)), '预计刷完');
  if (x.absent) mkStat('缺勤 ' + x.absent + ' 次', '考勤', 'warn');

  const acts = wrap.querySelector('.drill-acts');
  if (x.plat === 'yuketang' && MODE === 'live'){
    const p = document.createElement('button');
    p.type = 'button';
    p.className = 'primary';
    p.textContent = '▶ 按章节刷这门';
    p.title = '跳到这门课的目录，按章节顺序自动刷 PPT；测验/考试会标出来留给你手动做';
    p.onclick = ()=>{
      p.disabled = true;
      p.textContent = '正在切换…';
      fetch('/control?cmd=pick_course&target=' + encodeURIComponent(cid))
        .then(r=>r.json()).then(j=>{
          toast((j && j.msg) || ((j && j.ok) ? '已开始刷这门课' : '切换失败'));
          if (!(j && j.ok)){ p.disabled = false; p.textContent = '▶ 按章节刷这门'; }
        }).catch(()=>{
          toast('切换失败：看板服务没响应');
          p.disabled = false;
          p.textContent = '▶ 按章节刷这门';
        });
    };
    acts.appendChild(p);
  }
  const toList = document.createElement('button');
  toList.type = 'button';
  toList.textContent = '在列表里打开';
  toList.title = '收起弹层，切回列表视图并展开这门课（章节折叠、筛选、逐节操作都在那边）';
  toList.onclick = ()=>{
    closeCourseDlg();
    dView = 'list';
    try { localStorage.setItem('dview2', 'list'); } catch(err){}
    cTouched.set(cid, true);
    focusCid = cid;
    detailJumped = '';
    renderDetail();
    requestAnimationFrame(()=>{
      const el = [...document.querySelectorAll('#dList .crow')].find(n=>n.dataset.cid === cid);
      if (el && el.scrollIntoView) el.scrollIntoView({ block: 'center' });
    });
  };
  acts.appendChild(toList);

  const listEl = wrap.querySelector('.drill-list');
  const secN = wrap.querySelector('.cdlg-sec .n');
  if (secN){
    secN.textContent = rows.length
      ? ('共 ' + Math.max(1, new Set(rows.map(r=>chapOf(r.name))).size) + ' 章')
      : '暂无章节';
  }
  if (!rows.length){
    const e = document.createElement('div');
    e.className = 'drill-empty';
    e.textContent = '这门课还没读到逐节清单 · 开它跑一轮就会列出来';
    listEl.appendChild(e);
    return wrap;
  }
  const map = new Map();
  rows.forEach(r=>{
    const ch = chapOf(r.name);
    if (!map.has(ch)) map.set(ch, []);
    map.get(ch).push(r);
  });
  const keys = [...map.keys()].sort((a2, b2)=>{
    const na = parseInt(a2, 10), nb = parseInt(b2, 10);
    const fa = isNaN(na), fb = isNaN(nb);
    if (fa !== fb) return fa ? 1 : -1;
    if (!fa && na !== nb) return na - nb;
    return String(a2).localeCompare(String(b2));
  });
  const firstUndone = keys.find(k=>map.get(k).some(r=>r.state !== 'done')) || keys[0];
  const WORDS = {
    done: ['ok', '已刷完'],
    in_progress: ['info', '正在刷'],
    manual: ['warn', '要人工'],
    absent: ['warn', '缺勤'],
    failed: ['err', '失败'],
    pending: ['off', '待刷'],
    paused: ['warn', '已暂停']
  };

  keys.forEach(ch=>{
    const grp = map.get(ch);
    const doneN = grp.filter(r=>r.state === 'done').length;
    const manualN = grp.filter(r=>r.state === 'manual').length;
    const failN = grp.filter(r=>r.state === 'failed').length;
    const allDone = doneN === grp.length;
    const d = document.createElement('details');
    d.className = 'dch' + (allDone ? ' done' : '');
    d.open = (ch === firstUndone);
    d.innerHTML =
      '<summary>' +
        '<span class="dch-chev">' + svgOf('next', 12) + '</span>' +
        '<span class="dch-t"></span>' +
        '<span class="dch-c"></span>' +
        '<span class="dch-bar"><i></i></span>' +
        '<span class="dch-b"></span>' +
      '</summary>' +
      '<div class="dch-rows"></div>';
    d.querySelector('.dch-t').textContent = ch ? ('第 ' + ch + ' 章') : '其他';
    d.querySelector('.dch-c').textContent = doneN + ' / ' + grp.length + ' ' + b.unit;
    d.querySelector('.dch-bar i').style.width = Math.round(doneN * 100 / grp.length) + '%';
    const badge = d.querySelector('.dch-b');
    if (failN){ badge.className = 'dch-b err'; badge.textContent = '失败 ' + failN; }
    else if (manualN){ badge.textContent = '要人工 ' + manualN; }
    else if (allDone){ badge.textContent = '已齐'; }

    const bodyEl = d.querySelector('.dch-rows');
    grp.forEach(r=>{
      const w = WORDS[r.state] || ['off', '待刷'];
      const row = document.createElement('div');
      row.className = 'drow ' + w[0] + (r.state === 'done' ? ' is-done' : '');
      row.innerHTML = '<i></i><span class="nm"></span><span class="w"></span>';
      row.querySelector('.nm').textContent = r.name;
      row.querySelector('.nm').title = r.name + (r.reason ? '（' + r.reason + '）' : '');
      row.querySelector('.w').textContent = r.state === 'done' ? '' : w[1];
      bodyEl.appendChild(row);
    });
    listEl.appendChild(d);
  });
  return wrap;
}
/* 弹层开关按钮/遮罩：只绑一次，内容每次重填 */
function wireCourseDlg(){
  const dlg = $('#courseDlg');
  if (!dlg || dlg.dataset.wired) return;
  dlg.dataset.wired = '1';
  const x = $('#cdX'), scrim = $('#cdScrim');
  if (x) x.onclick = closeCourseDlg;
  if (scrim) scrim.onclick = closeCourseDlg;
}
/* 列表切页动画：方向跟着页签从左到右的顺序走 */
function animTabList(dir){
  const dl = $('#dList');
  const lead = $('#dLead');
  if (lead && !lead.hidden){
    lead.classList.remove('swap');
    void lead.offsetWidth;
    lead.classList.add('swap');
  }
  if (!dl || dl.hidden) return;
  const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  dl.classList.remove('swap', 'back');
  void dl.offsetWidth;
  if (reduce) return;
  dl.classList.add('swap');
  if (dir === 'back') dl.classList.add('back');
}
function setDT(t){
  /* 「风险」已并入「日志」、「课程」已并入「任务」：
     任何残留调用（旧代码 / 书签 / #overview）都安全落到合并后的那个视图 */
  if (t === 'risk') t = 'logs';
  if (t === 'tasks' || t === 'course' || t === 'overview') t = 'courses';
  const prevTab = dTab;
  dTab = t;
  /* 每次切到课程页都重新定位到当前进度；用户自己滚过也不会被后续轮询拽走 */
  detailJumped = '';
  renderDetail();
  /* renderDetail 内容没变时会提前返回，这里再兜一次，保证切页签一定定位 */
  if (t === 'courses') jumpListToNow();
  animTabList('');
  const dl = $('#dList');
  if (dl && t !== 'courses') dl.scrollTop = 0;
  /* 切进讨论页就刷一次执行流水（渲染函数在讨论那段的闭包里，用事件解耦） */
  if (t === 'discuss') document.dispatchEvent(new CustomEvent('discuss:open'));
  if (t === 'grades') document.dispatchEvent(new CustomEvent('grades:open'));
  if (t === 'hw') document.dispatchEvent(new CustomEvent('hw:open'));
  if (t === 'academic') document.dispatchEvent(new CustomEvent('academic:open'));
  if (t === 'notify') openNotify();
  if (t === 'pref') loadSett();
  if (t === 'feedback') openFeedback();
  const pid = syncBoard(t);
  /* 切板块给一次轻淡入。只在 setDT 里调用，状态轮询不碰它，
     所以不会像首屏 bootIn 那样每 3 秒闪一遍。 */
  if (prevTab !== t) animatePanelIn(pid);
}
/* 课程总览是成绩页的一个子视图：侧栏不再单列入口，两个按钮互跳。
   academic 仍然是一个独立 panel，setDT('academic') 照旧触发 academic:open。 */
$('#btnGoAcademic').onclick = ()=>setDT('academic');
$('#btnAcBack').onclick = ()=>setDT('grades');

/* ---------- 板块（一级导航） ----------
   一板块一屏。lastWorkTab 只记「课程 / 任务」这两个刷课页签：
   以前 boardOf('logs') 也返回 work，点过日志后 lastWorkTab 被写成 'logs'，
   再点「刷课」就被送回日志（2026-11-13 修）。设置页同理，不许污染它。 */
var lastWorkTab = 'courses';
const WORK_TABS = ['courses'];
function boardOf(t){
  return t === 'discuss' ? 'discuss' : t === 'quiz' ? 'quiz'
    : t === 'grades' ? 'grades' : t === 'hw' ? 'hw'
    : t === 'academic' ? 'academic' : 'work';
}
/* 切板块的入场动画：移除 class → 强制重排 → 重新加，CSS 动画才会每次重播。
   GitHub 上重启 CSS animation 的通用做法（void el.offsetWidth），
   项目里 animTabList 已是同一套写法。 */
function animatePanelIn(pid){
  const el = document.getElementById(pid);
  if (!el) return;
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  document.querySelectorAll('.panel-in').forEach(x=>x.classList.remove('panel-in'));
  el.classList.remove('panel-in');
  void el.offsetWidth;
  el.classList.add('panel-in');
}
function syncBoard(t){
  const b = boardOf(t);
  if (b === 'work' && WORK_TABS.indexOf(t) >= 0) lastWorkTab = t;
  document.body.dataset.board = b;
  const isLogs     = (t === 'logs');
  const isNotify   = (t === 'notify');
  const isPref     = (t === 'pref');
  const isFeedback = (t === 'feedback');
  const isPage     = isNotify || isPref || isFeedback;
  document.body.classList.toggle('setting-page', isPage);
  /* 设置页是整屏层，此时主区所有 panel 都收起 */
  const _pid = isLogs ? 'p-logs' : isNotify ? 'nDlg' : isPref ? 'sDlg' : isFeedback ? 'fbDlg'
    : ({work:'p-work', discuss:'p-discuss', quiz:'p-quiz', grades:'p-grades',
        hw:'p-hw', academic:'p-academic'})[b];
  document.querySelectorAll('.main > .panel').forEach(p=>{
    p.hidden = isPage || (p.id !== _pid);
  });
  /* 设置/反馈层平时是弹层外壳，切到对应板块时加 .as-page 铺满主区当整屏页面。
     --page-left 按 .app 实际左边缘算，窗口拉宽居中时也不会压住侧栏。 */
  const appEl = document.querySelector('.app');
  const left = appEl ? Math.max(0, Math.round(appEl.getBoundingClientRect().left)) + 236 : 236;
  [['#nDlg', isNotify], ['#sDlg', isPref], ['#fbDlg', isFeedback]].forEach(pair=>{
    const el = $(pair[0]);
    if (!el) return;
    el.classList.toggle('as-page', pair[1]);
    if (pair[1]) el.style.setProperty('--page-left', left + 'px');
    el.hidden = !pair[1];
  });
  /* 总览是成绩的子视图：切过去时侧栏高亮仍留在「成绩」，不要整列灭灯 */
  const hiBoard = (b === 'academic') ? 'grades' : b;
  document.querySelectorAll('#boards .brow').forEach(el=>{
    const on = el.dataset.board === hiBoard && !isLogs && !isPage;
    el.classList.toggle('on', on);
    if (on) el.setAttribute('aria-current','page'); else el.removeAttribute('aria-current');
  });
  const navHi = (sel, on)=>{
    const el = $(sel); if (!el) return;
    el.classList.toggle('on', on);
    if (on) el.setAttribute('aria-current','page'); else el.removeAttribute('aria-current');
  };
  navHi('#bLogs', isLogs);
  navHi('#btnNotify', isNotify);
  navHi('#btnSet', isPref);
  navHi('#btnFeedback', isFeedback);
  /* 板块标题写在各自的 <h1> 里；bhTitle/bhSub 两个元素早就没有了 */
  return _pid;
}
function findRunningCourse(){
  return COURSES.find(c=>c.plat === cur && c.name === RUNNING_COURSE[cur]) || null;
}
/* 从侧栏点某门课：切到课程页、展开它、滚到它。
   以前这里是打开「单课详情」整页替换列表，回来还得找面包屑。 */
function focusCourse(x){
  const cid = String(x.id || x.name);
  focusCid = cid;
  tFilter = 'all';
  animOpenCid = cid;
  cTouched.set(cid, true);
  if (dTab !== 'courses'){
    dTab = 'courses';
  }
  detailJumped = '';
  renderDetail();
  requestAnimationFrame(()=>{
    const li = [...document.querySelectorAll('#dList .crow')]
      .find(el=>el.dataset.cid === cid);
    if (li) li.scrollIntoView({block:'start', behavior:'smooth'});
  });
}
/* 侧栏点板块：刷课回到上次那个页（课程 / 日志），讨论和答题各自独占 */
$('#boards').addEventListener('click',e=>{
  const b = e.target.closest('.brow');
  if(!b) return;
  const target = b.dataset.board;
  setDT(target === 'work' ? (lastWorkTab || 'courses') : target);
});
$('#bLogs').addEventListener('click', ()=>setDT('logs'));

/* 展开层点「打开」：让浏览器自己点开那一节，然后切到答题页签 */
async function openQuizItem(name, btn){
  if (!btn) return;
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = '打开中';
  try{
    const r = await fetch('/quiz/open', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({name})}).then(x=>x.json());
    if (!r.ok){
      btn.textContent = '没找到';
      setTimeout(()=>{ btn.textContent = old; btn.disabled = false; }, 1800);
      return;
    }
    setDT('quiz');
    // 换了另一套题：上一套的答案、逐题结果、「已填 N/N」全部退回去，
    // 否则看着像新题已经填好了（2026-10-29）。
    if (window.quizResetFlow) window.quizResetFlow();
    const s = document.getElementById('quizGrabStat');
    if (s){
      s.textContent = '已打开 ' + (r.hit || name) + (r.paused ? ' · 已暂停自动刷课' : '') + ' · 点抓题';
      s.className = 'qstat';
    }
    btn.textContent = '已打开';
    setTimeout(()=>{ btn.textContent = old; btn.disabled = false; }, 1500);
  }catch(e){
    btn.textContent = '失败';
    setTimeout(()=>{ btn.textContent = old; btn.disabled = false; }, 1800);
  }
}

/* ---------- 场景切换 ---------- */
let cur = 'chaoxing', scene = 'normal', V = null;
function applyDemo(k, sc){
  if (k) cur = k;
  if (sc !== undefined) scene = sc; else if (k) scene = 'normal';
  V = buildView(cur, scene);
  dTab = 'courses'; tFilter = 'all';
  keepSave();
  renderPills(cur);
  renderScns();
  renderHero(V);
  renderDetail();
  /* 启动 / 切平台后会回到「课程」，侧栏高亮和标题行要跟着回来 */
  syncBoard(dTab);
  /* #discuss / #quiz / #logs 书签直达：放在这里才不会被上面的重置覆盖 */
  const _h = (location.hash || '').slice(1);
  if (['overview','logs','discuss','quiz','grades','notify','pref','feedback'].includes(_h)) setDT(_h);
  keepRestore();
}

/* 轻量实时模拟（进度条会动） */
setInterval(()=>{
  if (MODE === 'live'){ pipTick(); return; }
  const S = V;
  if (!S){ pipTick(); return; }
  const v = S.s.video;
  if (S.s.running && !S.s.paused && v.exists && !v.ended){
    v.t += (v.rate || S.s.rate_target || 1);
    if (v.t >= v.d){ v.t = v.d; v.ended = true; }
    const d = v.d, t = v.t;
    const fill = $('#barFill'), p = $('#vpct'), tt = $('#vtime'), e = $('#stElapsed');
    if (fill && d){
      fill.style.width = Math.min(100, t/d*100)+'%';
      p.textContent = Math.round(t/d*100)+'%';
      tt.textContent = fmt(t)+' / '+fmt(d);
    }
    if (e) e.textContent = fmt(S.s.session.elapsed_sec + 1);
  }
  pipTick();
}, 1000);

/* ---------- 手机通知设置 ---------- */
const NCH = [['bark','key','in-bark'],['serverchan','sendkey','in-serverchan'],
             ['wecom','webhook','in-wecom'],['pushdeer','key','in-pushdeer']];
const NLABEL = {bark:'Bark',serverchan:'Server酱',wecom:'企业微信',pushdeer:'PushDeer'};

function fmtStamp(ts){
  if (!ts) return '';
  const d = new Date(ts*1000);
  const p = n => (n<10?'0':'')+n;
  return p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes());
}

async function loadNotify(){
  try{
    const r = await fetch('/notify?t='+Date.now(), {cache:'no-store'});
    if (!r.ok) return null;
    const j = await r.json();
    if (!j || j.ok === false) return null;
    const on = (j && j.channels) || [];
    const nm = $('#notifyName'), sb = $('#notifySub'), pi = $('#btnNotify');
    if (on.length){
      nm.textContent = on.map(k=>NLABEL[k]||k).join(' / ');
      sb.textContent = j.last_test_ok ? '已验证' : '待验证';
      /* 'on' 是导航选中态，归 syncBoard 管；「已验证」用专用 ok，别互相抢 class */
      pi.classList.remove('ok','warn');
      if (j.last_test_ok) pi.classList.add('ok');
    } else {
      nm.textContent = '手机通知';
      sb.textContent = '未配置 · 点此设置';
      pi.classList.remove('ok','warn');
    }
    for (const [ch] of NCH){
      const dot = document.getElementById('dot-' + ch);
      if (dot) dot.className = 'ndot' + (on.indexOf(ch)>=0 ? (j.last_test_ok?' ok':' on') : '');
    }
    renderNState(j);
    return j;
  }catch(e){ return null; }
}

function renderNState(j){
  const el = $('#nState');
  if (!el) return;
  const on = (j && j.channels) || [];
  const t = (j && j.last_test_ok) || 0;
  if (!on.length){
    el.className = 'nstate';
    el.textContent = '还没配。出问题时只能在电脑上看到——人不在就不知道。';
  } else if (!t){
    el.className = 'nstate warn';
    el.textContent = '已经填了，但还没验证过。点右下角「保存并测试」，发一条到自己手机试试。';
  } else {
    el.className = 'nstate ok';
    el.textContent = '已启用 ' + on.map(k=>NLABEL[k]||k).join(' / ') + '，上次验证通过 ' + fmtStamp(t) + '。';
  }
}

function pickChannel(ch){
  document.querySelectorAll('#nPick button').forEach(b=>{
    b.classList.toggle('on', b.dataset.pick === ch);
  });
  document.querySelectorAll('#nDlg .nitem').forEach(c=>{
    const mine = (c.id === 'card-' + ch);
    c.classList.toggle('dim', !mine);
    c.classList.toggle('hot', mine);
  });
  const card = document.getElementById('card-' + ch);
  if (card && card.scrollIntoView) card.scrollIntoView({block:'nearest', behavior:'smooth'});
  const inp = document.getElementById('in-' + ch);
  if (inp) setTimeout(()=>inp.focus(), 130);
}

/* 上次载入的配置：用来判断输入框里是不是有「改过但没保存」的内容 */
let notifyLoaded = null;
async function openNotify(){
  const j = await loadNotify();
  if (!j){ toast('读不到设置：请从面板地址打开（不是双击 html 文件）'); return; }
  const c = j.conf || {};
  /* 有未保存修改先问一声，别静默覆盖 —— 用户填了一半 key 切页再回来就没了 */
  if (notifyLoaded){
    const dirty = NCH.some(([ch,,id])=>{
      const el = document.getElementById(id);
      return el && el.value !== (notifyLoaded[ch] || '');
    });
    if (dirty){
      const ok = await askConfirm({title:'有没保存的修改',
        desc:'你改过推送配置但还没保存。继续会把这些改动覆盖掉。',
        ok:'覆盖并继续'});
      if (!ok) return;
    }
  }
  for (const [ch,,id] of NCH){
    const el = document.getElementById(id);
    if (el) el.value = c[ch] || '';
  }
  notifyLoaded = c;
  $('#nStat').textContent = '';
  /* 显隐交给 syncBoard 管：这里是异步回包，不能自己把整屏页面重新打开 */
  const first = (j.channels || [])[0];
  if (first) pickChannel(first);
  else {
    document.querySelectorAll('#nPick button').forEach(b=>b.classList.remove('on'));
    document.querySelectorAll('#nDlg .nitem').forEach(c=>c.classList.remove('dim','hot'));
  }
}

async function saveNotify(){
  const body = {};
  for (const [ch,f,id] of NCH){
    const el = document.getElementById(id);
    body[ch] = {}; body[ch][f] = el ? el.value.trim() : '';
  }
  /* 不再顺手把总开关 enabled 拧回 true：谁手动把 notify.json 里的 enabled 改成
     false，一次面板保存就把它翻回去，等于没有总开关 */
  const r = await fetch('/notify', {method:'POST',
    headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
  return await r.json();
}

async function testNotify(){
  const r = await fetch('/notify/test?t=' + Date.now(), {cache:'no-store'});
  return await r.json();
}

$('#btnNotify').onclick = ()=>setDT('notify');
$('#nClose').onclick = ()=>setDT(lastWorkTab || 'courses');
/* 整屏页面点空白处不关闭；只有返回按钮 / ESC 能退出，避免误触 */
document.addEventListener('keydown', e=>{
  if (e.key !== 'Escape') return;
  if (document.querySelector('.dlg:not([hidden]), #quietDrawer.open')) return;
  if (dTab === 'notify' || dTab === 'pref' || dTab === 'feedback')
    setDT(lastWorkTab || 'courses');
});
document.querySelectorAll('#nPick button').forEach(b=>{
  b.onclick = ()=>pickChannel(b.dataset.pick);
});

$('#nSave').onclick = async ()=>{
  const st = $('#nStat'), bSave = $('#nSave'), bTest = $('#nTest');
  if (bSave && bSave.disabled) return;
  if (bSave) bSave.disabled = true;
  if (bTest) bTest.disabled = true;
  st.textContent = '保存中…';
  try{
    const j = await saveNotify();
    if (!j.ok){ st.textContent = ''; toast('保存失败：' + (j.msg || '未知原因')); return; }
    notifyLoaded = null;   // 保存成功后清基线，下次进页面以服务器值为准
    const filled = (j.channels || []).length;
    if (!filled){ st.textContent = ''; toast('一个都没填，通知不会发出去'); await loadNotify(); return; }
    st.textContent = '已保存，正在发测试…';
    const t = await testNotify();
    st.textContent = t.ok ? '发出去了，看看手机' : (t.msg || '没发出去');
    toast(t.ok ? '已保存，手机应该收到了' : '已保存，但测试没发出去');
    await loadNotify();
  }catch(e){
    st.textContent = '';
    toast('保存没成功，检查面板服务是否还在跑');
  }finally{
    if (bSave) bSave.disabled = false;
    if (bTest) bTest.disabled = false;
  }
};

$('#nTest').onclick = async ()=>{
  const st = $('#nStat'), bSave = $('#nSave'), bTest = $('#nTest');
  if (bTest && bTest.disabled) return;
  if (bSave) bSave.disabled = true;
  if (bTest) bTest.disabled = true;
  st.textContent = '正在发…';
  try{
    const t = await testNotify();
    st.textContent = t.ok ? '发出去了，看看手机' : (t.msg || '没发出去');
    toast(st.textContent);
    await loadNotify();
  }catch(e){ st.textContent = ''; toast('测试没发出去'); }
  finally{
    if (bSave) bSave.disabled = false;
    if (bTest) bTest.disabled = false;
  }
};

setTimeout(loadNotify, 900);

/* ================= 刷课偏好（sDlg） =================
   单源在 settings.json；驱动每轮自己读，≤3 秒生效。
   面板只负责：拉取 → 高亮 → 保存 → 把当前偏好写进粒面小字。 */
const SETT = {rate: 0, allow_sound: false, pace: 'normal', finish: 'finish'};
function settWord(max){
  const bits = [];
  bits.push(SETT.rate ? SETT.rate + 'x' : '跟平台');
  bits.push(SETT.allow_sound ? '出声' : '静音');
  bits.push({fast:'紧凑', normal:'稳妥', slow:'悠着点'}[SETT.pace] || '稳妥');
  bits.push(SETT.finish === 'skip' ? '90%就走' : '看完再走');
  /* 侧栏只有 236px：默认全量给 title，徽标只取前 max 项，不然会把「刷课偏好」挤成「刷…」 */
  return (max ? bits.slice(0, max) : bits).join(' · ');
}
function renderSett(){
  document.querySelectorAll('#sDlg [data-rate]').forEach(b=>b.classList.toggle('on', +b.dataset.rate === SETT.rate));
  document.querySelectorAll('#sDlg [data-sound]').forEach(b=>b.classList.toggle('on', (+b.dataset.sound) === (SETT.allow_sound?1:0)));
  document.querySelectorAll('#sDlg [data-pace]').forEach(b=>b.classList.toggle('on', b.dataset.pace === SETT.pace));
  document.querySelectorAll('#sDlg [data-finish]').forEach(b=>b.classList.toggle('on', b.dataset.finish === SETT.finish));
  const sub = $('#setSub');
  if (sub) sub.textContent = settWord(3);
  const btnSet = $('#btnSet');
  if (btnSet) btnSet.title = '刷课偏好：' + settWord() + '（点开改）';
}
async function loadSett(){
  try{
    const j = await (await fetch('/settings?t=' + Date.now(), {cache:'no-store'})).json();
    const c = (j && j.conf) || {};
    SETT.rate = +c.rate || 0;
    SETT.allow_sound = !!c.allow_sound;
    SETT.pace = (c.pace === 'fast' || c.pace === 'slow') ? c.pace : 'normal';
    SETT.finish = c.finish_action === 'skip' ? 'skip' : 'finish';
    renderSett();
  }catch(e){/* 面板没后端（演示）就保持默认 */}
}
function openSett(){ renderSett(); }   /* 显隐由 syncBoard 管，这里只刷新选中态 */

/* —— 风控记录，一套内容两处显示 ——
   明细面板的「风险」页签（跟课程/任务/日志同一级；角标亮被拦次数，
   内容区放 buildRiskHtml() 出的记录卡，点别的页签再回列表）。
   数据源是 status.json 里的 risk 概括：条数 / 间隔统计 / 驱动端算的趋势判断。 */
function riskMini(records){
  /* 时间线一条的通用说法：几点 + 平台/倍速 + 间隔 + 处理时长 */
  const PNAME = {chaoxing: '学习通', uooc: '优课'};
  return records.map(it=>{
    const p = PNAME[it.plat] || it.plat || '平台';
    const bits = [p + ' · ' + (it.rate != null ? it.rate : '?') + ' 倍速'];
    if (it.gap_min != null) bits.push('离上次 ' + (it.gap_min >= 60 ?
      (Math.floor(it.gap_min/60) + ' 小时 ' + Math.round(it.gap_min%60)) + ' 分' : it.gap_min + ' 分'));
    bits.push(it.handling_min != null ? ('人工 ' + it.handling_min + ' 分搞定') : '还没处理完');
    return {t: it.t || (it.ts ? it.ts : ''), desc: bits.join(' · ')};
  });
}
function agoWord(last){
  if (!last || !last.ts) return '很久以前';
  const m = Math.round((Date.now()/1000 - last.ts) / 60);
  if (m < 1) return '刚刚';
  if (m < 60) return m + ' 分钟前';
  if (m < 60*10) return Math.round(m/60) + ' 小时前';
  return ((last.t || '').split(' ')[0]) + ' 那天';
}
function buildRiskHtml(r){
  const total = r.total || 0;
  let ico, ttl, sub, cls = '';
  if (total){
    /* 被拦是提醒，不是“成功”，别用绿色对勾 */
    ico = '!'; cls = '';
    ttl = '共被拦 ' + total + ' 次';
    sub = '最近一次：' + agoWord(r.last) + (r.trend ? (' · ' + r.trend) : '');
  } else {
    ico = '✓'; cls = ' ok';
    ttl = '暂无拦截记录';
    sub = '遇到验证码或平台风控会自动记在这里';
  }
  const chips = [];
  if (total) chips.push('<span class="rs">共拦 ' + total + ' 次</span>');
  if (r.avg_gap_min != null) chips.push('<span class="rs">平均隔 ' + Math.round(r.avg_gap_min) + ' 分</span>');
  if (r.min_gap_min != null) chips.push('<span class="rs">最紧隔 ' + Math.round(r.min_gap_min) + ' 分</span>');
  if (r.last && r.last.t) chips.push('<span class="rs">最近 ' + r.last.t + '</span>');
  const seed = (r.records && r.records.length ? r.records : (r.last ? [r.last] : []));
  const tl = riskMini(seed.slice(-4).reverse()).map((it, i)=>{
    /* 时间线颜色：最新一条正常显色，其余压灰，视线先落在最近 */
    const lineCls = i === 0 ? '' : ' hide';
    return '<li class="' + lineCls + '"><div class="rb-time">' + it.t + '</div><div class="rb-desc">' + it.desc + '</div></li>';
  }).join('');
  return '<div class="rb-top"><div class="rb-ico' + cls + '">' + ico + '</div>' +
    '<div class="rb-main"><b>' + ttl + '</b><span>' + sub + '</span></div></div>' +
    (chips.length ? '<div class="rb-stats">' + chips.join('') + '</div>' : '') +
    (tl ? '<ol class="rb-tl">' + tl + '</ol>' : '');
}
/* 一级风控一行：一条记录一行字，圆圆静静收尾，不跟黄条、大按钮抢脸。
   信息排布：上次几点（含你花了多久）→ 一共几次 → 平时多久拦一次 → 智能判断。 */
/* 日志页顶部的被拦概览：角标亮"被拦几次"（现在挂在「日志」页签上）；
   内容区放一张被拦记录卡。数据不变就不重画，
   免得页签每次刷新都把卡片滚动位置顶回去。 */
function renderRiskPane(){
  const box = $('#riskBox');
  if (!box) return;
  const st = (typeof LIVE_LAST !== 'undefined' && LIVE_LAST) || null;
  const r = (st && st.risk) || {};
  const sig = JSON.stringify(r);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const bdg = $('#rBdg');
  if (bdg){ bdg.textContent = String(r.total || 0); bdg.hidden = !(r.total > 0); }
  box.innerHTML = buildRiskHtml(r);
}
$('#btnSet').onclick = ()=>setDT('pref');
$('#sClose').onclick = ()=>setDT(lastWorkTab || 'courses');

/* ================= 问题反馈（fbDlg：Webhook 直推 + 脱敏诊断包兜底） ================= */
let FB_CAT = '刷课异常', FB_LAST_SUMMARY = '', FB_FROM_BOARD = 'work', FB_CONF = null;
function fbCollectClientErrors(){
  try{
    if (!window.FLOG || typeof window.FLOG.records !== 'function') return [];
    const recs = window.FLOG.records() || [];
    return recs.filter(r => r && (r.lv === 'error' || r.lv === 'warn'))
      .slice(-12)
      .map(r => '[' + (r.h || '') + '][' + (r.lv || '') + '] ' + String(r.m || '').slice(0, 180));
  }catch(e){ return []; }
}
function fbRenderConf(c){
  FB_CONF = c || {};
  const bdg = $('#fbHookBadge'), hint = $('#fbHookHint'), sub = $('#fbSub'),
        wh = $('#fbWebhook'), wt = $('#fbWebhookType'), sec = $('#fbSecret'), st = $('#fbState');
  const configured = !!FB_CONF.configured;
  const typeNames = {feishu:'飞书机器人', feishu_bitable:'飞书多维表格', wecom:'企业微信', dingtalk:'钉钉机器人', generic:'通用 JSON'};
  const tLabel = typeNames[FB_CONF.detected_type] || 'Webhook';
  if (bdg){
    bdg.textContent = configured ? ('已接入 · ' + tLabel) : '未配置';
    bdg.classList.toggle('on', configured);
  }
  if (sub){
    sub.textContent = configured ? '直推' : '';
    sub.hidden = !configured;
  }
  if (hint){
    hint.textContent = configured
      ? ('已接入 ' + tLabel + '：' + (FB_CONF.webhook_masked || ''))
      : '未配置时可点击上方复制摘要或导出诊断包。';
  }
  if (st){
    st.textContent = configured
      ? '已配置直推通道，可直接提交反馈。'
      : '可直接提交，或复制 / 导出脱敏诊断包发给开发者。';
  }
  if (wh && !wh.matches(':focus')){
    wh.value = '';
    wh.placeholder = configured
      ? ('已配置 ' + (FB_CONF.webhook_masked || '') + '（留空保持不变）')
      : '粘贴 Webhook 地址';
  }
  if (sec && !sec.matches(':focus')){
    sec.value = '';
    sec.placeholder = FB_CONF.has_secret
      ? '已设置密钥（留空保持不变）'
      : '签名密钥（选填）';
  }
  if (wt && FB_CONF.webhook_type) wt.value = FB_CONF.webhook_type;
}
async function fbLoadConf(){
  try{
    const r = await fetch('/feedback/config?t=' + Date.now(), {cache:'no-store'});
    if (!r.ok) return;
    const j = await r.json();
    if (j && j.ok) fbRenderConf(j);
  }catch(e){}
}
async function fbLoadPreview(showBox){
  const prev = $('#fbPreview');
  try{
    const r = await fetch('/feedback/preview', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        board: FB_FROM_BOARD || boardOf(lastWorkTab || 'courses'),
        client_errors: fbCollectClientErrors(),
        include_logs: true
      })
    });
    const j = await r.json();
    if (j && j.ok){
      FB_LAST_SUMMARY = j.text || '';
      if (prev){
        prev.textContent = FB_LAST_SUMMARY || '暂无运行摘要';
        if (showBox) prev.hidden = false;
      }
      return FB_LAST_SUMMARY;
    }
    if (showBox){
      toast((j && j.msg) || '加载运行摘要失败');
    }
  }catch(e){
    FB_LAST_SUMMARY = '【挂机助手 · 脱敏运行摘要】\n软件版本：v' + VER + '\n当前板块：' + (FB_FROM_BOARD || 'work') + '\n（离线演示态，未连接本地后端）';
    if (prev){
      prev.textContent = FB_LAST_SUMMARY;
      if (showBox) prev.hidden = false;
    }
  }
  return FB_LAST_SUMMARY;
}
function fbSanitizeLocal(txt){
  return String(txt || '')
    .replace(/(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s"',;]+/gi, '$1[已脱敏]')
    .replace(/((?:set-)?cookie\s*[:=]\s*)[^\r\n]+/gi, '$1[已脱敏]')
    .replace(/\b(JSESSIONID|vc3|uf|token|access_token|refresh_token|sessionid)\s*=\s*[^\s;&"',}]+/gi, '$1=[已脱敏]')
    .replace(/(["']?(?:password|passwd|pwd|secret|sign_secret|sendkey|api_?key|token|cookie)["']?\s*[:=]\s*["']?)([^"'\s,;\r\n}]+)(["']?)/gi, '$1[已脱敏]$3')
    .replace(/(密码\s*[:：=]\s*)[^\s,，;；\r\n]+/g, '$1[已脱敏]')
    .replace(/\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, '[已脱敏JWT]')
    .replace(/\/Users\/[^/\s"']+/g, '/Users/[用户]')
    .replace(/\/home\/[^/\s"']+/g, '/home/[用户]')
    .replace(/([A-Z]:[\\/]+Users[\\/]+)[^\\/\s"']+/gi, '$1[用户]');
}
function fbBuildFullText(summaryText){
  const desc = fbSanitizeLocal(($('#fbDesc') ? $('#fbDesc').value : '').trim());
  const contact = fbSanitizeLocal(($('#fbContact') ? $('#fbContact').value : '').trim()).slice(0, 100);
  const attach = $('#fbAttach') ? !!$('#fbAttach').checked : true;
  const lines = [
    '【挂机助手 · 用户反馈】',
    '问题类型：' + FB_CAT,
    '反馈时间：' + new Date().toLocaleString(),
    '软件版本：v' + VER
  ];
  if (contact) lines.push('联系方式：' + contact);
  lines.push('', '问题描述：', desc || '（未填写）');
  if (attach && summaryText) lines.push('', fbSanitizeLocal(summaryText));
  return lines.join('\n');
}
async function fbBuildSanitizedExportText(){
  const desc = ($('#fbDesc') ? $('#fbDesc').value : '').trim();
  const contact = ($('#fbContact') ? $('#fbContact').value : '').trim();
  const attach = $('#fbAttach') ? !!$('#fbAttach').checked : true;
  try{
    const r = await fetch('/feedback/preview', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        category: FB_CAT,
        description: desc,
        contact: contact,
        attach_summary: attach,
        board: FB_FROM_BOARD || boardOf(lastWorkTab || 'courses'),
        client_errors: fbCollectClientErrors(),
        include_logs: attach
      })
    });
    const j = await r.json();
    if (j && j.ok && j.full_text) return j.full_text;
    if (j && j.ok) return fbBuildFullText(attach ? (j.text || '') : '');
  }catch(e){}
  const summary = attach ? (await fbLoadPreview(false)) : '';
  return fbBuildFullText(summary);
}
async function fbCopyText(txt){
  try{
    if (navigator.clipboard && navigator.clipboard.writeText){
      await navigator.clipboard.writeText(txt);
      return true;
    }
  }catch(e){}
  try{
    const ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return !!ok;
  }catch(e){ return false; }
}
function openFeedback(){
  if (dTab && dTab !== 'feedback') FB_FROM_BOARD = dTab;
  const st = $('#fbStat'); if (st) st.textContent = '';
  fbLoadConf();
  fbLoadPreview(false);
}
if ($('#btnFeedback')) $('#btnFeedback').onclick = ()=>{
  if (dTab && dTab !== 'feedback') FB_FROM_BOARD = dTab;
  setDT('feedback');
};
if ($('#fbClose')) $('#fbClose').onclick = ()=>setDT(lastWorkTab || 'courses');
document.querySelectorAll('#fbCats [data-fbcat]').forEach(b=>{
  b.onclick = ()=>{
    FB_CAT = b.dataset.fbcat || '刷课异常';
    document.querySelectorAll('#fbCats [data-fbcat]').forEach(x=>x.classList.toggle('on', x === b));
  };
});
if ($('#fbTogglePrev')) $('#fbTogglePrev').onclick = async ()=>{
  const prev = $('#fbPreview'), btn = $('#fbTogglePrev');
  if (!prev) return;
  if (!prev.hidden){
    prev.hidden = true;
    if (btn) btn.textContent = '预览摘要';
    return;
  }
  if (btn) btn.textContent = '加载中…';
  await fbLoadPreview(true);
  if (btn) btn.textContent = prev.hidden ? '预览摘要' : '收起预览';
};
if ($('#fbCfgToggle')) $('#fbCfgToggle').onclick = ()=>{
  const box = $('#fbCfgBox'), btn = $('#fbCfgToggle');
  if (!box) return;
  box.hidden = !box.hidden;
  if (btn) btn.textContent = box.hidden ? '展开配置' : '收起配置';
};
if ($('#fbSaveCfg')) $('#fbSaveCfg').onclick = async ()=>{
  const btn = $('#fbSaveCfg'), st = $('#fbStat');
  btn.disabled = true;
  if (st) st.textContent = '正在保存通道…';
  try{
    const r = await fetch('/feedback/config', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        webhook: ($('#fbWebhook').value || '').trim(),
        webhook_type: ($('#fbWebhookType').value || 'auto').trim(),
        sign_secret: ($('#fbSecret').value || '').trim()
      })
    }).then(x=>x.json());
    if (r && r.ok){
      if ($('#fbWebhook')) $('#fbWebhook').value = '';
      if ($('#fbSecret')) $('#fbSecret').value = '';
      if (r.conf) fbRenderConf(r.conf);
      if (st) st.textContent = '';
      toast(r.msg || '已保存反馈通道');
    } else {
      if (st) st.textContent = (r && r.msg) || '保存失败';
      toast((r && r.msg) || '保存失败');
    }
  }catch(e){
    if (st) st.textContent = '保存失败 · 请确认看板服务在线';
    toast('保存失败 · 看板服务未响应');
  }finally{ btn.disabled = false; }
};
if ($('#fbCopy')) $('#fbCopy').onclick = async ()=>{
  const txt = await fbBuildSanitizedExportText();
  const ok = await fbCopyText(txt);
  toast(ok ? '已复制脱敏反馈摘要，可直接粘贴发给开发者' : '复制失败，请点「导出诊断包 .txt」');
};
if ($('#fbExport')) $('#fbExport').onclick = async ()=>{
  const txt = await fbBuildSanitizedExportText();
  const d = new Date(), p2 = n => String(n).padStart(2, '0');
  const fname = '挂机助手_反馈诊断_' + d.getFullYear() + p2(d.getMonth()+1) + p2(d.getDate()) + '_' + p2(d.getHours()) + p2(d.getMinutes()) + '.txt';
  const blob = new Blob([txt], {type:'text/plain;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = fname;
  document.body.appendChild(a); a.click();
  setTimeout(()=>{ URL.revokeObjectURL(a.href); a.remove(); }, 800);
  toast('已导出 ' + fname);
};
if ($('#fbSend')) $('#fbSend').onclick = async ()=>{
  const desc = ($('#fbDesc') ? $('#fbDesc').value : '').trim();
  const st = $('#fbStat'), btn = $('#fbSend');
  if (!desc){
    if (st) st.textContent = '请先写一下遇到的问题或建议';
    toast('请先填写问题描述');
    if ($('#fbDesc')) $('#fbDesc').focus();
    return;
  }
  btn.disabled = true;
  if (st) st.textContent = '正在提交反馈…';
  try{
    const attach = $('#fbAttach') ? !!$('#fbAttach').checked : true;
    const contact = ($('#fbContact') ? $('#fbContact').value : '').trim();
    const r = await fetch('/feedback/send', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        category: FB_CAT,
        description: desc,
        contact: contact,
        attach_summary: attach,
        board: FB_FROM_BOARD || boardOf(lastWorkTab || 'courses'),
        client_errors: fbCollectClientErrors()
      })
    }).then(x=>x.json());
    if (r && r.ok){
      if (st) st.textContent = r.msg || '已提交，感谢反馈！';
      toast(r.msg || '反馈已提交');
      if ($('#fbDesc')) $('#fbDesc').value = '';
    } else if (r && r.no_webhook){
      const copied = r.fallback_text ? (await fbCopyText(r.fallback_text)) : false;
      if (st) st.textContent = copied
        ? '尚未配置直推通道，已自动把脱敏反馈复制到剪贴板，直接发给开发者即可（如需直推可展开下方高级配置）'
        : (r.msg || '尚未配置直推通道，请点复制摘要或导出诊断包');
      toast(copied ? '未配推送通道，已自动复制脱敏反馈到剪贴板' : '未配推送通道，请复制或导出诊断包');
    } else {
      if (st) st.textContent = (r && r.msg) || '提交失败，可点左侧复制或导出诊断包';
      toast((r && r.msg) || '提交失败');
    }
  }catch(e){
    if (st) st.textContent = '提交失败 · 看板离线，请点「一键复制摘要」或「导出诊断包 .txt」';
    toast('无法连接看板，请直接复制或导出诊断包');
  }finally{ btn.disabled = false; }
};
setTimeout(fbLoadConf, 2000);
document.querySelectorAll('#sDlg [data-rate]').forEach(b=>b.onclick = ()=>{ SETT.rate = +b.dataset.rate; renderSett(); });
document.querySelectorAll('#sDlg [data-sound]').forEach(b=>b.onclick = ()=>{ SETT.allow_sound = b.dataset.sound === '1'; renderSett(); });
document.querySelectorAll('#sDlg [data-pace]').forEach(b=>b.onclick = ()=>{ SETT.pace = b.dataset.pace; renderSett(); });
document.querySelectorAll('#sDlg [data-finish]').forEach(b=>b.onclick = ()=>{ SETT.finish = b.dataset.finish; renderSett(); });
/* —— 旧版提醒：扫到才出条，删不删人点（对应 serve.py /cleanup/*）—— */
let OLD_TICK = 0, OLD_SIG = '';
function fmtMB(n){
  n = Math.max(0, n || 0);
  return n >= 1048576 ? ((n / 1048576).toFixed(1) + ' MB')
                      : (n >= 1024 ? Math.round(n / 1024) + ' KB' : n + ' 字节');
}
async function scanOld(){
  try{
    const j = await (await fetch('/cleanup/scan?t=' + Date.now(), {cache:'no-store'})).json();
    return (j && j.ok) ? (j.items || []) : null;
  }catch(e){ return null; }         /* 后端还是旧版本时没有这个接口：不弹东西 */
}
function humanOld(it){
  const kindLbl = it.kind === 'old_dir' ? '旧版文件夹 ' : (it.kind === 'folder' ? '历史目录 ' : '旧安装包 ');
  return kindLbl + (it.name || '') + ' ' + fmtMB(it.size);
}
function renderOld(items){
  const dlg = $('#oldDlg');
  if (!dlg) return;
  const sig = (items && items.length) ? items.map(i => i.name).join('¦') : '';
  if (!sig || (sessionStorage.getItem('oldKeep') === sig)){ dlg.hidden = true; return; }
  OLD_SIG = sig;
  const hasOldDir = items.some(i => i.kind === 'old_dir');
  $('#oldTxt').textContent = hasOldDir
    ? '检测到同级目录遗留了旧版文件夹或旧安装包（不影响刷课，但容易点错旧版）。点下方一键移入回收站/废纸篓，反悔随时能捞回来。'
    : '这些是以前留下的旧安装包，留着不影响刷课。要腾空间就移到废纸篓，随时能捞回来。';
  const ul = $('#oldList');
  if (ul){
    ul.innerHTML = '';
    items.forEach(it=>{
      const li = document.createElement('li');
      li.innerHTML = '<span class="on"></span><span class="sz"></span>';
      const prefix = it.kind === 'old_dir' ? '[旧版目录] ' : (it.kind === 'folder' ? '[备份] ' : '[压缩包] ');
      li.querySelector('.on').textContent = prefix + it.name;
      li.querySelector('.sz').textContent = fmtMB(it.size);
      ul.appendChild(li);
    });
  }
  dlg.hidden = false;
}
$('#oldClear').onclick = async ()=>{
  const names = OLD_SIG.split('¦');
  if (!names.length) return;
  const b = $('#oldClear');
  b.textContent = '移入中…'; b.disabled = true;
  try{
    const j = await (await fetch('/cleanup/delete', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({names})})).json();
    if (j && j.ok) toast((j && j.msg) || '已移入废纸篓');
    else toast('没删成：' + ((j && j.msg) || '未知原因'));
  }catch(e){ toast('没删成 · 看板服务还没响应'); }
  b.textContent = '移到废纸篓';
  b.disabled = false;
  closeOld();
  renderOld(await scanOld());
};
function closeOld(){
  const d = $('#oldDlg');
  if (d) d.hidden = true;
}
/* 「先留着」和右上角 × 都算"这次不处理"，记到 sessionStorage ——
   否则每 3 秒轮询一次就会反复弹出来，比横幅还烦 */
$('#oldKeep').onclick = ()=>{ sessionStorage.setItem('oldKeep', OLD_SIG); closeOld(); };
$('#oldX').onclick = ()=>{ sessionStorage.setItem('oldKeep', OLD_SIG); closeOld(); };
$('#oldScrim').onclick = ()=>{ sessionStorage.setItem('oldKeep', OLD_SIG); closeOld(); };
addEventListener('keydown', e=>{
  if (e.key === 'Escape' && $('#oldDlg') && !$('#oldDlg').hidden){
    sessionStorage.setItem('oldKeep', OLD_SIG); closeOld();
  }
});

$('#sSave').onclick = async ()=>{
  const st = $('#sStat');
  st.textContent = '保存中…';
  try{
    const r = await fetch('/settings/save', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({rate: SETT.rate, allow_sound: SETT.allow_sound,
                            pace: SETT.pace, finish_action: SETT.finish})});
    const j = await r.json();
    if (j && j.ok){ st.textContent = ''; toast('已生效（约 3 秒内跟上看板一致）：' + settWord()); renderSett(); }
    else { st.textContent = ''; toast('没保存上：' + ((j && j.msg) || '未知原因')); }
  }catch(e){ st.textContent = ''; toast('保存失败 · 检查面板服务是否还在'); }
};
setTimeout(loadSett, 1000);

/* 版本号：界面写死一个，后端能报就读回来比一下。
   对不上 = 后端进程还是旧的（改了 serve.py 没重启），直接标橙，别让人猜。 */
/* const VER 定义在 index.html 顶部内联脚本中 */
async function loadVersion(){
  const el = $('#verTag');
  if (!el) return;
  el.textContent = 'v' + VER;
  try{
    const r = await fetch('/version?t=' + Date.now(), {cache:'no-store'});
    if (!r.ok) throw new Error('old');          /* 404 = 后端根本没有这个接口 */
    const j = await r.json();
    if (!j || !j.ok || !j.version) throw new Error('old');
    if (String(j.version) !== VER){
      el.classList.add('old');
      el.title = '界面 v' + VER + ' · 后端 v' + j.version + '（不一致，后端要重启）';
    } else {
      el.title = '界面与后端都是 v' + VER;
    }
  }catch(e){
    /* 只有"后端旧"才标橙；直接双击 html 打开（没有后端）就不用报警 */
    if (e && e.message === 'old'){
      el.classList.add('old');
      el.title = '后端还在跑旧版本，重启一次面板';
    }
  }
}
setTimeout(loadVersion, 1000);

/* ---------- 线上更新检查与安全原地升级 ---------- */
let _updLast = null;
let _updStatus = null;
let _updInFlight = false;
function _friendlyAssetLabel(name){
  const s = String(name || '').trim();
  return s.startsWith('-v') ? ('挂机助手' + s) : s;
}
function renderUpdateInfo(d){
  _updLast = d || null;
  const tag = $('#verTag'), banner = $('#updBanner'), bTxt = $('#updBannerTxt'),
        st = $('#updState'), notes = $('#updNotes'),
        down = $('#updDown'), pageLink = $('#updPage'),
        repoIn = $('#updRepo'), mirIn = $('#updMirror');
  if (repoIn && d && typeof d.repo === 'string' && !repoIn.matches(':focus')) repoIn.value = d.repo;
  if (mirIn && d && typeof d.mirror === 'string' && !mirIn.matches(':focus')) mirIn.value = d.mirror;
  if (!d) return;
  if (tag && d.ok && d.has_update){
    tag.classList.add('has-upd');
    /* 左上角胶囊永远写「当前装的是哪个版本」，只加绿点表示有新版本可升；
       新版本号交给下面的更新条去说（那里写着「新版本 vX」）。
       以前这里直接把文字换成「新版 vX」，当前版本就再也看不见了。 */
    tag.textContent = 'v' + VER;
    tag.title = '当前版本 v' + VER + ' · 可更新到 v' + d.latest + '（点击查看并升级）';
    if (banner){
      banner.hidden = false;
      if (bTxt) bTxt.textContent = '新版本 v' + d.latest;
    }
  } else {
    if (tag && !tag.classList.contains('old')){
      tag.classList.remove('has-upd');
      tag.textContent = 'v' + VER;
      tag.title = '当前版本 v' + VER + '，点击检查更新与公告';
    }
    if (banner) banner.hidden = true;
  }
  if (st){
    st.textContent = d.msg || ('当前版本 v' + VER);
    st.style.color = d.has_update ? 'var(--ok)' : (d.ok ? 'var(--fg2)' : 'var(--warn)');
  }
  if (notes){
    if (d.notes){ notes.textContent = (d.title ? d.title + (d.published_at ? ' · ' + d.published_at : '') + '\n\n' : '') + d.notes; notes.hidden = false; }
    else { notes.textContent = ''; notes.hidden = true; }
  }
  if (pageLink){
    const pUrl = d.page_url || (d.repo ? ('https://github.com/' + d.repo + '/releases/latest') : '');
    if (pUrl && /^https?:\/\//i.test(pUrl)){
      pageLink.href = pUrl;
      pageLink.hidden = false;
    } else {
      pageLink.hidden = true;
    }
  }
  if (down){
    if (d.has_update && d.download_url){
      const label = d.display_asset_name || _friendlyAssetLabel(d.asset_name);
      down.href = d.download_url;
      down.textContent = label ? ('手动下载 ' + label) : ('手动下载 v' + d.latest);
      down.hidden = false;
    } else {
      down.hidden = true;
    }
  }
  const applyBtn = $('#updApply');
  const adv = $('#updAdv');
  if (applyBtn){
    const low = String(d.asset_name || d.download_url || '').split('?')[0].toLowerCase();
    const canPkg = !!(d.has_update && d.download_url && (low.endsWith('.zip') || low.endsWith('.dmg')));
    const canInplace = !_updStatus || _updStatus.can_inplace !== false;
    applyBtn.hidden = !canPkg;
    if (canPkg){
      applyBtn.textContent = canInplace ? ('一键原地更新到 v' + d.latest) : '开发目录不支持原地覆盖';
      applyBtn.disabled = !canInplace || _updInFlight;
      applyBtn.title = canInplace ? '' : ((_updStatus && _updStatus.mode_reason) || '当前在 Git 源码开发目录中，请用 git pull 或手动下载');
    }
    /* 发现新版但无法一键原地更新时，自动展开高级选项露出「手动下载 / 打开发布页」兜底 */
    if (adv && d.has_update && (!canPkg || !canInplace)) adv.open = true;
  }
}
let _updPollTimer = 0;
function renderUpgradeProgress(st){
  const wrap = $('#updProgressWrap'), bar = $('#updProgressBar'), txt = $('#updProgressText'),
        applyBtn = $('#updApply'), adv = $('#updAdv');
  if (!wrap || !st) return;
  _updStatus = st;
  const active = st.phase && st.phase !== 'idle';
  const running = (st.phase === 'downloading' || st.phase === 'verifying' || st.phase === 'staging' || st.phase === 'restarting');
  _updInFlight = running;
  wrap.hidden = !active;
  if (active){
    if (bar) bar.style.width = Math.max(0, Math.min(100, Number(st.progress) || 0)) + '%';
    if (txt) txt.textContent = st.msg || '';
  }
  if (applyBtn && !applyBtn.hidden){
    const canInplace = st.can_inplace !== false;
    applyBtn.disabled = running || !canInplace;
    if (!canInplace && _updLast && _updLast.latest){
      applyBtn.textContent = '开发目录不支持原地覆盖';
      applyBtn.title = st.mode_reason || '当前在 Git 源码开发目录中，请用 git pull 或手动下载';
    }
  }
  /* 自动升级失败或当前环境不支持原地覆盖且有新版时，自动展开高级选项露出手动下载兜底 */
  if (adv && (st.phase === 'error' || (_updLast && _updLast.has_update && st.can_inplace === false))){
    adv.open = true;
  }
}
async function pollUpgradeStatus(){
  clearTimeout(_updPollTimer);
  try{
    const r = await fetch('/update/status?t=' + Date.now(), {cache:'no-store'});
    if (!r.ok) return;
    const st = await r.json();
    renderUpgradeProgress(st);
    if (st && (st.phase === 'downloading' || st.phase === 'verifying' || st.phase === 'staging' || st.phase === 'restarting')){
      _updPollTimer = setTimeout(pollUpgradeStatus, 700);
    }
  }catch(e){
    // 只有确实已经触发升级并处于重启阶段时，断连才表示正在替换重启；平时打开弹窗断连不误报
    if (_updInFlight){
      const wrap = $('#updProgressWrap'), txt = $('#updProgressText'), bar = $('#updProgressBar');
      if (wrap) wrap.hidden = false;
      if (bar) bar.style.width = '100%';
      if (txt) txt.textContent = '旧版正在移入回收站并重启新版，请稍候几秒刷新或等待新版看板自动打开…';
    }
  }
}
async function checkOnlineUpdate(force){
  try{
    const r = await fetch('/update/check' + (force ? '?force=1&' : '?') + 't=' + Date.now(), {cache:'no-store'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    renderUpdateInfo(d);
    return d;
  }catch(e){
    const st = $('#updState');
    if (st && $('#updDlg') && !$('#updDlg').hidden){
      st.textContent = '检查更新失败（无法连接本地看板服务，请确认程序仍在运行）';
      st.style.color = 'var(--warn)';
    }
    return null;
  }
}
function openUpdateDlg(){
  const dlg = $('#updDlg'); if (!dlg) return;
  const adv = $('#updAdv'); if (adv) adv.open = false;
  dlg.hidden = false;
  if (_updLast) renderUpdateInfo(_updLast);
  else { const st = $('#updState'); if (st) st.textContent = '正在检查…'; }
  checkOnlineUpdate(false);
  pollUpgradeStatus();
}
function closeUpdateDlg(){ const dlg = $('#updDlg'); if (dlg) dlg.hidden = true; clearTimeout(_updPollTimer); }
(function bindUpdateDlg(){
  const tag = $('#verTag'), banner = $('#updBanner'), x = $('#updX'), scrim = $('#updScrim'),
        recheck = $('#updRecheck'), save = $('#updSave'),
        applyBtn = $('#updApply'), syncBtn = $('#updSyncShortcuts');
  if (tag) tag.onclick = openUpdateDlg;
  if (banner) banner.onclick = openUpdateDlg;
  if (x) x.onclick = closeUpdateDlg;
  if (scrim) scrim.onclick = closeUpdateDlg;
  if (recheck) recheck.onclick = async ()=>{
    recheck.disabled = true;
    const st = $('#updState'); if (st) st.textContent = '正在联网检查…';
    await checkOnlineUpdate(true);
    recheck.disabled = false;
  };
  if (save) save.onclick = async ()=>{
    save.disabled = true;
    try{
      const r = await fetch('/update/config', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({repo: ($('#updRepo').value || '').trim(),
                              mirror: ($('#updMirror').value || '').trim()})
      }).then(x=>x.json());
      toast(r.msg || (r.ok ? '已保存更新源' : '保存失败'));
      if (r.ok) await checkOnlineUpdate(true);
    }catch(e){ toast('保存更新源失败'); }
    finally{ save.disabled = false; }
  };
  if (syncBtn) syncBtn.onclick = async ()=>{
    syncBtn.disabled = true;
    try{
      const r = await fetch('/update/sync-shortcuts', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).then(x=>x.json());
      toast((r && r.msg) || '快捷方式同步完成');
    }catch(e){ toast('同步失败 · 看板服务未响应'); }
    finally{ syncBtn.disabled = false; }
  };
  if (applyBtn) applyBtn.onclick = async ()=>{
    if (!_updLast || !_updLast.download_url) return;
    applyBtn.disabled = true;
    renderUpgradeProgress({phase:'downloading', progress:5, msg:'正在启动原地升级（旧版将移入回收站，刷课进度与设置全部保留）…'});
    try{
      const r = await fetch('/update/apply', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({
          download_url: _updLast.download_url,
          asset_name: _updLast.asset_name || '',
          target_version: _updLast.latest || ''
        })
      }).then(x=>x.json());
      if (r && r.ok){
        toast(r.msg || '已开始一键原地更新');
        pollUpgradeStatus();
      } else {
        renderUpgradeProgress({phase:'error', progress:0, msg:(r && r.msg) || '无法执行原地升级，可点「手动下载」'});
        toast((r && r.msg) || '原地升级未启动');
        applyBtn.disabled = false;
      }
    }catch(e){
      renderUpgradeProgress({phase:'error', progress:0, msg:'启动原地升级失败 · 看板服务未响应'});
      toast('启动原地升级失败');
      applyBtn.disabled = false;
    }
  };
  document.addEventListener('keydown', e=>{
    if (e.key === 'Escape' && $('#updDlg') && !$('#updDlg').hidden) closeUpdateDlg();
  });
})();

/* ---------- 版本更新公告（每次升级首次打开自动弹一次） ---------- */
let _wnData = null;
/* 条目分三类，决定徽标颜色：修复=蓝 / 新增=绿 / 优化=灰 */
function wnKindOf(text){
  const s = String(text || '');
  if (/(修|修复|不再|消除|解决)/.test(s.slice(0, 12))) return ['fix', '修复'];
  if (/(新增|加上|支持|加入|新增)/.test(s.slice(0, 12))) return ['new', '新增'];
  return ['imp', '优化'];
}
function renderWhatsNew(d){
  _wnData = d || null;
  const cur = (d && d.current) || null;
  const title = $('#wnTitle'), sub = $('#wnSub'), list = $('#wnList');
  const ver = (cur && cur.version) || (d && d.version) || VER;
  if (title) title.textContent = '更新公告 · v' + ver;
  if (sub) sub.textContent = (cur && cur.date) ? ('更新日期 ' + cur.date) : '本次版本主要更新内容如下：';
  if (list){
    list.innerHTML = '';
    const items = (cur && Array.isArray(cur.items) && cur.items.length)
      ? cur.items : [{text: '本次为常规优化与问题修复', detail: ''}];
    items.forEach(raw=>{
      const text = (typeof raw === 'string') ? raw : (raw && raw.text) || '';
      const detail = (typeof raw === 'string') ? '' : (raw && raw.detail) || '';
      const [kind, kindLabel] = wnKindOf(text);
      const li = document.createElement('li');
      li.className = 'wn-item';
      const head = document.createElement('div');
      head.className = 'wn-row';
      const badge = document.createElement('span');
      badge.className = 'wn-badge wn-' + kind;
      badge.textContent = kindLabel;
      const p = document.createElement('div');
      p.className = 'wn-text';
      p.textContent = text;
      head.appendChild(badge);
      head.appendChild(p);
      li.appendChild(head);
      if (detail){
        const det = document.createElement('details');
        det.className = 'wn-det';
        const sum = document.createElement('summary');
        sum.textContent = '技术细节';
        const body = document.createElement('div');
        body.className = 'wn-det-body';
        body.textContent = detail;
        det.appendChild(sum);
        det.appendChild(body);
        li.appendChild(det);
      }
      list.appendChild(li);
    });
  }
  /* 历史版本折叠区：只列人话标题，别把弹窗撑爆 */
  const moreWrap = $('#wnMoreWrap'), more = $('#wnMore');
  if (moreWrap && more){
    const recent = (d && Array.isArray(d.recent)) ? d.recent : [];
    const older = recent.filter(x => x && x.version !== ver);
    more.innerHTML = '';
    moreWrap.hidden = older.length === 0;
    older.forEach(v=>{
      const sec = document.createElement('div');
      sec.className = 'wn-more-ver';
      const h = document.createElement('div');
      h.className = 'wn-more-head';
      h.textContent = 'v' + v.version + (v.date ? ' · ' + v.date : '');
      sec.appendChild(h);
      (Array.isArray(v.items) ? v.items : []).forEach(raw=>{
        const text = (typeof raw === 'string') ? raw : (raw && raw.text) || '';
        if (!text) return;
        const row = document.createElement('div');
        row.className = 'wn-more-row';
        row.textContent = text;
        sec.appendChild(row);
      });
      more.appendChild(sec);
    });
  }
}
async function loadWhatsNew(autoOpen){
  try{
    const r = await fetch('/update/notes?t=' + Date.now(), {cache:'no-store'});
    if (!r.ok) return null;
    const d = await r.json();
    if (!d || !d.ok) return null;
    renderWhatsNew(d);
    let localSeen = '';
    try{ localSeen = localStorage.getItem('autoplay_seen_ver') || ''; }catch(e){}
    if (autoOpen && d.is_new && localSeen !== d.version){
      const dlg = $('#whatsNewDlg');
      if (dlg) dlg.hidden = false;
    }
    return d;
  }catch(e){ return null; }
}
function openWhatsNew(){
  const dlg = $('#whatsNewDlg'); if (!dlg) return;
  if (_wnData) renderWhatsNew(_wnData);
  dlg.hidden = false;
  loadWhatsNew(false);
}
function closeWhatsNew(markSeen){
  const dlg = $('#whatsNewDlg'); if (dlg) dlg.hidden = true;
  if (!markSeen) return;
  const ver = (_wnData && _wnData.version) || VER;
  try{ localStorage.setItem('autoplay_seen_ver', ver); }catch(e){}
  fetch('/update/seen', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({version: ver})
  }).catch(()=>{});
}
(function bindWhatsNew(){
  const ok = $('#wnOk'), x = $('#wnX'), scrim = $('#wnScrim'),
        chk = $('#wnCheckUpd'), showBtn = $('#updShowNotes');
  if (ok) ok.onclick = ()=>closeWhatsNew(true);
  if (x) x.onclick = ()=>closeWhatsNew(true);
  if (scrim) scrim.onclick = ()=>closeWhatsNew(true);
  if (chk) chk.onclick = ()=>{ closeWhatsNew(true); openUpdateDlg(); };
  if (showBtn) showBtn.onclick = ()=>{ closeUpdateDlg(); openWhatsNew(); };
  document.addEventListener('keydown', e=>{
    if (e.key === 'Escape' && $('#whatsNewDlg') && !$('#whatsNewDlg').hidden) closeWhatsNew(true);
  });
})();

/* ---------- 网页端一键退出（统一复用 #quitDlg 确认弹窗，不再弹原生 confirm） ---------- */
(function bindQuitBtn(){
  const btn = $('#quitBtn');
  if (!btn) return;
  btn.onclick = ()=>{
    const sideBtn = $('#btnQuitApp');
    if (sideBtn){ sideBtn.click(); return; }
    const dlg = $('#quitDlg');
    if (dlg) dlg.hidden = false;
  };
})();
setTimeout(()=>checkOnlineUpdate(false), 3500);
setTimeout(()=>{ if (MODE === 'live') loadWhatsNew(true); }, 1200);
/* 调试/截图用：地址后面加 ?ntf=1 直接弹出通知设置 */
if (location.search.indexOf('ntf=1') >= 0) setTimeout(openNotify, 1200);

/* ---------- 通用动作（演示里弹提示，实盘里真发命令） ---------- */
/* 命令回执说人话，别把 "已发: pause" 这种半截英文甩脸上 */
const CTL_WORDS = {start:'启动刷课', pause:'暂停', resume:'继续', stop:'停止'};
async function ctl(cmd){
  try{
    const r = await fetch('/control?cmd=' + cmd + '&t=' + Date.now(), {cache:'no-store'});
    let j = null; try{ j = await r.json(); }catch(e){}
    /* 以前不看状态码：后端 404/500 或返回错误页时，照样弹「命令已发出」，
       启动/暂停/继续/停止全被误导。先判 HTTP，再判业务回执。 */
    if (!r.ok){
      toast('命令没生效 · 面板返回 ' + r.status + (j && j.msg ? '（' + j.msg + '）' : ''));
      return;
    }
    if (j && j.ok === false){ toast('命令没生效' + (j.msg ? ' · ' + j.msg : '')); return; }
    if (j && j.msg) toast(j.msg);
    else toast((CTL_WORDS[cmd] || cmd) + '命令已发出');
  }catch(e){ toast('命令没有送出去 · 检查面板服务是否还在'); }
}
$('#btnLog').onclick = ()=>{
  if (MODE === 'live') window.open('/driver.log', '_blank');
  else toast('演示版：真实版本会打开 driver.log 的完整滚动日志');
};
if ($('#btnDiscLog')){
  $('#btnDiscLog').onclick = ()=>{
    if (MODE === 'live') window.open('/discuss/log', '_blank');
    else toast('演示版：真实版本会打开讨论完整日志（discuss.log）');
  };
}
$('#alertJump').onclick = ()=>{ tFilter='manual'; setDT('courses'); };
$('#qzGo').onclick = ()=>{ tFilter='manual'; setDT('courses'); };

/* ---------- 键盘：空格 = 暂停 / 继续（仅在刷课主视图且无弹窗时生效，避免下拉框误触） ---------- */
addEventListener('keydown',e=>{
  if (e.code!=='Space' || dTab!=='courses') return;
  if (document.querySelector('.dlg:not([hidden]), .ndlg:not([hidden]), #quietDrawer.open')) return;
  if (e.target instanceof Element && e.target.closest('input,textarea,button,select,[contenteditable]')) return;
  e.preventDefault();
  if (MODE === 'live'){
    if (!V || !V.s) return;
    if (V.s.running && !V.s.paused) ctl('pause');
    else if (V.s.running && V.s.paused) ctl('resume');
    return;
  }
  toast('演示版：空格 = 暂停 / 继续（真实版本对当前平台生效）');
});

/* ---------- 保住滚动位置 ----------
   实盘每秒会重画一遍内容，浏览器在内容被清空的瞬间会把滚动条拽回顶部。
   做法：滚动一有变动就记下来，每轮重画完再放回去，用户自己的滚动不受干扰。 */
const keepMap = new WeakMap();
const keepEls = [];
function keepInit(){
  ['.hero', '#dList', '#logList'].forEach(sel=>{
    const el = document.querySelector(sel);
    if (!el || keepEls.includes(el)) return;
    keepEls.push(el);
    el.addEventListener('scroll', ()=>{
      if (el.scrollHeight > el.clientHeight) keepMap.set(el, el.scrollTop);
    }, {passive:true});
  });
}
function keepSave(){
  keepEls.forEach(el=>{
    if (el.scrollHeight > el.clientHeight) keepMap.set(el, el.scrollTop);
  });
}
function keepRestore(){
  keepEls.forEach(el=>{
    const y = keepMap.get(el);
    if (typeof y === 'number' && document.contains(el)) el.scrollTop = y;
  });
}
keepInit();

/* ---------- 高度对齐：已下线 ----------
   新版式（板块层级 v2）主区是 flex 竖排 + 内部滚动，100dvh 自然铺满，
   不再需要 JS 量高。--ws-h 变量随之废弃。 */

/* 右侧列表滚动时重算"还有更多"渐隐（列表元素是常驻的，监听挂一次就够） */
$('#dList').addEventListener('scroll', e=>markScroll(e.currentTarget), {passive:true});
(function(){
  const tog = $('#quietToggle'), dr = $('#quietDrawer');
  if (!tog || !dr) return;
  tog.onclick = openQuiet;
  const sc = $('#quietScrim'), cl = $('#quietClose');
  if (sc) sc.onclick = closeQuiet;
  if (cl) cl.onclick = closeQuiet;
  document.addEventListener('keydown', e=>{
    if (e.key === 'Escape' && dr.classList.contains('open')) closeQuiet();
  });
})();
addEventListener('resize', ()=>markScroll($('#dList')));
/* 矮窗口把「当前课程」卡收紧凑：顶部卡固定不滚之后，它太占高度列表就没地方了。
   只在真矮（视口 <680）时收——900 高的窗口收掉「已读 xx/yy 页」反而丢信息。 */
function syncCompact(){
  const el = $('#p-work');
  if (el) el.classList.toggle('compact', window.innerHeight < 680);
}
syncCompact();
addEventListener('resize', syncCompact, {passive:true});

/* ---------- 小窗（置顶） ---------- */
let pipWin = null;
const probe = document.createElement('span');
probe.style.cssText = 'position:absolute;visibility:hidden;pointer-events:none';
document.body.appendChild(probe);
function tok(n, fb){
  probe.style.color = 'var('+n+')';
  const v = getComputedStyle(probe).color;
  return (!v || v.indexOf('var(') >= 0) ? fb : v;
}
function palette(){
  return {
    bg:tok('--card','#111317'), fg:tok('--fg','#e6e7ea'), dim:tok('--fg-2','#8b919c'),
    faint:tok('--fg-3','#7d8590'), track:tok('--line-strong','#313540'),
    ok:tok('--ok','#3fb950'), info:tok('--info','#2f81f7'), warn:tok('--warn','#d29922'),
    err:tok('--err','#f85149'), plat:tok('--plat','#39c5cf')
  };
}
function miniCss(){
  const T = palette();
  return 'html,body{margin:0;height:100%;overflow:hidden}' +
    'body{background:'+T.bg+';color:'+T.fg+';font:400 13px/20px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;' +
      'display:flex;flex-direction:column;justify-content:center;gap:9px;padding:16px 18px;box-sizing:border-box}' +
    '.top{display:flex;align-items:center;gap:7px}' +
    '.dot{width:7px;height:7px;border-radius:50%;flex:none;background:'+T.ok+'}' +
    '.st{font-size:14px;line-height:20px;font-weight:600}' +
    '.rate{margin-left:auto;font-size:12px;color:'+T.faint+';font-variant-numeric:tabular-nums}' +
    '.name{font-size:12px;line-height:20px;color:'+T.dim+';overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
    '.bar{height:4px;border-radius:99px;background:'+T.track+';overflow:hidden;margin:2px 0}' +
    '.bar>i{display:block;height:100%;width:0;background:'+T.ok+';transition:width 200ms cubic-bezier(.215,.61,.355,1)}' +
    '.numrow{display:flex;justify-content:space-between;gap:12px;font-size:12px;line-height:20px;color:'+T.faint+';font-variant-numeric:tabular-nums}' +
    '.last{font-size:12px;line-height:20px;color:'+T.dim+';overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
    '.pbtns{display:flex;gap:8px;margin-top:2px}' +
    '.pbtns button{flex:1;height:30px;border-radius:99px;border:1px solid '+T.track+';color:'+T.dim+';font-size:12px;font-weight:500}' +
    '.pbtns button:hover:enabled{color:'+T.fg+'}' +
    '.pbtns button:disabled{opacity:.35;color:'+T.faint+';cursor:default}';
}
function miniHtml(){
  return '<style id="p-css">'+miniCss()+'</style>' +
    '<div class="top"><span class="dot" id="p-dot"></span><span class="st" id="p-state">—</span>' +
      '<span class="rate" id="p-rate">—</span></div>' +
    '<div class="name" id="p-name">—</div>' +
    '<div class="bar"><i id="p-fill"></i></div>' +
    '<div class="numrow"><span id="p-time">—</span><span id="p-chap">—</span></div>' +
    '<div class="last" id="p-last">—</div>' +
    '<div class="pbtns"><button id="p-pause">暂停</button><button id="p-stop">停止</button></div>';
}
function pipTick(){
  if (!pipWin || pipWin.closed) return;
  if (!V) return;
  const d = pipWin.document;
  const byId = id => d.getElementById(id);
  if (d.documentElement.dataset.ptheme !== document.documentElement.dataset.theme){
    d.documentElement.dataset.ptheme = document.documentElement.dataset.theme;
    const st2 = byId('p-css');
    if (st2) st2.textContent = miniCss();
  }
  const C = palette();
  /* course / video 都可能还没送来（status.json 里 course 为 null 是常态），
     判空兜底，否则小窗一开始的半分钟什么都不显示就冻了 */
  const P = PLATS[cur] || {name:'挂机台', rate:1}, S = V;
  const v = S.s.video || {t: 0, d: 0, exists: false, rate: 1};
  const c = S.s.course || {};
  /* 和左侧状态卡读同一个函数：谁在干就显示谁。以前小窗只认刷课，
     讨论发帖时还写着「播放中」，和卡片对不上（2026-11-14） */
  const T = currentTask(S);
  const doingBrush = (T.who === T.plat);      // 主位是不是刷课
  const col = T.tone === 'warn' ? C.warn : (T.tone === 'ok' ? C.ok : C.faint);
  const dot = byId('p-dot'); if (dot) dot.style.background = col;
  const st = byId('p-state');
  if (st){
    st.textContent = T.who + ' · ' + T.what;
    st.style.color = col;
  }
  const pb2 = byId('p-pause');
  if (pb2){
    pb2.disabled = !S.s.running;
    pb2.textContent = S.s.paused ? '继续' : '暂停';
  }
  const sb2 = byId('p-stop');
  if (sb2) sb2.disabled = !S.s.running && !S.s.paused;
  const f = byId('p-fill');
  if (f){
    f.style.width = (T.pct >= 0 ? T.pct : 0) + '%';
    f.style.background = T.tone === 'ok' ? C.ok : C.faint;
  }
  /* 第二行：刷课给当前节，其它任务给这一步在干什么 */
  const n = byId('p-name');
  if (n) n.textContent = doingBrush ? (useful(c.current_section) || '—') : (T.detail || '—');
  /* 时间和倍速只在「真在播」时有意义；讨论任务时展示已处理/总数与百分比 */
  const showVideo = doingBrush && T.pct >= 0;
  const showDisc = !doingBrush && T.who === '讨论';
  const t = byId('p-time');
  if (t) t.textContent = showVideo ? (fmt(v.t) + ' / ' + fmt(v.d))
    : (showDisc ? (T.countText || (T.pct >= 0 ? (T.pct + '%') : '')) : '');
  const r = byId('p-rate');
  if (r) r.textContent = showVideo ? ((v.exists ? ((v.rate||1)+'x') : '') + ' · ' + P.name)
    : (showDisc && T.pct >= 0 ? (T.pct + '%') : '');
  const ch = byId('p-chap');
  if (ch) ch.textContent = doingBrush
    ? (c.chapters_total ? ((c.overall_pct||0)+'% · 第 '+c.current_chapter+'/'+c.chapters_total+' 章') : '')
    : T.what;
  const l = byId('p-last');
  if (l) l.textContent = S.s.alert ? '已停手 · 切到浏览器输验证码'
    : (doingBrush ? (S.s.paused ? (S.s.pause_reason || '已暂停') : (S.s.last_action || '—'))
                  : ('刷课：' + playWord(S)));
  /* 小窗是独立 document，主页面的补 title 扫不到，这里自己补 */
  [n, l].forEach(e => { if (e && e.textContent.trim()) e.title = e.textContent.trim(); });
  /* 拦截时整窗加一圈红内边，缩到很小也能注意到 */
  const al = S.s.alert;
  if (d.body) d.body.style.boxShadow = al ? ('inset 0 0 0 2px ' + C.err) : 'none';
}
async function toggleMini(){
  if (pipWin && !pipWin.closed){
    try{ pipWin.close(); }catch(e){}
    pipWin = null; return;
  }
  if (!('documentPictureInPicture' in window)){
    toast('当前浏览器不支持置顶小窗，请用 Edge/Chrome 116+ 打开本页'); return;
  }
  try{ pipWin = await documentPictureInPicture.requestWindow({width:300, height:190}); }
  catch(e){ toast('打开小窗失败：'+e.message); return; }
  pipWin.document.body.innerHTML = miniHtml();
  /* 小窗按钮走真实命令：以前是改演示状态（V.s.paused）——实盘里点了等于没点，
     下一秒就被轮询数据冲回去，视频照播 */
  const pb = pipWin.document.getElementById('p-pause');
  const sb = pipWin.document.getElementById('p-stop');
  if (pb) pb.onclick = ()=>{
    if (MODE === 'live'){ ctl(V && V.s && V.s.paused ? 'resume' : 'pause'); return; }
    if(!V || !V.s) return; V.s.paused = !V.s.paused; renderHero(V); renderDetail();
  };
  if (sb) sb.onclick = ()=>{
    if (MODE === 'live'){ ctl('stop'); return; }
    if(!V) return; V.s.running = false; V.s.paused = false; renderHero(V); renderDetail();
  };
  pipTick();
}

/* ---------- 实盘循环 ---------- */
function matchCourse(st){
  const m = (st.tab_url || '').match(/courseId=(\d+)/);
  if (!m) return null;
  const sc = (liveData.courses && liveData.courses.scanned) || [];
  return sc.find(x => String(x.courseid) === m[1]) || null;
}
function liveCourses(st){
  const sc = (liveData.courses && liveData.courses.scanned) || [];
  const memAll = (liveData.memory && liveData.memory.courses) || {};
  /* 任务点进度来自学习通课程列表页（服务端用后台标签页读一次，缓存 10 分钟）。
     页面上没画「任务点进度」的课 = 没有任务点，counted=false → 界面写「不计进度」。 */
  const ptItems = (liveData.progress && liveData.progress.items) || [];
  const ptByClz = {}, clzById = {};
  sc.forEach(x=>{ if (x && x.courseid) clzById[String(x.courseid)] = String(x.clazzid || ''); });
  ptItems.forEach(it=>{ if (it && it.clazzid) ptByClz[String(it.clazzid)] = it; });
  const ptOf = cid => ptByClz[clzById[String(cid)] || ''] || null;
  const tgByKey = {};
  (st.task_groups || []).forEach(g=>{ if (g && g.key) tgByKey[String(g.key)] = g; });
  const ptFields = p => ({
    ptDone: p && p.counted ? p.done : null,
    ptTotal: p && p.counted ? p.total : null,
    ptPct: p && p.counted ? (p.pct != null ? p.pct
      : (p.total ? Math.round(p.done / p.total * 100) : 0)) : null,
    ptCounted: p ? !!p.counted : null
  });
  const platKeyOf = name => {
    const hit = Object.entries(PLATS).find(([, p]) => p.name === name);
    return hit ? hit[0] : cur;
  };
  const seen = new Set();
  /* 优课课程：学习通那套课程名册没有它，服务端用优课自己的接口扫好放进
     /course_progress 的 uooc 字段。这里必须排在「记忆里的老记录」前面，
     否则同一门课会先按记忆显示成「课程 826159103 / 剩余—」。
     （2026-11-14 提到 sc.map 之前：名册里混进了优课的课，见下面过滤） */
  const uoocItems = (liveData.progress && liveData.progress.uooc) || [];
  const uoocUpd = (liveData.progress && liveData.progress.uooc_updated_str) || '';
  const uoocIds = new Set(uoocItems.map(x => String(x.id || '')).filter(Boolean));
  const yktItems = (liveData.progress && liveData.progress.yuketang) || [];
  const yktUpd = (liveData.progress && liveData.progress.yuketang_updated_str) || '';
  const yktIds = new Set(yktItems.map(x => String(x.id || '')).filter(Boolean));
  /* 当前这门课的“节数”一律用逐节完成标记（和主卡的小节口径同源）；
     sections_total 其实是任务点数，拿它当节数是把单位搞混，废弃 */
  const curMem = st.memory && st.memory.sections ? st.memory.sections : null;
  /* ⚠ 名册（courses.json 的 scanned）并不纯是学习通的课：优课的课被驱动写进去过
     （clazzid 为空、courseid 就是优课 id）。以前这里写死 plat:'chaoxing'，
     结果「计算机网络 / 环境化学」被算成学习通，还拿优课的任务当节数，
     显示 75% / 88%（真实是 64/64、40/40 已刷满）。按 id 命中优课列表的直接跳过，
     交给下面 uoocItems 那一段用优课的真实进度生成（2026-11-14） */
  const rows = sc.filter(x => !uoocIds.has(String(x.courseid)) && !yktIds.has(String(x.courseid)))
    .map(x=>{
    seen.add(String(x.courseid));
    const m = memAll[x.courseid] || {};
    const isCur = (st.tab_url || '').indexOf('courseId=' + x.courseid) >= 0;
    const g = tgByKey[String(x.courseid)];
    const tks = g ? (taskGroupsOf({task_groups: [g]})[0] || g) : null;
    const tasks = (tks && tks.tasks) || [];
    const doneSec = tasks.filter(t=>t && t.state === 'done').length;
    /* 当前课跟主卡同口径：用平台目录的逐节完成标记；其他课才退回任务表缓存 */
    const done = (isCur && curMem) ? curMem.filter(z=>z && z.done).length
      : (tasks.length ? doneSec : Object.keys(m.done_sections || {}).length);
    const total = (isCur && curMem && curMem.length) ? curMem.length
      : (tasks.length || null);
    const failed = tasks.filter(t=>t && t.state === 'failed').length;
    const manual = tasks.filter(t=>t && t.state === 'manual').length;
    return {
      plat: 'chaoxing',
      id: x.courseid,
      clazzid: x.clazzid || '',
      name: x.name,
      teacher: (x.teacher && x.teacher !== '') ? x.teacher : '—',
      done,
      total,
      tasks,
      current: (tks && tks.current) || '',
      failed,
      manual,
      ...ptFields(ptOf(x.courseid)),
      st: total && done >= total ? 'done' : (manual ? 'manual' : (failed ? 'failed' : 'pending')),
      upd: (g && g.updated) ? g.updated.slice(5, 16)
        : (m.updated ? m.updated.slice(5, 10) : '还没开始'),
      fresh: isCur ? '实时'
        : ((g && g.updated) ? g.updated.slice(5, 16)
          : (m.updated ? m.updated.slice(5, 10) : '未扫描'))
    };
  });
  /* 名单里没有、但确实有任务/学习记录的课也补进来，不能漏掉课程 */
  (st.task_groups || []).forEach(g=>{
    const k = String(g.key || '');
    if (!k || k === 'default' || seen.has(k)) return;
    /* 优课的课也会留一份 task_group（key 就是优课课程 id）。这里补进来会用
       「优课任务当节数」算出 75% / 88%，把真实的 64/64 盖掉。交给下面 uoocItems */
    if (uoocIds.has(k) || yktIds.has(k)) return;
    seen.add(k);
    const m = memAll[k] || {};
    const tks = taskGroupsOf({task_groups: [g]})[0] || g;
    const tasks = (tks.tasks) || [];
    /* 学习通的任务表就是逐节清单；优课的旧记录只有记忆里的已完成节数 */
    const done = tasks.length ? tasks.filter(x=>x && x.state === 'done').length
      : Object.keys(m.done_sections || {}).length;
    const total = tasks.length || null;
    const failed = tasks.filter(x=>x && x.state === 'failed').length;
    const manual = tasks.filter(x=>x && x.state === 'manual').length;
    const nm = groupNameOf(g) || ('课程 ' + k);
    rows.push({
      /* 任务表里 platform 为空 + 没有学习通班级号的，是优课那边留下的旧记录 */
      plat: clzById[k] ? 'chaoxing' : (g.platform ? platKeyOf(g.platform) : 'uooc'),
      id: k,
      clazzid: clzById[k] || '',
      name: nm,
      teacher: (m.teacher && m.teacher !== '') ? m.teacher : '—',
      done,
      total,
      tasks,
      current: tks.current || '',
      failed,
      manual,
      ...ptFields(ptOf(k)),
      st: total && done >= total ? 'done' : (manual ? 'manual' : (failed ? 'failed' : 'pending')),
      upd: (g && g.updated) ? g.updated.slice(5, 16)
        : (m.updated ? m.updated.slice(5, 10) : '还没开始'),
      fresh: (g && g.updated) ? g.updated.slice(5, 16)
        : (m.updated ? m.updated.slice(5, 10) : '未扫描')
    });
  });
  /* 优课课程（uoocItems / uoocIds 在函数开头就取好了，名册过滤要用） */
  uoocItems.forEach(x=>{
    const id = String(x.id || '');
    if (!id || seen.has(id)) return;
    seen.add(id);
    const done = Number(x.done) || 0;
    const total = Number(x.total) || 0;
    rows.push({
      plat: 'uooc',
      id,
      clazzid: '',
      name: x.name || ('课程 ' + id),
      teacher: x.teacher || '—',
      done,
      total: total || null,
      tasks: [],
      current: '',
      failed: 0,
      manual: 0,
      ...ptFields(null),
      st: total && done >= total ? 'done' : 'pending',
      upd: uoocUpd ? uoocUpd.slice(5, 16) : '',
      fresh: uoocUpd ? uoocUpd.slice(5, 16) : '已同步'
    });
  });
  /* 雨课堂课程：含具体每份 PPT 课件（带页码进度）与作业/考试节点 */
  yktItems.forEach(x=>{
    const id = String(x.id || '');
    if (!id || seen.has(id)) return;
    seen.add(id);
    const done = Number(x.done) || 0;
    const total = Number(x.total) || 0;
    const tasks = Array.isArray(x.tasks) ? x.tasks : [];
    const manual = Number(x.manual) || tasks.filter(t => t && t.state === 'manual').length;
    const isCur = (st.tab_url || '').indexOf('/' + id) >= 0 || (st.tab_url || '').indexOf('classroom_id=' + id) >= 0;
    if (isCur && x.name) RUNNING_COURSE.yuketang = x.name;
    rows.push({
      plat: 'yuketang',
      id,
      clazzid: '',
      name: x.name || ('课程 ' + id),
      teacher: x.teacher || '—',
      done,
      total: total || null,
      tasks,
      current: (st.ppt && st.ppt.active && isCur && st.ppt.title) ? st.ppt.title : '',
      failed: 0,
      manual,
      absent: Number(x.absent) || 0,
      attend: Number(x.attend) || 0,
      ...ptFields(null),
      st: total && done >= total ? 'done' : (manual ? 'manual' : 'pending'),
      upd: yktUpd ? yktUpd.slice(5, 16) : '',
      fresh: isCur ? '实时' : (yktUpd ? yktUpd.slice(5, 16) : '已同步')
    });
  });
  /* 记忆里有、课程表里没有的老记录：优课那几门没有课程名册，只能按 id 列出来。
     学习通课程会在驱动认出来时写进 courses.json，所以这里的按优课归类。 */
  Object.keys(memAll).forEach(k=>{
    if (k === 'default' || seen.has(k)) return;
    const m = memAll[k] || {};
    const done = Object.keys(m.done_sections || {}).length;
    if (!done) return;
    seen.add(k);
    rows.push({
      plat: 'uooc',
      id: k,
      clazzid: '',
      name: '课程 ' + k,
      teacher: '—',
      done,
      total: null,
      tasks: [],
      current: '',
      failed: 0,
      manual: 0,
      ...ptFields(null),
      st: 'pending',
      upd: m.updated ? m.updated.slice(5, 10) : '还没开始',
      fresh: m.updated ? m.updated.slice(5, 10) : '未扫描'
    });
  });
  /* 正在刷的那门排最前：侧栏和「课程」页签用同一份顺序 */
  rows.sort((a, b)=>{
    const ar = (a.plat === cur && a.name === RUNNING_COURSE[cur]) ? 0 : 1;
    const br = (b.plat === cur && b.name === RUNNING_COURSE[cur]) ? 0 : 1;
    return ar - br;
  });
  return rows;
}
/* 名册类数据（课程表 / 进度记忆 / 手工课名）5 秒拉一次，跟状态刷不刷新无关。
   以前只在「驱动活着」时才拉，一按停止右侧课程表就永远停在「等待数据…」。 */
async function loadSide(){
  if (Date.now() - liveData.coursesAt < 5000) return;
  liveData.coursesAt = Date.now();
  try{ const c = await (await fetch('/courses.json?t='+Date.now(), {cache:'no-store'})).json();
       if (c) liveData.courses = c; }catch(e){}
  try{ const m = await (await fetch('/memory.json?t='+Date.now(), {cache:'no-store'})).json();
       if (m) liveData.memory = m; }catch(e){}
  try{ const n = await (await fetch('/course_names.json?t='+Date.now(), {cache:'no-store'})).json();
       if (n) liveData.names = n; }catch(e){}
  /* 课程任务点进度：接口只回缓存（过期才在后台扫），不会拖慢这一轮 */
  try{ const pr = await (await fetch('/course_progress?t='+Date.now(), {cache:'no-store'})).json();
       if (pr && pr.ok) liveData.progress = pr; }catch(e){}
}

async function liveLoop(){
  let st = null;
  try{
    st = await (await fetch('/status.json?t=' + Date.now(), {cache:'no-store'})).json();
  }catch(e){}
  /* 只有连续两轮都拿不到状态才判“断连”：WiFi 抖一下的那种 <1 秒失败
     不该把界面闪成「连接中断」再把按钮换成「重启」（2026-10-24 修复） */
  if (!st && !_staleCount) _staleCount = Date.now();      /* 首次失败打个点 */
  if (st && _staleCount) _staleCount = 0;
  LIVE_STALE = st
    ? (!st.standby && (!st.ts || (Date.now()/1000 - st.ts > 15)))
    : (_staleCount && Date.now() - _staleCount > 1800);   /* 连 2 秒没拿到才算真断 */
  if (st) LIVE_LAST = st;

  /* 平台 / 当前课 / 任务清单：断没断都要算。
     以前这些只在「驱动活着」时才更新，一停就把 hero 刷成空壳、课程表也空了。 */
  if (st){
    /* 任务表 80KB 上下，3 秒拉一次就够了（状态还是 1 秒一次，秒表不受影响）；
       拉回来放本地缓存，中间那两轮直接复用，别让 hero 闪成空壳。 */
    if (Date.now() - (liveData.tasksAt || 0) > 3000){
      liveData.tasksAt = Date.now();
      try{ const td = await (await fetch('/tasks.json?t=' + Date.now(), {cache:'no-store'})).json();
           if (td) liveData.tasks = td; }catch(e){}
    }
    const td = liveData.tasks;
    if (td && td.tasks && td.tasks.length) st.tasks = td.tasks;
    if (td && td.groups && td.groups.length) st.task_groups = td.groups;
    if (st.standby){
      cur = '';
    } else {
      const hit = matchCourse(st);
      /* 当前刷的是哪家：驱动直接给 platform_key；老版本没有这个字段时才退回按域名猜 */
      const key = st.platform_key
                || ADAPTER[(st.adapter || '').toLowerCase()]
                || 'chaoxing';
      if (!PLATS[key]) PLATS[key] = {name: st.platform || key, color:'#8b919c', rate: st.rate_target || 1};
      RUNNING_COURSE[key] = hit ? hit.name : '当前课程';
      cur = key;
    }
  }
  await loadSide();
  /* 读不到状态就别清列表：留着上一次的，比给一片空白强 */
  if (st) COURSES.splice(0, COURSES.length, ...liveCourses(st));
  V = {plat: cur, s: st || {running:false, needs_login:false, video:{exists:false},
    quiz:{active:false}, course:{}, session:{}, tasks:[], events:[], os:'macos'}};

  keepSave();
  try{
    renderPills(cur); renderHero(V); renderDetail(); pipTick(); renderRiskPane();
    keepRestore();
    if (!LIVE_STALE){
      setTimeout(keepRestore, 120); /* 防抖动收走滚动位置 */
    }
    if (OLD_TICK++ % 20 === 3) renderOld(await scanOld());   /* 20 秒查一回旧版 */
  } finally {
    /* 渲染出任何异常都不许杀掉循环：以前一秒的小虫就把整页冻死，
       数字按钮全停在最后一秒（诊断为轮询循环脆断，2026-10-24 修复） */
    setTimeout(liveLoop, 1000);
  }
}

