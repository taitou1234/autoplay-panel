/* 优课讨论页适配层（window.__UC）。
 *
 * 只做四件事：读话题 → 找到输入框 → 写进去 → 找到「发表」按钮。
 * 提交动作由 Python 侧决定要不要调（第一版默认不点）。
 *
 * 为什么选择器都是一串候选而不是一个：优课的讨论页有 Angular 老版和 layui
 * 新版两套壳子，课程讨论 / 话题讨论 / 作业讨论的容器类名也不一致。单选择器
 * 一旦改版就整体哑火，串一串候选至少能退化到「按占位符文字找」。
 *
 * 真实页面结构**未实测**（没有账号）。用 `python3 discuss.py --dump` 把
 * dump() 打出来，再按实际命中情况收窄。
 */
(function () {
  if (window.__UC && window.__UC.version === "1.2") return;
  window.__UC = { version: "1.2" };

  function vis(e) {
    if (!e) return false;
    if (e.offsetParent === null && getComputedStyle(e).position !== "fixed") return false;
    var r = e.getBoundingClientRect();
    return r.width > 8 && r.height > 8;
  }
  function txt(e) { return ((e && (e.innerText || e.value || e.textContent)) || "").replace(/\s+/g, " ").trim(); }
  function all(sel, root) {
    try { return [].slice.call((root || document).querySelectorAll(sel)); } catch (e) { return []; }
  }
  function norm(s) { return String(s || "").replace(/[\s\u00a0]+/g, ""); }

  /* 同源 iframe 里也找一遍：优课有些讨论区把编辑器塞在 iframe 里。
     跨源直接跳过（访问 contentDocument 会抛）。 */
  function frames() {
    var out = [document];
    all("iframe").forEach(function (f) {
      try { if (f.contentDocument && f.contentDocument.body) out.push(f.contentDocument); } catch (e) {}
    });
    return out;
  }

  var COMPOSER_SEL = [
    "textarea",
    "[contenteditable='true']",
    ".ql-editor",
    ".w-e-text",
    ".note-editable",
    ".edui-body",
    ".ProseMirror",
    "input[type='text']"
  ];

  var COMPOSER_HINT = /讨论|回复|说点|发表|看法|观点|回答|内容|请输入/;
  /* 单行输入框专用的严格判定。绝对不能用上面那个宽表：
     优课首页的搜索框占位符是「请输入课程/学校/主讲老师」，
     一匹配「请输入」就把搜索框当讨论框了（2026-11-10 实测踩到）。 */
  var INPUT_HINT = /讨论|回复|评论|发表|看法|观点|说说|说点|你想说/;

  /* 输入框：优先能输入多行的，其次看占位符像不像「说点什么」。
     踩过的坑（2026-11-10 实测）：优课首页顶部有个搜索框，它也是
     input[type=text]，占位符又不写"搜索"两个字 —— 不加限制就会把讨论回复
     写进搜索框里，而且不报错。所以单行输入框必须自带讨论语义才认。 */
  function composer() {
    var best = null, bestScore = 0;
    frames().forEach(function (doc) {
      COMPOSER_SEL.forEach(function (sel, si) {
        all(sel, doc).forEach(function (el) {
          if (!vis(el) || el.disabled || el.readOnly) return;
          var r = el.getBoundingClientRect();
          var hint = (el.getAttribute("placeholder") || el.getAttribute("data-placeholder") ||
                      el.getAttribute("aria-label") || "");
          if (el.tagName === "INPUT") {
            // 单行框 = 搜索框/筛选框的可能性远大于讨论框
            if (!INPUT_HINT.test(hint)) return;
          }
          var s = 0;
          s += Math.max(0, 60 - si * 8);                 // 选择器顺序即优先级
          if (r.height >= 60) s += 40;                   // 多行
          else if (r.height >= 30) s += 15;
          if (COMPOSER_HINT.test(hint)) s += 30;
          if (/(搜索|search)/i.test(hint)) s -= 80;
          if (el.tagName === "INPUT" && /password|hidden/i.test(el.type || "")) s -= 200;
          if (el.closest && el.closest("nav,header,.nav,.search")) s -= 40;
          if (s > bestScore) { bestScore = s; best = { el: el, doc: doc, sel: sel, hint: hint }; }
        });
      });
    });
    if (!best) return null;
    best.score = bestScore;
    return best;
  }

  /* 话题正文：先找标题类容器，再退化成「正文容器里最长的一段」。
     目的是把老师发的题目交给 DeepSeek，所以宁多勿少，多余的文字会由
     Python 侧的 prompt 模板裁掉。

     2026-11-10 真机实测（优课 Java 语言程序设计 / 综合讨论）：
     帖子详情页的真实结构是
       div.thesis > h2.thesis-title + div.thesis-content + div.threads_bar(作者/时间)
     原来的候选表里没有这两个类，.content 会命中整页容器（连导航和 21 条别人
     的回复一起抓），等于把同学真名和别人的答案都发给 AI。真实类名放最前。 */
  var TITLE_SEL = [".thesis-title", ".discuss-title", ".topic-title", ".theme-title",
                   ".question-title", ".subject-title", ".tit", "h2", "h3", "h4"];
  var BODY_SEL = [".thesis-content", ".discuss-content", ".topic-content", ".theme-content",
                  ".question-content", ".detail-content", ".desc", ".layui-card-body",
                  ".content", ".article"];

  function topic() {
    var title = "", body = "";
    for (var i = 0; i < TITLE_SEL.length && !title; i++) {
      var el = all(TITLE_SEL[i]).filter(vis)[0];
      if (el) title = txt(el);
    }
    for (var j = 0; j < BODY_SEL.length && !body; j++) {
      var cands = all(BODY_SEL[j]).filter(function (e) { return vis(e) && txt(e).length > 12; });
      // 取最长的那个：同一页常同时有导航/侧栏的 .content
      cands.sort(function (a, b) { return txt(b).length - txt(a).length; });
      if (cands[0] && !(cands[0].querySelector("textarea,[contenteditable='true']"))) {
        body = txt(cands[0]);
      }
    }
    if (!body) {
      // 兜底：整页正文里掐一段「讨论」附近的文字
      var t = txt(document.body);
      var k = t.indexOf("讨论");
      if (k >= 0) body = t.slice(Math.max(0, k - 40), k + 600);
    }
    if (title && body.indexOf(title) === 0) body = body.slice(title.length).trim();
    return { title: title.slice(0, 120), body: body.slice(0, 1200), text: (title + "\n" + body).trim() };
  }

  /* 冷却与页面提示选择器。
     提交被拦下（字数不够/敏感词/冷却/掉登录）时，优课会弹 layui/toast/alert 提示；
     notice() 专门把当前可见的提示抓出来返回给 Python，避免用户看着“输入框没清空”干猜原因。 */
  var COOL_SEL = [".layui-layer-content", ".layui-layer-msg", ".toast", ".el-message",
                  ".ant-message", ".alert", ".tip", ".error"];
  var NOTICE_SEL = COOL_SEL.concat([
    ".layui-layer-dialog .layui-layer-content",
    ".el-message-box__message",
    ".ant-modal-body",
    ".modal-body",
    ".swal2-html-container",
    "[role='alert']",
    ".u-toast",
    ".msg-box",
    ".error-msg",
    ".help-block",
    ".invalid-feedback",
    ".form-error",
    ".el-form-item__error"
  ]);

  function cooldown() {
    var pats = [
      /(\d+)\s*秒\s*(?:后|之后|以后|才)/,
      /(?:等待|间隔|冷却|还需|请)\s*(\d+)\s*秒/,
      /(\d+)\s*分钟\s*(?:后|之后|以后|才)/,
      /(?:等待|间隔|冷却|还需|请)\s*(\d+)\s*分钟/
    ];
    var hits = [];
    // 只看提示类容器 + 最后 300 字，避免把正文里的「3 分钟」当成冷却
    var pool = [];
    COOL_SEL.forEach(function (s) { all(s).filter(vis).forEach(function (e) { pool.push(txt(e)); }); });
    var b = txt(document.body);
    pool.push(b.slice(-300));
    pool.forEach(function (s) {
      if (!s || s.length > 200) return;
      if (!/冷却|频繁|稍后|间隔|太快|慢一点|不能连续|才可|才能/.test(s)) return;
      for (var i = 0; i < pats.length; i++) {
        var m = s.match(pats[i]);
        if (m) {
          var n = parseInt(m[1], 10);
          var sec = /分钟/.test(m[0]) ? n * 60 : n;
          hits.push({ left: sec, raw: s.slice(0, 80) });
          return;
        }
      }
      hits.push({ left: -1, raw: s.slice(0, 80) });
    });
    hits.sort(function (a, b2) { return (b2.left || 0) - (a.left || 0); });
    return hits[0] || { left: 0, raw: "" };
  }

  function notice() {
    var seen = {}, list = [];
    frames().forEach(function (doc) {
      NOTICE_SEL.forEach(function (sel) {
        all(sel, doc).filter(vis).forEach(function (e) {
          var s = txt(e);
          if (!s || s.length < 2 || s.length > 180) return;
          if (/^(确定|取消|关闭|知道了|×|x)$/i.test(s)) return;
          if (seen[s]) return;
          seen[s] = 1;
          list.push(s);
        });
      });
    });
    var cd = cooldown();
    if (cd && cd.raw && !seen[cd.raw]) {
      list.unshift(cd.raw);
    }
    return { text: list[0] || "", list: list.slice(0, 5) };
  }

  /* 写内容。分两条路：
     · input/textarea → 用原型上的 value setter 赋值再派发 input/change。
       Angular 的 ng-model 和 Vue 的 v-model 都监听 input；直接 el.value= 在某些
       框架里会被下一次脏检查覆盖回去（值看着写进去了，提交时是空的）。
     · contenteditable → execCommand('insertText')，这是唯一能让
       ProseMirror / Quill / wangEditor 同步内部状态的写法；直接改 textContent
       会出现「看得见、提交为空」。 */
  function setText(t) {
    var c = composer();
    if (!c) return { ok: false, msg: "页面上找不到讨论输入框" };
    var el = c.el;
    try { el.focus(); } catch (e) {}
    try {
      if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
        var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        var setter = Object.getOwnPropertyDescriptor(proto, "value").set;
        setter.call(el, t);
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return { ok: true, method: "value-setter", len: el.value.length, sel: c.sel };
      }
      var doc = el.ownerDocument;
      el.innerHTML = "";
      var range = doc.createRange();
      range.selectNodeContents(el);
      range.collapse(false);
      var sel = doc.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      var okc = false;
      try { okc = doc.execCommand("insertText", false, t); } catch (e) { okc = false; }
      if (!okc || !txt(el)) {
        el.textContent = t;
        el.dispatchEvent(new InputEvent("beforeinput", { bubbles: true, inputType: "insertText", data: t }));
        el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: t }));
      }
      return { ok: true, method: okc ? "execCommand" : "textContent", len: txt(el).length, sel: c.sel };
    } catch (e) {
      return { ok: false, msg: "写入失败: " + (e && e.message) };
    }
  }

  /* 发表按钮。
     优先匹配发帖输入框所属表单 / 回复编辑器容器内的主提交按钮，
     明确排除评论楼层里给他人的「回复」按钮，避免点错导致输入框永远不清空。 */
  var SUBMIT_PRIMARY = ["发表", "发布", "提交", "发送", "确定发布", "发表讨论", "发表回复", "立即发表", "确认提交"];
  var SUBMIT_WORDS = SUBMIT_PRIMARY.concat(["回复"]);
  var SUBMIT_BAN = /取消|关闭|返回|删除|编辑|登录|退出|上一页|下一页|收起|展开|举报|点赞|赞|收藏/;
  var FLOOR_SEL = ".comment-item,.reply-item,.discuss-item,.thread-item,.floor,.comment-list,.reply-list,.threads,.replay-list,.discuz-reply-item";
  var BOX_RE = /editor|reply|replay|comment-form|comment-box|publish|post-box|composer|write|input-box/i;

  function _composerScope(c) {
    if (!c || !c.el) return { form: null, box: null };
    var el = c.el;
    var form = el.closest ? el.closest("form") : null;
    var box = form;
    if (!box) {
      var cur = el.parentElement, depth = 0;
      while (cur && cur !== c.doc.body && depth < 5) {
        depth++;
        var cls = String(cur.className || "") + " " + String(cur.id || "");
        if (BOX_RE.test(cls)) { box = cur; break; }
        cur = cur.parentElement;
      }
    }
    if (!box && el.parentElement) {
      // 兜底：取包含按钮的最近一层小容器（避免把整页包进来）
      var p = el.parentElement, d2 = 0;
      while (p && p !== c.doc.body && d2 < 3) {
        d2++;
        if (all("button,input[type=button],input[type=submit],a", p).length > 0 &&
            all("button,input[type=button],input[type=submit],a", p).length <= 12) {
          box = p;
          break;
        }
        p = p.parentElement;
      }
    }
    return { form: form, box: box };
  }

  function submitBtn() {
    var best = null, bestScore = -1;
    var c = composer();
    var scope = _composerScope(c);
    var cRect = c ? c.el.getBoundingClientRect() : null;
    var docs = c ? [c.doc] : frames();
    // 万一输入框在 iframe 里但提交按钮在主文档里，保留其他 frame 但降权
    if (c) {
      frames().forEach(function (d) { if (docs.indexOf(d) < 0) docs.push(d); });
    }
    docs.forEach(function (doc) {
      var sameDoc = !c || doc === c.doc;
      all("button,a,span,div,input[type=button],input[type=submit]", doc).forEach(function (el) {
        if (!vis(el)) return;
        if (el.disabled || el.getAttribute("aria-disabled") === "true") return;
        // 外层 div/span 包着真正的按钮或输入框时跳过，只评估叶子控件
        if ((el.tagName === "DIV" || el.tagName === "SPAN") &&
            el.querySelector("button,a,input,textarea")) return;
        var t = norm(txt(el) || el.value);
        if (!t || t.length > 8) return;
        if (SUBMIT_BAN.test(t)) return;
        // 排除「回复(12)」「3条回复」「回复张三」这类非提交按钮
        if (/\d/.test(t)) return;
        var exactPrimary = SUBMIT_PRIMARY.indexOf(t) >= 0;
        var exactReply = (t === "回复");
        var hit = exactPrimary || exactReply;
        if (!hit) {
          for (var i = 0; i < SUBMIT_PRIMARY.length; i++) {
            if (t.indexOf(SUBMIT_PRIMARY[i]) >= 0) { hit = true; break; }
          }
        }
        if (!hit) return;

        var inForm = !!(scope.form && scope.form.contains(el));
        var inBox = !!(scope.box && scope.box.contains(el));
        var floorEl = el.closest ? el.closest(FLOOR_SEL) : null;
        var inOtherFloor = !!(floorEl && (!c || !floorEl.contains(c.el)));

        // 如果已经在评论楼层里（且输入框不在这个楼层里），绝不能把它当主提交按钮
        if (inOtherFloor && !inForm && !inBox) return;

        var s = 60 - t.length;
        if (exactPrimary) s += 28;
        else if (exactReply) s += 6;
        if (el.tagName === "BUTTON" || el.tagName === "INPUT") s += 22;
        else if (el.tagName === "A") s += 8;
        var cls = String(el.className || "");
        if (/replay-editor-btn|reply-editor-btn|publish-btn|submit-btn/i.test(cls)) s += 45;
        else if (/layui-btn|primary|submit|send/i.test(cls)) s += 22;
        if (sameDoc) s += 15;
        if (inForm) s += 65;
        else if (inBox) s += 55;
        if (inOtherFloor) s -= 90;

        if (c && sameDoc && cRect) {
          var a = el.getBoundingClientRect();
          // 提交按钮几乎总在输入框下方或右侧附近；远高于输入框顶部的通常是楼层回复或顶栏按钮
          if (a.bottom < cRect.top - 30 && !inForm && !inBox) {
            s -= 50;
          } else {
            var dy = Math.abs(a.top - cRect.bottom);
            var dx = Math.abs(a.left - cRect.left);
            var d = dy + dx * 0.4;
            if (d < 120) s += 35;
            else if (d < 260) s += 24;
            else if (d < 420) s += 12;
          }
        }
        if (s > bestScore) { bestScore = s; best = { el: el, text: t, score: s, inBox: inBox || inForm }; }
      });
    });
    return best;
  }

  function submit() {
    var b = submitBtn();
    if (!b) return { ok: false, msg: "找不到「发表」按钮" };
    try {
      b.el.scrollIntoView({ block: "center" });
      b.el.click();
      return { ok: true, text: b.text };
    } catch (e) {
      return { ok: false, msg: "点击失败: " + (e && e.message) };
    }
  }

  /* 诊断用：把关键候选原样吐出来，方便第一次实测时收窄选择器。 */
  function dump() {
    var c = composer();
    var b = submitBtn();
    var comps = [];
    frames().forEach(function (doc, di) {
      COMPOSER_SEL.forEach(function (s) {
        all(s, doc).forEach(function (el) {
          if (!vis(el)) return;
          comps.push({ frame: di, sel: s, tag: el.tagName,
                       cls: String(el.className || "").slice(0, 60),
                       ph: (el.getAttribute("placeholder") || "").slice(0, 40),
                       h: Math.round(el.getBoundingClientRect().height) });
        });
      });
    });
    return {
      url: location.href,
      title: document.title,
      // plausible=false 表示这页不像讨论页：没有输入框或者没有「发表」按钮
      plausible: !!(c && b),
      composer: c ? { sel: c.sel, score: c.score, hint: c.hint } : null,
      composerCount: comps.length,
      composers: comps.slice(0, 12),
      submit: b ? { text: b.text, score: b.score, tag: b.el.tagName,
                    cls: String(b.el.className || "").slice(0, 60) } : null,
      topic: topic(),
      cooldown: cooldown(),
      notice: notice(),
      frames: frames().length - 1
    };
  }

  window.__UC = {
    version: "1.2", composer: composer, topic: topic, cooldown: cooldown,
    notice: notice, setText: setText, submitBtn: submitBtn, submit: submit, dump: dump,
    hasComposer: function () { return !!composer(); }
  };
})();
