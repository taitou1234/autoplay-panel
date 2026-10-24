#!/usr/bin/env python3
"""跨平台支撑层：防休眠 / 通知 / Edge 定位 / 进程存活与结束。

目标：纯标准库，Windows 与 macOS 都跑得起来，不引任何 pip 包。
"""
import os
import sys
import time
import shutil
import subprocess

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

APP_LABEL = os.environ.get("AUTOPLAY_APP_NAME", "挂机助手")

# --------------------------------------------------------------------------
# 目录（区分可写数据目录与只读资源目录，兼容 PyInstaller 单文件模式）
# --------------------------------------------------------------------------
def app_dir():
    """可写目录：源码运行时=脚本目录；打包后=exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def res_dir():
    """只读资源目录：打包后是解压出来的临时目录 _MEIPASS。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# 控制台编码（Windows 下 cmd 默认 GBK，中文日志会炸 / 乱码）
# --------------------------------------------------------------------------
def fix_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# --------------------------------------------------------------------------
# 防休眠
# --------------------------------------------------------------------------
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002
_sleep_state = {"held": False, "why": ""}


def prevent_sleep(reason=""):
    """阻止系统进入睡眠/待机，直到 allow_sleep() 或进程退出。"""
    if _sleep_state["held"]:
        return True
    try:
        if IS_WIN:
            import ctypes
            flags = _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED
            ok = ctypes.windll.kernel32.SetThreadExecutionState(flags)
            if not ok:
                # 某些精简/服务器版只允许 SYSTEM_REQUIRED
                ok = ctypes.windll.kernel32.SetThreadExecutionState(
                    _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
            _sleep_state["held"] = bool(ok)
            _sleep_state["why"] = reason or "SetThreadExecutionState"
            return bool(ok)
        if IS_MAC:
            # caffeinate 跟着本进程生命周期走，进程没了断言自动释放
            p = subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _sleep_state["held"] = True
            _sleep_state["why"] = "caffeinate pid %d" % p.pid
            return True
        # Linux 尽力而为
        if shutil.which("systemd-inhibit"):
            subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "sleep", "infinity"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _sleep_state["held"] = True
            _sleep_state["why"] = "systemd-inhibit"
            return True
    except Exception as e:
        _sleep_state["why"] = "failed: %s" % e
    return False


def allow_sleep():
    if not _sleep_state["held"]:
        return
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
    except Exception:
        pass
    _sleep_state["held"] = False


def sleep_state():
    return dict(_sleep_state)


# --------------------------------------------------------------------------
# 桌面通知
# --------------------------------------------------------------------------
_notify_state = {"last": 0.0, "last_msg": ""}


def notify(title, msg, min_gap=15):
    """桌面通知。失败一律静默——通知不该拖垮主循环。"""
    now = time.time()
    if msg == _notify_state["last_msg"] and now - _notify_state["last"] < min_gap:
        return
    _notify_state["last"] = now
    _notify_state["last_msg"] = msg
    try:
        if IS_MAC:
            def esc(s):
                s = str(s).replace("\\", "\\\\").replace('"', '\\"')
                # AppleScript 的字符串里塞不下裸换行 —— 一塞整条通知就静默失败
                # （报错还被吞掉，表现为"通知从来没弹过"）。折行的地方用"；"接上。
                return "；".join(p.strip() for p in s.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
            subprocess.run(["osascript", "-e",
                            'display notification "%s" with title "%s"' % (esc(msg), esc(title))],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
            return
        if IS_WIN:
            _win_toast(title, msg)
            return
    except Exception:
        pass


def _win_toast(title, msg):
    """PowerShell 走 WinRT toast，不装任何包。失败就拉倒（面板还有 banner）。"""
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$x=$t.GetElementsByTagName('text');"
        "$x.Item(0).AppendChild($t.CreateTextNode($env:AP_TITLE)) > $null;"
        "$x.Item(1).AppendChild($t.CreateTextNode($env:AP_MSG)) > $null;"
        "$n=[Windows.UI.Notifications.ToastNotification]::new($t);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Microsoft.Windows.Shell.RunDialog').Show($n);"
    )
    env = dict(os.environ)
    env["AP_TITLE"] = str(title)[:60]
    env["AP_MSG"] = str(msg)[:120]
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, env=env)


# --------------------------------------------------------------------------
# Edge 定位与启动
# --------------------------------------------------------------------------
def find_edge():
    """返回 msedge 可执行文件路径，找不到返回 None。"""
    cands = []
    if IS_MAC:
        cands += ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  os.path.expanduser("~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    elif IS_WIN:
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LocalAppData")):
            if base:
                cands.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        cands += [r"C:\Program Files (x86)\Microsoft Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft Edge\Application\msedge.exe"]
    else:
        cands += ["/usr/bin/microsoft-edge", "/usr/bin/microsoft-edge-stable"]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    for name in ("msedge", "microsoft-edge", "microsoft-edge-stable"):
        p = shutil.which(name)
        if p:
            return p
    return None


def find_chrome():
    cands = []
    if IS_MAC:
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    elif IS_WIN:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LocalAppData")):
            if base:
                cands.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for c in cands:
        if os.path.isfile(c):
            return c
    return shutil.which("google-chrome")


def default_profile_dir(home=None):
    """调试专用浏览器配置目录（与用户日常配置隔离）。"""
    base = home or os.path.expanduser("~")
    if IS_WIN:
        root = os.environ.get("LOCALAPPDATA") or os.path.join(base, "AppData", "Local")
    elif IS_MAC:
        root = os.path.join(base, "Library", "Application Support")
    else:
        root = os.environ.get("XDG_DATA_HOME") or os.path.join(base, ".local", "share")
    return os.path.join(root, "autoplay-debug-profile")


def launch_browser(url, port=9222, profile=None, exe=None, size=None):
    """用调试端口拉起一个独立配置的浏览器，返回子进程（失败返回 None）。

    size 给 "宽,高"（如 "1440,900"）。不指定时 Chromium 会用一个很怪的默认尺寸
    （或者沿用 profile 里上次的残留），第一次打开会难看得多。
    """
    exe = exe or find_edge() or find_chrome()
    if not exe:
        return None
    profile = profile or default_profile_dir()
    os.makedirs(profile, exist_ok=True)
    # 13 寸 MacBook 逻辑分辨率约 1440×900，给 1360×860 才不会顶到屏幕边缘
    size = size or os.environ.get("AUTOPLAY_WINDOW", "1360,860")
    args = [exe, "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % profile,
            "--window-size=%s" % size,
            "--window-position=60,40",
            "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate", url]
    kw = {}
    if IS_WIN:
        kw["creationflags"] = 0x00000008  # DETACHED_PROCESS
    else:
        kw["start_new_session"] = True
    try:
        return subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **kw)
    except Exception:
        return None


# --------------------------------------------------------------------------
# 进程存活 / 结束（跨平台）
# --------------------------------------------------------------------------
def pid_alive(pid):
    if not pid:
        return False
    pid = int(pid)
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            code = wintypes.DWORD()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return bool(ok) and code.value == STILL_ACTIVE
        except Exception:
            pass
        try:
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                                 capture_output=True, text=True, timeout=8).stdout
            return str(pid) in (out or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except Exception:
        return False


def pid_cmdline(pid):
    """试试读一个 pid 的命令行（读不到返回空串）。只用来核对“这个 pid 是不是驱动”。"""
    try:
        if IS_WIN:
            out = subprocess.run(
                ["wmic", "process", "where", "ProcessId=%d" % int(pid), "get", "CommandLine"],
                capture_output=True, text=True, timeout=10).stdout or ""
        else:
            out = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                 capture_output=True, text=True, timeout=8).stdout or ""
        return out.strip()
    except Exception:
        return ""


