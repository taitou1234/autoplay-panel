#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键升版本号。

用法（在项目根目录跑）：
    python3 bump.py patch "修了 9010 识别误报"
    python3 bump.py minor "加了双实例并行"
    python3 bump.py major "改成多平台同时跑"
    python3 bump.py patch "改了样式" --no-commit     # 只改文件，不提交 git

    公告两层写法："人话 :: 技术细节"——弹窗只显示人话，细节点开才看。
    人话站在用的人这边写（对你刷课有什么影响），别写改了什么代码。

会做五件事：
    1. 程序/version.py 里的 VERSION +1（低位归零）、BUILD 写今天
    2. 根目录 VERSION 文件同步
    3. 程序/index.html 里写死的 const VER 同步
    4. CHANGELOG.md 顶部加一条
    5. git commit + git tag vX.Y.Z（--no-commit 时跳过）

旧版检测不放在这里——那是"提醒制"：面板上列出来，人点按钮才删（见 程序/cleanup.py）。
"""

import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "程序"))

import version as V  # noqa: E402

CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")
MARKER = "<!-- versions -->"
PARTS = ("major", "minor", "patch")


def sh(args, check=True):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit("[bump] 命令失败: %s\n%s" % (" ".join(args), r.stderr.strip()))
    return r.stdout.strip()


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write(path, s):
    with open(path, "w", encoding="utf-8") as f:
        f.write(s)


def sync_version_py(new):
    p = os.path.join(ROOT, "程序", "version.py")
    s = read(p)
    s = re.sub(r'^VERSION = "[^"]*"', 'VERSION = "%s"' % new, s, count=1, flags=re.M)
    s = re.sub(r'^BUILD = "[^"]*"', 'BUILD = "%s"' % time.strftime("%Y%m%d"), s, count=1, flags=re.M)
    write(p, s)


def sync_targets(new):
    """把 index.html 之类文件里写死的版本号也改掉。"""
    done = []
    for rel, pattern, tpl in V.SYNC_TARGETS:
        p = os.path.join(ROOT, rel)
        if not os.path.isfile(p):
            print("[bump] 跳过（文件不存在）: %s" % rel)
            continue
        s = read(p)
        s2, n = re.subn(pattern, tpl.format(v=new), s, count=1)
        if n:
            write(p, s2)
            done.append(rel)
    idx_rel = "程序/index.html"
    idx_path = os.path.join(ROOT, idx_rel)
    if os.path.isfile(idx_path):
        s = read(idx_path)
        s2, n = re.subn(
            r'(/ui/[^"\']+\.(?:css|js)\?v=)[^"\']+',
            r"\g<1>" + new,
            s,
        )
        if n:
            write(idx_path, s2)
            if idx_rel not in done:
                done.append(idx_rel)
    return done


def add_changelog(new, note):
    s = read(CHANGELOG)
    stamp = time.strftime("%Y-%m-%d")
    note = note or "（没写说明）"
    # 两层公告写法：「人话 :: 技术细节」——弹窗默认只显示人话，细节点开才看。
    # 没写 :: 就整条当人话。
    parts = [x.strip() for x in note.split("::", 1)]
    user_note = parts[0] or "（没写说明）"
    tech_note = parts[1] if len(parts) > 1 else ""
    body = "- %s\n" % user_note
    if tech_note:
        body += "  技术：%s\n" % tech_note
    entry = "## v%s · %s\n\n%s" % (new, stamp, body)
    if MARKER in s:
        s = s.replace(MARKER, MARKER + "\n\n" + entry, 1)
    else:
        s = s.rstrip() + "\n\n" + entry
    write(CHANGELOG, s)


def git_commit(new, note):
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("[bump] 没有 git 仓库，跳过提交")
        return
    sh(["git", "add", "-A"], check=False)
    msg = "v%s: %s" % (new, note or "更新")
    # 原来只用 check=False 拿 stdout，提交真失败（索引锁、钩子报错…）会静默跳过，
    # 结果版本号和 tag 都打了、文件却没提交。这里把失败明确打出来（2026-10-27）。
    p = subprocess.run(["git", "commit", "-m", msg], cwd=ROOT,
                       capture_output=True, text=True)
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    if p.returncode != 0:
        if "nothing to commit" in out:
            print("[bump] 没有文件变化，跳过提交")
        else:
            print("[bump] 提交失败，改动还在工作区：%s" % out.splitlines()[-1][:160])
        return
    sh(["git", "tag", "-f", "v" + new], check=False)
    print("[bump] 已提交并打标签 v%s" % new)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    no_commit = "--no-commit" in sys.argv
    part = (args[0] if args else "patch").lower()
    if part not in PARTS:
        raise SystemExit("用法: python3 bump.py [%s] \"改了什么\" [--no-commit]" % "|".join(PARTS))
    note = args[1] if len(args) > 1 else ""

    old = V.VERSION
    new = V.bump(part)
    print("[bump] %s -> %s" % (old, new))

    sync_version_py(new)
    write(os.path.join(ROOT, "VERSION"), new + "\n")
    for f in sync_targets(new):
        print("[bump] 同步: %s" % f)
    add_changelog(new, note)
    if not no_commit:
        git_commit(new, note)
    print("[bump] 完成：v%s" % new)


if __name__ == "__main__":
    main()
