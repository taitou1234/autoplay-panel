#!/usr/bin/env python3
"""本地看板服务：index.html + status/tasks/control + driver.log。

只监听 127.0.0.1。跨平台（macOS / Windows），也支持 PyInstaller 打包后运行。
"""
import http.server
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402
from browser_lease import LEASE, LeaseBusyError  # noqa: E402

sysplat.fix_console()

APP_DIR = sysplat.app_dir()      # 可写目录（json / log / pid）
RES_DIR = sysplat.res_dir()      # 只读资源（index.html / ui/）
CONTROL_PATH = os.path.join(APP_DIR, "control.json")
PID_PATH = os.path.join(APP_DIR, "driver.pid")
PANEL_PID_PATH = os.path.join(APP_DIR, "panel.pid")   # 一键退出靠它找看板进程（2026-11-16）
STATUS_PATH = os.path.join(APP_DIR, "status.json")   # 复活续接要从这读上次平台
try:                  # 版本号以 程序/version.py 为准；升版跑项目根目录的 bump.py
    import version as _v
    VERSION = _v.VERSION
except Exception:
    VERSION = "1.0.0"
PORT = 8787
# /ui/ 只发这些静态资源（.json/.py 一律不发，见 read_ui）
UI_EXTS = (".css", ".js", ".svg", ".png", ".woff", ".woff2", ".html")
# 其中这些是纯文本，按文本读；其余按二进制读（以前一律当文本读，
# 将来放 png/woff 会被 errors="replace" 改坏）
UI_TEXT_EXTS = (".css", ".js", ".svg", ".html")
UI_CTYPES = {".css": "text/css; charset=utf-8",
             ".js": "application/javascript; charset=utf-8",
             ".svg": "image/svg+xml",
             ".html": "text/html; charset=utf-8",
             ".png": "image/png",
             ".woff": "font/woff",
             ".woff2": "font/woff2"}
# POST 请求体上限（本地看板用不着大包；超过就当坏请求拒掉，别裸 read 一个任意长度）
BODY_MAX = 1 << 20
STOPPED = {"v": False}
# 待机态：启动时只开控制台、不自动开课程页也不拉驱动，等用户点选平台后再启动。
STANDBY = {"v": False}
_SWITCH_LOCK = threading.Lock()
_CTL_LOCK = threading.Lock()        # write_control 的临界区（并发 POST /control 会抢同一个 control.json）
_BOOTING_STATUS = {"until": 0.0, "plat": ""}
FROZEN = bool(getattr(sys, "frozen", False))
# 每次拉起驱动都把 Popen 记下来;看门狗定期 poll() 收尸。
# 没有这一步,驱动退出后会变成僵尸进程,POSIX 上 os.kill(pid,0) 对僵尸也算活,
# driver_alive() 永远返回 True,驱动挂了要等 status.json 过期 120 秒才被发现。
# 进了多线程版面板后，看护线程和请求线程都会动这个队列，加把锁。
DRIVER_POPEN = []
_DRIVER_LOCK = threading.Lock()
_LEASE_BEATS = {}
_NOTIFY_LOCK = threading.RLock()    # notify.json 的保存与“测试成功记时间戳”可能在两个请求线程同时写
#                                     必须是 RLock：/notify/test 和 POST /notify 都是「先拿锁读改，再调
#                                     _save_notify()」，而 _save_notify() 自己也要拿这把锁 —— 普通 Lock
#                                     会自己等自己，请求线程永久挂死、锁也永远不还（2026-12-15 实测）


def _lease_beat_start(owner, alive_fn=None):
    """给异步 worker 的租约加心跳（同步路径用 LEASE.hold 自带的那份）。"""
    _lease_beat_stop(owner)
    _LEASE_BEATS[owner] = LEASE.start_heartbeat(owner, alive_fn=alive_fn)


def _lease_beat_stop(owner):
    f = _LEASE_BEATS.pop(owner, None)
    if f:
        try:
            f()
        except Exception:
            pass


def read(name, default=""):
    for d in (APP_DIR, RES_DIR):
        try:
            with open(os.path.join(d, name), "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            continue
    return default


def tail_file(p, n=1000):
    """按块回读任意路径文件的最后 n 行，避免大日志整份读进内存。"""
    try:
        pos = os.path.getsize(p)
    except Exception:
        return ""
    try:
        with open(p, "rb") as f:
            data = b""
            while pos > 0 and data.count(b"\n") <= n:
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
        lines = data.splitlines(keepends=True)[-n:]
        return b"".join(lines).decode("utf-8", "replace")
    except Exception:
        return ""


def tail(name, n=1000):
    """日志尾部 n 行。

    以前是 readlines()[-n:] —— 把整个 driver.log 读进内存再切片。日志只在
    拉起驱动时轮转，长期挂机能到几十 MB，每次打开日志页都整份读一遍。
    现在从文件尾按块回读，凑够 n 行就停（2026-10-25 修复）。
    """
    return tail_file(os.path.join(APP_DIR, name), n=n)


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
    import re as _re
    c = cmd.replace("\\", "/")
    return bool(_re.search(r"(?:^|[\s/\"'])driver\.py(?=$|[\s\"'])", c, _re.I)) or ("--driver" in c.split())


def spawn_driver(resume_key=""):
    """拉起驱动子进程。

    resume_key 留空 = 用户亲手启动（面板“开始刷课”），驱动开机自己挑平台；
    传平台名 = 看门狗复活，驱动直接续那家不重新挑。
    """
    rotate_log()
    if FROZEN:
        args = [sys.executable, "--driver"]
    else:
        args = [sys.executable, os.path.join(RES_DIR, "driver.py")]
    try:
        # 把当前看板 PID 和端口传给驱动：看板崩溃/被强杀时驱动可自保退出，不再变孤儿挂防休眠。
        env_extra = {
            "AUTOPLAY_PANEL_PID": str(os.getpid()),
            "AUTOPLAY_PANEL_PORT": str(PORT),
        }
        if resume_key:
            env_extra["AUTOPLAY_RESUME_KEY"] = resume_key
        p = sysplat.popen_detached(args, cwd=APP_DIR, log_path=os.path.join(APP_DIR, "driver.log"),
                                   env_extra=env_extra)
        with _DRIVER_LOCK:
            DRIVER_POPEN.append(p)
            with open(PID_PATH, "w") as f:
                f.write(str(p.pid))
        return p.pid
    except Exception as e:
        try:
            with open(os.path.join(APP_DIR, "driver.log"), "a", encoding="utf-8") as _lf:
                _lf.write("[%s] [serve] spawn_driver 失败: %r (args=%r, cwd=%r)\n"
                          % (time.strftime("%Y-%m-%d %H:%M:%S"), e, args, APP_DIR))
        except Exception:
            pass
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
            sysplat.replace_retry(p, old)
    except Exception:
        pass


def read_ui(rel):
    """读看板静态文件（/ui/ 后面那截路径，相对「ui」子目录）。

    两道门，缺一不可：
      1. 只允许留在「程序目录/ui」里面 —— normpath 之后跑出 ".." 的一律拒绝，
         防止 /ui/../../../etc/passwd 这种把机器上的文件翻出来（2026-10-24 修复）；
      2. 只允许静态资源扩展名 —— 以前只要文件在程序目录里就发，
         /ui/notify.json 能直接读走推送密钥、/ui/cdp.py 能读源码
         （诊断为看板静态目录任意文件读取，2026-10-25 修复）。
    返回 (内容类型, 文本)，不在范围内回 None。
    """
    rel = os.path.normpath(rel).replace("\\", "/")
    if rel in ("", ".") or rel.startswith(("..", "/")) or os.path.isabs(rel) \
            or (len(rel) > 1 and rel[0].isalpha() and rel[1] == ":"):
        return None
    if os.path.splitext(rel)[1].lower() not in UI_EXTS:
        return None
    sep = os.sep
    for base in (APP_DIR, RES_DIR):
        ui_root = os.path.join(base, "ui")
        full = os.path.join(ui_root, rel)
        try:
            inside = os.path.realpath(full).startswith(os.path.realpath(ui_root) + sep)
        except Exception:
            continue
        if not inside or not os.path.isfile(full):
            continue
        ext = os.path.splitext(rel)[1].lower()
        ctype = UI_CTYPES.get(ext, "application/octet-stream")
        if ext in UI_TEXT_EXTS:
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                return ctype, f.read()
        with open(full, "rb") as f:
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


def _desired_of(cmd):
    """这条指令之后，用户希望驱动处于什么状态（paused / running）。

    只写 cmd 不够：驱动被看门狗杀掉重拉后，内存里的 paused 就没了，
    页面卡两分钟 = 你点的暂停被静默取消。把"想要的状态"也落进纸条里，
    复活时接着执行（诊断为暂停在复活后失效，2026-10-25 修复）。
    """
    return "paused" if (cmd or "").split(":", 1)[0] == "pause" else "running"


def write_control(cmd):
    """写指令纸条（control.json），驱动下一轮读走。

    加锁 + 临时文件名带 pid/tid：以前固定叫 control.json.tmp 又没锁，手快连点两下
    暂停/开始，两个请求线程同时写同一个 tmp —— 一个 replace 成功后另一个找不到文件
    返回 False（指令丢了）；极端时还会把半截 JSON replace 上去。
    2026-12-15 实测 4 线程 600 次并发写，失败 6 次。
    """
    with _CTL_LOCK:
        try:
            tmp = "%s.%d.%d.tmp" % (CONTROL_PATH, os.getpid(), threading.get_ident())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"cmd": cmd, "ts": time.time(), "desired": _desired_of(cmd)}, f)
            sysplat.replace_retry(tmp, CONTROL_PATH)
            return True
        except Exception:
            try:
                t = "%s.%d.%d.tmp" % (CONTROL_PATH, os.getpid(), threading.get_ident())
                if os.path.exists(t):
                    os.remove(t)
            except Exception:
                pass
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


# ---------- 作业截止时间（2026-11-14 新增） ----------
# 读写都在 hw.py：那边管「优课作业页自动抓 + 手动兜底」的整套口径
# （id 算法必须和前端一致，放两个地方早晚对不上）。
# 这里只留一层路由，不再自己存文件 —— tasks.json 是驱动每轮重写的，
# 截止时间必须另存 hw_deadlines.json，这个由 hw.py 负责。
#
# hw.py 按 mtime 热重载：看板进程会把 import 过的模块缓存一辈子，
# 改了 hw.py 不重启看板就一直是旧逻辑（autoreload 只认 .py 快照，
# 但连续改几次会被「1 分钟最多重启 3 次」限流停掉，实测踩过）。
# 这个模块没有跨请求状态，重载是安全的。
_HW_MOD = {"mtime": None}


def _hw_mod():
    import importlib
    import hw
    try:
        m = os.stat(getattr(hw, "__file__", "")).st_mtime_ns
    except OSError:
        m = 0
    if _HW_MOD["mtime"] != m:
        hw = importlib.reload(hw)
        _HW_MOD["mtime"] = m
    return hw


# ---------- 课程数据统一汇总（2026-11-15 新增） ----------
# 三个新模块都无跨请求状态，按 mtime 热重载（理由同 _hw_mod）。
# 路由只做转发：口径在 academic.POLICY，字段规则在 mailparse.RULES，
# 平台能力在 platform_info.CAPS，三处都不在 serve.py 里再抄一遍。
_ACADEMIC_MTIME = {}


def _amod(name):
    import importlib
    m = importlib.import_module(name)
    try:
        st = os.stat(getattr(m, "__file__", "")).st_mtime_ns
    except OSError:
        st = 0
    if _ACADEMIC_MTIME.get(name) != st:
        m = importlib.reload(m)
        _ACADEMIC_MTIME[name] = st
    return m


def _known_courses():
    """邮件解析器拿课程名做 high 置信度匹配，用 tasks.json 里驱动扫出来的目录。"""
    try:
        td = json.loads(read("tasks.json") or "{}")
    except Exception:
        td = {}
    return _amod("academic").courses_from_tasks(td)


def _save_notify(conf, mod):
    """原子写回 notify.json。/notify 保存和 /notify/test 记时间戳都要走这里。"""
    with _NOTIFY_LOCK:
        tmp = mod.CONF_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        sysplat.replace_retry(tmp, mod.CONF_PATH)


def _browser_port_up():
    """调试浏览器是否开着（调试端口有没有人听，统一走 _cdp_port()）。"""
    try:
        _cdp = _cdp_port()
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


# ============================================================
# 课程任务点进度（学习通「我的课程」列表页）
# ============================================================
# 数据来源：学习通课程列表页的课程卡，卡片上直接写「任务点进度: 32/48」。
# 页面上没有这条线的课程 = 没有任务点 / 不计进度 —— 正好回答"哪些算进度"。
# 做法：用 CDP 在后台开一个标签页读 DOM，读完立刻关掉。属于正常页面加载，
# 不是接口抓取（直接 fetch 课程页会被 9010 拦，实测过），别改成 requests。
COURSE_PROGRESS_PATH = os.path.join(APP_DIR, "course_progress.json")
COURSE_PROGRESS_URL = ("https://mooc2-ans.chaoxing.com/mooc2-ans/visit/interaction"
                       "?moocDomain=https://mooc1-1.chaoxing.com/mooc-ans")
COURSE_PROGRESS_TTL = 600          # 10 分钟；面板上点刷新可强制重扫
_PROGRESS_LOCK = threading.Lock()
_PROGRESS_STATE = {"running": False, "last_try": 0.0, "err": "",
                   "cooldown_until": 0.0}
_PROGRESS_JS = r"""
(function(){
  function txt(e){ return e ? ((e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim()) : ''; }
  var out = [];
  [].slice.call(document.querySelectorAll('li.course.learnCourse, .course.learnCourse')).forEach(function(card){
    var cls = card.getAttribute('class') || '';
    var m = cls.match(/(?:^|\s)stu_(\d+)/);
    var name = txt(card.querySelector('.course-name')) || txt(card.querySelector('h3 a')) || txt(card.querySelector('h3'));
    var ps = card.querySelectorAll('p.line2.color3');
    var teacher = ps.length ? txt(ps[ps.length - 1]) : '';
    var bar = txt(card.querySelector('.btm-cover .fl.l-txt'));
    var pctTxt = txt(card.querySelector('.btm-cover .fr'));
    var dm = bar.match(/(\d+)\s*\/\s*(\d+)/);
    out.push({clazzid: m ? m[1] : '', name: name, teacher: teacher, counted: !!dm,
      done: dm ? parseInt(dm[1], 10) : null, total: dm ? parseInt(dm[2], 10) : null,
      pct: pctTxt ? parseInt(pctTxt, 10) : null});
  });
  return JSON.stringify(out);
})()
"""


def _cdp_port():
    env_p = (os.environ.get("AUTOPLAY_CDP_PORT") or "").strip()
    if env_p.isdigit():
        p = int(env_p)
        if 1024 <= p <= 65535:
            return p
    try:
        with open(os.path.join(APP_DIR, "cdp-port.txt"), "r", encoding="utf-8") as f:
            p = int((f.read() or "").strip() or 9222)
        if 1024 <= p <= 65535:
            return p
    except Exception:
        pass
    return 9222


def fit_board_window(want_w, want_h):
    """把「看板那个标签页所在的浏览器窗口」放大到能完整放下界面。

    为什么要后端做：浏览器只允许脚本对 window.open 出来的窗口 resize，
    普通标签页里 window.resizeTo() 会被静默忽略。CDP 的 Browser.setWindowBounds
    没有这个限制，所以由看板服务代劳。

    只在「当前窗口比想要的还小」时才动，绝不缩小 —— 你把窗口拖得比这还大，
    下次刷新页面不会被硬压回去。全屏/最大化的窗口不碰（那种状态本来就够大）。
    """
    try:
        import cdp as _cdp
        port = _cdp_port()
        if not _cdp.version_info(port):
            return {"ok": False, "msg": "浏览器没开调试端口，动不了窗口"}
        b = _cdp.connect(_cdp.version_info(port)["webSocketDebuggerUrl"])
        board = None
        for t in _cdp.list_targets(port):
            u = t.get("url") or ""
            if t.get("type") == "page" and ("127.0.0.1:" in u) and str(PORT) in u:
                board = t
                break
        if not board:
            return {"ok": False, "msg": "没找到看板标签页"}
        win = b.call("Browser.getWindowForTarget", {"targetId": board["id"]}) or {}
        wid = win.get("windowId")
        bd = win.get("bounds") or {}
        if wid is None:
            return {"ok": False, "msg": "拿不到窗口句柄"}
        if bd.get("windowState") and bd["windowState"] != "normal":
            return {"ok": True, "msg": "窗口是%s状态，不动" % bd["windowState"],
                    "changed": False, "width": bd.get("width"), "height": bd.get("height")}
        cur_w, cur_h = int(bd.get("width") or 0), int(bd.get("height") or 0)
        if cur_w >= want_w and cur_h >= want_h:
            return {"ok": True, "changed": False, "width": cur_w, "height": cur_h,
                    "msg": "窗口已经够大"}
        # 宽高各取较大的那个：只放大不缩小，免得把用户拖大的高度又压回去
        want_w, want_h = max(cur_w, want_w), max(cur_h, want_h)
        bounds = {"width": want_w, "height": want_h}
        # 放大后右下角可能顶出屏幕，位置沿用原来的，交给系统去收
        left, top = bd.get("left"), bd.get("top")
        if isinstance(left, int):
            bounds["left"] = left
        if isinstance(top, int):
            bounds["top"] = top
        b.call("Browser.setWindowBounds", {"windowId": wid, "bounds": bounds})
        return {"ok": True, "changed": True,
                "from": [cur_w, cur_h], "to": [want_w, want_h],
                "msg": "窗口 %d×%d → %d×%d" % (cur_w, cur_h, want_w, want_h)}
    except Exception as e:
        return {"ok": False, "msg": "调整窗口失败：%s" % e}



