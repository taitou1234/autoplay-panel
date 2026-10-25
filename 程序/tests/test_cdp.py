#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CDP 客户端离线回归：不碰浏览器，本地起一个假 WebSocket 服务端。

覆盖 2026-10-25 修的两处：
  · 空闲超过 socket 超时（20 秒）不再被当成断线 —— 睡 25 秒后继续能 call
  · _pending 挂起表跨线程读写加锁 —— 5 线程并发 200 次调用不炸

用法：python3 tests/test_cdp.py   （约 30 秒）
"""
import json
import os
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import cdp  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


class FakeDevTools(object):
    """最小 WebSocket 服务端：握手 + 收到 JSON 就回 {"id":n,"result":{...}}。"""

    def __init__(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.count = 0
        self._stop = False
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while not self._stop:
            try:
                c, _ = self.srv.accept()
            except Exception:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                d = c.recv(4096)
                if not d:
                    return
                buf += d
            c.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                      b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                      b"Sec-WebSocket-Accept: fake\r\n\r\n")
            buf = buf.split(b"\r\n\r\n", 1)[1]
            while True:
                while len(buf) < 2:
                    d = c.recv(65536)
                    if not d:
                        return
                    buf += d
                b0, b1 = buf[0], buf[1]
                opcode = b0 & 0x0f
                ln = b1 & 0x7f
                idx = 2
                if ln == 126:
                    while len(buf) < 4:
                        buf += c.recv(65536)
                    ln = struct.unpack(">H", buf[2:4])[0]
                    idx = 4
                elif ln == 127:
                    while len(buf) < 10:
                        buf += c.recv(65536)
                    ln = struct.unpack(">Q", buf[2:10])[0]
                    idx = 10
                need = idx + (4 if (b1 & 0x80) else 0) + ln
                while len(buf) < need:
                    d = c.recv(65536)
                    if not d:
                        return
                    buf += d
                mask = buf[idx:idx + 4] if (b1 & 0x80) else b""
                base = idx + (4 if (b1 & 0x80) else 0)
                payload = bytearray(buf[base:base + ln])
                for i in range(len(payload)):
                    payload[i] ^= mask[i & 3]
                buf = buf[need:]
                if opcode == 0x8:
                    return
                if opcode == 0x9:                     # ping -> pong
                    self._send(c, 0xA, bytes(payload))
                    continue
                try:
                    obj = json.loads(bytes(payload).decode())
                except Exception:
                    continue
                self.count += 1
                self._send(c, 0x1, json.dumps({"id": obj.get("id"),
                                               "result": {"ok": 1, "m": obj.get("method")}}).encode())
        except Exception:
            return
        finally:
            try:
                c.close()
            except Exception:
                pass

    @staticmethod
    def _send(c, opcode, payload):
        hdr = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            hdr.append(n)
        elif n < 65536:
            hdr.append(126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(127)
            hdr += struct.pack(">Q", n)
        c.sendall(bytes(hdr) + payload)


def main():
    fake = FakeDevTools()
    conn = cdp.connect("ws://127.0.0.1:%d/devtools/page/fake" % fake.port)
    try:
        r = conn.call("Runtime.evaluate", {"expression": "1"})
        check("首次 call 正常", (r or {}).get("ok") == 1, r)

        # 关键回归：空闲超过 20 秒 socket 超时后仍然可用
        print("     （睡 25 秒，验证空闲不再误判断线…）")
        time.sleep(25)
        r2 = None
        try:
            r2 = conn.call("Runtime.evaluate", {"expression": "2"})
        except Exception as e:
            r2 = "EXC:%s" % e
        check("空闲 25 秒后仍能 call", isinstance(r2, dict) and r2.get("ok") == 1, r2)

        # 并发：多线程同时 call，验证 _pending 不再被并发写打死
        errs = []

        def worker(k):
            for i in range(40):
                try:
                    rr = conn.call("Runtime.evaluate", {"expression": str(i)})
                    if not rr or rr.get("ok") != 1:
                        errs.append("bad result")
                except Exception as e:
                    errs.append("%s: %s" % (k, e))

        ts = [threading.Thread(target=worker, args=(k,)) for k in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        check("5 线程 × 40 次并发调用全部成功", not errs, errs[:3])
        check("读线程仍然活着", conn._reader.is_alive())
    finally:
        try:
            conn.close()
        except Exception:
            pass
        fake._stop = True
        try:
            fake.srv.close()
        except Exception:
            pass

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
