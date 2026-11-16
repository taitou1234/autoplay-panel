// 答题助手核心库（学习通 测验/作业页 抓题 + 填答案）。
// 由 serve.py 通过 CDP Runtime.evaluate 整体注入执行，也在注入脚本环境里可用。
// 设计原则：
//   1) 多策略选择器 —— 学习通测验页 DOM 没实测前不押注单一结构，
//      命中哪套用哪套，同时返回 debug 信息方便核对。
//   2) 只认不猜 —— extract 返回的每道题带 type（单选/多选/判断/填空/简答/未知），
//      不确定的标 unknown，让调用方决定降级展示。
//   3) fill 只点选项/只写输入框，绝不碰提交按钮 —— 提交永远留给用户。
(function () {
  if (window.__CX_QUIZ) return;
  var L = function () {
    try { console.log.apply(console, ["[quiz]"].concat([].slice.call(arguments))); } catch (e) {}
  };

  function txt(el) {
    try { return (el && (el.innerText || el.textContent) || "").replace(/\s+/g, " ").trim(); } catch (e) { return ""; }
  }
  // 字体反爬（font-cxsecret）解出来的「码位 → 真字」表，由 Python 端解析字体后传进来。
  // 只在「读文字判断」的地方用（判断题的对/错、题干展示），找 DOM 元素仍用原文。
  var DEC = {};
  function dec(s) {
    if (!s || !DEC) return s || "";
    var out = "";
    for (var i = 0; i < s.length; i++) {
      var k = ("000" + s.charCodeAt(i).toString(16).toUpperCase()).slice(-4);
      out += DEC[k] || s.charAt(i);
    }
    return out;
  }
  function vis(el) {
    try { return !!(el && el.offsetParent !== null || el && el.getClientRects().length); } catch (e) { return true; }
  }

  // ---------- 题型识别 ----------
  var TYPE_WORDS = [
    ["single", /单选题|单项选择/],
    ["multi", /多选题|多项选择/],
    ["judge", /判断题/],
    ["blank", /填空题/],
    ["essay", /简答题|论述题|计算题/]
  ];
  function detectType(headerText, q) {
    for (var i = 0; i < TYPE_WORDS.length; i++) {
      if (TYPE_WORDS[i][1].test(headerText)) return TYPE_WORDS[i][0];
    }
    // 无文字线索时按结构猜：有 textarea/输入框 → 填空；选项里含 对/错 → 判断；否则看选项数
    if (q && q.querySelector("textarea, input.tkInput, ul.Zy_ulTk")) return "blank";
    var opts = q ? q.querySelectorAll("li") : [];
    if (opts.length === 2 && /^(对|正确|错|错误|√|×|T|F)$/i.test(txt(opts[0]).replace(/^[A-ZＡ-Ｚ]\s*[.、．]?\s*/, ""))) return "judge";
    return "single";
  }

  // 数一道填空题有几个空：只认真实能输入的地方。新版学习通每个空是一个
  // .blankItemDiv（里面可能是普通 input，也可能是 UEditor 富文本）。
  // 原来的选择器把 ul.Zy_ulTk 里存答案的 hidden input 也算成空，
  // 一道 1 空的题报「共 2 个空」→ AI 按 2 段回 → 填的时候对不上（2026-10-28）。
  function blankCountOf(q, strat) {
    var n = q.querySelectorAll(".blankItemDiv").length;
    if (n) return n;
    var sel = strat === "questionLi"
      ? "input[type=text], input.tkInput, textarea[id^='answerEditor'], [contenteditable=true]"
      : "ul.Zy_ulTk input[type=text], ul.Zy_ulTk input.tkInput, input.tkInput[type=text], " +
        "ul.Zy_ulTk textarea[id^='answerEditor'], ul.Zy_ulTk [contenteditable=true]";
    return q.querySelectorAll(sel).length;
  }

  // ---------- 结构策略 A：div.TiMu（mooc-ans 作业/测验页常见） ----------
  function stratTiMu(doc) {
    var out = [];
    var items = doc.querySelectorAll("div.TiMu");
    for (var i = 0; i < items.length; i++) {
      var q = items[i];
      if (!vis(q)) continue;
      var head = q.querySelector(".Cy_TItle, .Zy_TItle, .fontLabel");
      var headText = txt(head);
      // 题号：优先从头部文字里抓「1.」「第1题」「1、」
      var num = "";
      var m = headText.match(/(\d+)\s*[.、．)]/);
      if (m) num = m[1];
      var stem = "";
      var stemEl = q.querySelector(".Zy_TItle .clearfix, .Cy_TItle .clearfix, .searchDiv, .stems");
      if (stemEl) {
        var clone = stemEl.cloneNode(true);
        // 去掉题号/题型标签，只留题干
        var tags = clone.querySelectorAll(".Cy_TItle1, .fontLabel, b");
        for (var t = 0; t < tags.length; t++) tags[t].parentNode && tags[t].parentNode.removeChild(tags[t]);
        stem = txt(clone);
      }
      if (!stem) stem = headText.replace(/^\d+\s*[.、．)]?\s*/, "").replace(/(单选题|多选题|判断题|填空题|简答题|论述题|计算题|\(\s*\d+(\.\d+)?\s*分?\s*\)).*?$/, "").trim();
      var type = detectType(headText, q);
      var options = [];
      var lis = q.querySelectorAll("ul.Zy_ulTop li, ul.Zy_ulBottom li, .Zy_ulTk li");
      for (var j = 0; j < lis.length; j++) {
        var li = lis[j];
        if (!vis(li)) continue;
        var p = li.querySelector(".answer_p") || li;
        var otext = txt(p).replace(/^[A-ZＡ-Ｚa-z]\s*[.、．]?\s*/, "");
        // 选项字母
        var letter = "";
        var lm = txt(p).match(/^([A-ZＡ-Ｚa-z])\s*[.、．]?/);
        if (lm) letter = lm[1].toUpperCase();
        if (type === "judge") {
          if (/对|正确/.test(otext)) letter = "对";
          else if (/错|错误/.test(otext)) letter = "错";
        }
        if (otext) options.push({ letter: letter, text: otext, el: li });
      }
      // 填空：数「真正的空」（见 blankCountOf 的注释）
      var blanks = blankCountOf(q, "TiMu");
      out.push({
        num: num || String(i + 1),
        type: type,
        stem: stem || headText,
        options: options.map(function (o) { return { letter: o.letter, text: o.text }; }),
        blankCount: blanks,
        strategy: "TiMu"
      });
    }
    return out;
  }

  // ---------- 结构策略 B：.questionLi（考试/新版测验页） ----------
  function stratQuestionLi(doc) {
    var out = [];
    var items = doc.querySelectorAll(".questionLi");
    for (var i = 0; i < items.length; i++) {
      var q = items[i];
      if (!vis(q)) continue;
      var headText = txt(q.querySelector(".questionTitle, .mark_name, h3, .qTitle"));
      var m = headText.match(/(\d+)\s*[.、．)]/);
      var num = m ? m[1] : String(i + 1);
      var stemEl = q.querySelector(".questionContent, .qContent, .stem");
      var stem = stemEl ? txt(stemEl) : headText.replace(/^\d+\s*[.、．)]?\s*/, "");
      var type = detectType(headText, q);
      var options = [];
      var lis = q.querySelectorAll("li");
      for (var j = 0; j < lis.length; j++) {
        var otext = txt(lis[j]).replace(/^[A-ZＡ-Ｚa-z]\s*[.、．]?\s*/, "");
        if (!otext) continue;
        var letter = "";
        var lm = txt(lis[j]).match(/^([A-ZＡ-Ｚa-z])\s*[.、．]?/);
        if (lm) letter = lm[1].toUpperCase();
        if (type === "judge") {
          if (/对|正确/.test(otext)) letter = "对";
          else if (/错|错误/.test(otext)) letter = "错";
        }
        options.push({ letter: letter, text: otext, el: lis[j] });
      }
      out.push({ num: num, type: type, stem: stem, options: options.map(function (o) { return { letter: o.letter, text: o.text }; }), blankCount: blankCountOf(q, "questionLi"), strategy: "questionLi" });
    }
    return out;
  }

  // ---------- 结构策略 C：优课（uooc）考试/作业页 ----------
  // 优课是 Angular 单页，题目数据在考试页的 scope.vm.questions 里（按题型分组，
  // 顺序就是试卷顺序）。直接读这份数据比抠 DOM 稳：题干带 HTML、选项 key、
  // 填空几个空、问答题 id 都在里面。DOM 只用于填答案时点选项/找编辑器。
  function uoocType(t) {
    t = String(t);
    if (t === "11") return "multi";
    if (t === "20") return "judge";
    if (t === "30") return "blank";
    if (t === "31" || t === "40" || t === "60") return "essay";
    if (t === "50") return "essay";       // 材料题/综合题，按大题展示
    return "single";
  }
  function htmlText(html, doc) {
    var s = String(html || "");
    try {
      var d = (doc || document).createElement("div");
      d.innerHTML = s;
      return txt(d);
    } catch (e) {
      return s.replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").replace(/\s+/g, " ").trim();
    }
  }
  function uoocScope(win) {
    try {
      if (!win.angular) return null;
      var d = win.document;
      var sels = [".testPaper", ".uwidth", "[ng-controller]"];
      for (var s = 0; s < sels.length; s++) {
        var els = d.querySelectorAll(sels[s]);
        for (var i = 0; i < els.length; i++) {
          try {
            var sc = win.angular.element(els[i]).scope();
            if (sc && sc.vm && sc.vm.questions) return sc;
          } catch (e) {}
        }
      }
    } catch (e) {}
    return null;
  }
  function stratUooc(doc) {
    var win = (doc && (doc.defaultView || doc.parentWindow)) || window;
    var sc = uoocScope(win);
    if (!sc) return [];
    var out = [], n = 0;
    var groups = sc.vm.questions || {};
    for (var gk in groups) {
      if (!Object.prototype.hasOwnProperty.call(groups, gk)) continue;
      var g = groups[gk] || {}, items = g.items || [];
      for (var i = 0; i < items.length; i++) {
        var q = items[i];
        n++;
        var type = uoocType(q.type);
        var stem = htmlText(q.question, doc);
        var options = [];
        var raws = q.options || [];
        if (type === "blank") {
          // 优课填空题：options 不是选项，是几个空
        } else {
          for (var j = 0; j < raws.length; j++) {
            var o = raws[j] || {};
            var letter = String(o.keyText || o.key || "").toUpperCase();
            options.push({ letter: letter, text: htmlText(o.text, doc), key: o.key });
          }
        }
        out.push({
          num: String(n),
          type: type,
          stem: stem || ("（第 " + n + " 题题干没读出来）"),
          options: options,
          blankCount: type === "blank" ? raws.length : 0,
          strategy: "uooc",
          serverId: q.id,
          section: g.name || "",
          hasImage: /<img\b/i.test(String(q.question || "")),
          // 判断/选择的卷面编号是每个大题从 1 重排的；统一用全局序号给 AI，
          // 否则「判断题第 1 题」和「单选题第 1 题」会串成同一题。
          pageNum: i + 1
        });
      }
    }
    return out;
  }

  // ---------- 汇总：一套文档里三个策略都跑，取命中多的 ----------
  function extract(doc) {
    doc = doc || document;
    var a = stratTiMu(doc), b = stratQuestionLi(doc);
    var u = stratUooc(doc);
    if (u.length) return { count: u.length, questions: u,
                           url: (doc.location && doc.location.href || "").slice(0, 160),
                           title: doc.title || "" };
    var qs = a.length >= b.length ? a : b;
    // 题号兜底：抓不到编号的按顺序补；题干开头的「1.」和【单选题】标签剥掉
    // （题型已经单独是 type 字段，复制给 AI 时不用重复）
    for (var i = 0; i < qs.length; i++) {
      if (!qs[i].num || !/^\d+$/.test(qs[i].num)) qs[i].num = String(i + 1);
      qs[i].stem = String(qs[i].stem || "")
        .replace(/^\s*\d{1,3}\s*[.、．:：)）]\s*/, "")
        .replace(/^[【\[]\s*(单选题|多选题|判断题|填空题|简答题|论述题|计算题)\s*[】\]]\s*/, "")
        .trim();
    }
    return { count: qs.length, questions: qs, url: (doc.location && doc.location.href || "").slice(0, 160), title: doc.title || "" };
  }

  // ---------- 跨 iframe 抓：学习通章节测验常嵌在 iframe 里 ----------
  // iframe 在视口里的可见面积（被祖先隐藏 / 被别的东西盖住时返回 0）。
  // 切节瞬间新旧两个测验 iframe 会同时挂在页面上，两个都「有宽高」，
  // 光看宽高>10 分不出来，会把两套题拼成一份（2026-10-28 实测 25 题 = 18 + 7）。
  function frameArea(fe) {
    try {
      var r = fe.getBoundingClientRect();
      if (r.width < 50 || r.height < 50) return 0;
      if (fe.offsetParent === null) return 0;          // 祖先 display:none
      var w = fe.ownerDocument.defaultView;
      var cs = w.getComputedStyle(fe);
      if (cs.display === "none" || cs.visibility === "hidden" ||
          parseFloat(cs.opacity) === 0) return 0;
      // 中心点在视口里却被别的元素盖住 → 是被后加载的题目区压在下面那套
      try {
        var cxp = (r.left + r.right) / 2, cyp = (r.top + r.bottom) / 2;
        if (cxp >= 0 && cyp >= 0 && cxp <= w.innerWidth && cyp <= w.innerHeight) {
          var hit = fe.ownerDocument.elementFromPoint(cxp, cyp);
          if (hit && hit !== fe && !fe.contains(hit)) return 0;
        }
      } catch (e2) {}
      return r.width * r.height;
    } catch (e) { return 0; }
  }

  // 题目文档的身份：workId / examId。同一页面上挂着两套不同测验时（切节残留的
  // 旧 iframe），这两个值不同 —— 靠它区分「两套题」和「父页+iframe 的同一套题」。
  function qkey(u) {
    var m = String(u || "").match(/(?:workId|examId|paperId|tikuId)=(\d+)/i);
    return m ? m[1] : "";
  }

  function extractDeep(win, seen, depth, vis) {
    if (!depth) unlockPaste();
    win = win || window; seen = seen || []; depth = depth || 0;
    if (vis === undefined) vis = true;
    if (depth > 4) return { count: 0, questions: [], groups: 0, used: 0 };
    var groups = [];        // 每个「题目区」一组，带它所在 iframe 是否可见 + 来源 URL
    try {
      var r = extract(win.document);
      // 顶层文档的 area 给 1：父页和 iframe 里都有题时，iframe 里的才是用户在看的那套
      if (r.count) groups.push({ vis: vis, questions: r.questions, url: r.url,
                                 area: 1, key: qkey(r.url) });
      seen.push(win);
    } catch (e) {}
    try {
      var frames = win.frames;
      for (var i = 0; i < frames.length; i++) {
        var f = frames[i];
        if (seen.indexOf(f) >= 0) continue;
        try {
          if (!f.document) continue;
        } catch (e) { continue; }   // 跨域，进不去
        var fvis = vis, area = 0;
        try {
          var fe = f.frameElement;
          if (fe) {
            var cs = null;
            try { cs = fe.ownerDocument.defaultView.getComputedStyle(fe); } catch (e2) {}
            var hidden = cs && (cs.display === "none" || cs.visibility === "hidden" ||
                                parseFloat(cs.opacity) === 0);
            if (!hidden) area = frameArea(fe);
            fvis = vis && area > 0;
          }
        } catch (e3) {}
        var sub = extractDeep(f, seen, depth + 1, fvis);
        if (sub.count) groups = groups.concat(sub.groupList || []);
      }
    } catch (e) {}
    // 只取可见的那批：全都不可见（页面整体在后台）时才退回全收
    var visGroups = groups.filter(function (g) { return g.vis; });
    var use;
    if (visGroups.length) {
      // 页面上同时挂着两套不同测验（切节残留的旧 iframe）时，只留可见面积最大的
      // 那一套，否则两套拼成一份（实测 25 题 = 18 + 7）。
      // 父页 + iframe 属于同一套题（没有 workId 或者同一个），照旧合并。
      var bestKey = "", bestArea = -1;
      for (var gi = 0; gi < visGroups.length; gi++) {
        var gk = visGroups[gi];
        if (!gk.key) continue;
        var ga = gk.area || 0;
        if (ga > bestArea) { bestArea = ga; bestKey = gk.key; }
      }
      use = visGroups.filter(function (g) { return !g.key || g.key === bestKey; });
      if (!use.length) use = visGroups;
    } else {
      use = groups;
    }
    var acc = [];
    for (var gi = 0; gi < use.length; gi++) acc = acc.concat(use[gi].questions);
    // 按题干去重（父页和 iframe 可能重复渲染）
    var seenStem = {}, uniq = [];
    for (var k = 0; k < acc.length; k++) {
      var key = (acc[k].num + "|" + acc[k].stem).slice(0, 120);
      if (seenStem[key]) continue;
      seenStem[key] = 1;
      uniq.push(acc[k]);
    }
    // 重新顺号
    for (var n = 0; n < uniq.length; n++) uniq[n].num = String(n + 1);
    return { count: uniq.length, questions: uniq,
             url: location.href.slice(0, 160), title: document.title,
             // src = 题目所在文档的 URL（多半是 work/doHomeWorkNew?...）。切节后
             // 学习通要过一会儿才把 iframe 换成新题，靠它判断「抓到的是不是新那套」。
             src: (use.length && use[0].url) || "",
             // dropped = 页面上还有几个题目区被丢掉了（切节残留的旧 iframe）。
             // 有值说明刚才页面上确实同时挂着两套题 —— 不丢就会混着抓。
             dropped: groups.length - use.length,
             groupList: groups, groups: groups.length, used: use.length };
  }

  // ---------- 取题目页内嵌的 font-cxsecret 字体（学习通字体反爬）----------
  // 题干带 class="font-cxsecret" 时，DOM 里是生僻字，靠 @font-face 画成真字。
  // 这里把那段 CSS（含 base64 字体）捞出来交给 Python 端算字形指纹。
  function fontCSS() {
    function find(win, d) {
      if (d > 4) return null;
      try { if (win.document.querySelector(".font-cxsecret")) return win; } catch (e) {}
      try {
        for (var i = 0; i < win.frames.length; i++) {
          var s = find(win.frames[i], d + 1);
          if (s) return s;
        }
      } catch (e) {}
      return null;
    }
    var w = find(window, 0);
    if (!w) return "";
    var best = "", d = w.document;
    try {
      for (var i = 0; i < d.styleSheets.length; i++) {
        try {
          var rules = d.styleSheets[i].cssRules;
          for (var j = 0; j < rules.length; j++) {
            var t = rules[j].cssText || "";
            if (t.indexOf("font-cxsecret") >= 0 && t.indexOf("base64") >= 0 && t.length > best.length) best = t;
          }
        } catch (e) {}
      }
    } catch (e) {}
    if (!best) {
      var st = d.querySelectorAll("style");
      for (var k = 0; k < st.length; k++) {
        var s2 = st[k].textContent || "";
        if (s2.indexOf("font-cxsecret") >= 0 && s2.indexOf("base64") >= 0 && s2.length > best.length) best = s2;
      }
    }
    return best;
  }

  // ---------- 用 Typr + 映射表解码 font-cxsecret ----------
  // 学习通这字体就是思源黑体、只把字形名换成了生僻字码位。把字形转成路径算 md5
  // 取后 8 位，查内置映射表即可还原（算法照搬 Chaoxing-Exam-Extractor v4.5，
  // 本机实测 131/131 全中，而且原始轮廓哈希对位移敏感、这套不敏感）。
  // Typr 与映射表由 Python 端注入：window.__CX_TYPR / window.__CX_TABLE / window.__CX_MD5
  function fontMap(css) {
    var out = {}, miss = 0;
    try {
      var T = window.__CX_TYPR, md5f = window.__CX_MD5, table = window.__CX_TABLE;
      if (!T || !md5f || !table) return { m: out, miss: 0 };
      var s = String(css || "");
      var i = s.indexOf("base64,");
      if (i < 0) return { m: out, miss: 0 };
      var b64 = s.slice(i + 7).split('"')[0].replace(/\s+/g, "");
      var bin = atob(b64);
      var buf = new Uint8Array(bin.length);
      for (var j = 0; j < bin.length; j++) buf[j] = bin.charCodeAt(j);
      var font = T.parse(buf)[0];
      var codes = [], tabs = (font.cmap && font.cmap.tables) || [];
      for (var t = 0; t < tabs.length; t++) {
        if (tabs[t].format !== 4) continue;
        for (var k = 0; k < tabs[t].startCount.length; k++) {
          var en = tabs[t].endCount[k];
          if (en >= 0xFFFF) en = 0xFFFE;
          for (var c = tabs[t].startCount[k]; c <= en; c++) codes.push(c);
        }
      }
      for (var m = 0; m < codes.length; m++) {
        var gid = T.U.codeToGlyph(font, codes[m]);
        if (!gid) continue;
        var p = T.U.glyphToPath(font, gid);
        var h = md5f(JSON.stringify(p)).slice(24);
        var u = table[h];
        if (u) out[("000" + codes[m].toString(16).toUpperCase()).slice(-4)] = String.fromCharCode(u);
        else miss++;
      }
    } catch (e) {}
    return { m: out, miss: miss };
  }

  // ---------- 格式化：复制给 DeepSeek 的纯文本 ----------
  var TYPE_CN = { single: "单选", multi: "多选", judge: "判断", blank: "填空", essay: "简答" };
  function format(res) {
    var lines = [];
    for (var i = 0; i < res.questions.length; i++) {
      var q = res.questions[i];
      var head = q.num + ". [" + (TYPE_CN[q.type] || q.type) + "] " + q.stem;
      if (q.hasImage) head += "（题干含图片/代码，请结合图片作答）";
      lines.push(head);
      for (var j = 0; j < q.options.length; j++) {
        var o = q.options[j];
        // 判断题页面上选项就是「对」「错」两个字，没有字母，原来会输出
        // 「对. 对」「错. 错」。这里统一补 A/B 前缀，AI 回 A/B 也能被填答案认出来。
        if (q.type === "judge") {
          lines.push("   " + ("ABCDEFGH".charAt(j) || (j + 1)) + ". " + o.text);
          continue;
        }
        var L = String(o.letter || "").trim();
        lines.push("   " + (/^[A-ZＡ-Ｚ]$/.test(L) ? L + ". " : "") + o.text);
      }
      if (q.type === "blank" && q.blankCount > 1) lines.push("   （共 " + q.blankCount + " 个空）");
      lines.push("");
    }
    return lines.join("\n");
  }

  // ---------- 填答案 ----------
  // answers: 字符串（"1.B 2.ACD 3.对"）或对象 {"1":"B","2":"ACD"}
  // maxN: 这一页共几题（可选）。只用来判断「跳号」是不是真题号。
  // 返回 { 题号: 答案 }
  //
  // 铁律：题号必须「接着上一条 +1」才算新题，往回跳的编号一律是答案内部的分点。
  // 老写法把所有「数字+分隔符」都当题号，AI 答简答时写「1.物质运输 2.信息传递」，
  // 直接把前面第 1、2 题的选择题答案覆盖成中文，第 4 题正文还只剩引导句
  // （2026-11-16 实测）。现在这种行会被当成上一题的续文拼回去。
  function parseAnswers(input, maxN) {
    var map = {};
    if (input && typeof input === "object") {
      for (var k in input) map[String(k).replace(/\D/g, "")] = String(input[k]).trim();
      return map;
    }
    var s = String(input || "");
    var lines = s.split(/\r?\n/);
    var last = 0, cur = "";
    // 续行：不以题号开头的文字（简答正文、分点、逗号续写）拼到当前题答案后面。
    function tail(text) {
      text = String(text || "").trim();
      if (!text || !cur) return;
      map[cur] = map[cur] ? (map[cur] + " " + text) : text;
    }
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i].trim();
      if (!ln) continue;
      // 用户常把「给 AI 的引导语 + AI 的答案」整段贴回来，引导语里的示例
      // （如 1.B  3.对 / 4.线粒体|细胞质 / 5.（答案正文））会被当成真答案。
      // 这些说明行统一跳过，否则第 1、3、4、5 题会被示例污染（2026-10-28）。
      if (/^[·•*\-–—]/.test(ln)) continue;
      if (/格式如|不要解释|请按题号|一行一题/.test(ln)) continue;
      // 一行里可能挤了多题（"1.B 2.ACD 3.对"），按「题号+分隔符」切段再逐题取。
      var marks = [], m, re = /(^|[\s,，;；、|])(\d{1,3})\s*[.、．:：)）]\s*/g;
      while ((m = re.exec(ln))) {
        marks.push({ num: parseInt(m[2], 10), start: m.index + m[1].length, body: re.lastIndex });
      }
      if (!marks.length) { tail(ln); continue; }
      if (marks[0].start > 0) tail(ln.slice(0, marks[0].start));   // 题号前的引子归上一题
      for (var k = 0; k < marks.length; k++) {
        var num = marks[k].num;
        var seg = ln.slice(marks[k].body,
          k + 1 < marks.length ? marks[k + 1].start : ln.length);
        var v = cleanAns(seg);
        // 合法的「新题号」只有四种：第一条、顺接 +1、重复同号、往后跳（有上界时不能超）。
        // 其余（往回跳、超过本页题数）都是答案内部的分点 → 拼进上一题。
        var isNum;
        if (last === 0) isNum = true;
        else if (num === last || num === last + 1) isNum = true;
        else if (num > last) isNum = (!maxN || num <= maxN);
        else isNum = false;
        if (!isNum) {
          tail(num + ". " + v);
          continue;
        }
        cur = String(num); last = num;
        if (v) map[cur] = map[cur] ? (map[cur] + " " + v) : v;
      }
    }
    return map;
  }

  // 答案清洗：全角转半角、去「答案：」前缀、去结尾句号。
  // 只有「像选项的短串」（≤8 字、纯字母/空格/顿号）才大写去空格。
  // 以前对所有答案都做，英文简答 "cell membrane" 会被改成 "CELLMEMBRANE"，
  // 填空、简答提交后判 0 分（2026-11-16 实测）。
  function cleanAns(seg) {
    var v = String(seg || "").trim()
      .replace(/^(答案|答|选)\s*[:：]\s*/, "")
      .replace(/[。.]$/, "")
      .trim();
    if (!v) return "";
    v = v.replace(/[Ａ-Ｚａ-ｚ]/g, function (c) {
      return String.fromCharCode(c.charCodeAt(0) - 0xFEE0);
    });
    if (v.length <= 8 && /^[A-Za-z\s,，、]+$/.test(v)) {
      return v.replace(/[\s,，、]+/g, "").toUpperCase();
    }
    return v;
  }

  function letterOf(o) { return (o.letter || "").toUpperCase(); }

  function fill(input, decMap) {
    DEC = decMap || {};      // 判断题/选择题的选项文字可能是混淆字，判断前先还原
    var res = extractDeep(); // 先抓题：题数要喂给 parseAnswers 判跳号
    var map = parseAnswers(input, res.questions.length);
    var results = [];
    for (var i = 0; i < res.questions.length; i++) {
      var q = res.questions[i];
      var ans = map[q.num];
      if (ans === undefined) { results.push({ num: q.num, ok: false, msg: "没有这道题的答案" }); continue; }
      var r = fillOne(q, ans);
      r.type = q.type;          // 交给后端做「答案是不是这一套」的体检
      results.push(r);
    }
    return { count: results.length,
             filled: results.filter(function (r) { return r.ok; }).length,
             // need = 「填上了但还得人工处理」的题（多选残留、填空只填了一半）。
             // 以前这些也报 ok，界面显示「全部点上」，用户就直接提交了（2026-11-16）。
             need: results.filter(function (r) { return r.need; }).length,
             results: results };
  }

  // 在整棵窗口树里按题干文本找题容器（extractDeep 去重重编过号，题号对不上 DOM 顺序，
  // 题干文本才是稳定锚点）
  // 归一化要抹掉两边不一样的「包装」：抓出来的 stem 是「1. 下列…」，
  // 容器全文本是「1.（单选题）下列… A. …」。不归一化就一条都对不上（2026-10-27 修）。
  function norm(s) {
    return String(s || "")
      .replace(/[（(]\s*(单选题|多选题|判断题|填空题|简答题|论述题|计算题)[^）)]*[）)]/g, "")
      .replace(/[（(]\s*\d+(\.\d+)?\s*分\s*[）)]/g, "")
      .replace(/^\s*\d{1,3}\s*[.、．:：)）]\s*/, "")
      .replace(/[\s\u00a0]+/g, "")
      .slice(0, 60);
  }
  function findQByStem(win, stem, seen, depth) {
    win = win || window; seen = seen || []; depth = depth || 0;
    if (depth > 4) return null;
    var want = norm(stem);
    if (!want) return null;
    try {
      var sels = ["div.TiMu", ".questionLi"];
      for (var s = 0; s < sels.length; s++) {
        var items = win.document.querySelectorAll(sels[s]);
        for (var i = 0; i < items.length; i++) {
          if (!vis(items[i])) continue;
          var got = norm(txt(items[i]));
          if (got.indexOf(want) >= 0 || got.indexOf(want.slice(0, 20)) >= 0) {
            return { win: win, el: items[i] };
          }
        }
      }
      seen.push(win);
    } catch (e) {}
    try {
      for (var f = 0; f < win.frames.length; f++) {
        var fr = win.frames[f];
        if (seen.indexOf(fr) >= 0) continue;
        try { if (!fr.document) continue; } catch (e) { continue; }
        var sub = findQByStem(fr, stem, seen, depth + 1);
        if (sub) return sub;
      }
    } catch (e) {}
    return null;
  }

  // 选项是否已被选中：学习通给选中的 li 加 answerBg / check_answer 之类的类，
  // 有的版本用内部 radio/checkbox。重复填答案时不能再点 —— 多选连点两次会取消。
  function isPicked(el) {
    if (!el) return false;
    if (/check_answer|answerBg|checked|active|selected/i.test(el.className || "")) return true;
    var box = null;
    try { box = el.querySelector("input[type=radio],input[type=checkbox]"); } catch (e) {}
    return !!(box && box.checked);
  }

  function escHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
  function fireAll(win, el) {
    try {
      var names = ["input", "change", "blur"];
      for (var i = 0; i < names.length; i++) {
        el.dispatchEvent(new win.Event(names[i], { bubbles: true }));
      }
    } catch (e) {}
  }

  // 写「富文本」那一类框。学习通有两条路子：
  //   ① UEditor：页面上只剩一个 display:none 的 textarea#answerEditorXXX，真正内容
  //      在它的 iframe 里。必须走 UE.getEditor(id).setContent() —— 直接改 iframe body
  //      页面不认，提交时是空的（第 16 题填空就是这种，2026-10-28 实测）。
  //   ② contenteditable div / 普通编辑 iframe。
  function writeRich(win, unit, v) {
    var ta = unit.querySelector("textarea[id^='answerEditor']");
    if (ta && ta.id) {
      try {
        var ed = (win.UE && win.UE.getEditor) ? win.UE.getEditor(ta.id) : null;
        if (ed && ed.setContent) {
          ed.setContent("<p>" + escHtml(v) + "</p>");
          try { if (ed.fireEvent) ed.fireEvent("contentChange"); } catch (e2) {}
          return true;
        }
      } catch (e) {}
    }
    var ce = unit.querySelector("[contenteditable=true]");
    if (ce) {
      ce.innerHTML = "<p>" + escHtml(v) + "</p>";
      fireAll(win, ce);
      return true;
    }
    var ifs = unit.querySelectorAll("iframe");
    for (var i = 0; i < ifs.length; i++) {
      try {
        var bd = ifs[i].contentDocument && ifs[i].contentDocument.body;
        if (bd && (bd.isContentEditable || bd.getAttribute("contenteditable") === "true")) {
          bd.innerHTML = "<p>" + escHtml(v) + "</p>";
          fireAll(win, bd);
          return true;
        }
      } catch (e3) {}
    }
    return false;
  }

  // 往「一个空」里写。先富文本，再普通输入框（跳过 hidden 和 UEditor 的壳 textarea）。
  function writeBlank(win, unit, v) {
    if (unit.querySelector("textarea[id^='answerEditor'], .edui-editor, [contenteditable=true]")) {
      if (writeRich(win, unit, v)) return true;
    }
    var ins = unit.querySelectorAll("input, textarea");
    for (var i = 0; i < ins.length; i++) {
      var el = ins[i];
      if (el.type === "hidden" || el.readOnly || el.disabled) continue;
      if (el.tagName === "TEXTAREA" && /^answerEditor/.test(el.id || "")) continue;
      try {
        el.value = v;
        fireAll(win, el);
        return true;
      } catch (e) {}
    }
    return false;
  }

  // ---------- 优课：解除「此任务不允许粘贴」----------
  // 优课在作业/考试里给 UEditor 加了 beforepaste 拦截：监听器把 content.html
  // 清空并弹「此任务不允许粘贴」。这里两件事：
  //   ① 把这个拦截监听器从已注册列表里摘掉（不再弹提示）；
  //   ② 兜底包一层 fireEvent：万一拦截器后来才注册，清空后把原文恢复。
  // 只在同一个 window 上生效，所以跨同源 iframe 递归做一遍。
  // UEditor 不同版本把监听器存在 _listeners 或 __allListeners，两个都清。
  function stripPasteBlocker(ed) {
    if (!ed) return;
    var stores = ["_listeners", "__allListeners"];
    for (var s = 0; s < stores.length; s++) {
      try {
        var ls = ed[stores[s]] && ed[stores[s]]["beforepaste"];
        if (ls && ls.length) {
          ed[stores[s]]["beforepaste"] = ls.filter(function (fn) {
            return !/不允许粘贴/.test(String(fn));
          });
        }
      } catch (e) {}
    }
  }
  function unlockPasteIn(win, depth) {
    if (!win || depth > 4) return 0;
    var n = 0;
    try {
      var UE = win.UE;
      if (UE && UE.EventBase && UE.EventBase.prototype) {
        var proto = UE.EventBase.prototype;
        if (!proto.__cxPastePatch) {
          var orig = proto.fireEvent;
          proto.fireEvent = function (type, args) {
            if (type === "beforepaste") {
              stripPasteBlocker(this);
              var saved = (args && typeof args === "object" && typeof args.html === "string")
                ? args.html : null;
              var r = orig.apply(this, arguments);
              if (saved !== null && args && !args.html) args.html = saved;
              return r;
            }
            return orig.apply(this, arguments);
          };
          proto.__cxPastePatch = 1;
        }
        // 已经建好的编辑器：把拦截器摘掉（fireEvent 里还会再摘一次）
        try {
          for (var k in UE.instants || {}) stripPasteBlocker(UE.instants[k]);
        } catch (e1) {}
        n++;
      }
    } catch (e) {}
    try {
      for (var i = 0; i < win.frames.length; i++) {
        var f = win.frames[i];
        try { if (f.document) n += unlockPasteIn(f, depth + 1); } catch (e2) {}
      }
    } catch (e3) {}
    return n;
  }
  function unlockPaste() { return unlockPasteIn(window, 0); }

  // ---------- 优课：填答案 ----------
  // 优课的数据在 Angular scope 里，填完必须把 vm.questions 里的 student_answer
  // 一起改掉：只改 DOM 的话，提交时拿到的还是空答案。
  function uoocApply(sc, fn) {
    try {
      if (sc && sc.$apply) sc.$apply(fn);
      else fn();
    } catch (e) {
      try { fn(); } catch (e2) {}
    }
  }
  function uoocFind(win, serverId, stem, seen, depth) {
    win = win || window; seen = seen || []; depth = depth || 0;
    if (depth > 4) return null;
    try {
      var sc = uoocScope(win);
      if (sc && sc.vm && sc.vm.questions) {
        var groups = sc.vm.questions, want = norm(stem);
        for (var gk in groups) {
          var items = (groups[gk] || {}).items || [];
          for (var i = 0; i < items.length; i++) {
            var it = items[i];
            if (serverId && String(it.id) === String(serverId)) {
              return { win: win, sc: sc, item: it };
            }
            if (!serverId && want && norm(htmlText(it.question, win.document)).indexOf(want) >= 0) {
              return { win: win, sc: sc, item: it };
            }
          }
        }
      }
      seen.push(win);
    } catch (e) {}
    try {
      for (var f = 0; f < win.frames.length; f++) {
        var fr = win.frames[f];
        if (seen.indexOf(fr) >= 0) continue;
        try { if (!fr.document) continue; } catch (e2) { continue; }
        var sub = uoocFind(fr, serverId, stem, seen, depth + 1);
        if (sub) return sub;
      }
    } catch (e3) {}
    return null;
  }
  function uoocWrite(win, id, v) {
    var el = null;
    try { el = win.document.getElementById(id); } catch (e) {}
    if (el && el.tagName === "TEXTAREA") {
      el.value = v;
      fireAll(win, el);
      return true;
    }
    var ed = null;
    try { ed = win.UE && win.UE.getEditor ? win.UE.getEditor(id) : null; } catch (e2) {}
    if (ed && ed.setContent) {
      try {
        ed.setContent("<p>" + escHtml(v) + "</p>");
        if (ed.sync) ed.sync();
      } catch (e3) {}
      return true;
    }
    if (el) {
      var ifr = el.querySelector && el.querySelector("iframe");
      try {
        var bd = ifr && ifr.contentDocument && ifr.contentDocument.body;
        if (bd) {
          bd.innerHTML = "<p>" + escHtml(v) + "</p>";
          fireAll(win, bd);
          return true;
        }
      } catch (e4) {}
    }
    return false;
  }
  // 判断题返回「卷面字母」（A/B）。优课把选项乱序过，卷面字母是 keyText，
  // 真正提交用的 key 可能是 C/A/B —— 两者要分开。
  function uoocJudgeLetter(item, ans) {
    var s = String(ans || "").toUpperCase();
    var want = (/错|不正确|不对|×|✗|F/i.test(s)) ? "错"
      : (/对|正确|√|T/i.test(s)) ? "对" : "";
    if (!want && /^[AB]$/.test(s)) want = (s === "A") ? "对" : "错";
    if (!want) return "";
    var opts = item.options || [];
    for (var i = 0; i < opts.length; i++) {
      var t = htmlText(opts[i].text, document);
      if ((want === "对" && /对|正确|√|T/.test(t)) ||
          (want === "错" && /错|错误|×|F/.test(t))) {
        return String(opts[i].keyText || opts[i].key || "").toUpperCase();
      }
    }
    return want === "对" ? "A" : "B";
  }
  // 卷面字母 → 真正写进 input[value] 的 key（乱序题两者不同）
  function uoocKeyOf(item, letter) {
    var opts = item.options || [];
    for (var i = 0; i < opts.length; i++) {
      var disp = String(opts[i].keyText || opts[i].key || "").toUpperCase();
      if (disp === letter) return String(opts[i].key);
    }
    return letter;
  }
  function fillUooc(q, ans) {
    var loc = uoocFind(window, q.serverId, q.stem, [], 0);
    if (!loc) return { num: q.num, ok: false, msg: "页面上找不到这道题（优课题目数据还没加载完？）" };
    var item = loc.item, sc = loc.sc, win = loc.win;
    var type = q.type;

    if (type === "blank") {
      var parts = String(ans || "").split(/[|｜;；]/);
      var n = (item.options || []).length || q.blankCount || 1;
      if (parts.length > n) parts = parts.slice(0, n - 1).concat([parts.slice(n - 1).join(" ")]);
      var filled = 0, vals = [];
      for (var i = 0; i < n; i++) {
        var v = String((parts.length > 1 ? parts[i] : (i === 0 ? ans : "")) || "").trim();
        vals.push(v);
        if (v && uoocWrite(win, "u" + item.id + i, v)) filled++;
      }
      uoocApply(sc, function () {
        item.student_answer = vals;
        item.checked = vals.length > 0 && vals.every(function (x) { return !!x; });
      });
      return { num: q.num, ok: filled > 0, need: filled > 0 && filled < n,
               msg: filled ? "已填 " + filled + "/" + n + " 个空，请核对"
                           : "没找到可写入的填空框，请手填" };
    }

    if (type === "essay") {
      var ok = uoocWrite(win, "u" + item.id, ans);
      uoocApply(sc, function () {
        item.student_answer = [String(ans || "")];
        item.checked = true;
      });
      return { num: q.num, ok: ok,
               msg: ok ? "已写入问答，务必核对（含图片的题请自己看图）"
                       : "没找到答题编辑器，请手动写" };
    }

    // 选择 / 判断
    var letters = [];
    if (type === "judge") {
      var jl = uoocJudgeLetter(item, ans);
      if (jl) letters = [jl];
    } else {
      letters = String(ans || "").toUpperCase().split("").filter(function (c) { return /[A-Z]/.test(c); });
    }
    if (!letters.length) return { num: q.num, ok: false, msg: "答案里没有选项字母：" + ans };
    var doc = win.document;
    var clicked = [], missing = [], clickedKeys = [];
    for (var k = 0; k < letters.length; k++) {
      var lt = letters[k], key = uoocKeyOf(item, lt), inp = null;
      try {
        inp = doc.querySelector('input[name="' + item.id + '"][value="' + key + '"]');
      } catch (e) {}
      if (!inp) { missing.push(lt); continue; }
      if (!inp.checked) { try { inp.click(); } catch (e2) {} }
      clicked.push(lt);
      clickedKeys.push(key);
    }
    // 点完让 Angular 自己写答案；万一没写进去（隐藏/被拦），直接补模型
    var model = item.student_answer || [];
    if (clicked.length && !model.length) {
      uoocApply(sc, function () {
        item.student_answer = (type === "multi") ? clickedKeys.slice() : [clickedKeys[0]];
        item.checked = true;
      });
    }
    var extra = [];
    try {
      var all = doc.querySelectorAll('input[name="' + item.id + '"]');
      for (var x = 0; x < all.length; x++) {
        if (all[x].checked && clickedKeys.indexOf(String(all[x].value).toUpperCase()) < 0) {
          // 反查卷面字母，报给用户看的得是他看到的 A/B/C
          var ex = String(all[x].value).toUpperCase();
          var exDisp = ex;
          (item.options || []).forEach(function (o) {
            if (String(o.key).toUpperCase() === ex) exDisp = String(o.keyText || o.key).toUpperCase();
          });
          extra.push(exDisp);
        }
      }
    } catch (e3) {}
    var msg = clicked.length
      ? ("已选 " + clicked.join("") + (missing.length ? "，缺 " + missing.join("") : "")
         + (extra.length ? "；页面上还多选了 " + extra.join("") + "，请手动取消" : ""))
      : "一个选项都没点上";
    // extra/missing 非空 = 这题现在交上去会判错，必须让人看见：ok 保持「点上了」，
    // 另给 need 让界面标红（2026-11-16）。
    return { num: q.num, ok: clicked.length > 0,
             need: clicked.length > 0 && (missing.length > 0 || extra.length > 0),
             msg: msg };
  }

  function fillOne(q, ans) {
    if (q.strategy === "uooc") return fillUooc(q, ans);
    var loc = findQByStem(window, q.stem, [], 0);
    if (!loc) return { num: q.num, ok: false, msg: "页面上找不到这道题（可能跨域 iframe）" };

    if (q.type === "blank") {
      // 填空：答案用 | 或 ； 或 ; 分隔多空。填空的写法有三种（普通 input /
      // UEditor 富文本 / contenteditable），原来只认 input+textarea，
      // 第 16 题那种 UEditor 的填空直接报「没找到输入框」（2026-10-28 实测）。
      var parts = String(ans || "").split(/[|｜;；]/);
      var units = loc.el.querySelectorAll(".blankItemDiv");
      if (!units.length) units = loc.el.querySelectorAll("ul.Zy_ulTk li, ul.Zy_ulTk td");
      if (!units.length) units = [loc.el];
      var n = units.length, want = parts.length;
      // 答案段数比空多：多出来的并进最后一个空，别悄悄丢掉
      if (n > 0 && parts.length > n) {
        parts = parts.slice(0, n - 1).concat([parts.slice(n - 1).join(" ")]);
      }
      var filled = 0;
      for (var i = 0; i < n; i++) {
        var v = String((parts.length > 1 ? parts[i] : (i === 0 ? ans : "")) || "").trim();
        if (!v) continue;
        if (writeBlank(loc.win, units[i], v)) filled++;
      }
      var extra = want > n ? "（答案 " + want + " 段、页面 " + n + " 个空，已并成一段）" : "";
      return { num: q.num, ok: filled > 0, need: filled > 0 && filled < n,
               msg: filled ? "已填 " + filled + "/" + n + " 个空，请核对" + extra
                           : "没找到可写入的填空框（可能是图片题），请手填" };
    }

    if (q.type === "essay") {
      // 简答：学习通也是 UEditor（内容在 iframe 里，textarea 是 display:none 的壳）。
      // 必须走 UE.setContent，直接改 iframe body 提交时会是空的（同填空题）。
      // 写入后务必让用户核对 —— 富文本编辑器的内部状态未必跟 DOM 同步。
      var hadText = false;
      try {
        var ta0 = loc.el.querySelector("textarea[id^='answerEditor']");
        var ed0 = (ta0 && ta0.id && loc.win.UE && loc.win.UE.getEditor)
          ? loc.win.UE.getEditor(ta0.id) : null;
        if (ed0 && ed0.getContent) {
          hadText = String(ed0.getContent() || "").replace(/<[^>]*>/g, "").trim().length > 0;
        } else {
          var ifs0 = loc.el.querySelectorAll("iframe");
          for (var i0 = 0; i0 < ifs0.length; i0++) {
            try {
              var bd0 = ifs0[i0].contentDocument && ifs0[i0].contentDocument.body;
              if (bd0 && (bd0.innerText || "").trim()) { hadText = true; break; }
            } catch (e0) {}
          }
        }
      } catch (e1) {}
      if (writeRich(loc.win, loc.el, ans)) {
        return { num: q.num, ok: true,
                 msg: "已写入简答，务必核对" + (hadText ? "；覆盖了原来的内容" : "") };
      }
      var eta = loc.el.querySelector("textarea");
      if (eta) {
        eta.value = ans;
        fireAll(loc.win, eta);
        return { num: q.num, ok: true, msg: "已写入简答，务必核对" };
      }
      return { num: q.num, ok: false, msg: "简答没找到输入框，请手动写" };
    }

    if (q.type === "judge") {
      // 先认「错」再认「对」：原来正则在前面，「不正确 / 不对」会被当成「对」。
      // 另外 AI 常把判断题回成字母（11.A 12.B），学习通约定 A=对、B=错，也要认。
      var js1 = String(ans || "").toUpperCase();
      var want = (/错|不正确|不对|×|✗|F/i.test(js1)) ? "错"
        : (/对|正确|√|T/i.test(js1)) ? "对" : "";
      if (!want && /^[AB]$/.test(js1)) want = (js1 === "A") ? "对" : "错";
      if (!want) return { num: q.num, ok: false, msg: "判断题答案认不出：" + ans };
      var lis = loc.el.querySelectorAll("ul.Zy_ulTop li, ul.Zy_ulBottom li, li");
      for (var j = 0; j < lis.length; j++) {
        var t = dec(txt(lis[j]));
        if ((want === "对" && /^(对|正确|√|T)/i.test(t.replace(/^[A-ZＡ-Ｚ]\s*[.、．]?\s*/, ""))) ||
            (want === "错" && /^(错|错误|×|F)/i.test(t.replace(/^[A-ZＡ-Ｚ]\s*[.、．]?\s*/, "")))) {
          // 已经选着就别再点：连点两次会把判断题的选中态取消掉
          var already = isPicked(lis[j]);
          if (!already) lis[j].click();
          return { num: q.num, ok: true, msg: "已选「" + want + "」" + (already ? "（本来已选）" : "") };
        }
      }
      return { num: q.num, ok: false, msg: "找不到「" + want + "」选项" };
    }

    // 单选/多选：按字母点选项
    var letters = ans.toUpperCase().split("").filter(function (c) { return /[A-Z]/.test(c); });
    if (!letters.length) return { num: q.num, ok: false, msg: "答案里没有选项字母：" + ans };
    var opts = loc.el.querySelectorAll("ul.Zy_ulTop li, ul.Zy_ulBottom li, li");
    var clicked = [];
    var extra = [];     // 页面上已经选着、但这次答案里没有的选项
    for (var k = 0; k < opts.length; k++) {
      var ot = dec(txt(opts[k]));
      var lm = ot.match(/^([A-ZＡ-Ｚ])\s*[.、．]?/);
      var lt = lm ? lm[1].toUpperCase() : "";
      if (!lt) continue;
      if (letters.indexOf(lt) >= 0) {
        // 已选中就不重复点（多选会取消）
        if (!isPicked(opts[k])) opts[k].click();
        clicked.push(lt);
      } else if (isPicked(opts[k])) {
        // 不自动取消：拿不准点击是不是 toggle，乱点可能全反。只提示，让用户自己改。
        extra.push(lt);
      }
    }
    var missing = letters.filter(function (c) { return clicked.indexOf(c) < 0; });
    var msg = clicked.length
      ? ("已选 " + clicked.join("") + (missing.length ? "，缺 " + missing.join("") : "")
         + (extra.length ? "；页面上还多选了 " + extra.join("") + "，请手动取消" : ""))
      : "一个选项都没点上";
    // extra/missing 非空 = 这题现在交上去会判错，必须让人看见：ok 保持「点上了」，
    // 另给 need 让界面标红（2026-11-16）。
    return { num: q.num, ok: clicked.length > 0,
             need: clicked.length > 0 && (missing.length > 0 || extra.length > 0),
             msg: msg };
  }

  window.__CX_QUIZ = { extract: extract, extractDeep: extractDeep, format: format,
                       fill: fill, parseAnswers: parseAnswers, fontCSS: fontCSS,
                       fontMap: fontMap, unlockPaste: unlockPaste };
  L("quiz core ready");
})();
