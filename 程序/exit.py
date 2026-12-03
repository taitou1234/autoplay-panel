#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键退出：把「一键刷课」拉起来的东西按次序收干净。

由项目根目录的「一键退出.command」（Mac）/「一键退出.bat」（Windows）双击调用，
也可以直接命令行：

    python3 exit.py            # 退出并逐项报告
    python3 exit.py --check    # 只看现在有什么在跑，不动任何进程
    python3 exit.py --quiet    # 给看板按钮用：不打印，返回码 0/1

顺序很讲究，反过来会出事：
  1. 双实例（自带浏览器和驱动，先收）
  2. 驱动：先让看板标记“人工停”并写 control.json，驱动自己写状态再退。
     直接 kill 会丢最后一次进度。看门狗也靠这个标记才不会把驱动拉回来。
  3. 看板/启动器（serve.py + launcher.py 是同一个进程）
  4. 专用调试浏览器：走 CDP Browser.close，只关那个带调试端口的实例，
     不碰用户别的浏览器窗口；端口列表里没有就当已经关了。
  5. 防休眠（Mac 的 caffeinate）

每一段独立 try，前一段失败也继续收后面的，最后统一报失败项。
重复双击不会报错：没在跑的东西直接报“没在跑”，退出码还是 0。
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
APP = sysplat.app_dir()          # 与 serve.py 同一份数据目录（双实例各自隔离）

PANEL_PID = os.path.join(APP, "panel.pid")
DRIVER_PID = os.path.join(APP, "driver.pid")
CAFF_PID = os.path.join(APP, "caffeinate.pid")
PANEL_URL = os.path.join(APP, "panel-url.txt")
CDP_PORT = os.path.join(APP, "cdp-port.txt")
CONTROL = os.path.join(APP, "control.json")
MULTI = os.path.join(APP, "multi.json")
EXIT_LOG = os.path.join(APP, "退出记录.txt")

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 精确边界匹配，避免把 not_driver.py / test_driver.py 或项目路径名误判为本程序进程
_DRIVER_SCRIPT_RE = re.compile(r"(?:^|[\s/\"'\\])driver\.py(?=$|[\s\"'\\])", re.I)
_PANEL_SCRIPT_RE = re.compile(r"(?:^|[\s/\"'\\])(?:launcher|serve)\.py(?=$|[\s\"'\\])", re.I)
_EXIT_SCRIPT_RE = re.compile(r"(?:^|[\s/\"'\\])exit\.py(?=$|[\s\"'\\])", re.I)
_DRIVER_FLAG_RE = re.compile(r"(?:^|\s)--driver(?=$|\s)")
_PACKAGED_EXE_RE = re.compile(
    r"(?:挂机助手\.app/Contents/MacOS/挂机助手|(?:^|[\s/\"'])挂机助手(?:\.exe)?)(?=$|[\s\"'])"
)
_OUR_CAFF_RE = re.compile(r"(?:^|[\s/\"'])caffeinate\b[^\n]*?-dims\b[^\n]*?-w\s+(\d+)(?=$|\s)")

# 记录本轮退出已发现/清理的驱动与看板 PID，供 stop_caffeinate() 精准识别其防休眠子进程
_SEEN_PIDS = set()


# ---------------------------------------------------------------- 小工具
def _norm_path(p):
    return (p or "").replace("\\", "/").rstrip("/")


