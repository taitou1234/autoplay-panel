#!/usr/bin/env python3
"""统一入口。

双击运行（或打包成 exe 后双击）= 起调试浏览器 + 起看板 + 起驱动。

平台不再由这个文件决定 —— 现在**两家平台各开一个标签页**，刷哪家由
看板上的「平台」按钮说了算（驱动会自己连到那家的标签页）。
    python launcher.py                 # 优课在前台，学习通也开好备用
    python launcher.py --platform chaoxing   # 学习通在前台
    python launcher.py --driver        # 只当驱动跑（serve.py 内部会用这个拉起子进程）
    python launcher.py --no-browser    # 不动浏览器，只起看板
"""
import json
import os
import sys
import time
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
}
# 判断"这家是不是已经开着标签页"用的域名特征
DOMAIN = {
    "uooc": ("uooc.net.cn",),
    "chaoxing": ("chaoxing.com", "edu.cn/star3"),
}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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


def has_platform(key, port=PORT):
    marks = DOMAIN.get(key, ())
    for t in list_tabs(port):
        u = (t.get("url") or "").lower()
        if any(m in u for m in marks):
            return True
    return False


def open_tab(url, port=PORT):
    """在调试实例里新开标签页（新版 Chromium 只认 PUT）。"""
    for method in ("PUT", "GET"):
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/json/new?%s" % (port, url),
                                         method=method)
            with _OPENER.open(req, timeout=6) as r:
                if r.status == 200:
                    print("[浏览器] 已开标签页: %s" % url, flush=True)
                    return True
        except Exception:
            continue
    print("[浏览器] 开不了标签页，手动在新窗口打开: %s" % url, flush=True)
    return False


def ensure_browser(platform="uooc"):
    """把调试实例拉起来，并保证两家平台的标签页都在（缺哪个补哪个）。"""
    first = HOME_URL.get(platform, HOME_URL["uooc"])
    if debug_up():
        print("[浏览器] 调试端口 %d 已就绪，复用当前窗口" % PORT, flush=True)
    else:
        exe = sysplat.find_edge() or sysplat.find_chrome()
        if not exe:
            print("[浏览器] 没找到 Edge/Chrome，请先安装 Microsoft Edge", flush=True)
            return False
        print("[浏览器] 启动调试实例: %s" % exe, flush=True)
        sysplat.launch_browser(first, port=PORT)
        for _ in range(40):
            time.sleep(0.5)
            if debug_up():
                print("[浏览器] 调试端口已就绪", flush=True)
                break
        else:
            print("[浏览器] 调试端口没起来（可能被安全软件拦了）", flush=True)
            return False
    # 端口就绪后补齐标签页：优课、学习通各一个，看板上点哪家就刷哪家
    for key in ("uooc", "chaoxing"):
        if key == platform:
            continue  # 前台那个刚开过
        if not has_platform(key):
            open_tab(HOME_URL[key])
    return True


def main():
    sysplat.fix_console()
    print("挂机助手 v%s" % APP_VERSION, flush=True)
    args = sys.argv[1:]
    if "--driver" in args:
        import driver
        return driver.main()

    platform = os.environ.get("AUTOPLAY_PLATFORM", "uooc")
    if "--platform" in args:
        i = args.index("--platform")
        if i + 1 < len(args):
            platform = args[i + 1]
    if platform not in HOME_URL:
        platform = "uooc"
    os.environ["AUTOPLAY_PLATFORM"] = platform

    if "--no-browser" not in args:
        ensure_browser(platform)

    import serve
    return serve.main()


if __name__ == "__main__":
    sys.exit(main() or 0)
