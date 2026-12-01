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


# ---------------------------------------------------------------- 小工具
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


def _is_panel(pid):
    """核对 pid 确实是本程序的 看板/启动器，不是碰巧占用端口的别的软件。
    四种形态都要认：python launcher.py、python serve.py、Windows 挂机助手.exe、macOS 挂机助手.app。"""
    cmd = (sysplat.pid_cmdline(pid) or "").replace("\\", "/")
    if not cmd:
        return False                 # 读不到命令行就宁可不杀
    if "driver.py" in cmd or "--driver" in cmd:
        return False
    return ("launcher.py" in cmd or "serve.py" in cmd
            or "挂机助手.exe" in cmd or "/挂机助手" in cmd)


def _is_driver(pid):
    cmd = (sysplat.pid_cmdline(pid) or "").replace("\\", "/")
    if not cmd:
        return True                  # 读不到就按 pid 文件办（driver 自己写的）
    return "driver.py" in cmd or "--driver" in cmd


def _wait_gone(pid, secs=8.0):
    end = time.time() + secs
    while time.time() < end:
        if not sysplat.pid_alive(pid):
            return True
        time.sleep(0.4)
    return not sysplat.pid_alive(pid)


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
    """让看板把驱动标记为人工停（挡住看门狗），同时驱动 3 秒内读到 stop。"""
    url = "http://127.0.0.1:%d/control?cmd=stop" % _panel_port()
    try:
        with _OPENER.open(url, timeout=3) as r:
            if r.status == 200:
                return True, "已通知看板"
    except Exception:
        pass
    # 看板不在（或已经卡住）：直接写纸条，driver 每轮自己读
    try:
        tmp = CONTROL + ".exit.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cmd": "stop", "ts": int(time.time())}, f)
        sysplat.replace_retry(tmp, CONTROL)
        return True, "已写停止纸条"
    except Exception as e:
        return False, "停止指令没送出去：%s" % str(e)[:60]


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
    pid = _pid(DRIVER_PID)
    if not pid or not sysplat.pid_alive(pid):
        _unlink(DRIVER_PID)
        return "驱动没在跑", ""
    if not _is_driver(pid):
        _unlink(DRIVER_PID)
        return "驱动 pid 已失效（没动那个进程）", ""
    sent, how = _signal_stop()
    if _wait_gone(pid, 8.0):
        _unlink(DRIVER_PID)
        return "驱动已停（%s，进度已存）" % how, ""
    if sysplat.kill_pid(pid):
        _unlink(DRIVER_PID)
        return "驱动没响应，已强制结束", ""
    return "", "驱动停不掉（pid %s）：关掉后手动删 driver.pid" % pid


def stop_panel():
    pid = _pid(PANEL_PID)
    trusted = False
    if pid and sysplat.pid_alive(pid):
        # panel.pid 是本程序自己写的：能读到命令行就核对，读不到（有些受限
        # Windows / 沙箱里 ps 会被拒）就信这个文件。按端口反查来的 pid 必须核对。
        cmd = (sysplat.pid_cmdline(pid) or "").replace("\\", "/")
        trusted = (not cmd or (("launcher.py" in cmd or "serve.py" in cmd
                                or "挂机助手.exe" in cmd or "/挂机助手" in cmd)
                               and "driver.py" not in cmd and "--driver" not in cmd))
    if not trusted:
        pid = _pid_by_port(_panel_port())
        if pid and not _is_panel(pid):
            return "端口 %d 被别的程序占着，没动它" % _panel_port(), ""
    if not pid or not sysplat.pid_alive(pid):
        _unlink(PANEL_PID)
        return "看板没在跑", ""
    if not sysplat.kill_pid(pid):
        return "", "看板停不掉（pid %s）：手动关掉那个黑窗口再试" % pid
    _unlink(PANEL_PID)
    for _ in range(15):
        if not _port_busy(_panel_port()):
            break
        time.sleep(0.4)
    return "看板和启动器已停（pid %s）" % pid, ""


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
    pid = _pid(CAFF_PID)
    if not pid or not sysplat.pid_alive(pid):
        _unlink(CAFF_PID)
        return "防休眠没在开", ""
    if sysplat.kill_pid(pid):
        _unlink(CAFF_PID)
        return "防休眠已结束", ""
    return "", "防休眠停不掉（pid %s）" % pid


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
    pid = _pid(DRIVER_PID)
    out.append("驱动：%s" % ("在跑（pid %s）" % pid if pid and sysplat.pid_alive(pid)
                            and _is_driver(pid) else "没在跑"))
    pid = _pid(PANEL_PID)
    panel_on = (pid and sysplat.pid_alive(pid) and _is_panel(pid)) or _port_busy(_panel_port())
    out.append("看板：%s（端口 %d）" % ("在跑" if panel_on else "没在跑", _panel_port()))
    out.append("调试浏览器：%s（端口 %d）" %
               ("在跑" if _port_busy(_cdp_port()) else "没在跑", _cdp_port()))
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