def _app_dirs():
    """本程序相关的数据目录列表（当前 APP 优先，普通模式兼顾源码版与打包版目录）。"""
    out = []
    seen = set()
    cands = [APP] + list(sysplat.all_app_dirs())
    for d in cands:
        if not d or not os.path.isdir(d):
            continue
        try:
            key = os.path.realpath(d)
        except Exception:
            key = os.path.abspath(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    if not out and APP:
        out.append(APP)
    return out


def _is_isolated():
    return bool((os.environ.get("AUTOPLAY_DATA_DIR") or "").strip())


def _in_scan_scope(cmd_norm):
    """进程表全机扫描兜底时的作用域判定：严防误杀无关项目或隔离测试外的宿主机进程。"""
    if not cmd_norm:
        return False
    if _is_isolated():
        roots = []
        scan_root = (os.environ.get("AUTOPLAY_SCAN_ROOT") or "").strip()
        if scan_root:
            roots.append(_norm_path(scan_root))
            try:
                roots.append(_norm_path(os.path.realpath(scan_root)))
            except Exception:
                pass
        if APP:
            roots.append(_norm_path(APP))
            try:
                roots.append(_norm_path(os.path.realpath(APP)))
            except Exception:
                pass
        return any(r and r in cmd_norm for r in roots)
    if _PACKAGED_EXE_RE.search(cmd_norm):
        return True
    here_norms = {_norm_path(HERE)}
    try:
        here_norms.add(_norm_path(os.path.realpath(HERE)))
    except Exception:
        pass
    for h in here_norms:
        if h and h in cmd_norm:
            return True
    if "/挂机助手/程序/" in cmd_norm:
        return True
    return False


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return ""


def _pid(path):
    try:
        return int(_read(path))
    except Exception:
        return 0


def _unlink(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def _panel_port():
    m = re.search(r":(\d+)", _read(PANEL_URL))
    if m:
        return int(m.group(1))
    try:
        return int(os.environ.get("AUTOPLAY_PORT") or 8787)
    except Exception:
        return 8787


def _cdp_port():
    try:
        return int(_read(CDP_PORT))
    except Exception:
        try:
            return int(os.environ.get("AUTOPLAY_CDP_PORT") or 9222)
        except Exception:
            return 9222


def _port_busy(port, timeout=0.6):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _pid_by_port(port):
    """老版本没写 panel.pid：再按监听端口反查一次。
    只返回 pid，调用方还要核对命令行，绝不拿一个查到的 pid 直接杀。"""
    try:
        if sysplat.IS_WIN:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                                 capture_output=True, text=True, timeout=8).stdout or ""
            for ln in out.splitlines():
                parts = ln.split()
                if ("127.0.0.1:%d" % int(port)) in ln and "LISTENING" in ln.upper() \
                        and parts and parts[-1].isdigit():
                    return int(parts[-1])
        else:
            out = subprocess.run(["lsof", "-nP", "-tiTCP:%d" % int(port), "-sTCP:LISTEN"],
                                 capture_output=True, text=True, timeout=8).stdout or ""
            for ln in out.splitlines():
                if ln.strip().isdigit():
                    return int(ln.strip())
    except Exception:
        pass
    return 0


def _is_panel_cmd(cmd, strict=False):
    """按命令行核对是否本程序看板/启动器（排除驱动、exit.py 和测试脚本）。"""
    c = (cmd or "").replace("\\", "/").strip()
    if not c:
        return False
    if _DRIVER_SCRIPT_RE.search(c) or _DRIVER_FLAG_RE.search(c) or _EXIT_SCRIPT_RE.search(c):
        return False
    matched = bool(_PANEL_SCRIPT_RE.search(c) or _PACKAGED_EXE_RE.search(c))
    if not matched:
        return False
    if strict and not _in_scan_scope(c):
        return False
    return True


def _is_driver_cmd(cmd, strict=False):
    """按命令行核对是否本程序驱动。strict=False 用于已落盘的 driver.pid，strict=True 用于进程表扫描。"""
    c = (cmd or "").replace("\\", "/").strip()
    if not c:
        return not strict            # pid 文件读不到命令行时信文件；全机扫描读不到绝不杀
    if _EXIT_SCRIPT_RE.search(c):
        return False
    if strict:
        if not _in_scan_scope(c):
            return False
        if _PACKAGED_EXE_RE.search(c):
            return bool(_DRIVER_FLAG_RE.search(c))
        return bool(_DRIVER_SCRIPT_RE.search(c))
    return bool(_DRIVER_SCRIPT_RE.search(c) or _DRIVER_FLAG_RE.search(c))


def _is_caff_cmd(cmd):
    c = (cmd or "").replace("\\", "/").strip().lower()
    if not c:
        return True
    return "caffeinate" in c or "systemd-inhibit" in c


def _is_panel(pid):
    """核对 pid 确实是本程序的 看板/启动器，不是碰巧占用端口的别的软件。
    四种形态都要认：python launcher.py、python serve.py、Windows 挂机助手.exe、macOS 挂机助手.app。"""
    return _is_panel_cmd(sysplat.pid_cmdline(pid), strict=False)


def _is_driver(pid):
    return _is_driver_cmd(sysplat.pid_cmdline(pid), strict=False)


def _wait_gone(pid, secs=8.0):
    end = time.time() + secs
    while time.time() < end:
        if not sysplat.pid_alive(pid):
            return True
        time.sleep(0.4)
    return not sysplat.pid_alive(pid)


def _wait_all_gone(pids, secs=8.0):
    """并发等待多个进程退出，返回到期后仍存活的 pid 列表。"""
    alive = [int(p) for p in pids if p and sysplat.pid_alive(p)]
    end = time.time() + secs
    while alive and time.time() < end:
        alive = [p for p in alive if sysplat.pid_alive(p)]
        if not alive:
            return []
        time.sleep(0.35)
    return [p for p in alive if sysplat.pid_alive(p)]


def _all_panel_ports():
    """收集各数据目录 panel-url.txt 里的端口及默认端口（去重）。"""
    ports = []
    for d in _app_dirs():
        m = re.search(r":(\d+)", _read(os.path.join(d, "panel-url.txt")))
        if m:
            p = int(m.group(1))
            if p not in ports:
                ports.append(p)
    p0 = _panel_port()
    if p0 not in ports:
        ports.append(p0)
    return ports


def _discover_drivers():
    """汇总所有存活的本程序驱动：多目录 driver.pid + 进程表兜底扫描。

    返回 (alive_pids, stale_pid_files, invalid_pid_files)。
    """
    me = os.getpid()
    alive = []
    seen = set()
    stale_files = []
    invalid_files = []

    for d in _app_dirs():
        pf = os.path.join(d, "driver.pid")
        pid = _pid(pf)
        if not pid:
            if os.path.exists(pf):
                stale_files.append(pf)
            continue
        if pid == me or not sysplat.pid_alive(pid):
            stale_files.append(pf)
            continue
        if not _is_driver(pid):
            invalid_files.append(pf)
            continue
        if pid not in seen:
            seen.add(pid)
            alive.append(pid)

    # 进程表兜底：捕获 .pid 被覆盖、丢失或跨源码/打包目录遗留的历史孤儿驱动
    for pid, _ppid, cmd in sysplat.list_processes():
        if not pid or pid == me or pid in seen:
            continue
        if _is_driver_cmd(cmd, strict=True) and sysplat.pid_alive(pid):
            seen.add(pid)
            alive.append(pid)

    return alive, stale_files, invalid_files


def _discover_panels(exclude_pids=None):
    """汇总所有存活的本程序看板/启动器：多目录 panel.pid + 端口反查 + 进程表兜底扫描。

    返回 (alive_pids, foreign_ports, stale_pid_files)。
    """
    skip = {os.getpid()} | {int(x) for x in (exclude_pids or ()) if x}
    alive = []
    seen = set()
    foreign_ports = []
    stale_files = []

    for d in _app_dirs():
        pf = os.path.join(d, "panel.pid")
        pid = _pid(pf)
        if not pid:
            if os.path.exists(pf):
                stale_files.append(pf)
            continue
        if pid in skip:
            continue
        if not sysplat.pid_alive(pid):
            stale_files.append(pf)
            continue
        # panel.pid 是本程序自己写的：能读到命令行就核对，读不到（受限沙箱/Windows）就信文件
        cmd = (sysplat.pid_cmdline(pid) or "").replace("\\", "/")
        trusted = (not cmd) or _is_panel_cmd(cmd, strict=False)
        if trusted:
            if pid not in seen:
                seen.add(pid)
                alive.append(pid)
        else:
            stale_files.append(pf)

    # 端口反查（必须严格核对命令行）
    for port in _all_panel_ports():
        pid = _pid_by_port(port)
        if not pid or pid in skip:
            continue
        if _is_panel(pid):
            if pid not in seen and sysplat.pid_alive(pid):
                seen.add(pid)
                alive.append(pid)
        else:
            foreign_ports.append(port)

    # 进程表兜底
    for pid, _ppid, cmd in sysplat.list_processes():
        if not pid or pid in skip or pid in seen:
            continue
        if _is_panel_cmd(cmd, strict=True) and sysplat.pid_alive(pid):
            seen.add(pid)
            alive.append(pid)

    return alive, foreign_ports, stale_files


def _discover_caffeinates():
    """汇总本程序关联的防休眠进程：多目录 caffeinate.pid + macOS 进程表关联扫描。"""
    me = os.getpid()
    alive = []
    seen = set()
    stale_files = []

    for d in _app_dirs():
        pf = os.path.join(d, "caffeinate.pid")
        pid = _pid(pf)
        if not pid:
            if os.path.exists(pf):
                stale_files.append(pf)
            continue
        if pid == me or not sysplat.pid_alive(pid):
            stale_files.append(pf)
            continue
        if _is_caff_cmd(sysplat.pid_cmdline(pid)):
            if pid not in seen:
                seen.add(pid)
                alive.append(pid)
        else:
            stale_files.append(pf)

    if sysplat.IS_MAC:
        procs = sysplat.list_processes()
        cmd_by_pid = {p: c for p, _, c in procs}
        isolated = _is_isolated()
        for pid, ppid, cmd in procs:
            if not pid or pid == me or pid in seen:
                continue
            m = _OUR_CAFF_RE.search(cmd or "")
            if not m:
                continue
            target_pid = int(m.group(1))
            belongs = False
            if target_pid in _SEEN_PIDS or ppid in _SEEN_PIDS:
                belongs = True
            else:
                tcmd = cmd_by_pid.get(target_pid, "")
                if tcmd and (_is_driver_cmd(tcmd, strict=True) or _is_panel_cmd(tcmd, strict=True)):
                    belongs = True
                elif (not isolated) and (not sysplat.pid_alive(target_pid)):
                    # 目标进程已死的 caffeinate -dims -w <dead_pid> 孤儿
                    belongs = True
            if belongs and sysplat.pid_alive(pid):
                seen.add(pid)
                alive.append(pid)

    return alive, stale_files


def _record(done, errors):
    """留一行退出记录，方便“我说退了但浏览器还开着”时回看。不阻塞退出。"""
    try:
        lines = []
        if os.path.exists(EXIT_LOG):
            with open(EXIT_LOG, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-199:]
        lines.append("%s | 已停: %s | 失败: %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"),
            "、".join(done) or "无", "、".join(errors) or "无"))
        with open(EXIT_LOG, "w", encoding="utf-8") as f:
            f.writelines(lines)
    except Exception:
        pass


