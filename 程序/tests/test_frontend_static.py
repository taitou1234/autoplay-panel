#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板前端静态检查（不开浏览器）：id 引用、版本号一致性、外链文件是否存在。

这三个都是"改的时候不容易发现、跑起来才炸/才看着别扭"的问题：
  · $('#id') 引用了 HTML 里不存在的 id → 那一行 JS 直接抛异常；
  · index.html 里写死的 const VER 和 程序/version.py 不一致 → 面板永远标橙；
  · <link>/<script src> 指向不存在的文件 → 样式/脚本静默缺失。

用法：python3 tests/test_frontend_static.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import version as V  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


# 小窗（Document PiP）里的元素是运行时新建的，不在主文档里，单独排除
PIP_PREFIX = "p-"
# #dtInd / #courseNav / #quietCount / #quietToggle 是旧版 DOM 中已移除的元素，
# JS 侧均有空值保护，不会抛异常，别当成"缺失 id"误报。
OPTIONAL = {"dtInd", "courseNav", "quietCount", "quietToggle"}


def main():
    with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
        html = f.read()

    # 一并读取 程序/ui/*.js，确保拆分后的脚本也纳入静态检查
    ui_dir = os.path.join(ROOT, "ui")
    js_files = []
    if os.path.isdir(ui_dir):
        for fn in sorted(os.listdir(ui_dir)):
            if fn.endswith(".js"):
                with open(os.path.join(ui_dir, fn), encoding="utf-8") as jf:
                    js_files.append((fn, jf.read()))

    scan_texts = [html] + [src for _, src in js_files]
    defined = set()
    refs = set()
    for src in scan_texts:
        defined |= set(re.findall(r'\bid="([^"]+)"', src))
        for pat in (r"\$\('#([A-Za-z][\w-]*)'\)",
                    r"getElementById\(\s*'([A-Za-z][\w-]*)'\s*\)",
                    r"querySelector\(\s*'#([A-Za-z][\w-]*)'\s*\)"):
            refs |= set(re.findall(pat, src))

    missing = sorted(r for r in refs - defined - OPTIONAL
                     if not r.startswith(PIP_PREFIX))
    check("JS 里用到的 id 都在 HTML 里", not missing,
          missing or ("全部命中（扫描 index.html + %d 个 ui/*.js）" % len(js_files)))

    # 版本号一致
    m = re.search(r"const VER = '([^']+)'", html)
    check("界面写死的版本号存在", bool(m), m.group(1) if m else "没找到")
    if m:
        check("界面版本 == version.py", m.group(1) == V.VERSION,
              "界面 %s / 后端 %s" % (m.group(1), V.VERSION))

    mv_tag = re.search(r'<span[^>]*id="verTag"[^>]*>v([^<]+)</span>', html)
    check("首屏兜底版本 tag 存在", bool(mv_tag), mv_tag.group(1) if mv_tag else "没找到")
    if mv_tag:
        check("首屏兜底版本 == version.py", mv_tag.group(1) == V.VERSION,
              "兜底 %s / 后端 %s" % (mv_tag.group(1), V.VERSION))

    # 外链本地文件（兼容 ?v=... 查询串）
    links = re.findall(r'<(?:link|script)[^>]+(?:href|src)="([^"]+)"', html)
    bad = []
    bad_ver = []
    for u in links:
        if u.startswith(("http://", "https://", "//", "data:")):
            continue
        clean_path = u.split("?", 1)[0].split("#", 1)[0]
        p = os.path.join(ROOT, clean_path.lstrip("/"))
        if not os.path.exists(p):
            bad.append(u)
        mv = re.search(r"[?&]v=([^&#]+)", u)
        if mv and mv.group(1) != V.VERSION:
            bad_ver.append("%s (期望 %s)" % (u, V.VERSION))
    check("本地外链文件都在", not bad, bad or ("全部存在 (%d)" % len(links)))
    check("外链静态资源版本号 == version.py", not bad_ver,
          bad_ver or "全部为 v%s" % V.VERSION)

    # 顺手看看有没有把调试残留塞进生产页面
    clog_cnt = sum(src.count("console.log(") for src in scan_texts)
    check("没有 console.log 残留", clog_cnt == 0, clog_cnt)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
