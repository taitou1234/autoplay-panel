#!/usr/bin/env python3
"""统一入口。

双击运行（或打包成 exe 后双击）= 起调试浏览器 + 起看板 + 起驱动。

平台不再由这个文件决定 —— 现在**两家平台各开一个标签页**，刷哪家由
看板上的「平台」按钮说了算（驱动会自己连到那家的标签页）。
    python launcher.py                 # 优课在前台，学习通也开好备用
    python launcher.py --platform chaoxing   # 学习通在前台
    python launcher.py --driver        # 只当驱动跑（serve.py 内部会用这个拉起子进程）
    python launcher.py --no-browser    # 不动浏览器，只起看板

看板进程会盯着 程序/*.py：代码一改就自动用新代码重启自己，不用手动 kill + 双击。
只换看板进程，驱动（独立子进程）和浏览器都不受影响，刷课不中断。
关掉：AUTOPLAY_AUTORELOAD=0 ；手动催一次：touch 程序/.reload
"""
import glob
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402

try:                  # 版本号以 程序/version.py 为准
    import version as _v
    APP_VERSION = _v.VERSION
except Exception:
    APP_VERSION = "1.0.0"

PORT = int(os.environ.get("AUTOPLAY_CDP_PORT", "9222"))
HOME_URL = {
    "uooc": "https://www.uooc.net.cn/",
    "chaoxing": "https://mooc1.chaoxing.com/",
    "yuketang": "https://www.yuketang.cn/v2/web/index",
}
# 判断"这家是不是已经开着标签页"用的域名特征
DOMAIN = {
    "uooc": ("uooc.net.cn",),
    "chaoxing": ("chaoxing.com", "edu.cn/star3"),
    "yuketang": ("yuketang.cn", "yuketang.com"),
}
# 后台进度扫描临时打开的页面特征（不算用户手动开的正常平台标签）
INTERNAL_SCAN_HINTS = (
    "mooc2-ans/visit/interaction",
)
# 登录页特征：同平台有多个标签时，登录页优先级最低；且存在非登录页时多余的登录页应自动收拢
LOGIN_HINTS = (
    "passport2.",
    "passport.chaoxing",
    "/login",
    "/cas/login",
)
# 各平台“真正可刷课页”的 URL 特征（与 platforms/*.py 保持一致）
BRUSH_HINTS = {
    "uooc": ("#/",),
    "chaoxing": ("studentstudy", "knowledge/cards", "ananas/modules"),
    "yuketang": ("video-student", "studentcards", "studentlog", "courseware", "/lms/", "slide", "cards"),
}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# ═══════════════════════════════════════════════════════════════
# 自动重启：改了 程序/*.py 就用新代码重起看板，不用人手动 kill + 双击。
# 只换「看板服务」这一个进程；驱动是独立子进程、浏览器不碰，刷课不中断。
#   · 关掉：环境变量 AUTOPLAY_AUTORELOAD=0
#   · 手动催一次：touch 程序/.reload
#   · 记录：程序/autoreload.log（*.log 已在 .gitignore 里）
# ═══════════════════════════════════════════════════════════════
PROG_DIR = os.path.dirname(os.path.abspath(__file__))
RESTART_FLAG = "AUTOPLAY_RESTART"
RELOAD_MARK = os.path.join(PROG_DIR, ".reload")
RELOAD_LOG = os.path.join(PROG_DIR, "autoreload.log")


