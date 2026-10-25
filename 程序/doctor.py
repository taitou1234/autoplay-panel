#!/usr/bin/env python3
"""环境自检：在 Windows 上第一次跑之前先执行这个。

    python doctor.py

检查项全部只读，不改任何东西。任何一项 FAIL 都会告诉你怎么修。
"""
import json
import os
import socket
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402

sysplat.fix_console()

HOME = sysplat.app_dir()   # 数据目录：诊断要读的脚本/记录都在这（换机器时含兜底目录）

OK, WARN, FAIL = "PASS", "WARN", "FAIL"
rows = []


def add(state, name, detail=""):
    rows.append((state, name, detail))
    print("  %-4s  %s%s" % (state, name, ("  -> " + detail) if detail else ""))


def check_python():
    v = sys.version_info
    add(OK if v >= (3, 9) else FAIL, "Python 版本",
        "%d.%d.%d%s" % (v.major, v.minor, v.micro, "" if v >= (3, 9) else "（需要 3.9+）"))


def check_files():
    here = os.path.dirname(os.path.abspath(__file__))
    # 清单必须跟 driver/serve 真正 import 的东西对齐：漏了谁，用户拿到不完整的包
    # 也会看到"齐全"，然后在启动时炸在 ImportError（2026-10-25 补齐）。
    need = ["driver.py", "serve.py", "launcher.py", "sysplat.py", "cdp.py",
            "netnotify.py", "cleanup.py", "version.py",
            "index.html", "inject.js", "inject_chx.js",
            os.path.join("platforms", "__init__.py"),
            os.path.join("platforms", "base.py"),
            os.path.join("platforms", "uooc.py"),
            os.path.join("platforms", "chaoxing.py")]
    miss = [f for f in need if not os.path.isfile(os.path.join(here, f))]
    add(OK if not miss else FAIL, "必需文件", "缺: " + ", ".join(miss) if miss else "齐全")


def check_platforms():
    try:
        import platforms
        names = [p["name"] for p in platforms.describe()]
        add(OK, "平台适配器", " / ".join(names))
        for key, url in (("uooc", "https://www.uooc.net.cn/x"),
                         ("chaoxing", "https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=1")):
            a = platforms.get_adapter(url)
            add(OK if a and a.name else FAIL, "识别 " + key, a.name if a else "未命中")
    except Exception as e:
        add(FAIL, "平台适配器", str(e))


def check_write():
    d = sysplat.app_dir()
    try:
        p = os.path.join(d, ".doctor_write_test")
        with open(p, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(p)
        add(OK, "目录可写", d)
    except Exception as e:
        add(FAIL, "目录可写", "%s（%s）建议把整个文件夹放到 用户目录 下" % (d, e))


def check_browser():
    exe = sysplat.find_edge()
    if exe:
        add(OK, "Microsoft Edge", exe)
    else:
        c = sysplat.find_chrome()
        add(WARN if c else FAIL, "Microsoft Edge",
            ("没找到 Edge，但找到 Chrome: " + c) if c else "没找到，请先安装 Edge")


def check_port(port, name):
    s = socket.socket()
    s.settimeout(0.6)
    try:
        s.connect(("127.0.0.1", port))
        s.close()
        return True
    except Exception:
        s.close()
        return False


def check_cdp():
    # 端口来源与启动器一致：环境变量 > 「程序」目录的 cdp-port.txt > 9222
    cport = 9222
    try:
        if os.environ.get("AUTOPLAY_CDP_PORT"):
            cport = int(os.environ["AUTOPLAY_CDP_PORT"])
        else:
            _pf = os.path.join(HOME, "cdp-port.txt")
            if os.path.isfile(_pf):
                with open(_pf, "r", encoding="utf-8") as f:
                    cport = int(f.read().strip())
    except Exception:
        pass
    up = False
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % cport, timeout=1.5) as r:
            info = json.loads(r.read().decode("utf-8", "replace"))
        up = True
    except Exception:
        info = {}
    if up:
        add(OK, "调试端口 %d" % cport, info.get("Browser", "")[:60])
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % cport, timeout=1.5) as r:
                tabs = json.loads(r.read().decode("utf-8", "replace"))
            pages = [t for t in tabs if t.get("type") == "page"]
            add(OK if pages else WARN, "可控制的标签页", "%d 个" % len(pages))
            for t in pages[:3]:
                print("         · " + (t.get("url") or "")[:90])
        except Exception as e:
            add(WARN, "标签页列表", str(e))
    else:
        add(WARN, "调试端口 %d" % cport, "未启动（还没开调试浏览器，属于正常）")


def check_panel():
    port = int(os.environ.get("AUTOPLAY_PORT", "8787"))
    # 看板换过端口时以 panel-url.txt 记录的为准
    try:
        _pf = os.path.join(HOME, "panel-url.txt")
        if os.path.isfile(_pf):
            with open(_pf, "r", encoding="utf-8") as f:
                port = int(f.read().strip().rsplit(":", 1)[1].rstrip("/"))
    except Exception:
        pass
    if check_port(port, "看板"):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/status.json" % port, timeout=2) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
            add(OK, "看板 %d" % port, "已连接驱动 · 平台 %s" % (st.get("platform") or "—"))
        except Exception:
            add(WARN, "看板 %d" % port, "端口占用但没有正常响应，可能是旧进程")
    else:
        add(WARN, "看板 %d" % port, "未启动（还没运行 launcher，属于正常）")


def check_sleep():
    ok = sysplat.prevent_sleep("doctor")
    add(OK if ok else WARN, "防休眠",
        ("已获取（%s）" % sysplat.sleep_state().get("why")) if ok else "获取失败，笔记本可能休眠")
    sysplat.allow_sleep()


def main():
    print("=" * 62)
    print(" 挂机助手 · 环境自检    %s" % ("Windows" if sysplat.IS_WIN else
                                        "macOS" if sysplat.IS_MAC else sys.platform))
    print(" 目录: %s" % sysplat.app_dir())
    print("=" * 62)
    for fn in (check_python, check_files, check_write, check_platforms,
               check_browser, check_cdp, check_panel, check_sleep):
        try:
            fn()
        except Exception as e:
            add(FAIL, fn.__name__, str(e))

    fails = sum(1 for r in rows if r[0] == FAIL)
    warns = sum(1 for r in rows if r[0] == WARN)
    print("-" * 62)
    print(" 结果: %d 项通过, %d 项警告, %d 项失败" % (len(rows) - fails - warns, warns, fails))
    if fails:
        print(" 有 FAIL 就先修，别急着启动。")
    elif warns:
        print(" 警告项多数是“还没启动”造成的，可以直接跑 一键刷课.bat。")
    else:
        print(" 全绿，直接跑 一键刷课.bat 即可。")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
