// 学习通（chaoxing）页面内常驻脚本。
// 由 driver.py 注入到所有 execution context（顶层 + 每层 iframe），所以每个 window 里都会跑一遍。
// 职责：① 屏蔽失焦/切屏类监听（学习通靠这个判挂机）② 被暂停就自己续播 ③ 上报心跳。
(function () {
  if (window.__CX_AP) return;
  window.__CX_AP = true;

  var L = function () {
    try { console.log.apply(console, ["[cx]"].concat([].slice.call(arguments))); } catch (e) {}
  };
  L("injected:", location.href.slice(0, 120));

  // ---------- 1) 屏蔽"离开页面/切屏"类事件监听 ----------
  var BLOCK = { mouseout: 1, mouseleave: 1, blur: 1, visibilitychange: 1, pagehide: 1, freeze: 1 };
  function hook(target) {
    try {
      var orig = target.addEventListener;
      if (!orig || orig.__cx_hooked) return;
      var wrapped = function (type, listener, options) {
        if (BLOCK[type] && !(options && options.__cx_allow)) {
          L("blocked listener:", type);
          return;
        }
        return orig.call(this, type, listener, options);
      };
      wrapped.__cx_hooked = true;
      target.addEventListener = wrapped;
    } catch (e) {}
  }
  hook(window);
  hook(document);

  // ---------- 2) 伪装可见 / 有焦点 ----------
  // 注意 configurable:false：学习通自己的播放器脚本也会 defineProperty 这些东西，
  // 以前是可配置的，被它后改一次我们的伪装就失效了（页面以为你在别的标签页 → 暂停）。
  try {
    Object.defineProperty(document, "hidden", { get: function () { return false; }, configurable: false });
  } catch (e) {}
  try {
    Object.defineProperty(document, "visibilityState", { get: function () { return "visible"; }, configurable: false });
  } catch (e) {}
  try {
    document.hasFocus = function () { return true; };
    window.onblur = null;
  } catch (e) {}
  // 每 2 秒补一次：页面能改挂上去的 hasFocus，改不了已定义成不可配置的 hidden/visibilityState
  setInterval(function () {
    try { if (!document.hasFocus || !document.hasFocus()) document.hasFocus = function () { return true; }; } catch (e) {}
    try { if (document.hidden !== false) { /* 被覆盖成不可改写了，只能靠驱动侧续播 */ } } catch (e) {}
  }, 2000);

  // ---------- 2.6) 记录"谁把视频暂停了" ----------
  // 学习通的播放器会隔二三十秒自己 pause 一次，驱动只能不停把它续上。
  // 光看 paused=true 查不出是谁干的，这里把 pause() 的调用栈记下来，
  // 驱动读过去写进日志（只存最近一次，超 15 秒就不认，防止旧记录误导）。
  try {
    var _op = HTMLMediaElement.prototype.pause;
    if (_op && !_op.__cx_hooked_pause) {
      var _wp = function () {
        try {
          var st = (new Error()).stack || '';
          var lines = String(st).split('\n').slice(1, 5).join(' <- ');
          window.__CX_LASTPAUSE = { t: Date.now(), s: lines.replace(/\s+/g, ' ').slice(0, 300) };
        } catch (e) {}
        return _op.apply(this, arguments);
      };
      _wp.__cx_hooked_pause = true;
      HTMLMediaElement.prototype.pause = _wp;
    }
  } catch (e) {}

  // ---------- 2.5) 干掉 video 的 crossorigin ----------
  // 学习通的播放器给 <video> 写了 crossorigin="anonymous"，这会让浏览器按 CORS 模式取流并发
  // OPTIONS 预检；而 CDN（s2.cldisk.com）对 OPTIONS 直接返回 403 HTML，于是视频永远
  // readyState=0 / duration=NaN（静默失败）。去掉这个属性就退回普通取流，206 正常播放。
  function stripCors(v) {
    try {
      if (!v || !v.removeAttribute) return;
      if (v.hasAttribute && v.hasAttribute("crossorigin")) v.removeAttribute("crossorigin");
      if (v.crossOrigin) { try { v.crossOrigin = null; } catch (e) {} }
    } catch (e) {}
  }
  // 只在“卡住”时才剥：readyState=0 且 duration 仍是 NaN 超过 8 秒。
  // 正常网络下学习通自己能播，不必动它（GitHub 上的成熟脚本也从不碰 crossorigin）。
  function scanMedia(force) {
    var list = document.querySelectorAll("video, audio");
    for (var i = 0; i < list.length; i++) {
      var v = list[i];
      if (force) { stripCors(v); continue; }
      // 带着暂停标记的（window.__CX_HOLD / data-cx-hold）绝不准给视频 load()/play()：
      // load() 会把进度清掉，暂停就形同虚设（诊断为暂停被脚本重置，2026-10-24 修复）
      if (window.__CX_HOLD || (v.getAttribute && v.getAttribute("data-cx-hold") === "1")) continue;
      if (!v.__cxStuckSince) v.__cxStuckSince = Date.now();
      var stuck = v.readyState === 0 && isNaN(v.duration);
      if (!stuck) { v.__cxStuckSince = Date.now(); continue; }
      if (Date.now() - v.__cxStuckSince > 8000) {
        if (!v.__cxStripped) {
          v.__cxStripped = Date.now();
          stripCors(v);
          // 只 load() 把流接通，不替它 play()：一页挂多个任务点视频时，
          // 这里一自动播就变成"N 个视频同时播"→ 平台风控立刻甩 9010（2026-10-26）。
          // 加载好之后是暂停状态，由驱动来点播（驱动只点选中的那一个）。
          try { v.load(); } catch (e) {}
        }
      }
    }
  }
  setInterval(function () { scanMedia(false); }, 2000);
  try {
    var origSet = Element.prototype.setAttribute;
    Element.prototype.setAttribute = function (name, value) {
      if (String(name).toLowerCase() === "crossorigin" &&
          (this.tagName === "VIDEO" || this.tagName === "AUDIO")) return;
      return origSet.call(this, name, value);
    };
  } catch (e) {}
  try {
    // 注意回调签名：MutationObserver 喂进来的是变更记录数组；scanMedia 要的是布尔。
    // 以前直接把记录数组当 force 用——页面一动就批量剥 CORS，正当的 CDN 取流也被搅。
    // 500ms 节流：播放器进度条每秒都在改 DOM，不设门闩会跟着狂跑 scanMedia
    // （2026-12-13 效率审查 P1-5）。
    var _moTimer = 0;
    new MutationObserver(function () {
      if (_moTimer) return;
      _moTimer = setTimeout(function () { _moTimer = 0; scanMedia(false); }, 500);
    }).observe(document.documentElement || document, {
      childList: true, subtree: true, attributes: true, attributeFilter: ["crossorigin"]
    });
    scanMedia();
  } catch (e) {}

  // ---------- 3) 被暂停自动续播 ----------
  function vid() {
    // 音频任务点没有 <video>，用同一套暂停/续播逻辑。学习通有的节整节只有音频。
    return document.querySelector("#video_html5_api")
        || document.querySelector("video.vjs-tech")
        || document.querySelector("video")
        || document.querySelector("audio");
  }

  function safePlay(v) {
    if (!v) return;
    if (window.__CX_HOLD) return;                 // 用户手动暂停
    if (v.getAttribute && v.getAttribute("data-cx-hold") === "1") return; // 同上（跨窗口可见的标记）
    try {
      var p = v.play();
      if (p && p.catch) {
        p.catch(function () {
          // 被浏览器拦（无用户手势）→ 静音再试一次
          try { v.muted = true; v.play().catch(function () {}); } catch (e) {}
        });
      }
    } catch (e) {}
  }

  var lastV = null;
  function bind(v) {
    if (!v || v === lastV) return;
    lastV = v;
    // 最近 60 秒内"暂停了几次"。正常时平台几十秒才停一次，退避永远不触发；
    // 一旦变成拉锯（几秒一停），间隔立刻拉长，把抢播风暴掐掉。
    // 拉锯＝我们 200ms 抢回、平台又按住、再抢回……这正是 9010 验证码的诱因（2026-10-26）。
    var cxPauseTimes = [];
    v.addEventListener("pause", function () {
      // 记一笔当时的环境：如果这里没记到 pause() 调用栈，说明是浏览器/页面别处暂停的，
      // 顺便带上可见性/焦点状态，驱动写进日志就能一眼看出是不是"被当成切走了"。
      try {
        var lp = window.__CX_LASTPAUSE;
        if (!lp || Date.now() - lp.t > 1200) {
          window.__CX_LASTPAUSE = {
            t: Date.now(),
            s: "无 pause() 调用 · hidden=" + document.hidden + " · vis=" + document.visibilityState +
               " · focus=" + (document.hasFocus ? document.hasFocus() : "?") +
               " · hold=" + (window.__CX_HOLD ? 1 : 0)
          };
        }
      } catch (e) {}
      if (window.__CX_HOLD) return;
      if (v.getAttribute && v.getAttribute("data-cx-hold") === "1") return;
      cxPauseTimes.push(Date.now());
      while (cxPauseTimes.length && Date.now() - cxPauseTimes[0] > 60000) cxPauseTimes.shift();
      var cxN = cxPauseTimes.length;
      if (cxN <= 2) {
        // 保持原节奏：200ms 先抢一次，1.5 秒再兜一次
        setTimeout(function () { if (!v.ended && v.paused) safePlay(v); }, 200);
        setTimeout(function () { if (!v.ended && v.paused) safePlay(v); }, 1500);
      } else {
        // 一分钟内停了 3+ 次：那不是浏览器打断，是有人不打算让它播。
        // 拉 15 秒（≤5 次）或 60 秒（更多）再试，拉锯变成稀疏试探，风控就不会炸。
        var cxDelay = cxN <= 5 ? 15000 : 60000;
        setTimeout(function () { if (!v.ended && v.paused) safePlay(v); }, cxDelay);
      }
    }, true);
    // 倍速只服从驱动下发的 window.__CX_RATE（谁也没交代就别自己定）。
    // 以前这里写的是 `window.__CX_RATE || 2`，而全项目没人给这个变量赋值 ——
    // 于是看板里选 1.5 / 1.0 全被这里按回 2 倍，设置等于不存在
    // （诊断为注入脚本覆盖用户倍速，2026-10-25 修复）。
    v.addEventListener("ratechange", function () {
      var want = window.__CX_RATE;
      if (typeof want !== "number" || !(want > 0)) return;
      if (Math.abs((v.playbackRate || 1) - want) > 0.01) {
        try { v.playbackRate = want; } catch (e) {}
      }
    });
    v.muted = true;
    var _r0 = window.__CX_RATE;
    if (typeof _r0 === "number" && _r0 > 0) {
      try { v.playbackRate = _r0; } catch (e) {}
    }
    safePlay(v);
    L("video bound");
  }

  setInterval(function () {
    var v = vid();
    if (v) bind(v);
  }, 1500);

  // ---------- 4) 学习通自己的静音/挂机弹窗：能点就点掉 ----------
  // 先用零布局开销的 childElementCount / textContent 粗筛，只有文本命中弹窗
  // 按钮的那 0~1 个元素才读 offsetParent（会强制同步 Layout）。以前一上来就对
  // 几千个节点读 offsetParent + innerText，每 8 秒全页抖一次（P1-5）。
  setInterval(function () {
    try {
      var keys = ["继续学习", "继续观看", "我知道了", "知道了"];
      var els = document.querySelectorAll("a,button,span,div");
      for (var i = 0; i < els.length; i++) {
        var e = els[i];
        if (e.childElementCount > 2) continue;
        if (e.querySelector && e.querySelector("a,button")) continue;
        var t = (e.textContent || "").trim();
        if (!t || t.length > 6 || keys.indexOf(t) < 0) continue;
        if (e.offsetParent === null) continue;
        e.click();
        break;
      }
    } catch (e) {}
  }, 8000);

  window.__CX = { want: "", info: "" };
})();
