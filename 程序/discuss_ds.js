/* DeepSeek 网页版适配层（window.__UCDS）。
 *
 * 目标：把一段文字塞进对话框、按发送、再把最后一条回答读回来。
 * 不依赖固定 hash 类名（DeepSeek 用 CSS Modules，类名每次构建都变），
 * 只依赖语义特征：textarea / contenteditable / .ds-markdown / aria-label。
 *
 * 实测环境：chat.deepseek.com（需已登录）。DOM 若改版，跑
 * `python3 discuss.py --dump-ds` 重新校准。
 */
(function () {
  if (window.__UCDS && window.__UCDS.version === "1.0") return;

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

  /* 输入框：DeepSeek 是 textarea#chat-input。备用 contenteditable（部分灰度版本用它）。 */
  function inputEl() {
    var cands = [
      "#chat-input",
      "textarea[placeholder]",
      "textarea",
      "[contenteditable='true']",
      ".ProseMirror"
    ];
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

  /* 写文字。React 受控 textarea 必须走原生 setter + input 事件；
     ProseMirror 必须走 execCommand，否则内部 doc 不同步、按发送是空的。 */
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

  /* 发送按钮：优先语义属性，再退化成「输入框右侧、含 svg、不是禁用态」的那个。
     只认按钮形态，不认「深度思考 / 联网搜索」这类开关（它们也是按钮）。 */
  function sendBtn() {
    var el = inputEl();
    var byLabel = all("[aria-label],[title],[data-testid]").filter(function (b) {
      if (!vis(b)) return false;
      var s = (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "") +
              " " + (b.getAttribute("data-testid") || "");
      return /发送|send/i.test(s) && !/停止|stop/i.test(s);
    });
    if (byLabel.length) return byLabel[0];
    if (!el) return null;
    var box = el.closest("div") ? el : el;
    var ir = el.getBoundingClientRect();
    var best = null, bd = 1e9;
    all("button,div[role='button'],span[role='button']").forEach(function (b) {
      if (!vis(b) || b.disabled || b.getAttribute("aria-disabled") === "true") return;
      if (!b.querySelector("svg")) return;
      if (el.contains(b) || b.contains(el)) return;
      var r = b.getBoundingClientRect();
      if (r.width > 56 || r.height > 56) return;          // 大按钮是功能开关
      var d = Math.hypot(r.left - ir.right, r.top - ir.bottom) + Math.abs(r.bottom - ir.bottom);
      if (d < bd) { bd = d; best = b; }
    });
    return bd < 260 ? best : null;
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

  /* 回答列表：.ds-markdown 是 DeepSeek 渲染 markdown 的稳定类名。 */
  function answers() {
    var nodes = all(".ds-markdown").filter(vis);
    if (!nodes.length) {
      nodes = all("[class*='markdown']").filter(function (e) {
        return vis(e) && txt(e).length > 0 && !e.querySelector("[class*='markdown']");
      });
    }
    return nodes;
  }

  function streaming() {
    if (all("[aria-label],[title]" ).some(function (b) {
      var s = (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "");
      return vis(b) && /停止生成|停止输出|stop generating/i.test(s);
    })) return true;
    return all("[class*='loading'],[class*='typing'],[class*='blink']").some(vis);
  }

  /* 最后一次会话快照：最后一条回答 + 是否仍在生成 + 用户气泡数。
     用户气泡数用来确认「我这条真的发出去了」（发出前计数应 +1）。 */
  function last() {
    var a = answers();
    var el = a.length ? a[a.length - 1] : null;
    var t = el ? (el.innerText || "").trim() : "";
    var users = all("[class*='fbb737a4'],[class*='user'],div[class*='message']").length; // 兜底计数
    return {
      ok: true, count: a.length, text: t, len: t.length,
      streaming: streaming(), users: users,
      inputEmpty: (function () {
        var i = inputEl();
        return i ? !txt(i) : null;
      })()
    };
  }

  function dump() {
    var el = inputEl();
    var b = sendBtn();
    return {
      url: location.href, title: document.title,
      input: el ? { tag: el.tagName, id: el.id, cls: String(el.className || "").slice(0, 50) } : null,
      send: b ? { tag: b.tagName, label: (b.getAttribute("aria-label") || b.getAttribute("title") || "").slice(0, 30),
                  cls: String(b.className || "").slice(0, 50) } : null,
      answers: answers().length,
      lastLen: (last().text || "").length,
      streaming: streaming(),
      loginHint: /登录|扫码|sign in|log in/i.test(document.body ? document.body.innerText.slice(0, 400) : "")
    };
  }

  window.__UCDS = { version: "1.0", inputEl: inputEl, setText: setText, send: send,
                    sendBtn: sendBtn, last: last, answers: answers,
                    streaming: streaming, dump: dump };
})();
