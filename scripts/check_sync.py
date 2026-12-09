#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键检查本地与云端（GitHub）的代码、版本号、标签是否完全同步。

用法（在项目根目录运行）：
    python3 scripts/check_sync.py
    python3 scripts/check_sync.py --offline   # 不连网，仅检查本地状态
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sh(args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def read_text(rel):
    path = os.path.join(ROOT, rel)
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def latest_local_tag():
    rc, out, _ = sh(["git", "tag", "-l", "v*", "--sort=-version:refname"])
    if rc != 0 or not out:
        return ""
    return out.splitlines()[0].strip()


def latest_remote_tag():
    rc, out, err = sh(["git", "ls-remote", "--tags", "--refs", "origin", "v*"])
    if rc != 0:
        return None, err or "无法连接远程仓库"
    tags = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("refs/tags/v"):
            tags.append(parts[1][len("refs/tags/"):])
    if not tags:
        return "", ""

    def ver_key(t):
        nums = [int(x) for x in re.findall(r"\d+", t)]
        return tuple(nums)

    tags.sort(key=ver_key, reverse=True)
    return tags[0], ""


def main():
    offline = "--offline" in sys.argv
    issues = []

    print("=" * 56)
    print("  挂机助手 · 本地与云端同步体检报告")
    print("=" * 56)

    # 1. 分支与工作区
    _, branch, _ = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    _, head_short, _ = sh(["git", "rev-parse", "--short", "HEAD"])
    _, head_msg, _ = sh(["git", "log", "-1", "--pretty=%s"])
    _, status_out, _ = sh(["git", "status", "--porcelain"])
    dirty_files = [ln for ln in status_out.splitlines() if ln.strip()]

    print(f"[1] 当前分支：{branch}（最新提交 {head_short}：{head_msg}）")
    if branch != "main":
        issues.append(f"当前不在 main 主分支（当前在 {branch}）")
    if dirty_files:
        print(f"    ⚠️  工作区还有 {len(dirty_files)} 个未提交的文件改动")
        issues.append(f"有 {len(dirty_files)} 个本地改动尚未提交")
    else:
        print("    ✅ 工作区干净，没有未提交的改动")

    # 2. 本地版本号一致性
    ver_file = read_text("VERSION").strip()
    py_text = read_text(os.path.join("程序", "version.py"))
    m_py = re.search(r'^VERSION\s*=\s*"([^"]+)"', py_text, flags=re.M)
    ver_py = m_py.group(1) if m_py else ""
    idx_text = read_text(os.path.join("程序", "index.html"))
    m_idx = re.search(r"const\s+VER\s*=\s*['\"]([^'\"]+)['\"]", idx_text)
    ver_idx = m_idx.group(1) if m_idx else ""
    l_tag = latest_local_tag()

    print(f"[2] 本地版本号：VERSION={ver_file or '?'} | version.py={ver_py or '?'} | index.html={ver_idx or '?'} | 最新Tag={l_tag or '无'}")
    if not (ver_file and ver_file == ver_py == ver_idx):
        issues.append("本地 VERSION / 程序/version.py / 程序/index.html 版本号不一致")
    elif l_tag and l_tag != "v" + ver_file:
        issues.append(f"本地最新标签({l_tag}) 与 VERSION(v{ver_file}) 不一致")
    else:
        print("    ✅ 本地所有版本号与标签完全一致")

    # 3. 本地 vs 云端
    if offline:
        print("[3] 云端比对：已跳过（--offline 离线模式）")
    else:
        rc_ls, out_head, err_head = sh(["git", "ls-remote", "--heads", "origin", "main"])
        if rc_ls != 0:
            print(f"[3] 云端比对：⚠️  连接 GitHub 失败（{err_head or '网络不可用'}）")
            issues.append("无法连接云端仓库，请检查网络或代理")
        else:
            remote_sha = out_head.split()[0] if out_head else ""
            _, local_sha, _ = sh(["git", "rev-parse", "HEAD"])
            # 更新远程引用计数前先比对 SHA，避免改写本地分支
            _, ahead_out, _ = sh(["git", "rev-list", "--count", f"origin/main..HEAD"])
            _, behind_out, _ = sh(["git", "rev-list", "--count", f"HEAD..origin/main"])
            r_tag, r_tag_err = latest_remote_tag()

            print(f"[3] 云端比对：本地最新Tag={l_tag or '无'} | 云端最新Tag={r_tag or '无'}")
            if remote_sha and remote_sha == local_sha:
                print("    ✅ 本地 main 与云端 origin/main 提交完全一致")
            else:
                ahead = ahead_out or "?"
                behind = behind_out or "?"
                print(f"    ⚠️  本地 main 与云端不一致（相对本地缓存的 origin/main：领先 {ahead} 条，落后 {behind} 条）")
                issues.append("本地 main 与云端 origin/main 未对齐（需 git push origin main 或先 git pull）")

            if r_tag_err:
                issues.append(f"读取云端标签失败：{r_tag_err}")
            elif r_tag != l_tag:
                print(f"    ⚠️  标签未同步：本地最新为 {l_tag or '无'}，云端最新为 {r_tag or '无'}")
                issues.append(f"标签未推送到云端（云端不会自动打包发布 {l_tag}）")
            else:
                print(f"    ✅ 本地与云端最新标签一致（{r_tag}）")

    print("-" * 56)
    if not issues:
        print("🎉 结论：本地与云端已 100% 同步，版本号与代码完全对齐！")
        return 0

    print(f"⚠️  结论：发现 {len(issues)} 项未对齐：")
    for idx, item in enumerate(issues, 1):
        print(f"  {idx}. {item}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
