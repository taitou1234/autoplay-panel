#!/usr/bin/env python3
"""本地看板服务：index.html + status/tasks/control + driver.log。

只监听 127.0.0.1。跨平台（macOS / Windows），也支持 PyInstaller 打包后运行。
"""
import http.server
import json
import os
import socket
import socketserver
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402

sysplat.fix_console()

APP_DIR = sysplat.app_dir()      # 可写目录（json / log / pid）
RES_DIR = sysplat.res_dir()      # 只读资源（index.html / ui/）
CONTROL_PATH = os.path.join(APP_DIR, "control.json")
PID_PATH = os.path.join(APP_DIR, "driver.pid")
STATUS_PATH = os.path.join(APP_DIR, "status.json")   # 复活续接要从这读上次平台
try:                  # 版本号以 程序/version.py 为准；升版跑项目根目录的 bump.py
    import version as _v
    VERSION = _v.VERSION
except Exception:
    VERSION = "1.0.0"
PORT = 8787
STOPPED = {"v": False}
FROZEN = bool(getattr(sys, "frozen", False))
# 每次拉起驱动都把 Popen 记下来;看门狗定期 poll() 收尸。
# 没有这一步,驱动退出后会变成僵尸进程,POSIX 上 os.kill(pid,0) 对僵尸也算活,
# driver_alive() 永远返回 True,驱动挂了要等 status.json 过期 120 秒才被发现。
# 进了多线程版面板后，看护线程和请求线程都会动这个队列，加把锁。
DRIVER_POPEN = []
_DRIVER_LOCK = threading.Lock()
_NOTIFY_LOCK = threading.Lock()     # notify.json 的保存与“测试成功记时间戳”可能在两个请求线程同时写