def _run_step(fn):
    try:
        ok_msg, err = fn()
        return ok_msg or "", err or ""
    except Exception as e:
        return "", "意外错误：%s" % str(e)[:100]


# ---------------------------------------------------------------- 各步骤
def _signal_stop():
    """让看板把驱动标记为人工停（挡住看门狗），同时给所有数据目录写 stop 纸条。"""
    notified = False
    for port in _all_panel_ports():
        url = "http://127.0.0.1:%d/control?cmd=stop" % port
        try:
            with _OPENER.open(url, timeout=3) as r:
                if r.status == 200:
                    notified = True
        except Exception:
            pass
    # 无论看板在不在，也往所有相关数据目录写一份 control.json 纸条，确保跨目录旧驱动也能读到
    wrote = 0
    last_err = ""
    for d in _app_dirs():
        ctl = os.path.join(d, "control.json")
        # 只在当前目录或已经存在过运行时文件的目录写纸条，避免在无关目录凭空造文件
        if d != APP and not any(os.path.exists(os.path.join(d, fn))
                                for fn in ("control.json", "driver.pid", "status.json")):
            continue
        try:
            tmp = ctl + ".exit.%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"cmd": "stop", "ts": int(time.time())}, f)
            sysplat.replace_retry(tmp, ctl)
            wrote += 1
        except Exception as e:
            last_err = str(e)[:60]
    if notified:
        return True, "已通知看板"
    if wrote:
        return True, "已写停止纸条"
    return False, "停止指令没送出去：%s" % (last_err or "无可用目录")


