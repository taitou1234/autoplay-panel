#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成双端应用图标与托盘/菜单栏图标（纯 Python 标准库，零外部依赖）。

产物写入 程序/assets/：
  - app.png        512x512 主图标
  - app.ico        Windows 多尺寸应用图标（16/24/32/48/64/128/256）
  - app.icns       macOS 应用图标（ic07/ic08/ic09/ic10 PNG 容器，不依赖 iconutil）
  - tray.png       64x64 Windows 托盘彩色图标
  - tray_mac.png   44x44 macOS 菜单栏模板图标（纯黑+透明，适配深浅色状态栏）

打包前由构建脚本自动调用，也可随时手动执行：
    python3 程序/make_icons.py
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "assets")


def _png_chunk(tag, data):
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_png(w, h, rgba):
    """将 RGBA bytes 编码为标准 PNG 字节流。"""
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else (hi if v > hi else v)


def _smoothstep(edge0, edge1, x):
    t = _clamp((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def _sd_round_rect(px, py, bx, by, r):
    qx = abs(px) - bx + r
    qy = abs(py) - by + r
    return (
        math.hypot(max(qx, 0.0), max(qy, 0.0))
        + min(max(qx, qy), 0.0)
        - r
    )


def _sd_triangle(px, py, ax, ay, bx, by, cx, cy):
    """点到实心三角形的有向距离（内部为负）。"""
    e0x, e0y = bx - ax, by - ay
    e1x, e1y = cx - bx, cy - by
    e2x, e2y = ax - cx, ay - cy

    v0x, v0y = px - ax, py - ay
    v1x, v1y = px - bx, py - by
    v2x, v2y = px - cx, py - cy

    def _edge(ex, ey, vx, vy):
        denom = ex * ex + ey * ey
        t = _clamp((vx * ex + vy * ey) / denom) if denom else 0.0
        dx, dy = vx - ex * t, vy - ey * t
        return dx * dx + dy * dy

    d = min(_edge(e0x, e0y, v0x, v0y),
            _edge(e1x, e1y, v1x, v1y),
            _edge(e2x, e2y, v2x, v2y))
    s = 1.0 if (e0x * e2y - e0y * e2x) > 0 else -1.0
    c0 = s * (v0x * e0y - v0y * e0x)
    c1 = s * (v1x * e1y - v1y * e1x)
    c2 = s * (v2x * e2y - v2y * e2x)
    inside = min(c0, c1, c2) >= 0.0
    return -math.sqrt(d) if inside else math.sqrt(d)


def _blend(dst_r, dst_g, dst_b, dst_a, src_r, src_g, src_b, src_a):
    out_a = src_a + dst_a * (1.0 - src_a)
    if out_a <= 1e-6:
        return 0.0, 0.0, 0.0, 0.0
    r = (src_r * src_a + dst_r * dst_a * (1.0 - src_a)) / out_a
    g = (src_g * src_a + dst_g * dst_a * (1.0 - src_a)) / out_a
    b = (src_b * src_a + dst_b * dst_a * (1.0 - src_a)) / out_a
    return r, g, b, out_a


def render_app_icon(size, template=False):
    """渲染高质感应用图标（size x size RGBA）。

    设计：深海蓝到天青渐变圆角方底 + 白色柔和进度圆环 + 居中圆润播放三角。
    template=True 时输出 macOS 菜单栏专用纯黑模板图（仅圆环 + 播放三角）。
    """
    buf = bytearray(size * size * 4)
    aa = 1.6 / size

    # 播放三角形顶点（归一化到 [-1, 1]，视觉居中略向右偏）
    ax, ay = -0.15, -0.25
    bx, by = -0.15, 0.25
    cx, cy = 0.28, 0.0
    if template:
        ax, ay = -0.19, -0.32
        bx, by = -0.19, 0.32
        cx, cy = 0.34, 0.0

    idx = 0
    for y in range(size):
        ny = ((y + 0.5) / size) * 2.0 - 1.0
        for x in range(size):
            nx = ((x + 0.5) / size) * 2.0 - 1.0
            r = g = b = a = 0.0

            if not template:
                # 1. 圆角方底（macOS 风格留 8% 边距）
                d_bg = _sd_round_rect(nx, ny, 0.84, 0.84, 0.36)
                bg_a = 1.0 - _smoothstep(-aa, aa, d_bg)
                if bg_a > 0.0:
                    # 左上到右下渐变：#2563EB -> #0EA5E9
                    t = _clamp((nx + ny + 1.6) / 3.2)
                    br = (37 + (14 - 37) * t) / 255.0
                    bg = (99 + (165 - 99) * t) / 255.0
                    bb = (235 + (233 - 235) * t) / 255.0
                    # 顶部轻微高光
                    hi = _clamp((0.35 - ny) * 0.16, 0.0, 0.14)
                    br = _clamp(br + hi)
                    bg = _clamp(bg + hi)
                    bb = _clamp(bb + hi)
                    r, g, b, a = br, bg, bb, bg_a

            # 2. 外圈自动循环进度环
            dist = math.hypot(nx, ny)
            ring_r = 0.74 if template else 0.54
            ring_w = 0.11 if template else 0.075
            d_ring = abs(dist - ring_r) - ring_w * 0.5
            ring_a = 1.0 - _smoothstep(-aa, aa, d_ring)
            if ring_a > 0.0:
                ang = math.atan2(ny, nx)  # -pi..pi
                # 右上角留一个小缺口表示“持续进度推进”
                in_gap = (-0.95 < ang < -0.35)
                if not template:
                    alpha = ring_a * (0.28 if in_gap else 0.92)
                    r, g, b, a = _blend(r, g, b, a, 1.0, 1.0, 1.0, alpha)
                elif not in_gap:
                    r, g, b, a = _blend(r, g, b, a, 0.0, 0.0, 0.0, ring_a)

            # 3. 居中播放三角形（略带圆角平滑）
            d_tri = _sd_triangle(nx, ny, ax, ay, bx, by, cx, cy) - 0.025
            tri_a = 1.0 - _smoothstep(-aa, aa, d_tri)
            if tri_a > 0.0:
                if template:
                    r, g, b, a = _blend(r, g, b, a, 0.0, 0.0, 0.0, tri_a)
                else:
                    r, g, b, a = _blend(r, g, b, a, 1.0, 1.0, 1.0, tri_a * 0.98)

            buf[idx] = int(_clamp(r) * 255 + 0.5)
            buf[idx + 1] = int(_clamp(g) * 255 + 0.5)
            buf[idx + 2] = int(_clamp(b) * 255 + 0.5)
            buf[idx + 3] = int(_clamp(a) * 255 + 0.5)
            idx += 4

    return encode_png(size, size, bytes(buf))


def build_ico(png_map):
    """把多尺寸 PNG 封装为标准 Windows .ico（Vista+ 原生支持 PNG-in-ICO）。"""
    sizes = sorted(png_map.keys())
    header = struct.pack("<HHH", 0, 1, len(sizes))
    entries = bytearray()
    payload = bytearray()
    offset = 6 + 16 * len(sizes)
    for sz in sizes:
        data = png_map[sz]
        b_sz = 0 if sz >= 256 else sz
        entries.extend(struct.pack(
            "<BBBBHHII", b_sz, b_sz, 0, 0, 1, 32, len(data), offset
        ))
        payload.extend(data)
        offset += len(data)
    return header + bytes(entries) + bytes(payload)


def build_icns(png_map):
    """封装标准 macOS .icns（使用 PNG 块：ic07/ic08/ic09/ic10）。"""
    # 128 -> ic07, 256 -> ic08, 512 -> ic09, 1024 -> ic10
    mapping = ((128, b"ic07"), (256, b"ic08"), (512, b"ic09"))
    body = bytearray()
    for sz, tag in mapping:
        data = png_map.get(sz)
        if data:
            body.extend(tag)
            body.extend(struct.pack(">I", 8 + len(data)))
            body.extend(data)
    total = 8 + len(body)
    return b"icns" + struct.pack(">I", total) + bytes(body)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    ico_sizes = (16, 24, 32, 48, 64, 128, 256)
    png_map = {}
    for sz in (*ico_sizes, 512):
        png_map[sz] = render_app_icon(sz, template=False)

    with open(os.path.join(OUT_DIR, "app.png"), "wb") as f:
        f.write(png_map[512])
    with open(os.path.join(OUT_DIR, "app.ico"), "wb") as f:
        f.write(build_ico({sz: png_map[sz] for sz in ico_sizes}))
    with open(os.path.join(OUT_DIR, "app.icns"), "wb") as f:
        f.write(build_icns(png_map))
    with open(os.path.join(OUT_DIR, "tray.png"), "wb") as f:
        f.write(png_map[64])
    with open(os.path.join(OUT_DIR, "tray_mac.png"), "wb") as f:
        f.write(render_app_icon(44, template=True))

    msg = "[icons] 已生成全部双端图标 -> %s" % OUT_DIR
    try:
        print(msg)
    except UnicodeEncodeError:
        print("[icons] generated icons -> %s" % OUT_DIR.encode("ascii", "replace").decode("ascii"))


if __name__ == "__main__":
    main()
