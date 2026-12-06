#!/usr/bin/env python3
"""跨平台支撑层：防休眠 / 通知 / Edge 定位 / 进程存活与结束。

目标：纯标准库，Windows 与 macOS 都跑得起来，不引任何 pip 包。
"""
import atexit
import os
import sys
import time
import shutil
import subprocess
import threading

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

APP_LABEL = os.environ.get("AUTOPLAY_APP_NAME", "挂机助手")

# --------------------------------------------------------------------------
# 目录（区分可写数据目录与只读资源目录，兼容 PyInstaller 单文件模式）
# --------------------------------------------------------------------------
def _dir_writable(d):
    """往目录里偷偷建个小文件试试能不能写（建完就删，不留垃圾）。"""
    try:
        p = os.path.join(d, ".write-probe-%d" % os.getpid())
        with open(p, "wb"):
            pass
        os.remove(p)
        return True
    except Exception:
        return False


_user_data_root_cache = None


def _user_data_root():
    """各系统放“我这个程序的数据”的正规位置。"""
    global _user_data_root_cache
    if _user_data_root_cache:
        return _user_data_root_cache
    if IS_WIN:
        root = (os.environ.get("LOCALAPPDATA")
                or os.path.join(os.path.expanduser("~"), "AppData", "Local"))
    elif IS_MAC:
        root = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        root = os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share")
    _user_data_root_cache = root
    return root


_appdir_cache = {}


# 打包版首次启动时自动从旧同级目录迁到系统用户数据目录的文件清单（只复制不删除）
LEGACY_DATA_FILES = (
    "notify.json", "settings.json", "memory.json", "progress.json",
    "tasks.json", "courses.json", "course_names.json", "course_names_auto.json",
    "course_progress.json", "uooc_progress.json", "hw_deadlines.json",
    "grades_hist.json", "grades_snapshot.json", "grades_platforms.json",
    "mail_items.json", "academic_overrides.json", "platform_courses.json",
    "risk.json", "update.json", "feedback.json",
    "discuss.json", "discuss_convs.json", "discuss_history.json",
    "discuss_progress.json", "discuss_rate.json", "discuss_runs.jsonl",
    "discuss_state.json",
)


def _migrate_legacy_data(src_dir, dst_dir):
    """把旧版本留在程序同级目录的用户数据无感复制到系统用户数据目录。

    只复制目标目录尚不存在的文件，绝不覆盖新数据，也绝不删源文件（安全可回退）。
    """
    if not src_dir or not dst_dir:
        return 0
    try:
        if os.path.realpath(src_dir) == os.path.realpath(dst_dir):
            return 0
    except Exception:
        return 0
    copied = 0
    for name in LEGACY_DATA_FILES:
        sp = os.path.join(src_dir, name)
        dp = os.path.join(dst_dir, name)
        if os.path.isfile(sp) and not os.path.exists(dp):
            try:
                shutil.copy2(sp, dp)
                copied += 1
            except Exception:
                pass
    return copied


def app_dir():
    """可写用户数据目录：源码运行时=脚本目录；双端打包版=系统应用数据目录。

    为什么要把打包版的「软件本体」与「用户数据」分家：
      以前打包版把 notify.json / hw_deadlines.json / memory.json 写在程序同级目录，
      用户升级覆盖新版（如 macOS 拖进 Applications 替换）时，所有配置和进度会全清零。
      分家后固定存在系统标准目录，覆盖升级数据零丢失：
        Windows → %LOCALAPPDATA%\\挂机助手
        macOS   → ~/Library/Application Support/挂机助手
        Linux   → ~/.local/share/挂机助手
      首次启动会自动把旧同级目录里的用户数据复制过来（只拷不删）。
      如需U盘便携模式，在程序同级目录放一个空文件 portable.flag 即可退回同级目录。

    AUTOPLAY_DATA_DIR 优先级最高 —— 双实例（multi.py）各自隔离依赖它。
    """
    forced = (os.environ.get("AUTOPLAY_DATA_DIR") or "").strip()
    if forced:
        try:
            os.makedirs(forced, exist_ok=True)
            return forced
        except Exception:
            pass                       # 建不出来就走原来的兜底，别让程序崩
    frozen = bool(getattr(sys, "frozen", False))
    want_user_dir = frozen or (os.environ.get("AUTOPLAY_USER_DATA") == "1")
    key = os.path.dirname(os.path.abspath(sys.executable if frozen else __file__))
    cache_key = (key, want_user_dir)
    if cache_key in _appdir_cache:
        return _appdir_cache[cache_key]
    portable = os.path.isfile(os.path.join(key, "portable.flag"))
    if want_user_dir and not portable:
        d = os.path.join(_user_data_root(), APP_LABEL)
        try:
            os.makedirs(d, exist_ok=True)
            _migrate_legacy_data(key, d)
        except Exception:
            d = key
    else:
        d = key
        if not _dir_writable(d):
            d = os.path.join(_user_data_root(), APP_LABEL)
            try:
                os.makedirs(d, exist_ok=True)
                _migrate_legacy_data(key, d)
            except Exception:
                d = key                # 兜底也建不出来就回原目录，别让程序崩
    _appdir_cache[cache_key] = d
    return d