def _reload_log(msg):
    line = time.strftime("%H:%M:%S") + " [自动重启] " + msg
    print(line, flush=True)
    try:
        with open(RELOAD_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _py_snapshot():
    """只盯会被看板进程 import 的 .py。index.html / json / ui 不算 —— 那些刷新页面就够，
       没必要让看板跟着闪断。__pycache__ 里的 .pyc 也不是 .py，不会误触发。"""
    paths = glob.glob(os.path.join(PROG_DIR, "*.py")) + \
            glob.glob(os.path.join(PROG_DIR, "platforms", "*.py"))
    out = {}
    for p in paths:
        try:
            st = os.stat(p)
            out[p] = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    return out


def _restart_budget_ok():
    """1 分钟内最多重启 3 次。超了就停手，别把看板转进无限重启循环。"""
    now = time.time()
    try:
        last = float(os.environ.get("AUTOPLAY_RELOAD_LAST", "0") or 0)
        n = int(os.environ.get("AUTOPLAY_RELOAD_N", "0") or 0)
    except ValueError:
        last, n = 0.0, 0
    n = n + 1 if now - last < 60 else 1
    if n > 3:
        _reload_log("1 分钟内已重启 3 次，暂停自动重启（服务继续跑，不会一直闪断）")
        return False
    os.environ["AUTOPLAY_RELOAD_LAST"] = str(now)
    os.environ["AUTOPLAY_RELOAD_N"] = str(n)
    return True


def _restart_self(reason, args):
    """execv 换掉自己：PID 不变、stdout 不丢、监听 socket 随 exec 关闭，新进程能立刻绑回原端口。
       Windows 没有真正的 exec，改成拉起新进程再退出，新进程会等 1 秒让端口释放。"""
    path = os.path.abspath(__file__)
    _reload_log(reason + " → 重新加载看板服务（不动驱动、不动浏览器）")
    os.environ[RESTART_FLAG] = "1"
    if os.name == "nt":
        import subprocess
        # 热重载时也别弹黑框：DETACHED_PROCESS 会让 Windows 给 python.exe 新开一个
        # 可见 cmd 窗口（2026-12-11 用户反馈“弹一堆命令提示符”）。用 CREATE_NO_WINDOW。
        subprocess.Popen([sys.executable, path] + args, cwd=PROG_DIR,
                         creationflags=0x08000000)  # CREATE_NO_WINDOW
        os._exit(0)
    os.execv(sys.executable, [sys.executable, path] + args)


def _autoreload_loop(args):
    # 先等一会儿：serve.main() 发现「看板已在跑」会直接退出，那种情况不该留监督线程
    time.sleep(5)
    base = _py_snapshot()
    while True:
        time.sleep(2)
        try:
            manual = os.path.exists(RELOAD_MARK)
            if manual:
                try:
                    os.remove(RELOAD_MARK)
                except OSError:
                    pass
            now = _py_snapshot()
            changed = [os.path.basename(p) for p in set(base) | set(now)
                       if base.get(p) != now.get(p)]
            if not manual and not changed:
                continue
            time.sleep(1.5)                 # 编辑器可能分两次落盘，等文件写稳再重起
            base = _py_snapshot()
            if not _restart_budget_ok():
                return
            why = "手动 .reload 标记" if manual else "检测到 " + ", ".join(changed[:4])
            _restart_self(why, args)
        except Exception as e:
            _reload_log("检查出错（忽略，继续盯着）：%r" % (e,))


def debug_up(port=PORT):
    try:
        with _OPENER.open("http://127.0.0.1:%d/json/version" % port, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def list_tabs(port=PORT):
    try:
        with _OPENER.open("http://127.0.0.1:%d/json/list" % port, timeout=4) as r:
            return [t for t in json.loads(r.read()) if t.get("type") == "page"]
    except Exception:
        return []


def is_internal_scan_url(url):
    u = (url or "").lower()
    return bool(u) and any(h in u for h in INTERNAL_SCAN_HINTS)


def is_login_url(url):
    u = (url or "").lower()
    return bool(u) and any(h in u for h in LOGIN_HINTS)


def _is_brush_url(url, key):
    u = (url or "").lower()
    if not u or is_login_url(u):
        return False
    if key == "uooc":
        import re
        return bool(re.search(r"#/\d", u))
    return any(h in u for h in BRUSH_HINTS.get(key, ()))


def find_platform_tabs(key, port=PORT):
    """返回指定平台已打开的有效标签（自动排除后台临时扫描页）。"""
    marks = DOMAIN.get(key, ())
    out = []
    for t in list_tabs(port):
        u = (t.get("url") or "").lower()
        if not u or is_internal_scan_url(u):
            continue
        if any(m in u for m in marks):
            out.append(t)
    return out


def pick_best_platform_tab(tabs, key):
    """同平台多标签优先级：真课页 > 非登录页（首页/课程目录）> 登录页。"""
    if not tabs:
        return None

    def _rank(t):
        u = (t.get("url") or "").lower()
        if _is_brush_url(u, key):
            tier = 0
        elif not is_login_url(u):
            tier = 1
        else:
            tier = 2
        return (tier, u)

    return sorted(tabs, key=_rank)[0]


def activate_tab(tab_id, port=PORT):
    if not tab_id:
        return False
    try:
        with _OPENER.open("http://127.0.0.1:%d/json/activate/%s" % (port, tab_id), timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def close_tab(tab_id, port=PORT):
    if not tab_id:
        return False
    try:
        with _OPENER.open("http://127.0.0.1:%d/json/close/%s" % (port, tab_id), timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def has_platform(key, port=PORT):
    return bool(find_platform_tabs(key, port))


def open_tab(url, port=PORT):
    """在调试实例里新开标签页（新版 Chromium 只认 PUT；带防重复开标签保护）。"""
    before_ids = {t.get("id") for t in list_tabs(port) if t.get("id")}
    for method in ("PUT", "GET"):
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/json/new?%s" % (port, url),
                                         method=method)
            with _OPENER.open(req, timeout=6) as r:
                if r.status == 200:
                    print("[浏览器] 已开标签页: %s" % url, flush=True)
                    return True
        except Exception:
            # 防止第一次请求超时但浏览器其实已把标签开出来，第二次 GET 再开一份重复标签
            after_ids = {t.get("id") for t in list_tabs(port) if t.get("id")}
            if after_ids - before_ids:
                print("[浏览器] 标签页已创建（跳过重试）: %s" % url, flush=True)
                return True
            continue
    print("[浏览器] 开不了标签页，手动在新窗口打开: %s" % url, flush=True)
    return False


def ensure_platform_tab(key, url, port=PORT, wait=2.5):
    """确保平台只打开并激活一个干净入口标签（已有则复用激活，不重复开第二个）。

    返回 (ok, target_id, action)，action 为 'reused' / 'opened' / 'failed'。
    """
    existing = find_platform_tabs(key, port)
    if existing:
        best = pick_best_platform_tab(existing, key)
        best_id = (best or {}).get("id") or ""
        # 同平台同时存在多个标签时，顺手收拢多余的纯登录页副本（绝不关用户开的课程/首页）
        if len(existing) > 1:
            for t in existing:
                tid = t.get("id") or ""
                if tid and tid != best_id and is_login_url(t.get("url")):
                    close_tab(tid, port)
        activate_tab(best_id, port)
        return True, best_id, "reused"

    before_ids = {t.get("id") for t in list_tabs(port) if t.get("id")}
    if not open_tab(url, port=port):
        return False, "", "failed"

    deadline = time.time() + max(0.0, float(wait))
    picked_id = ""
    while True:
        tabs = find_platform_tabs(key, port)
        if tabs:
            best = pick_best_platform_tab(tabs, key)
            picked_id = (best or {}).get("id") or ""
            break
        # 标签可能刚创建还在跳转中，先记住新出现的非看板 page id
        cur_tabs = list_tabs(port)
        new_tabs = [t for t in cur_tabs
                    if t.get("id") and t.get("id") not in before_ids
                    and not (t.get("url") or "").lower().startswith(("http://127.0.0.1", "http://localhost"))]
        if new_tabs:
            picked_id = new_tabs[0].get("id") or ""
        if time.time() >= deadline:
            break
        time.sleep(0.25)

    if picked_id:
        activate_tab(picked_id, port)
    return True, picked_id, "opened"


def _port_busy(port):
    """端口上有没有进程在听（不管是谁）。真被占用时 connect 会成功。"""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.8):
            return True
    except Exception:
        return False


def _write_port_file(port):
    """把最终选中的调试端口记到「程序」目录，诊断脚本/启动脚本跟着读同一个。"""
    try:
        with open(os.path.join(sysplat.app_dir(), "cdp-port.txt"), "w", encoding="utf-8") as f:
            f.write(str(int(port)))
    except Exception:
        pass


def _url_is_platform(url, key):
    """这个地址是不是那家平台的（用同一份 DOMAIN 表，别另立标准）。"""
    u = (url or "").lower()
    return bool(u) and any(m in u for m in DOMAIN.get(key, ()))


def _to_course_entry(url):
    """把记录下来的地址收敛成"能反复打开"的课程入口（认不出返回空串）。

    旧版本存的是整个标签地址，可能是 studentstudy 深链接（enc 会过期 → 「enc校验
    失败」）、也可能跟随到了登录页（→ 「温馨提示 / 用户未登录」）。这两种都在
    2026-10-25 实测复现过，表现就是用户说的"怎么都登录不上"。
    """
    u = (url or "").strip()
    if not u or "/login" in u or "passport" in u:
        return ""
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
    except Exception:
        return ""
    low = {k.lower(): v for k, v in q.items() if v}
    cid = (low.get("courseid") or [""])[0]
    clz = (low.get("clazzid") or [""])[0]
    if cid.isdigit() and clz.isdigit():
        return ("https://mooc1.chaoxing.com/visit/stucoursemiddle"
                "?courseid=%s&clazzid=%s&vc=1" % (cid, clz))
    return ""


def last_session():
    """上次刷的是哪家、打开哪个地址（24 小时内有心跳才算数）。

    启动器靠它把"上次那门课"直接开出来，省掉"自己找课程、点进去"这几步
    （用户 2026-10-25 要求）。太旧的记录不算 —— 学期换了、课删了就别硬跳。
    地址一律收敛成课程入口，不直接复用深链接（原因见 _to_course_entry）。
    """
    try:
        with open(os.path.join(sysplat.app_dir(), "status.json"), "r", encoding="utf-8") as f:
            st = json.load(f) or {}
    except Exception:
        return "", ""
    key = (st.get("platform_key") or "").strip().lower()
    url = (st.get("tab_url_full") or "").strip()
    try:
        ts = float(st.get("ts") or 0)
    except Exception:
        ts = 0
    if key == "chaoxing":
        url = _to_course_entry(url)
    if key in HOME_URL and url and (time.time() - ts) < 24 * 3600:
        return key, url
    return "", ""


_ENSURE_BROWSER_LOCK = threading.Lock()


def ensure_browser(platform=None, restore=True, start_url=None, open_platforms=None):
    """把调试实例拉起来（线程安全，防止启动回调与前端切平台并发双拉 Edge）。

    2026-12-02 简洁启动：默认只打开控制台（start_url），不自动打开任何课程平台标签页；
    等用户在控制台点击优课或学习通后再按需新开对应标签（单线程策略）。
    仅当显式指定 --platform 或调用方传 open_platforms=True 时才顺手开平台页。
    """
    with _ENSURE_BROWSER_LOCK:
        return _ensure_browser_unlocked(
            platform=platform,
            restore=restore,
            start_url=start_url,
            open_platforms=open_platforms,
        )


def _ensure_browser_unlocked(platform=None, restore=True, start_url=None, open_platforms=None):
    if open_platforms is None:
        open_platforms = (start_url is None)
    # 优先级：命令行显式点过的平台 > 上次刷的那家（含那一页）> 优课首页
    restored = ""
    if open_platforms and restore and platform not in HOME_URL:
        _k, _u = last_session()
        if _k:
            platform, restored = _k, _u
    if platform in HOME_URL:
        os.environ["AUTOPLAY_PLATFORM"] = platform
    elif open_platforms:
        platform = "uooc"
        os.environ["AUTOPLAY_PLATFORM"] = platform
    if open_platforms and not restored and platform in HOME_URL:
        restored = HOME_URL[platform]
    if open_platforms and platform in HOME_URL and restored != HOME_URL[platform]:
        # 驱动开机挑页时按这个加分：恢复的那家必须优先，别又去打分猜
        os.environ["AUTOPLAY_RESTORE_KEY"] = platform
    else:
        os.environ.pop("AUTOPLAY_RESTORE_KEY", None)
    first = start_url or restored or HOME_URL.get(platform or "uooc", HOME_URL["uooc"])

    # 优先级：环境变量 > 上次记录的 cdp-port.txt > 默认 9222。
    # “补开浏览器”这类二次调用（.command 的已运行分支/诊断脚本）多半不带
    # 环境变量，读上次记录才不会开第二个调试实例。
    port = PORT
    if os.environ.get("AUTOPLAY_CDP_PORT"):
        try:
            port = int(os.environ["AUTOPLAY_CDP_PORT"])
        except Exception:
            port = PORT
    else:
        try:
            with open(os.path.join(sysplat.app_dir(), "cdp-port.txt"),
                      "r", encoding="utf-8") as f:
                _p2 = int(f.read().strip())
            if 1024 <= _p2 <= 65535:
                port = _p2
        except Exception:
            pass

    if not debug_up(port) and _port_busy(port):
        # 9222（或上次换到的端口）被别的程序占着（一连接就通、但不是我们的调试浏览器）：
        # 硬要在原端口拉浏览器只会失败，自动往后挑空闲口。
        orig_port = port
        chosen = None
        for cand in range(port + 1, port + 16):
            if not _port_busy(cand):
                chosen = cand
                break
        if not chosen:
            msg = ("端口 %d~%d 全被电脑上的其他软件占用，请关掉占用端口的软件后再启动。"
                   % (orig_port, orig_port + 15))
            print("[浏览器] " + msg, flush=True)
            if getattr(sys, "frozen", False):
                sysplat.show_error_dialog("挂机助手启动失败", msg)
            return False
        port = chosen
        os.environ["AUTOPLAY_CDP_PORT"] = str(port)
        print("[浏览器] 端口 %d 被其他程序占用，调试浏览器改用 %d" % (orig_port, port), flush=True)
    # 最终选中的端口必须写进环境变量 —— 看板(serve)和驱动的调试端口都是从这里读的。
    os.environ["AUTOPLAY_CDP_PORT"] = str(port)
    _write_port_file(port)          # 复用别人的 9222 也要记录，诊断脚本才找得到

    if debug_up(port):
        print("[浏览器] 调试端口 %d 已就绪，复用当前窗口" % port, flush=True)
        if start_url:
            sysplat.open_url(start_url, cdp_port=port)
    else:
        exe = sysplat.find_edge() or sysplat.find_chrome()
        if not exe:
            msg = ("未检测到 Microsoft Edge 或 Google Chrome 浏览器。\n\n"
                   "挂机助手需要配合 Edge / Chrome 运行，安装完成后重新双击即可直接开始。")
            print("[浏览器] 没找到 Edge/Chrome，请先安装 Microsoft Edge", flush=True)
            if getattr(sys, "frozen", False):
                sysplat.show_error_dialog(
                    "需要先安装浏览器",
                    msg,
                    action_label="前往下载 Edge",
                    action_url="https://www.microsoft.com/edge",
                )
            return False
        if sysplat.browser_profile_mode() == "isolated":
            print("[浏览器] 启动独立调试实例（空配置，隔离模式）: %s" % exe, flush=True)
        else:
            # 共用模式：用你日常浏览器的配置副本（书签/登录/扩展都在），
            # 因为 Chromium 136+ 不给默认配置目录开调试端口（安全限制）。
            print("[浏览器] 启动调试实例（用你浏览器配置的副本）: %s" % exe, flush=True)
        sysplat.launch_browser(first, port=port)
        for _ in range(80):
            time.sleep(0.5)
            if debug_up(port):
                print("[浏览器] 调试端口已就绪", flush=True)
                sysplat.focus_browser(exe)
                break
        else:
            msg = ("专用浏览器调试端口（%d）未能成功开启。\n\n"
                   "常见原因：\n"
                   "1. 电脑上已有 Edge 进程卡住，彻底退出所有 Edge 窗口后再双击重试；\n"
                   "2. 安全软件拦截了浏览器启动，放行后重试。" % port)
            print("[浏览器] 调试端口没起来（可能被安全软件拦了）", flush=True)
            if getattr(sys, "frozen", False):
                sysplat.show_error_dialog("专用浏览器未能就绪", msg)
            return False
    if open_platforms and platform in HOME_URL:
        if not has_platform(platform, port):
            opened = False
            if restored != HOME_URL[platform] and _url_is_platform(restored, platform):
                opened = open_tab(restored, port)
                if opened:
                    print("[浏览器] 已恢复到上次那一页", flush=True)
                else:
                    print("[浏览器] 上次那一页打不开，退回平台首页", flush=True)
            if not opened:
                open_tab(HOME_URL[platform], port)
    return True


def _current_cdp_port():
    try:
        if os.environ.get("AUTOPLAY_CDP_PORT"):
            return int(os.environ["AUTOPLAY_CDP_PORT"])
    except Exception:
        pass
    try:
        with open(os.path.join(sysplat.app_dir(), "cdp-port.txt"), "r", encoding="utf-8") as f:
            p = int(f.read().strip())
        if 1024 <= p <= 65535:
            return p
    except Exception:
        pass
    return PORT


def _write_crash(err):
    import traceback
    try:
        p = os.path.join(sysplat.app_dir(), "crash.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n==== %s ====\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                              traceback.format_exc()))
        return p
    except Exception:
        return ""


def main():
    sysplat.fix_console()
    # 老版本 Python 直接说清楚，别让用户看英文报错（换新电脑常见坑）
    if sys.version_info < (3, 9):
        print("这台电脑的 Python 是 %s，本程序需要 3.9 以上。" %
              ".".join(map(str, sys.version_info[:3])), flush=True)
        print("去 python.org 装个最新版再双击一次就行（Windows 安装第一屏记得勾 "
              "\"Add python.exe to PATH\"）。", flush=True)
        return 1
    print("挂机助手 v%s" % APP_VERSION, flush=True)
    args = sys.argv[1:]
    if os.environ.pop(RESTART_FLAG, None):
        # 旧进程的监听 socket 要彻底关掉，新进程才绑得回同一个端口（Windows 上尤其需要）
        time.sleep(1.0)
        _reload_log("已用新代码重新起来")
    if "--driver" in args:
        import driver
        return driver.main()
    if "--exit" in args:
        import exit as _exit_mod
        return _exit_mod.main()

    platform = os.environ.get("AUTOPLAY_PLATFORM", "uooc")
    explicit = "--platform" in args
    if "--platform" in args:
        i = args.index("--platform")
        if i + 1 < len(args):
            platform = args[i + 1]
    if platform not in HOME_URL:
        platform = "uooc"
    os.environ["AUTOPLAY_PLATFORM"] = platform
    # 明确点过的平台才写 AUTOPLAY_LAUNCH_KEY 传给驱动，只在驱动开机挑页时加分。
    # 默认值（双击不输参数按优课开首页）不能冒充用户的选择，别让它影响挑页。
    if explicit:
        os.environ["AUTOPLAY_LAUNCH_KEY"] = platform
    else:
        os.environ.pop("AUTOPLAY_LAUNCH_KEY", None)

    import serve

    # 二次双击智能唤起：程序已在后台跑时，不重复启动托盘或第二个服务，
    # 顺手补开浏览器（如已被关）并直接激活/打开看板标签页后退出。
    living = serve._living_panel()
    if living:
        print("看板已在运行：%s（直接唤起看板）" % living, flush=True)
        if "--no-browser" not in args:
            cdp_p = _current_cdp_port()
            if not debug_up(cdp_p):
                ensure_browser(platform if explicit else None,
                               start_url=living, open_platforms=explicit)
                return 0
        sysplat.open_url(living, cdp_port=_current_cdp_port())
        return 0

    frozen = bool(getattr(sys, "frozen", False))
    no_browser = "--no-browser" in args

    def _boot_services():
        try:
            def _on_panel_ready(panel_url):
                if no_browser:
                    return
                ok = ensure_browser(platform if explicit else None,
                                    start_url=panel_url,
                                    open_platforms=explicit)
                if not ok and frozen:
                    try:
                        import tray as _tray
                        _tray.stop_tray()
                    except Exception:
                        pass

            if (not frozen) and os.environ.get("AUTOPLAY_AUTORELOAD", "1") != "0":
                threading.Thread(target=_autoreload_loop, args=(args,), daemon=True,
                                 name="autoreload").start()
            rc = serve.main(on_ready=None if no_browser else _on_panel_ready,
                            auto_start_driver=explicit)
            if rc and frozen:
                try:
                    import tray as _tray
                    _tray.stop_tray()
                except Exception:
                    pass
            return rc
        except Exception as e:
            logp = _write_crash(e)
            if frozen:
                sysplat.show_error_dialog(
                    "挂机助手运行异常",
                    "启动过程中遇到意外错误：%s\n\n详情已写入：%s" % (str(e)[:180], logp or "crash.log"),
                )
                try:
                    import tray as _tray
                    _tray.stop_tray()
                except Exception:
                    pass
            else:
                raise
            return 1

    # 打包版或安装了 pystray 时启用托盘/菜单栏常驻（主线程跑托盘事件循环，后台线程跑看板服务）
    use_tray = frozen or os.environ.get("AUTOPLAY_TRAY", "") == "1"
    if use_tray:
        try:
            import tray as _tray
            if _tray.available():
                def _open_panel():
                    panel_u = serve.current_panel_url()
                    if not no_browser and not debug_up(_current_cdp_port()):
                        ensure_browser(None, start_url=panel_u, open_platforms=False)
                        return
                    sysplat.open_url(panel_u, cdp_port=_current_cdp_port())

                _tray.run_tray(
                    version=APP_VERSION,
                    on_ready=_boot_services,
                    on_open_panel=_open_panel,
                    on_restart=serve.restart_driver,
                    on_open_data=lambda: sysplat.open_folder(sysplat.app_dir()),
                    on_quit=serve.graceful_quit,
                )
                return 0
        except Exception:
            pass

    return _boot_services()


if __name__ == "__main__":
    sys.exit(main() or 0)