def stop_multi():
    """双实例：multi.py 自己有 --stop，记的是进程组，别在这里另写一套。"""
    try:
        with open(MULTI, "r", encoding="utf-8") as f:
            d = json.load(f)
        alive = [x for x in (d.get("instances") or {}).values()
                 if x.get("pid") and sysplat.pid_alive(x["pid"])]
    except Exception:
        alive = []
    if not alive:
        return "双实例没在跑", ""
    try:
        import multi
        rc = multi.stop(quiet=True)
    except Exception as e:
        return "", "双实例停不掉：%s" % str(e)[:60]
    return ("双实例已停（%d 个）" % len(alive),
            "" if rc == 0 else "双实例有进程没停干净")


def stop_driver():
    pids, stale_files, invalid_files = _discover_drivers()
    for pf in stale_files + invalid_files:
        _unlink(pf)
    if not pids:
        if invalid_files:
            return "驱动 pid 已失效（没动那个进程）", ""
        return "驱动没在跑", ""
    _SEEN_PIDS.update(pids)
    _sent, how = _signal_stop()
    left = _wait_all_gone(pids, 8.0)
    killed, failed = [], []
    for pid in left:
        if sysplat.kill_pid(pid):
            killed.append(pid)
        else:
            failed.append(pid)
    # 清理所有数据目录下已退出的 driver.pid
    for d in _app_dirs():
        pf = os.path.join(d, "driver.pid")
        fpid = _pid(pf)
        if not fpid or (fpid not in failed and not sysplat.pid_alive(fpid)):
            _unlink(pf)
    if failed:
        return "", "驱动停不掉（pid %s）：关掉后手动删 driver.pid" % ",".join(map(str, failed))
    if not killed:
        suffix = "（%d 个）" % len(pids) if len(pids) > 1 else ""
        return "驱动已停%s（%s，进度已存）" % (suffix, how), ""
    if len(pids) == 1:
        return "驱动没响应，已强制结束", ""
    return "驱动已停（共 %d 个，其中 %d 个强制结束）" % (len(pids), len(killed)), ""


