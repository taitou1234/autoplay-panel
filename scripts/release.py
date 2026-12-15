#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版编排入口：一个命令管住「校验 → 打包 → 清理旧产物」，Windows 优先。

用法（项目根目录）：
    python3 scripts/release.py --check    # 只体检，不改任何东西
    python3 scripts/release.py --win      # 打 Windows 免安装微信包（优先保障）
    python3 scripts/release.py --mac      # 打 macOS .app + .dmg（需要 PyInstaller）
    python3 scripts/release.py --all      # 先 Win 后 Mac
    python3 scripts/release.py --clean    # dist 里非当前版本的产物移进废纸篓

设计口径（2026-12-11 定）：
  · 版本号只有一个来源：根目录 VERSION（由 bump.py 统一改）。
  · dist/ 里只允许留**当前版本**的产物；旧的一律进废纸篓，避免点错/发错。
  · Windows 是主要分发对象，所以先打 Win 包、并校验 zip 名里的版本号。
  · macOS 打包依赖 PyInstaller，本机没装就明确报出来，不静默跳过。
  · --check 会跑发版门禁（scripts/run_release_tests.py）；门禁不过不许打包发版。
"""
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
PY = sys.executable or "python3"

# 产物命名：本地微信包是中文名（用户靠微信发文件，中文更直观）；
# CI 出的正式资产是英文名（GitHub Release 里更保险）。两边版本号都必须来自 VERSION。
PRODUCT_RE = re.compile(
    r"^(?:挂机助手|autoplay-panel|AutoPlay)-v?(\d+\.\d+\.\d+)[^/]*\.(?:zip|dmg)$", re.I)


def read_version():
    try:
        with open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8") as fh:
            return fh.read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def run(args, cwd=ROOT):
    print("\n$ " + " ".join(args), flush=True)
    p = subprocess.run(args, cwd=cwd)
    return p.returncode


def to_trash(path):
    """不硬删：挪进废纸篓（项目铁律）。"""
    for trash in (os.path.join(os.path.expanduser("~"), ".Trash"),
                  os.path.join(os.path.expanduser("~"), ".local", "share", "Trash", "files")):
        if os.path.isdir(trash):
            dst = os.path.join(trash, os.path.basename(path))
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(trash, "%s-%d" % (os.path.basename(path), n))
                n += 1
            shutil.move(path, dst)
            print("  已移入废纸篓:", dst)
            return True
    bak = "%s.old-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    shutil.move(path, bak)
    print("  已改名留档:", bak)
    return True


def products():
    """dist 下所有带版本号的产物：(文件名, 版本, 是否当前版本)。"""
    if not os.path.isdir(DIST):
        return []
    ver = read_version()
    out = []
    for name in sorted(os.listdir(DIST)):
        m = PRODUCT_RE.match(name)
        if not m:
            continue
        out.append((name, m.group(1), m.group(1) == ver))
    return out


def check_products():
    ver = read_version()
    items = products()
    print("\n[1] 版本号：%s" % ver)
    if not items:
        print("    dist 里还没有任何 zip/dmg 产物")
    for name, v, cur in items:
        print("    %s  %s" % ("✅ 当前版本" if cur else "⚠️  过期版本", name))
    stale = [n for n, v, cur in items if not cur]
    if stale:
        print("    → 这些是旧产物，用 --clean 移进废纸篓；别拿它们发人")
    return not stale


def gate():
    print("\n[2] 发版门禁：scripts/run_release_tests.py")
    rc = run([PY, os.path.join(ROOT, "scripts", "run_release_tests.py")])
    if rc != 0:
        print("    ❌ 门禁未通过，停止打包。先修测试，别硬发。")
        return False
    print("    ✅ 门禁通过")
    return True


def check_sync_offline():
    print("\n[3] 版本对账（离线）：scripts/check_sync.py --offline")
    run([PY, os.path.join(ROOT, "scripts", "check_sync.py"), "--offline"])


def build_win():
    ver = read_version()
    print("\n[4] 打 Windows 免安装包（优先保障）")
    rc = run([PY, os.path.join(ROOT, "scripts", "build_pack.py"), "--platform", "win"])
    if rc != 0:
        print("    ❌ build_pack.py 失败，停止")
        return False
    rc = run([PY, os.path.join(ROOT, "scripts", "make_zip.py")])
    if rc != 0:
        print("    ❌ make_zip.py 失败，停止")
        return False
    zip_path = os.path.join(DIST, "挂机助手-v%s-微信版.zip" % ver)
    if not os.path.isfile(zip_path):
        print("    ❌ 没找到预期产物：%s" % zip_path)
        return False
    size = os.path.getsize(zip_path) / 1048576.0
    print("    ✅ Windows 包就绪：%s（%.1f MB）" % (os.path.basename(zip_path), size))
    return True


def build_mac():
    ver = read_version()
    print("\n[5] 打 macOS 包（.app + .dmg）")
    import importlib.util
    if importlib.util.find_spec("PyInstaller") is None:
        print("    ⚠️  本机没装 PyInstaller，跳过 mac 打包。先运行：")
        print("       python3 -m pip install --upgrade pyinstaller pystray pillow")
        return False
    cmd = os.path.join(ROOT, "build_mac.command")
    if not os.path.isfile(cmd):
        print("    ❌ 没找到 build_mac.command")
        return False
    rc = run(["/bin/bash", cmd])
    if rc != 0:
        print("    ❌ build_mac.command 失败")
        return False
    dmg = [n for n in os.listdir(DIST)
           if n.startswith("挂机助手-v%s-mac-" % ver) and n.endswith(".dmg")]
    if not dmg:
        print("    ❌ 没找到 v%s 的 dmg" % ver)
        return False
    print("    ✅ macOS 包就绪：%s" % dmg[0])
    return True


def clean_old():
    stale = [n for n, v, cur in products() if not cur]
    # 没有版本号的老包（早期微信版）也算过期
    for name in sorted(os.listdir(DIST)) if os.path.isdir(DIST) else []:
        if name in ("挂机助手-微信版.zip",) and name not in stale:
            stale.append(name)
    if not stale:
        print("\n没有需要清理的旧产物")
        return True
    print("\n[6] 清理旧产物（移进废纸篓，可找回）")
    for name in stale:
        to_trash(os.path.join(DIST, name))
    return True


def main(argv):
    args = set(argv)
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    ver = read_version()
    print("=" * 60)
    print("  挂机助手 · 发版编排   当前版本 v%s" % ver)
    print("=" * 60)

    ok = True
    # 只要会产出安装包（--win/--mac/--all），就必须先过门禁。
    # 2026-12-12 之前只有 --check/--all 调 gate()，`release.py --win` 能完全绕过
    # 测试直接打出安装包发出去 —— 与「门禁不过不许打包发版」的口径相反。
    builds = any(a in args for a in ("--win", "--mac", "--all"))
    needs_gate = builds or "--check" in args
    if needs_gate and "--skip-gate" in args:
        print("\n⚠ 已显式指定 --skip-gate：跳过发版门禁。")
        print("  仅在「刚跑过完整门禁、只重打产物」时使用；发出去之前请自己确认。")
    elif needs_gate:
        check_products()
        check_sync_offline()
        ok = gate() and ok
        if not ok:
            print("\n结论：门禁没过，先别打包发版。")
            return 1

    if "--win" in args or "--all" in args:
        ok = build_win() and ok

    if "--mac" in args or "--all" in args:
        ok = build_mac() and ok

    if "--clean" in args:
        clean_old()

    print("\n" + "-" * 60)
    if ok:
        print("结论：产物与版本 v%s 一致。" % ver)
        print("下一步（推送前必须先问用户）：")
        print("  git push origin main && git push origin v%s" % ver)
        print("推完 GitHub Actions 会自动出 Win + Mac 双端。")
    else:
        print("结论：有步骤没通过，看上面的 ❌。")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