def kill_pid(pid, tree=True):
    """结束进程。Windows 用 taskkill /T，POSIX 先 SIGTERM 再 SIGKILL。"""
    if not pid:
        return False
    pid = int(pid)
    if IS_WIN:
        try:
            args = ["taskkill", "/PID", str(pid)]
            if tree:
                args.insert(1, "/T")
            args.append("/F")
            subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            return True
        except Exception:
            return False
    try:
        os.kill(pid, 15)
        for _ in range(20):
            time.sleep(0.1)
            if not pid_alive(pid):
                return True
        os.kill(pid, 9)
        return True
    except Exception:
        return False


def replace_retry(tmp, dst, tries=12, wait=0.06):
    """os.replace 的 Windows 友好版。

    Windows 上目标文件正被别的进程读（serve.py 每 3 秒读一次 status.json）时，
    os.replace 会抛 PermissionError。重试一小会儿基本都能过去。
    """
    last = None
    for _ in range(max(1, tries)):
        try:
            os.replace(tmp, dst)
            return True
        except Exception as e:
            last = e
            time.sleep(wait)
    if last:
        raise last
    return False


def popen_detached(args, cwd=None, log_path=None):
    """后台启动子进程（不随控制台/父进程退出）。"""
    logf = open(log_path, "ab") if log_path else subprocess.DEVNULL
    kw = {"cwd": cwd, "stdout": logf, "stderr": logf,
          "stdin": subprocess.DEVNULL}
    if IS_WIN:
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        return subprocess.Popen(args, **kw)
    finally:
        # 父进程的 DEVNULL 单例不会被 close；只有真打开日志文件时才需要关。
        # 子进程已经拿到自己的副本，父进程这份不关的话，serve 每拉起一次驱动
        # 就漏一个文件描述符，长期挂机越积越多。
        if log_path:
            try:
                logf.close()
            except Exception:
                pass


def open_url(url, cdp_port=None):
    """打开一个地址（面板用）。macOS 上点名 Open 用 Edge/Chrome，绝不弹 Safari。"""
    try:
        if IS_MAC:
            if find_edge():
                subprocess.run(["open", "-a", "Microsoft Edge", url],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            if find_chrome():
                subprocess.run(["open", "-a", "Google Chrome", url],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            subprocess.run(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif IS_WIN:
            os.startfile(url)  # noqa: S606
        else:
            subprocess.run(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False