def stop_panel(exclude_pids=None):
    pids, foreign_ports, stale_files = _discover_panels(exclude_pids=exclude_pids)
    for pf in stale_files:
        _unlink(pf)
    if not pids:
        if foreign_ports:
            return "端口 %d 被别的程序占着，没动它" % foreign_ports[0], ""
        return "看板没在跑", ""
    _SEEN_PIDS.update(pids)
    stopped, failed = [], []
    for pid in pids:
        if sysplat.kill_pid(pid):
            stopped.append(pid)
        else:
            failed.append(pid)
    for d in _app_dirs():
        pf = os.path.join(d, "panel.pid")
        fpid = _pid(pf)
        if not fpid or (fpid in stopped) or (not sysplat.pid_alive(fpid)):
            _unlink(pf)
    if failed:
        return "", "看板停不掉（pid %s）：手动关掉那个黑窗口再试" % ",".join(map(str, failed))
    own_ports = [p for p in _all_panel_ports() if p not in foreign_ports]
    for _ in range(15):
        if not any(_port_busy(p) for p in own_ports):
            break
        time.sleep(0.4)
    return "看板和启动器已停（pid %s）" % ",".join(map(str, stopped)), ""


def stop_browser():
    port = _cdp_port()
    up = _port_busy(port, 0.6)
    if not up:
        return "调试浏览器没在跑", ""
    try:
        with _OPENER.open("http://127.0.0.1:%d/json/version" % port, timeout=2) as r:
            d = json.loads(r.read().decode("utf-8"))
        ws = d.get("webSocketDebuggerUrl")
        if not ws:
            return "", "端口 %d 的调试服务没给连接地址，不敢乱关" % port
        import cdp
        c = cdp.connect(ws)
        try:
            # Browser.close 会直接断开连接，异常是正常的，看端口判断结果
            try:
                c.call("Browser.close", {}, timeout=8)
            except Exception:
                pass
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
        for _ in range(10):
            if not _port_busy(port, 0.4):
                return "专用调试浏览器已关", ""
            time.sleep(0.4)
        return "", "调试浏览器还开着（端口 %d）：可手动关掉那个专用窗口" % port
    except Exception as e:
        return "", "调试浏览器关不掉：%s" % str(e)[:60]


