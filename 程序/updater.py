#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""线上版本检查（路线 A：GitHub Releases / 自定义 JSON 清单 + 浏览器直链下载）。

设计原则（零外部依赖、绝不自毁变砖）：
  1. 只做版本比对与下载链接匹配，不原地覆盖运行中的二进制文件。
  2. 支持两种更新源：
     - GitHub Releases（填 owner/repo，例如 yourname/autoplay-panel，可选国内镜像前缀）
     - 自定义 JSON 清单地址（manifest_url，返回 {version, notes, page_url, assets:[{name, url}]}）
  3. 30 分钟内存缓存，避免看板反复打开触发 GitHub 匿名接口限流（60 次/小时）。
"""
import json
import os
import platform
import re
import ssl
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import sysplat

try:
    import version as _ver_mod
    CURRENT_VERSION = _ver_mod.VERSION
except Exception:
    CURRENT_VERSION = "1.0.0"

# 发布前把这里改成你的公开 Release 仓库（如 "yourname/autoplay-panel"），
# 也可以在看板「检查更新」弹窗里随时配置，配置保存在用户数据目录 update.json。
DEFAULT_REPO = "taitou1234/autoplay-panel"
DEFAULT_MANIFEST_URL = ""
DEFAULT_MIRROR = "https://gh-proxy.com/"

CONF_PATH = os.path.join(sysplat.app_dir(), "update.json")
CACHE_TTL = 1800  # 30 分钟缓存
_LOCK = threading.Lock()
_CACHE = {"ts": 0.0, "key": "", "data": None}


def parse_ver(v):
    """把 'v1.30.3' / '1.30.3-beta' 解析成可比较的整数元组 (1, 30, 3)。"""
    s = str(v or "").strip()
    if s.startswith(("v", "V")):
        s = s[1:]
    nums = [int(x) for x in re.findall(r"\d+", s)[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def compare_ver(cur, latest):
    """返回 -1（有新版）/ 0（相同）/ 1（本地更新）。"""
    a, b = parse_ver(cur), parse_ver(latest)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def load_conf():
    """读取更新源配置：环境变量 > update.json > 内置默认。"""
    d = {"repo": DEFAULT_REPO, "manifest_url": DEFAULT_MANIFEST_URL, "mirror": DEFAULT_MIRROR,
         "seen_version": ""}
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh) or {}
        if isinstance(raw, dict):
            for k in ("repo", "manifest_url", "mirror", "seen_version"):
                if isinstance(raw.get(k), str):
                    d[k] = raw[k].strip()
    except Exception:
        pass
    env_repo = (os.environ.get("AUTOPLAY_UPDATE_REPO") or "").strip()
    env_url = (os.environ.get("AUTOPLAY_UPDATE_URL") or "").strip()
    env_mir = (os.environ.get("AUTOPLAY_UPDATE_MIRROR") or "").strip()
    if env_repo:
        d["repo"] = env_repo
    if env_url:
        d["manifest_url"] = env_url
    if env_mir:
        d["mirror"] = env_mir
    if not d["repo"] and not d["manifest_url"] and DEFAULT_REPO:
        d["repo"] = DEFAULT_REPO
    return d


def _write_conf(data):
    tmp = CONF_PATH + ".%d.tmp" % os.getpid()
    try:
        os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        sysplat.replace_retry(tmp, CONF_PATH)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def save_conf(repo="", manifest_url="", mirror=""):
    """保存更新源配置到用户数据目录 update.json（原子写盘，保留 seen_version）。"""
    prev = load_conf()
    repo = str(repo or "").strip().strip("/")
    if repo.startswith("https://github.com/"):
        repo = repo[len("https://github.com/"):].strip("/")
    manifest_url = str(manifest_url or "").strip()
    mirror = str(mirror or "").strip()
    data = {"repo": repo, "manifest_url": manifest_url, "mirror": mirror,
            "seen_version": prev.get("seen_version", ""),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    ok = _write_conf(data)
    if ok:
        with _LOCK:
            _CACHE.update(ts=0.0, key="", data=None)
    return ok, data


def mark_seen(ver=None):
    """记录用户已看过某版本的更新公告（同一版本只自动弹一次）。"""
    prev = load_conf()
    target = str(ver or CURRENT_VERSION).strip()
    if target.startswith(("v", "V")):
        target = target[1:]
    data = {
        "repo": prev.get("repo", ""),
        "manifest_url": prev.get("manifest_url", ""),
        "mirror": prev.get("mirror", ""),
        "seen_version": target,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    ok = _write_conf(data)
    return ok, target


def _apply_mirror(url, mirror):
    u = str(url or "").strip()
    m = str(mirror or "").strip()
    if not u or not m:
        return u
    if not m.endswith("/"):
        m += "/"
    if u.startswith(m):
        return u
    if not u.startswith(("https://github.com/", "https://objects.githubusercontent.com/", "https://raw.githubusercontent.com/")):
        return u
    return m + u


def pick_asset(assets, is_mac=None, is_win=None, arch=None):
    """按当前系统挑最匹配的下载包，返回 (asset_name, download_url)。"""
    is_mac = sysplat.IS_MAC if is_mac is None else bool(is_mac)
    is_win = sysplat.IS_WIN if is_win is None else bool(is_win)
    arch = (arch or platform.machine() or "").lower()
    is_arm = any(k in arch for k in ("arm", "aarch64"))

    norm = []
    for a in (assets or []):
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or a.get("url") or "")
        if name and url:
            norm.append((name, url))
    if not norm:
        return "", ""

    def score(item):
        n = item[0].lower()
        s = 0
        if is_mac:
            if n.endswith(".dmg"):
                s += 100
            elif n.endswith(".zip") and ("mac" in n or "darwin" in n or "osx" in n):
                s += 80
            elif n.endswith(".exe") or "win" in n:
                s -= 100
            if is_arm and ("arm64" in n or "apple" in n):
                s += 25
            elif (not is_arm) and ("x64" in n or "x86_64" in n or "intel" in n):
                s += 25
            elif (not is_arm) and ("arm64" in n or "apple" in n) and ("universal" not in n):
                s -= 200
            elif "universal" in n:
                s += 15
        elif is_win:
            if n.endswith(".zip") and ("win" in n or "windows" in n):
                s += 100
            elif n.endswith(".exe"):
                s += 90
            elif n.endswith(".dmg") or "mac" in n or "darwin" in n:
                s -= 100
        return s

    best = max(norm, key=score)
    if score(best) <= 0:
        return "", ""
    return best


def _ssl_context():
    """构造带 CA 根证书的 SSL 上下文（兼容 macOS 缺少默认 cafile 的环境）。"""
    ctx = ssl.create_default_context()
    if not ssl.get_default_verify_paths().cafile:
        try:
            import certifi
            ctx.load_verify_locations(certifi.where())
            return ctx
        except Exception:
            pass
        for ca in ("/etc/ssl/cert.pem", "/usr/local/etc/openssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
            if os.path.isfile(ca):
                try:
                    ctx.load_verify_locations(ca)
                    return ctx
                except Exception:
                    pass
    return ctx


def _http_get_json(url, timeout=8):
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json, application/json",
            "User-Agent": "autoplay-panel/%s" % CURRENT_VERSION,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw or "{}")


def check_update(force=False, timeout=8, fetcher=None):
    """检查是否有新版本。永远返回结构化 dict，不抛未捕获异常。"""
    conf = load_conf()
    repo = conf.get("repo") or ""
    manifest_url = conf.get("manifest_url") or ""
    mirror = conf.get("mirror") or ""
    base = {
        "ok": True,
        "configured": bool(repo or manifest_url),
        "current": CURRENT_VERSION,
        "latest": CURRENT_VERSION,
        "has_update": False,
        "title": "",
        "notes": "",
        "published_at": "",
        "download_url": "",
        "page_url": "",
        "asset_name": "",
        "repo": repo,
        "manifest_url": manifest_url,
        "mirror": mirror,
        "msg": "",
        "cached": False,
    }
    if not (repo or manifest_url):
        base["msg"] = "尚未配置更新仓库（填写 GitHub 仓库 owner/repo 后即可自动检查更新）"
        return base

    ckey = "%s|%s|%s" % (repo, manifest_url, mirror)
    now = time.time()
    with _LOCK:
        if (not force) and _CACHE["data"] and _CACHE["key"] == ckey and (now - _CACHE["ts"] < CACHE_TTL):
            out = dict(_CACHE["data"])
            out["cached"] = True
            return out

    url = manifest_url or ("https://api.github.com/repos/%s/releases/latest" % repo)
    fn = fetcher or _http_get_json
    try:
        d = fn(url, timeout=timeout) or {}
        latest = str(d.get("tag_name") or d.get("version") or "").strip()
        if not latest:
            base.update(ok=False, msg="更新源返回数据里没有版本号")
            return base
        latest_clean = latest[1:] if latest.startswith(("v", "V")) else latest
        has_upd = compare_ver(CURRENT_VERSION, latest_clean) < 0
        aname, aurl = pick_asset(d.get("assets") or [])
        aurl = _apply_mirror(aurl, mirror)
        page_url = str(d.get("html_url") or d.get("page_url") or
                       ("https://github.com/%s/releases/latest" % repo if repo else ""))
        notes = str(d.get("body") or d.get("notes") or "").strip()[:3000]
        base.update(
            ok=True,
            latest=latest_clean,
            has_update=has_upd,
            title=str(d.get("name") or ("v" + latest_clean)),
            notes=notes,
            published_at=str(d.get("published_at") or d.get("date") or "")[:19].replace("T", " "),
            download_url=aurl or page_url,
            page_url=page_url,
            asset_name=aname,
            msg=("发现新版本 v%s" % latest_clean) if has_upd else ("当前已是最新版 v%s" % CURRENT_VERSION),
        )
        with _LOCK:
            _CACHE.update(ts=time.time(), key=ckey, data=dict(base))
        return base
    except Exception as e:
        base.update(ok=False, msg="检查更新失败（%s）" % str(e)[:120])
        return base


def find_changelog_path():
    """定位 CHANGELOG.md（兼容源码目录、微信版目录及 PyInstaller 打包目录）。"""
    candidates = [
        os.path.join(HERE, "CHANGELOG.md"),
        os.path.join(os.path.dirname(HERE), "CHANGELOG.md"),
    ]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        candidates.insert(0, os.path.join(meipass, "CHANGELOG.md"))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def parse_changelog(max_versions=5, path=None):
    """解析 CHANGELOG.md 里 <!-- versions --> 之后的最近若干个版本条目。"""
    p = path or find_changelog_path()
    if not p or not os.path.isfile(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as fh:
            text = fh.read()
    except Exception:
        return []
    marker = "<!-- versions -->"
    if marker in text:
        text = text.split(marker, 1)[1]
    entries = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            head = line[3:].strip()
            parts = [x.strip() for x in head.split("·", 1)]
            ver = parts[0]
            if ver.startswith(("v", "V")):
                ver = ver[1:]
            date_str = parts[1] if len(parts) > 1 else ""
            cur = {"version": ver, "date": date_str, "items": []}
            entries.append(cur)
            continue
        if cur is None or not line:
            continue
        if line.startswith(("- ", "* ")):
            cur["items"].append(line[2:].strip())
        elif cur["items"]:
            cur["items"][-1] += " " + line
        else:
            cur["items"].append(line)
    return entries[:max(1, int(max_versions or 5))]


def get_notes(max_versions=5, path=None):
    """返回当前版本更新公告及最近版本记录，同时告知是否需要自动弹窗。"""
    conf = load_conf()
    seen = conf.get("seen_version", "")
    recent = parse_changelog(max_versions=max_versions, path=path)
    current = None
    for item in recent:
        if item.get("version") == CURRENT_VERSION:
            current = item
            break
    if current is None and recent:
        current = recent[0]
    return {
        "ok": True,
        "version": CURRENT_VERSION,
        "seen_version": seen,
        "is_new": (seen != CURRENT_VERSION) and bool(current and current.get("items")),
        "current": current,
        "recent": recent,
    }
