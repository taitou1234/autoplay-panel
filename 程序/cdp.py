#!/usr/bin/env python3
"""Minimal stdlib WebSocket (RFC6455) + Chrome DevTools Protocol client.
Zero external dependencies. Used to drive Edge with --remote-debugging-port."""
import base64, socket, os, struct, json, threading, urllib.request, urllib.parse


def _ws_mask(payload, mask):
    """RFC6455 帧载荷掩码：整数异或代替逐字节 Python 循环。

    实测（2026-12-13 效率审查）：50KB × 100 次，逐字节 8.20ms/次，
    整数异或 0.145ms/次，**56.6 倍**。注入 quiz_core.js 这类大脚本时差距最明显。
    """
    n = len(payload)
    if not n:
        return b""
    rep = (mask * ((n + 3) >> 2))[:n]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(rep, "big")).to_bytes(n, "big")


class WS:
    """A tiny blocking WebSocket client. Sufficient for CDP (small JSON frames)."""

    def __init__(self, host, port, path, origin="http://localhost"):
        self.wlock = threading.Lock()   # 读线程回 pong 和主线程发请求会同时写 socket，不加锁会写出交错坏帧
        self.sock = socket.create_connection((host, port), timeout=15)
        self.sock.settimeout(20)
        try:
            # 关掉 Nagle：CDP 小帧密集，攒包只会白加延迟（本机回环）
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        # bytearray 就地 extend：bytes 拼接是二次方扩容（2MB 收包实测 104ms→2.66ms，39x）
        self._buf = bytearray()
        self._chunks = []
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [
            "GET %s HTTP/1.1" % path,
            "Host: %s:%d" % (host, port),
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: %s" % key,
            "Sec-WebSocket-Version: 13",
        ]
        if origin:
            lines.append("Origin: %s" % origin)
        lines.append("")
        lines.append("")
        self.sock.sendall(("\r\n".join(lines)).encode())
        # read handshake headers
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("closed during WS handshake")
            self._buf += chunk
        head, rest = bytes(self._buf).split(b"\r\n\r\n", 1)
        self._buf = bytearray(rest)
        first = head.split(b"\r\n", 1)[0]
        if b"101" not in first:
            # 握手失败也把 socket 关干净：之前直接抛错，fd 留着等 GC 兜底
            try:
                self.sock.close()
            except Exception:
                pass
            raise RuntimeError("WS handshake failed (no 101): %s" % first.decode(errors="replace"))

    def _fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise ConnectionError("peer closed connection")
        self._buf += chunk

    def _rd(self, n):
        while len(self._buf) < n:
            self._fill()
        d = bytes(self._buf[:n])
        del self._buf[:n]
        return d

    def send(self, payload):
        if isinstance(payload, str):
            payload = payload.encode()
        mask = os.urandom(4)
        hdr = bytearray([0x81])  # FIN + text opcode
        l = len(payload)
        if l < 126:
            hdr.append(0x80 | l)
        elif l < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", l)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", l)
        hdr += mask
        with self.wlock:
            self.sock.sendall(bytes(hdr) + _ws_mask(payload, mask))

    def _ensure(self, n):
        while len(self._buf) < n:
            self._fill()

    def recv_text(self):
        while True:
            # 整帧收齐后再从 _buf 切片消费：若读到半帧时触发 socket.timeout，
            # 下一轮 _read_loop 重进 recv_text 仍从帧头重新解析，绝不错位。
            self._ensure(2)
            b0 = self._buf[0]
            b1 = self._buf[1]
            pos = 2
            fin = b0 & 0x80
            opcode = b0 & 0x0f
            masked = b1 & 0x80
            plen = b1 & 0x7f
            if plen == 126:
                self._ensure(pos + 2)
                plen = struct.unpack(">H", bytes(self._buf[pos:pos + 2]))[0]
                pos += 2
            elif plen == 127:
                self._ensure(pos + 8)
                plen = struct.unpack(">Q", bytes(self._buf[pos:pos + 8]))[0]
                pos += 8
            if masked:
                self._ensure(pos + 4)
                mask = bytes(self._buf[pos:pos + 4])
                pos += 4
            else:
                mask = b""
            self._ensure(pos + plen)
            data = bytes(self._buf[pos:pos + plen]) if plen else b""
            del self._buf[:pos + plen]
            if masked:
                data = _ws_mask(data, mask)
            if opcode == 0x9:  # ping -> pong
                self._send_ctrl(0xA, data)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                raise ConnectionError("ws close frame received")
            self._chunks.append(data)
            if fin:
                out = b"".join(self._chunks).decode(errors="replace")
                self._chunks.clear()
                return out

    def _send_ctrl(self, opcode, payload=b""):
        mask = os.urandom(4)
        hdr = bytearray([0x80 | opcode, 0x80 | len(payload)])
        hdr += mask
        with self.wlock:
            self.sock.sendall(bytes(hdr) + _ws_mask(payload, mask))

    def close(self):
        try:
            self._send_ctrl(0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class CDP:
    """Chrome DevTools Protocol client over a WS connection. Reader thread dispatches
    responses/events."""

    def __init__(self, ws):
        self.ws = ws
        self._id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._handlers = {}
        self._dead = False        # 读线程退出后置位：之后 call 不再干等满 25 秒超时，直接报断线
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def on(self, method, cb):
        self._handlers.setdefault(method, []).append(cb)

    def _read_loop(self):
        while True:
            try:
                msg = self.ws.recv_text()
            except socket.timeout:
                # 空闲 20 秒不是断线：视频播放中 CDP 可能长时间一句话都不说
                # （暂停/休息/等人工时更是如此）。以前这里把所有异常都当断线，
                # 只要有一轮超过 20 秒没有流量，整条连接就作废、上下文全重建
                # （诊断为 CDP 空闲误判断线，2026-10-25 修复）。_buf 里的半帧
                # 会保留，下一轮 _fill 接着读，不会错位。
                continue
            except Exception as e:
                self._dead = True
                with self._lock:
                    pend = list(self._pending.values())
                    self._pending.clear()
                for p in pend:
                    p["err"] = str(e)
                    p["set"].set()
                return
            try:
                obj = json.loads(msg)
            except Exception:
                continue
            if "id" in obj:
                with self._lock:
                    p = self._pending.pop(obj["id"], None)
                if p:
                    if "error" in obj:
                        p["err"] = obj["error"]
                    else:
                        p["result"] = obj.get("result")
                    p["set"].set()
            else:
                method = obj.get("method")
                for cb in self._handlers.get(method, []):
                    try:
                        cb(obj.get("params"), obj)
                    except Exception:
                        pass

    def call(self, method, params=None, timeout=25):
        if self._dead:
            raise ConnectionError("CDP connection closed: %s" % method)
        ev = {"set": threading.Event()}
        # 登记和读取线程的派发都要拿锁：以前只在自增 id 时加锁，call() 往
        # _pending 里写、读线程边遍历边删，极端情况抛 RuntimeError 把读线程打死
        # （诊断为 CDP 挂起表并发写，2026-10-25 修复）。
        with self._lock:
            self._id += 1
            cid = self._id
            self._pending[cid] = ev
            dead = self._dead
        if dead:                            # 刚登记完就死了：别等满超时
            with self._lock:
                self._pending.pop(cid, None)
            raise ConnectionError("CDP connection closed: %s" % method)
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        if not ev["set"].wait(timeout):
            with self._lock:
                self._pending.pop(cid, None)
            raise TimeoutError("CDP timeout: %s" % method)
        if "err" in ev:
            raise RuntimeError("CDP error %s: %s" % (method, ev["err"]))
        return ev.get("result")


# --- HTTP helpers for the DevTools debugging HTTP API ---
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(url):
    """只访问 127.0.0.1，必须绕开系统代理（否则沙箱/公司代理会把本机请求也拦了）。"""
    with _LOCAL_OPENER.open(url, timeout=10) as r:
        return json.loads(r.read())


def list_targets(port=9222):
    return http_json("http://127.0.0.1:%d/json/list" % port)


def version_info(port=9222):
    return http_json("http://127.0.0.1:%d/json/version" % port)


def find_target(port, pred):
    for t in list_targets(port):
        if t.get("type") == "page" and pred(t):
            return t
    return None


def connect(ws_url, origin=None):
    # 新版 Edge/Chrome（136+）会拒绝带 Origin 头的调试 WebSocket（403），必须不带。
    u = urllib.parse.urlparse(ws_url)
    ws = WS(u.hostname, u.port or 80, u.path or "/", origin=origin)
    return CDP(ws)
