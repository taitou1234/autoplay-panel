#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""等端口就绪。用它替代「启动后 sleep 几秒再检查」——后者是反复重启浏览器的根源。

用法：
    python3 tools/wait_port.py 9222            # 默认等 30 秒
    python3 tools/wait_port.py 8787 60         # 等 60 秒
    python3 tools/wait_port.py 8787 60 --http  # 额外要求 HTTP 能通（不只是端口开）

退出码：0 = 就绪；1 = 超时（并打印最后一次失败原因）
"""
import socket
import sys
import time
import urllib.request


def tcp_ok(port, host="127.0.0.1", timeout=1.0):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True, ""
    except Exception as e:
        return False, str(e)
    finally:
        try:
            s.close()
        except Exception:
            pass


def http_ok(port, timeout=1.5):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=timeout) as r:
            r.read(64)
        return True, ""
    except Exception as e:
        return False, str(e)


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    try:
        port = int(argv[1])
    except ValueError:
        print("端口必须是数字")
        return 2
    limit = float(argv[2]) if len(argv) > 2 and not argv[2].startswith("-") else 30.0
    need_http = "--http" in argv

    t0 = time.time()
    last = ""
    while time.time() - t0 < limit:
        ok, err = tcp_ok(port)
        if ok and need_http:
            ok, err = http_ok(port)
        if ok:
            print("就绪 %d（等了 %.1fs）" % (port, time.time() - t0))
            return 0
        last = err
        time.sleep(0.4)

    print("超时 %d：%0.f 秒内没起来（最后错误：%s）" % (port, limit, last))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