def res_dir():
    """只读资源目录：打包后是解压出来的临时目录 _MEIPASS。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return os.path.dirname(os.path.abspath(__file__))


def all_app_dirs():
    """返回本程序可能使用过的所有数据目录（去重、仅保留实际存在的目录）。

    用途：源码版（程序/）与打包版（~/Library/Application Support/挂机助手 或
    %LOCALAPPDATA%\\挂机助手）曾混跑时，exit.py / serve.py 可跨目录找到旧的
    .pid / panel-url.txt，不让历史进程脱管。

    当显式设置了 AUTOPLAY_DATA_DIR（双实例 multi.py 或离线单元测试）时，
    严格只返回当前隔离目录，避免跨实例或跨测试波及宿主机服务。
    """
    cur = app_dir()
    if (os.environ.get("AUTOPLAY_DATA_DIR") or "").strip():
        return [cur] if cur and os.path.isdir(cur) else []
    cands = [
        cur,
        os.path.join(_user_data_root(), APP_LABEL),
        os.path.dirname(os.path.abspath(__file__)),
    ]
    if getattr(sys, "frozen", False):
        cands.append(os.path.dirname(os.path.abspath(sys.executable)))
    out, seen = [], set()
    for d in cands:
        if not d or not os.path.isdir(d):
            continue
        try:
            real = os.path.realpath(d)
        except Exception:
            real = os.path.abspath(d)
        if real not in seen:
            seen.add(real)
            out.append(d)
    return out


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
_sleep_state = {"held": False, "why": "", "pid": 0}
_sleep_proc = None
_sleep_caff_file = ""
_sleep_atexit_registered = False


def _write_caff_pid(pid):
    global _sleep_caff_file
    try:
        p = os.path.join(app_dir(), "caffeinate.pid")
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(int(pid)))
        _sleep_caff_file = p
    except Exception:
        _sleep_caff_file = ""


def _clear_caff_pid(expected_pid=0):
    global _sleep_caff_file
    paths = []
    if _sleep_caff_file:
        paths.append(_sleep_caff_file)
    try:
        cur_p = os.path.join(app_dir(), "caffeinate.pid")
        if cur_p not in paths:
            paths.append(cur_p)
    except Exception:
        pass
    for p in paths:
        try:
            if not os.path.isfile(p):
                continue
            raw = ""
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read().strip()
            except Exception:
                pass
            file_pid = int(raw) if raw.isdigit() else 0
            # 只删自己写的或已失效的 caffeinate.pid，不碰别人活着的记录
            if (not file_pid) or (expected_pid and file_pid == expected_pid) or (not pid_alive(file_pid)):
                os.remove(p)
        except Exception:
            pass
    _sleep_caff_file = ""


def prevent_sleep(reason=""):
    """阻止系统进入睡眠/待机，直到 allow_sleep() 或进程退出。"""
    global _sleep_proc, _sleep_atexit_registered
    if _sleep_state["held"]:
        # 子进程模式（macOS/Linux）若意外退出，允许重新拉起
        if _sleep_proc is not None and _sleep_proc.poll() is not None:
            _sleep_proc = None
            _sleep_state["held"] = False
            _sleep_state["pid"] = 0
        else:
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
            _sleep_state["pid"] = 0
            if ok and not _sleep_atexit_registered:
                atexit.register(allow_sleep)
                _sleep_atexit_registered = True
            return bool(ok)
        if IS_MAC:
            # caffeinate -w 跟着本进程生命周期走；同时保留句柄 + 写 caffeinate.pid + atexit，
            # 确保 allow_sleep() / 正常退出 / exit.py 都能立即释放，绝不残留。
            p = subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _sleep_proc = p
            _sleep_state["held"] = True
            _sleep_state["pid"] = p.pid
            _sleep_state["why"] = "caffeinate pid %d" % p.pid
            _write_caff_pid(p.pid)
            if not _sleep_atexit_registered:
                atexit.register(allow_sleep)
                _sleep_atexit_registered = True
            return True
        # Linux 尽力而为
        if shutil.which("systemd-inhibit"):
            p = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "sleep", "infinity"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _sleep_proc = p
            _sleep_state["held"] = True
            _sleep_state["pid"] = p.pid
            _sleep_state["why"] = "systemd-inhibit"
            if not _sleep_atexit_registered:
                atexit.register(allow_sleep)
                _sleep_atexit_registered = True
            return True
    except Exception as e:
        _sleep_state["why"] = "failed: %s" % e
    return False


def allow_sleep():
    global _sleep_proc
    held = _sleep_state.get("held")
    proc = _sleep_proc
    caff_pid = int(_sleep_state.get("pid") or 0)
    if not held and proc is None and not caff_pid:
        return
    _sleep_proc = None
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
        else:
            if proc is not None:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.5)
                        except Exception:
                            proc.kill()
                            try:
                                proc.wait(timeout=1.0)
                            except Exception:
                                pass
                except Exception:
                    pass
            elif caff_pid and pid_alive(caff_pid):
                cmd = (pid_cmdline(caff_pid) or "").lower()
                if "caffeinate" in cmd or "systemd-inhibit" in cmd:
                    kill_pid(caff_pid, tree=False)
            if IS_MAC:
                _clear_caff_pid(caff_pid)
    except Exception:
        pass
    _sleep_state["held"] = False
    _sleep_state["pid"] = 0


def sleep_state():
    return dict(_sleep_state)


# --------------------------------------------------------------------------
# 桌面通知
# --------------------------------------------------------------------------
_notify_state = {"last": 0.0, "last_msg": ""}
_dialog_lock = threading.Lock()


def alert_dialog(title, msg):
    """报警对话窗：不走通知中心，macOS 没有任何开关能拦住它（Windows 同理）。

    实测 2026-10-24：osascript 的 display notification 会被系统静默丢
    （"发送成功"但屏幕什么都没有——后台脚本没被授予"允许通知"的锅）。
    display dialog 是真窗口，不依赖任何通知授权，是弹窗路子里唯一守得住的。
    只弹一个：上一个还没关就不叠第二个（最多等 120 秒自动消失）。
    异常静默 —— 对话框不能反过来搞挂刷课。
    """
    if not _dialog_lock.acquire(blocking=False):
        return

    def _mac_show():
        try:
            def esc(s):
                s = str(s).replace("\\", "\\\\").replace('"', '\\"')
                return "；".join(p.strip() for p in s.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
            subprocess.run(["osascript", "-e",
                            'display dialog "%s" with title "%s" buttons {"知道了"} '
                            'default button "知道了" giving up after 120'
                            % (esc(msg), esc(title))],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=130)
        except Exception:
            pass
        finally:
            _dialog_lock.release()

    def _win_show():
        try:
            # 文本一律走环境变量，不拼进 PowerShell 字符串：以前只把反引号转义了，
            # 消息里带一个双引号就把整个命令串截断（课程名/平台文案都进得来），
            # 轻则弹窗乱码，重则执行半截命令（2026-10-25 修）。
            ps = ("(New-Object -ComObject WScript.Shell).Popup("
                  "$env:AP_MSG,0,$env:AP_TITLE,48)")
            env = dict(os.environ)
            env["AP_TITLE"] = str(title)[:60]
            env["AP_MSG"] = str(msg)[:240].replace("\r\n", " · ").replace("\n", " · ")
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, env=env)
        except Exception:
            pass
        finally:
            _dialog_lock.release()

    t = threading.Thread(target=_mac_show if IS_MAC else _win_show, daemon=True)
    t.start()


def show_error_dialog(title, msg, action_label=None, action_url=None):
    """阻塞式原生图形提示弹窗（无黑框打包版用于向用户报告致命启动问题）。

    Windows 走 Win32 MessageBoxW（不闪黑框、秒弹）；macOS 走 osascript display dialog。
    若提供 action_label + action_url，用户点击确认按钮会自动用系统默认浏览器打开该链接。
    """
    title_s = str(title or APP_LABEL)[:80]
    msg_s = str(msg or "")[:600]
    try:
        if IS_WIN:
            import ctypes
            if action_label and action_url:
                # MB_YESNO (0x04) | MB_ICONWARNING (0x30) | MB_TOPMOST (0x40000)
                full = msg_s + "\n\n是否立即「%s」？" % action_label
                ret = ctypes.windll.user32.MessageBoxW(
                    0, full, title_s, 0x04 | 0x30 | 0x40000
                )
                if ret == 6:  # IDYES
                    try:
                        os.startfile(action_url)  # noqa: S606
                    except Exception:
                        pass
            else:
                # MB_OK (0x00) | MB_ICONWARNING (0x30) | MB_TOPMOST (0x40000)
                ctypes.windll.user32.MessageBoxW(
                    0, msg_s, title_s, 0x00 | 0x30 | 0x40000
                )
            return True
        if IS_MAC:
            def _esc(s):
                s = str(s).replace("\\", "\\\\").replace('"', '\\"')
                return "\\n".join(s.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
            if action_label and action_url:
                btn_act = _esc(action_label)
                script = (
                    'set r to button returned of (display dialog "%s" '
                    'with title "%s" with icon caution '
                    'buttons {"关闭", "%s"} default button "%s")'
                    % (_esc(msg_s), _esc(title_s), btn_act, btn_act)
                )
                p = subprocess.run(["osascript", "-e", script],
                                   capture_output=True, text=True, timeout=180)
                if (p.stdout or "").strip() == action_label:
                    subprocess.run(["open", action_url],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                script = (
                    'display dialog "%s" with title "%s" with icon caution '
                    'buttons {"知道了"} default button "知道了"'
                    % (_esc(msg_s), _esc(title_s))
                )
                subprocess.run(["osascript", "-e", script],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
            return True
    except Exception:
        pass
    return False


def open_folder(path):
    """在系统文件管理器（资源管理器 / Finder）中打开指定目录。"""
    if not path:
        return False
    try:
        os.makedirs(path, exist_ok=True)
        if IS_WIN:
            os.startfile(path)  # noqa: S606
        elif IS_MAC:
            subprocess.run(["open", path],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.run(["xdg-open", path],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def focus_browser(exe=None):
    """尽量把专用浏览器窗口提到前台（二次双击唤起看板时体验更好）。"""
    if IS_MAC:
        try:
            exe = exe or find_edge() or find_chrome() or ""
            name = "Microsoft Edge" if "edge" in exe.lower() else "Google Chrome"
            subprocess.run(["osascript", "-e", 'tell application "%s" to activate' % name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        except Exception:
            pass


def play_alert_sound():
    """报警音：通知弹窗可能被 macOS/Windows 静默丢掉（尤其后台脚本的 osascript，
    系统端"允许通知"没开时一条都到不了，还显示"发送成功"），声音是守底线的
    提醒通道——听不听得到由系统音量说了算，不受通知中心权限管。
    异步播放（不出声也不拖垮主循环），失败一律静默。"""
    try:
        if IS_MAC:
            def _mac_play():
                for cand in ("/System/Library/Sounds/Glass.aiff",
                             "/System/Library/Sounds/Ping.aiff"):
                    if os.path.exists(cand):
                        try:
                            subprocess.run(["afplay", cand],
                                           stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, timeout=6)
                            return
                        except Exception:
                            continue
            t = threading.Thread(target=_mac_play, daemon=True)
            t.start()
            return
        if IS_WIN:
            def _win_beep():
                try:
                    subprocess.run(
                        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                         "(New-Object Media.SoundPlayer "
                         "'C:\\Windows\\Media\\Windows Notify System Generic.wav').PlaySync()"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
                except Exception:
                    pass
            t = threading.Thread(target=_win_beep, daemon=True)
            t.start()
            return
    except Exception:
        pass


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
                  r"C:\Program Files\Microsoft Edge\Application\msedge.exe",
                  _reg_app_path("msedge.exe")]   # 装在 D 盘等非标准位置也能问到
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


def _reg_app_path(exe_name):
    """Windows 注册表“App Paths”查程序安装位置（装在非标准盘时唯一可靠的线索）。

    读不到/没登记返回空串——调用方把它当普通候选路径处理即可。仅 Windows 有。
    2026-10-25：改用 Python 自带 winreg 直接读注册表，不再 spawn reg.exe 子进程
    —— 部分机器（含本机）安全策略会把 reg.exe 拉黑，子进程一起被杀；且原生读
    注册表没有进程创建开销，更快。64/32 位视图都查，行为与原版一致。
    """
    if not IS_WIN:
        return ""
    try:
        import winreg
        subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\%s" % exe_name
        for base in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(base, subkey, 0,
                                        winreg.KEY_READ | flag) as k:
                        p, _ = winreg.QueryValueEx(k, None)
                except OSError:
                    continue
                p = str(p).strip().strip('"')
                if p.lower().endswith(".exe") and os.path.isfile(p):
                    return p
    except Exception:
        pass
    return ""


def find_chrome():
    cands = []
    if IS_MAC:
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    elif IS_WIN:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LocalAppData")):
            if base:
                cands.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
        cands.append(_reg_app_path("chrome.exe"))   # 装在非标准盘时兜底
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return shutil.which("google-chrome")


def default_profile_dir(home=None):
    """独立调试浏览器配置目录（书签/登录/扩展都为空）——隔离模式才用。

    AUTOPLAY_PROFILE_DIR 可以指向别的目录（双实例各用一份配置，
    否则两个浏览器抢同一个 user-data-dir，第二个起不来）。
    """
    forced = (os.environ.get("AUTOPLAY_PROFILE_DIR") or "").strip()
    if forced:
        return forced
    base = home or os.path.expanduser("~")
    if IS_WIN:
        root = os.environ.get("LOCALAPPDATA") or os.path.join(base, "AppData", "Local")
    elif IS_MAC:
        root = os.path.join(base, "Library", "Application Support")
    else:
        root = os.environ.get("XDG_DATA_HOME") or os.path.join(base, ".local", "share")
    return os.path.join(root, "autoplay-debug-profile")


def user_profile_dir(exe=None):
    """用户日常那份浏览器配置：书签、登录、扩展、密码全在里面。

    2026-10-25 用户要求：刷课就用他自己的浏览器，不许再另起一个空白实例。
    以前默认开独立配置，结果点 Dock 图标进的是空窗口（没有书签、没有登录），
    而且它是当时唯一的浏览器进程，Dock 一切就被它接管，日常没法用。
    """
    exe = exe or find_edge() or find_chrome() or ""
    is_edge = "edge" in exe.lower()
    base = os.path.expanduser("~")
    if IS_WIN:
        root = os.environ.get("LOCALAPPDATA") or os.path.join(base, "AppData", "Local")
        return os.path.join(root, "Microsoft" if is_edge else "Google",
                            "Edge" if is_edge else "Chrome", "User Data")
    if IS_MAC:
        root = os.path.join(base, "Library", "Application Support")
        return os.path.join(root, "Microsoft Edge" if is_edge else "Google Chrome")
    root = os.environ.get("XDG_DATA_HOME") or os.path.join(base, ".local", "share")
    return os.path.join(root, "microsoft-edge" if is_edge else "google-chrome")


def browser_running(exe=None):
    """这个浏览器现在有没有在跑。"""
    exe = exe or find_edge() or find_chrome()
    if not exe:
        return False
    try:
        if IS_WIN:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % os.path.basename(exe)],
                                 capture_output=True, text=True, timeout=10).stdout or ""
            return os.path.basename(exe).lower() in out.lower()
        r = subprocess.run(["pgrep", "-f", exe], capture_output=True, text=True, timeout=10)
        return r.returncode == 0 and bool((r.stdout or "").strip())
    except Exception:
        return False


def quit_browser_gracefully(exe=None, wait=12.0):
    """请浏览器体面退出（正常退出会存会话，重开自动恢复标签，不丢页面）。"""
    exe = exe or find_edge() or find_chrome()
    if not exe or not browser_running(exe):
        return True
    try:
        if IS_MAC:
            name = "Microsoft Edge" if "edge" in exe.lower() else "Google Chrome"
            subprocess.run(["osascript", "-e", 'tell application "%s" to quit' % name],
                           capture_output=True, timeout=20)
        elif IS_WIN:
            subprocess.run(["taskkill", "/IM", os.path.basename(exe)],
                           capture_output=True, timeout=20)
        else:
            subprocess.run(["pkill", "-f", exe], capture_output=True, timeout=20)
    except Exception:
        pass
    deadline = time.time() + wait
    while time.time() < deadline:
        if not browser_running(exe):
            return True
        time.sleep(0.5)
    return not browser_running(exe)


# 拷配置时跳过的东西：纯缓存，几百兆，抄过去没意义还慢
_SEED_SKIP_DIRS = {
    "Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
    "DawnWebGPUCache", "GrShaderCache", "GraphiteDawnCache", "ShaderCache",
    "Service Worker", "Crashpad", "BrowserMetrics", "Segmentation Platform",
    "component_crx_cache", "extensions_crx_cache", "Snapshots",
    "OptimizationHints", "Safe Browsing", "ShaderCache2",
}
_SEED_SKIP_FILES = {"SingletonLock", "SingletonCookie", "SingletonSocket",
                    "DevToolsActivePort", "lockfile", "BrowserMetrics-spare.pma"}

_SEED_MARK = ".seeded-from-user"


def seed_profile_from_user(profile=None, exe=None):
    """把用户自己那份浏览器配置（书签/密码/扩展/登录）拷一份到刷课专用目录。

    为什么不能直接用默认配置目录开调试端口：Chromium 136+ 出于安全（防偷 cookie）
    对"默认 user-data-dir"一律不开 --remote-debugging-port —— 实测浏览器起来了、
    端口永远不监听。所以只能拷一份过来用，打开看到的就是他熟悉的那套书签和登录。
    只拷一次：目录里有 .seeded-from-user 标记就跳过。
    """
    profile = profile or default_profile_dir()
    src = user_profile_dir(exe)
    if not src or not os.path.isdir(src):
        return False
    if os.path.exists(os.path.join(profile, _SEED_MARK)):
        return True
    if os.path.isdir(os.path.join(profile, "Default")):
        return False                       # 已经有自己的数据，别覆盖用户的东西
    os.makedirs(profile, exist_ok=True)
    n = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in _SEED_SKIP_DIRS]
        rel = os.path.relpath(root, src)
        dst = profile if rel == "." else os.path.join(profile, rel)
        try:
            os.makedirs(dst, exist_ok=True)
        except Exception:
            continue
        for fn in files:
            if fn in _SEED_SKIP_FILES:
                continue
            try:
                shutil.copy2(os.path.join(root, fn), os.path.join(dst, fn))
                n += 1
            except Exception:
                pass
    try:
        with open(os.path.join(profile, _SEED_MARK), "w", encoding="utf-8") as f:
            f.write("%s\n%d files\n" % (src, n))
    except Exception:
        pass
    return n > 0


def browser_profile_mode():
    """shared（默认，刷课用你配置的副本）= 要空配置请设 AUTOPLAY_BROWSER_PROFILE=isolated。"""
    return os.environ.get("AUTOPLAY_BROWSER_PROFILE", "shared").strip().lower()


def multi_mode():
    """双实例模式：AUTOPLAY_MULTI=1。

    唯一的区别是**不去关别人开着的浏览器** —— 正常模式下 launch_browser 会先把
    已开的 Edge 请出去（避免出现两个窗口），双实例时这一关会把另一个实例的
    浏览器直接踢掉，两个实例互相杀。
    """
    return os.environ.get("AUTOPLAY_MULTI", "").strip().lower() in ("1", "true", "yes")



def launch_browser(url, port=9222, profile=None, exe=None, size=None):
    """用调试端口拉起浏览器，返回子进程（失败返回 None）。

    默认用"你配置的副本"当刷课浏览器（书签/登录/扩展都在），
    设 AUTOPLAY_BROWSER_PROFILE=isolated 才用全空配置。

    size 给 "宽,高"（如 "1440,900"）。不指定时 Chromium 会用一个很怪的默认尺寸
    （或者沿用 profile 里上次的残留），第一次打开会难看得多。
    """
    exe = exe or find_edge() or find_chrome()
    if not exe:
        return None
    profile = profile or default_profile_dir()
    if browser_profile_mode() != "isolated":
        seed_profile_from_user(profile, exe)
        # 同一时间只留一个浏览器窗口：如果你的 Edge 正开着（没带调试端口），
        # 先让它体面退出，再带着端口把这份配置拉起来，避免出现两个窗口。
        # 双实例时绝不能这么干（会把另一个实例的浏览器踢掉）。
        if not multi_mode():
            quit_browser_gracefully(exe)
    os.makedirs(profile, exist_ok=True)
    # 13 寸 MacBook 逻辑分辨率约 1440×900，给 1360×860 才不会顶到屏幕边缘
    size = size or os.environ.get("AUTOPLAY_WINDOW", "1360,860")
    # 这几个开关是"卡死"的根治手段：窗口被别的窗口挡住（你在干别的事）时，
    # Chromium 会把被遮挡的网页当成"后台"——停渲染、降定时器频率、把
    # visibilityState 翻成 hidden，学习通一看到就暂停并停止上报，时间轴直接冻在某一秒
    # （2026-10-25 按 driver.log 的 [卡死] 现场 + Chromium 源码定位）。
    #   · WebContentsOcclusion：macOS 上默认开启的遮挡判定（关掉=被挡住也当可见）
    #   · CalculateNativeWinOcclusion：Windows 上对应的开关，名字不同，两个都带上
    #   · 另外三个是"被遮挡/后台别降频"的老牌开关，配合使用
    args = [exe, "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % profile,
            "--window-size=%s" % size,
            "--window-position=%s" % (os.environ.get("AUTOPLAY_WINDOW_POS") or "60,40"),
            "--no-first-run", "--no-default-browser-check",
             "--disable-background-timer-throttling",
             "--disable-backgrounding-occluded-windows",
             "--disable-renderer-backgrounding",
             "--disable-features=Translate,WebContentsOcclusion,CalculateNativeWinOcclusion", url]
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
                                 capture_output=True, text=True, timeout=8,
                                 encoding="utf-8", errors="replace").stdout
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
            out = ""
            try:
                out = subprocess.run(
                    ["wmic", "process", "where", "ProcessId=%d" % int(pid), "get", "CommandLine"],
                    capture_output=True, text=True, timeout=10,
                    encoding="utf-8", errors="replace").stdout or ""
            except Exception:
                out = ""
            if not out.strip():
                # 2026-10-24 通用化：Windows 11 24H2 起系统里已经没有 wmic，
                # 没有它看门狗就认不出自己拉驱动的 pid。用新系统自带的 CIM
                # 接口（PowerShell）再试一次，读取成本只在每次核对时发生。
                try:
                    out = subprocess.run(
                        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                         "(Get-CimInstance Win32_Process -Filter "
                         "'ProcessId=%d').CommandLine" % int(pid)],
                        capture_output=True, text=True, timeout=12,
                        encoding="utf-8", errors="replace").stdout or ""
                except Exception:
                    out = ""
            return out.strip()
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                             capture_output=True, text=True, timeout=8).stdout or ""
        return out.strip()
    except Exception:
        return ""


def list_processes():
    """跨平台枚举本机进程，返回 [(pid, ppid, cmdline), ...]。出错返回空列表。

    用于 exit.py 在 .pid 文件丢失/被覆盖/跨数据目录时兜底发现历史孤儿进程。
    """
    out = []
    try:
        if IS_WIN:
            no_win = 0x08000000  # CREATE_NO_WINDOW，防止打包版闪黑框
            ps_cmd = (
                "Get-CimInstance Win32_Process | ForEach-Object { "
                "$c = if ($_.CommandLine) { $_.CommandLine -replace '[\\r\\n]+',' ' } else { '' }; "
                "\"$($_.ProcessId)|$($_.ParentProcessId)|$c\" }"
            )
            raw = ""
            try:
                raw = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                    capture_output=True, text=True, timeout=12,
                    encoding="utf-8", errors="replace",
                    creationflags=no_win,
                ).stdout or ""
            except Exception:
                raw = ""
            if raw.strip():
                for ln in raw.splitlines():
                    parts = ln.split("|", 2)
                    if len(parts) == 3 and parts[0].strip().isdigit():
                        pid = int(parts[0].strip())
                        ppid = int(parts[1].strip()) if parts[1].strip().isdigit() else 0
                        out.append((pid, ppid, parts[2].strip()))
                if out:
                    return out
            # 兜底 wmic（旧版 Windows）
            try:
                raw = subprocess.run(
                    ["wmic", "process", "get", "ProcessId,ParentProcessId,CommandLine", "/FORMAT:LIST"],
                    capture_output=True, text=True, timeout=12,
                    encoding="utf-8", errors="replace",
                    creationflags=no_win,
                ).stdout or ""
            except Exception:
                raw = ""
            cur = {}
            for ln in raw.splitlines():
                s = ln.strip()
                if not s:
                    if cur.get("ProcessId", "").isdigit():
                        out.append((
                            int(cur["ProcessId"]),
                            int(cur["ParentProcessId"]) if cur.get("ParentProcessId", "").isdigit() else 0,
                            cur.get("CommandLine", "").strip(),
                        ))
                    cur = {}
                    continue
                if "=" in s:
                    k, v = s.split("=", 1)
                    cur[k.strip()] = v.strip()
            if cur.get("ProcessId", "").isdigit():
                out.append((
                    int(cur["ProcessId"]),
                    int(cur["ParentProcessId"]) if cur.get("ParentProcessId", "").isdigit() else 0,
                    cur.get("CommandLine", "").strip(),
                ))
            return out
        raw = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,command="],
            capture_output=True, text=True, timeout=8,
            encoding="utf-8", errors="replace",
        ).stdout or ""
        for ln in raw.splitlines():
            s = ln.strip()
            if not s:
                continue
            parts = s.split(None, 2)
            if len(parts) < 2 or not parts[0].isdigit():
                continue
            pid = int(parts[0])
            ppid = int(parts[1]) if parts[1].isdigit() else 0
            cmd = parts[2].strip() if len(parts) >= 3 else ""
            out.append((pid, ppid, cmd))
    except Exception:
        pass
    return out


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


def popen_detached(args, cwd=None, log_path=None, env_extra=None):
    """后台启动子进程（不随控制台/父进程退出）。

    env_extra：需要额外写进子进程环境的变量（如看门狗复活时传上次的
    平台名 AUTOPLAY_RESUME_KEY）。不传/为空就完整继承父进程环境，行为不变。
    """
    if env_extra:
        env = os.environ.copy()
        env.update({k: str(v) for k, v in env_extra.items()})
    else:
        env = None
    logf = open(log_path, "ab") if log_path else subprocess.DEVNULL
    kw = {"cwd": cwd, "stdout": logf, "stderr": logf,
          "stdin": subprocess.DEVNULL, "env": env}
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


def _cdp_open_tab(port, url):
    """在调试浏览器里打开一个标签（已有同地址就激活它）。

    为什么要这样：`open -a "Microsoft Edge"` 走的是**用户平时那个配置**，
    会在另一个窗口里再开一个 Edge —— 机器上就出现了两个浏览器窗口，
    用户原话「不然开几个浏览器」（2026-10-25）。
    调试口是唯一那个刷课窗口，看板开在里面最省事。
    """
    import json as _json
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 本机地址别走系统代理
    base = "http://127.0.0.1:%d" % port
    want = url.rstrip("/")
    try:
        with opener.open(base + "/json/list", timeout=2) as r:
            tabs = _json.loads(r.read().decode("utf-8", "replace") or "[]")
    except Exception:
        return False
    for t in (tabs if isinstance(tabs, list) else []):
        if t.get("type") == "page" and (t.get("url") or "").rstrip("/") == want:
            try:
                opener.open(base + "/json/activate/" + str(t.get("id")), timeout=2).read()
            except Exception:
                pass
            return True
    try:
        req = urllib.request.Request(base + "/json/new?" + url, method="PUT")
        opener.open(req, timeout=3).read()
        return True
    except Exception:
        return False


def open_url(url, cdp_port=None):
    """打开一个地址（面板用）。

    优先开在刷课那个调试浏览器里（cdp_port 通了就走这条），
    这样整台机器只有一个浏览器窗口；调试口不通才退回系统默认浏览器。
    """
    if cdp_port:
        try:
            if _cdp_open_tab(int(cdp_port), url):
                focus_browser()
                return True
        except Exception:
            pass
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
