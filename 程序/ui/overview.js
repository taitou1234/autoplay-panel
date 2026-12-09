/* ---------- 课程总览：多来源统一汇总（2026-11-15） ----------
   数据全走 /academic/*，口径由后端 academic.POLICY / mailparse.RULES 给，
   前端不自己造优先级。邮件正文一律 esc() 后插入 DOM —— 那是外部不可信内容。 */
(()=>{
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const AC = {sum:null, pol:null, mails:null, sel:''};
  const jget = async u => (await fetch(u + '?t=' + Date.now(), {cache:'no-store'})).json();
  const jpost = async (u, o) => (await fetch(u, {method:'POST',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(o)})).json();

  function noteHtml(n){
    return '<div class="ac-note ' + esc(n.level) + '"><i></i><div class="go"><b>'
      + esc(n.msg) + '</b>' + (n.action ? ' · ' + esc(n.action) : '') + '</div></div>';
  }
  function empty(txt){
    return '<div class="hw-empty"><b>' + esc(txt) + '</b></div>';
  }

  async function load(){
    try{
      const [s,p,m] = await Promise.all([
        jget('/academic/summary'), jget('/academic/policy'), jget('/academic/mail')]);
      AC.sum = s.ok ? s : null;
      AC.pol = p.ok ? p : null;
      AC.mails = m || {mails:[]};
      render();
    }catch(e){
      $('#acMeta').textContent = '读不到数据';
      $('#acNotes').innerHTML = noteHtml({level:'err',
        msg:'连不上刷课程序，读不到课程数据',
        action:'双击「一键刷课」把看板跑起来，再点这里刷新'});
    }
  }

  function render(){
    if (!AC.sum){ $('#acNotes').innerHTML = noteHtml({level:'err',
      msg:'汇总没读出来', action:'刷新一次；还不行就重启刷课程序'}); return; }
    const t = AC.sum.totals || {}, cs = AC.sum.courses || [];
    $('#acMeta').textContent = (AC.sum.generated_at || '') + ' · ' + cs.length + ' 门课';
    $('#acCourses').textContent = t.courses ?? '—';
    $('#acGrades').textContent = t.with_grade ?? '—';
    $('#acNoGrade').textContent = t.without_grade ?? '—';
    $('#acDue').textContent = t.with_deadline ?? '—';
    $('#acNoDue').textContent = t.without_deadline ?? '—';
    $('#acNotes').innerHTML = (AC.sum.notices || []).map(noteHtml).join('');
    const badge = $('#bNAcademic');
    if (badge){
      const n = (t.without_grade||0) + (t.without_deadline||0) + (t.pending_mail||0);
      badge.hidden = !n; badge.textContent = n;
    }
    renderSources(); renderList(cs); renderDetail(cs);
  }

  function renderSources(){
    const src = AC.sum.sources || [];
    $('#acSrcMeta').textContent = src.length + ' 个来源';
    let h = src.map(x => {
      const detail = (x.status === 'err' || x.status === 'empty' || x.status === 'off')
        ? x.msg + (x.action ? ' · ' + x.action : '')
        : x.msg + (x.at ? ' · ' + x.at : '');
      const tip = [x.name, x.msg, x.action, x.at,
                   x.verified ? '' : '未实测 / 未接入'].filter(Boolean).join(' · ');
      return '<div class="ac-src ' + esc(x.status) + '" title="' + esc(tip) + '">'
        + '<span class="s"></span><div class="b"><b>' + esc(x.name) + '</b>'
        + '<span>' + esc(x.verified ? '' : '未实测 · ') + esc(detail)
        + '</span></div></div>';
    }).join('');
    const p = AC.pol;
    if (p && p.policy){
      const pr = p.policy.priority || {};
      h += '<details style="margin-top:12px;font-size:12px;color:var(--fg3)">'
        + '<summary style="cursor:pointer;color:var(--fg2);padding:6px 0">抓取范围与优先级</summary>';
      Object.keys(pr).forEach(k=>{
        h += '<div style="margin:8px 0 2px;color:var(--fg2)">' + esc(k) + '</div>'
          + '<ol style="margin:0;padding-left:18px;line-height:var(--lh-2)">'
          + (pr[k]||[]).map(v=>'<li>'+esc(v)+'</li>').join('') + '</ol>';
      });
      h += '<div style="margin:8px 0 2px;color:var(--fg2)">缺失数据怎么处理</div>'
        + '<ul style="margin:0;padding-left:18px;line-height:var(--lh-2)">'
        + (p.policy.missing||[]).map(v=>'<li>'+esc(v)+'</li>').join('') + '</ul>';
      h += '<div style="margin:8px 0 2px;color:var(--fg2)">字段解析规则</div>'
        + (p.rules||[]).map(r=>'<div style="margin-bottom:6px"><b style="color:var(--fg2)">'
          + esc(r.id) + ' ' + esc(r.field) + '</b> · ' + esc(r.rule) + '</div>').join('');
      h += '<div style="margin:8px 0 2px;color:var(--fg2)">邮箱范围</div><div>'
        + esc((p.scope||{}).reason || '') + '</div></details>';
    }
    $('#acSrc').innerHTML = h || empty('还没有来源');
  }

  function renderList(cs){
    $('#acListMeta').textContent = cs.length + ' 门';
    if (!cs.length){ $('#acList').innerHTML = empty('还没扫到课程：先让刷课跑几分钟'); return; }
    const groups = {};
    cs.forEach(c => { const k = c.platform_name || '未知平台'; (groups[k] = groups[k] || []).push(c); });
    let h = '';
    Object.keys(groups).forEach(k=>{
      h += '<div class="ac-grp">' + esc(k) + '<span class="n">' + groups[k].length + ' 门</span></div>';
      groups[k].forEach(c=>{
        const g = c.grade || {}, d = c.deadline || {}, iss = c.issues || [];
        const gt = g.value != null ? (g.value + ' 分') : (g.state === 'unsupported' ? '平台没接成绩页' : '没成绩');
        const dt = d.value ? String(d.value).replace('T',' ') : '没截止时间';
        const cls = (g.value == null && !d.value) ? 'miss'
          : iss.some(i=>i.level==='err') ? 'bad' : (iss.length ? 'warn' : '');
        const tag = g.state === 'stale' ? '<i class="hw-tag warn">数据旧</i>'
          : g.src === 'mail' ? '<i class="hw-tag warn">邮件</i>'
          : d.src === 'mail' ? '<i class="hw-tag warn">邮件</i>'
          : c.weak_key ? '<i class="hw-tag warn">待指认</i>' : '';
        h += '<div class="hw-row ac-row ' + cls + (c.key === AC.sel ? ' sel' : '') + '"'
          + ' data-ac-key="' + esc(c.key) + '" role="button" tabindex="0">'
          + '<span class="ac-dot ' + esc(c.completeness) + '"></span>'
          + '<span class="hw-body"><span class="hw-n"><span class="nm">' + esc(c.name)
          + '</span>' + tag + '</span><span class="hw-meta">' + esc(c.platform_name)
          + ' · ' + esc(g.src_name || '无来源')
          + (c.info && c.info.task_count ? ' · ' + c.info.task_count + ' 个章节' : '')
          + '</span></span><span class="hw-right"><span class="hw-cd'
          + (g.value == null ? ' none' : '') + '">' + esc(gt) + '</span>'
          + '<span class="hw-due">' + esc(dt) + '</span></span></div>';
      });
    });
    $('#acList').innerHTML = h;
  }

  function renderDetail(cs){
    if (!AC.sel && cs.length) AC.sel = cs[0].key;
    const c = cs.find(x=>x.key === AC.sel) || cs[0];
    const box = $('#acDetail');
    if (!c){ box.innerHTML = empty('点左边一门课看明细'); $('#acDetailMeta').textContent = ''; return; }
    $('#acDetailMeta').textContent = c.course_id || '邮件里的课';
    const g = c.grade || {}, d = c.deadline || {}, info = c.info || {};
    const kv = (k, v, cls) => '<div class="ac-kv"><span class="k">' + esc(k)
      + '</span><span class="v ' + (cls||'') + '">' + v + '</span></div>';
    const gcls = g.value != null ? (g.state === 'stale' ? 'warn' : 'ok') : 'warn';
    const dcls = d.value ? (d.src === 'mail' ? 'warn' : 'ok') : 'warn';
    let h = '<div class="hw-dt-hd"><b>' + esc(c.name) + '</b><span>'
      + esc(c.platform_name) + ' · ' + esc(c.platform_src || '')
      + (c.course_id ? ' · 课程号 ' + esc(c.course_id) : ' · 只有邮件记录') + '</span></div>';
    h += kv('成绩', g.value != null ? esc(g.value) + ' 分 <span style="color:var(--fg3)">· '
      + esc(g.src_name) + (g.at ? ' · ' + esc(g.at) : '') + '</span>'
      : '<span style="color:var(--fg3)">' + esc(g.msg || '没成绩') + '</span>', gcls);
    if (g.conflict) h += kv('核对', '邮件里写的是 ' + esc(g.mail_value) + ' 分，已按平台值显示', 'warn');
    h += kv('截止时间', d.value ? esc(String(d.value).replace('T',' '))
      + (d.precision === 'day' ? ' <span style="color:var(--fg3)">· 只写了日期</span>' : '')
      + ' <span style="color:var(--fg3)">· ' + esc(d.src_name) + '</span>'
      : '<span style="color:var(--fg3)">' + esc(d.msg || '没截止时间') + '</span>', dcls);
    h += kv('课程信息', esc(info.task_count || 0) + ' 个章节 / 已完成 '
      + esc(info.done_count || 0) + (info.verified ? '' : ' · 未实测'), info.verified ? '' : 'warn');
    if (d.pending_tasks) h += kv('待办', esc(d.pending_tasks) + ' 个章节测验没写时间', 'warn');
    h += '<div class="ac-grp">要注意的 <span class="n">' + (c.issues||[]).length + ' 条</span></div>';
    h += (c.issues||[]).length
      ? c.issues.map(i => noteHtml({level:i.level, msg:i.msg, action:i.action})).join('')
      : noteHtml({level:'ok', msg:'这门课的数据齐了', action:''});
    /* 手填默认收起：不然右栏首屏会露出半个输入框，像被切掉一样 */
    h += '<details style="margin-top:10px">'
      + '<summary style="cursor:pointer;font-size:12px;color:var(--fg2);padding:7px 0">'
      + '自己填（会盖过平台和邮件，点开）</summary><div style="padding:4px 0 8px">'
      + '<div class="hw-kv"><span class="k">成绩</span><span class="v">'
      + '<input class="hw-in" id="acInGrade" type="text" inputmode="decimal" placeholder="例如 88.5"'
      + ' value="' + (g.src === 'override' ? esc(g.value) : '') + '"></span></div>'
      + '<div class="hw-kv" style="margin-top:6px"><span class="k">截止</span><span class="v">'
      + '<input class="hw-in" id="acInDue" type="text" placeholder="例如 2026-12-05T12:00"'
      + ' value="' + (d.src === 'override' ? esc(d.value) : '') + '"></span></div>'
      + '<div class="hw-acts" style="margin-top:8px">'
      + '<button class="btn-main cta" data-ac-act="save" type="button">保存</button>'
      + '<button class="hw-clear" data-ac-act="clear" type="button">清掉手填</button></div>'
      + '</div></details>';
    h += renderPending();
    box.innerHTML = h;
  }

  function renderPending(){
    let h = '<div class="ac-grp">邮件待确认 <span class="n">'
      + (AC.sum.totals.pending_mail || 0) + ' 条</span></div>';
    const mails = (AC.mails && AC.mails.mails) || [];
    let n = 0;
    mails.forEach(m=>{
      (m.fields||[]).forEach(f=>{
        if (f.state !== 'pending') return;
        n++;
        const label = {score:'成绩', due:'截止时间', course:'课程名', platform:'平台'}[f.kind] || f.kind;
        h += '<div class="ac-f"><div class="b"><b>' + esc(label) + ' · '
          + esc(f.value === '' ? '没解析出值' : f.value) + ' <span style="color:var(--fg3);font-weight:400">'
          + esc(f.confidence) + ' / ' + esc(f.rule) + '</span></b><span>'
          + esc(f.raw || f.mail_subject || '') + (f.note ? ' · ' + esc(f.note) : '')
          + ' · '           + esc(m.subject || '无主题') + '</span></div><div class="ops">'
          /* 课程名 / 平台候选只用来给成绩和截止时间认课程，采信它不会改变汇总，
             给个「采信」按钮等于让用户点一下没反应 */
          + (f.kind === 'score' || f.kind === 'due'
              ? '<button class="yes" data-ac-act="confirm" data-m="' + esc(m.id) + '" data-f="'
                + esc(f.id) + '" type="button">采信</button>'
              : '<span style="font-size:12px;color:var(--fg3);padding:0 4px">用来认课程</span>')
          + '<button class="no" data-ac-act="reject" data-m="' + esc(m.id) + '" data-f="'
          + esc(f.id) + '" type="button">忽略</button></div></div>';
      });
      if ((m.fields||[]).length) h += '<div style="text-align:right;margin:-2px 0 10px">'
        + '<button class="hw-clear" data-ac-act="drop" data-m="' + esc(m.id)
        + '" type="button">移除这封邮件</button></div>';
    });
    if (!n) h += '<div class="hw-tip">还没有待确认的邮件内容。点右上角「导入邮件」把通知贴进来。</div>';
    const un = AC.sum.unassigned || [];
    if (un.length) h += '<div class="ac-grp">没对上课程的 <span class="n">' + un.length + ' 条</span></div>'
      + un.map(u => '<div class="ac-f"><div class="b"><b>' + esc(String(u.value)) + '</b><span>'
        + esc(u.msg) + ' · ' + esc(u.action) + '</span></div></div>').join('');
    return h;
  }

  /* ---- 事件 ---- */
  document.addEventListener('academic:open', load);
  const list = $('#acList');
  list.addEventListener('click', e=>{
    const r = e.target.closest('[data-ac-key]'); if(!r) return;
    AC.sel = r.dataset.acKey; renderList(AC.sum.courses || []); renderDetail(AC.sum.courses || []);
  });
  list.addEventListener('keydown', e=>{
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const r = e.target.closest('[data-ac-key]'); if(!r) return;
    e.preventDefault(); r.click();
  });
  $('#acDetail').addEventListener('click', async e=>{
    const b = e.target.closest('[data-ac-act]'); if(!b || !AC.sum) return;
    const act = b.dataset.acAct, c = (AC.sum.courses||[]).find(x=>x.key===AC.sel);
    try{
      if (act === 'confirm' || act === 'reject'){
        await jpost('/academic/mail/state', {mail_id:b.dataset.m, field_id:b.dataset.f,
          state: act === 'confirm' ? 'confirmed' : 'rejected'});
      } else if (act === 'drop'){
        await jpost('/academic/mail/drop', {mail_id:b.dataset.m});
      } else if (act === 'save' && c){
        const g = ($('#acInGrade')||{}).value, d = ($('#acInDue')||{}).value;
        if (g) await jpost('/academic/override', {key:c.course_id + ':grade', value:g});
        if (d) await jpost('/academic/override', {key:c.course_id + ':due', value:d});
        b.textContent = g || d ? '已保存' : '没填东西';
        setTimeout(()=>{ b.textContent = '保存'; }, 1400);
      } else if (act === 'clear' && c){
        await jpost('/academic/override', {key:c.course_id + ':grade', value:''});
        await jpost('/academic/override', {key:c.course_id + ':due', value:''});
      }
      await load();
    }catch(err){ b.textContent = '没成功'; setTimeout(()=>{ b.textContent = '保存'; }, 1400); }
  });
  $('#btnAcRefresh').addEventListener('click', async e=>{
    const b = e.currentTarget, old = b.textContent;
    b.disabled = true; b.textContent = '读取中';
    try{
      const r = await jpost('/academic/refresh', {});
      $('#acMeta').textContent = r.ok
        ? ('读到 ' + (r.courses||[]).length + ' 门课的课程信息（未实测）')
        : ((r.errors && r.errors[0] && r.errors[0].msg) || '没读到');
      await load();
    }catch(err){ $('#acMeta').textContent = '刷新失败：' + err.message; }
    finally{ b.disabled = false; b.textContent = old; }
  });

  /* ---- 邮件导入弹层 ---- */
  const dlg = $('#acMailDlg');
  const openMail = ()=>{ dlg.hidden = false; $('#acMailRaw').focus(); };
  const closeMail = ()=>{ dlg.hidden = true; };
  $('#btnAcMail').addEventListener('click', openMail);
  $('#acMailX').addEventListener('click', closeMail);
  $('#acMailScrim').addEventListener('click', closeMail);
  $('#acMailCancel').addEventListener('click', closeMail);
  $('#acMailFile').addEventListener('change', e=>{
    const f = e.target.files && e.target.files[0]; if(!f) return;
    const rd = new FileReader();
    rd.onload = ()=>{ $('#acMailRaw').value = String(rd.result || ''); };
    rd.readAsText(f, 'utf-8');
    e.target.value = '';
  });
  function setParsed(txt){ $('#acMailParsed').innerHTML = '<div class="hw-tip">' + esc(txt) + '</div>'; }
  $('#acMailGo').addEventListener('click', async e=>{
    const raw = $('#acMailRaw').value;
    if (!raw.trim()){ setParsed('邮件内容是空的，先粘进来或选一个 .eml 文件'); return; }
    const b = e.currentTarget, old = b.textContent;
    b.disabled = true; b.textContent = '解析中';
    try{
      const r = await jpost('/academic/mail', {raw});
      const p = r.parsed || {};
      setParsed(r.ok
        ? (r.duplicate ? '这封邮件导入过，没重复加'
            : '认出 ' + (p.fields||[]).length + ' 条'
              + ((p.missing||[]).length ? '；' + p.missing.join('、') : '')
              + ' · 到右侧「邮件待确认」逐条采信')
        : (r.msg || '导入没成功'));
      if (r.ok && !r.duplicate) $('#acMailRaw').value = '';
      await load();
    }catch(err){ setParsed('导入失败：' + err.message); }
    finally{ b.disabled = false; b.textContent = old; }
  });
})();

