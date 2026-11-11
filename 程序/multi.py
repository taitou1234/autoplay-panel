#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""双实例并行入口：一个实例 = 一个浏览器 + 一个看板 + 一个驱动，数据各一份。

    python3 multi.py --check     # 只看端口/目录，不启动（先跑这个）
    python3 multi.py             # 起 A、B 两个实例
    python3 multi.py --stop      # 一键全停（只停 multi.json 里记的进程组）
    python3 multi.py --panel     # 只起聚合页：http://127.0.0.1:8790/

三样东西必须分家，缺一样两个实例就会互相踩：
    · 调试端口  A=9222  B=9223      （AUTOPLAY_CDP_PORT）
    · 看板端口  A=8787  B=8788      （AUTOPLAY_PORT）
    · 数据目录  multi-data/A、/B    （AUTOPLAY_DATA_DIR）
    · 浏览器配置 multi-profile/A、/B（AUTOPLAY_PROFILE_DIR）

⚠ 同一个账号不要同时开两个实例刷同一家平台：平台侧看到的是两个会话同时在线，
这是最典型的异常特征。双实例的正当用法是「两个账号」或者「一家在刷、
另一家只是先登着备用」。

为什么要有这个文件：driver.py 的 ADP/_LOOP 是全局单例，serve.py 的数据文件
（progress/status/control.json）都在 app_dir() 里。所以双实例只能靠「进程隔离 +
环境变量分家」，不能在一个进程里起两套。
"""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sysplat  # noqa: E402

PANEL_PORT = 8790
STATE_PATH = os.path.join(sysplat.app_dir(), "multi.json")

# 窗口错开一点，两个浏览器不会完全叠在一起
INSTANCES = [
    {"key": "A", "cdp": 9222, "port": 8787, "platform": "uooc", "pos": "60,40"},
    {"key": "B", "cdp": 9223, "port": 8788, "platform": "chaoxing", "pos": "720,80"},
]

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _paths(it):
    base = sysplat.app_dir()
    return {
        "data": os.path.join(base, "multi-data", it["key"]),
        "profile": os.path.join(base, "multi-profile", it["key"]),
    }


def _env(it):
    p = _paths(it)
    env = dict(os.environ)
    env.update({
        "AUTOPLAY_CDP_PORT": str(it["cdp"]),
        "AUTOPLAY_PORT": str(it["port"]),
        "AUTOPLAY_DATA_DIR": p["data"],
        "AUTOPLAY_PROFILE_DIR": p["profile"],
        "AUTOPLAY_MULTI": "1",            # 关键：别去关另一个实例的浏览器
        "AUTOPLAY_PLATFORM": it["platform"],
        "AUTOPLAY_WINDOW_POS": it["pos"],
    })
    return env


def _port_busy(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except Exception:
        return False


def _panel_ok(port):
    try:
        with _OPENER.open("http://127.0.0.1:%d/status.json" % port, timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def _read_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_state(d):
    try:
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def check(verbose=True):
    """启动前自检：端口有没有被占、目录能不能写。返回 (ok, 说明行)。"""
    lines, ok = [], True
    for it in INSTANCES:
        p = _paths(it)
        for port, what in ((it["cdp"], "调试端口"), (it["port"], "看板端口")):
            busy = _port_busy(port)
            lines.append("%-3s %-6s %-5d %s" % (it["key"], what, port,
                                                "已被占用" if busy else "空闲"))
            if busy:
                ok = False
        for k in ("data", "profile"):
            d = p[k]
            try:
                os.makedirs(d, exist_ok=True)
                w = os.access(d, os.W_OK)
            except Exception:
                w = False
            lines.append("%-3s %-6s %s %s" % (it["key"], "数据目录" if k == "data"
                                              else "浏览器配置", d, "可写" if w else "不可写"))
            if not w:
                ok = False
        lines.append("%-3s 平台 %s  窗口位置 %s" % (it["key"], it["platform"], it["pos"]))
    if _port_busy(PANEL_PORT):
        lines.append("聚合页端口 %d 已被占用" % PANEL_PORT)
        ok = False
    else:
        lines.append("聚合页端口 %d 空闲" % PANEL_PORT)
    if verbose:
        print("\n".join(lines))
    return ok, lines


def start():
    ok, _ = check(verbose=False)
    if not ok:
        check(verbose=True)
        print("\n端口/目录没准备好，先解决上面标出的问题。")
        return 1
    state = _read_state()
    procs = state.get("instances") or {}
    started = []
    for it in INSTANCES:
        old = procs.get(it["key"]) or {}
        if old.get("pid") and _pid_alive(old["pid"]):
            print("%s 已经在跑（pid %s），跳过" % (it["key"], old["pid"]))
            started.append(old)
            continue
        log = open(os.path.join(sysplat.app_dir(), "multi-%s.log" % it["key"]),
                   "ab", buffering=0)
        kw = {}
        if os.name == "posix":
            kw["start_new_session"] = True
        else:
            kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen([sys.executable, os.path.join(HERE, "launcher.py"),
                                 "--platform", it["platform"]],
                                cwd=HERE, env=_env(it), stdout=log, stderr=log,
                                stdin=subprocess.DEVNULL, **kw)
        rec = {"key": it["key"], "pid": proc.pid, "cdp": it["cdp"], "port": it["port"],
               "platform": it["platform"], "started": time.strftime("%Y-%m-%d %H:%M:%S")}
        procs[it["key"]] = rec
        started.append(rec)
        print("%s 已启动：看板 %d / 调试 %d（pid %d）"
              % (it["key"], it["port"], it["cdp"], proc.pid))
    _write_state(dict(state, instances=procs))
    # 等两个看板都活（最长 40 秒）
    for _ in range(40):
        if all(_panel_ok(it["port"]) for it in INSTANCES):
            break
        time.sleep(1)
    for it in INSTANCES:
        print("%s 看板 %s  http://127.0.0.1:%d/"
              % (it["key"], "正常" if _panel_ok(it["port"]) else "还没起来", it["port"]))
    print("\n聚合页：python3 multi.py --panel  →  http://127.0.0.1:%d/" % PANEL_PORT)
    return 0


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def stop(quiet=False):
    """停掉 multi.json 里记的实例：先请整组进程退出，再确认端口空出来。"""
    state = _read_state()
    procs = state.get("instances") or {}
    done = []
    signalled = False
    for key, rec in procs.items():
        pid = rec.get("pid")
        if not pid or not _pid_alive(pid):
            done.append("%s 已经不在了" % key)
            continue
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            else:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True)
            done.append("%s 已发停止（pid %s）" % (key, pid))
            signalled = True
        except Exception as e:
            done.append("%s 停不掉：%s" % (key, str(e)[:60]))
    # 没给任何进程发过停止信号就直接收工：单实例看板（或别的软件）占着 8787
    # 跟双实例无关，不该在这里白等 15 秒再误报「端口还占着」。
    if not signalled:
        if not quiet:
            print("\n".join(done) or "没有在跑的双实例")
        return 0
    # 等端口释放
    for _ in range(15):
        if not any(_port_busy(it["port"]) for it in INSTANCES):
            break
        time.sleep(1)
    left = [it["key"] for it in INSTANCES if _port_busy(it["port"])]
    if not quiet:
        print("\n".join(done))
        print("端口%s" % ("都空出来了" if not left else "还占着：" + ",".join(left)))
    if not left:
        _write_state({"instances": {}})
    return 0 if not left else 1


# ---------------------------------------------------------------- 聚合页
_MULTI_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>挂机台 · 双实例</title>
<style>
*{box-sizing:border-box}
body{margin:0;padding:20px;background:#050608;color:#e6e7ea;
  font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
h1{margin:0 0 4px;font-size:17px;font-weight:600}
.sub{color:#5f6570;font-size:12px;margin-bottom:16px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr))}
.card{background:#111317;border:1px solid #262a33;border-radius:20px;padding:16px 18px}
.card h2{margin:0 0 2px;font-size:15px;font-weight:600}
.card .where{color:#5f6570;font-size:12px;margin-bottom:12px}
.kv{display:flex;justify-content:space-between;gap:10px;font-size:12.5px;
  padding:5px 0;border-top:1px solid #191c22}
.kv b{font-weight:500;color:#8b919c}
.kv span{font-variant-numeric:tabular-nums;text-align:right;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ok{color:#3fb950}.warn{color:#d29922}.err{color:#f85149}.dim{color:#5f6570}
a.open{display:inline-block;margin-top:12px;padding:8px 14px;border-radius:999px;
  background:#e6e7ea;color:#050608;text-decoration:none;font-size:12.5px;font-weight:600}
button.stop{margin-top:18px;padding:10px 18px;border-radius:999px;border:1px solid #f85149;
  background:transparent;color:#f85149;font-size:13px;font-family:inherit;cursor:pointer}
</style></head><body>
<h1>挂机台 · 双实例</h1>
<div class="sub">每个实例有自己的浏览器、看板和数据目录。同一个账号别同时刷同一家平台。</div>
<div class="grid" id="grid"></div>
<button class="stop" id="stop">一键全停</button>
<script>
const cards = __CARDS__;
const grid = document.getElementById('grid');
function row(b, v, cls){ return '<div class="kv"><b>'+b+'</b><span class="'+(cls||'')+'">'+v+'</span></div>'; }
function render(list){
  grid.innerHTML = list.map(c=>{
    const d = c.status || {};
    const on = c.alive;
    const st = !on ? ['没在跑','err'] : (d.alert ? ['被拦截','err']
             : (d.paused ? ['已暂停','warn'] : (d.running ? ['运行中','ok'] : ['待机','dim'])));
    const pct = (d.video && d.video.d ? Math.round((d.video.t||0)/d.video.d*100) : null);
    return '<div class="card"><h2>实例 '+c.key+' · '+(d.platform||c.platform)+'</h2>'
      + '<div class="where">看板 http://127.0.0.1:'+c.port+'/ · 调试口 '+c.cdp+'</div>'
      + row('状态', st[0], st[1])
      + row('课程', (d.course_name||'—'))
      + row('小节', (d.task_name||d.task||'—'))
      + row('进度', pct===null? '—' : pct+'%')
      + row('本次完成', ((d.session&&d.session.videos_done)||0)+' 节')
      + '<a class="open" href="http://127.0.0.1:'+c.port+'/" target="_blank">打开这个看板</a></div>';
  }).join('');
}
async function poll(){
  try{ const r = await fetch('/api/summary', {cache:'no-store'});
       const j = await r.json(); render(j.instances||[]); }catch(e){}
}
document.getElementById('stop').onclick = async ()=>{
  if(!confirm('两个实例都停掉？（浏览器会一起关）')) return;
  await fetch('/api/stop', {method:'POST'});
  setTimeout(poll, 1200);
};
render(cards); setInterval(poll, 3000);
</script></body></html>
"""


