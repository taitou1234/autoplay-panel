# -*- coding: utf-8 -*-
"""学习通 font-cxsecret 字体反爬解码（零依赖，只用 stdlib）。

原理（与 GitHub 上主流做法一致）：题干/选项带 class="font-cxsecret"，页面用内嵌
@font-face 把一批「生僻字码位」画成「真字的字形」。cmap 提供 码位→glyph，
glyf 提供 glyph→轮廓。对轮廓坐标算 md5 就得到与码位无关的稳定指纹，
再用「指纹→真字」字典反查即可还原。

字典 cxsecret_map.json 随用随长：命中的解掉，没命中的原样保留，不影响其他字。
学习通每次打开答题页会重新生成字体（码位→真字的映射变了），但同一真字的轮廓
不变，所以字典可以跨页面复用。

不用 fontTools —— 那玩意儿在这台机器上装不上，而且只需要 glyf/loca/cmap 三张表。
"""
import hashlib
import json
import os
import struct

_DIR = os.path.dirname(os.path.abspath(__file__))
MAP_FILE = os.path.join(_DIR, "cxsecret_map.json")

_cache = {"mtime": -1, "db": {}}
_PARSE_CACHE = {}          # md5(字体字节) -> {码位: 哈希}，容量上限 16（P3-10）
_PARSE_CACHE_MAX = 16


def _u16(d, o):
    return struct.unpack(">H", d[o:o + 2])[0]


def _s16(d, o):
    return struct.unpack(">h", d[o:o + 2])[0]


def _u32(d, o):
    return struct.unpack(">I", d[o:o + 4])[0]


def _tables(data):
    num = _u16(data, 4)
    out = {}
    for i in range(num):
        off = 12 + i * 16
        tag = data[off:off + 4].decode("latin-1")
        out[tag] = _u32(data, off + 8)
    return out


def _glyph_hash(data, glyf, loca_off, gid, long_loca):
    start = _u32(data, loca_off + gid * 4) if long_loca else _u16(data, loca_off + gid * 2) * 2
    end = (_u32(data, loca_off + (gid + 1) * 4) if long_loca
           else _u16(data, loca_off + (gid + 1) * 2) * 2)
    if end <= start:
        return None
    g = glyf + start
    ncont = _s16(data, g)
    if ncont <= 0:
        return None          # 复合字形（引用别的 glyph），本次不受影响
    end_pts = [_u16(data, g + 10 + i * 2) for i in range(ncont)]
    p = g + 10 + ncont * 2
    ilen = _u16(data, p)
    p += 2 + ilen
    npts = end_pts[-1] + 1
    flags = []
    while len(flags) < npts:
        f = data[p]
        p += 1
        flags.append(f)
        if f & 8:            # 重复标志
            rep = data[p]
            p += 1
            flags.extend([f] * rep)
    flags = flags[:npts]
    xs, ys = [], []
    v = 0
    for f in flags:
        if f & 2:
            d = data[p]
            p += 1
            v += d if f & 16 else -d
        elif not (f & 16):
            v += _s16(data, p)
            p += 2
        xs.append(v)
    v = 0
    for f in flags:
        if f & 4:
            d = data[p]
            p += 1
            v += d if f & 32 else -d
        elif not (f & 32):
            v += _s16(data, p)
            p += 2
        ys.append(v)
    buf = "".join("%d%d%d" % (xs[i], ys[i], flags[i] & 1) for i in range(npts))
    return hashlib.md5(buf.encode()).hexdigest()