def stop_caffeinate():
    try:
        sysplat.allow_sleep()
    except Exception:
        pass
    pids, stale_files = _discover_caffeinates()
    for pf in stale_files:
        _unlink(pf)
    if not pids:
        return "防休眠没在开", ""
    stopped, failed = [], []
    for pid in pids:
        if sysplat.kill_pid(pid, tree=False):
            stopped.append(pid)
        else:
            failed.append(pid)
    for d in _app_dirs():
        pf = os.path.join(d, "caffeinate.pid")
        fpid = _pid(pf)
        if not fpid or (fpid in stopped) or (not sysplat.pid_alive(fpid)):
            _unlink(pf)
    if failed:
        return "", "防休眠停不掉（pid %s）" % ",".join(map(str, failed))
    if len(stopped) == 1:
        return "防休眠已结束", ""
    return "防休眠已结束（%d 个）" % len(stopped), ""


STEPS = [
    ("双实例", stop_multi),
    ("驱动", stop_driver),
    ("看板/启动器", stop_panel),
    ("调试浏览器", stop_browser),
    ("防休眠", stop_caffeinate),
]


def status_lines():
    """--check：只看状态，不动任何东西。"""
    out = []
    dpids, _, _ = _discover_drivers()
    out.append("驱动：%s" % ("在跑（pid %s）" % ",".join(map(str, dpids)) if dpids else "没在跑"))
    ppids, _, _ = _discover_panels()
    panel_on = bool(ppids) or _port_busy(_panel_port())
    pdetail = ("，pid %s" % ",".join(map(str, ppids))) if ppids else ""
    out.append("看板：%s（端口 %d%s）" % ("在跑" if panel_on else "没在跑", _panel_port(), pdetail))
    out.append("调试浏览器：%s（端口 %d）" %
               ("在跑" if _port_busy(_cdp_port()) else "没在跑", _cdp_port()))
    cpids, _ = _discover_caffeinates()
    out.append("防休眠：%s" % ("在跑（pid %s）" % ",".join(map(str, cpids)) if cpids else "没在开"))
    out.append("看板地址：%s" % (_read(PANEL_URL) or "—"))
    return out


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    quiet = "--quiet" in args
    if "--check" in args:
        for ln in status_lines():
            print(ln)
        return 0

    if not quiet:
        print("========== 挂机助手 · 一键退出 ==========", flush=True)
    done, errors = [], []
    for i, (label, fn) in enumerate(STEPS, 1):
        ok, err = _run_step(fn)
        if ok:
            done.append(label)
        if err:
            errors.append("%s：%s" % (label, err))
        if not quiet:
            print("[%d/%d] %s：%s" % (i, len(STEPS), label, ok or err), flush=True)

    _record(done, errors)
    # 五次都说“没在跑”= 重复触发；照样算成功，别让人以为出错
    nothing = not done and not errors
    if quiet:
        return 1 if errors else 0
    if errors:
        print("", flush=True)
        print("❌ 有 %d 项没停干净：" % len(errors), flush=True)
        for e in errors:
            print("   " + e, flush=True)
        print("   上面几项可以手动关掉，其他已经收干净了。", flush=True)
        return 1
    if nothing:
        print("", flush=True)
        print("✅ 本来就没在跑，不用退。", flush=True)
    else:
        print("", flush=True)
        print("✅ 已全部退出。刷课进度、成绩和用户数据都留着，"
              "下次双击「一键刷课」接着来。", flush=True)
    print("(本窗口 3 秒后自动关闭)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