def read_course_progress():
    try:
        with open(COURSE_PROGRESS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _driver_running():
    """驱动是不是正在“干活”（真在刷）。暂停态不算 —— 暂停时开后台标签页统计是安全的。"""
    try:
        st = json.loads(read("status.json") or "{}")
        return bool(st.get("running")) and not bool(st.get("paused"))
    except Exception:
        return False


def _driver_paused():
    try:
        st = json.loads(read("status.json") or "{}")
        return bool(st.get("paused"))
    except Exception:
        return False


def _has_active_platform_tab(plat):
    """检查浏览器里是否存在该平台的“非登录”正常标签页（排除后台扫描临时页）。"""
    try:
        import launcher as _launcher
        tabs = _launcher.find_platform_tabs(plat, port=_cdp_port())
        if not tabs:
            return False
        return any(not _launcher.is_login_url(t.get("url")) for t in tabs)
    except Exception:
        return False


def _scan_course_progress():
    """后台标签页读学习通课程列表；失败抛异常，由调用方记进 _PROGRESS_STATE。"""
    import cdp
    import launcher as _launcher
    port = _cdp_port()
    cx_tabs = _launcher.find_platform_tabs("chaoxing", port=port)
    if cx_tabs and all(_launcher.is_login_url(t.get("url")) for t in cx_tabs):
        raise RuntimeError("学习通登录已失效，请在那个浏览器里重新登录")
    b = cdp.connect(cdp.version_info(port)["webSocketDebuggerUrl"])
    tid = None
    try:
        r = b.call("Target.createTarget", {"url": COURSE_PROGRESS_URL, "background": True})
        tid = (r or {}).get("targetId")
        if not tid:
            raise RuntimeError("打不开后台标签页")
        page = None
        for _ in range(40):
            time.sleep(0.5)
            try:
                for t in cdp.list_targets(port):
                    if t.get("id") == tid:
                        page = t
                        break
            except Exception:
                pass
            if page:
                break
        if not page:
            raise RuntimeError("后台标签页没起来")
        c = cdp.connect(page["webSocketDebuggerUrl"])
        try:
            for _ in range(30):
                st = c.call("Runtime.evaluate",
                            {"expression": "document.readyState", "returnByValue": True})
                if ((st or {}).get("result") or {}).get("value") == "complete":
                    break
                time.sleep(0.4)
            # 登录态失效时 mooc2-ans 会 302 到 passport2 登录页。这时课程卡永远
            # 等不出来，继续往下跑只是白等十几秒再失败一次。更糟的是调用方会把
            # 「items 为空」当成缓存过期，30 秒后再开一个标签页 —— 用户看到的就是
            # 标签栏里学习通登录页反复弹出又消失（2026-11-10 现场确认）。
            # 所以这里明确认出登录页，让上层直接进冷却，别再开标签。
            _u = c.call("Runtime.evaluate",
                        {"expression": "location.href", "returnByValue": True})
            _hu = ((_u or {}).get("result") or {}).get("value") or ""
            if "passport2" in _hu or "/login" in _hu:
                raise RuntimeError("学习通登录已失效，请在那个浏览器里重新登录")
            for _ in range(20):
                n = c.call("Runtime.evaluate",
                           {"expression": "document.querySelectorAll('.course.learnCourse').length",
                            "returnByValue": True})
                if (((n or {}).get("result") or {}).get("value") or 0):
                    break
                time.sleep(0.4)
            # 课程卡先出来，「任务点进度」那行是异步补上去的。
            # 太早读会把所有课都当成「没有任务点」—— 实测同一个页面 0.5s 读是 false、
            # 等一秒多再读才是 32/48。所以这里等到至少出现一条进度为止。
            for _ in range(16):
                m = c.call("Runtime.evaluate",
                           {"expression": "document.querySelectorAll('.course .btm-cover .fl.l-txt').length",
                            "returnByValue": True})
                if (((m or {}).get("result") or {}).get("value") or 0):
                    break
                time.sleep(0.4)
            rr = c.call("Runtime.evaluate",
                        {"expression": _PROGRESS_JS, "returnByValue": True})
            raw = ((rr or {}).get("result") or {}).get("value") or ""
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
        items = json.loads(raw) if raw else []
        if not isinstance(items, list) or not items:
            raise RuntimeError("课程列表是空的（可能要重新登录学习通）")
        if not any(it.get("counted") for it in items):
            # 一条任务点进度都没读到：多半是页面还没渲染完，别拿这轮数据覆盖正确缓存
            raise RuntimeError("任务点进度还没加载出来，稍后再试一次")
        return items
    finally:
        if tid:
            try:
                b.call("Target.closeTarget", {"targetId": tid})
            except Exception:
                pass
        try:
            b.ws.close()
        except Exception:
            pass


# ---------------- 优课课程进度（左侧课程列表的「还剩几节」）----------------
# 学习通从课程列表页读「任务点进度」，优课没有那个页面，改读它自己的接口：
#   /home/course/list            → 我学的课（id / 课名 / 老师）
#   /home/learn/getCatalogList   → 整棵章节目录（含每节的 finished、learn_task_cnt）
# 接口必须带着登录 Cookie 发，所以和上面一样开一个后台标签页，在页面里 fetch，
# 读完立刻关掉，不碰用户正在看的标签页。
UOOC_PROGRESS_PATH = os.path.join(APP_DIR, "uooc_progress.json")
UOOC_PROGRESS_TTL = 600
_UOOC_LOCK = threading.Lock()
_UOOC_STATE = {"running": False, "last_try": 0.0, "err": ""}

YKT_PROGRESS_PATH = os.path.join(APP_DIR, "ykt_progress.json")
YKT_PROGRESS_TTL = 600
_YKT_LOCK = threading.Lock()
_YKT_STATE = {"running": False, "last_try": 0.0, "err": ""}

_UOOC_PROGRESS_JS = r"""
(async function () {
  function api(u) {
    return fetch(u, {credentials: 'include',
                     headers: {'X-Requested-With': 'XMLHttpRequest'}})
      .then(function (r) { return r.json(); });
  }
  // 数一门课还剩几节：只数真正带任务点的叶子节点（章/节/知识点混在一起，
  // 父节点上的 learn_task_cnt 是下面任务数的汇总，重复加会把一节算好几遍）。
  function stats(n) {
    var kids = n.children || [], subT = 0, subD = 0, any = false;
    for (var i = 0; i < kids.length; i++) {
      var s = stats(kids[i]);
      if (s.total) { subT += s.total; subD += s.done; any = true; }
    }
    if (any) return {total: subT, done: subD};
    return (+n.learn_task_cnt || 0) > 0
      ? {total: 1, done: n.finished == 1 ? 1 : 0}
      : {total: 0, done: 0};
  }
  var cl = await api('/home/course/list');
  if (!cl || cl.code !== 1) throw new Error('优课没登录，先在那个浏览器里登录优课');
  var arr = (cl.data && cl.data.data) || [];
  var out = [];
  for (var i = 0; i < arr.length; i++) {
    var c = arr[i], total = 0, done = 0;
    try {
      var cat = await api('/home/learn/getCatalogList?cid=' + c.id);
      var tree = (cat && cat.data) || [];
      for (var j = 0; j < tree.length; j++) {
        var st = stats(tree[j]);
        total += st.total; done += st.done;
      }
    } catch (e) {}
    out.push({
      id: String(c.id),
      name: c.parent_name || c.name || ('课程 ' + c.id),
      teacher: c.uname || '',
      done: done,
      total: total,
      pct: total ? Math.round(done / total * 100) : 0,
      weeks: c.weeks || '',
      test_uncommit: +c.test_uncommit_cnt || 0,
      homework_uncommit: +c.homework_uncommit_cnt || 0
    });
  }
  return JSON.stringify(out);
})()
"""


def read_uooc_progress():
    try:
        with open(UOOC_PROGRESS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _scan_uooc_progress():
    """后台标签页调优课接口读课程目录。失败抛异常。"""
    import cdp
    port = _cdp_port()
    b = cdp.connect(cdp.version_info(port)["webSocketDebuggerUrl"])
    tid = None
    try:
        r = b.call("Target.createTarget",
                   {"url": "https://www.uooc.net.cn/home", "background": True})
        tid = (r or {}).get("targetId")
        if not tid:
            raise RuntimeError("打不开后台标签页")
        page = None
        for _ in range(40):
            time.sleep(0.5)
            for t in cdp.list_targets(port):
                if t.get("id") == tid:
                    page = t
                    break
            if page:
                break
        if not page:
            raise RuntimeError("后台标签页没起来")
        c = cdp.connect(page["webSocketDebuggerUrl"])
        try:
            for _ in range(30):
                st = c.call("Runtime.evaluate",
                            {"expression": "document.readyState", "returnByValue": True})
                if ((st or {}).get("result") or {}).get("value") == "complete":
                    break
                time.sleep(0.4)
            rr = c.call("Runtime.evaluate",
                        {"expression": _UOOC_PROGRESS_JS, "awaitPromise": True,
                         "returnByValue": True}, timeout=90)
            res = rr or {}
            if res.get("exceptionDetails"):
                desc = (((res.get("exceptionDetails") or {}).get("exception") or {})
                        .get("description") or "")
                raise RuntimeError(desc[:160] or "读优课课程列表失败")
            raw = (res.get("result") or {}).get("value") or ""
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
        items = json.loads(raw) if raw else []
        if not isinstance(items, list) or not items:
            raise RuntimeError("优课课程列表是空的（可能没登录优课）")
        return items
    finally:
        if tid:
            try:
                b.call("Target.closeTarget", {"targetId": tid})
            except Exception:
                pass
        try:
            b.ws.close()
        except Exception:
            pass


def _uooc_progress_worker():
    try:
        items = _scan_uooc_progress()
        data = {"updated": time.time(),
                "updated_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                "items": items}
        tmp = UOOC_PROGRESS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        sysplat.replace_retry(tmp, UOOC_PROGRESS_PATH)
        with _UOOC_LOCK:
            _UOOC_STATE["err"] = ""
    except Exception as e:
        with _UOOC_LOCK:
            _UOOC_STATE["err"] = str(e)[:160]
    finally:
        with _UOOC_LOCK:
            _UOOC_STATE["running"] = False


def uooc_progress_tick(force=False):
    """返回优课课程进度缓存；缓存过期就起后台线程统计，不阻塞面板请求。"""
    now = time.time()
    cache = read_uooc_progress()
    items = cache.get("items") or []
    updated = float(cache.get("updated") or 0)
    stale = (not items) or (now - updated > UOOC_PROGRESS_TTL)
    note = ""
    with _UOOC_LOCK:
        # 待机态或刚切平台启动缓冲期内不偷偷拉起后台标签页（仅用户手动点刷新 force=True 时执行）
        if (STANDBY["v"] or STOPPED["v"] or not _browser_port_up()) and not force:
            note = "待机中 · 选择平台后自动同步"
        elif now < float(_BOOTING_STATUS.get("until") or 0.0) and not force:
            note = "正在打开平台，稍后自动同步"
        # 独占任务（成绩/作业/讨论）占用浏览器时不抢开后台标签，避免并发干扰 CDP。
        elif LEASE.is_busy() and not force:
            note = "浏览器正被「%s」占用，稍后自动统计" % LEASE.status().get("label", "其他任务")
        elif (not force) and (not _has_active_platform_tab("uooc")):
            note = "优课未登录或未打开，暂不自动同步"
        # 优课统计是开一个后台标签页调接口、读完就关，不碰正在播放的那个标签页，
        # 所以刷课中也可以扫；学习通那套要读课程列表页，仍然等暂停后再扫。
        elif not _UOOC_STATE["running"] and (force or stale) \
                and (force or now - _UOOC_STATE["last_try"] > 30):
            _UOOC_STATE["running"] = True
            _UOOC_STATE["last_try"] = now
            _UOOC_STATE["err"] = ""
            threading.Thread(target=_uooc_progress_worker, daemon=True).start()
    with _UOOC_LOCK:
        running = _UOOC_STATE["running"]
        err = _UOOC_STATE["err"]
    return {"items": items, "updated": updated,
            "updated_str": cache.get("updated_str", ""),
            "stale": stale, "scanning": running, "err": err, "note": note}


def read_ykt_progress():
    try:
        with open(YKT_PROGRESS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _ykt_progress_worker():
    try:
        import yuketang_sync
        res = yuketang_sync.fetch_progress(port=_cdp_port())
        if not res.get("ok"):
            err = (res.get("errors") or [{}])[0].get("msg") or "读取雨课堂课程进度失败"
            with _YKT_LOCK:
                _YKT_STATE["err"] = str(err)[:160]
            return
        new_items = res.get("items") or []
        ok_ids = set(str(x) for x in (res.get("ok_ids") or []))
        old_items = read_ykt_progress().get("items") or []
        old_map = {str(x.get("id")): x for x in old_items if isinstance(x, dict)}
        if not ok_ids and old_items:
            # 这一轮一门课都没读到（多半是正在换页/导航），保留上次的整份数据，
            # 别把看板清成「全部 0 未刷」。
            with _YKT_LOCK:
                _YKT_STATE["err"] = "本次没读到课程（页面正在切换），保留上次进度"
            return
        merged = []
        for it in new_items:
            cid = str((it or {}).get("id") or "")
            if cid in ok_ids:
                merged.append(it)
            elif cid in old_map:
                # 这门这次没抓成功：沿用上次的记录，而不是把它显示成 0
                merged.append(old_map[cid])
            else:
                merged.append(it)
        data = {
            "items": merged,
            "updated": time.time(),
            "updated_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = YKT_PROGRESS_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        sysplat.replace_retry(tmp, YKT_PROGRESS_PATH)
        with _YKT_LOCK:
            _YKT_STATE["err"] = ""
    except Exception as e:
        with _YKT_LOCK:
            _YKT_STATE["err"] = str(e)[:160]
    finally:
        with _YKT_LOCK:
            _YKT_STATE["running"] = False


def ykt_progress_tick(force=False):
    """返回雨课堂课程进度缓存；缓存过期就起后台线程统计，不阻塞面板请求。"""
    now = time.time()
    cache = read_ykt_progress()
    items = cache.get("items") or []
    updated = float(cache.get("updated") or 0)
    stale = (not items) or (now - updated > YKT_PROGRESS_TTL)
    note = ""
    with _YKT_LOCK:
        if (STANDBY["v"] or STOPPED["v"] or not _browser_port_up()) and not force:
            note = "待机中 · 选择平台后自动同步"
        elif now < float(_BOOTING_STATUS.get("until") or 0.0) and not force:
            note = "正在打开平台，稍后自动同步"
        elif LEASE.is_busy() and not force:
            note = "浏览器正被「%s」占用，稍后自动统计" % LEASE.status().get("label", "其他任务")
        elif (not force) and (not _has_active_platform_tab("yuketang")):
            note = "雨课堂未登录或未打开，暂不自动同步"
        elif not _YKT_STATE["running"] and (force or stale) \
                and (force or now - _YKT_STATE["last_try"] > 30):
            _YKT_STATE["running"] = True
            _YKT_STATE["last_try"] = now
            _YKT_STATE["err"] = ""
            threading.Thread(target=_ykt_progress_worker, daemon=True).start()
    with _YKT_LOCK:
        running = _YKT_STATE["running"]
        err = _YKT_STATE["err"]
    return {"items": items, "updated": updated,
            "updated_str": cache.get("updated_str", ""),
            "stale": stale, "scanning": running, "err": err, "note": note}


def _progress_worker():
    """统计线程：成功后原子写缓存；失败把原因留给接口显示。"""
    try:
        items = _scan_course_progress()
        data = {"updated": time.time(),
                "updated_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                "items": items}
        tmp = COURSE_PROGRESS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        sysplat.replace_retry(tmp, COURSE_PROGRESS_PATH)
        with _PROGRESS_LOCK:
            _PROGRESS_STATE["err"] = ""
            _PROGRESS_STATE["cooldown_until"] = 0.0
    except Exception as e:
        _msg = str(e)[:160]
        with _PROGRESS_LOCK:
            _PROGRESS_STATE["err"] = _msg
            # 登录失效：每开一个后台标签，mooc2-ans 都会 302 到 passport2 登录页，
            # 标签关掉后浏览器历史里就留下一条「用户登录」。原来这里冷却 180 秒，
            # 一天下来能攒上百条（2026-11-23 用户截图确认，注释当时写着"10 分钟"，
            # 代码却是 180 秒 —— 两边不一致）。改成 6 小时：期间只在面板上提示
            # 「请重新登录学习通」，用户登录好后点一下刷新（force 绕过冷却）立刻重跑。
            if "登录" in _msg:
                _PROGRESS_STATE["cooldown_until"] = time.time() + 6 * 3600
    finally:
        with _PROGRESS_LOCK:
            _PROGRESS_STATE["running"] = False


def course_progress_tick(force=False):
    """返回课程进度缓存；缓存过期就起后台线程统计，不阻塞面板请求。

    刷课中不主动扫（避免多开标签页干扰驱动挑页），暂停/停止后自动补。
    """
    now = time.time()
    cache = read_course_progress()
    items = cache.get("items") or []
    updated = float(cache.get("updated") or 0)
    stale = (not items) or (now - updated > COURSE_PROGRESS_TTL)
    note = ""
    with _PROGRESS_LOCK:
        if (STANDBY["v"] or STOPPED["v"] or not _browser_port_up()) and not force:
            note = "待机中 · 选择平台后自动同步"
        elif now < float(_BOOTING_STATUS.get("until") or 0.0) and not force:
            note = "正在打开平台，稍后自动同步"
        elif _driver_running() or (driver_alive() and not _driver_paused() and not force):
            note = "刷课中不刷新统计（暂停后自动统计）"
        elif LEASE.is_busy() and not force:
            note = "浏览器正被「%s」占用，稍后自动统计" % LEASE.status().get("label", "其他任务")
        elif (not force) and (not _has_active_platform_tab("chaoxing")):
            note = "学习通未登录或未打开，暂不自动同步"
        elif not _PROGRESS_STATE["running"] and (force or stale) \
                and (force or now >= _PROGRESS_STATE.get("cooldown_until", 0.0)) \
                and (force or now - _PROGRESS_STATE["last_try"] > 30):
            _PROGRESS_STATE["running"] = True
            _PROGRESS_STATE["last_try"] = now
            _PROGRESS_STATE["err"] = ""
            threading.Thread(target=_progress_worker, daemon=True).start()
    with _PROGRESS_LOCK:
        running = _PROGRESS_STATE["running"]
        err = _PROGRESS_STATE["err"]
        _cool = _PROGRESS_STATE.get("cooldown_until", 0.0)
    if _cool > now and err:
        note = err + "（6 小时内不再自动刷新，登录后点刷新即可）"
    # 优课和雨课堂各自独立接口/缓存，合并到同一个响应里，看板不用再多拉一次。
    uo = uooc_progress_tick(force=force)
    ykt = ykt_progress_tick(force=force)
    return {"ok": True, "items": items, "updated": updated,
            "updated_str": cache.get("updated_str", ""),
            "stale": stale, "scanning": running, "err": err, "note": note,
            "uooc": uo.get("items") or [],
            "uooc_updated": uo.get("updated") or 0,
            "uooc_updated_str": uo.get("updated_str") or "",
            "uooc_scanning": bool(uo.get("scanning")),
            "uooc_err": uo.get("err") or "",
            "uooc_note": uo.get("note") or "",
            "yuketang": ykt.get("items") or [],
            "yuketang_updated": ykt.get("updated") or 0,
            "yuketang_updated_str": ykt.get("updated_str") or "",
            "yuketang_scanning": bool(ykt.get("scanning")),
            "yuketang_err": ykt.get("err") or "",
            "yuketang_note": ykt.get("note") or ""}


# ---------------- 答题助手：抓题复制 / 识别填答案 ----------------
# 思路见 文档/抓题填答案-思路备忘.md：不配 API，抓题 → 复制给网页版 DeepSeek →
# 答案粘回来 → 程序填入 → 用户检查后提交。核心 JS 在 quiz_core.js（多策略 DOM，
# 实测校准过再收窄）。
_QUIZ_JS_CACHE = {"v": "", "mtime": 0.0}
# 答题助手支持两家：学习通（chaoxing.com）和优课（uooc.net.cn）。
# 两家题目页都可能是 iframe（学习通 mooc-ans / 优课 /exam/），quiz_core.js
# 在顶层文档里跨同源 iframe 找题，所以这里只要挑对顶层标签页。
QUIZ_HINTS = ("chaoxing.com", "uooc.net.cn")


def _quiz_hint_in(url):
    u = (url or "").lower()
    return any(h in u for h in QUIZ_HINTS)

# 看板服务是多线程的（ThreadingTCPServer），两个答题请求同时进来会互相踩：
# 都要 delete 页面上的 __CX_QUIZ 再重新注入，先注入的会被后一个删掉。
# 答题相关接口一律串行，反正用户不可能同时点两个按钮。
_QUIZ_LOCK = threading.Lock()

# 上次抓到的题目指纹：切章节后学习通的 iframe 要几百毫秒才换过来，用户手快
# 一点抓题，抓到的还是上一套。连续两次内容完全一样就提示（2026-10-28）。
_LAST_EXTRACT = {"hash": "", "ts": 0.0, "src": ""}


def _quiz_serialized(fn):
    def wrap(*a, **kw):
        with _QUIZ_LOCK:
            return fn(*a, **kw)
    wrap.__name__ = getattr(fn, "__name__", "quiz_fn")
    return wrap


def _quiz_js():
    """读 quiz_core.js，按文件修改时间失效。

    以前只在进程里缓存一次：改完 quiz_core.js 不重启看板就还是跑旧脚本，
    表现成「改了没反应 / 时好时坏」（2026-10-28 踩到）。
    """
    path = os.path.join(RES_DIR, "quiz_core.js")
    if not os.path.isfile(path):
        path = os.path.join(APP_DIR, "quiz_core.js")
    try:
        mt = os.path.getmtime(path)
    except Exception:
        mt = 0.0
    if _QUIZ_JS_CACHE["v"] and _QUIZ_JS_CACHE.get("mtime") == mt:
        return _QUIZ_JS_CACHE["v"]
    v = read("quiz_core.js")
    if not v:
        raise RuntimeError("quiz_core.js 不存在")
    _QUIZ_JS_CACHE["v"], _QUIZ_JS_CACHE["mtime"] = v, mt
    return v


# Typr（纯 JS 的 TTF 解析）+ 字形映射表，注入页面后解学习通的字体反爬。
# 映射表来自开源项目 Chaoxing-Exam-Extractor 的 Table.json（2026-10-27 抓取）。
_FONT_LIB = {"js": ""}


def _font_lib_js():
    if _FONT_LIB["js"] is None:
        return ""
    if not _FONT_LIB["js"]:
        typr = read("fonts/TyprMd5.js")
        table = read("fonts/cx_table.json")
        if not typr or not table:
            _FONT_LIB["js"] = None
            return ""
        # 包一层：Typr/md5 放在闭包里，用完把 window.md5 还回去，
        # 免得污染学习通页面自己的 md5。
        _FONT_LIB["js"] = (
            "(function(){var __pmMd5=window.md5;\n" + typr +
            "\nwindow.__CX_TYPR=Typr;window.__CX_MD5=window.md5;"
            "window.__CX_TABLE=" + table + ";window.md5=__pmMd5;})();")
    return _FONT_LIB["js"]


def _ensure_font_lib(conn):
    """同一标签页只注入一次字体库（400KB，别每次抓题都重发）。"""
    r = conn.call("Runtime.evaluate",
                  {"expression": "typeof window.__CX_TABLE!=='undefined'",
                   "returnByValue": True}, timeout=10)
    if ((r or {}).get("result") or {}).get("value") is True:
        return
    lib = _font_lib_js()
    if lib:
        conn.call("Runtime.evaluate", {"expression": lib, "returnByValue": True}, timeout=25)


def _copy_to_clipboard(text):
    """写系统剪贴板。macOS 用 pbcopy，Windows 用 clip。成功返回 True。"""
    import subprocess
    try:
        if sys.platform == "darwin":
            p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
            p.communicate(text.encode("utf-8"))
        elif sys.platform.startswith("win"):
            # clip.exe 按当前 ANSI 代码页读 stdin：中文 Windows 是 GBK，
            # 直接喂 UTF-8 中文会变乱码（2026-10-27）。先按 GBK 写，
            # 编不出来再退回 UTF-8（英文系统下退化但不崩）。
            try:
                payload = text.encode("gbk")
            except UnicodeEncodeError:
                payload = text.encode("utf-8", "replace")
            p = subprocess.Popen(["clip"], stdin=subprocess.PIPE)
            p.communicate(payload)
        else:
            return False
        return p.returncode == 0
    except Exception:
        return False


def _tab_visible(ws_url):
    """这个标签页是不是用户眼前那个。True / False / None（探不出来）。

    后台标签的 document.visibilityState 一律是 hidden —— 这是唯一可靠的
    「用户在看哪一页」判据，比按 URL 猜准得多。
    """
    import cdp
    c = None
    try:
        c = cdp.connect(ws_url)
        r = c.call("Runtime.evaluate",
                   {"expression": "document.visibilityState", "returnByValue": True},
                   timeout=3)
        v = ((r or {}).get("result") or {}).get("value")
        return v == "visible" if isinstance(v, str) else None
    except Exception:
        return None
    finally:
        if c:
            try:
                c.ws.close()
            except Exception:
                pass


def _quiz_eval(expression, timeout=8, skip_empty=False):
    """在学习通标签页里执行一段 JS（自动带上 quiz_core.js），返回 (页签url, 结果串)。

    多个学习通标签时逐个试：答题页（work/exam/mooc-ans）优先，其余按可见性排。
    expression 里可用 __CX_QUIZ。skip_empty=True 时，某页抓不到题就换下一页再试
    （学习通同时开着个人空间/章节页，只看 URL 会挑错）。
    """
    import re
    import cdp
    port = _cdp_port()
    tabs = []
    for t in cdp.list_targets(port):
        if t.get("type") != "page":
            continue
        u = (t.get("url") or "").lower()
        if _quiz_hint_in(u):
            tabs.append(t)
    if not tabs:
        raise RuntimeError("没找到学习通/优课标签页，先在浏览器里打开测验/作业页")
    # 打分挑页：作业/考试页最像题目页；章节页里常嵌测验 iframe，排第二；
    # 个人空间首页、登录页、about:blank 永远没题，压到最后（2026-10-27 实测踩到）。
    def _score(u):
        u = (u or "").lower()
        s = 0
        if "uooc.net.cn" in u:
            # 优课：直接开着的 /exam/ 最准；播放/学习页里会嵌 /exam/ iframe，排第二；
            # 课程主页、"我的课程"列表页永远没题。
            if "/exam/" in u:
                s += 110
            if "learn/index" in u:
                s += 90
            if "home/course" in u:
                s += 20
            if "center/course" in u or u.rstrip("/").endswith("uooc.net.cn/home"):
                s -= 60
        else:
            if re.search(r"dohomework|work/|/exam|tiku|paper", u):
                s += 100
            if "studentstudy" in u:
                s += 60
            if "space/index" in u or "passport" in u or u.startswith("about:"):
                s -= 100
        return -s
    tabs.sort(key=lambda t: (_score(t.get("url")),
                             0 if (t.get("url") or "").startswith("http") else 1,
                             t.get("url") or ""))
    # 只试最像的 4 个：每个卡住要等满 timeout，试太多会让用户干等半分钟。
    tabs = tabs[:4]
    # 用户眼前那个标签才是他现在做的题。学习通多开两个章节页（甚至两个课程）
    # 太常见，光按 URL 挑会抓到另一个标签里那套 —— 表现就是「抓的全是上一套」
    # （2026-10-28）。先探可见性，可见的排最前；探不出来的按原顺序。
    vis = {}
    for t in tabs:
        w = t.get("webSocketDebuggerUrl")
        if w and w not in vis:
            vis[w] = _tab_visible(w)
    tabs.sort(key=lambda t: 0 if vis.get(t.get("webSocketDebuggerUrl")) is True else 1)
    last_err = ""
    tried = []          # 试过哪些标签页：失败时告诉用户在看哪，比自己猜快
    core = _quiz_js()
    for t in tabs:
        u_raw = t.get("url") or ""
        tried.append(re.sub(r"^https?://", "", u_raw).split("?")[0][:46])
        c = None
        try:
            c = cdp.connect(t["webSocketDebuggerUrl"])
            # 字体反爬只有学习通有，优课不用塞这 400KB
            if "chaoxing.com" in u_raw.lower():
                _ensure_font_lib(c)
            # 先删掉页面里可能残留的旧 __CX_QUIZ：quiz_core.js 开头是
            # 「已存在就 return」，不删的话改了 core 也要用户手动刷新页面才生效。
            r = c.call("Runtime.evaluate",
                       {"expression": "try{delete window.__CX_QUIZ;}catch(e){}\n" +
                                      core + "\n;" + expression,
                        "returnByValue": True},
                       timeout=timeout)
            val = ((r or {}).get("result") or {}).get("value")
            if val is None:
                ex = ((r or {}).get("exceptionDetails") or {}).get("text") or "脚本没返回"
                last_err = str(ex)[:160]
                continue
            if skip_empty:
                try:
                    d = json.loads(val)
                except Exception:
                    d = None
                if isinstance(d, dict):
                    n = d.get("count")
                    if n is None and isinstance(d.get("res"), dict):
                        n = d["res"].get("count")
                    if n == 0:
                        last_err = "这个标签页没抓到题"
                        continue
            return t.get("url") or "", val
        except Exception as e:
            last_err = str(e)[:160]
        finally:
            if c:
                try:
                    c.ws.close()
                except Exception:
                    pass
    detail = ("；试过：" + " / ".join(tried[:4])) if tried else ""
    raise RuntimeError("学习通/优课标签页都试过了，没拿到结果：" + (last_err or "未知原因") + detail)


def _open_section_js(name):
    """在课程目录里找到目标那一节，返回它的屏幕坐标（学习通目录不认 el.click()，
    必须像驱动那样发真实鼠标事件，2026-10-28 实测）。

    两个坑：① 目标可能在折叠的章里，得先把章标题点开；
    ② scrollIntoView 之后页面还在动，立刻取坐标会点到隔壁（实测点 1.3 落到 1.2），
    所以等 250ms 再取，并用 elementFromPoint 校验这一点确实压在目标上。
    """
    helper = ""
    try:
        from platforms import chaoxing as cx
        helper = cx.CATALOG_HELPER
    except Exception:
        helper = ""
    return ("new Promise(function(resolve){\n" + helper + "\n"
            "  var want = " + json.dumps(name, ensure_ascii=False) + ";\n"
            "  /* 学习通会弹「还有任务点未完成」的透明遮罩，盖住整个目录，\n"
            "     导致坐标点击全落在遮罩上（实测点不动任何节，2026-10-28）。先关掉。*/\n"
            "  var masks = document.querySelectorAll('.maskDiv, .mask, .layui-layer-shade');\n"
            "  for (var mi = 0; mi < masks.length; mi++) {\n"
            "    try { masks[mi].style.display = 'none'; } catch (e) {}\n"
            "  }\n"
            "  try { document.body.style.overflow = ''; } catch (e) {}\n"
            "  function box(e){ var r = e.getBoundingClientRect(); "
            "return (r.width > 2 && r.height > 2) ? r : null; }\n"
            "  var nodes = cNodes() || [], target = null, hit = '';\n"
            "  for (var i = 0; i < nodes.length; i++) {\n"
            "    var n = cName(nodes[i]);\n"
            "    if (!n) continue;\n"
            "    if (n.indexOf(want) < 0 && want.indexOf(n) < 0) continue;\n"
            "    target = nodes[i]; hit = n; break;\n"
            "  }\n"
            "  if (!target) { resolve(null); return; }\n"
            "  if (!box(target)) {\n"
            "    var hs = document.querySelectorAll('.posCatalog_level, .firstLayer, "
            ".catalog_level, h3.posCatalog_title');\n"
            "    for (var k = 0; k < hs.length; k++) { try { hs[k].click(); } catch (e) {} }\n"
            "  }\n"
            "  try { target.scrollIntoView({block: 'center'}); } catch (e) {}\n"
            "  setTimeout(function(){\n"
            "    /* 点节点中心的空白不触发跳转：要落在里面的 <a> 上（驱动也这么点）*/\n"
            "    var a = target.querySelector('a[href*=\"getTeacherAjax\"]')"
            " || target.querySelector('a[aria-label]')"
            " || target.querySelector('a') || target;\n"
            "    var r = box(a) || box(target);\n"
            "    if (!r) { resolve(null); return; }\n"
            "    var cx = r.left + r.width / 2, cy = r.top + r.height / 2;\n"
            "    var offs = [0, -6, 6, -12, 12], pick = null;\n"
            "    for (var j = 0; j < offs.length; j++) {\n"
            "      var el = document.elementFromPoint(cx, cy + offs[j]);\n"
            "      if (el && (el === a || a.contains(el) || el === target || target.contains(el))) {\n"
            "        pick = {x: Math.round(cx), y: Math.round(cy + offs[j])}; break;\n"
            "      }\n"
            "    }\n"
            "    if (!pick) pick = {x: Math.round(cx), y: Math.round(cy)};\n"
            "    pick.name = hit;\n"
            "    pick.nodeId = (target.id || '');\n"
            "    resolve(pick);\n"
            "  }, 420);\n"
            "})")


def _click_at(conn, x, y):
    """按驱动的做法发一整套鼠标事件：先 move 再 press/release。
    只发 press/release 时学习通目录不响应（实测点了原地不动，2026-10-28）。"""
    x, y = int(x), int(y)
    conn.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y},
              timeout=10)
    time.sleep(0.06)
    conn.call("Input.dispatchMouseEvent",
              {"type": "mousePressed", "x": x, "y": y, "button": "left",
               "buttons": 1, "clickCount": 1}, timeout=10)
    time.sleep(0.07)
    conn.call("Input.dispatchMouseEvent",
              {"type": "mouseReleased", "x": x, "y": y, "button": "left",
               "buttons": 0, "clickCount": 1}, timeout=10)


def _refind_section(conn, tab, name):
    """重新算一次目标坐标（点过一轮后目录可能滚动了，旧坐标不能再用）。"""
    try:
        r = conn.call("Runtime.evaluate",
                      {"expression": _open_section_js(name),
                       "awaitPromise": True, "returnByValue": True}, timeout=25)
        return ((r or {}).get("result") or {}).get("value") or None
    except Exception:
        return None


@_quiz_serialized
def quiz_open(name):
    """看板上点「打开」：在浏览器里点开那一节（章节测验/作业），省得自己去翻目录。"""
    name = str(name or "").strip()
    if not name:
        return {"ok": False, "msg": "缺任务名"}
    import cdp
    port = _cdp_port()
    all_tabs = [t for t in cdp.list_targets(port)
                if t.get("type") == "page" and _quiz_hint_in(t.get("url") or "")]
    tabs = [t for t in all_tabs if "chaoxing.com" in (t.get("url") or "").lower()]
    if not tabs:
        if any("uooc.net.cn" in (t.get("url") or "").lower() for t in all_tabs):
            return {"ok": False,
                    "msg": "优课的测验/作业要先在浏览器里点开（课程页 → 测验/作业 → 前往），再点「抓题并复制」"}
        return {"ok": False, "msg": "没找到学习通/优课标签页，先打开课程目录页"}
    tabs.sort(key=lambda t: (0 if "studentstudy" in (t.get("url") or "") else 1,
                             t.get("url") or ""))
    js = _open_section_js(name)
    last = ""
    for t in tabs:
        c = None
        try:
            c = cdp.connect(t["webSocketDebuggerUrl"])
            try:
                c.call("Page.bringToFront", {}, timeout=10)
            except Exception:
                pass
            r = c.call("Runtime.evaluate",
                       {"expression": js, "awaitPromise": True,
                        "returnByValue": True}, timeout=25)
            v = ((r or {}).get("result") or {}).get("value")
            if not v:
                last = "这页目录里没有「%s」" % name
                continue
            p = v
            want_id = str(p.get("nodeId") or "").replace("cur", "")
            # 点完必须核对真的跳过去了：目录是长列表，坐标偏一点就点到隔壁
            # （实测点 5.3 落到 3.3）。不对就重取坐标再点一次，还不对就如实报错。
            for attempt in (1, 2):
                _click_at(c, p["x"], p["y"])
                time.sleep(1.3)
                if not want_id:
                    break
                r2 = c.call("Runtime.evaluate",
                            {"expression": "location.href", "returnByValue": True},
                            timeout=10)
                cur = ((r2 or {}).get("result") or {}).get("value") or ""
                if want_id in cur:
                    # 手动答题期间必须让驱动停下：它遇到测验会当成「无视频任务」
                    # 标记失败并切到下一节，直接把正在答的页面抢走（2026-10-28 实测）。
                    paused = False
                    try:
                        paused = bool(write_control("pause"))
                    except Exception:
                        paused = False
                    return {"ok": True, "msg": "已打开 " + p["name"],
                            "hit": p["name"], "url": cur, "paused": paused}
                if attempt == 1:
                    p = _refind_section(c, t, name) or p
            return {"ok": False,
                    "msg": "点到了别的节（%s 没跳过去），你在浏览器里手动点一下更稳" % name}
        except Exception as e:
            last = str(e)[:120]
        finally:
            if c:
                try:
                    c.ws.close()
                except Exception:
                    pass
    return {"ok": False, "msg": last or "没找到那一节"}


def _read_clipboard():
    """读系统剪贴板（「粘贴剪贴板」按钮用）。读不到就返回空串。"""
    import subprocess
    try:
        if sys.platform == "darwin":
            p = subprocess.run(["pbpaste"], capture_output=True, timeout=5)
            return p.stdout.decode("utf-8", "replace")
        if sys.platform.startswith("win"):
            # 中文 Windows 上 PowerShell 默认按 GBK 输出，先掰成 UTF-8 再读
            p = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
                 "Get-Clipboard -Raw"],
                capture_output=True, timeout=8)
            return p.stdout.decode("utf-8", "replace")
        return ""
    except Exception:
        return ""


def _quiz_guide():
    """给 AI 的格式要求。按题型分开交代：只写「1.B 2.ACD」一个示例时，
    模型对填空/简答会自由发挥，简答题经常只回三五个字（2026-10-28 改）。"""
    return ("下面是我的测验题。请按题号逐条回答，不要解释、不要复述题目：\n"
            "· 单选 / 判断：只给字母或对错，如 1.B  3.对\n"
            "· 多选：字母连写，如 2.ACD\n"
            "· 填空：按空的顺序用 | 分隔，如 4.线粒体|细胞质\n"
            "· 简答：写一段能直接交上去的完整答案（分点、80 字以上），不要只给要点\n"
            "一行一题，格式如：5.（答案正文）\n\n")


def _strip_guide(text):
    """剥掉开头叠加的格式说明，让「手动粘题目」变成幂等操作。

    踩过的坑（2026-10-28 P0）：这个按钮原来无脑「引导语 + 剪贴板」，用户点第二次
    就把上一次的结果再包一层，连点几次剪贴板里只剩一堆重复的格式说明、题目全被
    挤到后面，粘给 AI 的是一屏「请按题号逐条回答」。
    """
    t = text or ""
    head = _quiz_guide().strip()
    for _ in range(50):          # 防御性上限，别在异常数据上转死
        s = t.lstrip()
        if head and s.startswith(head):
            t = s[len(head):].lstrip("\n")
            continue
        # 兜底：老版本引导语文字不同，凡是以这句开头的整段都算引导语
        if s.startswith("下面是我的测验题"):
            k = s.find("\n\n")
            if k > 0:
                t = s[k:].lstrip("\n")
                continue
        break
    return t


def _looks_like_answer_text(text):
    """剪贴板里装的到底是题目还是答案。

    抓题和复制答案共用剪贴板，用户换下一套时手一抖就把上一套的答案当题目包一遍，
    结果发给 AI 的是「下面是测验题：1.B 2.A 3.B」—— AI 只能胡答（2026-10-28 实测）。
    判据：有多行「题号 + 纯字母 / 对错」且没有题干文字。
    """
    import re
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    numbered = [ln for ln in lines if re.match(r"^\d{1,3}\s*[.、．:：)）]", ln)]
    if len(numbered) < 2:
        return False
    pat = re.compile(r"^\d{1,3}\s*[.、．:：)）]\s*"
                     r"([A-Za-z]{1,6}|对|错|正确|错误|√|×|T|F)\s*$")
    hit = sum(1 for ln in numbered if pat.match(ln))
    return hit >= len(numbered) * 0.6


@_quiz_serialized
def quiz_wrap_clip():
    """手动模式：剪贴板里已经是用户自己复制的题目 → 加上格式要求再写回剪贴板。
    抓题失败（选择器没命中、页面特殊）时靠这个兜底，流程不用断。"""
    raw = _read_clipboard().strip()
    if not raw:
        return {"ok": False, "msg": "剪贴板是空的：先在浏览器里选中题目复制，再点这个"}
    body = _strip_guide(raw)
    if not body.strip():
        return {"ok": False, "msg": "剪贴板里只有格式说明、没有题目 —— 先去浏览器复制题目"}
    # 是答案就不是题目：不能包，更不能写回剪贴板（会把用户下一步要粘的答案冲掉）
    if _looks_like_answer_text(body):
        return {"ok": False, "is_answer": True,
                "msg": "剪贴板里是答案（1.B 2.A 这种），不是题目 —— 先回浏览器复制题目，或直接用「抓题并复制」"}
    if len(body) > 40000:
        body = body[:40000]
    full = _quiz_guide() + body
    clipped = _copy_to_clipboard(full)
    return {"ok": True, "text": full, "body": body, "clipped": clipped,
            "msg": "已加上格式要求" if clipped else "写剪贴板失败，手动复制下面文本"}


def _pause_driver_quietly():
    """答题期间让自动刷课停下：驱动遇到测验会当成「无视频任务」标记失败并切到
    下一节，直接把正在做的页面抢走。只有它真在干活时才写暂停，否则会把下次
    启动也弄成暂停态。"""
    try:
        if _driver_running():
            return bool(write_control("pause"))
    except Exception:
        pass
    return False


def _quiz_extract_once():
    """抓一次题（不重试）。"""
    paused = _pause_driver_quietly()
    # 一次 evaluate 同时拿结构化结果、格式化文本和字体 CSS：多次抓题会多扫一遍
    # DOM，动态加载时两边还可能对不上（2026-10-27）。
    url, raw = _quiz_eval(
        "(function(){var f=__CX_QUIZ.fontCSS();var r=__CX_QUIZ.extractDeep();"
        "return JSON.stringify({res:r,text:__CX_QUIZ.format(r),hasf:!!f,"
        "fm:__CX_QUIZ.fontMap(f)});})()",
        skip_empty=True)
    data = json.loads(raw)
    res = data.get("res") or {}
    text = data.get("text") or ""
    if not res.get("count"):
        return {"ok": False, "msg": "这个页面没抓到题（要停在测验/作业题目页）",
                "url": url, "questions": []}

    # 学习通用 font-cxsecret 把题干画成生僻字（DOM 里是错的字）。Typr 算字形路径
    # 指纹（md5 取后 8 位）查内置映射表还原，对字形的微小位移不敏感。
    fm = data.get("fm") or {}
    fmap = fm.get("m") or {}
    font_miss = int(fm.get("miss") or 0)
    # 页面上有加密字体、却一个字都没解出来 → 多半是字体表没带上（打包漏文件），
    # 这种情况必须明确告诉用户，不能把乱码当正常结果复制出去。
    font_broken = bool(data.get("hasf")) and not fmap
    if fmap:
        def _dec(s):
            return "".join(fmap.get("%04X" % ord(c), c) for c in (s or ""))
        for q in res.get("questions") or []:
            q["stem"] = _dec(q.get("stem"))
            for o in q.get("options") or []:
                o["text"] = _dec(o.get("text"))
        text = _dec(text)

    # 引导语按题型分开交代（见 _quiz_guide 的注释）
    guide = _quiz_guide()
    full = guide + text
    clipped = _copy_to_clipboard(full)
    types = {}
    for q in res.get("questions") or []:
        k = q.get("type") or "?"
        # 原本 types.get(k)+1，首次遇到某题型就是 None+1 → TypeError，
        # 抓题成功也整个接口报错（2026-10-27 修）。
        types[k] = types.get(k, 0) + 1
    # 与上一次抓到的内容完全一样 → 多半是页面还没切到新题，或者点了两次同一个。
    # 不拦着用户，只如实告诉他，否则他会以为程序坏了。
    import hashlib
    h = hashlib.md5((text or "").encode("utf-8")).hexdigest()
    now = time.time()
    prev_ts = float(_LAST_EXTRACT.get("ts") or 0)
    prev_src = _LAST_EXTRACT.get("src") or ""
    src = res.get("src") or ""
    same = bool(_LAST_EXTRACT.get("hash")) and _LAST_EXTRACT.get("hash") == h \
        and (now - prev_ts) < 300
    gap = (now - prev_ts) if prev_ts else 0.0
    _LAST_EXTRACT.update(hash=h, ts=now, src=src)
    # 抓到的题目属于哪一节：题目 iframe 的 knowledgeid 必须等于页面 URL 的
    # chapterId。不相等 = 抓到的是别节残留的旧 iframe，用户眼前根本不是这套
    # （2026-10-28 实测：页面显示 18 题，程序抓到上一节的 25 题，用户直接懵）。
    import re as _re2
    page_ch = (_re2.search(r"chapterId=(\d+)", url or "") or [None, ""])[1]
    q_know = (_re2.search(r"knowledgeid=(\d+)", src) or [None, ""])[1]
    mismatch = bool(page_ch and q_know and page_ch != q_know)
    return {"ok": True, "url": url, "count": res.get("count"),
            "questions": res.get("questions"), "text": full,
            # body = 只有题目（不含格式说明）。看板预览区显示这个，用户一眼看到
            # 的是题，而不是一屏「请按题号逐条回答」（2026-10-28）。
            "body": text,
            "clipped": clipped, "types": types,
            "font_fixed": bool(fmap), "font_miss": font_miss,
            "font_broken": font_broken, "driver_paused": paused,
            # src = 题目所在 iframe 的 URL，切节后它才会变；gap = 距上次抓题的秒数
            "same_as_last": same, "src": src, "prev_src": prev_src, "gap": gap,
            "mismatch": mismatch, "page_ch": page_ch, "quiz_know": q_know,
            # dropped = 页面上同时挂着的旧题区数量（切节残留），已忽略不抓
            "dropped": int(res.get("dropped") or 0)}


@_quiz_serialized
def quiz_extract():
    """抓题 → 解字体反爬 → 格式化 → 复制剪贴板。

    学习通切章节后 iframe 要缓一下才换成新题，用户手快就抓到上一套。
    发现这次和上一套一字不差时，等一会儿再抓 —— 变了就用新的，省得用户
    自己反复点。但「本来就是同一套题重抓」不该陪着白等，用两个信号区分：
      · gap 很小（刚抓过又点）且题目 iframe 的 URL 没变 → 就是同一套，直接返回
      · 隔了一会儿才点（用户去做下一套了）→ 最多等 3 秒，内容一变立刻返回
    """
    first = _quiz_extract_once()
    if not first.get("ok"):
        return first
    # ① 抓到的题属于别的章节：切节瞬间旧 iframe 还在，用户眼前已经是新那套。
    #    这是最坑的一种 —— 题数、内容全对，但不是这一页的。等它换过来。
    if first.get("mismatch"):
        best = first
        for _ in range(5):
            time.sleep(0.7)
            again = _quiz_extract_once()
            if again.get("ok") and not again.get("mismatch"):
                again["waited"] = True
                return again
            if again.get("ok"):
                best = again
        best["stale"] = True
        return best
    # ② 内容跟上次一字不差：同一套题重抓就立刻返回，隔了一会儿才点就等它换
    if not first.get("same_as_last"):
        return first
    quick = first.get("gap", 0) < 15 and (first.get("src") or "") == (first.get("prev_src") or "")
    if quick:
        return first
    best = first
    for _ in range(4):
        time.sleep(0.7)
        again = _quiz_extract_once()
        if again.get("ok"):
            best = again
            if not again.get("same_as_last"):
                again["waited"] = True
                return again
    # 等了 3 秒还是老一套：页面没换过来，或者用户就在重看同一套。
    best["stale"] = True
    return best


@_quiz_serialized
def quiz_fill(answers):
    """把「1.B 2.ACD 3.对」这种文本填进页面。返回每题结果。"""
    if not isinstance(answers, str) or not answers.strip():
        return {"ok": False, "msg": "答案内容是空的"}
    paused = _pause_driver_quietly()
    # 选项文字可能是混淆字（判断题的「对/错」也会），把码位→真字表一起带进去，
    # 否则点不到选项。找 DOM 元素仍用页面原文。
    try:
        _, raw = _quiz_eval("JSON.stringify(__CX_QUIZ.fontMap(__CX_QUIZ.fontCSS()))")
        dec = (json.loads(raw) or {}).get("m") or {}
    except Exception:
        dec = {}
    url, raw = _quiz_eval(
        "JSON.stringify(__CX_QUIZ.fill(" + json.dumps(answers) + "," +
        json.dumps(dec, ensure_ascii=False) + "))",
        skip_empty=True)
    res = json.loads(raw)
    res["ok"] = True
    res["url"] = url
    res["driver_paused"] = paused
    # 连续做题最容易犯的错：把上一套题的答案粘到这一套上。题号碰巧能对上，
    # 内容全错（2026-10-28 实测：15 题的答案被粘到 14 题那页）。这里做一次体检。
    try:
        import re as _re
        page_n = int(res.get("count") or 0)
        nums = sorted({int(n) for n in _re.findall(
            r"(?m)(?:^|[\s,，;；、|])(\d{1,3})\s*[.、．:：)）]", answers)})
        warn = ""
        if nums and page_n:
            if max(nums) > page_n:
                warn = ("答案里有第 %d 题，这页只有 %d 题 —— 可能粘的是上一套题的答案"
                        % (max(nums), page_n))
            elif page_n - len(nums) > 2:
                # 少一两条通常是用户故意只补几题（比如只剩第 16 题没填），别报红字。
                # 差得多才是漏了整套答案的一部分。
                warn = "这页 %d 题，答案里只有 %d 条，还有 %d 题没答案" % (
                    page_n, len(nums), page_n - len(nums))
        res["warn"] = warn
    except Exception:
        res["warn"] = ""
    return res


# ---- 优课讨论自动作答（discuss.py）------------------------------------------
# 一轮要连浏览器、等 DeepSeek 出答案、再等冷却，几十秒到几分钟，绝不能同步等：
# 前端点一下立刻返回，进度写 discuss_state.json，看板轮询它。
_DISCUSS = {"busy": False, "started": 0.0, "round": 0, "last": {}, "loop": False,
            "fetching": False,
            "targeted": {"stage": "", "course_id": "", "index": 0, "total": 0, "results": []}}
_DISCUSS_LOCK = threading.Lock()


def _live_uooc_course():
    """轻量探测当前调试浏览器里打开的优课课程（仅读 /json/list，不碰 DOM、不阻塞）。"""
    try:
        import urllib.request as _ur
        import discuss
        import grades
        port = _cdp_port()
        op = _ur.build_opener(_ur.ProxyHandler({}))
        with op.open("http://127.0.0.1:%d/json/list" % port, timeout=0.8) as r:
            tabs = json.loads(r.read().decode("utf-8", "replace") or "[]")
        if not isinstance(tabs, list):
            return None
        return discuss.detect_open_course(tabs, names=grades.local_names())
    except Exception:
        return None


def discuss_state():
    import discuss
    st = discuss.read_state()
    st["busy"] = _DISCUSS["busy"]
    st["started"] = _DISCUSS["started"]
    st["conf"] = discuss.load_conf()
    st["last"] = _DISCUSS["last"]
    # 答过几帖：看板上显示「已答 N 帖」，也让用户知道查重有据可依
    try:
        st["history_count"] = len(discuss.history_read()["items"])
    except Exception:
        st["history_count"] = 0
    st["round"] = _DISCUSS["round"]
    st["loop"] = bool(_DISCUSS.get("loop"))   # 连轮模式：前端好显示「自动连轮中」
    st["fetching"] = bool(_DISCUSS.get("fetching"))
    st["targeted"] = dict(_DISCUSS.get("targeted") or {})
    st["current_course"] = _live_uooc_course()
    st["needs_login"] = bool(st.get("needs_login") or st.get("phase") == "login"
                             or (st.get("last") or {}).get("needs_login"))
    # 成绩缓存的年龄：界面要写「成绩读于 14:02（可复用）」，别让用户以为每次都在重抓
    try:
        import grades
        st["grades_age"] = grades.cache_age()
    except Exception:
        st["grades_age"] = None
    # 综合讨论自动发表的进度快照（课程数 / 每课进度 / 总进度 / 本轮配置）。
    # 和上面的状态一起轮询，前端拿同一份数据画进度条、和发表记录对数。
    try:
        import discuss_cycle
        st["progress"] = discuss_cycle.progress_read()
    except Exception:
        st["progress"] = {}
    # 若外层在跑定向讨论且状态文件还没写入 task_total，用 targeted 快照兜底，
    # 保证左侧状态卡与置顶小窗在各种讨论模式下都能显示真实条数与百分比。
    tg = st.get("targeted") or {}
    if st["busy"] and not int(st.get("task_total") or 0):
        if int(tg.get("total") or 0) > 0:
            done_n = int(tg.get("index") or 0)
            tot_n = int(tg.get("total") or 0)
            st["task_mode"] = "targeted"
            st["task_done"] = done_n
            st["task_total"] = tot_n
            st["task_pct"] = round(done_n * 100.0 / tot_n) if tot_n else -1
        else:
            pt = (st.get("progress") or {}).get("total") or {}
            if int(pt.get("need") or 0) > 0:
                done_n = int(pt.get("posted") or 0)
                tot_n = int(pt.get("need") or 0)
                st["task_done"] = done_n
                st["task_total"] = tot_n
                st["task_pct"] = round(done_n * 100.0 / tot_n) if tot_n else -1
    return st


def _discuss_worker(submit, dry, force=False, mode="once", courses=None,
                    order="asc", direction="new_first", reuse_sec=None,
                    loop=False, targets=None, course_id="", global_hint="",
                    ignore_dup=False):
    import discuss
    try:
        # 驱动会把讨论页当成「无视频任务」抢着切走，暂停由 run_once 自己做。
        # 2026-11-10 修：这里原来也调了一次 _pause_driver_quietly()，导致
        # run_once 读到的暂停前状态永远是 "paused"，失败后就不会把刷课放回去
        # （刷课卡在暂停态，用户点开始以为坏了）。
        conf = discuss.load_conf()
        if mode == "cycle":
            # 综合讨论+随堂讨论自动发表：取成绩（优先复用缓存）→ 按进度排序 →
            # 按方向逐名学生发，进度和发表记录由 discuss_cycle 自己写盘，
            # 前端轮询 /discuss/state。
            # 2026-11-12：跑完一轮不再停手 —— 用户要求自动连轮，直到发满、
            # 连着两轮颗粒无收、出错或点了停止。
            import discuss_cycle
            gap = 60
            try:
                gap = max(15, int(conf.get("ds_round_gap") or 60))
            except (TypeError, ValueError):
                gap = 60
            _DISCUSS["loop"] = bool(loop)
            fruitless = 0
            while True:
                r = discuss_cycle.run_cycle(conf, submit=True, dry=dry,
                                            order=order, direction=direction,
                                            only=courses or None,
                                            reuse_sec=reuse_sec)
                _DISCUSS["last"] = {k: v for k, v in r.items() if k in
                                    ("ok", "stage", "msg", "driver_paused",
                                     "posted", "left", "pct", "stopped",
                                     "halt_reason", "grades_reused", "needs_login")}
                if not r.get("ok") or r.get("stopped") or r.get("needs_login"):
                    break                      # 出错 / 掉登录 / 你点了停止 → 收
                left = int(r.get("left") or 0)
                posted = int(r.get("posted") or 0)
                if left <= 0:
                    break                      # 发满了，收工
                if r.get("halt_reason"):
                    break                      # 防刷屏闸落下来了，别顶着继续
                if posted <= 0:
                    fruitless += 1
                    if fruitless >= 2:         # 连着两轮颗粒无收，别空转刷日志
                        discuss.write_state(
                            phase="error", stage="cycle_gap",
                            msg="连着两轮一条都没发出去，自动连轮停了——"
                                "多半是剩下的帖子都回不了，去讨论页看一眼")
                        break
                else:
                    fruitless = 0
                if not _DISCUSS.get("loop"):
                    break
                # 轮间歇一会儿再开下一轮；期间点「停止」立即收
                discuss.write_state(phase="pacing", stage="cycle_gap",
                                    msg="这轮发了 %d 条，还剩 %d 条；歇 %d 秒"
                                        "自动开下一轮（点停止就不再连）"
                                        % (posted, left, gap))
                t0 = time.time()
                gap_stop = False
                while time.time() - t0 < gap:
                    if not _DISCUSS.get("loop"):
                        gap_stop = True
                        break
                    try:
                        if float(discuss.read_state().get("stop_ts") or 0) > t0:
                            gap_stop = True
                            break
                    except Exception:
                        pass
                    time.sleep(1.0)
                if gap_stop:
                    discuss.write_state(phase="error", stage="cycle_gap",
                                        msg="已停止：下一轮没开（你点了停止）")
                    break
        elif mode == "to_full":
            r = discuss.run_to_full(conf, submit=submit, dry=dry,
                                    only=courses or None)
            _DISCUSS["last"] = {k: v for k, v in r.items() if k in
                                ("ok", "stage", "msg", "driver_paused",
                                 "posted", "delta_score", "needs_login")}
        elif mode == "targeted":
            # 定向讨论：暂停/恢复由 discuss_targeted.run_targeted 顶层统一做，
            # worker 这里绝不再暂停（双重暂停会让失败后刷课卡死）。
            import discuss_targeted
            import grades
            tg_cname = grades.local_names().get(str(course_id or ""), "") or (
                ("课程 %s" % course_id) if course_id else "")
            with _DISCUSS_LOCK:
                _DISCUSS["targeted"] = {"stage": "running", "course_id": str(course_id or ""),
                                        "index": 0, "total": len(targets or []), "results": []}
            discuss.begin_run()
            discuss.write_state(phase="running", stage="targeted",
                                step="targeted", step_msg="开始定向处理",
                                msg="定向讨论开始：%d 条" % len(targets or []),
                                task_mode="targeted", task_course=tg_cname,
                                task_course_id=str(course_id or ""),
                                task_item="0/%d 条" % len(targets or []),
                                task_done=0, task_total=len(targets or []),
                                task_pct=0 if targets else 100)

            def _on_targeted(snap):
                idx_n = int(snap.get("targeted_index") or 0)
                tot_n = int(snap.get("targeted_total") or 0)
                with _DISCUSS_LOCK:
                    _DISCUSS["targeted"].update({
                        "stage": snap.get("targeted_stage") or "",
                        "course_id": str(course_id or ""),
                        "index": idx_n,
                        "total": tot_n,
                        "results": list(snap.get("targeted_results") or []),
                    })
                try:
                    discuss.write_state(
                        task_mode="targeted", task_course=tg_cname,
                        task_course_id=str(course_id or ""),
                        task_item="第 %d/%d 条" % (idx_n, tot_n),
                        task_done=idx_n, task_total=tot_n,
                        task_pct=round(idx_n * 100.0 / tot_n) if tot_n else 100)
                except Exception:
                    pass

            r = discuss_targeted.run_targeted(
                targets or [], course_id=course_id or "",
                global_hint=global_hint or "", submit=submit,
                ignore_dup=ignore_dup, on_progress=_on_targeted)
            _DISCUSS["last"] = {k: v for k, v in r.items() if k in
                                ("ok", "stage", "msg", "driver_paused",
                                 "total", "done", "posted", "needs_login")}
        else:
            r = discuss.run_once(conf, submit=submit, dry=dry, force=force)
            _DISCUSS["last"] = {k: v for k, v in r.items() if k in
                                ("ok", "stage", "msg", "answer", "question",
                                 "driver_paused", "submit_ok", "submit_reason",
                                 "page_notice", "stopped", "needs_login")}
    except Exception as e:
        _DISCUSS["last"] = {"ok": False, "stage": "worker", "msg": str(e)[:300]}
        try:
            discuss.write_state(phase="error", stage="worker", msg=str(e)[:300])
        except Exception:
            pass
    finally:
        _lease_beat_stop("discuss_run")
        LEASE.release("discuss_run")
        with _DISCUSS_LOCK:
            _DISCUSS["busy"] = False
            _DISCUSS["loop"] = False


def discuss_run(submit=False, dry=False, force=False, mode="once", courses=None,
                order="asc", direction="new_first", reuse_sec=None, loop=False,
                targets=None, course_id="", global_hint="", ignore_dup=False):
    """起后台线程跑一轮 / 整批刷满 / 综合讨论循环发表 / 定向勾选。正在跑就不重复起。

    loop=True（cycle 模式）：一轮跑完歇 ds_round_gap 秒自动开下一轮，
    直到发满、出错、连着两轮颗粒无收或点了停止。
    """
    with _DISCUSS_LOCK:
        if _DISCUSS["busy"]:
            return {"ok": False, "msg": "上一轮还没跑完，等它结束"}
        try:
            LEASE.try_acquire("discuss_run")
        except LeaseBusyError as e:
            return {"ok": False, "msg": e.msg}
        _DISCUSS["busy"] = True
        _DISCUSS["started"] = time.time()
        _DISCUSS["round"] += 1
        _DISCUSS["last"] = {}
        _DISCUSS["loop"] = bool(loop) if mode == "cycle" else False
    _th = threading.Thread(target=_discuss_worker,
                           args=(bool(submit), bool(dry), bool(force), mode, courses,
                                 order, direction, reuse_sec, bool(loop), targets,
                                 str(course_id or ""), str(global_hint or ""),
                                 bool(ignore_dup)),
                           daemon=True)
    _th.start()
    # 心跳带「线程还活着吗」：worker 死在没走 finally 的路径上时，
    # 租约 120 秒内会被回收，看板不会永久卡在「浏览器被占用」。
    _lease_beat_start("discuss_run", _th.is_alive)
    if mode == "cycle":
        return {"ok": True, "msg": "已开始（按进度顺序自动发表）"}
    if mode == "to_full":
        return {"ok": True, "msg": "已开始（按成绩刷，单条分值低的课只保证参与）"}
    if mode == "targeted":
        return {"ok": True, "msg": "已开始（只处理勾选的话题）"}
    return {"ok": True, "msg": "已开始（%s）" % ("只试通道，不写页面" if dry else
                                                ("填完自动发表" if submit else "填完停手"))}


def discuss_stop():
    """请求停止：只写一个时间戳，跑着的线程在等待点自己退出。

    不杀线程 —— 它可能正握着 CDP 连接或刚把答案写进输入框，
    硬中断会留下半截状态。最多 1.2 秒就退出。
    """
    import discuss
    if not _DISCUSS["busy"]:
        return {"ok": False, "msg": "现在没有在跑的讨论任务"}
    _DISCUSS["loop"] = False          # 连轮模式下：这轮跑完不再自动开下一轮
    ok = discuss.request_stop()
    return {"ok": bool(ok), "msg": "已请求停止，几秒内结束" if ok else "写不进状态文件"}


def discuss_topics_response(course_id, board="com", max_pages=15):
    """/discuss/topics 的纯逻辑，便于单测；路由层禁止再暂停驱动。

    拉取期间同时占讨论锁与全局浏览器租约锁，避免与成绩/作业刷新并发抢 tab。
    """
    with _DISCUSS_LOCK:
        if _DISCUSS["busy"]:
            return 409, {"ok": False, "msg": "讨论任务运行中，请先停止"}
        try:
            LEASE.try_acquire("discuss_topics")
        except LeaseBusyError as e:
            return 409, {"ok": False, "msg": e.msg}
        _DISCUSS["busy"] = True
        _DISCUSS["fetching"] = True
        _DISCUSS["loop"] = False
        _DISCUSS["started"] = time.time()
        _DISCUSS["last"] = {"stage": "fetching", "msg": "拉取话题中"}
    import discuss_targeted
    _lease_beat_start("discuss_topics")
    try:
        data = discuss_targeted.fetch_course_topics(str(course_id or ""),
                                                    board or "com", max_pages)
        return 200, data
    except Exception as e:
        return 200, {"ok": False, "msg": str(e)[:200]}
    finally:
        _lease_beat_stop("discuss_topics")
        LEASE.release("discuss_topics")
        with _DISCUSS_LOCK:
            _DISCUSS["busy"] = False
            _DISCUSS["fetching"] = False


def discuss_run_conflict_response():
    """话题拉取中或浏览器被其他独占任务占用时：直接 409，不进 Worker、不抢浏览器。"""
    with _DISCUSS_LOCK:
        if _DISCUSS.get("fetching"):
            return 409, {"ok": False, "msg": "话题拉取中，请等它结束再运行"}
    st = LEASE.status()
    if st["busy"]:
        return 409, {"ok": False, "msg": "浏览器正被「%s」占用，请稍候再试" % st["label"]}
    return None


class Handler(http.server.BaseHTTPRequestHandler):
    # HTTP/1.0 每条请求都新建 TCP 连接（看板 1 秒一轮、每轮 2~3 个请求），
    # 日志里全是 accept/close。开 keep-alive 让浏览器复用连接（2026-10-25）。
    # 前提是每个响应都有 Content-Length —— _send 里一直有，见下。
    protocol_version = "HTTP/1.1"

    def _host_ok(self):
        """只认 127.0.0.1/localhost + 本进程实际绑定的端口。

        没有这道门时，任何能把域名解析到 127.0.0.1 的网页（DNS rebinding）
        都能当同源站点读走本机接口 —— 包括 /notify 里的推送密钥
        （诊断为看板未校验 Host，2026-10-25 修复）。
        """
        try:
            port = self.server.server_address[1]
        except Exception:
            port = PORT
        host = (self.headers.get("Host") or "").strip().lower()
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def _origin_ok(self):
        """带 Origin 的请求必须是本机看板自己发的（跨站请求一律不认）。

        Host 已经过 _host_ok，所以这里拿 Origin 比 Host 才有意义 ——
        以前在 DoS 门里直接比，两边都是请求方给的，等于没比。
        """
        o = self.headers.get("Origin")
        if o is None:
            return True
        host = (self.headers.get("Host") or "").strip()
        return o.rstrip("/") == "http://" + host

    def _read_body(self, limit=BODY_MAX):
        """读 POST 体并解析 JSON。超长/非 JSON 抛 ValueError（调用方转 400）。"""
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("请求太大")
        raw = self.rfile.read(n) if n else b"{}"
        body = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(body, dict):
            raise ValueError("body 必须是对象")
        return body

    def _drain(self):
        """把没读的请求体吞掉，否则 keep-alive 下一条请求会从残留的 body 开始读。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        if 0 < n <= BODY_MAX:
            try:
                self.rfile.read(n)
            except Exception:
                pass

    def _send(self, body, ctype, code=200):
        b = body.encode("utf-8") if isinstance(body, str) else body
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            # 不发 Access-Control-Allow-Origin —— 看板页面和接口是同一个地址，
            # 它本来就不需要；之前写的"*"等于允许你浏览的任何网页偷读本机接口
            # （包括推送密钥）。去掉后，别的站点的请求会被浏览器自己拦下。
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            # 前端刷新/关标签页会中途掐断连接，这不是错误，别往 stderr 刷栈
            pass

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code)

    def do_GET(self):
        if not self._host_ok():
            self._drain()
            return self._json({"ok": False, "msg": "forbidden host"}, 403)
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
            if STANDBY["v"] and not driver_alive():
                return self._json(_standby_status())
            raw_st = read("status.json") or '{"running": false, "standby": false}'
            if _BOOTING_STATUS["until"] > time.time():
                try:
                    st_obj = json.loads(raw_st)
                except Exception:
                    st_obj = {}
                ts_v = float((st_obj or {}).get("ts", 0) or 0)
                if not st_obj or (time.time() - ts_v > 15):
                    boot = _standby_status()
                    boot["standby"] = False
                    boot["running"] = True
                    boot["platform_key"] = _BOOTING_STATUS.get("plat") or ""
                    boot["last_action"] = "正在启动驱动…"
                    return self._json(boot)
            return self._send(raw_st, "application/json; charset=utf-8")
        if p == "/tasks.json":
            return self._send(read("tasks.json") or "{}", "application/json; charset=utf-8")
        if p in ("/hw/list", "/hw/deadlines"):
            # 作业清单：优课作业页自动抓的 + 手设的 + tasks.json 里的章节测验
            try:
                return self._json(_hw_mod().collect())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/academic/summary":
            # 统一汇总：平台 / 邮件 / 手设全并到课程一行，缺什么写清楚
            try:
                return self._json(_amod("academic").summary())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200],
                                   "courses": [], "totals": {}, "notices": [],
                                   "sources": [], "platforms": [], "unassigned": []})
        if p == "/academic/policy":
            # 口径页：抓取范围 / 优先级 / 字段规则 / 缺失与提示策略，全从模块读
            try:
                ac, mp, pi = _amod("academic"), _amod("mailparse"), _amod("platform_info")
                return self._json({"ok": True, "policy": ac.POLICY,
                                   "rules": mp.RULES, "scope": mp.SCOPE,
                                   "platforms": pi.caps()})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/academic/mail":
            try:
                return self._json(_amod("mailparse").collect())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200], "mails": []})
        if p == "/academic/sources":
            try:
                return self._json(_amod("platform_info").status(_cdp_port()))
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200], "platforms": []})
        if p == "/courses.json":
            return self._send(read("courses.json") or "{}", "application/json; charset=utf-8")
        if p == "/course_names.json":
            return self._send(read("course_names.json") or "{}", "application/json; charset=utf-8")
        if p == "/memory.json":
            return self._send(read("memory.json") or "{}", "application/json; charset=utf-8")
        if p == "/course_progress":
            q = urllib.parse.parse_qs(parsed.query or "")
            force = (q.get("force") or [""])[0] in ("1", "true")
            return self._json(course_progress_tick(force=force))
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
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝", "items": []}, 403)
            try:
                import cleanup
                r = cleanup.scan()
                return self._json({"ok": True, "cur": r["cur"], "items": r["items"]})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e), "items": []})
        if p == "/version":
            return self._json({"ok": True, "version": VERSION})
        if p == "/update/check":
            # 线上版本检查（GitHub Releases / 自定义清单，30 分钟缓存；?force=1 强制重查）
            # 会打外部接口：跨站请求一律不认（不然任何网页都能 ?force=1 刷爆 GitHub 限额）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import updater
                q = urllib.parse.parse_qs(parsed.query or "")
                force = (q.get("force") or [""])[0] in ("1", "true")
                return self._json(updater.check_update(force=force))
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/update/notes":
            # 当前版本及最近几个版本的更新公告（从 CHANGELOG.md 解析）
            try:
                import updater
                return self._json(updater.get_notes())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/update/status":
            try:
                import updater
                return self._json(updater.get_upgrade_status())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/feedback/config":
            try:
                import feedback
                return self._json({"ok": True, **feedback.public_conf()})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/feedback/preview":
            try:
                import feedback
                q = urllib.parse.parse_qs(parsed.query or "")
                board = (q.get("board") or [""])[0]
                return self._json({"ok": True, **feedback.collect_summary(board=board)})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/fit-window":
            # 有副作用（通过 CDP 改看板窗口尺寸）：跨站请求不认
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            q = urllib.parse.parse_qs(parsed.query or "")
            try:
                w = int((q.get("w") or ["0"])[0])
                h = int((q.get("h") or ["0"])[0])
            except Exception:
                return self._json({"ok": False, "msg": "宽高要给整数"})
            # 夹紧：太小没意义，太大会顶出屏幕
            w = max(1024, min(4000, w))
            h = max(640, min(2400, h))
            return self._json(fit_board_window(w, h))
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
            # 有副作用（发一条推送 + 写 notify.json）：同样只认本机面板自己发的请求
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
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
            # 有副作用的接口：带 Origin 的跨站请求（=别的网页发的）一律不认。
            # 以前只给 do_POST 加了这道门，GET 完全没管 —— 任何网页一行
            # <img src="http://127.0.0.1:8787/control?cmd=stop"> 就能停掉刷课
            # （诊断为控制接口跨站可触发，2026-10-25 修复）。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            qs = urllib.parse.parse_qs(parsed.query)
            cmd = (qs.get("cmd", [""])[0] or "").strip()
            if cmd == "start":
                if not driver_alive() and not _live_platform_tabs():
                    return self._json({"ok": False, "msg": "请先在下方选择一个课程平台"})
                STOPPED["v"] = False
                STANDBY["v"] = False
                if driver_alive():
                    return self._json({"ok": True, "msg": "已在运行", "pid": driver_pid()})
                pid = spawn_driver()
                return self._json({"ok": bool(pid), "msg": "已启动" if pid else "启动失败", "pid": pid})
            if cmd in ("pause", "resume", "stop", "retry"):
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
                STANDBY["v"] = False
                if not driver_alive():
                    spawn_driver()
                    time.sleep(0.6)
                ok = write_control("select:" + tid)
                return self._json({"ok": ok, "msg": "选中 " + tid[:8], "target": tid})
            if cmd == "switch":
                # 单线程平台选择/切换：同窗按需打开或复用所选平台标签（保留旧平台标签不关），
                # 先拉起启动缓冲窗挡住后台进度扫描抢跑，再启动或切换驱动接管该标签。
                plat = (qs.get("platform", [""])[0] or "").strip().lower()
                if not plat:
                    return self._json({"ok": False, "msg": "缺 platform 参数"}, 400)
                _BOOTING_STATUS["plat"] = plat
                _BOOTING_STATUS["until"] = time.time() + 8.0
                opened_ok, opened_msg, target_id = _ensure_platform_tab(plat)
                if not opened_ok:
                    _BOOTING_STATUS["until"] = 0.0
                    return self._json({"ok": False, "msg": opened_msg or ("无法打开平台 " + plat)})
                STOPPED["v"] = False
                STANDBY["v"] = False
                _BOOTING_STATUS["plat"] = plat
                _BOOTING_STATUS["until"] = time.time() + 8.0
                if driver_alive():
                    ok = write_control(("select:" + target_id) if target_id else ("switch:" + plat))
                else:
                    # 刚由 _ensure_platform_tab 确认/打开的唯一标签：直接带 target_id 给新驱动，
                    # 避免冷启动瞬间再发 switch:plat 导致 driver 误判未开而补开第二个首页。
                    ok = write_control("select:" + target_id) if target_id else True
                    spawn_driver(resume_key=plat)
                return self._json({"ok": ok, "msg": opened_msg or ("已切换到 " + plat),
                                   "platform": plat, "target": target_id})
            if cmd == "pick_course":
                # 选定一门雨课堂课程开刷：先把标签导航到该课的目录页，
                # 再让驱动接管。NEXT_DOC_JS 按 URL 里的 cid 挑课件，天然锁定这门课。
                cid = (qs.get("target", [""])[0] or "").strip()
                if not cid or not cid.isdigit():
                    return self._json({"ok": False, "msg": "缺 target 课程号"}, 400)
                opened_ok, opened_msg, target_id = _ensure_platform_tab("yuketang")
                if not opened_ok:
                    return self._json({"ok": False, "msg": opened_msg or "雨课堂标签页没打开"})
                # origin 跟着现有雨课堂标签走（各校子域不同：www/pro/changjiang…）
                origin = "https://www.yuketang.cn"
                nav_ok = False
                try:
                    import cdp
                    for t in (cdp.list_targets(_cdp_port()) or []):
                        if (t.get("type") or "").lower() != "page":
                            continue
                        u = str(t.get("url") or "")
                        if "yuketang." not in u:
                            continue
                        m = re.match(r"(https?://[^/]+)", u)
                        if m:
                            origin = m.group(1)
                        ws = t.get("webSocketDebuggerUrl")
                        if ws and t.get("id") == target_id:
                            cc = cdp.connect(ws)
                            try:
                                cc.call("Page.navigate", {
                                    "url": "%s/v2/web/studentLog/%s?cid=%s" % (origin, cid, cid)
                                }, timeout=15)
                                nav_ok = True
                            finally:
                                try:
                                    cc.ws.close()
                                except Exception:
                                    pass
                except Exception as e:
                    return self._json({"ok": False, "msg": "跳转课程页失败：%s" % str(e)[:80]})
                if not nav_ok:
                    return self._json({"ok": False, "msg": "没找到雨课堂标签页，请先登录雨课堂"})
                STOPPED["v"] = False
                STANDBY["v"] = False
                if not driver_alive():
                    spawn_driver()
                    time.sleep(0.6)
                write_control("select:" + target_id)
                return self._json({"ok": True, "msg": "开始刷这门课（按章节顺序）", "target": target_id})
            return self._json({"ok": False, "msg": "未知命令"}, 400)
        if p == "/clipboard":
            # 答题助手：读系统剪贴板（「粘贴剪贴板」按钮用）。剪贴板是敏感数据，
            # 只认本机同源请求，别的网页发不过来。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            txt = _read_clipboard()
            if len(txt) > 20000:
                txt = txt[:20000]
            return self._json({"ok": True, "text": txt, "len": len(txt)})
        if p == "/quiz/wrap":
            # 手动模式：把剪贴板里用户自己复制的题目加上格式要求再写回去
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                return self._json(quiz_wrap_clip())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/quiz/extract":
            # 答题助手：抓当前测验页的题 → 复制到剪贴板（GET，有副作用但只读页面+
            # 写本机剪贴板；过 _origin_ok 门，别的网页发不过来）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                return self._json(quiz_extract())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/state":
            # 讨论自动作答的进度（前端 1.5 秒轮询这个）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                return self._json(discuss_state())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/topics":
            # 定向讨论：只读话题列表。忙时直接 409，绝不抢占浏览器 tab。
            # 暂停/恢复全在 discuss_targeted.fetch_course_topics 里做，这里不碰。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                q = urllib.parse.parse_qs(parsed.query)
                cid = str((q.get("course_id") or [""])[0]).strip()
                board = str((q.get("board") or ["com"])[0]).strip() or "com"
                try:
                    pages = int((q.get("max_pages") or ["15"])[0])
                except (TypeError, ValueError):
                    pages = 15
                code, obj = discuss_topics_response(cid, board, pages)
                return self._json(obj, code)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/progress":
            # 综合讨论自动发表的进度快照：课程总数 / 每课进度 / 总进度。
            # 和 /discuss/state 是同一份数据，单独开一个口方便核对与排障。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import discuss_cycle
                return self._json({"ok": True, "progress": discuss_cycle.progress_read()})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/runs":
            # 逐条执行流水（jsonl）。?limit=N 控制条数，默认 50。
            # ?course_id=123 → 只看这门课（选课定向刷新用）。先按课程过滤
            # 再取最后 N 条，否则 50 条里这门课可能一条都不占。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import discuss
                q = urllib.parse.parse_qs(parsed.query)
                try:
                    n = int((q.get("limit") or ["50"])[0])
                except (TypeError, ValueError):
                    n = 50
                n = max(1, min(n, 500))
                cid = str((q.get("course_id") or [""])[0]).strip()
                if cid and not cid.isdigit():
                    cid = ""
                if cid:
                    # 流水文件最多 600 行，全读再过滤，成本可以忽略
                    allrows = discuss.run_log_read(discuss.RUNLOG_MAX)
                    mine = [r for r in allrows
                            if str(r.get("course_id") or "") == cid]
                    has_more = len(mine) > n
                    rows = mine[-n:]
                else:
                    probe = discuss.run_log_read(n + 1)
                    has_more = len(probe) > n
                    rows = probe[-n:]
                return self._json({"ok": True, "count": len(rows), "runs": rows,
                                   "course_id": cid, "has_more": has_more})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/grades":
            # 各课程成绩 + 讨论还差几条。?ids=1,2 只读指定课程。
            # ?max_age=秒 → 缓存够新就复用，不碰浏览器（前端开页先来这一口，
            # 秒回；真要重读才不带 max_age）。读完把抓取时间一起返回，
            # 界面上写明「成绩读于 14:02」，用户知道这数字有多新。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import grades
                import discuss
                q = urllib.parse.parse_qs(parsed.query)
                ids = [x.strip() for x in (q.get("ids") or [""])[0].split(",") if x.strip()]
                try:
                    max_age = int((q.get("max_age") or [""])[0])
                except (TypeError, ValueError):
                    max_age = None
                age0 = grades.cache_age(ids or None)
                reused = bool(max_age and age0 is not None and age0 <= max_age)
                # 真读会逐课导航标签页到 #/result：统一走浏览器租约锁，
                # 缓存命中不导航，就不抢租约也不暂停驱动。
                if reused:
                    res = grades.all_courses(_cdp_port(), ids=ids or None, max_age=max_age)
                else:
                    with LEASE.hold("grades"):
                        res = grades.all_courses(_cdp_port(), ids=ids or None, max_age=max_age)
                # 重读出的全量成绩同步落快照，成绩统计板块跟第4步看同一份数
                # （以前只有 /grades/refresh 落，第4步重读完统计还是旧数字）。
                if not reused and not ids and res:
                    import grades_stat
                    grades_stat.snapshot_save(res, cached_at=time.strftime(
                        "%Y-%m-%d %H:%M:%S"))
                age = grades.cache_age(ids or None)
                return self._json({"ok": True, "courses": res,
                                   "cached_age": (int(age) if age is not None else None),
                                   "cached_at": (time.strftime("%Y-%m-%d %H:%M:%S",
                                                               time.localtime(time.time() - age))
                                                 if age is not None else ""),
                                   "reused": reused})
            except LeaseBusyError as e:
                return self._json({"ok": False, "msg": e.msg}, 409)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/grades/stats":
            # 成绩统计（只读）：直接吃上次真读留下的快照，秒回，不碰浏览器。
            # 没快照也返回完整的空结构，前端不用特判。
            try:
                import grades_stat
                snap = grades_stat.snapshot_load()
                tasks = {}
                try:
                    tasks = json.loads(read("tasks.json") or "{}")
                except Exception:
                    tasks = {}
                rows = (snap or {}).get("courses") or []
                st = grades_stat.build(rows, tasks,
                                       overrides=grades_stat.overrides_load(),
                                       cached_at=(snap or {}).get("cached_at", ""))
                st["snapshot_at"] = (snap or {}).get("updated_at", "")
                st["empty"] = not snap
                if not snap:
                    st["hint"] = "还没读过成绩 · 点「刷新成绩」读一次"
                return self._json(st)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/grades/refresh":
            # 唯一会真读成绩页的入口：点按钮才走，免得看一眼统计就把正在刷的课打断。
            # 读完落一份快照，服务重启后统计板块照样能秒开。
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import grades
                import grades_stat
                # 真读约 15 秒/门，统一走浏览器租约锁（自动暂停/恢复驱动并防并发抢 tab）。
                with LEASE.hold("grades"):
                    res = []
                    uooc_err = ""
                    try:
                        res = list(grades.all_courses(_cdp_port(), ids=None, max_age=0) or [])
                    except Exception as _ge:
                        uooc_err = str(_ge)[:120]
                    ykt_rows = []
                    try:
                        import yuketang_sync
                        ykt_res = yuketang_sync.fetch_grades(_cdp_port())
                        if ykt_res.get("ok"):
                            ykt_rows = ykt_res.get("courses") or []
                    except Exception:
                        pass
                    if not res and not ykt_rows and uooc_err:
                        raise RuntimeError(uooc_err)
                    res.extend(ykt_rows)
                now = time.strftime("%Y-%m-%d %H:%M:%S")
                grades_stat.snapshot_save(res, cached_at=now)
                tasks = {}
                try:
                    tasks = json.loads(read("tasks.json") or "{}")
                except Exception:
                    tasks = {}
                st = grades_stat.build(res, tasks,
                                       overrides=grades_stat.overrides_load(),
                                       cached_at=now)
                st["snapshot_at"] = now
                st["empty"] = False
                st["reused"] = False
                return self._json(st)
            except LeaseBusyError as e:
                return self._json({"ok": False, "msg": e.msg}, 409)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/log":
            # 只读讨论详细日志（从 discuss.LOG_PATH 读尾部 N 行，兼容打包后的 sysplat.app_dir()）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import discuss
                q = urllib.parse.parse_qs(parsed.query)
                try:
                    n = int((q.get("lines") or ["400"])[0])
                except (TypeError, ValueError):
                    n = 400
                n = max(20, min(n, 2000))
                txt = tail_file(discuss.LOG_PATH, n=n)
                if not txt:
                    txt = "（暂无讨论日志，运行一次讨论任务后会在这里记录详细过程）\n"
                return self._send(txt, "text/plain; charset=utf-8")
            except Exception as e:
                return self._send("读取讨论日志失败：%s\n" % str(e)[:200],
                                  "text/plain; charset=utf-8", 500)
        if p == "/discuss/stop":
            # 让正在跑的那一轮停下（协作式，最多 1.2 秒）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                return self._json(discuss_stop())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if p == "/discuss/dump":
            # 诊断：把优课讨论页里找到的输入框/按钮/话题原样打出来，
            # 选择器没命中时靠它收窄（第一次实测必跑一次）
            if not self._origin_ok():
                return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
            try:
                import discuss
                return self._json({"ok": True, "data": discuss.uooc_dump(_cdp_port())})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:300]})
        return self._send("not found", "text/plain; charset=utf-8", 404)

    def do_POST(self):
        """面板保存：/notify 手机通知、/settings/save 刷课偏好、/cleanup/delete 旧版清理。其余一律 404。"""
        if not self._host_ok():
            self._drain()
            return self._json({"ok": False, "msg": "forbidden host"}, 403)
        parsed = urllib.parse.urlparse(self.path)
        # 帖删操作先过一道门：带 Origin 头的（=别的站点发的跨站请求）一律不认。
        # 本机看板自己发的请求不带 Origin，所以正常按钮不受影响。
        if not self._origin_ok():
            self._drain()
            return self._json({"ok": False, "msg": "跨站请求，拒绝"}, 403)
        if parsed.path == "/academic/refresh":
            # 主动读一次浏览器课程信息（只读标签，不切页、不新建）。
            # 和 /hw/refresh 一样先暂停驱动：driver 会 follow 用户切过的标签页。
            # 只在原本 running 时才恢复，别把手动暂停的刷课偷偷放开。
            try:
                with LEASE.hold("academic"):
                    r = _amod("academic").refresh_browser(_cdp_port())
                return self._json(r)
            except LeaseBusyError as e:
                return self._json({"ok": False, "msg": e.msg}, 409)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200], "courses": [],
                                   "errors": [{"msg": "刷新没成功（%s）" % str(e)[:60],
                                               "action": "关掉刷课程序再双击「一键刷课」"}]})
        if parsed.path == "/academic/mail":
            # 导入一封邮件：解析成候选，不直接写进汇总（要人逐条采信）
            try:
                body = self._read_body()
                raw = str(body.get("raw") or "")
                if not raw.strip():
                    return self._json({"ok": False,
                                       "msg": "邮件内容是空的，先粘进来或选一个 .eml 文件"}, 400)
                mp = _amod("mailparse")
                res = mp.parse_message(
                    raw, known_courses=_known_courses(),
                    subject_hint=str(body.get("subject") or ""),
                    from_hint=str(body.get("from") or ""),
                    date_hint=str(body.get("date") or ""))
                res["raw_text"] = raw
                r = mp.add(res)
                r["parsed"] = res
                return self._json(r)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/academic/mail/state":
            try:
                body = self._read_body()
                return self._json(_amod("mailparse").set_state(
                    str(body.get("mail_id") or ""), str(body.get("field_id") or ""),
                    str(body.get("state") or "")))
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/academic/mail/drop":
            try:
                body = self._read_body()
                return self._json(_amod("mailparse").drop(str(body.get("mail_id") or "")))
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/academic/override":
            # 人工填一个字段（成绩 / 截止时间 / 平台）；value 传空 = 清掉
            try:
                body = self._read_body()
                return self._json(_amod("academic").set_override(
                    str(body.get("key") or ""), body.get("value")))
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/hw/refresh":
            # 逐课抓优课作业页（后台标签，实测三门课 5 秒）。
            # 抓之前暂停驱动：driver 会 follow 用户/自己切换的标签页，
            # 后台标签也带 #/课程号，容易被当成课页接管把页面翻走。
            # 只在原本 running 时才恢复，别把用户手动暂停的刷课偷偷放开。
            try:
                hw = _hw_mod()
                with LEASE.hold("hw"):
                    st = hw.sync(port=_cdp_port())
                return self._json(st)
            except LeaseBusyError as e:
                return self._json({"ok": False, "msg": e.msg}, 409)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/hw/deadlines":
            # 设置 / 修改 / 清除某一项作业的截止时间（due 传空 = 清除）
            try:
                body = self._read_body()
                r = _hw_mod().put(str(body.get("id") or ""),
                                  body.get("name") or "", body.get("course") or "",
                                  body.get("platform") or "", body.get("due") or "")
                return self._json(r)
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/quiz/fill":
            # 答题助手：把用户粘回来的答案填进页面（绝不碰提交按钮）
            try:
                body = self._read_body()
                return self._json(quiz_fill(str(body.get("answers") or "")))
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/quiz/open":
            # 答题助手：在浏览器里点开指定那一节（章节测验/作业），省得自己去翻目录
            try:
                body = self._read_body()
                return self._json(quiz_open(str(body.get("name") or "")))
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
        if parsed.path == "/discuss/run":
            # 讨论自动作答：抓题 → 问 DeepSeek 网页 → 填回 →（可选）发表
            try:
                body = self._read_body()
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            conflict = discuss_run_conflict_response()
            if conflict:
                return self._json(conflict[1], conflict[0])
            dry = bool(body.get("dry"))
            submit = bool(body.get("submit"))
            force = bool(body.get("force"))
            mode = str(body.get("mode") or "once")
            if mode not in ("once", "to_full", "cycle", "targeted"):
                mode = "once"
            import discuss
            conf = discuss.load_conf()
            targets = None
            course_id = str(body.get("course_id") or "")
            global_hint = str(body.get("global_hint") or "")
            ignore_dup = bool(body.get("ignore_dup"))
            if mode == "targeted":
                if "submit" not in body:
                    submit = bool(conf.get("auto_submit", False))
                raw = body.get("targets")
                if not isinstance(raw, list) or not raw:
                    return self._json({"ok": False, "msg": "targets 不能为空"}, 400)
                targets = []
                for x in raw[:200]:
                    if not isinstance(x, dict):
                        continue
                    h = str(x.get("href") or "").strip()
                    if h:
                        targets.append({"href": h, "hint": str(x.get("hint") or "")})
                if not targets:
                    return self._json({"ok": False, "msg": "targets 里没有有效 href"}, 400)
            order = str(body.get("order") or conf.get("cycle_order") or "asc")
            direction = str(body.get("direction") or conf.get("cycle_direction") or "new_first")
            if order not in ("asc", "desc"):
                order = "asc"
            if direction not in ("new_first", "old_first"):
                direction = "new_first"
            courses = body.get("courses")
            if not isinstance(courses, list) or not courses:
                courses = None
            else:
                courses = [str(x) for x in courses if str(x).isdigit()][:40] or None
            # 成绩复用窗口：前端刚读过成绩就传大一点，别让这一轮再逐课重抓
            try:
                reuse_sec = int(body.get("reuse_sec"))
            except (TypeError, ValueError):
                reuse_sec = None
            return self._json(discuss_run(submit=submit, dry=dry, force=force,
                                          mode=mode, courses=courses,
                                          order=order, direction=direction,
                                          reuse_sec=reuse_sec,
                                          loop=bool(body.get("loop")),
                                          targets=targets, course_id=course_id,
                                          global_hint=global_hint,
                                          ignore_dup=ignore_dup))
        if parsed.path == "/discuss/config":
            # 只认这几个键，别的一律不进盘
            try:
                import discuss
                body = self._read_body()
                conf = discuss.load_conf()
                if "auto_submit" in body:
                    conf["auto_submit"] = bool(body.get("auto_submit"))
                # 每门课一个 DeepSeek 对话（默认开）。关掉退回「所有课共用当前会话」
                if "one_chat_per_course" in body:
                    conf["one_chat_per_course"] = bool(body.get("one_chat_per_course"))
                # 综合讨论自动发表的两个选择，存进 discuss.json 下次打开还在
                if body.get("cycle_order") in ("asc", "desc"):
                    conf["cycle_order"] = body["cycle_order"]
                if body.get("cycle_direction") in ("new_first", "old_first"):
                    conf["cycle_direction"] = body["cycle_direction"]
                for k, lo, hi in (("cooldown", 0, 3600), ("max_wait", 10, 3600),
                                  ("ds_timeout", 20, 600), ("min_answer", 0, 2000),
                                  ("ds_min_gap", 0, 600), ("ds_jitter", 0, 300),
                                  ("ds_hourly", 1, 200), ("dup_window", 0, 86400)):
                    if k in body:
                        try:
                            v = int(body.get(k))
                        except (TypeError, ValueError):
                            continue
                        conf[k] = max(lo, min(hi, v))
                if body.get("reset_rate"):
                    # 手动清限流退避：用户明确要求时才清，不清就继续等。
                    # 写空结构而不是删文件（本程序的规矩：文件一律不硬删）
                    try:
                        with open(discuss.RATE_PATH, "w", encoding="utf-8") as _f:
                            json.dump({"calls": [], "backoff_until": 0}, _f)
                    except Exception:
                        pass
                if isinstance(body.get("prompt"), str) and body["prompt"].strip():
                    p = body["prompt"].strip()[:4000]
                    if "{q}" not in p:
                        p += "\n\n{q}"
                    conf["prompt"] = p
                ok = discuss.save_conf(conf)
                return self._json({"ok": ok, "conf": conf,
                                   "msg": "已保存" if ok else "写盘失败"})
            except ValueError as e:
                return self._json({"ok": False, "msg": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]})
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
                self._drain()
                return self._json({"ok": False, "msg": str(e)}, 400)
            try:
                import cleanup
                cnt, freed, errs = cleanup.delete(names)
                # 现在走废纸篓（可捞回来），所以别说"腾出"——清空废纸篓之前一字节都没省
                msg = ("已把 %d 项移到废纸篓（约 %.1f MB，清空废纸篓后才真正腾出空间）"
                       % (cnt, freed / (1024 * 1024.0))) if cnt else "一项都没动成"
                if errs:
                    msg += "；" + "；".join(errs[:3])
                return self._json({"ok": True, "cleared": cnt, "msg": msg})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)}, 500)
        if parsed.path == "/settings/save":
            try:
                body = self._read_body()
            except Exception as e:
                self._drain()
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
        if parsed.path == "/update/config":
            try:
                body = self._read_body()
            except Exception as e:
                self._drain()
                return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
            try:
                import updater
                ok, conf = updater.save_conf(
                    repo=body.get("repo", ""),
                    manifest_url=body.get("manifest_url") if "manifest_url" in body else None,
                    mirror=body.get("mirror", ""),
                )
                err_msg = conf.get("error") if isinstance(conf, dict) else ""
                return self._json({"ok": ok, "conf": conf if ok else {},
                                   "msg": "已保存更新源" if ok else (err_msg or "写盘失败")},
                                  200 if ok else 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/update/seen":
            try:
                body = self._read_body()
            except Exception:
                body = {}
            try:
                import updater
                ok, ver = updater.mark_seen(body.get("version") if isinstance(body, dict) else None)
                return self._json({"ok": ok, "seen_version": ver})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/update/apply":
            try:
                body = self._read_body()
            except Exception:
                body = {}
            try:
                import updater
                res = updater.start_inplace_upgrade(
                    download_url=(body.get("download_url") or "") if isinstance(body, dict) else "",
                    asset_name=(body.get("asset_name") or "") if isinstance(body, dict) else "",
                    target_version=(body.get("target_version") or "") if isinstance(body, dict) else "",
                    on_before_exit=graceful_quit,
                )
                return self._json(res)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/update/sync-shortcuts":
            self._drain()
            try:
                import updater
                return self._json(updater.sync_shortcuts())
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/feedback/config":
            try:
                body = self._read_body()
            except Exception as e:
                self._drain()
                return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
            try:
                import feedback
                ok, conf = feedback.save_conf(
                    webhook=body.get("webhook", ""),
                    webhook_type=body.get("webhook_type", "auto"),
                    sign_secret=body.get("sign_secret", ""),
                    clear_webhook=bool(body.get("clear_webhook", False)),
                    clear_secret=bool(body.get("clear_secret", False)),
                )
                return self._json({
                    "ok": ok,
                    "conf": feedback.public_conf(),
                    "msg": "已保存反馈通道配置" if ok else (conf.get("msg") or "保存失败"),
                }, 200 if ok else 400)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/feedback/preview":
            try:
                body = self._read_body(limit=65536)
            except Exception as e:
                self._drain()
                return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
            try:
                import feedback
                include_logs = bool(body.get("include_logs", True))
                res = feedback.collect_summary(
                    board=body.get("board", ""),
                    client_errors=body.get("client_errors"),
                    include_logs=include_logs,
                )
                if "description" in body or "category" in body or "contact" in body:
                    attach = bool(body.get("attach_summary", True))
                    res["full_text"] = feedback.format_feedback_text(
                        body.get("category", "建议反馈"),
                        body.get("description", ""),
                        body.get("contact", ""),
                        res.get("text", "") if attach else "",
                    )
                return self._json({"ok": True, **res})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/feedback/send":
            try:
                body = self._read_body(limit=65536)
            except Exception as e:
                self._drain()
                return self._json({"ok": False, "msg": "请求体不是合法 JSON: %s" % e}, 400)
            try:
                import feedback
                res = feedback.send_feedback(
                    category=body.get("category", "建议反馈"),
                    description=body.get("description", ""),
                    contact=body.get("contact", ""),
                    attach_summary=bool(body.get("attach_summary", True)),
                    board=body.get("board", ""),
                    client_errors=body.get("client_errors"),
                    webhook_override=body.get("webhook", ""),
                    webhook_type_override=body.get("webhook_type", ""),
                    sign_secret_override=body.get("sign_secret", ""),
                )
                return self._json(res)
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)[:200]}, 500)
        if parsed.path == "/app/quit":
            """网页端一键退出（与托盘「彻底退出」共用一套安全收工流程）。"""
            self._drain()
            threading.Thread(
                target=lambda: (time.sleep(0.25), graceful_quit()),
                daemon=True, name="app-quit",
            ).start()
            return self._json({"ok": True, "msg": "正在保存进度并退出…可以关闭本页面了"})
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
            self._drain()
            return self._send("not found", "text/plain; charset=utf-8", 404)
        try:
            body = self._read_body()
        except Exception as e:
            self._drain()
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


def _tcp_listening(port, timeout=0.25):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _probe_own_panel(url, timeout=1.5):
    """核对指定地址是否真的是本程序的看板服务（200 且 status.json 含 running 字段）。"""
    try:
        import urllib.request as _ur
        _op = _ur.build_opener(_ur.ProxyHandler({}))
        base = url.rstrip("/") + "/"
        with _op.open(base + "status.json", timeout=timeout) as r:
            if r.status != 200:
                return False
            data = json.loads(r.read().decode("utf-8", "replace") or "{}")
            return isinstance(data, dict) and ("running" in data or "standby" in data)
    except Exception:
        return False


def _panel_url_candidates(base_port=None):
    """看板可能所在的地址：各数据目录的 panel-url.txt + 目标端口（非隔离模式兼顾顺延端口段）。"""
    cands = []
    dirs = [APP_DIR]
    for d in sysplat.all_app_dirs():
        if d not in dirs:
            dirs.append(d)
    for d in dirs:
        try:
            with open(os.path.join(d, "panel-url.txt"), "r", encoding="utf-8") as f:
                _u = f.read().strip()
            if _u.startswith("http://127.0.0.1:"):
                _u = _u.rstrip("/") + "/"
                if _u not in cands:
                    cands.append(_u)
        except Exception:
            pass
    if base_port is not None:
        _p = int(base_port)
    else:
        try:
            _p = int(os.environ.get("AUTOPLAY_PORT", "8787"))
        except Exception:
            _p = 8787
    _u2 = "http://127.0.0.1:%d/" % _p
    if _u2 not in cands:
        cands.append(_u2)
    # 普通单实例模式下，把顺延端口段里正在监听的端口也纳入探测，防止 panel-url.txt 丢失后起双看板
    isolated = bool((os.environ.get("AUTOPLAY_DATA_DIR") or "").strip()) or sysplat.multi_mode()
    if not isolated:
        for _cand_p in range(_p + 1, _p + 13):
            _uc = "http://127.0.0.1:%d/" % _cand_p
            if _uc not in cands and _tcp_listening(_cand_p, timeout=0.18):
                cands.append(_uc)
    return cands


def _living_panel(base_port=None):
    """已经活着的本程序看板地址（都不活着返回空串）。"""
    try:
        for u in _panel_url_candidates(base_port=base_port):
            if _probe_own_panel(u):
                return u
    except Exception:
        pass
    return ""


def _bind_or_reuse_panel(srv_cls, base_port):
    """绑定看板端口：优先复用已存在的本程序看板，绝不盲目顺延掩盖旧实例。

    返回 (status, value):
      - ("bound", (srv, port))      → 成功绑定端口
      - ("reuse", url)              → 目标/顺延端口上已有本程序看板，直接唤起复用
      - ("error", message)          → 端口全部不可用或旧实例无法清理
    """
    isolated = bool((os.environ.get("AUTOPLAY_DATA_DIR") or "").strip()) or sysplat.multi_mode()
    for _p in range(base_port, base_port + 13):
        try:
            srv = srv_cls(("127.0.0.1", _p), Handler)
            return "bound", (srv, _p)
        except OSError:
            url = "http://127.0.0.1:%d/" % _p
            # 1) 端口被占用时，先确认是不是本程序自己的看板（避免竞态或跨数据目录掩盖旧实例）
            if _probe_own_panel(url, timeout=1.2):
                return "reuse", url
            # 2) HTTP 无响应：非隔离模式下再查占用进程是不是卡死的旧看板
            if not isolated:
                try:
                    import exit as _exit_mod
                    occ_pid = _exit_mod._pid_by_port(_p)
                    if occ_pid and occ_pid != os.getpid() and _exit_mod._is_panel(occ_pid):
                        if sysplat.kill_pid(occ_pid):
                            for _ in range(15):
                                if not _tcp_listening(_p, timeout=0.2):
                                    break
                                time.sleep(0.25)
                            try:
                                srv = srv_cls(("127.0.0.1", _p), Handler)
                                return "bound", (srv, _p)
                            except OSError:
                                pass
                        return "error", (
                            "检测到端口 %d 上存在无响应的旧挂机助手进程（pid %d）且无法自动关闭，"
                            "请先执行「彻底退出」或结束该进程后再启动。" % (_p, occ_pid)
                        )
                except Exception:
                    pass
            # 3) 确认不是本程序（是其他软件占了该端口），才顺延尝试下一个端口
            continue
    return "error", "看板起不来：%d~%d 端口全被其他软件占用，请先关掉占用端口的软件再重试。" % (base_port, base_port + 12)


def current_panel_url():
    """读取当前看板地址（给托盘菜单/二次唤起用）。"""
    cands = _panel_url_candidates()
    return cands[0] if cands else ("http://127.0.0.1:%d/" % PORT)


def restart_driver():
    """供托盘菜单调用：安全停掉旧驱动并拉起新驱动，不中断看板与浏览器。"""
    if not driver_alive() and not _live_platform_tabs():
        # 待机态且尚未打开任何课程平台页时，不拉空转驱动、不解除待机态
        return 0
    STOPPED["v"] = False
    STANDBY["v"] = False
    try:
        import exit as _exit_mod
        _exit_mod._run_step(_exit_mod.stop_driver)
    except Exception:
        pass
    reap_drivers()
    return spawn_driver()


def graceful_quit():
    """统一安全退出（网页按钮 & 系统托盘共用）：
    先存进度停驱动 → 清可能残留的历史旧看板 → 关专用调试浏览器 → 停防休眠 → 清托盘图标 → 结束当前进程。
    """
    STOPPED["v"] = True
    done, errs = [], []
    me = os.getpid()
    try:
        import exit as _exit_mod
        for label, fn in (
            ("双实例", _exit_mod.stop_multi),
            ("驱动", _exit_mod.stop_driver),
            ("历史看板", lambda: _exit_mod.stop_panel(exclude_pids={me})),
            ("调试浏览器", _exit_mod.stop_browser),
            ("防休眠", _exit_mod.stop_caffeinate),
        ):
            ok_m, err_m = _exit_mod._run_step(fn)
            if err_m:
                errs.append(label)
            elif ok_m:
                done.append(label)
        # 清理所有数据目录中属于本进程（或已失效）的 panel.pid
        for d in ([APP_DIR] + [x for x in sysplat.all_app_dirs() if x != APP_DIR]):
            pp = os.path.join(d, "panel.pid")
            try:
                if os.path.exists(pp):
                    with open(pp, "r", encoding="utf-8", errors="replace") as _f:
                        raw = _f.read().strip()
                    fpid = int(raw) if raw.isdigit() else 0
                    if (not fpid) or fpid == me or (not sysplat.pid_alive(fpid)):
                        os.remove(pp)
            except Exception:
                pass
        done.append("看板/启动器")
        _exit_mod._record(done, errs)
    except Exception:
        pass
    try:
        sysplat.allow_sleep()
    except Exception:
        pass
    try:
        import tray as _tray
        _tray.stop_tray()
    except Exception:
        pass
    os._exit(0)


def _live_platform_tabs():
    """快速探测当前调试浏览器里已打开的平台标签页（不阻塞、不新开标签）。"""
    out = {}
    try:
        import urllib.request as _ur
        import platforms as _plats
        port = _cdp_port()
        op = _ur.build_opener(_ur.ProxyHandler({}))
        with op.open("http://127.0.0.1:%d/json/list" % port, timeout=1.0) as r:
            tabs = json.loads(r.read().decode("utf-8", "replace") or "[]")
        for t in (tabs if isinstance(tabs, list) else []):
            if t.get("type") != "page":
                continue
            u = t.get("url") or ""
            if u.lower().startswith(("http://127.0.0.1", "http://localhost")):
                continue
            k = _plats.detect(u)
            if k:
                out.setdefault(k, u[:90])
    except Exception:
        pass
    return out


def _standby_status():
    """待机态状态快照：只开控制台、尚未选择平台时返回给前端，避免误报断连。"""
    risk = {"total": 0, "note": "", "trend": "", "records": []}
    try:
        raw = json.loads(read("risk.json") or "{}")
        recs = raw.get("records") or []
        if isinstance(recs, list) and recs:
            risk = {"total": len(recs), "last": recs[-1], "records": recs[-30:]}
    except Exception:
        pass
    return {
        "running": False,
        "standby": True,
        "paused": False,
        "connected": False,
        "ts": time.time(),
        "ts_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        "platform_key": "",
        "platform": "",
        "tabs": _live_platform_tabs(),
        "tab_list": [],
        "os": ("windows" if sysplat.IS_WIN else ("macos" if sysplat.IS_MAC else "linux")),
        "video": {"exists": False},
        "quiz": {"active": False, "kind": None},
        "needs_login": False,
        "course": None,
        "session": {"elapsed_sec": 0, "videos_done": 0, "switched": 0},
        "events": [],
        "risk": risk,
        "last_action": "待机中 · 请选择课程平台",
    }


def _ensure_platform_tab(plat):
    """按需在同一个调试浏览器窗口里打开（或复用激活）唯一的所选平台标签。

    返回 (ok, msg, target_id)。
    """
    import launcher as _launcher
    plat_names = {"uooc": "优课", "chaoxing": "学习通", "yuketang": "雨课堂"}
    if plat not in _launcher.HOME_URL:
        return False, "暂不支持平台：%s" % plat, ""
    with _SWITCH_LOCK:
        port = _cdp_port()
        if not _launcher.debug_up(port):
            ok = _launcher.ensure_browser(None, start_url=current_panel_url(), open_platforms=False)
            if not ok:
                return False, "调试浏览器未就绪，请检查 Edge 是否被拦截", ""
            port = _cdp_port()
        # 优先恢复 24 小时内该平台对应的课程入口，否则打开该平台首页
        target_url = _launcher.HOME_URL[plat]
        try:
            lk, lu = _launcher.last_session()
            if lk == plat and lu and _launcher._url_is_platform(lu, plat):
                target_url = lu
        except Exception:
            pass
        ok, tid, action = _launcher.ensure_platform_tab(plat, target_url, port=port)
        if not ok:
            return False, "打开「%s」标签页失败，请手动在浏览器里打开" % plat_names.get(plat, plat), ""
        try:
            sysplat.focus_browser()
        except Exception:
            pass
        if action == "reused":
            return True, "已切换到「%s」" % plat_names.get(plat, plat), tid
        return True, "已打开「%s」标签页" % plat_names.get(plat, plat), tid


def main(on_ready=None, auto_start_driver=False):
    global PORT
    port = PORT
    for a in sys.argv[1:]:
        if a.isdigit():
            port = int(a)
    if os.environ.get("AUTOPLAY_PORT"):
        port = int(os.environ["AUTOPLAY_PORT"])

    # 防止第二个看板：重复双击/再开窗口会再跑一次 launcher，以前会在别的
    # 端口再绑一个看板，两个看板各自拉驱动互相打架（10-24 实测出过这种
    # “影子看板”，日志里多进程抢刷一节课）。已经有活着的看板就直接唤起它并退出。
    _up = _living_panel(base_port=port)
    if _up:
        print("看板已在运行：%s（唤起已有看板，不重复起）" % _up, flush=True)
        if os.environ.get("AUTOPLAY_OPEN_PANEL", "1") != "0":
            sysplat.open_url(_up, cdp_port=_cdp_port())
        return 0

    # 多线程版：面板接口偶尔会阻塞好几秒（测试推送 4 通道 × 6 秒超时），
    # 单线程版会让整个看板跟着卡住（诊断为面板整体冻结，2026-10-24 修复）。
    socketserver.TCPServer.allow_reuse_address = True
    srv_cls = socketserver.ThreadingTCPServer
    srv_cls.daemon_threads = True
    # 仅在端口被外部无关软件占用时才顺延；若被本程序旧看板占用则复用或清理，绝不掩盖旧实例。
    bind_st, bind_val = _bind_or_reuse_panel(srv_cls, port)
    if bind_st == "reuse":
        print("看板已在运行：%s（唤起已有看板，不重复起）" % bind_val, flush=True)
        if os.environ.get("AUTOPLAY_OPEN_PANEL", "1") != "0":
            sysplat.open_url(bind_val, cdp_port=_cdp_port())
        return 0
    if bind_st != "bound":
        msg = str(bind_val)
        print(msg, flush=True)
        if FROZEN:
            sysplat.show_error_dialog("挂机助手启动失败", msg)
        return 1
    srv, port = bind_val
    PORT = port

    # 确认端口归自己后再启动驱动和看门狗，避免复用已有看板时多拉一个驱动
    # 简洁启动：默认进入待机态，不自动拉起刷课驱动，等用户在前端选平台后再启动；
    # 若驱动原本已在运行（例如代码热重载重启看板），则保持运行态不打断。
    defer_driver = False
    if driver_alive():
        STOPPED["v"] = False
        STANDBY["v"] = False
    elif auto_start_driver:
        STOPPED["v"] = False
        STANDBY["v"] = False
        if on_ready is not None:
            # 等 on_ready 里的 ensure_browser 确定并写入最终 CDP 端口后再拉起驱动，避免换口竞态
            defer_driver = True
        else:
            spawn_driver()
    else:
        STOPPED["v"] = True
        STANDBY["v"] = True
    threading.Thread(target=watchdog, daemon=True).start()
    with srv:
        url = "http://127.0.0.1:%d/" % port
        try:
            with open(os.path.join(APP_DIR, "panel-url.txt"), "w", encoding="utf-8") as f:
                f.write(url)
        except Exception:
            pass
        # 一键退出要停的是这个进程（launcher.py import serve 后就是同一个）。
        # 不写这个文件的话，只能按端口反查 pid，Windows 上没有 lsof 很容易漏。
        try:
            with open(PANEL_PID_PATH, "w") as f:
                f.write(str(os.getpid()))
        except Exception:
            pass
        print("看板: %s" % url, flush=True)
        if on_ready is not None:
            def _run_ready(u=url):
                res = on_ready(u)
                if res is False:
                    return
                if defer_driver and not STOPPED["v"] and not driver_alive() and _browser_port_up():
                    spawn_driver()
            threading.Thread(target=_run_ready, daemon=True, name="open-browser").start()
        elif os.environ.get("AUTOPLAY_OPEN_PANEL", "1") != "0":
            _cdp = _cdp_port()
            threading.Timer(1.2, lambda: sysplat.open_url(url, cdp_port=_cdp)).start()
        try:
            srv.serve_forever()
        finally:
            # 正常收工（Ctrl+C / srv.shutdown）自己清掉；被 kill 时由 exit.py 清
            try:
                with open(PANEL_PID_PATH) as f:
                    if int(f.read().strip()) == os.getpid():
                        os.remove(PANEL_PID_PATH)
            except Exception:
                pass


if __name__ == "__main__":
    main()
