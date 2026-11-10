// UOOC auto-resume / auto-continue (injected into the page via CDP).
// Behavior is deliberately minimal per request: just resume when the video gets
// paused. 下一节/弹题/继续观看提示全部由 driver.py 用 TRUSTED (isTrusted=true)
// CDP 点击处理;这个脚本不再往下发点击请求(旧版 window.__UOOC 机制没人读取,已删)。
// No playbackRate change, no fast-forward, no quiz answering.
(function () {
  if (window.__UOOC_AP) return;
  window.__UOOC_AP = true;
  var L = function () { try { console.log.apply(console, ["[uooc]"].concat([].slice.call(arguments))); } catch (e) {} };
  L("injected into", location.href);

  var rnd = function (a, b) { return a + Math.random() * (b - a); };
  var wait = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };

  function vid() { return document.querySelector("video"); }

  async function resume(v) {
    if (!v) return;
    if (window.__UOOC_PAUSED) return;   // 用户手动暂停(driver),不要抢回来
    if (v.paused && !v.ended) {
      await wait(rnd(500, 1800)); // small human-like delay
      try { await v.play(); L("resumed"); } catch (e) { L("play() blocked:", e.message); }
    }
  }

  function bind(v) {
    if (!v || v.__uooc_bound) return;
    v.__uooc_bound = true;
    v.addEventListener("pause", function () { resume(v); });
    v.addEventListener("waiting", function () { setTimeout(function () { resume(v); }, 1500); });
    document.addEventListener("visibilitychange", function () { if (document.hidden) setTimeout(function () { resume(v); }, 1500); });
    window.addEventListener("blur", function () { setTimeout(function () { resume(v); }, 1500); });
    L("bound to video");
    resume(v);
  }

  // 优课作业/考试的 UEditor 会拦粘贴（beforepaste 把内容清空并提示
  // 「此任务不允许粘贴」）。把那个监听器摘掉，用户手动 Ctrl+V 就能用；
  // 答题助手自己填答案走 setContent，不受这条限制。
  function stripPaste(ed) {
    if (!ed) return;
    ["_listeners", "__allListeners"].forEach(function (k) {
      try {
        var ls = ed[k] && ed[k]["beforepaste"];
        if (ls && ls.length) {
          ed[k]["beforepaste"] = ls.filter(function (fn) {
            return !/不允许粘贴/.test(String(fn));
          });
        }
      } catch (e) {}
    });
  }
  function allowPaste(w) {
    try {
      var UE = w.UE;
      if (!UE || !UE.EventBase || !UE.EventBase.prototype) return;
      var proto = UE.EventBase.prototype;
      if (!proto.__uoocPastePatch) {
        var orig = proto.fireEvent;
        proto.fireEvent = function (type, args) {
          if (type === "beforepaste") {
            stripPaste(this);
            var saved = (args && typeof args === "object" && typeof args.html === "string")
              ? args.html : null;
            var r = orig.apply(this, arguments);
            if (saved !== null && args && !args.html) args.html = saved;
            return r;
          }
          return orig.apply(this, arguments);
        };
        proto.__uoocPastePatch = 1;
      }
      try { for (var k in UE.instants || {}) stripPaste(UE.instants[k]); } catch (e2) {}
    } catch (e) {}
  }
  function scanPaste() {
    allowPaste(window);
    try {
      for (var i = 0; i < window.frames.length; i++) {
        try { if (window.frames[i].UE) allowPaste(window.frames[i]); } catch (e) {}
      }
    } catch (e) {}
  }

  function scan() {
    var v = vid();
    if (v) bind(v);
    scanPaste();
  }
  scan();
  setInterval(scan, 2000);
})();
