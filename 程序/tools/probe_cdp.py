#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CDP 探针：列标签页 / 在指定页面求值 / 截图。替代每次手写 heredoc 探针。

用法：
    python3 tools/probe_cdp.py                       # 列所有标签页
    python3 tools/probe_cdp.py --match uooc          # 只列 URL 含 uooc 的
    python3 tools/probe_cdp.py --eval "document.title" --match deepseek
    python3 tools/probe_cdp.py --eval-file /tmp/x.js --match uooc
    python3 tools/probe_cdp.py --shot /tmp/a.png --match uooc

端口默认读 程序/cdp-port.txt，没有就用 9222。
退出码：0 成功；1 连不上浏览器或没匹配到标签页
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

try:
    import cdp
except Exception as e:  # pragma: no cover
    print("导入 cdp 失败：%s" % e)
    sys.exit(1)


def default_port():
    p = os.path.join(HERE, "cdp-port.txt")
    try:
        with open(p, encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return 9222


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--match", default="", help="按 URL 子串筛选标签页")
    ap.add_argument("--eval", dest="expr", default="")
    ap.add_argument("--eval-file", default="")
    ap.add_argument("--shot", default="")
    a = ap.parse_args()

    port = a.port or default_port()
    try:
        targets = [t for t in cdp.list_targets(port) if t.get("type") == "page"]
    except Exception as e:
        print("连不上调试浏览器（端口 %d）：%s" % (port, e))
        print("先双击「一键刷课」把浏览器拉起来，再用 tools/wait_port.py %d 确认" % port)
        return 1

    if a.match:
        targets = [t for t in targets if a.match.lower() in (t.get("url") or "").lower()]
    if not targets:
        print("没有匹配的标签页（match=%r）" % a.match)
        return 1

    if not (a.expr or a.eval_file or a.shot):
        print("标签页 %d 个：" % len(targets))
        for t in targets:
            print("  - %s\n    %s" % ((t.get("title") or "")[:40], (t.get("url") or "")[:110]))
        return 0

    t = targets[-1]
    ws = cdp.connect(t["webSocketDebuggerUrl"])
    try:
        if a.expr or a.eval_file:
            expr = a.expr
            if a.eval_file:
                with open(a.eval_file, encoding="utf-8") as f:
                    expr = f.read()
            r = ws.call("Runtime.evaluate",
                        {"expression": expr, "returnByValue": True, "awaitPromise": True},
                        timeout=25)
            val = (r or {}).get("result", {}).get("value")
            print(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
        if a.shot:
            r = ws.call("Page.captureScreenshot", {"format": "png"}, timeout=25)
            data = (r or {}).get("data") or ""
            if not data:
                print("截图失败：没拿到数据")
                return 1
            import base64
            with open(a.shot, "wb") as f:
                f.write(base64.b64decode(data))
            print("截图已存 %s（%d 字节）" % (a.shot, os.path.getsize(a.shot)))
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