def read(name, default=""):
    for d in (APP_DIR, RES_DIR):
        try:
            with open(os.path.join(d, name), "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            continue
    return default


def tail(name, n=160):
    try:
        with open(os.path.join(APP_DIR, name), "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception:
        return ""


def driver_pid():
    try:
        with open(PID_PATH, "r") as f:
            return int(f.read().strip())
    except Exception:
        return 0


def driver_alive():
    return sysplat.pid_alive(driver_pid())


def pid_is_driver(pid):
    """核对 driver.pid 里那个 pid 确实还挂着驱动，而不是 pid 被系统复用给了别的进程。
    pid 复用在 macOS/Linux 上随时会发生：纯查 pid 活着就照着它 kill，等于拿一个
    不相干的程序垫背（诊断为看门狗误杀，2026-10-24 修复）。"""
    if not pid:
        return False
    if not sysplat.pid_alive(pid):
        return False
    cmd = sysplat.pid_cmdline(pid)
    if not cmd:
        # 读不到命令行（Windows 上 wmic 偶尔读空）就退回“查活着”的旧标准。
        return True
    return "driver.py" in cmd.replace(".\\", "") or "--driver" in cmd


def spawn_driver(resume_key=""):
    """拉起驱动子进程。

    resume_key 留空 = 用户亲手启动（面板“开始刷课”），驱动开机自己挑平台；
    传平台名 = 看门狗复活，驱动直接续那家不重新挑。
    """
    rotate_log()
    if FROZEN:
        args = [sys.executable, "--driver"]
    else:
        args = [sys.executable, os.path.join(APP_DIR, "driver.py")]
    try:
        env_extra = {"AUTOPLAY_RESUME_KEY": resume_key} if resume_key else None
        p = sysplat.popen_detached(args, cwd=APP_DIR, log_path=os.path.join(APP_DIR, "driver.log"),
                                   env_extra=env_extra)
        with _DRIVER_LOCK:
            DRIVER_POPEN.append(p)
            with open(PID_PATH, "w") as f:
                f.write(str(p.pid))
        return p.pid
    except Exception:
        return 0


def rotate_log():
    """driver.log 超过 8MB 就改成 driver.log.old，避免越写越大没人心管。

    只在拉起驱动之前调用：旧驱动（正在退出的那个）最多把几行尾巴写进
    .old，新的一轮从空文件开始。Windows 上旧进程还占着文件时改名会失败，
    那就这轮先不改，下次再轮转。"""
    try:
        p = os.path.join(APP_DIR, "driver.log")
        if os.path.isfile(p) and os.path.getsize(p) > 8 * 1024 * 1024:
            old = p + ".old"
            if os.path.isfile(old):
                os.remove(old)
            os.replace(p, old)
    except Exception:
        pass


def read_ui(rel):
    """读看板静态文件（/ui/ 后面那截路径）。

    只允许留在两个资源目录里面 —— normpath 之后跑出 ".." 的一律拒绝，
    防止 /ui/../../../etc/passwd 这种把机器上的文件翻出来（诊断为目录
    穿越漏洞，2026-10-24 修复）。返回 (内容类型, 文本)，不在目录内回 None。
    """
    rel = os.path.normpath(rel)
    if rel in ("", ".") or rel.startswith(("..", "/", "\\")) or os.path.isabs(rel) \
            or (len(rel) > 1 and rel[0].isalpha() and rel[1] == ":"):
        return None
    sep = os.sep
    for base in (APP_DIR, RES_DIR):
        full = os.path.join(base, rel)
        try:
            inside = os.path.realpath(full).startswith(os.path.realpath(base) + sep)
        except Exception:
            continue
        if not inside or not os.path.isfile(full):
            continue
        ctype = ("text/css; charset=utf-8" if full.endswith(".css")
                 else "application/javascript; charset=utf-8" if full.endswith(".js")
                 else "application/octet-stream")
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return ctype, f.read()
    return None


def reap_drivers():
    """poll() 一下就跑过的驱动,僵尸进程就消失了;没退出的留在队列里。"""
    with _DRIVER_LOCK:
        alive = []
        for p in DRIVER_POPEN:
            try:
                if p.poll() is None:
                    alive.append(p)
            except Exception:
                pass
        DRIVER_POPEN[:] = alive


def write_control(cmd):
    try:
        tmp = CONTROL_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cmd": cmd, "ts": time.time()}, f)
        sysplat.replace_retry(tmp, CONTROL_PATH)
        return True
    except Exception:
        return False


# 看板“设置”弹层的落盘文件（节奏 / 倍速 / 声音 / 完成后的行为）。
# 驱动每轮自己读，坏了/缺字段它那边会回默认，这里只管存。
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
_SETT_LOCK = threading.Lock()


def read_settings():
    p = SETTINGS_PATH
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def write_settings(d):
    with _SETT_LOCK:
        tmp = SETTINGS_PATH + ".%d.tmp" % os.getpid()
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            sysplat.replace_retry(tmp, SETTINGS_PATH)
            return True
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass
            return False


def _save_notify(conf, mod):
    """原子写回 notify.json。/notify 保存和 /notify/test 记时间戳都要走这里。"""
    with _NOTIFY_LOCK:
        tmp = mod.CONF_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        sysplat.replace_retry(tmp, mod.CONF_PATH)


def _browser_port_up():
    """调试浏览器是否开着（调试端口有没有人听，默认 9222）。"""
    try:
        _cdp = int(os.environ.get("AUTOPLAY_CDP_PORT", "9222"))
        with socket.create_connection(("127.0.0.1", _cdp), timeout=1):
            return True
    except Exception:
        return False


def watchdog():
    """驱动挂了就拉起来；状态 120 秒没更新说明卡死，杀掉重开。

    2026-10-24 补充：浏览器(调试端口)没开时不再硬拉 —— 以前 Edge 被关掉后
    还是每 8 秒拉一次驱动，驱动每次要折腾约一分钟才报 ERROR 退出，日志里
    一排"no Edge debug tab reachable"。现在先看浏览器在不在，不在就先歇着。
    """
    while True:
        time.sleep(8)
        try:
            if STOPPED["v"]:
                continue
            if not _browser_port_up():
                continue
            reap_drivers()
            pid = driver_pid()
            alive = pid_is_driver(pid)
            if sysplat.pid_alive(pid) and not alive:
                # pid 活着但不是驱动（pid 复用惹的祸）：别杀它，把它当成驱动已死
                # 处理，直接拉一个新的驱动，pid 文件会跟着换成新的。
                alive = False
            if not alive:
                spawn_driver(_last_status_key())      # 看门狗复活：续上次的平台
                continue
            try:
                st = json.loads(read("status.json") or "{}")
                if st and (time.time() - float(st.get("ts", 0)) > 120):
                    sysplat.kill_pid(pid)
                    time.sleep(2)
                    spawn_driver(_last_status_key())  # 心跳超时也算复活：续上次平台
            except Exception:
                pass
        except Exception:
            pass


def _last_status_key():
    """上次驱动挂在哪家平台（读 status.json 的 platform_key）。

    只在 6 小时内有心跳时才算数——放太久就不算“上次的延续”了，
    让复活退回打分挑页，别把好几天前的旧平台硬续回来。
    """
    try:
        st = json.loads(read(STATUS_PATH) or "{}")
        k = (st.get("platform_key") or "").strip()
        ts = float(st.get("ts", 0) or 0)
        if k and (time.time() - ts) < 6 * 3600:
            return k
    except Exception:
        pass
    return ""


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, body, ctype, code=200):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        # 不发 Access-Control-Allow-Origin —— 看板页面和接口是同一个地址，
        # 它本来就不需要；之前写的"*"等于允许你浏览的任何网页偷读本机接口
        # （包括推送密钥）。去掉后，别的站点的请求会被浏览器自己拦下。
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if p in ("/", "/index.html"):
            return self._send(read("index.html"), "text/html; charset=utf-8")
        if p.startswith("/ui/"):
            got = read_ui(p[len("/ui/"):])
            if got:
                return self._send(got[1], got[0])
            return self._send("not found", "text/plain; charset=utf-8", 404)
        if p == "/status.json":
            return self._send(read("status.json") or "{}", "application/json; charset=utf-8")
        if p == "/tasks.json":
            return self._send(read("tasks.json") or "{}", "application/json; charset=utf-8")
        if p == "/courses.json":
            return self._send(read("courses.json") or "{}", "application/json; charset=utf-8")
        if p == "/course_names.json":
            return self._send(read("course_names.json") or "{}", "application/json; charset=utf-8")
        if p == "/memory.json":
            return self._send(read("memory.json") or "{}", "application/json; charset=utf-8")
        if p == "/driver.log":
            return self._send(tail("driver.log"), "text/plain; charset=utf-8")
        if p == "/platforms":
            try:
                import platforms
                st = {}
                try:
                    st = json.loads(read("status.json") or "{}")
                except Exception:
                    st = {}
                return self._json({"ok": True, "list": platforms.describe(),
                                   "current": st.get("platform_key", ""),
                                   "tabs": st.get("tabs", {})})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})
        if p == "/cleanup/scan":
            """旧版检测（提醒制）：只盘点不删，删不删由看板按钮说了算。"""
            try:
                import cleanup
                r = cleanup.scan()
                return self._json({"ok": True, "cur": r["cur"], "items": r["items"]})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e), "items": []})
        if p == "/version":
            return self._json({"ok": True, "version": VERSION})
        if p == "/settings":
            return self._json({"ok": True, "conf": read_settings()})
        if p == "/notify":
            # 本机面板用，直接回显完整 key（只监听 127.0.0.1，外面访问不到）。
            try:
                import netnotify
                conf = netnotify.load_conf()
                got = {"enabled": bool(conf.get("enabled", True))}
                for ch, field in (("bark", "key"), ("serverchan", "sendkey"),
                                  ("wecom", "webhook"), ("pushdeer", "key")):
                    got[ch] = str(((conf.get(ch) or {}) if isinstance(conf.get(ch), dict) else {}).get(field, "") or "")
                state = conf.get("_state") if isinstance(conf.get("_state"), dict) else {}
                return self._json({"ok": True, "conf": got,
                                   "summary": netnotify.status_text(),
                                   "channels": netnotify.channels(conf),
                                   "last_test_ok": state.get("last_test_ok") or 0,
                                   "last_test_ch": state.get("last_test_ch") or "",
                                   "file": netnotify.CONF_PATH})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})
        if p == "/notify/test":
            try:
                import netnotify
                names = netnotify.channels()
                ok = netnotify.send("挂机助手 · 测试",
                                    "如果你在手机上看到这条，说明推送通了。",
                                    level="info", wait=True, force=True)
                if ok and names:
                    # 记下“哪天验证通过的”，下次打开面板直接显示绿色状态
                    with _NOTIFY_LOCK:
                        conf = netnotify.load_conf()
                        conf["_state"] = {"last_test_ok": time.time(), "last_test_ch": names[0]}
                        _save_notify(conf, netnotify)
                return self._json({"ok": bool(ok), "ch": (names[0] if names else ""),
                                   "msg": "发出去了，看看手机" if ok else "发不出去：检查那串字符有没有复制全、手机有没有联网"})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})
        if p == "/control":
            qs = urllib.parse.parse_qs(parsed.query)
            cmd = (qs.get("cmd", [""])[0] or "").strip()
            if cmd == "start":
                STOPPED["v"] = False
                if driver_alive():
                    return self._json({"ok": True, "msg": "已在运行", "pid": driver_pid()})
                pid = spawn_driver()
                return self._json({"ok": bool(pid), "msg": "已启动" if pid else "启动失败", "pid": pid})
            if cmd in ("pause", "resume", "stop"):
                if cmd == "stop":
                    STOPPED["v"] = True
                ok = write_control(cmd)
                return self._json({"ok": ok, "msg": cmd})
            if cmd == "select":
                # 看板上点具体标签页：同平台开了好几个时，让它刷指定的那个
                tid = (qs.get("target", [""])[0] or "").strip()
                if not tid:
                    return self._json({"ok": False, "msg": "缺 target 参数"}, 400)
                STOPPED["v"] = False
                if not driver_alive():
                    spawn_driver()
                    time.sleep(0.6)
                ok = write_control("select:" + tid)
                return self._json({"ok": ok, "msg": "选中 " + tid[:8], "target": tid})
            if cmd == "switch":
                # 看板上点平台：让驱动连到那家的标签页接着刷（驱动没活就先拉起来）
                plat = (qs.get("platform", [""])[0] or "").strip()
                if not plat:
                    return self._json({"ok": False, "msg": "缺 platform 参数"}, 400)
                STOPPED["v"] = False
                if not driver_alive():
                    spawn_driver()
                    time.sleep(0.6)
                ok = write_control("switch:" + plat)
                return self._json({"ok": ok, "msg": "切换到 " + plat, "platform": plat})
            return self._json({"ok": False, "msg": "未知命令"}, 400)
        return self._send("not found", "text/plain; charset=utf-8", 404)

    def do_POST(self):
        """面板保存：/notify 手机通知、/settings/save 刷课偏好、/cleanup/delete 旧版清理。其余一律 404。"""
        parsed = urllib.parse.urlparse(self.path)
        # 帖删操作先过一道门：带 Origin 头的（=别的站点发的跨站请求）一律不认。
        # 本机看板自己发的请求不带 Origin，所以正常按钮不受影响。
        if "Origin" in self.headers:
            o = self.headers.get("Origin") or ""
            host = (self.headers.get("Host") or "").strip()
            if o.rstrip("/") != "http://" + host:
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
        if parsed.path == "/cleanup/delete":
            # 旧版清理（提醒制）：面板把人勾选的名字发来，
            # 只允许删最近一次 /cleanup/scan 记账里的同名条目，路径不外传不接收。
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4096:
                    raise ValueError("请求太大")
                raw = self.rfile.read(n) if n else b"{}"
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise ValueError("要用 JSON 发")
                body = json.loads(raw.decode("utf-8") or "{}")
                names = body.get("names")
                if not isinstance(names, list) or not names or len(names) > 50:
                    raise ValueError("names 必须是名字列表")
                names = [str(x) for x in names]
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            try:
                import cleanup
                cnt, freed, errs = cleanup.delete(names)
                msg = "已清 %d 项，腾出 %.1f MB" % (cnt, freed / (1024 * 1024.0)) if cnt \
                    else "一个都没删成"
                if errs:
                    msg += "；" + "；".join(errs[:3])
                return self._json({"ok": True, "cleared": cnt, "msg": msg})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)}, 500)
        if parsed.path == "/settings/save":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                body = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(body, dict):
                    raise ValueError("body 必须是对象")
            except Exception as e:
                return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
            try:
                conf = read_settings()
                # 白名单收口：只认这四个字段，多发的键一律不进盘
                if "rate" in body:
                    try:
                        r = float(body.get("rate") or 0)
                    except (TypeError, ValueError):
                        r = 0
                    conf["rate"] = r if 0.5 <= r <= 2.0 else 0.0   # 0=跟随平台
                if "allow_sound" in body:
                    conf["allow_sound"] = bool(body.get("allow_sound"))
                if body.get("pace") in ("fast", "normal", "slow"):
                    conf["pace"] = body.get("pace")
                if body.get("finish_action") in ("finish", "skip"):
                    conf["finish_action"] = body.get("finish_action")
                conf["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                if write_settings(conf):
                    return self._json({"ok": True, "conf": conf,
                                       "msg": "已生效（驱动一轮 3 秒内跟上）"})
                return self._json({"ok": False, "msg": "写盘失败"}, 500)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)}, 500)
        if parsed.path == "/risk/clear":
            """清空风控记录：risk.json 直接重置，驱动按 mtime 自动重读。"""
            try:
                tmp = os.path.join(APP_DIR, "risk.json.%d.tmp" % os.getpid())
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"records": [], "level": 0, "until": 0}, f, ensure_ascii=False)
                sysplat.replace_retry(tmp, os.path.join(APP_DIR, "risk.json"))
                return self._json({"ok": True, "msg": "记录已清，退避同步解除"})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)}, 500)
        if parsed.path != "/notify":
            return self._send("not found", "text/plain; charset=utf-8", 404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("body 必须是对象")
        except Exception as e:
            return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
        try:
            import netnotify
            with _NOTIFY_LOCK:
                conf = netnotify.load_conf()
                for ch, field in (("bark", "key"), ("serverchan", "sendkey"),
                                  ("wecom", "webhook"), ("pushdeer", "key")):
                    if not isinstance(conf.get(ch), dict):
                        conf[ch] = {}
                    src = body.get(ch) if isinstance(body.get(ch), dict) else {}
                    if field in src:
                        conf[ch][field] = str(src.get(field) or "").strip()
                if "enabled" in body:
                    conf["enabled"] = bool(body.get("enabled"))
                _save_notify(conf, netnotify)
            return self._json({"ok": True, "msg": "已保存", "summary": netnotify.status_text(),
                               "channels": netnotify.channels(conf)})
        except Exception as e:
            return self._json({"ok": False, "msg": "保存失败: %s" % e}, 500)

    def log_message(self, *a):
        pass


def _panel_url_candidates():
    """看板可能所在的地址：panel-url.txt 里记录的 + 默认/环境给的端口。"""
    cands = []
    try:
        with open(os.path.join(APP_DIR, "panel-url.txt"), "r", encoding="utf-8") as f:
            _u = f.read().strip()
        if _u.startswith("http://127.0.0.1:"):
            cands.append(_u)
    except Exception:
        pass
    try:
        _p = int(os.environ.get("AUTOPLAY_PORT", "8787"))
    except Exception:
        _p = 8787
    _u2 = "http://127.0.0.1:%d/" % _p
    if _u2 not in cands:
        cands.append(_u2)
    return cands


def _living_panel():
    """已经活着的看板地址（都不活着返回空串）。判据：/status.json 能 200。"""
    try:
        import urllib.request as _ur
        _op = _ur.build_opener(_ur.ProxyHandler({}))
        for u in _panel_url_candidates():
            try:
                with _op.open(u + "status.json", timeout=1.5) as r:
                    if r.status == 200:
                        return u
            except Exception:
                continue
    except Exception:
        pass
    return ""


def main():
    port = PORT
    for a in sys.argv[1:]:
        if a.isdigit():
            port = int(a)
    if os.environ.get("AUTOPLAY_PORT"):
        port = int(os.environ["AUTOPLAY_PORT"])

    # 防止第二个看板：重复双击/再开窗口会再跑一次 launcher，以前会在别的
    # 端口再绑一个看板，两个看板各自拉驱动互相打架（10-24 实测出过这种
    # “影子看板”，日志里多进程抢刷一节课）。已经有活着的看板就直接退。
    _up = _living_panel()
    if _up:
        print("看板已在运行：%s（不重复起）" % _up, flush=True)
        return 0

    if not driver_alive():
        spawn_driver()
    threading.Thread(target=watchdog, daemon=True).start()

    # 多线程版：面板接口偶尔会阻塞好几秒（测试推送 4 通道 × 6 秒超时），
    # 单线程版会让整个看板跟着卡住（诊断为面板整体冻结，2026-10-24 修复）。
    socketserver.TCPServer.allow_reuse_address = True
    srv_cls = socketserver.ThreadingTCPServer
    srv_cls.daemon_threads = True
    # 8787 被别的软件占用时自动往后换空端口（最多试 12 个），换完把最终
    # 地址写进 panel-url.txt——一键启动脚本靠它开对网页。
    srv = None
    for _p in range(port, port + 13):
        try:
            srv = srv_cls(("127.0.0.1", _p), Handler)
            port = _p
            break
        except OSError:
            continue
    if srv is None:
        print("看板起不来：%d~%d 端口全被占用，请关掉占用端口的软件再启动"
              % (port, port + 12), flush=True)
        return 1
    with srv:
        url = "http://127.0.0.1:%d/" % port
        try:
            with open(os.path.join(APP_DIR, "panel-url.txt"), "w", encoding="utf-8") as f:
                f.write(url)
        except Exception:
            pass
        print("看板: %s" % url, flush=True)
        if os.environ.get("AUTOPLAY_OPEN_PANEL", "1") != "0":
            _cdp = int(os.environ.get("AUTOPLAY_CDP_PORT", "9222"))
            threading.Timer(1.2, lambda: sysplat.open_url(url, cdp_port=_cdp)).start()
        srv.serve_forever()


if __name__ == "__main__":
    main()
