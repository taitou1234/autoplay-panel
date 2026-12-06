#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧版扫描（提醒制，不自动删）。

宗旨：检测到旧版就报到面板，删不删由人点按钮决定——清理这种事不能抢人的决定权。

扫描范围只有两处，其他一律不涉及：
1) 程序所在文件夹的同级目录（比如 挂机助手 放在桌面/家目录，就扫那个目录一眼）：
   文件名含「挂机助手」「autoplay」「uooc」的 .zip；
   · 名字里带版本号且 < 当前版本 → 记为旧版；
   · 版本号比当前还高 → 不管（万一真是新版呢，别倒打一耙）；
   · 名字里没版本号 → 按"新电脑直用包/安装包"这类老命名对待，
     24 小时以内新建的不报（刚打完包要转发的，别烦人）；
2) 程序/ 内部的历史产物：.backup-*/（改版快照）和 archive/（历史归档），整目录记账。

微信聊天里收到的附件不是它的辖区——那里归微信管。

对外两个函数：
    scan()   -> {"cur": 当前版本, "items": [ {kind,name,size,ts} ... ]}
    delete(names) -> 按名字删除对应记账里的条目，返回 (删了几个, 解放字节, 失败原因列表)
删的路径永远只取最近一次 scan() 记账里的绝对路径，外部传进来的名字对不上就不删，
谁也别想拿这接口删别处的文件。
"""
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FRESH_WINDOW_SEC = 24 * 60 * 60
ZIP_PAT = re.compile(r"挂机助手|autoplay|uooc", re.I)
VER_RE = re.compile(r"v?(\d+(?:\.\d+)+)")

_LAST_SCAN = {"items": [], "ts": 0}      # 记账：最近一次 scan() 的绝对路径清单


def _current_version():
    try:
        sys.path.insert(0, HERE)
        import version as _v
        return _v.VERSION or ""
    except Exception:
        return ""


def _tuple(ver):
    try:
        return tuple(int(x) for x in VER_RE.search(ver).group(1).split("."))
    except Exception:
        return None


def _dir_size(p):
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _read_dir_version(d):
    """尝试从同级旧目录的 程序/version.py 或 VERSION 里读版本号。"""
    for rel in (os.path.join("程序", "version.py"), "VERSION"):
        vp = os.path.join(d, rel)
        if not os.path.isfile(vp):
            continue
        try:
            with open(vp, "r", encoding="utf-8", errors="replace") as fh:
                txt = fh.read(512)
            t = _tuple(txt)
            if t is not None:
                return t
        except OSError:
            pass
    return None


def _looks_like_install_dir(d):
    """判断一个同级目录是不是挂机助手解压目录（防误伤用户普通文件夹）。"""
    markers = ("一键刷课.bat", "一键刷课.command", os.path.join("程序", "serve.py"), os.path.join("程序", "launcher.py"))
    return any(os.path.isfile(os.path.join(d, m)) for m in markers)


def scan(here=None, root=None, cur_ver=None):
    """扫一遍，返回 {'cur': 版本, 'items': [...]}。items 里没有绝对路径。

    扫描三类（只盘点不动手）：
      1) 程序/ 内部的历史产物：.backup-*/ 与 archive/（kind='folder'）
      2) 同级目录里的旧版安装压缩包 .zip（kind='zip'）
      3) 同级目录里遗留的旧版已解压文件夹（kind='old_dir'，绝不包含当前运行目录）
    """
    global _LAST_SCAN
    here_dir = os.path.abspath(here or HERE)
    root_dir = os.path.abspath(root or ROOT)
    root_real = os.path.realpath(root_dir)
    cur = _current_version() if cur_ver is None else str(cur_ver or "")
    cur_t = _tuple(cur)
    now = time.time()
    items, ledger = [], []

    # 1) 程序/ 内部：.backup-*/ 与 archive/
    try:
        names = os.listdir(here_dir)
    except OSError:
        names = []
    for name in sorted(names):
        if not (name.startswith(".backup-") or name == "archive"):
            continue
        p = os.path.join(here_dir, name)
        if not os.path.isdir(p):
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        items.append({"kind": "folder", "name": name,
                      "size": _dir_size(p), "ts": st.st_mtime})
        ledger.append({"path": p, "name": name, "kind": "folder"})

    # 2) 同级目录（程序文件夹的上一层）里的旧版安装/交付 zip 及旧版已解压文件夹
    parent = os.path.dirname(root_dir) or os.path.expanduser("~")
    try:
        names = os.listdir(parent)
    except OSError:
        names = []
    for name in sorted(names):
        if not ZIP_PAT.search(name):
            continue
        p = os.path.join(parent, name)
        if os.path.isfile(p) and name.lower().endswith(".zip"):
            try:
                st = os.stat(p)
            except OSError:
                continue
            v = _tuple(name)
            if v is not None:
                if cur_t is None or not (v < cur_t):
                    continue          # 版本 >= 当前（或当前版本读不到）→ 不算旧版
            elif now - st.st_mtime < FRESH_WINDOW_SEC:
                continue              # 没版本号但很新：可能是刚打的包，别烦人
            items.append({"kind": "zip", "name": name, "size": st.st_size,
                          "ts": st.st_mtime})
            ledger.append({"path": p, "name": name, "kind": "zip"})
        elif os.path.isdir(p):
            # 绝不扫自己、绝不扫软链指向自己的目录、绝不扫带 .git 的开发仓库
            try:
                if os.path.realpath(p) == root_real:
                    continue
                if os.path.exists(os.path.join(p, ".git")):
                    continue
                st = os.stat(p)
            except OSError:
                continue
            if not _looks_like_install_dir(p):
                continue
            v = _tuple(name) or _read_dir_version(p)
            if v is not None:
                if cur_t is None or not (v < cur_t):
                    continue
            elif now - st.st_mtime < FRESH_WINDOW_SEC:
                continue
            items.append({"kind": "old_dir", "name": name,
                          "size": _dir_size(p), "ts": st.st_mtime})
            ledger.append({"path": p, "name": name, "kind": "old_dir"})

    _LAST_SCAN = {"items": ledger, "ts": now}
    return {"cur": cur, "items": items}


def _trash_root():
    """废纸篓目录（可用 AUTOPLAY_TRASH_DIR 覆盖，测试用）。Windows 走回收站 API，返回空。"""
    d = os.environ.get("AUTOPLAY_TRASH_DIR")
    if d:
        return d
    if os.name == "nt":
        return ""
    t = os.path.join(os.path.expanduser("~"), ".Trash")
    if os.path.isdir(t):
        return t
    return os.path.join(os.path.expanduser("~"), ".local", "share", "Trash", "files")


def _trash(p):
    """把文件/目录移到系统废纸篓（不硬删）。成功返回 True，失败抛异常。

    以前是 shutil.rmtree / os.remove —— 删错就没了。旧版包这种东西用户点了
    "清掉"之后还想反悔的情况完全存在，统一走废纸篓，能捞回来
    （诊断于 2026-10-25）。Windows 用 .NET 的回收站接口，不装任何包。
    """
    if os.name == "nt":
        ps = ("$p=$env:AP_TRASH; Add-Type -AssemblyName Microsoft.VisualBasic; "
              "if ($env:AP_ISDIR -eq '1') { "
              "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($p,'OnlyErrorDialogs','SendToRecycleBin') "
              "} else { "
              "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p,'OnlyErrorDialogs','SendToRecycleBin') }")
        env = dict(os.environ)
        env["AP_TRASH"] = p
        env["AP_ISDIR"] = "1" if os.path.isdir(p) else "0"
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, timeout=180, env=env,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "回收站删除失败").strip()[:160])
        return True

    root = _trash_root()
    os.makedirs(root, exist_ok=True)
    base = os.path.basename(p.rstrip("/\\")) or "未命名"
    dst = os.path.join(root, base)
    if os.path.exists(dst):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(root, "%s-%s" % (base, stamp))
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(root, "%s-%s-%d" % (base, stamp, n))
            n += 1
    shutil.move(p, dst)
    return True


def move_to_trash(p):
    """公开入口：把指定文件或目录安全移入系统回收站/废纸篓（不硬删）。"""
    return _trash(p)


def delete(names):
    """按名字把最近一次 scan() 记账里的条目移进废纸篓。返回 (个数, 字节, 失败列表)。"""
    ledger = {i["name"]: i for i in _LAST_SCAN.get("items", [])}
    n, freed, errs = 0, 0, []
    for name in names or []:
        it = ledger.get(name)
        if not it:                   # 没在最近一次记账里：拒绝（防乱传路径）
            errs.append("%s：没在刚才扫到的清单里" % name)
            continue
        p = it["path"]
        try:
            if it["kind"] in ("folder", "old_dir") and os.path.isdir(p):
                size = _dir_size(p)
                _trash(p)
                freed += size
            elif os.path.isfile(p):
                size = os.path.getsize(p)
                _trash(p)
                freed += size
            else:
                continue             # 用户手快先删了：不算失败，也不算成功
            n += 1
        except Exception as e:
            errs.append("%s：%s" % (name, e))
    return n, freed, errs


if __name__ == "__main__":
    r = scan()
    cur = r["cur"] or "（读不到版本）"
    print("当前版本: %s" % cur)
    if not r["items"]:
        print("没有旧版")
    else:
        for it in r["items"]:
            print("旧版: %s [%s] %.1f MB  %s" % (
                it["name"], it["kind"], it["size"] / (1024 * 1024.0),
                time.strftime("%m-%d %H:%M", time.localtime(it["ts"]))))
