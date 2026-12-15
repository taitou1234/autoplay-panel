/* ---------- 成绩统计板块 ----------
   数据源：
   1) /grades/stats 读成绩快照（秒开） / /grades/refresh 点按钮才真读成绩页；
   2) 全局 COURSES 提供各门课的实时刷课完成度（任务点 / 节数 / 预计耗时）。
   规则：
   - 刷课进度 ≥ 90% 统一归结为「已完成 / 基本完成」，不再归进「刷课中」打扰；
   - 所有平台「无成绩且不计进度/未扫描」的课统一收进左栏最底下单一收纳区；
   - 点击左栏任意一门课，右栏立即联动展示「刷课完成度 + 考核项明细」。 */
const DEMO_STATS = {"ok":true,"generated_at":"2026-11-13 21:00:00","cached_at":"2026-11-13 20:42","source":"演示数据","platforms":[{"key":"uooc","name":"优课","has_source":true,"planned":false,"course_count":3,"item_count":11,"total_sum":228.5,"total_avg":76.17,"weighted_sum":228.5,"courses":[{"course_id":"826159103","course":"环境化学","platform":"uooc","platform_src":"tasks.json","total":95.5,"weighted_sum":95.5,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":50.0,"weight_raw":"50%","score":95.0,"score_raw":"95.00","done":20,"weighted":47.5,"weighted_calc":47.5},{"name":"作业","weight":20.0,"weight_raw":"20%","score":100.0,"score_raw":"100.00","done":10,"weighted":20.0,"weighted_calc":20.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":100.0,"score_raw":"100.00","done":10,"weighted":10.0,"weighted_calc":10.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":90.0,"score_raw":"90.00","done":6,"weighted":18.0,"weighted_calc":18.0}]},{"course_id":"1249260683","course":"Java 语言程序设计","platform":"uooc","platform_src":"tasks.json","total":57.0,"weighted_sum":57.0,"diff":0.0,"item_count":3,"items":[{"name":"视频","weight":60.0,"weight_raw":"60%","score":50.0,"score_raw":"50.00","done":12,"weighted":30.0,"weighted_calc":30.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":70.0,"score_raw":"70.00","done":4,"weighted":14.0,"weighted_calc":14.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":65.0,"score_raw":"65.00","done":3,"weighted":13.0,"weighted_calc":13.0}]},{"course_id":"1206288713","course":"马克思主义基本原理概论","platform":"uooc","platform_src":"按成绩页来源推断","total":76.0,"weighted_sum":76.0,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":50.0,"weight_raw":"50%","score":80.0,"score_raw":"80.00","done":16,"weighted":40.0,"weighted_calc":40.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":40.0,"score_raw":"40.00","done":2,"weighted":4.0,"weighted_calc":4.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":90.0,"score_raw":"90.00","done":9,"weighted":18.0,"weighted_calc":18.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":70.0,"score_raw":"70.00","done":5,"weighted":14.0,"weighted_calc":14.0}]}]},{"key":"chaoxing","name":"学习通","has_source":false,"planned":false,"course_count":2,"item_count":8,"total_sum":187.1,"total_avg":93.55,"weighted_sum":187.1,"courses":[{"course_id":"265454404","course":"计算机网络","platform":"chaoxing","platform_src":"tasks.json","total":89.0,"weighted_sum":89.0,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":40.0,"weight_raw":"40%","score":90.0,"score_raw":"90.00","done":18,"weighted":36.0,"weighted_calc":36.0},{"name":"作业","weight":20.0,"weight_raw":"20%","score":80.0,"score_raw":"80.00","done":8,"weighted":16.0,"weighted_calc":16.0},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":70.0,"score_raw":"70.00","done":7,"weighted":7.0,"weighted_calc":7.0},{"name":"测验","weight":30.0,"weight_raw":"30%","score":100.0,"score_raw":"100.00","done":5,"weighted":30.0,"weighted_calc":30.0}]},{"course_id":"265876361","course":"基础生物化学","platform":"chaoxing","platform_src":"tasks.json","total":98.1,"weighted_sum":98.1,"diff":0.0,"item_count":4,"items":[{"name":"视频","weight":40.0,"weight_raw":"40%","score":100.0,"score_raw":"100.00","done":20,"weighted":40.0,"weighted_calc":40.0},{"name":"作业","weight":30.0,"weight_raw":"30%","score":95.0,"score_raw":"95.00","done":12,"weighted":28.5,"weighted_calc":28.5},{"name":"讨论","weight":10.0,"weight_raw":"10%","score":100.0,"score_raw":"100.00","done":10,"weighted":10.0,"weighted_calc":10.0},{"name":"测验","weight":20.0,"weight_raw":"20%","score":98.0,"score_raw":"98.00","done":6,"weighted":19.6,"weighted_calc":19.6}]}]},{"key":"zhihuishu","name":"智慧树","has_source":false,"planned":true,"course_count":0,"item_count":0,"total_sum":0.0,"total_avg":0.0,"weighted_sum":0.0,"courses":[]},{"key":"yuketang","name":"雨课堂","has_source":false,"planned":true,"course_count":0,"item_count":0,"total_sum":0.0,"total_avg":0.0,"weighted_sum":0.0,"courses":[]}],"totals":{"course_count":5,"item_count":19,"total_sum":415.6,"total_avg":83.12,"weighted_sum":415.6},"audit":{"source_courses":5,"unique_courses":5,"dropped_courses":0,"source_items":19,"unique_items":19,"dropped_items":0,"coverage_ok":true,"dedup_key":"platform+course_id / platform+course_id+item.name","formula":"考核项取页面「加权得分」列；课程总分取页面「当前得分」（缺失时 Σ 加权）","check_formula":"score/100×weight 仅作校验，不参与合计","formula_diff_items":0,"total_diff_courses":[]},"empty":false,"hint":"","snapshot_at":"2026-11-13 21:00:00"};
(function(){
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const n2 = v => (Math.round((+v || 0) * 100) / 100).toFixed(2);
  /* 90% 及以上统一归结为已完成（剩余多半是非视频点/考试，无需再挂在刷课中） */
  const DONE_PCT = 90;
  const relDay = ts => {
    const t = Date.parse(String(ts || '').replace(/-/g, '/'));
    if (!t) return '';
    const d = Math.floor((Date.now() - t) / 86400000);
    return d <= 0 ? '今天' : (d === 1 ? '昨天' : d + ' 天前');
  };
  const shortName = n => (typeof shortCourseName === 'function')
    ? shortCourseName(n)
    : String(n || '课程').trim();
  const normName = n => shortName(n).replace(/[\s·\-_()（）【】[\]]+/g, '').toLowerCase();

  let STATS = null, SEL = '', FILTER = 'all', busy = false;
  let COLD_OPEN = false;   // 左栏最底部全局「其他课程」收纳开关

  /* 解析一门来自 COURSES 的刷课进度，≥90% 直接归结为 done */
  function brushInfo(x){
    if (!x) return null;
    const isRun = (typeof cur !== 'undefined' && typeof RUNNING_COURSE !== 'undefined')
      && (x.plat === cur && x.name === RUNNING_COURSE[cur]);
    const counted = x.ptCounted === true;
    const secPct = x.total ? Math.round((x.done || 0) / x.total * 100) : null;
    const showSec = !counted && x.ptCounted == null && secPct != null;
    const noCount = x.ptCounted === false;
    const hasPct = counted || showSec;
    const pct = counted
      ? Math.max(0, Math.min(100, x.ptPct || 0))
      : (showSec ? Math.max(0, Math.min(100, secPct)) : null);
    let status = 'unknown';
    if (hasPct){
      status = pct >= DONE_PCT ? 'done' : (isRun ? 'running' : 'brushing');
    } else if (noCount){
      status = 'nocount';
    }
    const meta = (typeof navMeta === 'function') ? navMeta(x) : { stats: [], failed: x.failed || 0, manual: x.manual || 0, absent: x.absent || 0, fresh: '' };
    return { raw: x, isRun, counted, showSec, noCount, hasPct, pct, status, meta };
  }

  function ownerWord(c, platKey, platName){
    if (!c) return platName;
    if (c.platform !== platKey) return '归属待确认';
    if (/推断|兜底|未知/.test(c.platform_src || '')) return '归属待确认';
    return platName;
  }

  /* 将「已抓成绩」与「刷课进度 COURSES」按平台合并成一份统一清单 */
  function buildMerged(){
    const order = ['uooc', 'chaoxing', 'yuketang', 'zhihuishu'];
    const pMap = {};
    const empties = [];

    ((STATS && STATS.platforms) || []).forEach(p => {
      pMap[p.key] = {
        key: p.key,
        name: p.name,
        planned: !!p.planned,
        color: (typeof PLATS !== 'undefined' && PLATS[p.key] && PLATS[p.key].color) || '#60a5fa',
        items: []
      };
    });
    const ensurePlat = key => {
      if (!pMap[key]){
        const P = (typeof PLATS !== 'undefined' && PLATS[key]) || { name: key, color: '#8b919c' };
        pMap[key] = { key, name: P.name, planned: false, color: P.color || '#8b919c', items: [] };
      }
      return pMap[key];
    };

    const byId = new Map();
    const byName = new Map();
    ((STATS && STATS.platforms) || []).forEach(p => {
      const grp = ensurePlat(p.key);
      (p.courses || []).forEach(c => {
        const key = p.key + ':' + String(c.course_id || c.course);
        const row = {
          key,
          plat: p.key,
          platName: grp.name,
          platColor: grp.color,
          courseId: String(c.course_id || ''),
          name: c.course || '课程',
          grade: c,
          brush: null
        };
        grp.items.push(row);
        if (row.courseId) byId.set(p.key + ':' + row.courseId, row);
        const nk = p.key + ':' + normName(row.name);
        if (nk && !byName.has(nk)) byName.set(nk, row);
      });
    });

    const list = (typeof COURSES !== 'undefined' && Array.isArray(COURSES)) ? COURSES : [];
    list.forEach(x => {
      const pk = x.plat || 'chaoxing';
      const bi = brushInfo(x);
      let hit = null;
      if (x.id != null && x.id !== '') hit = byId.get(pk + ':' + String(x.id));
      if (!hit && x.name) hit = byName.get(pk + ':' + normName(x.name));
      if (hit){
        hit.brush = bi;
        if (x.name && x.name.length > hit.name.length) hit.name = x.name;
      } else {
        const grp = ensurePlat(pk);
        const cid = String(x.id || x.name || '');
        const key = pk + ':b:' + cid;
        const row = {
          key,
          plat: pk,
          platName: grp.name,
          platColor: grp.color,
          courseId: String(x.id || ''),
          name: x.name || '课程',
          grade: null,
          brush: bi
        };
        grp.items.push(row);
        if (row.courseId) byId.set(pk + ':' + row.courseId, row);
      }
    });

    /* 组内排序：正在刷(<90%) → 有成绩且未满 → 有成绩(含已归结) → 刷课中(<90%) → 已刷完(≥90%) → 其余 */
    const rankOf = r => {
      if (r.brush && r.brush.status === 'running') return 0;
      if (r.grade && r.brush && r.brush.status === 'brushing') return 1;
      if (r.grade) return 2;
      if (r.brush && r.brush.status === 'brushing') return 3;
      if (r.brush && r.brush.status === 'done') return 4;
      if (r.brush && r.brush.status === 'nocount') return 5;
      return 6;
    };

    const groups = [];
    const seen = new Set();
    order.concat(Object.keys(pMap)).forEach(k => {
      if (seen.has(k) || !pMap[k]) return;
      seen.add(k);
      const g = pMap[k];
      if (!g.items.length){
        empties.push(g.name + (g.planned ? ' 未接入' : ' 暂无数据'));
        return;
      }
      g.items.sort((a, b) => {
        const ra = rankOf(a), rb = rankOf(b);
        if (ra !== rb) return ra - rb;
        if (a.grade && b.grade && b.grade.total !== a.grade.total) return (b.grade.total || 0) - (a.grade.total || 0);
        if (a.brush && b.brush && a.brush.hasPct && b.brush.hasPct && a.brush.pct !== b.brush.pct) return a.brush.pct - b.brush.pct;
        return a.name.localeCompare(b.name, 'zh');
      });
      groups.push(g);
    });
    return { groups, empties };
  }

  function matchFilter(r){
    if (FILTER === 'graded') return !!r.grade;
    if (FILTER === 'brushing') return !!(r.brush && (r.brush.status === 'running' || r.brush.status === 'brushing'));
    return true;
  }

  /* 既无成绩、又不计进度/未扫描的课，统一汇总到整个列表最底下 */
  function isColdRow(r){
    return !r.grade && (!r.brush || r.brush.status === 'nocount' || r.brush.status === 'unknown');
  }

  function cardHtml(r){
    const b = r.brush, g = r.grade;
    const isSel = SEL === r.key;
    const barPct = (b && b.hasPct) ? b.pct : (g ? Math.max(0, Math.min(100, +g.total || 0)) : 0);
    const showBar = (b && b.hasPct) || !!g;
    const barDone = !!(b && b.status === 'done');

    /* 右上角胶囊：有成绩亮分数；无成绩按归结状态显示 */
    let badge = '';
    if (g){
      badge = '<span class="v">' + n2(g.total) + '</span>';
    } else if (b && b.status === 'done'){
      badge = '<span class="v done">' + (b.pct >= 100 ? '已刷完' : '基本完成') + '</span>';
    } else if (b && b.hasPct){
      badge = '<span class="v prog">' + b.pct + '%</span>';
    } else {
      badge = '<span class="v empty">暂无成绩</span>';
    }

    const bits = [];
    if (b){
      if (b.status === 'running') bits.push('<span class="gc-run">刷课中 ' + b.pct + '%</span>');
      else if (b.status === 'done') bits.push(b.pct >= 100 ? '已刷完' : ('已完成 ' + b.pct + '%'));
      else if (b.hasPct) bits.push('刷课 ' + b.pct + '%');
      else if (b.status === 'nocount') bits.push('不计进度');
      else bits.push('未扫描进度');
    }
    if (g){
      bits.push((g.item_count || 0) + ' 项考核');
      if (ownerWord(g, r.plat, r.platName) === '归属待确认') bits.push('归属待确认');
    } else if (b && b.hasPct){
      bits.push('未抓成绩');
    }
    if (b && b.meta && b.meta.failed) bits.push('<span class="gc-err">' + b.meta.failed + ' 失败</span>');
    if (b && b.meta && b.meta.manual) bits.push('<span class="gc-warn">' + b.meta.manual + ' 需人工</span>');
    /* 雨课堂考勤缺勤是已发生的学业异常，卡片上要直接看见（2026-12-12 用户需求） */
    const absIt = g && Array.isArray(g.items) ? g.items.find(it => it && +it.absent > 0) : null;
    if (absIt) bits.push('<span class="gc-err">缺勤 ' + (+absIt.absent) + ' 次</span>');
    else if (b && b.meta && +b.meta.absent > 0) bits.push('<span class="gc-err">缺勤 ' + (+b.meta.absent) + ' 次</span>');

    return '<div class="gc' + (isSel ? ' on' : '') + '" data-k="' + esc(r.key) + '"'
      + ' title="' + esc(r.name) + '">'
      + '<div class="gc-l1"><b>' + esc(shortName(r.name)) + '</b>' + badge + '</div>'
      + (showBar ? '<div class="dpBar' + (barDone ? ' done' : '') + '"><i style="width:' + barPct + '%"></i></div>' : '')
      + '<div class="gc-l2">' + bits.join(' · ') + '</div>'
      + '</div>';
  }

  /* 底部全局收纳区专用紧凑单行卡：清爽不占地方，点击一样在右侧看详情 */
  function coldRowHtml(r){
    const isSel = SEL === r.key;
    const tag = (r.brush && r.brush.status === 'nocount') ? '不计进度' : '未扫描';
    return '<div class="gc-mini' + (isSel ? ' on' : '') + '" data-k="' + esc(r.key) + '"'
      + ' title="' + esc(r.platName + ' · ' + r.name) + '">'
      + '<i class="gdot" style="background:' + esc(r.platColor) + '"></i>'
      + '<span class="gm-n">' + esc(shortName(r.name)) + '</span>'
      + '<span class="gm-t">' + tag + '</span>'
      + '</div>';
  }

  function renderDetail(cur){
    const dbox = $('#gDetailBox');
    const meta = $('#gDetailMeta');
    const audit = $('#gAudit');
    if (!cur){
      meta.textContent = '';
      dbox.innerHTML = '<div class="dbox-hint">选择左侧课程查看刷课完成度与考核项明细</div>';
      audit.innerHTML = '';
      return;
    }
    const g = cur.grade, b = cur.brush;
    meta.textContent = g
      ? ((g.item_count || 0) + ' 项考核 · 总分 ' + n2(g.total))
      : (b && b.status === 'done' ? '已基本完成 · 暂无成绩'
        : (b && b.hasPct ? ('刷课 ' + b.pct + '% · 暂无成绩') : '暂无成绩'));

    let h = '';
    /* 1) 顶部课程头卡 */
    const teacher = b && b.raw && b.raw.teacher && b.raw.teacher !== '—' ? b.raw.teacher : '';
    h += '<div class="gd-hero">'
       + '<div class="gd-title">'
       + '<div class="gd-name" title="' + esc(cur.name) + '">' + esc(cur.name) + '</div>'
       + '<div class="gd-sub">'
       + '<span class="gd-pill"><i class="gdot" style="background:' + esc(cur.platColor) + '"></i>' + esc(cur.platName) + '</span>'
       + (teacher ? '<span>' + esc(teacher) + '</span>' : '')
       + (b && b.status === 'running' ? '<span class="gc-run">正在刷课</span>' : '')
       + '</div></div>'
       + (g
         ? '<div class="gd-score"><span>当前总分</span><b>' + n2(g.total) + '</b></div>'
         : '<div class="gd-score empty"><span>当前总分</span><b>—</b></div>')
       + '</div>';

    /* 2) 刷课完成度卡 */
    h += '<div class="gd-prog">';
    if (b){
      const titleTxt = b.status === 'done'
        ? (b.pct >= 100 ? '刷课已全部完成' : '刷课已基本完成（≥90% 已归结）')
        : b.hasPct ? '刷课完成度'
        : b.status === 'nocount' ? '不计刷课进度'
        : '尚未扫描刷课进度';
      h += '<div class="gd-prog-hd"><b>' + titleTxt + '</b>';
      if (b.hasPct){
        h += '<span class="gd-pct' + (b.status === 'done' ? ' done' : '') + '">' + b.pct + '%</span>';
      }
      h += '</div>';
      if (b.hasPct){
        h += '<div class="dpBar' + (b.status === 'done' ? ' done' : '') + '"><i style="width:' + b.pct + '%"></i></div>';
      }
      if (b.status === 'nocount'){
        h += '<div class="gd-prog-note">这门课没有任务点或不计学习进度，不会安排自动刷课。</div>';
      } else if (b.meta && b.meta.stats && b.meta.stats.length){
        h += '<div class="gd-stats">';
        b.meta.stats.forEach(st => {
          h += '<div class="gd-stat"><span>' + esc(st.k) + '</span><b>' + esc(st.v) + '</b></div>';
        });
        h += '</div>';
      }
      if (b.meta && (b.meta.failed || b.meta.manual || b.meta.absent)){
        const warns = [];
        if (b.meta.failed) warns.push('<span class="gc-err">失败 ' + b.meta.failed + ' 节</span>');
        if (b.meta.manual) warns.push('<span class="gc-warn">需人工 ' + b.meta.manual + ' 项</span>');
        if (b.meta.absent) warns.push('<span class="gc-err">缺勤 ' + b.meta.absent + ' 次</span>');
        h += '<div class="gd-warns">' + warns.join(' · ') + '</div>';
      }
    } else {
      h += '<div class="gd-prog-hd"><b>刷课完成度</b></div>'
         + '<div class="gd-prog-note">暂未在刷课列表中匹配到这门课的进度记录。</div>';
    }
    h += '</div>';

    /* 3) 下方考核项明细表 */
    h += '<div class="gd-sec-hd"><b>考核项明细</b>'
       + (g ? '<span>' + (g.item_count || 0) + ' 项</span>' : '')
       + '</div>';
    if (!g){
      h += '<div class="gd-empty">这门课还没有成绩快照 · 点右上角「刷新成绩」可重新读取成绩页</div>';
    } else {
      h += '<div class="gd-table">'
         + '<div class="gi hd"><span class="n">考核项</span><span class="num">权重</span>'
         + '<span class="num">累计分</span><span class="num">完成</span><span class="num">加权</span></div>';
      (g.items || []).forEach(i => {
        h += '<div class="gi"><span class="n">' + esc(i.name) + '</span>'
           + '<span class="num">' + n2(i.weight) + '%</span>'
           + '<span class="num">' + n2(i.score) + '</span>'
           + '<span class="num">' + (i.done || 0) + '</span>'
           + '<span class="num w">' + n2(i.weighted) + '</span></div>';
      });
      h += '<div class="gi tot"><span class="n">合计</span><span class="num">—</span>'
         + '<span class="num">—</span><span class="num">—</span>'
         + '<span class="num w">' + n2(g.weighted_sum) + '</span></div>'
         + '</div>';
    }
    dbox.innerHTML = h;

    /* 核对条：平时保持干净，只在数据异常或总分有差额时提醒 */
    const A = (STATS && STATS.audit) || {};
    const ok = A.coverage_ok !== false;
    const notes = [];
    if (!ok) notes.push('<span class="bad">部分统计汇总有偏差，请刷新成绩重试</span>');
    if (g && Math.abs(+g.diff || 0) > 0.05){
      notes.push('加权合计 ' + n2(g.weighted_sum) + ' 与页面总分 ' + n2(g.total)
        + ' 相差 ' + n2(g.diff) + ' 分（含其他计分项）');
    }
    audit.innerHTML = notes.join('<br>');
  }

  function render(st){
    if (st) STATS = st;
    if (!STATS && MODE !== 'live') STATS = DEMO_STATS;

    const M = buildMerged();
    const allRows = [];
    M.groups.forEach(g => g.items.forEach(r => allRows.push(r)));

    /* 顶部紧凑摘要条：有成绩 / 已刷完(含≥90%归结) / 刷课中 */
    const gradedCount = allRows.filter(r => !!r.grade).length;
    const countedRows = allRows.filter(r => r.brush && r.brush.hasPct);
    const doneCount = countedRows.filter(r => r.brush.status === 'done').length;
    const leftCount = countedRows.length - doneCount;
    const gCourses = $('#gCourses');
    if (gCourses) gCourses.textContent = gradedCount;
    const gDone = $('#gBrushDone'), gTot = $('#gBrushTotal');
    if (gDone){
      gDone.textContent = countedRows.length ? doneCount : '—';
      gDone.title = '进度 ≥ 90% 的课程均归结为已完成';
    }
    if (gTot) gTot.textContent = countedRows.length ? (' / ' + countedRows.length + ' 门') : '';
    const gLeftWrap = $('#gBrushLeftWrap');
    if (gLeftWrap){
      if (!countedRows.length){
        gLeftWrap.innerHTML = '刷课中 <b class="num" id="gBrushLeft">—</b> 门';
      } else if (leftCount === 0){
        gLeftWrap.innerHTML = '<b class="ok">全部达标</b>';
      } else {
        gLeftWrap.innerHTML = '刷课中 <b class="num info" id="gBrushLeft">' + leftCount + '</b> 门';
      }
    }

    const snap = (STATS && (STATS.snapshot_at || STATS.cached_at)) || '';
    const demo = (MODE !== 'live');
    const gm = $('#gMeta');
    if (gm){
      gm.textContent = demo ? '演示数据'
        : (!STATS || STATS.empty || !gradedCount
          ? '还没读过成绩'
          : ('成绩快照 ' + (snap.slice(5) || '—') + (relDay(snap) ? ' · ' + relDay(snap) : '')));
      gm.title = snap || '';
    }
    const gs = $('#gStat');
    if (gs){
      gs.className = 'dpStat' + (STATS && STATS.empty ? ' warn' : '');
      gs.textContent = (STATS && STATS.hint) || (demo ? '演示模式（未连接本地服务）' : '');
    }
    const bg = $('#bNGrades');
    const T = (STATS && STATS.totals) || {};
    if (bg){ bg.textContent = T.course_count || ''; bg.hidden = !T.course_count; }

    const filt = $('#gFilt');
    if (filt){
      filt.querySelectorAll('.gfilt-b').forEach(btn => {
        btn.classList.toggle('on', btn.dataset.f === FILTER);
      });
    }

    const visible = allRows.filter(matchFilter);
    if (!visible.some(r => r.key === SEL)){
      const firstMain = visible.find(r => !isColdRow(r));
      SEL = firstMain ? firstMain.key : (visible.length ? visible[0].key : '');
    }

    /* 渲染左栏：主课程按平台分组展示，所有无成绩且不计进度的课统一沉底收纳 */
    const box = $('#gCourseBox');
    const scanning = !!(typeof liveData !== 'undefined' && liveData.progress && liveData.progress.scanning);
    const allCold = [];
    let h = '';

    M.groups.forEach(g => {
      const rows = g.items.filter(matchFilter);
      if (!rows.length) return;
      const mainRows = rows.filter(r => !isColdRow(r));
      const coldRows = rows.filter(isColdRow);
      coldRows.forEach(r => allCold.push(r));
      if (!mainRows.length) return;

      const gradedInG = mainRows.filter(r => !!r.grade).length;
      h += '<div class="gplat"><i class="gdot" style="background:' + esc(g.color) + '"></i>'
         + '<b>' + esc(g.name) + '</b>'
         + '<span class="r">' + mainRows.length + ' 门' + (gradedInG ? ' · ' + gradedInG + ' 有成绩' : '') + '</span>';
      if (g.key === 'chaoxing' && typeof refreshCourseProgress === 'function'){
        const ico = (typeof svgOf === 'function') ? svgOf('refresh', 12) : '↻';
        h += '<button class="gref' + (scanning ? ' loading' : '') + '" type="button"'
           + ' title="' + (scanning ? '正在统计任务点进度…' : '重新统计学习通任务点进度') + '">'
           + ico + '</button>';
      }
      h += '</div>';
      mainRows.forEach(r => { h += cardHtml(r); });
    });

    /* 全局最底部的单一收纳区：汇总全部平台「无成绩且不计进度/未扫描」课程 */
    if (allCold.length){
      const hasMain = visible.some(r => !isColdRow(r));
      const open = !hasMain || COLD_OPEN || allCold.some(r => r.key === SEL);
      const chev = (typeof svgOf === 'function') ? svgOf('next', 12) : '›';
      h += '<div class="gfold-wrap">'
         + '<button class="gfold' + (open ? ' open' : '') + '" type="button" id="gColdToggle">'
         + '<span class="fchev">' + chev + '</span>'
         + '<span>其他课程（无成绩 · 不计进度）</span>'
         + '<span class="fnum">' + allCold.length + ' 门</span></button>';
      if (open){
        h += '<div class="gfold-body">';
        allCold.forEach(r => { h += coldRowHtml(r); });
        h += '</div>';
      }
      h += '</div>';
    }

    if (M.empties.length && FILTER === 'all'){
      h += '<div class="dbox-hint">其它平台：' + esc(M.empties.join('、')) + '</div>';
    }
    if (!visible.length){
      const emptyMsg = FILTER === 'graded' ? '当前还没有已抓成绩的课程，点右上角「刷新成绩」读取'
        : FILTER === 'brushing' ? '全部可刷课程已达 90% 以上或暂无刷课中课程'
        : ((STATS && STATS.hint) || '还没有课程或成绩数据');
      h = '<div class="dbox-hint">' + esc(emptyMsg) + '</div>';
    }

    const keepY = box.scrollTop;
    box.innerHTML = h;
    box.scrollTop = keepY;

    box.querySelectorAll('.gc, .gc-mini').forEach(el => {
      el.onclick = () => { SEL = el.dataset.k; render(); };
    });
    const coldBtn = box.querySelector('#gColdToggle');
    if (coldBtn){
      coldBtn.onclick = () => { COLD_OPEN = !COLD_OPEN; render(); };
    }
    const gref = box.querySelector('.gref');
    if (gref && typeof refreshCourseProgress === 'function'){
      gref.onclick = e => { e.stopPropagation(); refreshCourseProgress(); };
    }

    const curRow = visible.find(r => r.key === SEL) || null;
    renderDetail(curRow);
  }

  function staleTip(el){
    if (!el) return;
    el.className = 'dpStat err';
    el.textContent = '看板服务是旧版（没有成绩接口）· 重启刷课程序后再试';
  }
  function load(){
    if (MODE !== 'live'){ render(DEMO_STATS); return; }
    render();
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
      .catch(() => {
        const s = $('#gStat');
        if (s){ s.textContent = '成绩读取失败 · 面板可能没起来，稍后点「刷新成绩」重试'; s.className = 'dpStat err'; }
      });
  }
  function refresh(){
    if (busy) return;
    if (MODE !== 'live'){ render(DEMO_STATS); toast('演示版：真实版本会去成绩页重读一次'); return; }
    busy = true;
    const b = $('#btnGradeRefresh');
    b.disabled = true; b.textContent = '读取中…';
    $('#gStat').className = 'dpStat warn';
    $('#gStat').textContent = '正在逐课读成绩页（每门约 1~2 秒），别切走浏览器…';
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
  const filt = $('#gFilt');
  if (filt){
    filt.addEventListener('click', e => {
      const btn = e.target.closest('.gfilt-b');
      if (!btn || btn.dataset.f === FILTER) return;
      FILTER = btn.dataset.f;
      render();
    });
  }
  document.addEventListener('grades:open', () => load());
  document.addEventListener('courses:updated', () => {
    if (document.body.dataset.board === 'grades') render();
  });
})();