/* 彻底退出：侧栏按钮 → 确认弹窗 → POST /app/quit */
(function(){
  const btn = document.getElementById('btnQuitApp');
  const dlg = document.getElementById('quitDlg');
  const scrim = document.getElementById('quitScrim');
  const cancel = document.getElementById('quitCancel');
  const ok = document.getElementById('quitOk');
  const desc = document.getElementById('quitDesc');
  const foot = document.getElementById('quitFoot');
  if (!btn || !dlg) return;
  let quitting = false;
  const origDesc = desc ? desc.textContent : '';
  const open = ()=>{
    if (quitting) return;
    if (desc && origDesc) desc.textContent = origDesc;
    dlg.hidden = false;
  };
  const close = ()=>{ if (!quitting) dlg.hidden = true; };
  btn.addEventListener('click', open);
  scrim && scrim.addEventListener('click', close);
  cancel && cancel.addEventListener('click', close);
  document.addEventListener('keydown', e=>{
    if (e.key === 'Escape' && !dlg.hidden && !quitting) close();
  });
  ok && ok.addEventListener('click', async ()=>{
    if (quitting) return;
    if (typeof MODE !== 'undefined' && MODE !== 'live'){
      dlg.hidden = true;
      if (typeof toast === 'function') toast('演示模式：真实版本会保存进度并安全退出后台服务');
      return;
    }
    quitting = true;
    ok.disabled = true;
    if (cancel) cancel.disabled = true;
    ok.textContent = '正在退出…';
    let quitOk = false;
    let errMsg = '';
    try{
      const r = await fetch('/app/quit', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      if (r.ok){
        const j = await r.json().catch(()=>({ok:true}));
        if (!j || j.ok !== false) quitOk = true;
        else errMsg = j.msg || '后台服务拒绝退出';
      } else {
        const j = await r.json().catch(()=>null);
        errMsg = (j && j.msg) || ('退出请求失败（HTTP ' + r.status + '）');
      }
    }catch(_e){
      // 后端如果在回包前就已经主动关服导致连接断开，通常表示已退出；但若仍报错则给退路
      quitOk = true;
    }
    if (!quitOk){
      quitting = false;
      ok.disabled = false;
      if (cancel) cancel.disabled = false;
      ok.textContent = '保存并退出';
      if (desc) desc.textContent = '退出未完成：' + (errMsg || '请重试或直接关闭后台窗口');
      if (typeof toast === 'function') toast(errMsg || '退出失败');
      return;
    }
    quitting = false;
    if (desc) desc.textContent = '已安全保存进度并停止后台服务，可以直接关闭本页面了。';
    if (foot){
      foot.innerHTML = '';
      const dismiss = document.createElement('button');
      dismiss.className = 'btn-ghost';
      dismiss.type = 'button';
      dismiss.textContent = '留在当前页';
      dismiss.onclick = ()=>{ dlg.hidden = true; };
      const closeBtn = document.createElement('button');
      closeBtn.className = 'btn-main';
      closeBtn.type = 'button';
      closeBtn.textContent = '关闭页面';
      closeBtn.onclick = ()=>{ window.close(); dlg.hidden = true; };
      foot.appendChild(dismiss);
      foot.appendChild(closeBtn);
    }
  });
})();