def parse(data):
    """字体字节 → {码位: 轮廓哈希}。非 TrueType 轮廓字体抛 ValueError。

    2026-12-13 效率审查 P3-10：
    - 结果按 md5(字体) 缓存——同一道题反复抓题时不再重跑整套解包+MD5；
    - 先解 cmap 收集真正用到的 gid，只对这些 gid 算轮廓哈希
      （以前对 range(num_glyphs) 全量算完再查 cmap，未映射字形全是白算）。
    """
    if not data or len(data) < 12:
        raise ValueError("字体数据太短")
    key = hashlib.md5(data).hexdigest()
    hit = _PARSE_CACHE.get(key)
    if hit is not None:
        return hit
    tables = _tables(data)
    for need in ("glyf", "loca", "head", "maxp", "cmap"):
        if need not in tables:
            raise ValueError("缺少 %s 表（不是 TrueType 轮廓字体）" % need)
    long_loca = _s16(data, tables["head"] + 50) == 1
    num_glyphs = _u16(data, tables["maxp"] + 4)

    # cmap：取第一个 format 4 / 12 子表
    cm = tables["cmap"]
    n = _u16(data, cm + 2)
    sub = None
    for i in range(n):
        off = cm + 4 + i * 8
        addr = cm + _u32(data, off + 4)
        fmt = _u16(data, addr)
        if fmt in (4, 12):
            sub = (addr, fmt)
            break
    if not sub:
        raise ValueError("cmap 没有 format 4/12 子表")
    base, fmt = sub
    pairs = []   # (码位, gid)，保持遍历顺序
    used = set()
    if fmt == 4:
        seg2 = _u16(data, base + 6)
        segs = seg2 // 2
        end_o = base + 14
        start_o = base + 16 + seg2
        delta_o = base + 16 + seg2 * 2
        range_o = base + 16 + seg2 * 3
        for k in range(segs):
            end = _u16(data, end_o + k * 2)
            start = _u16(data, start_o + k * 2)
            delta = _s16(data, delta_o + k * 2)
            ro = _u16(data, range_o + k * 2)
            for c in range(start, end + 1):
                if c == 0xFFFF:
                    continue
                if ro == 0:
                    gid = (c + delta) & 0xFFFF
                else:
                    addr = range_o + k * 2 + ro + (c - start) * 2
                    gid = _u16(data, addr)
                    if gid:
                        gid = (gid + delta) & 0xFFFF
                if gid:
                    pairs.append((c, gid))
                    used.add(gid)
    else:
        groups = _u32(data, base + 12)
        for k in range(groups):
            o = base + 16 + k * 12
            start, end, gid0 = _u32(data, o), _u32(data, o + 4), _u32(data, o + 8)
            for c in range(start, end + 1):
                gid = gid0 + (c - start)
                pairs.append((c, gid))
                used.add(gid)

    hashes = {}
    for gid in used:
        if gid >= num_glyphs:
            continue
        h = _glyph_hash(data, tables["glyf"], tables["loca"], gid, long_loca)
        if h:
            hashes[gid] = h

    out = {}
    for c, gid in pairs:
        if gid and gid in hashes:
            out[c] = hashes[gid]

    if len(_PARSE_CACHE) >= _PARSE_CACHE_MAX:
        _PARSE_CACHE.clear()
    _PARSE_CACHE[key] = out
    return out


def load_db():
    """读字典（按 mtime 缓存，改了文件自动重载）。"""
    try:
        m = os.path.getmtime(MAP_FILE)
    except OSError:
        return {}
    if m != _cache["mtime"]:
        try:
            with open(MAP_FILE, "r", encoding="utf-8") as f:
                _cache["db"] = json.load(f)
        except Exception:
            _cache["db"] = {}
        _cache["mtime"] = m
    return _cache["db"]


def save_entries(entries):
    """把 {哈希: 真字} 合并进字典，返回新增条数。"""
    db = dict(load_db())
    n = 0
    for h, ch in entries.items():
        if h and ch and db.get(h) != ch:
            if h not in db:
                n += 1
            db[h] = ch
    with open(MAP_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=0)
    _cache["mtime"] = -1
    _cache["db"] = db
    return n


def decode(text, charmap, db=None):
    """按 {码位: 哈希} + 字典还原文本；解不出的字原样保留。"""
    if not text or not charmap:
        return text
    db = load_db() if db is None else db
    if not db:
        return text
    out = []
    for ch in text:
        h = charmap.get(ord(ch))
        out.append(db.get(h, ch) if h else ch)
    return "".join(out)


def coverage(text, charmap, db=None):
    """(能解的字数, 混淆字总数)，用来提示「还有几个字没进字典」。"""
    db = load_db() if db is None else db
    hit = miss = 0
    for ch in text or "":
        h = charmap.get(ord(ch))
        if not h:
            continue
        if h in db:
            hit += 1
        else:
            miss += 1
    return hit, hit + miss


def extract_font_b64(css):
    """从 @font-face 的 CSS 文本里抠出 base64（跳过 data:...;base64, 前缀）。"""
    if not css:
        return ""
    i = css.find("base64,")
    if i < 0:
        return ""
    rest = css[i + 7:]
    j = rest.find('"')
    if j < 0:
        j = rest.find(")")
    if j < 0:
        return ""
    return rest[:j].strip()
