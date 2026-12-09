/* ---------- 作业截止倒计时板块（2026-11-14 新增） ----------
   数据两半，必须分开存：
   1) 作业清单 = tasks.json 里 state==='manual' 的项（驱动把测验/作业标成 manual，
      整份文件每轮都会被重写）；
   2) 截止时间 = /hw/deadlines（后端独立文件 hw_deadlines.json，驱动碰不到）。
   离线双击（MODE!=='live'）或后端是旧版（404 / 连不上）时，截止时间落 localStorage，
   清单用内置演示项 —— 断网也有东西看，不会给一片空白。
   倒计时每 15 秒只改文本；只有「档位」变了（比如 24h 内 → 已截止）才重建列表，
   否则用户正在右列填的 input 会被动到。 */
(function(){
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const LS_KEY = 'hwDue.v1';
  const SOON = 24 * 3600e3, URGENT = 2 * 3600e3;
  const WK = ['周日','周一','周二','周三','周四','周五','周六'];

  let ITEMS = [];        // [{id,name,course,platform,color,due(ms|0),dueRaw,status,src}]
  let SEL = '';
  let didFocusSel = false;   // 首次装载把默认选中项滚进可视区，之后不抢用户的滚动位置
  let loaded = false, loading = false, saving = false;
  let DUE_SRC = 'local'; // 'server' | 'local'
  let AUTO_AT = '';      // 上次**成功**抓到优课作业页的时间（失败不刷新它）
  let AUTO_FAIL = null;  // 上次抓取失败：{at, msg}，成功一次就清空

  const pad = n => (n < 10 ? '0' : '') + n;

  function parseDue(s){
    /* datetime-local 的值（2026-11-20T23:59）必须按**本地时间**解析：
       直接 new Date('2026-11-20T23:59') 在部分浏览器里当 UTC，差 8 小时。 */
    const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    if (!m) return 0;
    const t = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], 0, 0).getTime();
    return isFinite(t) ? t : 0;
  }
  function toLocal(ts){
    const d = new Date(ts);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
         + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }
  function fmtIn(s){                    // 2026-11-20T23:59 → 11-20 23:59
    const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    return m ? (m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5]) : '—';
  }
  /* 精确到天/小时/分钟：有天就不再报分钟后（2天3小时），有天有零头才补（2天3小时20分） */
  function leftText(ms){
    if (ms <= 0) return '已截止';
    const min = Math.floor(ms / 60000);
    if (min < 1) return '不到 1 分钟';
    const d = Math.floor(min / 1440), h = Math.floor(min % 1440 / 60), mm = min % 60;
    if (d > 0) return d + '天' + (h > 0 ? h + '小时' : '');
    if (h > 0) return h + '小时' + (mm > 0 ? mm + '分' : '');
    return mm + '分钟';
  }
  function level(ms){
    if (!ms) return 'none';
    if (ms <= 0) return 'over';
    if (ms <= URGENT) return 'urgent';
    if (ms <= SOON) return 'soon';
    return 'ok';
  }
  function platOf(name){
    const k = Object.keys(PLATS).find(x => PLATS[x].name === name);
    return k ? {key:k, color:PLATS[k].color} : {key:'', color:'#8b919c'};
  }
  function hwHash(s){
    let h = 5381;
    for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) >>> 0;
    return 'h' + h.toString(36);
  }

  /* ---- localStorage 兜底（demo / 旧版后端） ---- */
  function lsMap(){
    try{ const j = JSON.parse(localStorage.getItem(LS_KEY) || '{}'); return (j && typeof j === 'object') ? j : {}; }
    catch(e){ return {}; }
  }
  function lsPut(rec, due){
    const m = lsMap();
    if (!due) delete m[rec.id];
    else m[rec.id] = {name:rec.name, course:rec.course, platform:rec.platform, due:due,
                      updated:new Date().toLocaleString('zh-CN')};
    try{ localStorage.setItem(LS_KEY, JSON.stringify(m)); }catch(e){}
    return m;
  }

  /* ---- 组装清单 ---- */
  /* 后端 /hw/list 已经给了一份合成好的清单：
     优课作业页自动抓的（src=auto）+ 手设的（manual）+ tasks.json 的章节测验（task）。
     前端不再自己拼 tasks.json —— 两处各拼一遍，id 和口径早晚对不上。 */
  function buildFromList(map){
    return Object.keys(map || {}).map(id=>{
      const r = map[id] || {};
      const p = platOf(r.platform || '');
      return {id:id, name:r.name || '', course:r.course || '',
              platform:r.platform || '', color:p.color, platKey:p.key,
              status:r.status || '', score:r.score || '', src:r.src || '', courseId:r.course_id || '',
              due:parseDue(r.due), dueRaw:r.due || ''};
    }).filter(x=>x.name);
  }
  function demoItems(dueMap){
    const now = Date.now();
    const raw = [
      ['作业6', '计算机网络（2026秋季）', '优课', 6 * 60, '未提交'],
      ['作业5', '计算机网络（2026秋季）', '优课', 27 * 60, '未提交'],
      ['作业2', 'Java语言程序设计', '优课', -3 * 24 * 60, '已过期'],
      ['13.3 章节测验', '中华民族共同体概论', '学习通', null, '']
    ];
    return raw.map(r=>{
      const n = r[0], c = r[1], p = r[2], min = r[3];
      const pt = platOf(p), id = hwHash(p + '|demo|' + n), rec = dueMap && dueMap[id];
      const base = min == null ? 0 : Math.round((now + min * 60000) / 60000) * 60000;
      return {id:id, name:n, course:c, platform:p, color:pt.color, platKey:pt.key,
              status:r[4] || '', src:'demo',
              due: rec ? parseDue(rec.due) : base,
              dueRaw: rec ? (rec.due || '') : (base ? toLocal(base) : '')};
    });
  }

  /* ---- 渲染：列表 ---- */
  /* 已批改的不再当"待交"：平台已经打分，挂着倒计时只会催人做已经做完的事 */
  function isDone(it){ return it.status === '已批改'; }
  function catOf(it, now){
    if (isDone(it)) return 'done';
    /* 章节测验（tasks.json 推出来的）没截止时间时单独一组：
       和学习通那 14 个「3.3 章节测验」混进「还没设截止」会把真作业挤没。 */
    if (!it.due) return it.src === 'task' ? 'task' : 'none';
    const ms = it.due - now;
    return ms <= 0 ? 'over' : ms <= SOON ? 'hot' : 'later';
  }
  const CAT_RANK = {hot:0, later:1, over:2, done:3, none:4, task:5};
  const LV_CLASSES = ['ok', 'soon', 'urgent', 'over', 'none', 'done'];
  function lvOf(it, ms){
    if (it && isDone(it)) return 'done';
    return level(ms);
  }

  function rowEl(it){
    const now = Date.now(), ms = it.due ? it.due - now : 0, lv = lvOf(it, ms);
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'hw-row ' + lv + (it.id === SEL ? ' sel' : '');
    el.dataset.id = it.id;
    el.dataset.lv = lv;
    el.style.setProperty('--pc', it.color);
    el.title = it.src === 'auto'
      ? '截止时间自动抓自优课作业页 · 点一下可以手改'
      : (it.src === 'task' ? '章节测验：来自课程目录，截止时间需要自己设'
                           : '点一下设置截止时间');
    el.innerHTML = '<span class="hw-ico">' + svgOf('prog', 16) + '</span>'
      + '<span class="hw-body"><span class="hw-n"><span class="nm"></span>'
      + '<i class="hw-tag"></i></span>'
      + '<span class="hw-meta"></span></span>'
      + '<span class="hw-right"><b class="hw-cd"></b><span class="hw-due"></span></span>';
    el.querySelector('.hw-n .nm').textContent = it.name;
    const tag = el.querySelector('.hw-tag');
    if (it.status){
      tag.textContent = it.status;
      tag.className = 'hw-tag' + (it.status === '已批改' ? ' ok'
        : it.status === '已过期' ? ' err' : ' warn');
    } else {
      tag.hidden = true;
    }
    el.querySelector('.hw-meta').textContent =
      [it.platform || '未知平台', it.course].filter(Boolean).join(' · ');
    fillCd(el, it, now);
    el.onclick = ()=>{
      SEL = it.id;
      /* 只切选中样式，不重建列表 —— 一重建 scrollTop 就归零，
         用户滚到中间点一行会突然弹回顶部 */
      document.querySelectorAll('#hwList .hw-row.sel').forEach(x=>x.classList.remove('sel'));
      el.classList.add('sel');
      paintPane();
    };
    return el;
  }
  function fillCd(el, it, now){
    const ms = it.due ? it.due - (now || Date.now()) : 0;
    const lv = lvOf(it, ms);
    const cd = el.querySelector('.hw-cd'), du = el.querySelector('.hw-due');
    if (isDone(it)){
      cd.textContent = '已完成';
      cd.classList.remove('none');
      const sc = (it.score || '').trim();
      du.textContent = (sc && sc !== '--') ? (sc + ' 分') : '已批改';
    } else {
      cd.textContent = it.due ? leftText(ms) : '未设截止';
      cd.classList.toggle('none', !it.due);
      du.textContent = it.status === '已过期' ? '平台标记已过期'
                     : it.due ? fmtIn(it.dueRaw) + ' 截止' : '点一下设截止';
    }
    el.classList.remove.apply(el.classList, LV_CLASSES);
    el.classList.add(lv);
    el.dataset.lv = lv;
  }

  /* 左列表的排序口径：紧急度分组 → 截止时间 → 名称。
     默认选中项和「列表第一行」必须是同一条，右栏、左栏高亮、焦点卡大字才对得上 */
  function sortedRows(now){
    return ITEMS.slice().sort((a, b)=>{
      const ca = CAT_RANK[catOf(a, now)], cb = CAT_RANK[catOf(b, now)];
      if (ca !== cb) return ca - cb;
      if (a.due && b.due && a.due !== b.due) return a.due - b.due;
      return String(a.name).localeCompare(String(b.name), 'zh');
    });
  }
  /* 右栏不再默认空着：打开作业板块就选中第一个截止（最该先处理）的那一项。
     已完成/没设截止的排在后面，只有列表里一条可选时才轮到它们 */
  function defaultSel(){
    const rows = sortedRows(Date.now());
    return rows.length ? rows[0].id : '';
  }

  function paintList(){
    const body = $('#hwList');
    if (!body) return;
    const keepY = body.scrollTop;
    const now = Date.now();
    const rows = sortedRows(now);
    body.innerHTML = '';
    const meta = $('#hwListMeta');
    if (meta) meta.textContent = ITEMS.length ? (rows.length + ' 项') : '';
    if (!rows.length){
      body.innerHTML = '<div class="hw-empty"><b>没有要交的作业</b>'
        + '<span>点右上角「刷新列表」去优课作业页抓一次。'
        + '抓不到的话，通常是在浏览器里登录失效了。</span></div>';
      return;
    }
    const buckets = {hot:[], later:[], over:[], done:[], none:[], task:[]};
    rows.forEach(it=>buckets[catOf(it, now)].push(it));
    [['hot','24 小时内','warn'], ['later','还有时间',''],
     ['over','已截止','err'], ['done','已完成',''], ['none','还没设截止',''],
     ['task','章节测验 · 要人工做','']].forEach(g=>{
      const arr = buckets[g[0]];
      if (!arr.length) return;
      const gh = document.createElement('div');
      gh.className = 'hw-grp' + (g[2] ? ' ' + g[2] : '');
      gh.innerHTML = '<i></i><span></span><span class="n"></span>';
      gh.querySelector('span').textContent = g[1];
      gh.querySelector('.n').textContent = arr.length + ' 项';
      body.appendChild(gh);
      arr.forEach(it=>body.appendChild(rowEl(it)));
    });
    body.scrollTop = keepY;
    /* 首次装载把默认选中项滚进可视区；只做一次，之后刷新不抢用户滚到的位置 */
    if (SEL && !didFocusSel){
      const cur = body.querySelector('.hw-row.sel');
      if (cur){ cur.scrollIntoView({block:'nearest'}); didFocusSel = true; }
    }
  }

  /* ---- 渲染：焦点卡 ---- */
  function paintHero(){
    const now = Date.now();
    /* 已批改的不进"待处理"：平台已经打分了，再催一遍就是噪音 */
    const pending = ITEMS.filter(x=>!isDone(x));
    const live = pending.filter(x=>x.due && x.due > now).sort((a, b)=>a.due - b.due);
    const over = pending.filter(x=>x.due && x.due <= now).length;
    const none = pending.filter(x=>!x.due).length;
    const soon = live.filter(x=>x.due - now <= SOON).length;
    const done = ITEMS.filter(isDone).length;

    const setT = (id, v)=>{ const el = $(id); if (el) el.textContent = v; };
    setT('#hwMS', soon); setT('#hwMO', over); setT('#hwMN', none);
    /* 数字本身带状态色：为 0 就是灰的，不为 0 立刻能看出是哪一档 */
    const msEl = $('#hwMS'), moEl = $('#hwMO');
    if (msEl) msEl.className = soon ? 'warn' : '';
    if (moEl) moEl.className = over ? 'err' : '';
    const activePending = live.length + none;
    setT('#hwMeta', loaded
      ? (ITEMS.length + ' 项 · 待做 ' + activePending
        + (over ? (' · 已截止 ' + over) : '')
        + ' · 已完成 ' + done)
      : '读取中…');

    const big = $('#hwBig'), bu = $('#hwBigU'), bs = $('#hwHeroS');
    if (live.length){
      const n = live[0];
      big.textContent = leftText(n.due - now);
      bu.textContent = '后截止 · ' + n.name;
      bs.textContent = '最近一项在 ' + fmtIn(n.dueRaw) + ' 截止'
        + (n.src === 'auto' ? '（优课作业页）' : '')
        + ' · 共 ' + live.length + ' 项计时中'
        + (soon ? ('，其中 ' + soon + ' 项在 24 小时内') : '')
        + (none ? (' · 另有 ' + none + ' 项未设截止') : '');
    } else if (none > 0){
      big.textContent = String(none);
      bu.textContent = over ? '项待做（未设截止）' : '项待做 · 均未设截止时间';
      bs.textContent = over
        ? ('另有 ' + over + ' 项已过截止时间；点左侧任意项，可在右侧补设时间开启倒计时')
        : '点左侧任意一项，在右侧填上截止时间后即开启倒计时提醒';
    } else if (over > 0){
      big.textContent = String(over);
      bu.textContent = '项已过截止时间';
      bs.textContent = '已截止的项仍在下方清单中，点开可调整截止时间或清除';
    } else {
      big.textContent = String(done || 0);
      bu.textContent = done ? '项作业 · 都已完成' : '暂无作业';
      bs.textContent = done
        ? '平台已经批改，不用再管了'
        : '点右上角「刷新列表」，去优课作业页抓一次';
    }

    const near = live[0];
    const ab = $('#hwNearAbs'), wk = $('#hwNearWk');
    if (ab){
      if (near){
        const d = new Date(near.due);
        ab.textContent = fmtIn(near.dueRaw);
        ab.style.color = (near.due - now <= URGENT) ? 'var(--err)'
                       : (near.due - now <= SOON) ? 'var(--warn)' : 'var(--fg)';
        if (wk) wk.textContent = WK[d.getDay()] + ' · 还剩 ' + leftText(near.due - now);
      } else {
        ab.textContent = '—';
        ab.style.color = 'var(--fg2)';
        if (wk) wk.textContent = '还没设截止';
      }
    }

    const bd = $('#bNHw');
    if (bd){ bd.textContent = soon || ''; bd.hidden = !soon; }
  }

  /* ---- 渲染：右列设置 ---- */
  function paintPane(){
    const pane = $('#hwPane'), meta = $('#hwSelMeta');
    if (!pane) return;
    const it = ITEMS.find(x=>x.id === SEL);
    const SRC_W = {auto:'自动抓取', manual:'手动设置', task:'章节测验', demo:'演示'};
    if (meta) meta.textContent = it ? (SRC_W[it.src] || '') : '';
    if (!it){
      pane.innerHTML = '<div class="hw-empty"><b>选一项作业</b>'
        + '<span>点左边任意一项，右边就能看详情、改截止时间。'
        + '设好后列表按剩余时间排序，24 小时内变橙、2 小时内变红。</span></div>';
      return;
    }
    const now = Date.now(), ms = it.due ? it.due - now : 0, lv = lvOf(it, ms);
    const cls = (lv === 'over' || lv === 'done') ? 'cold'
              : (lv === 'soon' || lv === 'urgent') ? 'hot' : '';
    const leftTxt = isDone(it) ? '已完成'
      : (it.due ? leftText(ms) : '未设截止');
    pane.innerHTML =
      '<div class="hw-dt">'
      + '<div class="hw-dt-hd"><b>' + esc(it.name) + '</b><span>' + esc(it.course || '课程未知') + '</span></div>'
      + '<div class="hw-kv"><span class="k">平台</span><span class="v">' + esc(it.platform || '未知') + '</span></div>'
      + (it.status ? ('<div class="hw-kv"><span class="k">状态</span><span class="v">'
          + esc(it.status) + (it.score && it.score !== '--' ? (' · ' + esc(it.score) + ' 分') : '')
          + '</span></div>') : '')
      + '<div class="hw-kv"><span class="k">剩余</span><span class="v ' + cls + '" data-cd>'
      + leftTxt + '</span></div>'
      + '<div class="hw-kv"><span class="k">截止</span><span class="v">'
      + (it.due ? esc(fmtIn(it.dueRaw)) : '—') + '</span></div>'
      + (it.src === 'auto'
          ? '<div class="hw-tip">这个时间是优课作业页上写的，每次「刷新列表」都会覆盖。'
            + '你手改一次之后，就以你的为准，不再被覆盖。</div>'
          : '')
      + '<div class="hw-lb">改截止时间</div>'
      + '<input class="hw-in" id="hwIn" type="datetime-local" value="' + esc(it.dueRaw) + '">'
      + '<div class="hw-quick">'
      + '<button type="button" data-q="tonight">今晚 23:59</button>'
      + '<button type="button" data-q="tomorrow">明天 23:59</button>'
      + '<button type="button" data-q="sunday">本周日</button>'
      + '</div>'
      + '<div class="hw-acts"><button class="cta" id="hwSave" type="button">保存截止时间</button>'
      + '<button class="hw-clear" id="hwClear" type="button">清除</button></div>'
      + '<div class="hw-tip">时区按本机时间。保存后列表立即按新时间重排；'
      + '剩余不到 24 小时会标橙，不到 2 小时会标红，过了就写「已截止」。</div>'
      + '</div>';

    const inp = pane.querySelector('#hwIn');
    pane.querySelectorAll('.hw-quick button').forEach(b=>{
      b.onclick = ()=>{
        inp.value = toLocal(quickAt(b.dataset.q));
        inp.focus();
      };
    });
    const btn = pane.querySelector('#hwSave');
    btn.onclick = async ()=>{
      const v = (inp.value || '').trim();
      if (!v){ toast('先选一个截止时间'); inp.focus(); return; }
      if (saving) return;
      saving = true; btn.disabled = true; btn.textContent = '保存中…';
      const r = await putDue(it, v);
      saving = false; btn.disabled = false; btn.textContent = '保存截止时间';
      if (r.ok || r.local){
        lsPut(it, v);                 /* 双写：后端在就以后端为准，不在也能立刻用 */
        it.dueRaw = v; it.due = parseDue(v); it.src = 'manual';
        paintAll();
        toast(r.ok ? '截止时间已保存' : '看板没接上，已存在本机');
        if (r.ok) load(true);         /* 以后端为准：把 auto_due / 来源同步回来 */
        else if (r.msg) $('#hwFoot').textContent = r.msg + ' · 截止时间只存在这台电脑的浏览器里';
      } else {
        toast(r.msg || '保存失败');
      }
    };
    pane.querySelector('#hwClear').onclick = ()=>{
      if (!it.due) { toast('这项还没设截止时间'); return; }
      const prev = it.dueRaw;
      putDue(it, '').then(r=>{
        if (r.ok || r.local){
          lsPut(it, '');
          it.dueRaw = ''; it.due = 0; it.src = it.src === 'task' ? 'task' : 'auto';
          paintAll();
          toast('已清除；如果平台上有截止时间，会回到平台那个值');
          if (r.ok) load(true);
        } else {
          it.dueRaw = prev;
          toast(r.msg || '清除失败');
        }
      });
    };
  }

  function quickAt(q){
    const d = new Date();
    if (q === 'tonight'){
      d.setHours(23, 59, 0, 0);
      if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1);   // 已经过 23:59 就给明天
    } else if (q === 'tomorrow'){
      d.setDate(d.getDate() + 1); d.setHours(23, 59, 0, 0);
    } else {                                                        // 本周日 23:59
      const dow = d.getDay() || 7;                                  // 周日算第 7 天
      d.setDate(d.getDate() + (7 - dow));
      d.setHours(23, 59, 0, 0);
    }
    return d.getTime();
  }

  /* 抓取时间放到标题行：原来只藏在底部脚注的括号里，抓取中还会被进度文案盖掉，
     用户根本看不出这些截止时间是哪天抓的（2026-11-23 用户提的）。
     失败要用橙色明说 —— 后端在失败时不再刷新 auto_at，这里必须让人知道数据是旧的。 */
  function paintWhen(){
    const w = $('#hwWhen');
    if (!w){ return; }
    if (DUE_SRC !== 'server'){ w.textContent = ''; w.title = ''; return; }
    if (AUTO_FAIL && AUTO_FAIL.at){
      w.textContent = '抓取失败 ' + AUTO_FAIL.at.slice(5, 16);
      w.style.color = 'var(--warn)';
      w.title = '上次抓取没拿到数据：' + (AUTO_FAIL.msg || '原因未知')
        + (AUTO_AT ? '\n下面显示的时间是 ' + AUTO_AT + ' 抓的' : '');
      return;
    }
    if (AUTO_AT){
      w.textContent = '抓取 ' + AUTO_AT.slice(5, 16);
      w.style.color = '';
      w.title = '截止时间是 ' + AUTO_AT + ' 从优课作业页抓下来的';
      return;
    }
    w.textContent = '';
    w.title = '';
  }
  function paintFoot(){
    paintWhen();
    const src = DUE_SRC === 'server'
      ? '截止时间自动抓自优课作业页，手改过的那几条不会被覆盖'
      : (MODE === 'live'
          ? '看板是旧版，没有作业接口 —— 截止时间暂时只存在这个浏览器里'
          : '演示模式：截止时间只存在这个浏览器里，真实版本会存到看板');
    const el = $('#hwFoot');
    if (el) el.textContent = src + ' · 倒计时每 15 秒刷新';
  }
  function paintAll(){ paintHero(); paintList(); paintPane(); paintFoot(); }

  /* ---- 读写 ---- */
  async function putDue(it, due){
    const body = {id:it.id, name:it.name, course:it.course,
                  platform:it.platform, due:due || ''};
    if (MODE !== 'live') return {ok:false, local:true};
    try{
      const r = await fetch('/hw/deadlines', {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
      if (r.status === 404) return {ok:false, local:true, msg:'看板是旧版（没有作业接口）'};
      const j = await r.json().catch(()=>null);
      if (r.ok && j && j.ok) return {ok:true};
      return {ok:false, msg:(j && j.msg) || '保存失败'};
    }catch(e){ return {ok:false, local:true, msg:'连不上看板'}; }
  }

  /* 读清单：live 走 /hw/list（后端已经把优课自动抓的和手设的合好了），
     离线 / 旧版看板退回 localStorage + 内置演示项。 */
  async function load(force){
    if (loading) return;
    loading = true;
    try{
      let map = null, autoAt = '', autoFail = null;
      if (MODE === 'live'){
        try{
          const r = await fetch('/hw/list?t=' + Date.now(), {cache:'no-store'});
          if (r.ok){
            const j = await r.json();
            if (j && j.ok && j.items){
              map = j.items; autoAt = j.auto_at || ''; autoFail = j.auto_fail || null;
              DUE_SRC = 'server';
            }
          }
        }catch(e){}
      }
      if (!map){
        /* 读失败别把整屏清空：一次网络抖动就把 25 项换成 1 条本地残留，
           用户看到的是「刚还好好的，点一下全没了」 */
        if (ITEMS.length){ paintFoot(); return; }
        map = lsMap(); DUE_SRC = 'local';
      }
      if (MODE !== 'live' && DUE_SRC === 'local'){
        ITEMS = demoItems(map);
      } else if (map && Object.keys(map).length){
        ITEMS = buildFromList(map);
      } else if (MODE !== 'live'){
        ITEMS = demoItems(null);
      } else {
        ITEMS = [];
      }
      AUTO_AT = autoAt;
      AUTO_FAIL = autoFail;
      loaded = true;
      /* 选中项被刷新掉时才回到默认值；用户手动点过别的就一直保留 */
      if (!ITEMS.some(x=>x.id === SEL)) SEL = defaultSel();
      paintAll();
    } finally {
      loading = false;
    }
  }

  /* 「刷新列表」：真去优课抓一遍（后端会暂停驱动、开后台标签，约 5~25 秒） */
  async function refreshRemote(btn){
    if (MODE !== 'live'){
      toast('演示模式：真实版本会去优课作业页抓');
      return;
    }
    if (loading || saving){ toast('正在处理，稍等一下'); return; }
    const old = btn ? btn.textContent : '';
    if (btn){ btn.disabled = true; btn.textContent = '抓取中…'; }
    const foot = $('#hwFoot');
    if (foot) foot.textContent = '正在逐课打开优课作业页读截止时间（约 5~25 秒）…';
    loading = true;
    let shouldReload = false;
    try{
      const r = await fetch('/hw/refresh?t=' + Date.now(), {method:'POST',
        headers:{'Content-Type':'application/json'}, body:'{}'});
      if (r.status === 404){ toast('看板是旧版，没有抓取接口'); return; }
      const j = await r.json().catch(()=>null);
      if (!j || !j.ok){
        toast((j && j.msg) || '抓取失败');
        if (foot){
          if (j && j.errors && j.errors.length)
            foot.textContent = '抓取出错：' + j.errors.map(e=>e.course + '：' + e.msg).join('；');
          else
            foot.textContent = '抓取失败：' + ((j && j.msg) || '请稍后重试');
        }
        return;
      }
      if (j.hint === 'no_courses' || !j.courses_all){
        toast(j.msg || '还没扫到课程');
        if (foot) foot.textContent = j.msg || '还没扫到课程，先让刷课跑几分钟';
        return;
      }
      shouldReload = true;
      const errn = (j.errors || []).length;
      toast('抓到 ' + j.auto + ' 条作业' + (errn ? ('，' + errn + ' 门课失败') : ''));
    }catch(e){
      toast('连不上看板');
      if (foot) foot.textContent = '连不上看板服务，请确认刷课程序正在运行';
    }finally{
      loading = false;
      if (btn){ btn.disabled = false; btn.textContent = old; }
      if (shouldReload) await load(true);
    }
  }

  /* ---- 15 秒一跳：只改文本，档位变了才重排 ---- */
  function tick(){
    if (!loaded) return;
    const now = Date.now();
    let repaint = false;
    document.querySelectorAll('#hwList .hw-row').forEach(el=>{
      const it = ITEMS.find(x=>x.id === el.dataset.id);
      if (!it) return;
      const ms = it.due ? it.due - now : 0;
      const lv = lvOf(it, ms);
      if (lv !== el.dataset.lv){ repaint = true; return; }
      const cd = el.querySelector('.hw-cd');
      if (cd && !isDone(it)) cd.textContent = it.due ? leftText(ms) : '未设截止';
    });
    const pv = document.querySelector('#hwPane .v[data-cd]');
    const sel = ITEMS.find(x=>x.id === SEL);
    if (pv && sel && sel.due && !isDone(sel)) pv.textContent = leftText(sel.due - now);
    paintHero();
    if (repaint) paintList();
  }

  const rb = $('#btnHwReload');
  if (rb){
    rb.textContent = '刷新列表';
    rb.title = '去优课作业页重新抓一遍截止时间（约 5~25 秒）';
    rb.onclick = ()=>refreshRemote(rb);
  }
  document.addEventListener('hw:open', ()=>{
    /* 第一次进来读一次清单；抓取只在用户点「刷新列表」时发生，不进页面就自动抓 */
    load(false);
  });
  setInterval(tick, 15000);
})();

