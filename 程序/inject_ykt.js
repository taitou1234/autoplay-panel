(function(){
  if (window.__YKT_AP_INJECTED) return;
  window.__YKT_AP_INJECTED = true;

  // 防止切后台后雨课堂暂停计算 PPT 阅读时长或视频播放
  try {
    Object.defineProperty(document, 'hidden', { get: function(){ return false; }, configurable: true });
    Object.defineProperty(document, 'webkitHidden', { get: function(){ return false; }, configurable: true });
    Object.defineProperty(document, 'visibilityState', { get: function(){ return 'visible'; }, configurable: true });
  } catch (e) {}

  try {
    var origDocAdd = Document.prototype.addEventListener;
    Document.prototype.addEventListener = function(type, listener, opts){
      if (type === 'visibilitychange' || type === 'webkitvisibilitychange') return;
      return origDocAdd.call(this, type, listener, opts);
    };
    var origWinAdd = Window.prototype.addEventListener;
    Window.prototype.addEventListener = function(type, listener, opts){
      if (type === 'blur' || type === 'visibilitychange') return;
      return origWinAdd.call(this, type, listener, opts);
    };
  } catch (e) {}

  // 自动静音保活页面内可能存在的视频元素
  function keepVideoAlive(){
    try {
      var vs = document.querySelectorAll('video');
      for (var i = 0; i < vs.length; i++) {
        if (!vs[i].muted) vs[i].muted = true;
      }
    } catch (e) {}
  }
  keepVideoAlive();
  setInterval(keepVideoAlive, 3000);
})();
