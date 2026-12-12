/* ---------- 讨论：一屏三层（还差多少 / 各课 / 最近发了什么） ----------
   2026-11-12 重排。改之前这一页有 3 个「开始」入口（标题行「自动回复」、
   卡里「自动回复」、「开始自动发表」）、2 段重复说明、1 个永远空着的
   「发表进度」框，用户看不出该点哪个、也看不出点了会发生什么。
   现在：
     · 主按钮只有一个，点它会先说明「会真发帖」，方式/顺序/方向在它旁边选
     · 成绩只读一次：开跑时把看板刚读到的成绩直接复用（后端 grades 有缓存，
       默认 15 分钟内不重复读页面），不再逐课重抓
     · 各课情况把「成绩分母」和「本轮分子」合成一行，不出现两处数字打架
     · 流水默认两行摘要，点开看全文 */
(function(){
  const $id = (s)=>document.getElementById(s);
  const runBtn = $id('dsRun'), dryBtn = $id('dsDry'), autoBtn = $id('dsAuto'),
        stopBtn = $id('dsStop'), forceBtn = $id('dsForce'), dumpBtn = $id('dsDump'),
        cycleBtn = $id('dsCycle'), modeSel = $id('dsMode'),
        statEl = $id('dsStat'), preview = $id('dsPreview'), hist = $id('dsHist'),
        leftEl = $id('dsLeft'), unitEl = $id('dsLeftUnit'), subEl = $id('dsSub'),
        pFill = $id('dsProgFill'), roundTag = $id('dsRoundTag'),
        gBtn = $id('dsGrades'), gBox = $id('dsGradeBox'), gMeta = $id('dsGradeMeta'),
        gHd = $id('dsGradeHd'), gAllBtn = $id('dsGradeAll'),
        cSel = $id('dsCourse'), rHd = $id('dsRunHd'),
        rBtn = $id('dsRuns2'), logBtn = $id('dsLogBtn'),
        rBox = $id('dsRunBox'), rMeta = $id('dsRunsMeta'),
        ordSel = $id('dsOrder'), dirSel = $id('dsDirection');
  /* 定向精准讨论：默认折叠，复用上面的课程下拉，自带独立的「填完直接发表」勾选 */
  const dtBox = $id('dtBox'), dtBoard = $id('dtBoard'), dtPull = $id('dtPull'),
        dtToggle = $id('dtToggle'), dtList = $id('dtList'), dtFilter = $id('dtFilter'),
        dtCount = $id('dtCount'), dtClear = $id('dtClear'), dtHint = $id('dtHint'),
        dtIgnore = $id('dtIgnore'), dtSubmit = $id('dtSubmit'), dtRun = $id('dtRun'),
        dtStop = $id('dtStop'), dtMsg = $id('dtMsg'), dtProgress = $id('dtProgress');
  const dtSetOpen = (open)=>{
    if (!dtBox) return;
    dtBox.classList.toggle('folded', !open);
    if (dtToggle){
      dtToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    if (open){
      const sb = $id('dsStrategyBody'), st = $id('dsStrategyBtn');
      if (sb) sb.hidden = true;
      if (st) st.setAttribute('aria-expanded', 'false');
    }
  };
  if (dtToggle) dtToggle.onclick = ()=> dtSetOpen(dtBox.classList.contains('folded'));
  if (!cycleBtn || !runBtn) return;

  let auto = false, busy = false, srvBusy = false, srvFetching = false, prevSrv = false;
  let lastProgress = null, lastState = null, confLoaded = false, gBusy = false;
  let gradeRows = [];      // /discuss/grades 的结果（可能是缓存里复用的）
  let gradeTs = '';        // 全量成绩抓到的时间串
  let gradeCourseTs = {};  // 单课重读成绩的时间串（按 course_id 独立记录，不污染其他课进度）
  let gradeAge = null;     // 多少秒前抓的
  let courseSig = '';      // 各课列表的重绘签名，避免每 2 秒重建一次 DOM
  let runsSig = '';        // 最近流水重绘签名：内容没变不重建 DOM，滚轮纹丝不动
  let runsLoading = false; // 防止并发拉取流水
  let lastRunsAt = 0;      // 上次拉取流水时间（运行中每 5 秒自动刷一次）
  let lastRunsKey = '';    // 进度变化签名：有新发/失败立刻刷新流水
  /* 定向精准讨论的本地状态：话题列表只从 /discuss/topics 来，勾选不落盘 */
  let topicRows = [], picked = new Set(), dtHints = {};
  let targetedSnap = null, targetedSig = '', dtBusy = false, dtLocalBusy = false;

  /* ---------- 选课（2026-11-16） ----------
     courseSel='' = 全部课程，行为和以前完全一样。
     选中某门课只改三件事：列表只看这门、重读成绩只读这门、发表只跑这门。
     数据还是同一份（gradeRows / 流水接口），切回「全部课程」立刻恢复原样。 */
  const LS_COURSE = 'autoplay.discCourse';
  let courseSel = '';
  try{ courseSel = localStorage.getItem(LS_COURSE) || ''; }catch(e){ courseSel = ''; }
  let runLimit = 50;       // 流水一次显示多少条（分页窗口，切课不变）
  let runsHasMore = false;

  const fetchT = (url, opt, ms)=>{
    const ctl = new AbortController();
    const t = setTimeout(()=>ctl.abort(), ms || 20000);
    return fetch(url, Object.assign({}, opt || {}, {signal: ctl.signal}))
      .finally(()=>clearTimeout(t));
  };
  const errText = (e)=> (e && e.name === 'AbortError')
    ? '超时：浏览器没回话，看看优课/DeepSeek 两个标签页都开着没'
    : ('请求失败：' + (e && e.message || e));
  /* 本轮进度：条和数字同源更新，别只剩一根没标注的线 */
  const setProg = (v)=>{
    const w = pctClamp(v);
    pFill.style.width = w + '%';
    const pc = $id('dsProgPct');
    if (pc) pc.textContent = Math.round(w) + '%';
  };
  const setStat = (txt, cls)=>{ statEl.textContent = txt || '';
    statEl.className = 'dpStat' + (cls ? ' ' + cls : ''); };

  const el = (tag, cls, txt)=>{
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt !== undefined && txt !== null) n.textContent = txt;
    return n;
  };
  const num = (v, dflt)=>
    (v === null || v === undefined || v === '') ? (dflt === undefined ? '—' : dflt)
                                                : Math.round(Number(v) * 100) / 100;
  const cname = (c)=> ((c.course || '').trim() || ('课程 ' + c.course_id));
  /* 选中课程的显示名：优先成绩表，其次下拉里已有的选项，最后兜底 */
  const courseNameOf = (cid)=>{
    const hit = gradeRows.find(g=> String(g.course_id) === String(cid));
    if (hit) return cname(hit);
    if (cSel){
      const opt = [].slice.call(cSel.options).find(o=> o.value === String(cid));
      if (opt) return opt.textContent;
    }
    return '课程 ' + cid;
  };
  const pctClamp = (v)=> Math.max(0, Math.min(100, Number(v) || 0));
  const fmtClock = (s)=> (s && String(s).length >= 16) ? String(s).slice(11, 16) : '';
  const fmtTs = (s)=> (s && String(s).length >= 16) ? String(s).slice(5, 16) : (s || '');

  const PHASE = {extract:'抓话题…', ask:'问 DeepSeek…', fill:'填进输入框…',
                 submit:'发表中…', cooldown:'等待冷却…', pacing:'准备下一题…',
                 open_board:'切换课程…', open_topic:'打开话题…',
                 stopping:'停止中…', refresh:'取成绩…', cycle:'自动发表中…',
                 login:'登录已失效，请重新登录',
                 waiting:'已填好，等你点发表', idle:'完成', error:'出错'};

  const isUnweighted = (pl, pg)=>
    !!((pl && (pl.unweighted || Number(pl.weight) <= 0)) ||
       (pg && (pg.unweighted || pg.status === '不计分')));

  /* ---------- ① 结论行与各课行统一口径 ----------
     顶部大数字、进度条、侧栏角标与下方「各课还差多少」共用同一份 mergedRows + rowStats，
     避免重读成绩或只跑单门课后，上面停在旧轮次数字、下面已是新成绩数字而互相打架。 */
  const rowProgNewer = (cid, p)=>{
    if (!p || !p.started_at) return false;
    const ts = gradeCourseTs[String(cid)] || gradeTs;
    return !ts || (p.started_at >= ts);
  };

  const mergedRows = ()=>{
    const p = lastProgress || {}, cs = p.courses || [];
    const byCid = {};
    cs.forEach(c=>{
      const cid = String(c.course_id);
      if (rowProgNewer(cid, p)) byCid[cid] = c;
    });
    const out = [], seen = {};
    gradeRows.forEach(g=>{
      const cid = String(g.course_id);
      seen[cid] = 1;
      out.push({cid, name: cname(g), plan: g.discuss || null,
                prog: byCid[cid] || null, newer: !!byCid[cid]});
    });
    cs.forEach(c=>{
      const cid = String(c.course_id);
      if (seen[cid] || !byCid[cid]) return;
      out.push({cid, name: cname(c), plan: null, prog: c, newer: true});
    });
    return out;
  };

  const rowStats = (it)=>{
    const pl = it.plan, pg = it.prog;
    const unw = isUnweighted(pl, pg);
    const done = pg ? num(pg.done, 0) : (pl ? num(pl.done, 0) : 0);
    const left = unw ? 0 : (pg ? num(pg.left, 0)
                    : (pl ? num(pl.target_posts, 0) : 0));
    const target = unw ? done : (pg ? num(pg.target, 0)
                      : (pl ? done + left : 0));
    const pct = unw ? 0 : (pg ? pctClamp(pg.pct)
                  : (target ? Math.round(done * 100 / target) : 0));
    return {unw, done, target, left, pct};
  };

  const renderHead = ()=>{
    leftEl.parentNode.classList.remove('blank');
    unitEl.hidden = false;
    const p = lastProgress || {}, t = p.total || {};
    const all = mergedRows();
    const scopeRows = courseSel
      ? all.filter(x=> String(x.cid) === courseSel) : all;
    const only = courseSel ? courseNameOf(courseSel) : '';

    if (!scopeRows.length){
      if (courseSel){
        /* 选了课但还没读到它的成绩：别摆一个假 0，直接说下一步 */
        leftEl.textContent = '这门课还没读';
        leftEl.parentNode.classList.add('blank');
        unitEl.hidden = true;
        setProg(0);
        subEl.textContent = '点「重读这门成绩」加载进度';
        roundTag.hidden = true;
      } else {
        /* 还没数据时不要摆一个「— 条待发」：读起来像坏了 */
        leftEl.textContent = '还没读成绩';
        leftEl.parentNode.classList.add('blank');
        unitEl.hidden = true;
        setProg(0);
        subEl.textContent = '点「重读成绩」加载各课进度';
        roundTag.hidden = true;
      }
    } else {
      let sumDone = 0, sumTarget = 0, sumLeft = 0, countedRows = 0;
      scopeRows.forEach(it=>{
        const st = rowStats(it);
        if (st.unw || (!it.plan && !it.prog)) return;
        countedRows += 1;
        sumDone += st.done;
        sumTarget += st.target;
        sumLeft += st.left;
      });
      const scopePct = countedRows
        ? (sumTarget ? Math.round(sumDone * 100 / sumTarget) : 100)
        : 0;
      const pc = (courseSel && scopeRows[0] && scopeRows[0].prog) ? scopeRows[0].prog : null;
      const hasActiveRound = !courseSel && scopeRows.some(it=> !!it.prog)
        && t.need !== undefined && t.need !== null;
      const roundCoversAll = hasActiveRound && (p.courses || []).length >= scopeRows.length;

      leftEl.textContent = sumLeft;
      unitEl.textContent = '条待发';
      setProg(pc ? rowStats(scopeRows[0]).pct : scopePct);

      if (pc){
        /* 单课有效轮次：分母用本轮需发 pc.need（以前错写成 pc.target，导致本轮已发与分母对不上） */
        subEl.textContent = '只看 ' + only + ' · 第 ' + (p.round || 1)
          + ' 轮 · 本轮已发 ' + num(pc.posted, 0) + '/' + num(pc.need, 0) + ' 条';
        roundTag.hidden = false;
        roundTag.textContent = (p.phase === 'done' || p.phase === 'stopped')
          ? '上一轮结束' : '进行中';
        roundTag.className = 'dpTag' + ((p.phase === 'done') ? '' : ' live');
      } else if (roundCoversAll){
        subEl.textContent = '第 ' + (p.round || 1) + ' 轮 · 本轮已发 '
          + num(t.posted, 0) + '/' + num(t.need, 0) + ' 条 · 成绩 '
          + (fmtClock(p.refreshed_at) || '—') + (p.grades_reused ? '（复用）' : '');
        roundTag.hidden = false;
        roundTag.textContent = (p.phase === 'done' || p.phase === 'stopped')
          ? '上一轮结束' : '进行中';
        roundTag.className = 'dpTag' + ((p.phase === 'done') ? '' : ' live');
      } else if (hasActiveRound){
        subEl.textContent = scopeRows.length + ' 门课 · 第 ' + (p.round || 1)
          + ' 轮仅跑 ' + (p.courses || []).length + ' 门（已发 '
          + num(t.posted, 0) + '/' + num(t.need, 0) + ' 条）';
        roundTag.hidden = false;
        roundTag.textContent = (p.phase === 'done' || p.phase === 'stopped')
          ? '上一轮结束' : '进行中';
        roundTag.className = 'dpTag' + ((p.phase === 'done') ? '' : ' live');
      } else {
        const tsShow = (courseSel && gradeCourseTs[courseSel]) || gradeTs;
        subEl.textContent = (courseSel ? ('只看 ' + only) : (scopeRows.length + ' 门课'))
          + ' · 成绩 ' + (fmtClock(tsShow) || '刚刚')
          + (!courseSel && gradeAge !== null && gradeAge > 90
            ? '（' + Math.round(gradeAge / 60) + ' 分钟前）' : '');
        roundTag.hidden = true;
      }
    }
    /* 侧栏「讨论」行角标：仅在优课在线或正在跑讨论时展示，避免离线残留数字误导 */
    const _bdg = document.getElementById('bNDiscuss');
    if (_bdg){
      const _blank = leftEl.parentNode.classList.contains('blank');
      const _v = _blank ? '' : String(leftEl.textContent || '');
      const _last = (typeof LIVE_LAST !== 'undefined' && LIVE_LAST) ? LIVE_LAST : null;
      /* st.busy 是 v1.33.0 引入的笔误：本函数作用域里根本没有 st（38 行那个 st 在
         别的函数里），renderHead 一跑到这里就 ReferenceError，异常被 loadRuns 的
         catch 静默吞掉 → renderRuns 永远不执行 → 执行流水永远「暂无记录」
         （2026-12-12 UI 冒烟 4 项失败的根因）。本意是「讨论正在跑」，与 core.js
         currentTask 同源：window.DISC_STATE.busy。 */
      const _disc = (typeof DISC_STATE !== 'undefined' && DISC_STATE) || {};
      const _uoocOnline = !!(_disc.busy || (_last && ((_last.tabs && _last.tabs.uooc) || _last.platform_key === 'uooc')));
      if (_uoocOnline && /^\d+$/.test(_v) && Number(_v) > 0){
        _bdg.hidden = false;
        _bdg.textContent = _v;
        _bdg.title = '优课讨论还差 ' + _v + ' 条';
      } else {
        _bdg.hidden = true;
        _bdg.title = '';
      }
    }
  };

  const detailLine = (pl, pg, newer, done, target)=>{
    if (isUnweighted(pl, pg)){
      return '讨论权重 0%（不计分，不参与自动发表）' + (done > 0 ? (' · 已发 ' + done + ' 条') : '');
    }
    if (pg && newer && (pg.status === '切课失败' || pg.status === '提交被拦' || pg.status === '需登录') && pg.msg){
      return pg.msg;
    }
    const bits = [];
    if (pg && newer){
      bits.push('已发 ' + done + '/' + target + ' 条');
      if (num(pg.posted, 0) > 0) bits.push('本轮 +' + num(pg.posted, 0));
      if (pl && pl.per_post) bits.push('每条 ' + num(pl.per_post) + ' 分');
      return bits.join(' · ');
    }
    if (pl){
      bits.push('已发 ' + num(pl.done, 0) + ' 条 · 累计 ' + num(pl.score) + '/'
                + num(pl.cap) + ' 分');
      if (pl.per_post) bits.push('每条 ' + num(pl.per_post) + ' 分');
      return bits.join(' · ');
    }
    return '成绩页里没有「讨论」这一项';
  };

  /* 下拉选项跟课程表同步：只在课程集合变化时重建，别每 2 秒刷一次 */
  const renderCourseSelect = (rows)=>{
    if (!cSel) return;
    const sig = rows.map(r=> String(r.cid) + ':' + (r.name || '')).join('|')
      + '#' + courseSel;
    if (cSel.dataset.sig === sig) return;
    cSel.dataset.sig = sig;
    cSel.innerHTML = '';
    const all = el('option');
    all.value = '';
    all.textContent = '全部课程' + (rows.length ? '（' + rows.length + ' 门）' : '');
    cSel.appendChild(all);
    rows.forEach(r=>{
      const o = el('option');
      o.value = String(r.cid);
      o.textContent = r.name || ('课程 ' + r.cid);
      cSel.appendChild(o);
    });
    /* 只读过这一门、课程表里还没它：留个占位，别把选中悄悄清掉 */
    if (courseSel && !rows.some(r=> String(r.cid) === courseSel)){
      const o = el('option');
      o.value = courseSel;
      o.textContent = '课程 ' + courseSel;
      cSel.appendChild(o);
    }
    cSel.value = courseSel || '';
  };

  /* 选了课，标题/按钮文案跟着改：让用户一眼看出「现在只处理这一门」 */
  const syncCourseUi = ()=>{
    const only = !!courseSel;
    if (gHd) gHd.textContent = only ? '这门课还差多少' : '各课还差多少';
    if (rHd) rHd.textContent = only ? '这门课最近发了什么' : '最近发了什么';
    if (gAllBtn) gAllBtn.hidden = !only;
    if (gBtn) gBtn.textContent = only ? '重读这门成绩' : '重读成绩';
  };

  /* 切课程：只改范围，不读浏览器。成绩要新的得自己点「重读」 */
  const setCourse = (cid)=>{
    cid = String(cid || '');
    if (cid === courseSel) return;
    courseSel = cid;
    try{
      if (cid) localStorage.setItem(LS_COURSE, cid);
      else localStorage.removeItem(LS_COURSE);
    }catch(e){ /* 隐私模式禁用 localStorage 也不影响本次会话 */ }
    courseSig = '';
    if (gBox) gBox.scrollTop = 0;
    if (rBox) rBox.scrollTop = 0;
    /* 切课后清空上一门课拉取的定向话题，防止把 A 课的 href 带到 B 课去执行 */
    if (topicRows.length || picked.size || targetedSnap){
      topicRows = []; picked.clear(); dtHints = {};
      targetedSnap = null; targetedSig = '';
      if (typeof dtRenderTopics === 'function') dtRenderTopics();
      if (typeof dtSetMsg === 'function') dtSetMsg('');
    }
    if (dtProgress){
      dtProgress.textContent = cid
        ? ('已选《' + courseNameOf(cid) + '》')
        : '选定课程后可按话题勾选';
    }
    renderCourseSelect(mergedRows());
    syncCourseUi();
    renderCourses();
    renderHead();
    syncMode();
    loadRuns();                 // 流水换成这门课的
  };

  const renderCourses = ()=>{
    const all = mergedRows();
    const rows = courseSel
      ? all.filter(x=> String(x.cid) === courseSel) : all;
    /* 签名带上 courseSel 与权重/状态信息：避免漏重绘 */
    const sig = courseSel + '|' + JSON.stringify(rows.map(x=>[x.cid, x.name,
      x.plan && [x.plan.done, x.plan.score, x.plan.target_posts, x.plan.full, x.plan.weight, x.plan.unweighted],
      x.prog && [x.prog.done, x.prog.left, x.prog.pct, x.prog.posted, x.prog.status, x.prog.unweighted, x.prog.msg]]));
    if (sig === courseSig) return;
    courseSig = sig;
    renderCourseSelect(all);
    syncCourseUi();
    const keepTop = gBox.scrollTop;      /* 刷新前后滚动位置保持一致 */
    gBox.innerHTML = '';
    if (!rows.length){
      gBox.classList.add('empty');
      gBox.appendChild(el('div', 'dbox-hint', courseSel
        ? '尚未读取这门课成绩，点「重读这门成绩」加载'
        : '点「重读成绩」加载各课讨论进度'));
      gMeta.textContent = '';
      return;
    }
    gBox.classList.remove('empty');
    rows.forEach(it=>{
      const pl = it.plan, pg = it.prog;
      const st = rowStats(it);
      const unw = st.unw, done = st.done, target = st.target, left = st.left, pct = st.pct;

      let badge = '—', cls = '';
      if (!pl && !pg){ badge = '没讨论项'; }
      else if (unw){ badge = '不计分 / 权重 0%'; cls = 'muted'; }
      else if (pg && pg.status === '切课失败'){ badge = '切课失败'; cls = 'err'; }
      else if (pg && pg.status === '提交被拦'){ badge = '提交被拦'; cls = 'err'; }
      else if (pg && pg.status === '需登录'){ badge = '需重新登录'; cls = 'warn'; }
      else if (pg && pg.status === '无话题'){ badge = '没帖子'; cls = 'warn'; }
      else if (pg && pg.left !== undefined && Number(pg.left) <= 0){ badge = '已满'; cls = 'ok'; }
      else if (pl && pl.full){ badge = '已满分'; cls = 'ok'; }
      else if (pl && pl.policy === 'participate' &&
               done >= num(pl.participate_posts, 0)){ badge = '参与档已够'; cls = 'ok'; }
      else if (pl && pl.policy === 'participate')
        badge = '参与档 ' + done + '/' + num(pl.participate_posts, 0);
      else badge = '还差 ' + left + ' 条';

      const row = el('div', 'dpRow' + (String(it.cid) === courseSel ? ' sel' : '') + (unw ? ' muted' : ''));
      const l1 = el('div', 'dpRow-l1');
      l1.appendChild(el('b', '', it.name || ('课程 ' + it.cid)));
      l1.appendChild(el('span', 'dpTag' + (cls ? ' ' + cls : ''), badge));
      row.appendChild(l1);
      row.appendChild(el('div', 'dpRow-l2',
        detailLine(pl, pg, it.newer, done, target)));
      const bar = el('div', 'dpBar'), fill = el('i');
      fill.style.width = pct + '%';
      if (cls === 'ok') fill.style.background = 'var(--ok)';
      else if (cls === 'warn') fill.style.background = 'var(--warn)';
      else if (cls === 'err') fill.style.background = 'var(--err)';
      bar.appendChild(fill);
      row.appendChild(bar);
      /* 第二个入口：点课程行等于选它；再点一次回全部 */
      row.tabIndex = 0;
      row.setAttribute('role', 'button');
      row.title = (it.name || '') + (pl && pl.per_post_src
        ? ' · 单条分值来源：' + pl.per_post_src : '')
        + (String(it.cid) === courseSel ? ' · 再点一下看全部' : ' · 点一下只看这门课');
      row.onclick = ()=> setCourse(String(it.cid) === courseSel ? '' : String(it.cid));
      row.onkeydown = (e)=>{
        if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); row.click(); }
      };
      gBox.appendChild(row);
    });
    if (gradeTs) gMeta.textContent = '成绩 ' + (fmtClock(gradeTs) || '—');
    else gMeta.textContent = courseSel ? '' : '本轮进度';
    gBox.scrollTop = keepTop;
  };

  /* ---------- ④ 最近发了什么：两行摘要，点开看全文 ---------- */
  const renderRuns = (rows)=>{
    const sig = courseSel + '|' + runLimit + '|' + (runsHasMore ? '1' : '0') + '|'
      + JSON.stringify((rows || []).map(r=>[r.ts, r.href, r.submitted, r.submit_ok, r.fail_reason, r.delta_score]));
    if (sig === runsSig) return;
    runsSig = sig;
    const keepTop = rBox.scrollTop;      /* 刷新前后滚动位置保持一致 */
    rBox.innerHTML = '';
    if (!rows || !rows.length){
      rBox.appendChild(el('div', 'dbox-hint', courseSel
        ? '这门课暂无发表记录'
        : '暂无记录'));
      rMeta.textContent = '';
      return;
    }
    rows.slice().reverse().forEach(r=>{
      const isSubmitFail = (r.submit_ok === false)
        || (r.action === 'cycle' && r.submitted === false);
      const row = el('div', 'dpRun' + (isSubmitFail ? ' fail' : ''));
      const l1 = el('div', 'dpRun-l1');
      const bt = el('b', '', r.title || '(没抓到标题)');
      bt.title = r.title || '';
      l1.appendChild(bt);
      if (isSubmitFail){
        l1.appendChild(el('span', 'dpTag err', '提交被拦下 / 未发出'));
      }
      l1.appendChild(el('span', 'rt', fmtTs(r.ts)));
      row.appendChild(l1);

      const where = (r.action === 'cycle')
        ? (r.course || '—') + ' · 给 ' + (r.author || '无名')
          + ' · 第 ' + (r.list_index || 0) + '/' + (r.list_total || 0) + ' 条'
        : ((r.board || '—') + ' · ' + num(r.chars, 0) + ' 字');
      const stTxt = isSubmitFail ? '未发出（未计入进度）'
        : (r.submitted ? '已发表' : '只填未发');
      const l2 = el('div', 'dpRun-l2', where + ' · ' + stTxt);
      const d = Number(r.delta_score);
      if (!isSubmitFail && r.delta_score !== undefined && r.delta_score !== null && !isNaN(d)){
        l2.appendChild(el('span', d > 0 ? 'up' : '', d > 0 ? (' · +' + d) : ' · 没涨分'));
      }
      row.appendChild(l2);
      if (isSubmitFail){
        const why = r.fail_reason || r.page_notice
          || '点击发表后输入框未清空，可能被平台拦下或点错按钮';
        row.appendChild(el('div', 'dpRun-err', '原因：' + why));
      }
      row.appendChild(el('p', 'dpRun-ans', r.answer || '（这条没记到答案）'));
      row.appendChild(el('span', 'dpRun-more', '点开看全文'));
      row.onclick = ()=> row.classList.toggle('open');
      kbdRow(row);
      rBox.appendChild(row);
    });
    rMeta.textContent = '最近 ' + rows.length + ' 条' + (courseSel ? ' · 只看这门' : '');
    /* 分页窗口：一次 50 条，翻页状态存在 runLimit 里，切课/刷新都不重置。
       接口最多给 500 条，到顶就不再显示按钮。 */
    if (runsHasMore && runLimit < 500){
      const more = el('button', 'dpMore', '再多看 50 条');
      more.type = 'button';
      more.onclick = ()=>{
        more.disabled = true;
        runLimit += 50;
        runsSig = '';
        loadRuns();
      };
      rBox.appendChild(more);
    }
    rBox.scrollTop = keepTop;
  };

  const loadRuns = async (force)=>{
    if (runsLoading) return;
    runsLoading = true;
    if (force) runsSig = '';
    try{
      /* 定向：只拉这门课的流水（后端先过滤再取最后 N 条，不会漏）。
         没选课就是全局，和以前一样。 */
      const u = '/discuss/runs?limit=' + runLimit
        + (courseSel ? '&course_id=' + encodeURIComponent(courseSel) : '');
      const [r, p] = await Promise.all([
        fetchT(u, null, 8000).then(x=>x.json()),
        fetchT('/discuss/progress', null, 5000).then(x=>x.json()).catch(()=>({ok:false}))
      ]);
      lastRunsAt = Date.now();
      if (p && p.ok && p.progress && p.progress.total){
        lastProgress = p.progress;
        renderHead();
      }
      if (r && r.ok){
        runsHasMore = !!r.has_more;
        renderRuns(r.runs || []);
      }
    }catch(e){ /* 看板没起来就静默，别在界面上刷红字 */ }
    finally{
      runsLoading = false;
    }
  };

  /* ---------- 读成绩：maxAge=0 强制重读；开页时只复用缓存 ----------
     all=true 表示不管当前选中哪门课，都按「全部课程」读（开页复用全量缓存用）。
     否则选课时只读这一门：一门约 15 秒，不用等 N 门。 */
  const loadGrades = async (maxAge, all)=>{
    if (gBusy) return;
    gBusy = true; gBtn.disabled = true;
    const prevMeta = gMeta.textContent;
    const ids = (all || !courseSel) ? null : [courseSel];
    const onlyName = courseSel ? courseNameOf(courseSel) : '';
    if (maxAge === 0){
      gMeta.textContent = '读成绩…';
      setStat(ids ? ('只读「' + onlyName + '」的成绩，其他课不动（约 15 秒）')
                  : '正在逐课读成绩，每门约 15 秒', 'warn');
    }
    try{
      let q = (maxAge === null || maxAge === undefined) ? '' : ('?max_age=' + maxAge);
      if (ids) q += (q ? '&' : '?') + 'ids=' + encodeURIComponent(ids.join(','));
      const r = await fetchT('/discuss/grades' + q, null, 180000).then(x=>x.json());
      if (!r.ok){
        gMeta.textContent = prevMeta;
        /* 失败别清空已有列表（清空后签名没变，会一直空着）。
           先清掉旧的红字提示再插入新的，避免连点失败无限叠加。 */
        gBox.querySelectorAll('.dbox-hint.err').forEach(n=>n.remove());
        const tip = el('div', 'dbox-hint err', r.msg || '读不到成绩');
        gBox.insertBefore(tip, gBox.firstChild);
        setStat(r.msg || '读不到成绩', 'err');
        return;
      }
      /* 定向读只回一门：合并进已有列表，别把其他课的数据冲掉 ——
         否则切回「全部课程」就只剩这一门，看起来像数据丢了。 */
      const incoming = r.courses || [];
      if (ids && gradeRows.length){
        const order = gradeRows.map(g=> String(g.course_id));
        const map = {};
        gradeRows.forEach(g=>{ map[String(g.course_id)] = g; });
        incoming.forEach(g=>{
          const k = String(g.course_id);
          if (!(k in map)) order.push(k);
          map[k] = g;
        });
        gradeRows = order.map(k=> map[k]).filter(Boolean);
        if (r.cached_at){
          ids.forEach(k=>{ gradeCourseTs[String(k)] = r.cached_at; });
        }
      } else {
        gradeRows = incoming;
        gradeTs = r.cached_at || gradeTs;
        gradeCourseTs = {};
        gradeAge = (r.cached_age === undefined ? null : r.cached_age);
      }
      courseSig = '';
      renderCourses();
      renderHead();
      /* 成功不额外报一句：上面「成绩 14:02」和下面每门课的数字就是回执；
         定向读有一句明确回执，用户知道只更新了这一门 */
      if (maxAge === 0) setStat(ids ? ('已更新「' + onlyName + '」') : '');
    }catch(e){
      gMeta.textContent = prevMeta;
      setStat(errText(e), 'err');
    }finally{
      gBusy = false; gBtn.disabled = false;
    }
  };

  /* 开页/切页时：后端有缓存就直接用，没有就保持空态等用户点按钮 —— 
     不在这里偷偷开浏览器读 15 秒，那会打断正在刷的课。
     用 all=true 走「全部课程」的缓存 key，和上次真读的那份对上。 */
  const pullCached = ()=>{
    if (gradeRows.length) return;
    const age = lastState && lastState.grades_age;
    if (age === null || age === undefined) return;
    if (age > 1800) return;
    loadGrades(1800, true);
  };

  /* ---------- ② 设置：方式决定主按钮叫什么 ---------- */
  const stratBtn = $id('dsStrategyBtn'), stratBody = $id('dsStrategyBody'), stratLbl = $id('dsStrategyLbl');
  if (stratBtn && stratBody){
    stratBtn.onclick = ()=>{
      const open = stratBody.hidden;
      stratBody.hidden = !open;
      stratBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) dtSetOpen(false);
    };
  }
  const syncStrategyLabel = ()=>{
    if (!stratLbl) return;
    const m = modeSel ? modeSel.value : 'cycle';
    const o = ordSel ? ordSel.value : 'asc';
    const d = dirSel ? dirSel.value : 'new_first';
    const isDef = (m === 'cycle' && o === 'asc' && d === 'new_first');
    stratLbl.textContent = isDef ? '发帖策略（默认）' : '发帖策略（已自定义）';
  };
  const saveCycleConf = ()=>{
    syncStrategyLabel();
    if (!ordSel || !dirSel) return;
    fetchT('/discuss/config', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({cycle_order: ordSel.value,
                            cycle_direction: dirSel.value})
    }, 6000).catch(()=>{});
  };
  const syncMode = ()=>{
    const m = modeSel ? modeSel.value : 'cycle';
    /* 选了课就把范围写进按钮名：点之前就知道只会跑这一门 */
    cycleBtn.textContent = courseSel
      ? ((m === 'to_full') ? '刷满这门课' : '发表这门课')
      : ((m === 'to_full') ? '按成绩刷满' : '开始自动发表');
    /* 刷满按每门课的差额走，顺序/方向用不上 —— 收起来，别让人以为能调 */
    document.querySelectorAll('.dpCfg-ord,.dpCfg-dir').forEach(n=>{
      n.hidden = (m === 'to_full');
    });
    syncStrategyLabel();
  };
  if (modeSel) modeSel.onchange = syncMode;
  if (ordSel) ordSel.onchange = saveCycleConf;
  if (dirSel) dirSel.onchange = saveCycleConf;
  if (cSel) cSel.onchange = ()=> setCourse(cSel.value);
  if (gAllBtn) gAllBtn.onclick = ()=> setCourse('');

  const setAuto = (v)=>{
    auto = !!v;
    if (!autoBtn) return;
    autoBtn.textContent = '发表：' + (auto ? '开' : '关');
    autoBtn.classList.toggle('on', auto);
  };

  /* 跑起来就把主按钮换成「停止」：一轮可能几十分钟，没停止按钮只能干等 */
  const setRun = (on)=>{
    srvBusy = !!on;
    runBtn.disabled = srvBusy || busy;
    dryBtn.disabled = srvBusy || busy;
    forceBtn.disabled = srvBusy || busy;
    cycleBtn.hidden = srvBusy;
    stopBtn.hidden = !srvBusy;
  };

  const go = async (dry, force, mode)=>{
    if (busy || srvBusy) return;
    busy = true; setRun(false);
    const scope = courseSel ? ('「' + courseNameOf(courseSel) + '」· ') : '';
    setStat(scope + (dry ? '试通道…' : (mode === 'cycle' ? '取成绩…'
            : (mode === 'to_full' ? '按成绩刷…' : '开始…'))), 'warn');
    try{
      const r = await fetchT('/discuss/run', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({dry: !!dry,
                              submit: (mode === 'to_full' || mode === 'cycle') ? true : (!dry && auto),
                              force: !!force, mode: mode || 'once',
                              /* 选了课就只跑这一门（后端 only/courses 支持）；
                                 没选课不传，行为和以前完全一样 */
                              courses: courseSel ? [courseSel] : undefined,
                              /* 逐课发跑完一轮歇一下自动开下一轮，直到发满或点停止 */
                              loop: mode === 'cycle',
                              order: (ordSel && ordSel.value) || 'asc',
                              direction: (dirSel && dirSel.value) || 'new_first',
                              /* 刚读过的成绩直接复用，别让这一轮再逐课重抓 */
                              reuse_sec: 900})
      }, 8000).then(x=>x.json());
      setStat(r.msg || (r.ok ? '已开始' : '没能开始'), r.ok ? (mode ? 'warn' : '') : 'err');
      if (r.ok && (mode === 'to_full' || mode === 'cycle')){ loadRuns(); }
    }catch(e){
      setStat(errText(e), 'err');
    }finally{
      busy = false; setRun(srvBusy);
      tick();
    }
  };

  cycleBtn.onclick = ()=>{
    if (busy || srvBusy) return;
    const m = (modeSel && modeSel.value) || 'cycle';
    /* 选课防呆：当前选「全部课程」但浏览器正打开某一门待刷课程时，给出快捷二选一，
       防止用户以为只刷眼前这门课，结果程序切到别的课跑起来。 */
    const curOpen = (!courseSel && lastState && lastState.current_course && lastState.current_course.course_id)
      ? lastState.current_course : null;
    if (curOpen){
      const curCid = String(curOpen.course_id);
      const hitRow = mergedRows().find(r=> String(r.cid) === curCid);
      const unw = hitRow ? isUnweighted(hitRow.plan, hitRow.prog) : false;
      const doneFull = hitRow && (
        (hitRow.prog && hitRow.prog.left !== undefined && Number(hitRow.prog.left) <= 0) ||
        (hitRow.plan && (hitRow.plan.full || Number(hitRow.plan.target_posts || 0) <= 0))
      );
      if (!unw && !doneFull && typeof askChoice === 'function'){
        const curName = (hitRow && hitRow.name) || curOpen.name || courseNameOf(curCid);
        const desc = '检测到浏览器正在打开《' + curName + '》，而你当前选的是「全部课程」。\n'
          + '要只刷当前这门课，还是按顺序刷全部课程？（权重 0% 不计分课程会自动跳过）';
        askChoice({
          title: '要只刷当前打开的课吗？',
          desc: desc,
          ok: '只刷《' + curName.slice(0, 14) + '》',
          alt: '按顺序刷全部课程',
          cancel: '取消'
        }).then(ans=>{
          if (ans === true){
            setCourse(curCid);
            go(false, false, m);
          } else if (ans === 'alt'){
            go(false, false, m);
          }
        });
        return;
      }
    }
    const scope = courseSel
      ? ('仅处理《' + courseNameOf(courseSel) + '》。')
      : '将按全部课程依次处理（不计分课程自动跳过）。';
    const msg = scope + ((m === 'to_full')
      ? '按成绩差额自动发表，确认开始？'
      : '逐课自动发表并循环至完成或手动停止，确认开始？');
    askConfirm({title: courseSel ? '只刷这门课？' : '开始刷讨论？', desc: msg, ok:'开始'})
      .then(ok => { if (!ok) return; go(false, false, m); });
  };
  runBtn.onclick = ()=>go(false, false, 'once');
  dryBtn.onclick = ()=>go(true, false, 'once');
  /* 重答这题：跳过两小时查重，会真的再发一条，所以问一句 */
  forceBtn.onclick = ()=>{
    askConfirm({title:'强制重答？', desc:'这会跳过查重，同一话题再答一遍并可能重复发帖。确定？', ok:'重答', danger:true})
      .then(ok => { if (!ok) return; go(false, true, 'once'); });
  };
  stopBtn.onclick = async ()=>{
    stopBtn.disabled = true;
    setStat('停止中…', 'warn');
    try{
      const r = await fetchT('/discuss/stop', null, 6000).then(x=>x.json());
      setStat(r.msg || (r.ok ? '已请求停止' : '没在跑'), r.ok ? 'warn' : '');
    }catch(e){
      setStat(errText(e), 'err');
    }finally{
      stopBtn.disabled = false;
      tick();
    }
  };
  autoBtn.onclick = async ()=>{
    const v = !auto;
    setAuto(v);
    try{
      await fetchT('/discuss/config', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({auto_submit: v})
      }, 6000);
    }catch(e){ setStat(errText(e), 'err'); }
  };
  /* 第一次实测必用：把页面上找到的输入框/按钮原样打出来 */
  dumpBtn.onclick = async ()=>{
    dumpBtn.disabled = true;
    setStat('看结构…');
    try{
      const r = await fetchT('/discuss/dump', null, 20000).then(x=>x.json());
      if (!r.ok){ setStat(r.msg || '看不出来', 'err'); return; }
      const d = (r.data && r.data.dump) || {};
      preview.hidden = false;
      preview.textContent = JSON.stringify({
        url: d.url, 输入框: d.composer, 找到几个输入框: d.composerCount,
        候选: d.composers, 发表按钮: d.submit, 冷却: d.cooldown,
        话题标题: d.topic && d.topic.title, 话题字数: d.topic && d.topic.body.length
      }, null, 2);
      setStat(d.composer ? '找到输入框' : '没找到输入框', d.composer ? 'ok' : 'err');
    }catch(e){
      setStat(errText(e), 'err');
    }finally{
      dumpBtn.disabled = false;
    }
  };
  /* ---------- 定向精准讨论：列表 / 勾选 / 逐条状态 ---------- */
  const dtSetMsg = (text, cls)=>{
    if (!dtMsg) return;
    dtMsg.textContent = text || '';
    dtMsg.className = 'dt-msg' + (cls ? ' ' + cls : '');
  };
  const dtSyncBusy = ()=>{
    dtBusy = !!(dtLocalBusy || srvBusy || srvFetching);
    if (dtPull) dtPull.disabled = dtBusy;
    if (dtRun) dtRun.disabled = dtBusy || picked.size === 0;
    if (dtStop) dtStop.hidden = !srvBusy;
  };
  const dtSetBusy = (on)=>{
    dtLocalBusy = !!on;
    dtSyncBusy();
  };
  const dtSyncTargets = ()=>{
    const n = picked.size;
    if (dtCount) dtCount.textContent = '已选 ' + n + ' 条';
    if (dtRun) dtRun.textContent = '定向执行（已选 ' + n + ' 条）';
    dtSyncBusy();
  };
  const dtSaveHints = ()=>{
    if (!dtList) return;
    dtList.querySelectorAll('.dt-hint[data-href]').forEach((inp)=>{
      dtHints[inp.dataset.href] = inp.value || '';
    });
  };
  const dtBadgeFor = (x)=>{
    const h = x.href || '';
    const rec = ((targetedSnap && targetedSnap.results) || [])
      .find((r)=>r && r.href === h);
    if (rec){
      if (rec.status === 'running') return {t:'执行中', c:'ok'};
      /* 必须先判 filled 再判 status==='ok'：半自动填框返回 {status:'ok', stage:'filled'}，
         否则会被误显示成「已提交」 */
      if (rec.stage === 'filled') return {t:'已填框（未发表）', c:'warn'};
      if (rec.status === 'ok' || rec.stage === 'submitted') return {t:'已提交', c:'ok'};
      if (rec.status === 'skipped_dup') return {t:'已跳过：' + (rec.reason || '重复'), c:'warn'};
      if (rec.status === 'error' || rec.status === 'stopped' ||
          rec.status === 'stopped_spam') return {t:'失败：' + (rec.reason || ''), c:'err'};
    }
    return x.closed ? {t:'已关闭', c:''} : {t:'未执行', c:''};
  };
  const dtPatchBadges = ()=>{
    if (!dtList) return;
    const byHref = new Map(topicRows.map((x)=>[x.href || '', x]));
    dtList.querySelectorAll('.dt-row[data-href]').forEach((row)=>{
      const x = byHref.get(row.dataset.href || '');
      if (!x) return;
      const info = dtBadgeFor(x);
      const badge = row.querySelector('.dt-badge');
      if (badge){
        badge.textContent = info.t;
        badge.className = 'dt-badge' + (info.c ? ' ' + info.c : '');
        badge.title = info.t;
      }
    });
  };
  const dtRenderTopics = ()=>{
    if (!dtList) return;
    const keepTop = dtList.scrollTop;
    dtSaveHints();
    const kw = ((dtFilter && dtFilter.value) || '').trim().toLowerCase();
    const rows = topicRows.filter((x)=>!kw ||
      ((x.title || '').toLowerCase().indexOf(kw) >= 0) ||
      ((x.author || '').toLowerCase().indexOf(kw) >= 0));
    dtList.innerHTML = '';
    if (!rows.length){
      dtList.appendChild(el('div', 'dbox-hint',
        topicRows.length ? '无匹配话题'
        : '先在上方选一门课，再点「拉取话题」'));
      dtSyncTargets();
      return;
    }
    rows.forEach((x)=>{
      const h = x.href || '';
      const row = el('div', 'dt-row' + (x.closed ? ' closed' : '') +
                            (picked.has(h) ? ' on' : ''));
      row.dataset.href = h;
      const main = el('div', 'dt-main');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = picked.has(h);
      cb.disabled = !!x.closed;
      cb.onchange = ()=>{
        if (cb.checked) picked.add(h); else picked.delete(h);
        row.classList.toggle('on', cb.checked);
        let inp = row.querySelector('.dt-hint');
        if (cb.checked && !x.closed){
          if (!inp){
            inp = document.createElement('input');
            inp.className = 'dt-hint';
            inp.type = 'text';
            inp.dataset.href = h;
            inp.placeholder = '单条补充要求，留空则用全局要求';
            inp.value = dtHints[h] || '';
            row.appendChild(inp);
          }
        } else if (inp){
          dtHints[h] = inp.value || '';
          inp.remove();
        }
        dtSyncTargets();
      };
      const title = el('span', 'dt-title', x.title || '(无标题)');
      title.title = x.txt || '';
      const meta = el('span', 'dt-meta',
        ((x.author || '') + ' ' + (x.time || '')).trim().slice(0, 40));
      const badgeInfo = dtBadgeFor(x);
      const badge = el('span', 'dt-badge' + (badgeInfo.c ? ' ' + badgeInfo.c : ''),
                       badgeInfo.t);
      badge.title = badgeInfo.t;
      main.appendChild(cb); main.appendChild(title);
      main.appendChild(meta); main.appendChild(badge);
      row.appendChild(main);
      if (picked.has(h) && !x.closed){
        const inp = document.createElement('input');
        inp.className = 'dt-hint';
        inp.type = 'text';
        inp.dataset.href = h;
        inp.placeholder = '单条补充要求，留空则用全局要求';
        inp.value = dtHints[h] || '';
        row.appendChild(inp);
      }
      dtList.appendChild(row);
    });
    dtList.scrollTop = keepTop;
    dtSyncTargets();
  };
  const pullTopics = async ()=>{
    if (dtBusy) return;
    dtSetOpen(true);
    if (!cSel || !cSel.value){
      dtSetMsg('先在上面选一门课，再拉取话题', 'warn');
      return;
    }
    dtSetBusy(true);
    dtSetMsg('拉取话题中…', 'warn');
    try{
      const q = '/discuss/topics?course_id=' + encodeURIComponent(cSel.value) +
                '&board=' + encodeURIComponent((dtBoard && dtBoard.value) || 'com') +
                '&max_pages=15';
      const r = await fetchT(q, null, 45000).then((x)=>x.json());
      if (!r.ok){ dtSetMsg(r.msg || r.error || '拉取失败', 'err'); return; }
      topicRows = r.items || [];
      picked.clear(); dtHints = {}; targetedSnap = null; targetedSig = '';
      dtRenderTopics();
      dtSetMsg('拉到 ' + topicRows.length + ' 条话题', 'ok');
    }catch(e){
      dtSetMsg(errText(e), 'err');
    }finally{
      dtSetBusy(false);
    }
  };
  const runTargeted = async ()=>{
    if (dtBusy || !picked.size) return;
    dtSaveHints();
    const targets = topicRows.filter((x)=>picked.has(x.href) && !x.closed)
      .map((x)=>({href:x.href, hint:dtHints[x.href] || ''}));
    if (!targets.length){ dtSetMsg('没有可执行的勾选话题', 'warn'); return; }
    if (dtSubmit && dtSubmit.checked){
      const ok = await askConfirm({
        title: '确认直接发表？',
        desc: '已勾选「填完直接发表」，将对选中的 ' + targets.length + ' 条话题自动生成并直接提交发帖。确定开始？',
        ok: '开始发表'
      });
      if (!ok) return;
    }
    dtSetBusy(true);
    dtSetMsg('定向执行中…', 'warn');
    try{
      const r = await fetchT('/discuss/run', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({mode:'targeted',
          course_id: (cSel && cSel.value) || '',
          targets: targets,
          global_hint: (dtHint && dtHint.value) || '',
          submit: !!(dtSubmit && dtSubmit.checked),
          ignore_dup: !!(dtIgnore && dtIgnore.checked)})
      }, 8000).then((x)=>x.json());
      dtSetMsg(r.msg || (r.ok ? '已开始' : '没能开始'), r.ok ? 'warn' : 'err');
      if (r.ok){ dtLocalBusy = false; setRun(true); dtSyncBusy(); }
      else dtSetBusy(false);
    }catch(e){
      dtSetMsg(errText(e), 'err');
      dtSetBusy(false);
    }
  };
  const applyTargeted = (snap)=>{
    if (!snap) return;
    if (snap.course_id && String(snap.course_id) !== String(courseSel || '')) return;
    targetedSnap = snap;
    if (dtProgress && snap.total){
      dtProgress.textContent = '执行 ' + (snap.index || 0) + '/' + snap.total;
    }
    const sig = JSON.stringify(snap);
    if (sig !== targetedSig){
      targetedSig = sig;
      if (dtList && dtList.querySelector('.dt-row[data-href]')) dtPatchBadges();
      else dtRenderTopics();
    }
  };
  if (dtPull) dtPull.onclick = pullTopics;
  if (dtRun) dtRun.onclick = runTargeted;
  if (dtStop) dtStop.onclick = ()=>{ if (stopBtn && stopBtn.onclick) stopBtn.onclick(); };
  if (dtClear) dtClear.onclick = ()=>{
    picked.clear(); dtHints = {}; dtRenderTopics();
  };
  if (dtFilter) dtFilter.oninput = dtRenderTopics;
  dtRenderTopics();

  gBtn.onclick = ()=>loadGrades(0);
  rBtn.onclick = ()=>loadRuns(true);
  if (logBtn){
    logBtn.onclick = ()=> window.open('/discuss/log', '_blank');
  }

  /* 状态：服务端一轮几十秒到几十分钟，前端只轮询，不阻塞 */
  const tick = async ()=>{
    if (document.hidden) return;
    try{
      const s = await fetchT('/discuss/state', null, 4000).then(x=>x.json());
      if (!s || (s.ok === false && !s.phase)) return;
      lastState = s;
      if (s.conf){
        setAuto(s.conf.auto_submit);
        if (!confLoaded){
          confLoaded = true;
          if (ordSel && s.conf.cycle_order) ordSel.value = s.conf.cycle_order;
          if (dirSel && s.conf.cycle_direction) dirSel.value = s.conf.cycle_direction;
          syncStrategyLabel();
        }
      }
      if (s.progress && s.progress.total){
        lastProgress = s.progress;
        renderHead();
        renderCourses();
      }
      srvFetching = !!s.fetching;
      setRun(s.busy);
      /* 定向讨论：本地请求态与服务端锁取并集，避免 2 秒轮询抢解按钮；
         逐条结果由 /discuss/state 的 targeted 快照就地更新徽标。 */
      if (dtBox){
        dtSyncBusy();
        if (s.targeted) applyTargeted(s.targeted);
      }
      /* 把讨论的完整实时进度交给状态卡与置顶小窗（由 renderHero / pipTick 统一画） */
      const ph = s.phase || '', last = s.last || {};
      const needLogin = !!(s.needs_login || ph === 'login' || last.needs_login);
      const taskTotal = Number((s.task_total !== undefined && s.task_total !== null)
        ? s.task_total : (s.cycle_total || 0));
      const taskDone = Number((s.task_done !== undefined && s.task_done !== null)
        ? s.task_done : (s.cycle_done || 0));
      const taskPct = (s.task_pct !== undefined && s.task_pct !== null && Number(s.task_pct) >= 0)
        ? Number(s.task_pct)
        : (taskTotal > 0 ? Math.round(taskDone * 100 / taskTotal) : -1);
      const stepLabel = s.step_msg || PHASE[s.step || ph] || '';
      window.DISC_STATE = {
        busy: !!s.busy,
        phase: ph,
        stage: s.stage || '',
        msg: s.msg || '',
        needs_login: needLogin,
        course: s.task_course || '',
        item: s.task_item || '',
        step: stepLabel,
        done: taskDone,
        total: taskTotal,
        pct: taskPct,
        events: Array.isArray(s.events) ? s.events : []
      };
      /* 同步刷新左侧状态卡、小窗与日志页（如正在看日志页） */
      try{
        if (typeof V !== 'undefined' && V){
          if (typeof renderHero === 'function') renderHero(V);
          if (typeof pipTick === 'function') pipTick();
          if (typeof dTab !== 'undefined' && dTab === 'logs' && typeof renderDetail === 'function'){
            renderDetail();
          }
        }
      }catch(_){}

      /* 运行中自动刷新「最近发了什么」：进度变化立刻刷，或每 5 秒且当前页签可见时自动刷 */
      if (s.busy){
        const pTs = (s.progress && s.progress.ts) || '';
        const rKey = [taskDone, s.cycle_done || 0, s.history_count || 0, pTs, s.stage || ''].join('|');
        const pane = $id('discussPane');
        const paneVisible = pane && !pane.hidden;
        if (rKey !== lastRunsKey || (paneVisible && Date.now() - lastRunsAt >= 5000)){
          lastRunsKey = rKey;
          loadRuns();
        }
      } else if (prevSrv && !s.busy){
        lastRunsKey = '';
        loadRuns(true);      // 一轮跑完强制刷一次流水
        if (s.grades_age !== null && s.grades_age !== undefined && s.grades_age <= 1800){
          loadGrades(1800, true);  // 同步后端推进后的成绩缓存，避免切课后显示旧数字
        }
      }
      prevSrv = !!s.busy;
      if (hist){
        const n = Number(s.history_count || 0);
        hist.textContent = n ? ('已答 ' + n + ' 帖') : '';
      }
      /* 下一条发帖倒计时（2026-11-12）：后台在提交时排好 next_post_at，
         这里只按它倒计时 —— 展示和实际发帖共用一个时间戳。 */
      const nxEl = $id('dsNext');
      if (nxEl) nxEl.hidden = true;
      if (s.busy){
        /* 组合任务进度与当前微步骤，绝不让「问 DeepSeek」把课程和第几条盖掉 */
        const bits = [];
        if (taskTotal > 0) bits.push('进度 ' + taskDone + '/' + taskTotal);
        if (s.task_course) bits.push(s.task_course);
        if (s.task_item) bits.push(s.task_item);
        if (stepLabel) bits.push(stepLabel);
        const msg = bits.length ? bits.join(' · ') : ((s.msg && ph !== 'idle') ? s.msg : (PHASE[ph] || '发表中…'));
        setStat(msg, needLogin ? 'warn' : '');
        const nx = Number(s.next_post_at || 0), now = Date.now() / 1000;
        if (nxEl && nx > now){
          const d = new Date(nx * 1000);
          const clk = String(d.getHours()).padStart(2, '0') + ':'
            + String(d.getMinutes()).padStart(2, '0') + ':'
            + String(d.getSeconds()).padStart(2, '0');
          const r = Math.max(0, Math.round(nx - now));
          const mm = Math.floor(r / 60), ss = r % 60;
          nxEl.hidden = false;
          nxEl.textContent = '下一条约 ' + clk + ' 发 · 还有 '
            + (mm ? mm + ' 分 ' : '') + ss + ' 秒';
        }
      } else if (needLogin){
        setStat((last.msg || s.msg || '优课登录已失效，请在浏览器里重新登录后再继续'), 'warn');
      } else if (last.stopped){
        setStat(last.msg || '已停止', 'warn');
      } else if (last.ok){
        setStat(last.msg || '完成', last.submit_ok === false ? 'warn' : 'ok');
      } else if (last.msg){
        setStat(last.msg, 'err');
      } else if (ph === 'waiting'){
        setStat(s.msg || '已填好，等你点发表', 'warn');
      }
      /* 不显示 status 文件里残留的 error 文案：那是上一次运行留下的，
         重启看板后还挂着红字会让人以为刚出事了。真有失败，上面 last.msg 会写。 */
      if (last.answer || last.question){
        preview.hidden = false;
        preview.textContent = (last.question ? '【话题】\n' + last.question + '\n\n' : '') +
                              (last.answer ? '【回复】\n' + last.answer : '');
        /* 结果已经在上面的 preview 里露出来了。原来这里找一个页面上不存在的
           #dsMore 再 .open = true，恒为 null，是死代码（2026-11-13 清掉）。 */
      }
    }catch(e){ /* 看板没起来时静默，别在界面上刷红字 */ }
  };

  syncMode();
  setAuto(false);
  /* 恢复上次选的课（localStorage），没有就「全部课程」；课程表空时先留占位，
     等成绩读回来再换成真课名 */
  syncCourseUi();
  renderCourseSelect(mergedRows());
  renderHead();        // 首屏就把「还没读成绩」摆对，别先露一个「— 条待发」
  renderCourses();
  setInterval(tick, 2000);
  /* 切进「讨论」页签：刷流水 + 有缓存就直接摆出成绩（不偷偷读页面） */
  document.addEventListener('discuss:open', ()=>{ loadRuns(); pullCached(); });
  loadRuns();
  tick();
})();

