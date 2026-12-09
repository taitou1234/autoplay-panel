/* ---------- 答题助手：抓题复制 / 粘答案填入 ---------- */
(function(){
  const grabBtn = $('#quizGrab'), grabTop = $('#quizGrabTop'), grabStat = $('#quizGrabStat'),
        preview = $('#quizPreview'), ansEl = $('#quizAnswers'),
        fillBtn = $('#quizFill'), fillStat = $('#quizFillStat'),
        pasteBtn = $('#quizPaste'), clearBtn = $('#quizClear'),
        manualBtn = $('#quizManual'), result = $('#quizResult'),
        copyBtn = $('#quizCopy'), copyTop = $('#quizCopyTop'), dsBtn = $('#quizDs'),
        ansMeta = $('#quizAnsMeta'), ansWrap = $('#quizAnsWrap'),
        ansFold = $('#quizAnsFold'), ansFoldText = $('#quizAnsFoldText'),
        ansEdit = $('#quizAnsEdit');
  if (!grabBtn) return;
  /* 这一套题共几题（抓题时拿到）。换下一套时跟着复位，答案对账才不会拿旧题数去比。 */
  let quizTotal = 0;
  /* 抓题时服务端返回的全文（带格式要求），「再复制」直接写回剪贴板。 */
  let lastText = '';
  // 题目页偶尔会卡住不回话，fetch 就一直挂着，界面停在「正在抓题…」像个死机。
  // 统一加超时：到点主动中断并给明确提示，用户知道该刷新题目页而不是干等。
  const fetchT = (url, opt, ms)=>{
    const ctl = new AbortController();
    const timer = setTimeout(()=>ctl.abort(), ms || 25000);
    return fetch(url, Object.assign({}, opt || {}, {signal: ctl.signal}))
      .finally(()=>clearTimeout(timer));
  };
  const errText = (e)=> (e && e.name === 'AbortError')
    ? '超时了：题目页没响应，刷新一下那个页面再点'
    : ('请求失败：' + (e && e.message || e));
  const setStat = (el, txt, cls)=>{
    el.textContent = txt; el.className = 'qstat' + (cls ? ' ' + cls : '');
  };
  /* 右侧工作区只显示一步：流程状态一变就自动跟过去；点左侧步骤可临时回看。
     题目全文和填入结果都在同一块内容区，不再各开一块卡。 */
  const paneBox = document.querySelector('#quizPane .qbox');
  const VIEW_META = {
    qs1:{k:'第 1 步 / 共 3 步', t:'抓题并复制',    f:'抓完题会自动进第 2 步'},
    qs2:{k:'第 2 步 / 共 3 步', t:'把答案贴回来',  f:'答案写「题号+答案」，一行一题；⌘/Ctrl+↵ 也能填入'},
    qs3:{k:'第 3 步 / 共 3 步', t:'自己检查后提交', f:'确认无误后，自己回题目页交卷'}
  };
  const renderQuizView = (id)=>{
    if (!paneBox) return;
    const m = VIEW_META[id] || VIEW_META.qs1;
    paneBox.dataset.view = id;
    const k = document.getElementById('qzKicker'),
          t = document.getElementById('qzTitle'),
          f = document.getElementById('qzFootHint');
    if (k) k.textContent = m.k;
    if (t) t.textContent = m.t;
    if (f) f.textContent = m.f;
  };
  const syncQuizView = ()=>{
    const st = ['qs1','qs2','qs3'].map(id=>{
      const e = document.getElementById(id);
      return {id, s: e ? e.dataset.state : 'idle'};
    });
    const act = st.filter(x=>x.s === 'active').pop();
    const done = st.filter(x=>x.s === 'done' || x.s === 'kept').pop();
    renderQuizView((act || done || st[0]).id);
  };
  const setStep = (id, state, title)=>{
    const e = document.getElementById(id);
    if (!e) return;
    e.dataset.state = state;
    if (title){
      const t = e.querySelector('.qs-t');
      if (t) t.textContent = title;
    }
    /* 左侧那句提示常驻，不再随步骤显隐（原来会一闪一闪地跳） */
    syncQuizView();
  };
  syncQuizView();   // 首屏就按当前状态定好右侧显示哪一步
  /* ---------- 答案对账 ----------
     和 quiz_core.js 的 parseAnswers 同一套规则：题号必须顺接上一条 +1，
     往回跳的编号是答案内部的分点（AI 写简答常这样），不算新题。
     以前这里只认「数字+分隔符」，把简答的分点也算成题号，界面对账显示
     「1-3 对得上」，实际第 1-3 题的答案已经被分点覆盖（2026-11-16 实测）。 */
  const parseAnswerText = (txt)=>{
    const map = {}, nums = new Set();
    let last = 0, cur = '';
    const append = (num, v)=>{
      if (!num || !v) return;
      map[num] = map[num] ? map[num] + ' ' + v : v;
      nums.add(Number(num));
    };
    String(txt || '').split(/\r?\n/).forEach(ln=>{
      ln = ln.trim();
      if (!ln) return;
      if (/^[·•*\-–—]/.test(ln)) return;               // 说明行里的示例答案
      if (/格式如|不要解释|请按题号|一行一题/.test(ln)) return;
      const re = /(^|[\s,，;；、|])(\d{1,3})\s*[.、．:：)）]\s*/g;
      const marks = [];
      let m;
      while ((m = re.exec(ln))) marks.push({num: m[2], start: m.index + m[1].length, body: re.lastIndex});
      if (!marks.length){                               // 不是题号行 → 上一题的续文
        if (cur) append(cur, ln);
        return;
      }
      if (marks[0].start > 0 && cur) append(cur, ln.slice(0, marks[0].start).trim());
      marks.forEach((mk, i)=>{
        const num = Number(mk.num);
        let seg = ln.slice(mk.body, i + 1 < marks.length ? marks[i + 1].start : ln.length).trim();
        seg = seg.replace(/^(答案|答|选)\s*[:：]\s*/, '').replace(/[。.]$/, '').trim();
        const isNum = last === 0 || num === last || num === last + 1 ||
                      (num > last && (!quizTotal || num <= quizTotal));
        if (!isNum){ if (cur) append(cur, num + '. ' + seg); return; }
        cur = String(num); last = num;
        if (seg) append(cur, seg);
      });
    });
    return { nums, map };
  };
  const answerNums = (txt)=> parseAnswerText(txt).nums;
  const shortNums = (arr)=>{
    const head = arr.slice(0, 6).join('、');
    return arr.length > 6 ? head + ' 等 ' + arr.length + ' 题' : head;
  };
  const updateAnsMeta = ()=>{
    if (!ansMeta) return;
    const txt = (ansEl.value || '').trim();
    ansMeta.className = 'qans-meta';
    if (!txt){ ansMeta.textContent = ''; return; }
    const nums = answerNums(txt);
    if (!nums.size){
      ansMeta.textContent = '没识别到题号，填入时会再自动认';
      ansMeta.classList.add('warn');
      return;
    }
    if (!quizTotal){
      ansMeta.textContent = nums.size + ' 条';
      return;
    }
    const missing = [];
    for (let i = 1; i <= quizTotal; i++) if (!nums.has(i)) missing.push(i);
    const extra = [...nums].filter(n => n > quizTotal || n < 1).sort((a,b)=>a-b);
    if (missing.length){
      ansMeta.textContent = nums.size + ' 条 · 缺 ' + shortNums(missing);
      ansMeta.classList.add('warn');
    }else if (extra.length){
      ansMeta.textContent = nums.size + ' 条 · 多出 ' + shortNums(extra);
      ansMeta.classList.add('err');
    }else{
      ansMeta.textContent = nums.size + ' 条 / ' + quizTotal + ' 题 · 对得上';
      ansMeta.classList.add('ok');
    }
  };
  const answerMap = (txt)=> parseAnswerText(txt).map;
  /* 填完把答案框收成一行；展开改时再放回来。 */
  const foldAnswer = (fold, filled, count)=>{
    if (!ansWrap || !ansFold) return;
    ansWrap.hidden = !!fold;
    ansFold.hidden = !fold;
    if (fold){
      const n = answerNums(ansEl.value).size;
      ansFoldText.textContent = '答案 ' + n + ' 条 · 已填 ' + (filled || 0) + ' / ' + (count || 0) + ' 题';
    }
  };
  /* 答案框跟着内容长高：18 题一行一条时不用在小框里滚来滚去（2026-10-29）。 */
  const autoGrow = ()=>{
    // 收起来的时候量不到高度：清掉内联高度，下次展开按内容/最小高度重新长。
    if (!ansEl || ansEl.offsetParent === null){ if (ansEl) ansEl.style.height = ''; return; }
    ansEl.style.height = 'auto';
    ansEl.style.height = Math.min(ansEl.scrollHeight + 2, 320) + 'px';
  };
  /* 只清「答案→结果」这一段，抓题状态条不动。 */
  const resetAnswerArea = ()=>{
    ansEl.value = '';
    result.innerHTML = '';
    result.hidden = true;
    fillStat.textContent = '';
    fillStat.className = 'qstat';
    foldAnswer(false);
    autoGrow();
    updateAnsMeta();
  };
  /* 整块复位：换到另一套题（从展开层点「打开」）时用，避免上一套的
     「已填 16/18」和逐题结果挂在新题上，让人以为已经填好了（2026-10-29）。 */
  const resetFlow = ()=>{
    quizTotal = 0;
    lastText = '';
    resetAnswerArea();
    preview.textContent = '';
    preview.hidden = true;
    setStep('qs1', 'active', '抓题并复制');
    setStep('qs2', 'idle', '把答案贴回来');
    setStep('qs3', 'idle');
    grabStat.textContent = '';
    grabStat.className = 'qstat';
  };
  window.quizResetFlow = resetFlow;
  const doGrab = async ()=>{
    grabBtn.disabled = true;
    if (grabTop) grabTop.disabled = true;
    setStat(grabStat, '正在抓题…');
    /* 让左侧状态卡和小窗也报「做题」：驱动这时没在刷课，
       不标的话卡片会一直写「等待中」，看不出人在答题（2026-11-14） */
    markTask('做题', '抓题中', '正在从题目页读题');
    preview.textContent = '';      // 先清空：否则内容没变时会以为抓的还是上一套
    preview.hidden = true;
    // 页面卡住时前端会安静等好几秒，看着像死机 —— 3 秒后给一句「还在抓」。
    const slow = setTimeout(()=>{
      if (grabBtn.disabled) setStat(grabStat, '还在抓…学习通/优课页面没响应的话最多等 25 秒');
    }, 3000);
    try{
      const r = await fetchT('/quiz/extract', null, 25000).then(x=>x.json());
      if (!r.ok){
        setStat(grabStat, r.msg || '没抓到题', 'err');
        return;
      }
      const tnames = {single:'单选', multi:'多选', judge:'判断', blank:'填空', essay:'简答'};
      const parts = Object.entries(r.types || {}).map(([k,v])=>(tnames[k]||k)+' '+v);
      const miss = r.font_miss || 0;
      const broken = !!r.font_broken;
      const d = new Date();
      const hhmm = [d.getHours(), d.getMinutes()].map(n=>('0'+n).slice(-2)).join(':');
      setStep('qs1', 'done', '已抓到 ' + r.count + ' 题 · ' + hhmm);
      setStep('qs2', 'active', '把答案贴回来');   // 标题要改回来，别留着上次的「已填 18/18」
      setStep('qs3', 'idle');      // 新一套题，第 3 步的提醒不该还亮着
      // 换下一套题：题数、全量题目文本、答案、逐题结果一起换，
      // 否则新题号会跟旧答案对上号（2026-10-28）。
      quizTotal = Number(r.count) || 0;
      lastText = r.text || r.body || '';
      const hadAns = (ansEl.value || '').trim().length > 0;
      resetAnswerArea();
      if (broken){
        setStat(grabStat, '字形表没加载，题目是乱码', 'err');
      }else{
        // ① 抓到的题不属于这一页（切节残留的旧 iframe）：题数看着合理，但根本不是
        //    用户眼前那套。必须最显眼，绝不能悄悄复制出去（2026-10-28 实测 18 题 vs 25 题）。
        // ② 和上次一字不差 = 很可能没换到新题。
        const wrong = !!r.mismatch;
        const dup = wrong
          ? '抓到的不是这一页的题（还挂在上一节）· 等两秒再点一次'
          : (r.stale ? '还是上次那套题（等了 3 秒没换过来）· 确认已切到新题再点一次'
            : (r.same_as_last ? '和上次抓的一字不差 · 如果是新一套，等两秒再点' : ''));
        setStat(grabStat,
          (dup || (parts.join(' · ') + (miss ? ' · 还有 ' + miss + ' 字没解' : '')
            + (r.clipped ? ' · 已复制' : ' · 复制失败，手动选下面文本')
            + (r.waited ? ' · 等页面切换后重抓' : '')
            + (r.dropped ? ' · 页面上还挂着旧题区，已忽略' : '')))
          + (hadAns ? ' · 旧答案已清空' : '')
          + (r.driver_paused ? ' · 已暂停刷课' : ''),
          wrong ? 'err' : ((r.clipped && !miss) ? (dup ? 'warn' : 'ok') : 'err'));
        grabStat.title = dup
          ? '和这一页该有的题对不上。学习通切章节后题目要过一两秒才换过来；'
            + '抓到的还是旧题就再点一次「抓题并复制」，别直接把答案交上去'
          : '';
      }
      // 预览只显示题目本身：显示带格式说明的全文时，用户看到一屏「请按题号逐条
      // 回答」会以为抓错了（2026-10-28 P0）。
      preview.textContent = r.body || r.text || '';
      preview.hidden = false;
      preview.scrollTop = 0;       // 显出来之后再归零（hidden 时设无效）
    }catch(e){
      setStat(grabStat, errText(e), 'err');
    }finally{
      clearTimeout(slow);
      clearTask();
      grabBtn.disabled = false;
      if (grabTop) grabTop.disabled = false;
    }
  };
  grabBtn.onclick = doGrab;
  // 折叠后主体按钮会消失，标题行这个「抓题」是常驻入口（同一段逻辑）
  if (grabTop) grabTop.onclick = doGrab;
  /* 手动粘题目：抓不到题时，用户自己选中复制题目，这里给剪贴板加上格式要求。
     两个入口（展开态的大按钮 + 折叠态标题行的小按钮）走同一段逻辑。 */
  const doManual = async (ev)=>{
    const btn = (ev && ev.currentTarget) || manualBtn;
    if (btn) btn.disabled = true;
    setStat(grabStat, '正在读剪贴板…');
    // 先清空预览：被拒（剪贴板里是答案）时不能还留着上一套的题目，看着像成功
    preview.textContent = '';
    preview.hidden = true;
    const slow = setTimeout(()=>{
      if (btn && btn.disabled) setStat(grabStat, '还在读…剪贴板内容太大时会慢一点');
    }, 3000);
    try{
      const r = await fetchT('/quiz/wrap', null, 25000).then(x=>x.json());
      if (!r.ok){ setStat(grabStat, r.msg || '没读到剪贴板', 'err'); return; }
      const body = r.body || r.text || '';
      preview.textContent = body;
      preview.hidden = false;
      preview.scrollTop = 0;
      const d = new Date();
      const hm = [d.getHours(), d.getMinutes()].map(n=>('0'+n).slice(-2)).join(':');
      setStep('qs1', 'done', '手动模式 · ' + hm);
      setStep('qs2', 'active', '把答案贴回来');   // 标题要改回来，别留着上次的「已填 18/18」
      setStep('qs3', 'idle');
      // 手动模式不知道这套题共几题：对账只报「多少条」，不报缺哪几题。
      quizTotal = 0;
      lastText = r.text || body;
      // 换下一套题时，上一套的答案与逐题结果一并清掉（否则会填串题）
      const hadAns = (ansEl.value || '').trim().length > 0;
      resetAnswerArea();
      // 剪贴板里可能不是题目（比如刚复制过 AI 的答案）：题号一个都没有就提醒
      const looksQuiz = /(^|\n)\s*\d{1,3}\s*[.、．]/.test(body);
      setStat(grabStat,
        (looksQuiz ? (r.msg || '已加上格式要求') : '已包好，但没看到题号 —— 确认剪贴板里是题目')
          + (r.clipped ? ' · 已复制' : '') + (hadAns ? ' · 旧答案已清空' : ''),
        looksQuiz && r.clipped ? 'ok' : 'err');
    }catch(e){
      setStat(grabStat, errText(e), 'err');
    }finally{
      clearTimeout(slow);
      if (btn) btn.disabled = false;
    }
  };
  [manualBtn, $('#quizManualTop')].forEach(b=>{ if (b) b.onclick = doManual; });
  /* 点左侧步骤：只切右侧视图，绝不动 data-state。
     旧写法在 idle 的第 2 步上调 setStep('qs2','active')，却没人把 qs1 从 active
     降下来，结果第 1、2 步同时蓝底蓝条 + 蓝圆点，切换时看着像重影/闪（2026-11-16 修）。
     手工粘答案的入口由右侧「手动粘题目」按钮承担，不靠改流程状态。 */
  ['qs1','qs2','qs3'].forEach(id=>{
    const el = document.getElementById(id);
    if (!el) return;
    el.onclick = ()=>renderQuizView(id);
  });
  /* 手动粘贴：把系统剪贴板里的内容直接灌进答案框（省得先点框再按 Cmd+V） */
  if (pasteBtn) pasteBtn.onclick = async ()=>{
    pasteBtn.disabled = true;
    try{
      const r = await fetchT('/clipboard', null, 8000).then(x=>x.json());
      if (!r.ok){ setStat(fillStat, r.msg || '读不到剪贴板', 'err'); return; }
      if (!r.text){ setStat(fillStat, '剪贴板是空的', 'err'); return; }
      ansEl.value = r.text;
      ansEl.focus();
      // 触发 input 事件以同步自动增高、字数统计，并在之前已填入时自动复位步骤状态
      ansEl.dispatchEvent(new Event('input', {bubbles:true}));
      // 剪贴板被两个功能共用（抓题写题目、复制答案写答案）。用户忘了复制答案时
      // 这里灌进来的就是题目本身，填下去会一脸懵 —— 认出来直接说。
      const looksLikeQuiz = /请按题号逐条回答|\[\s*(单选|多选|判断|填空|简答)\s*\]/.test(r.text);
      setStat(fillStat, looksLikeQuiz
        ? '剪贴板里是题目，不是答案 —— 先去 DeepSeek 复制它的回答'
        : '已粘入 ' + r.len + ' 字', looksLikeQuiz ? 'err' : '');
    }catch(e){
      setStat(fillStat, errText(e), 'err');
    }finally{
      pasteBtn.disabled = false;
    }
  };
  /* 一键清空答案框：顺手把上一次的逐题结果和「已填 N/M」状态也退回去 */
  if (clearBtn) clearBtn.onclick = ()=>{
    if (!ansEl.value){
      setStat(fillStat, '本来就是空的');
      ansEl.focus();
      return;
    }
    ansEl.value = '';
    ansEl.focus();
    result.hidden = true;
    result.innerHTML = '';
    foldAnswer(false);
    autoGrow();
    updateAnsMeta();
    const wrap = document.getElementById('qs2');
    if (wrap && wrap.dataset.state === 'kept') setStep('qs2', 'active', '把答案贴回来');
    setStep('qs3', 'idle');        // 第 3 步是「填完自己检查」，答案清了它就别再亮着
    setStat(fillStat, '已清空（页面上的选择没动）');
  };
  /* 填完之后又动了答案框：标题还挂着「已填 25/25」会让人以为已经填好了
     （2026-10-28 用户反馈：标题 25/25、框里只有 3 条，看着对不上）。 */
  ansEl.addEventListener('input', ()=>{
    autoGrow();
    updateAnsMeta();
    const w = document.getElementById('qs2');
    if (w && w.dataset.state === 'kept'){
      setStep('qs2', 'active', '答案改过了，再点一次填入');
      setStep('qs3', 'idle');
      setStat(fillStat, '');
    }
  });
  /* ⌘/Ctrl + Enter 直接填入：粘完答案手不用离开键盘（2026-10-29）。 */
  ansEl.addEventListener('keydown', (e)=>{
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)){
      e.preventDefault();
      if (!fillBtn.disabled) fillBtn.click();
    }
  });
  /* 题目已经复制过了，但用户中途复制了别的东西（很常见）：
     不用重新抓题，直接把上次的全文再写回剪贴板。 */
  const reCopy = async (btn)=>{
    if (!lastText){
      setStat(grabStat, '还没有题目，先点「抓题并复制」', 'warn');
      return;
    }
    if (btn) btn.disabled = true;
    try{
      await navigator.clipboard.writeText(lastText);
      setStat(grabStat, '题目又在剪贴板了' + (quizTotal ? ' · ' + quizTotal + ' 题' : '')
        + ' · 去 DeepSeek 粘贴', 'ok');
    }catch(e){
      // 浏览器不给写剪贴板时别装成功：让用户走「重新抓题」（服务端会写系统剪贴板）。
      setStat(grabStat, '浏览器不让写剪贴板，点「重新抓题」再来一次', 'err');
    }finally{
      if (btn) btn.disabled = false;
    }
  };
  [copyBtn, copyTop].forEach(b=>{ if (b) b.onclick = ()=>reCopy(b); });
  if (dsBtn) dsBtn.onclick = ()=>{
    window.open('https://chat.deepseek.com/', '_blank', 'noopener');
  };
  if (ansEdit) ansEdit.onclick = ()=>{
    foldAnswer(false);
    ansEl.focus();
    autoGrow();
    const n = ansEl.value.length;
    try{ ansEl.setSelectionRange(n, n); }catch(e){}
  };
  fillBtn.onclick = async ()=>{
    const answers = ansEl.value.trim();
    if (!answers){ setStat(fillStat, '先粘答案再点', 'err'); return; }
    fillBtn.disabled = true;
    setStat(fillStat, '正在填入…');
    markTask('做题', '填入中', '正在把答案填进题目页');
    result.hidden = true;
    try{
      const r = await fetchT('/quiz/fill', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({answers})}, 25000).then(x=>x.json());
      if (!r.ok){ setStat(fillStat, r.msg || '填入失败', 'err'); return; }
      result.innerHTML = '';
      const amap = answerMap(answers);
      // 答案跟这页题对不上时，最上面先摆一条红字：连续做题时最容易粘成上一套
      if (r.warn){
        const w = document.createElement('li');
        w.className = 'err';
        w.innerHTML = '<b>注意</b><span></span>';
        w.querySelector('span').textContent = r.warn;
        result.appendChild(w);
      }
      // 没填上的 + 填上了但会判错的（多选残留 / 填空缺空）排最前：
      // 用户要处理的就是这几条，别让它们埋在 16 条绿字后面。
      const rows = (r.results || []).slice();
      const bad = (x)=> !x.ok || x.need;
      const ordered = rows.filter(bad).concat(rows.filter(x=>!bad(x)));
      ordered.forEach(x=>{
        const li = document.createElement('li');
        li.className = bad(x) ? 'err' : 'ok';
        li.innerHTML = '<b></b><span></span>';
        li.querySelector('b').textContent = '第' + x.num + '题';
        let msg = x.msg || '';
        // 失败项把原本的答案带上：填完答案框会收起来，不然用户还得展开找答案。
        if (!x.ok && amap[x.num] && !/答案/.test(msg)) msg += '（答案：' + amap[x.num] + '）';
        li.querySelector('span').textContent = msg;
        result.appendChild(li);
      });
      result.hidden = false;
      preview.hidden = true;   // 答案已进来，题目原文先收起，把位置让给逐题结果
      const filled = r.filled || 0, count = r.count || 0, need = r.need || 0;
      // 填完保留逐题结果，所以用 kept（绿勾 + 不折叠），不用 done
      setStep('qs2', 'kept', '已填 ' + filled + ' / ' + count + ' 题' + (need ? ' · ' + need + ' 题要改' : ''));
      setStep('qs3', 'active');
      foldAnswer(true, filled, count);   // 答案框收成一行，把位置让给结果
      // 有 need 的题现在交上去会判错（多选残留、填空缺空），必须先说这一条，
      // 不能因为 filled==count 就报「全部点上」（2026-11-16）。
      setStat(fillStat, r.warn ? r.warn
        : (need ? '有 ' + need + ' 题要你手动改（多选残留 / 填空缺空），看下面的红条'
          : (filled >= count ? '全部点上，核对后自己提交'
            : '有 ' + (count - filled) + ' 题没填上，看下面'))
        + (r.driver_paused ? ' · 已暂停刷课' : ''),
        (r.warn || need || filled < count) ? 'err' : 'ok');
    }catch(e){
      setStat(fillStat, errText(e), 'err');
    }finally{
      clearTask();
      fillBtn.disabled = false;
    }
  };
})();
