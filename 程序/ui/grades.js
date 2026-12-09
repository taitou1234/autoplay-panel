/* ---------- 成绩统计板块 ----------
   数据源：/grades/stats 读快照（秒开） / /grades/refresh 点按钮才真读成绩页。
   离线双击时用同一套口径预先算好的演示数据，界面写明「演示数据」不混淆。
   演示数据由 grades_stat.build() 生成，口径与实盘完全一致。 */
const DEMO_STATS = {"ok":true,"generated_at":"2026-11-13 21:00:00","cached_at":"2026-11-13 20:42","source":"演示数据","platforms":[{"key":"uooc","name":"优课","has_source":true,"planned":false,"course_count":3,"item_count":11,"total_sum":228.5,"total_avg":76.17,"weighted_sum":228.5,"courses":[{"course_id":"826159103","course":"环境化学","platform":"uooc","platform_src":"tasks.json","total":95.5,"weighted_sum":95.5,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":50.0,"weight_raw":"50%","score":95.0,"score_raw":"95.00","done":20,"weighted":47.5,"weighted_calc":47.5},{"name":"作业","weight":20.0,"weight_raw":"20%","score":100.0,"score_raw":"100.00","done":10,"weighted":20.0,"weighted_calc":20.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":100.0,"score_raw":"100.00","done":10,"weighted":10.0,"weighted_calc":10.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":90.0,"score_raw":"90.00","done":6,"weighted":18.0,"weighted_calc":18.0}]},{"course_id":"1249260683","course":"Java 语言程序设计","platform":"uooc","platform_src":"tasks.json","total":57.0,"weighted_sum":57.0,"diff":0.0,"item_count":3,"items":[{"name":"视频","weight":60.0,"weight_raw":"60%","score":50.0,"score_raw":"50.00","done":12,"weighted":30.0,"weighted_calc":30.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":70.0,"score_raw":"70.00","done":4,"weighted":14.0,"weighted_calc":14.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":65.0,"score_raw":"65.00","done":3,"weighted":13.0,"weighted_calc":13.0}]},{"course_id":"1206288713","course":"马克思主义基本原理概论","platform":"uooc","platform_src":"按成绩页来源推断","total":76.0,"weighted_sum":76.0,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":50.0,"weight_raw":"50%","score":80.0,"score_raw":"80.00","done":16,"weighted":40.0,"weighted_calc":40.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":40.0,"score_raw":"40.00","done":2,"weighted":4.0,"weighted_calc":4.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":90.0,"score_raw":"90.00","done":9,"weighted":18.0,"weighted_calc":18.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":70.0,"score_raw":"70.00","done":5,"weighted":14.0,"weighted_calc":14.0}]}]},{"key":"chaoxing","name":"学习通","has_source":false,"planned":false,"course_count":2,"item_count":8,"total_sum":187.1,"total_avg":93.55,"weighted_sum":187.1,"courses":[{"course_id":"265454404","course":"计算机网络","platform":"chaoxing","platform_src":"tasks.json","total":89.0,"weighted_sum":89.0,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":40.0,"weight_raw":"40%","score":90.0,"score_raw":"90.00","done":18,"weighted":36.0,"weighted_calc":36.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":80.0,"score_raw":"80.00","done":8,"weighted":16.0,"weighted_calc":16.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":70.0,"score_raw":"70.00","done":7,"weighted":7.0,"weighted_calc":7.0},{"name":"测验","weight":30.0,"weight_raw":"30%","score":100.0,"score_raw":"100.00","done":5,"weighted":30.0,"weighted_calc":30.0}]},{"course_id":"265876361","course":"基础生物化学","platform":"chaoxing","platform_src":"tasks.json","total":98.1,"weighted_sum":98.1,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":40.0,"weight_raw":"40%","score":100.0,"score_raw":"100.00","done":20,"weighted":40.0,"weighted_calc":40.0},{"name":"作业","weight":30.0,"weight_raw":"30%","score":95.0,"score_raw":"95.00","done":12,"weighted":28.5,"weighted_calc":28.5},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":100.0,"score_raw":"100.00","done":10,"weighted":10.0,"weighted_calc":10.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":98.0,"score_raw":"98.00","done":6,"weighted":19.6,"weighted_calc":19.6}]}]},{"key":"zhihuishu","name":"智慧树","has_source":false,"planned":true,"course_count":0,"item_count":0,"total_sum":0.0,"total_avg":0.0,"weighted_sum":0.0,"courses":[]},{"key":"yuketang","name":"雨课堂","has_source":false,"planned":true,"course_count":0,"item_count":0,"total_sum":0.0,"total_avg":0.0,"weighted_sum":0.0,"courses":[]}],"totals":{"course_count":5,"item_count":19,"total_sum":415.6,"total_avg":83.12,"weighted_sum":415.6},"audit":{"source_courses":5,"unique_courses":5,"dropped_courses":0,"source_items":19,"unique_items":19,"dropped_items":0,"coverage_ok":true,"dedup_key":"platform+course_id / platform+course_id+item.name","formula":"考核项取页面「加权得分」列；课程总分取页面「当前得分」（缺失时 Σ 加权）","check_formula":"score/100×weight 仅作校验，不参与合计","formula_diff_items":0,"total_diff_courses":[]},"empty":false,"hint":"","snapshot_at":"2026-11-13 21:00:00"};
(function(){
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const n2 = v => (Math.round((+v || 0) * 100) / 100).toFixed(2);
  /* 快照时间只给「几天前」这种一眼能判断新旧的写法，精确时间挂在 title 上。
     原来直接把 11-14 14:37 当 26px 大数摆着，跟分数一个分量，还得自己减日期 */
  const relDay = ts => {
    const t = Date.parse(String(ts || '').replace(/-/g, '/'));
    if (!t) return '';
    const d = Math.floor((Date.now() - t) / 86400000);
    return d <= 0 ? '今天' : (d === 1 ? '昨天' : d + ' 天前');
  };
  let STATS = null, SEL = '', busy = false;

  function allCourses(){
    const out = [];
    (STATS && STATS.platforms || []).forEach(p => (p.courses || []).forEach(c => out.push(c)));
    return out;
  }
  /* 平台分组：只认真正有课的平台。后端固定铺 4 家（含 2 个「未接入」空壳），
     全列出来会让人以为平台算错了；空平台折成一行说明。
     选中键用「分组 key + 课程 id」而不是 c.platform，避免平台改判后点 A 课显示 B 课。 */
  function groupsOf(){
    const groups = [], empties = [];
    ((STATS && STATS.platforms) || []).forEach(p=>{
      const cs = (p.courses || []).slice();
      if (!cs.length){ empties.push(p.name + (p.planned ? ' 未接入' : ' 暂无成绩')); return; }
      groups.push({p:p, courses:cs});
    });
    return {groups:groups, empties:empties};
  }
  function flatOf(G){
    const out = [];
    G.groups.forEach(g=>g.courses.forEach(c=>out.push({c:c, p:g.p, k:g.p.key + ':' + c.course_id})));
    return out;
  }
  function ownerWord(c, p){
    if (c.platform !== p.key) return '归属待确认';
    if (/推断|兜底|未知/.test(c.platform_src || '')) return '归属待确认';
    return p.name;
  }
  function render(st){
    STATS = st || STATS;
    if (!STATS) return;
    const T = STATS.totals || {}, A = STATS.audit || {};
    /* 顶部只报课程数量。平均总分不再算：各课「当前得分」口径不同，平均只是把不同东西相加；
       及格线也不写死，谁想看得自己去中栏挨个看 */
    const list = [];
    (STATS.platforms || []).forEach(p => (p.courses || []).forEach(c =>
      list.push({ k: p.key + ':' + c.course_id, c: c })));
    $('#gCourses').textContent = list.length || 0;
    const snap = (STATS.snapshot_at || STATS.cached_at || '');
    const demo = (MODE !== 'live');
    const gm = $('#gMeta');
    gm.textContent = demo ? '演示数据'
      : (STATS.empty || !list.length
        ? '还没读过成绩'
        : ('快照 ' + (snap.slice(5) || '—') + (relDay(snap) ? ' · ' + relDay(snap) : '')));
    gm.title = snap || '';
    const gs = $('#gStat');
    gs.className = 'dpStat' + (STATS.empty ? ' warn' : '');
    /* 这里原来直接拼后端字段 STATS.source，界面上出现「grades.all_courses · 共 3 门课」——
       函数名是给日志看的，不是给人看的 */
    gs.textContent = STATS.hint || (demo
      ? '未连接面板 · 从面板地址打开可看真实成绩'
      : (list.length ? '分数取各课成绩页「当前得分」，逐门见中栏' : ''));
    const bg = $('#bNGrades');
    if (bg){ bg.textContent = T.course_count || ''; bg.hidden = !T.course_count; }
    const G = groupsOf(), flat = flatOf(G);
    $('#gPlatMeta').textContent = G.groups.length + ' 个平台有数据';
    /* 先确定默认选中课，再画左列，保证首次进入左右高亮一致 */
    if (!flat.some(x => x.k === SEL)) SEL = flat.length ? flat[0].k : '';

    /* 左列：只列有课的平台；没数据的折成一行小字，别混进分组冒充平台 */
    const box = $('#gCourseBox');
    let h = '';
    G.groups.forEach(g => {
      const p = g.p;
      h += '<div class="gplat"><b>' + esc(p.name) + '</b>'
         + '<span>' + g.courses.length + ' 门 · ' + (p.item_count || 0) + ' 项</span></div>';
      g.courses.forEach(c => {
        const k = p.key + ':' + c.course_id;
        const owner = ownerWord(c, p);
        h += '<div class="gc' + (SEL === k ? ' on' : '') + '" data-k="' + esc(k) + '"'
           + ' title="归属来源：' + esc(c.platform_src || '') + '">'
           + '<div class="gc-l1"><b>' + esc(c.course) + '</b>'
           + '<span class="v">' + n2(c.total) + '</span></div>'
           + '<div class="dpBar"><i style="width:' + Math.max(0, Math.min(100, +c.total || 0)) + '%"></i></div>'
           + '<div class="gc-l2">' + (c.item_count || 0) + ' 项 · Σ加权 ' + n2(c.weighted_sum)
           + ' · ' + esc(owner)
           + (owner === '归属待确认' ? '（' + esc(c.platform_src || '缺平台标签') + '）'
                                    : ' · 归属 ' + esc(c.platform_src || ''))
           + '</div></div>';
      });
    });
    if (G.empties.length)
      h += '<div class="dbox-hint">其它平台：' + esc(G.empties.join('、')) + '</div>';
    if (!flat.length) h = '<div class="dbox-hint">' + esc(STATS.hint || '还没有成绩数据') + '</div>';
    /* 重画前记住滚动位置：选课/点课程都会重画，位置一丢就得从头滚 */
    const keepY = box.scrollTop;
    box.innerHTML = h;
    box.scrollTop = keepY;
    box.querySelectorAll('.gc').forEach(el => { el.onclick = () => { SEL = el.dataset.k; render(); }; });

    /* 右列：选中课程的考核项明细（用分组 key 定位，不用课程自带的 platform） */
    const hit = flat.find(x => x.k === SEL);
    const cur = hit && hit.c;
    const dbox = $('#gDetailBox');
    $('#gDetailMeta').textContent = cur ? (cur.item_count + ' 项 · 总分 ' + n2(cur.total)) : '';
    if (!cur){
      dbox.innerHTML = '<div class="dbox-hint">点左边一门课，看它每一项的成绩。</div>';
    } else {
      let d = '<div class="gi hd"><span class="n">考核项</span><span class="num">权重</span>'
            + '<span class="num">累计分</span><span class="num">完成</span><span class="num">加权</span></div>';
      (cur.items || []).forEach(i => {
        d += '<div class="gi"><span class="n">' + esc(i.name) + '</span>'
           + '<span class="num">' + n2(i.weight) + '%</span>'
           + '<span class="num">' + n2(i.score) + '</span>'
           + '<span class="num">' + (i.done || 0) + '</span>'
           + '<span class="num w">' + n2(i.weighted) + '</span></div>';
      });
      d += '<div class="gi"><span class="n">合计</span><span class="num">—</span>'
         + '<span class="num">—</span><span class="num">—</span>'
         + '<span class="num w">' + n2(cur.weighted_sum) + '</span></div>';
      dbox.innerHTML = d;
    }

    /* 核对条：口径、去重、平台小计与合计、页面总分差额 */
    const ok = A.coverage_ok !== false;
    let au = '<b>口径</b> ' + esc(A.formula || '') + '。' + esc(A.check_formula || '') + '<br>';
    au += '<b>核对</b> 上游 ' + (A.source_courses || 0) + ' 行 → 去重后 '
        + (A.unique_courses || 0) + ' 门课（丢弃 ' + (A.dropped_courses || 0) + '）；考核项 '
        + (A.source_items || 0) + ' → ' + (A.unique_items || 0) + '（丢弃 '
        + (A.dropped_items || 0) + '）。去重键 ' + esc(A.dedup_key || '') + '。';
    au += ok ? ' <b>平台小计与全局合计一致 ✓</b>'
             : ' <span class="bad">平台小计与合计对不上，请检查</span>';
    if (cur && Math.abs(+cur.diff || 0) > 0.05)
      au += '<br>本课 Σ加权 ' + n2(cur.weighted_sum) + ' 与页面总分 ' + n2(cur.total)
          + ' 差 ' + n2(cur.diff) + ' 分（页面另有计分项）。';
    if (A.formula_diff_items)
      au += '<br>有 ' + A.formula_diff_items + ' 项页面加权与 score/100×weight 不同，统计以页面值为准。';
    $('#gAudit').innerHTML = au;
  }

  /* 404 不是"读取超时"，是看板服务进程还是旧版、压根没有 /grades/* 这两个路由。
     旧文案会让人反复点「刷新成绩」，白等 3 分钟还以为网断了。 */
  function staleTip(el){
    if (!el) return;
    el.className = 'dpStat err';
    el.textContent = '看板服务是旧版（没有成绩接口）· 重启刷课程序后再试';
  }
  function load(){
    if (MODE !== 'live'){ render(DEMO_STATS); return; }
    fetch('/grades/stats?t=' + Date.now(), {cache:'no-store'})
      .then(r => {
        if (r.status === 404){ staleTip($('#gStat')); return null; }
        return r.json();
      })
      .then(d => {
        if (d && d.ok) render(d);
        else if (d){
          const s = $('#gStat');
          if (s){ s.textContent = d.msg || '成绩读取失败，请点「刷新成绩」重试'; s.className = 'dpStat err'; }
        }
      })
      .catch(() => { const s=$('#gStat'); if (s){ s.textContent='成绩读取失败 · 面板可能没起来，稍后点「刷新成绩」重试'; s.className='dpStat err'; } });
  }
  function refresh(){
    if (busy) return;
    if (MODE !== 'live'){ render(DEMO_STATS); toast('演示版：真实版本会去成绩页重读一次'); return; }
    busy = true;
    const b = $('#btnGradeRefresh');
    b.disabled = true; b.textContent = '读取中…';
    $('#gStat').className = 'dpStat warn';
    $('#gStat').textContent = '正在逐课读成绩页，约 15 秒一门，别切走浏览器…';
    const ctl = new AbortController();
    const tm = setTimeout(() => ctl.abort(), 180000);
    fetch('/grades/refresh?t=' + Date.now(), {cache:'no-store', signal:ctl.signal})
      .then(r => {
        if (r.status === 404){ staleTip($('#gStat')); return null; }
        return r.json();
      })
      .then(d => {
        if (!d) return;
        if (d && d.ok){ render(d); toast('成绩已更新'); }
        else {
          $('#gStat').className = 'dpStat err';
          $('#gStat').textContent = '没读到成绩：' + (d && d.msg || '面板没响应');
        }
      })
      .catch(() => {
        $('#gStat').className = 'dpStat err';
        $('#gStat').textContent = '读取超时或面板没响应，稍后再试';
      })
      .finally(() => {
        clearTimeout(tm); busy = false;
        b.disabled = false; b.textContent = '刷新成绩';
      });
  }
  const rb = $('#btnGradeRefresh');
  if (rb) rb.onclick = refresh;
  document.addEventListener('grades:open', () => load());
})();