def _status_of(port):
    try:
        with _OPENER.open("http://127.0.0.1:%d/status.json" % port, timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def summary():
    out = []
    for it in INSTANCES:
        d = _status_of(it["port"])
        out.append({"key": it["key"], "port": it["port"], "cdp": it["cdp"],
                    "platform": it["platform"], "alive": d is not None,
                    "status": d or {}})
    return out


def panel():
    import http.server
    import socketserver
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, body, ctype="text/html; charset=utf-8", code=200):
            b = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/api/summary"):
                return self._send(json.dumps({"instances": summary()}, ensure_ascii=False),
                                  "application/json; charset=utf-8")
            if self.path in ("/", "/index.html"):
                cards = json.dumps(summary(), ensure_ascii=False)
                # 用占位替换而不是 % 格式化：页里有 100% 这种字面量会被当格式符
                return self._send(_MULTI_HTML.replace("__CARDS__", cards))
            return self._send("not found", "text/plain; charset=utf-8", 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            if self.path == "/api/stop":
                # 别在请求线程里等 15 秒
                threading.Thread(target=stop, kwargs={"quiet": True}, daemon=True).start()
                return self._send(json.dumps({"ok": True, "msg": "正在停"}) ,
                                  "application/json; charset=utf-8")
            return self._send("not found", "text/plain; charset=utf-8", 404)

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", PANEL_PORT), H)
    srv.daemon_threads = True
    print("聚合页：http://127.0.0.1:%d/   （Ctrl+C 退出，不会停实例）" % PANEL_PORT)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if "--check" in args:
        ok, _ = check()
        return 0 if ok else 1
    if "--stop" in args:
        return stop()
    if "--panel" in args:
        return panel()
    return start()


if __name__ == "__main__":
    sys.exit(main() or 0)
