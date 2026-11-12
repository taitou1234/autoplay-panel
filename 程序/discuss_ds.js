/* DeepSeek 网页版适配层（window.__UCDS）v2。
 *
 * v2 只为一件事：**把「这一轮的回答」稳定读出来**。
 * v1 的做法是每轮取「最后一条 .ds-markdown」，两个坑：
 *   ① 发送后新容器还没插进 DOM → 读到的是上一轮的答案；
 *   ② 回答里混着「思考过程」折叠区 → 拿到一堆推理，正文反而不全。
 *
 * v2 用「发送前打指纹」解决 ①：mark() 记下当前最后一条的指纹，
 * 之后 read(mark) 只有指纹变了才算「新回答出现」。
 * 用「按块提取 + 剔除思考区」解决 ②。
 *
 * 不依赖固定 hash 类名（DeepSeek 用 CSS Modules，类名每次构建都变），
 * 只依赖语义特征：textarea / contenteditable / .ds-markdown / aria-label。
 */
(function () {
  if (window.__UCDS && window.__UCDS.version === "2.1") return;

  function vis(e) {
    if (!e) return false;
    if (e.offsetParent === null && getComputedStyle(e).position !== "fixed") return false;
    var r = e.getBoundingClientRect();
    return r.width > 8 && r.height > 8;
  }
  function txt(e) { return ((e && (e.innerText || e.value || e.textContent)) || "").trim(); }
  function all(sel, root) {
    try { return [].slice.call((root || document).querySelectorAll(sel)); } catch (e) { return []; }
  }

  /* ---------- 输入框 ---------- */
  function inputEl() {
    var cands = ["#chat-input", "textarea[placeholder]", "textarea",
                 "[contenteditable='true']", ".ProseMirror"];
    for (var i = 0; i < cands.length; i++) {
      var els = all(cands[i]).filter(function (e) {
        return vis(e) && !e.disabled && !e.readOnly;
      });
      if (els.length) {
        // 多个时取最靠下、最宽的那个（输入框永远在底部通栏）
        els.sort(function (a, b) {
          var ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
          return (rb.width * (rb.top / Math.max(1, innerHeight))) -
                 (ra.width * (ra.top / Math.max(1, innerHeight)));
        });
        return els[0];
      }
    }
    return null;
  }

  /* ---------- 写入（React 受控 = 原生 setter；富文本 = execCommand） ---------- */
  function setText(t) {
    var el = inputEl();
    if (!el) return { ok: false, msg: "找不到 DeepSeek 输入框（是不是没登录/页面没加载完）" };
    try {
      el.focus();
      if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
        var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto, "value").set.call(el, t);
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return { ok: true, method: "value-setter", len: el.value.length };
      }
      var doc = el.ownerDocument;
      el.innerHTML = "";
      var r = doc.createRange();
      r.selectNodeContents(el);
      r.collapse(false);
      var s = doc.getSelection();
      s.removeAllRanges();
      s.addRange(r);
      var okc = false;
      try { okc = doc.execCommand("insertText", false, t); } catch (e) {}
      if (!okc || !txt(el)) {
        el.textContent = t;
        el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: t }));
      }
      return { ok: true, method: okc ? "execCommand" : "textContent", len: txt(el).length };
    } catch (e) {
      return { ok: false, msg: "写入失败: " + (e && e.message) };
    }
  }

  /* ---------- 发送按钮 ---------- */
  function sendBtn() {
    var byLabel = all("[aria-label],[title],[data-testid]").filter(function (b) {
      if (!vis(b)) return false;
      var s = (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "") +
              " " + (b.getAttribute("data-testid") || "");
      return /发送|send/i.test(s) && !/停止|stop/i.test(s);
    });
    if (byLabel.length) return byLabel[0];
    var el = inputEl();
    if (!el) return null;
    var ir = el.getBoundingClientRect();
    var best = null, bd = 1e9, primary = null;
    all("button,div[role='button'],span[role='button']").forEach(function (b) {
      if (!vis(b) || b.disabled || b.getAttribute("aria-disabled") === "true") return;
      if (!b.querySelector("svg")) return;
      if (el.contains(b) || b.contains(el)) return;
      var r = b.getBoundingClientRect();
      if (r.width > 56 || r.height > 56) return;          // 大按钮是功能开关
      var d = Math.hypot(r.left - ir.right, r.top - ir.bottom) + Math.abs(r.bottom - ir.bottom);
      // 实测（2026-11-10）：真实发送按钮没有 aria-label，只有
      // ds-button--primary / --filled / --circle 这几个类名。按类名优先，
      // 比纯几何位置稳（旁边还有"深度思考""联网搜索"两个同尺寸开关）。
      if (d < 260 && /ds-button--primary|ds-button--filled/.test(String(b.className || ""))) {
        if (!primary) primary = b;
      }
      if (d < bd) { bd = d; best = b; }
    });
    return primary || (bd < 260 ? best : null);
  }

  function send() {
    var b = sendBtn();
    if (b) {
      try { b.click(); return { ok: true, how: "button" }; } catch (e) {}
    }
    // 兜底：回车。DeepSeek 的 Enter 就是发送（Shift+Enter 换行）。
    var el = inputEl();
    if (!el) return { ok: false, msg: "找不到输入框，没法发送" };
    el.focus();
    ["keydown", "keypress", "keyup"].forEach(function (t) {
      el.dispatchEvent(new KeyboardEvent(t, { key: "Enter", code: "Enter", keyCode: 13,
        which: 13, bubbles: true, cancelable: true }));
    });
    return { ok: true, how: "enter" };
  }

  /* ---------- 回答容器 ---------- */
  /* 实测（2026-11-10，Edge 157 + chat.deepseek.com）：
     「思考过程」和「正文回答」用的是**同一个** .ds-markdown 类，
     区别只在父级 —— 思考过程挂在 .ds-think-content 里，正文挂在
     .ds-message > .ds-assistant-message-main-content 里。
     所以必须按祖先排除，只靠类名会把思考过程当答案（而且它常常比答案长得多，
     一旦取到就是一大段「我们需要回答中文…」的推理废话）。 */
  function isThink(el) {
    try { return !!el.closest("[class*='think']"); } catch (e) { return false; }
  }

  function answers() {
    var nodes = all(".ds-markdown").filter(function (e) {
      return vis(e) && !isThink(e);
    });
    if (!nodes.length) {
      nodes = all("[class*='markdown']").filter(function (e) {
        return vis(e) && txt(e).length > 0 && !isThink(e) &&
               !e.querySelector("[class*='markdown']");
      });
    }
    return nodes;
  }

  /* 指纹：长度 + 首尾各 16 字。只比长度会漏掉「长度一样但内容换了」的情况
     （重新生成时很常见）；只比文本又太长，每次轮询传几百 KB 不划算。 */
  function sig(el) {
    if (!el) return "";
    var t = (el.innerText || "").replace(/\s+/g, " ").trim();
    return t.length + "|" + t.slice(0, 16) + "|" + t.slice(-16);
  }

  /* ---------- 生成中 / 完成信号 ---------- */
  function streaming() {
    if (all("[aria-label],[title]").some(function (b) {
      var s = (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "");
      return vis(b) && /停止生成|停止输出|stop generating/i.test(s);
    })) return true;
    /* 2026-11-12 晚：原来是在整个 document 里找 loading/typing/blink。
       虚拟列表里历史消息的光标/骨架元素也会命中，于是「永远在生成」，
       Python 侧只能干等 150 秒超时（日志：超时，只拿到 362 字）。
       收紧到「最后一条消息」的内部 —— 那才是这一轮真正在写的东西。 */
    var a = answers();
    var last = a.length ? a[a.length - 1] : null;
    var scope = document.body;
    try {
      if (last) scope = last.closest("[class*='message']") || last.parentElement || last;
    } catch (e) {}
    return all("[class*='loading'],[class*='typing'],[class*='blink']", scope).some(vis);
  }

  /* 操作条（复制 / 重新生成 / 点赞）只在生成结束后渲染 —— 比「文本没变」更早
     也更准的一个完成信号，但不同版本可能没有，所以只当加分项不当硬条件。 */
  function opsBar() {
    return all("[aria-label],[title]").some(function (b) {
      if (!vis(b)) return false;
      var s = (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "");
      return /复制|重新生成|regenerate|copy/i.test(s);
    });
  }

  /* ---------- 结构化提取 ---------- */
  var THINK_SEL = "[class*='think'],[class*='reason'],[class*='thinking']," +
                  "[class*='ds-icon'],[class*='toolbar'],[class*='feedback']";

  function langOf(pre) {
    var c = pre.querySelector("code");
    var k = (c && c.className) || "";
    var m = String(k).match(/language-([\w+#-]+)/i);
    return m ? m[1] : "";
  }

  function extract(el) {
    var empty = { text: "", blocks: [], code: [], tableRows: 0, think: false };
    if (!el || isThink(el)) return empty;
    var clone;
    try { clone = el.cloneNode(true); } catch (e) { return empty; }
    // 思考过程 / 工具条不是正文，整块摘掉。它们常常就是最难分的部分：
    // 不摘的话「我们先分析一下题目…」会被当成回复粘进讨论区。
    var think = false;
    all(THINK_SEL, clone).forEach(function (n) {
      if (n.parentNode) {
        if (String(n.className || "").indexOf("think") >= 0 ||
            String(n.className || "").indexOf("reason") >= 0) think = true;
        n.parentNode.removeChild(n);
      }
    });
    var blocks = [], code = [], tableRows = 0;
    var nodes = all("p,h1,h2,h3,h4,h5,h6,li,pre,blockquote,table", clone);
    nodes.forEach(function (n) {
      if (n.closest && n.closest("pre") && n.tagName !== "PRE") return;   // 代码块内部不拆
      if (n.tagName === "PRE") {
        var ct = (n.innerText || "").trim();
        if (ct) {
          var lang = langOf(n);
          code.push({ lang: lang, text: ct });
          blocks.push({ type: "code", lang: lang, text: ct });
        }
        return;
      }
      if (n.tagName === "TABLE") {
        var rows = all("tr", n).map(function (tr) {
          return all("th,td", tr).map(function (c) { return txt(c); });
        }).filter(function (r) { return r.some(function (c) { return c; }); });
        if (rows.length) {
          tableRows += rows.length;
          blocks.push({ type: "table", rows: rows,
                        text: rows.map(function (r) { return r.join(" | "); }).join("\n") });
        }
        return;
      }
      var t = (n.innerText || "").trim();
      if (!t) return;
      var type = /^H\d$/.test(n.tagName) ? "h"
               : n.tagName === "LI" ? "li"
               : n.tagName === "BLOCKQUOTE" ? "quote" : "p";
      blocks.push({ type: type, text: t });
    });
    // 没有 <p> 之类的结构（纯文本节点渲染）时退回整段
    if (!blocks.length) {
      var whole = (clone.innerText || "").trim();
      if (whole) blocks.push({ type: "p", text: whole });
    }
    return {
      text: blocks.map(function (b) { return b.text; }).join("\n"),
      blocks: blocks, code: code, tableRows: tableRows, think: think
    };
  }

  /* ---------- 核心：打指纹 / 按指纹读 ---------- */
  function mark() {
    var a = answers();
    var el = a.length ? a[a.length - 1] : null;
    return { count: a.length, sig: sig(el), len: el ? ((el.innerText || "").length) : 0,
             ts: Date.now() };
  }

  /* 读「发送之后新出现的那条」。found=false 表示新回答还没插进 DOM，
     Python 侧这时不该做任何完成判定 —— 否则必读上一条。

     两条判据缺一不可：
       · 容器数量变多（正常情况：新一轮会新增一个 .ds-markdown）
       · 或者最后一条的指纹变了（「重新生成」会复用同一个容器）
     只比指纹会有死循环：连着问两个同样的问题、答案又是一样的文字时，
     指纹一模一样，程序会一直以为「新的还没来」，等到超时。 */
  function read(m) {
    var a = answers();
    var el = a.length ? a[a.length - 1] : null;
    var s = sig(el);
    var grew = !!m && typeof m.count === "number" && a.length > m.count;
    var found = !!el && (!m || !m.sig || s !== m.sig || grew);
    var ex = found ? extract(el) : { text: "", blocks: [], code: [], tableRows: 0, think: false };
    return {
      found: found, count: a.length, sig: s,
      text: ex.text, len: (ex.text || "").length,
      blocks: ex.blocks, code: ex.code, tableRows: ex.tableRows, think: ex.think,
      rawLen: el ? ((el.innerText || "").length) : 0,
      streaming: streaming(), opsBar: opsBar()
    };
  }

  /* 兼容老接口：最后一条快照 */
  function last() {
    var a = answers();
    var el = a.length ? a[a.length - 1] : null;
    var ex = extract(el);
    return { ok: true, count: a.length, text: ex.text, len: (ex.text || "").length,
             streaming: streaming(), opsBar: opsBar(),
             inputEmpty: (function () { var i = inputEl(); return i ? !txt(i) : null; })() };
  }

  /* ---------- 风险 / 登录探测 ---------- */
  /* 命中任何一条都要立刻停手，不要重试 —— 继续点只会让账号更难看。
     这几句是 DeepSeek 免费额度用完、触发限流、要人机验证时的页面提示。 */
  var RISK_RE = /请求过于频繁|操作太频繁|达到(今日|本日)?(使用|提问)?上限|额度已(用完|耗尽)|人机验证|拖动滑块|安全验证|请稍后再试|服务繁忙|系统繁忙/;

  function risk() {
    var b = "";
    try { b = (document.body && document.body.innerText || "").slice(-1200); } catch (e) {}
    var m = b.match(RISK_RE);
    return { hit: !!m, word: m ? m[0] : "",
             login: /扫码登录|手机号登录|验证码登录|请先登录|登录后继续/.test(
               (document.body && document.body.innerText || "").slice(0, 600)) };
  }

  function dump() {
    var el = inputEl();
    var b = sendBtn();
    var m = mark();
    return {
      url: location.href, title: document.title,
      input: el ? { tag: el.tagName, id: el.id, cls: String(el.className || "").slice(0, 50) } : null,
      send: b ? { tag: b.tagName, label: (b.getAttribute("aria-label") || b.getAttribute("title") || "").slice(0, 30),
                  cls: String(b.className || "").slice(0, 50) } : null,
      answers: m.count, lastSig: m.sig, lastLen: m.len,
      streaming: streaming(), opsBar: opsBar(), risk: risk()
    };
  }

  window.__UCDS = {
    version: "2.1", inputEl: inputEl, setText: setText, send: send, sendBtn: sendBtn,
    answers: answers, sig: sig, mark: mark, read: read, extract: extract,
    last: last, streaming: streaming, opsBar: opsBar, risk: risk, dump: dump
  };
})();
