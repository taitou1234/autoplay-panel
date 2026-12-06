#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包成 zip：文件名用 UTF-8 标志位，Windows 解压不乱码。"""
import os
import shutil
import time
import zipfile

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_ROOT = os.path.join(SRC, "dist")
DEST = os.path.join(OUT_ROOT, "挂机助手-微信版")
try:
    with open(os.path.join(SRC, "VERSION"), "r", encoding="utf-8") as _vf:
        VER = _vf.read().strip() or "1.0.0"
except Exception:
    VER = "1.0.0"
ZIP_NAME = "挂机助手-v%s-微信版" % VER
ZIP_PATH = os.path.join(OUT_ROOT, ZIP_NAME + ".zip")


def to_trash(p):
    """旧包不硬删，挪进废纸篓（用户 2026-10-15 定的规矩）。"""
    for trash in (os.path.join(os.path.expanduser("~"), ".Trash"),
                  os.path.join(os.path.expanduser("~"), ".local", "share", "Trash", "files")):
        if os.path.isdir(trash):
            dst = os.path.join(trash, os.path.basename(p))
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(trash, "%s-%d" % (os.path.basename(p), n))
                n += 1
            shutil.move(p, dst)
            print("旧包已移到废纸篓:", dst)
            return
    bak = "%s.old-%s" % (p, time.strftime("%Y%m%d-%H%M%S"))
    shutil.move(p, bak)
    print("旧包已改名留档:", bak)


if not os.path.isdir(DEST):
    raise SystemExit("没找到 %s，先跑 build_pack.py 生成目录" % DEST)

if os.path.exists(ZIP_PATH):
    to_trash(ZIP_PATH)

count = 0
SKIP_DIRS = {"__pycache__", ".git"}
with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk(DEST):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            if f == ".DS_Store" or f.endswith(".pyc"):
                continue
            full = os.path.join(root, f)
            arc = os.path.join(ZIP_NAME, os.path.relpath(full, DEST)).replace("\\", "/")
            zi = zipfile.ZipInfo.from_file(full, arc)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.flag_bits |= 0x800  # UTF-8 文件名
            with open(full, "rb") as fh:
                z.writestr(zi, fh.read())
            count += 1

print("文件数:", count)
print("zip 大小: %.2f MB" % (os.path.getsize(ZIP_PATH) / 1048576.0))

with zipfile.ZipFile(ZIP_PATH) as z:
    bad = z.testzip()
    print("完整性:", "OK" if bad is None else "损坏 " + bad)
    for i in z.infolist()[:6]:
        print("  utf8flag=%s  %s" % (bool(i.flag_bits & 0x800), i.filename))
