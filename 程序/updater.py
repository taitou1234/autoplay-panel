#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""线上版本检查与安全原地升级（GitHub Releases / 自定义 JSON 清单 + 自动降级网页通道）。

设计原则（零外部依赖、绝不自毁变砖）：
  1. 优先走 GitHub Releases API，遇到 403 限流或异常时自动降级走 GitHub 网页跳转通道（不限流）。
  2. 支持两种更新源：
     - GitHub Releases（填 owner/repo，例如 taitou1234/autoplay-panel，可选国内镜像前缀，下载失败自动镜像↔直连回退）
     - 自定义 JSON 清单地址（manifest_url，返回 {version, notes, page_url, assets:[{name, url}]}）
  3. 30 分钟内存缓存，避免看板反复打开频繁请求外部接口；原地升级采用独立脚本，旧版移入回收站。
"""
import json
import hashlib
import os
import platform
import re
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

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
BACKUP_MIRRORS = ("https://gh-proxy.com/", "https://ghfast.top/")

CONF_PATH = os.path.join(sysplat.app_dir(), "update.json")
CACHE_TTL = 1800  # 30 分钟缓存
_LOCK = threading.Lock()
_CACHE = {"ts": 0.0, "key": "", "data": None}


def parse_ver(v):
    """把 'v1.30.3' / '1.30.3-beta' / '1.33.4.0' 解析成可比较的整数元组。

    只取「第一段连续的点分数字」作为版本号主体，后面碰到 - _ + 空格就截断：
    '1.33.4-build2026' 必须解析成 (1,33,4)，不能把后缀里的 2026 当成第 4 段
    （否则同版本会被判成「有新版本」，每次检查都弹更新提示）。
    """
    s = str(v or "").strip()
    if s.startswith(("v", "V")):
        s = s[1:]
    m = re.search(r"\d+(?:\.\d+)*", s)
    if not m:
        return (0, 0, 0)
    nums = [int(x) for x in m.group(0).split(".")][:4]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def safe_pkg_name(asset_name, ext):
    """把外部可控的 asset_name 收敛成安全的安装包文件名。

    asset_name 来自远端 JSON（GitHub 列表 / 自定义 manifest）或 /update/apply 请求体。
    直接 os.path.join(work_dir, asset_name) 时传 "../../evil.zip" 就能把文件写出临时目录，
    随后被当成安装包执行。只取 basename，并强制保留安装包扩展名。
    """
    name = os.path.basename(str(asset_name or "").replace("\\", "/")).strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return "update" + ext
    if not name.lower().endswith((".zip", ".dmg")):
        return "update" + ext
    return name


def compare_ver(cur, latest):
    """返回 -1（有新版）/ 0（相同）/ 1（本地更新）。"""
    a, b = parse_ver(cur), parse_ver(latest)
    # 长度不同的元组直接比较会判错：Python 里 (1,33,4) < (1,33,4,0) 为 True，
    # 于是 "1.33.4" 对 "v1.33.4.0" 会一直显示「有新版本」。补齐到同长度再比。
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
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


def _normalize_repo(raw):
    """将用户粘贴的 GitHub 仓库或 Releases 链接规范化为 owner/repo。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^https?://(?:www\.)?github\.com/", "", s, flags=re.I)
    s = re.sub(r"^github\.com/", "", s, flags=re.I)
    s = s.split("?", 1)[0].split("#", 1)[0].strip("/")
    parts = [p for p in s.split("/") if p]
    if len(parts) >= 2:
        owner = parts[0]
        name = re.sub(r"\.git$", "", parts[1], flags=re.I)
        if re.match(r"^[A-Za-z0-9_.-]+$", owner) and re.match(r"^[A-Za-z0-9_.-]+$", name):
            return "%s/%s" % (owner, name)
    return s


def save_conf(repo="", manifest_url=None, mirror=""):
    """保存更新源配置到用户数据目录 update.json（原子写盘，保留 seen_version 与未传字段）。"""
    prev = load_conf()
    repo = _normalize_repo(repo)
    if repo and not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        return False, {"error": "仓库格式不对，请填写 owner/repo（例如 taitou1234/autoplay-panel）"}
    if manifest_url is None:
        manifest_url = prev.get("manifest_url", "")
    else:
        manifest_url = str(manifest_url or "").strip()
        if manifest_url and not manifest_url.startswith(("http://", "https://")):
            return False, {"error": "自定义清单地址必须以 http:// 或 https:// 开头"}
    mirror = str(mirror or "").strip()
    if mirror and not mirror.startswith(("http://", "https://")):
        return False, {"error": "加速镜像地址必须以 http:// 或 https:// 开头（或留空直连）"}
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


SUMS_ASSET_PREFIXES = ("sha256sums", "sha256-sums", "checksums", "checksum")


def _find_sums_asset(assets):
    """从 release 资产里找校验和文件，返回 (name, url)；没有就 ('', '')。"""
    for a in (assets or []):
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        low = name.lower()
        if any(low.startswith(p) for p in SUMS_ASSET_PREFIXES):
            u = str(a.get("browser_download_url") or a.get("url") or "")
            if u:
                return name, u
    return "", ""


def parse_sha256sums(text):
    """SHA256SUMS 文本 → {小写文件名: 小写 hash}。

    兼容 `hash  name`、`hash *name`（sha256sum 二进制模式）、`hash name` 三种写法，
    忽略注释/空行/非 64 位的行。
    """
    out = {}
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 1)
        if len(parts) < 2:
            continue
        h, name = parts[0].strip().lower(), parts[1].strip()
        if len(h) != 64 or not re.fullmatch(r"[0-9a-f]{64}", h):
            continue
        if name.startswith("*"):
            name = name[1:]
        name = name.split("/")[-1].strip()
        if name:
            out[name.lower()] = h
    return out


def fetch_sha256sums(repo="", tag="", sums_url="", timeout=8):
    """取发布页的 SHA256SUMS，返回 ({文件名: hash}, 说明)。

    **一律走 GitHub 官方域名，不经加速镜像** —— 校验和本身要是也走第三方代理，
    这道校验就形同虚设（代理把包和校验和一起换掉即可）。
    先取 GitHub Release 资产（CI 发布时用 sha256sum 现算并挂上去的 SHA256SUMS，
    直链不需要 API 也不吃限流），再回退到仓库标签里的原始文件（兼容手工提交）。
    找不到不算错误：返回空表 + 一句说明，升级继续但标注"未提供校验文件"。
    """
    cands = []
    if sums_url:
        cands.append(sums_url)
    if repo:
        tags = []
        t = str(tag or "").strip()
        if t:
            tags.append(t if t.startswith(("v", "V")) else "v" + t)
            if not t.startswith(("v", "V")):
                tags.append(t)
        for tg in tags:
            for nm in ("SHA256SUMS", "SHA256SUMS.txt"):
                cands.append("https://github.com/%s/releases/download/%s/%s" % (repo, tg, nm))
            for nm in ("SHA256SUMS", "SHA256SUMS.txt", "sha256sums.txt"):
                cands.append("https://raw.githubusercontent.com/%s/%s/%s" % (repo, tg, nm))
    last_err = ""
    for u in cands:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "autoplay-panel/%s" % CURRENT_VERSION})
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                raw = resp.read().decode("utf-8", "replace")
            sums = parse_sha256sums(raw)
            if sums:
                return sums, "已取到校验文件（%d 个文件）" % len(sums)
        except Exception as e:
            last_err = str(e)[:120]
    return {}, ("没取到校验文件" + ("（%s）" % last_err if last_err else ""))


def verify_file_sha256(path, sums, asset_name):
    """按 SHA256SUMS 校验下载包。返回 (状态, 说明)。

    状态：ok=命中且一致 / mismatch=不一致（必须拒绝）/ absent=校验表里没有这个文件
    """
    try:
        want = (sums or {}).get(os.path.basename(str(asset_name or "")).lower(), "")
    except Exception:
        want = ""
    if not want:
        return "absent", "校验表里没有 %s 的哈希" % (asset_name or os.path.basename(path))
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    got = h.hexdigest()
    if got == want:
        return "ok", "SHA256 一致"
    return "mismatch", "期望 %s…，实际 %s…" % (want[:12], got[:12])


def _strip_mirror(url, mirror=""):
    """从镜像加速链接中还原原始 GitHub 直链。"""
    u = str(url or "").strip()
    if not u:
        return u
    for prefix in (mirror, DEFAULT_MIRROR):
        m = str(prefix or "").strip()
        if not m:
            continue
        if not m.endswith("/"):
            m += "/"
        if u.startswith(m):
            return u[len(m):]
    idx = u.find("https://github.com/")
    if idx > 0:
        return u[idx:]
    return u


def _friendly_asset_name(name):
    """修正 GitHub 去掉中文前缀后变成 '-v1.31.3-...' 的展示文件名。"""
    s = str(name or "").strip()
    if s.startswith("-v"):
        return "挂机助手" + s
    return s


def _humanize_net_err(err):
    s = str(err or "")
    low = s.lower()
    if "403" in low and ("rate limit" in low or "forbidden" in low):
        return "GitHub 接口暂时限流，请稍后再试或直接点「打开发布页」手动下载"
    if "404" in low:
        return "未找到该仓库的发布版本（404），请检查仓库名是否正确"
    if "timed out" in low or "timeout" in low:
        return "连接 GitHub 超时，可填写加速镜像或稍后重试"
    if "nodename nor servname" in low or "getaddrinfo" in low or "temporary failure in name resolution" in low:
        return "网络连接不可用或 DNS 解析失败，请检查网络"
    if "ssl" in low or "certificate" in low:
        return "HTTPS 证书校验失败，请检查系统时间或网络代理"
    return s[:120]


_TAG_HREF_RE = re.compile(r"/releases/tag/([^\"'?#\s<>]+)")


def _highest_release_tag(html):
    """从 releases 列表页 HTML 里挑出版本号最高的 tag（不看发布时间）。

    GitHub 的 /releases/latest 是按**发布时间**跳转的，不是按版本号：两个 tag
    推得近时会指到更低的版本（2026-12-11 现场，v1.33.0 的 Release 比 v1.33.1
    晚建了 4 分钟）。API 通道已经改成拉列表取最大，网页兜底通道必须一致，
    否则一旦 API 限流（60 次/小时）就会退回旧 bug，永远提示旧版。
    """
    import urllib.parse
    tags = {urllib.parse.unquote(t) for t in _TAG_HREF_RE.findall(html or "")}
    tags = {t for t in tags if re.search(r"\d+\.\d+", t)}
    return max(tags, key=parse_ver) if tags else ""


def _fetch_github_release_web(repo, timeout=10):
    """不走 api.github.com 的公开网页兜底：通过 releases/latest 跳转与 expanded_assets 获取最新版本（不受 60次/小时 限流）。"""
    import urllib.parse

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    latest_url = "https://github.com/%s/releases/latest" % repo
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_ssl_context()),
        _NoRedirect,
    )
    req = urllib.request.Request(latest_url, headers={"User-Agent": "Mozilla/5.0 autoplay-panel/%s" % CURRENT_VERSION})
    tag = ""
    page_url = latest_url
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = resp.geturl() or ""
            m = re.search(r"/releases/tag/([^/?#]+)", final_url)
            if m:
                tag = urllib.parse.unquote(m.group(1))
                page_url = final_url
    except urllib.error.HTTPError as e:
        loc = (e.headers.get("Location") or "") if e.headers else ""
        if e.code in (301, 302, 303, 307, 308) and loc:
            m = re.search(r"/releases/tag/([^/?#]+)", loc)
            if m:
                tag = urllib.parse.unquote(m.group(1))
                page_url = loc if loc.startswith("http") else ("https://github.com" + loc)
        else:
            raise
    # latest 跳转只给「发布时间最近」的那个 tag，可能比实际最高版本低。
    # 再抓一次 releases 列表页，HTML 里就有全部 tag 链接，按版本号取最大覆盖它。
    # 抓不到/解析失败一律静默沿用 latest 的结果，不会比改动前更差。
    try:
        list_url = "https://github.com/%s/releases" % repo
        req3 = urllib.request.Request(
            list_url, headers={"User-Agent": "Mozilla/5.0 autoplay-panel/%s" % CURRENT_VERSION})
        with urllib.request.urlopen(req3, timeout=timeout, context=_ssl_context()) as resp3:
            lhtml = resp3.read().decode("utf-8", "replace")
        best = _highest_release_tag(lhtml)
        if best and (not tag or parse_ver(best) > parse_ver(tag)):
            tag = best
            page_url = "https://github.com/%s/releases/tag/%s" % (repo, urllib.parse.quote(best))
    except Exception:
        pass
    if not tag:
        raise ValueError("未能从发布页解析到最新版本号")

    assets = []
    exp_url = "https://github.com/%s/releases/expanded_assets/%s" % (repo, urllib.parse.quote(tag))
    req2 = urllib.request.Request(exp_url, headers={"User-Agent": "Mozilla/5.0 autoplay-panel/%s" % CURRENT_VERSION})
    try:
        with urllib.request.urlopen(req2, timeout=timeout, context=_ssl_context()) as resp2:
            html = resp2.read().decode("utf-8", "replace")
        pat = r'href="(/' + re.escape(repo) + r'/releases/download/[^"]+)"'
        seen_urls = set()
        for rel_href in re.findall(pat, html):
            full = "https://github.com" + rel_href
            if full in seen_urls:
                continue
            seen_urls.add(full)
            aname = urllib.parse.unquote(rel_href.rsplit("/", 1)[-1])
            assets.append({"name": aname, "browser_download_url": full})
    except Exception:
        pass

    return {
        "tag_name": tag,
        "name": tag,
        "html_url": page_url,
        "assets": assets,
        "body": "",
        "_via": "web",
    }


def check_update(force=False, timeout=8, fetcher=None):
    """检查是否有新版本。永远返回结构化 dict，不抛未捕获异常。"""
    conf = load_conf()
    repo = conf.get("repo") or ""
    manifest_url = conf.get("manifest_url") or ""
    mirror = conf.get("mirror") or ""
    default_page = ("https://github.com/%s/releases/latest" % repo) if repo else ""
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
        "page_url": default_page,
        "asset_name": "",
        "display_asset_name": "",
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

    # 不直接用 releases/latest：GitHub 的 "latest" 是按**发布时间**排序，不是按版本号。
    # 两个 tag 推得太近时（2026-12-11 现场：v1.33.0 的 Release 比 v1.33.1 晚 4 分钟建出来），
    # latest 会返回更低的版本，云更新就永远提示旧版、看不到更高的 tag。
    # 改成拉列表，自己按版本号取最大。
    url = manifest_url or ("https://api.github.com/repos/%s/releases?per_page=10" % repo)
    fn = fetcher or _http_get_json
    try:
        try:
            d = fn(url, timeout=timeout) or {}
        except Exception as api_err:
            # 仅当使用默认 GitHub API 且未注入自定义 fetcher 时，自动降级走网页跳转通道（规避 403 限流）
            if (not manifest_url) and (fetcher is None) and repo:
                try:
                    d = _fetch_github_release_web(repo, timeout=max(timeout, 10))
                except Exception:
                    raise api_err
            else:
                raise
        if isinstance(d, list):
            # 列表接口：跳过草稿/预发布，按版本号取最大（不看发布时间）
            cands = [x for x in d
                     if isinstance(x, dict) and not x.get("draft") and not x.get("prerelease")]
            d = max(cands, key=lambda x: parse_ver(x.get("tag_name") or "")) if cands else {}
        latest = str(d.get("tag_name") or d.get("version") or "").strip()
        if not latest:
            base.update(ok=False, msg="更新源返回数据里没有版本号")
            return base
        latest_clean = latest[1:] if latest.startswith(("v", "V")) else latest
        has_upd = compare_ver(CURRENT_VERSION, latest_clean) < 0
        aname, aurl = pick_asset(d.get("assets") or [])
        aurl = _apply_mirror(aurl, mirror)
        page_url = str(d.get("html_url") or d.get("page_url") or default_page)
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
            display_asset_name=_friendly_asset_name(aname),
            msg=("发现新版本 v%s" % latest_clean) if has_upd else ("当前已是最新版 v%s" % CURRENT_VERSION),
        )
        with _LOCK:
            _CACHE.update(ts=time.time(), key=ckey, data=dict(base))
        return base
    except Exception as e:
        base.update(ok=False, msg="检查更新失败（%s）" % _humanize_net_err(e))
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

    def _new_item(text):
        return {"text": text, "detail": ""}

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
            cur["items"].append(_new_item(line[2:].strip()))
        elif line.startswith(("技术：", "技术:", "细节：", "细节:")):
            # 两层公告：「- 人话」下面一行「技术：……」记为可展开的技术细节
            prefix = line[:2]           # 「技术」或「细节」
            detail = line[len(prefix):].lstrip("：: ").strip()
            if cur["items"]:
                cur["items"][-1]["detail"] = detail
            else:
                cur["items"].append(_new_item(line))
        elif cur["items"]:
            cur["items"][-1]["text"] += " " + line
        else:
            cur["items"].append(_new_item(line))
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


# ==============================================================================
# 安全原地更新（只留一个最新版 + 旧版移入回收站 + 同步桌面/开始菜单快捷方式）
# ==============================================================================
ROOT_MANAGED_FILES = (
    "开始刷课.bat",
    "结束刷课.bat",
    "开始刷课.command",
    "结束刷课.command",
    "一键刷课.bat",
    "一键退出.bat",
    "出问题点这个.bat",
    "一键刷课.command",
    "一键退出.command",
    "CHANGELOG.md",
    "使用说明.txt",
)
WIN_SHORTCUT_TARGETS = (
    "开始刷课.bat", "结束刷课.bat",
    "一键刷课.bat", "一键退出.bat", "出问题点这个.bat", "挂机助手.exe",
)
MAC_LINK_TARGETS = (
    "开始刷课.command", "结束刷课.command",
    "一键刷课.command", "一键退出.command", "挂机助手.app",
)
REQUIRED_ZIP_FILES = (
    "程序/serve.py",
    "程序/driver.py",
    "程序/launcher.py",
    "程序/index.html",
    "程序/version.py",
)
REQUIRED_ZIP_FILES_FROZEN = (
    "程序/挂机助手.exe",
    "程序/_internal/index.html",
)
_BRAND_PAT = re.compile(r"挂机助手|开始刷课|结束刷课|一键刷课|一键退出|出问题点这个|autoplay|uooc", re.I)

_UPGRADE_LOCK = threading.Lock()
_UPGRADE_STATE = {
    "phase": "idle",       # idle / downloading / verifying / staging / restarting / error
    "progress": 0,
    "msg": "",
    "error": "",
    "target_version": "",
    "asset_name": "",
    "started_at": 0.0,
}


def _set_upgrade_state(**kw):
    with _UPGRADE_LOCK:
        _UPGRADE_STATE.update(kw)


def _repo_of_conf():
    """校验和文件要用的仓库名：配置里的 repo，没有就用默认仓库。"""
    try:
        r = str(load_conf().get("repo") or "").strip()
    except Exception:
        r = ""
    return r or DEFAULT_REPO


def detect_install_info(install_root=None):
    """检测当前程序的安装形态与是否支持原地升级。"""
    frozen = bool(getattr(sys, "frozen", False))
    exe = os.path.abspath(sys.executable if frozen else __file__)
    if install_root:
        root = os.path.abspath(install_root)
    elif frozen and sysplat.IS_MAC and ".app/Contents/" in exe:
        root = exe.split(".app/Contents/", 1)[0] + ".app"
    elif frozen:
        exe_dir = os.path.dirname(exe)
        # 极简三项结构下，PyInstaller exe 位于 <根目录>/程序/挂机助手.exe
        if os.path.basename(exe_dir) == "程序":
            root = os.path.dirname(exe_dir)
        else:
            root = exe_dir
    else:
        root = os.path.dirname(HERE)

    is_mac_app = bool(sysplat.IS_MAC and root.endswith(".app"))
    is_git = os.path.exists(os.path.join(root, ".git"))
    data_dir = sysplat.app_dir()
    app_bundle = root if is_mac_app else "/Applications/挂机助手.app"

    if is_git:
        return {
            "install_root": root,
            "data_dir": data_dir,
            "mode": "git_repo",
            "can_inplace": False,
            "app_bundle": app_bundle,
            "reason": "当前在 Git 源码开发目录中，为保护源码不会直接原地覆盖（请用 git pull 或发布包测试）",
        }
    if is_mac_app:
        return {
            "install_root": root,
            "data_dir": data_dir,
            "mode": "mac_app",
            "can_inplace": True,
            "app_bundle": root,
            "reason": "macOS 应用模式（替换 %s，程序坞图标自动保持有效）" % root,
        }
    return {
        "install_root": root,
        "data_dir": data_dir,
        "mode": "portable_dir",
        "can_inplace": True,
        "app_bundle": app_bundle,
        "reason": "绿色便携目录模式（旧版移入回收站，新版放回原位并保留全部进度与设置）",
    }


def get_upgrade_status(install_root=None):
    with _UPGRADE_LOCK:
        st = dict(_UPGRADE_STATE)
    info = detect_install_info(install_root=install_root)
    st.update({
        "ok": True,
        "current_version": CURRENT_VERSION,
        "install_root": info["install_root"],
        "mode": info["mode"],
        "can_inplace": info["can_inplace"],
        "mode_reason": info["reason"],
    })
    return st


def _probe_url(url, timeout=6):
    """用极小的 Range 0-0 请求探测线路可用性、响应延迟、文件总大小及是否支持分片下载。"""
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "autoplay-panel/%s" % CURRENT_VERSION,
            "Range": "bytes=0-0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            status = getattr(resp, "status", None) or resp.getcode() or 200
            resp.read(1)
            dt = time.monotonic() - t0
            total = 0
            accept_ranges = False
            cr = resp.headers.get("Content-Range") or ""
            m = re.search(r"/(\d+)\s*$", cr)
            if status == 206 and m:
                total = int(m.group(1))
                accept_ranges = True
            else:
                try:
                    total = int(resp.headers.get("Content-Length") or 0)
                except Exception:
                    total = 0
                ar = (resp.headers.get("Accept-Ranges") or "").lower()
                accept_ranges = ("bytes" in ar) and (total > 0)
            return {
                "url": url,
                "ok": status in (200, 206),
                "latency": dt,
                "total": total,
                "accept_ranges": accept_ranges,
            }
    except Exception as e:
        return {"url": url, "ok": False, "latency": 999.0, "total": 0, "accept_ranges": False, "err": str(e)}


def _race_download_urls(urls, timeout=6):
    """并发探测多条下载线路，返回按响应速度从快到慢排序的探测结果列表。"""
    dedup = []
    for u in (urls or []):
        s = str(u or "").strip()
        if s and s not in dedup:
            dedup.append(s)
    if len(dedup) <= 1:
        return [_probe_url(dedup[0], timeout=timeout)] if dedup else []

    from concurrent.futures import ThreadPoolExecutor
    results = []
    with ThreadPoolExecutor(max_workers=min(4, len(dedup))) as pool:
        futs = [pool.submit(_probe_url, u, timeout) for u in dedup]
        for f in futs:
            try:
                results.append(f.result())
            except Exception:
                pass
    ok_list = sorted([r for r in results if r.get("ok")], key=lambda x: x.get("latency", 999.0))
    if ok_list:
        return ok_list
    # 全部探测异常时保留原始顺序兜底，让后续真实下载报出明确错误
    return [{"url": u, "ok": False, "latency": 999.0, "total": 0, "accept_ranges": False} for u in dedup]


def _download_single(url, dest_path, timeout=90, progress_cb=None):
    """单线程流式下载安装包到本地临时文件，返回写入字节数。"""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "autoplay-panel/%s" % CURRENT_VERSION},
    )
    total = 0
    written = 0
    last_cb = 0.0
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        try:
            total = int(resp.headers.get("Content-Length") or 0)
        except Exception:
            total = 0
        with open(dest_path, "wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                written += len(chunk)
                if progress_cb:
                    now = time.monotonic()
                    if (now - last_cb >= 0.2) or (total > 0 and written >= total):
                        last_cb = now
                        pct = int(min(99, written * 100 / total)) if total > 0 else 0
                        progress_cb(written, total, pct)
    if written <= 0:
        raise ValueError("下载到的文件为空")
    # 服务器声明的长度和实际落盘字节不一致 = 连接中途断了。
    # 原来的实现只在 written==0 时报错，短读会静默通过，把截断包交给安装流程
    # （macOS 上安装脚本已经把旧 .app 移走，解压失败就只剩废纸篓可捞）。
    if total > 0 and written != total:
        raise ValueError("下载不完整：应为 %d 字节，实际 %d 字节" % (total, written))
    return written


def _download_ranged(url, dest_path, total, workers=4, timeout=90, progress_cb=None):
    """多线程 HTTP Range 分片并发下载：每个分片独立落盘后按序合并，突破单连接限速。"""
    from concurrent.futures import ThreadPoolExecutor

    workers = max(2, min(int(workers or 4), 6))
    part_size = (total + workers - 1) // workers
    ranges = []
    start = 0
    idx = 0
    while start < total:
        end = min(total - 1, start + part_size - 1)
        ranges.append((idx, start, end))
        start = end + 1
        idx += 1

    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    part_paths = [dest_path + ".part%d" % i for i, _, _ in ranges]
    lock = threading.Lock()
    state = {"written": 0, "last_cb": 0.0}

    def _fetch_part(i, s, e):
        expected = e - s + 1
        pfile = part_paths[i]
        last_err = None
        for attempt in range(2):
            part_got = 0
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "autoplay-panel/%s" % CURRENT_VERSION,
                        "Range": "bytes=%d-%d" % (s, e),
                    },
                )
                with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                    code = getattr(resp, "status", None) or resp.getcode() or 200
                    if code != 206:
                        raise ValueError("服务器未返回分片数据 (HTTP %s)" % code)
                    with open(pfile, "wb") as fh:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            fh.write(chunk)
                            n = len(chunk)
                            part_got += n
                            with lock:
                                state["written"] += n
                                now = time.monotonic()
                                if progress_cb and ((now - state["last_cb"] >= 0.2) or state["written"] >= total):
                                    state["last_cb"] = now
                                    pct = int(min(99, state["written"] * 100 / total))
                                    progress_cb(state["written"], total, pct)
                if part_got != expected:
                    raise ValueError("分片 %d 长度不符（期望 %d 实际 %d）" % (i, expected, part_got))
                return part_got
            except Exception as exc:
                last_err = exc
                with lock:
                    state["written"] = max(0, state["written"] - part_got)
                try:
                    if os.path.isfile(pfile):
                        os.remove(pfile)
                except OSError:
                    pass
                if attempt == 0:
                    time.sleep(0.4)
        raise last_err

    try:
        with ThreadPoolExecutor(max_workers=len(ranges)) as pool:
            futs = [pool.submit(_fetch_part, i, s, e) for i, s, e in ranges]
            for f in futs:
                f.result()

        merged = 0
        with open(dest_path, "wb") as out_fh:
            for pfile in part_paths:
                with open(pfile, "rb") as in_fh:
                    shutil.copyfileobj(in_fh, out_fh, length=262144)
                merged += os.path.getsize(pfile)
        if merged != total:
            raise ValueError("合并后文件大小不符（期望 %d 实际 %d）" % (total, merged))
        if progress_cb:
            progress_cb(total, total, 99)
        return merged
    finally:
        for pfile in part_paths:
            try:
                if os.path.isfile(pfile):
                    os.remove(pfile)
            except OSError:
                pass


def download_file(url, dest_path, timeout=90, progress_cb=None, workers=4, probe_info=None):
    """下载安装包到本地临时文件：支持 Range 且 >=1MB 时自动 4 线程并发分片下载，否则平滑回退单线程。"""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    w = int(workers or 1)
    if w >= 2:
        info = probe_info if isinstance(probe_info, dict) else _probe_url(url, timeout=min(timeout, 8))
        total = int(info.get("total") or 0)
        if info.get("ok") and info.get("accept_ranges") and total >= 1024 * 1024:
            try:
                return _download_ranged(url, dest_path, total=total, workers=w,
                                        timeout=timeout, progress_cb=progress_cb)
            except Exception:
                # 分片下载若被中间代理拒绝或中断，自动平滑回退到单线程流式下载
                try:
                    if os.path.isfile(dest_path):
                        os.remove(dest_path)
                except OSError:
                    pass
    return _download_single(url, dest_path, timeout=timeout, progress_cb=progress_cb)


def _read_version_py(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            txt = fh.read(512)
        m = re.search(r'VERSION\s*=\s*["\']([^"\']+)["\']', txt)
        if m:
            return m.group(1).strip()
    except Exception:
        pass
    return ""


def _read_version_changelog(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            txt = fh.read(4096)
        m = re.search(r"^##\s+v?(\d+\.\d+\.\d+)", txt, re.M)
        if m:
            return m.group(1).strip()
    except Exception:
        pass
    return ""


def verify_zip_package(zip_path, extract_dir):
    """校验新版 zip 完整性、防路径穿越，并解压自检必需文件与版本号。"""
    if not zip_path or not os.path.isfile(zip_path):
        raise ValueError("找不到下载的安装包文件")
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("安装包不是合法的 zip 文件（可能下载不完整或被网络拦截）")

    os.makedirs(extract_dir, exist_ok=True)
    extract_real = os.path.realpath(extract_dir)
    files_count = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError("压缩包完整性校验失败（损坏文件：%s）" % bad)
        infos = zf.infolist()
        if not infos:
            raise ValueError("压缩包为空")
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name):
                raise ValueError("压缩包包含不安全路径：%s" % name)
            target = os.path.realpath(os.path.join(extract_dir, name))
            if not (target == extract_real or target.startswith(extract_real + os.sep)):
                raise ValueError("压缩包路径越界：%s" % name)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            # 保留 Unix 可执行权限位（.command 脚本）
            perm = (info.external_attr >> 16) & 0o777
            if perm and not sysplat.IS_WIN:
                try:
                    os.chmod(target, perm)
                except OSError:
                    pass
            files_count += 1

    # 定位真实程序根目录（支持顶层单文件夹如 挂机助手-v1.31.0-微信版/ 或 挂机助手/）
    payload_root = extract_dir
    top_entries = [x for x in os.listdir(extract_dir) if x not in ("__MACOSX", ".DS_Store")]
    if len(top_entries) == 1 and os.path.isdir(os.path.join(extract_dir, top_entries[0])):
        cand = os.path.join(extract_dir, top_entries[0])
        if os.path.isdir(os.path.join(cand, "程序")) or any(
            os.path.isfile(os.path.join(cand, f))
            for f in ("开始刷课.bat", "开始刷课.command", "一键刷课.bat", "一键刷课.command", "挂机助手.exe")
        ):
            payload_root = cand

    # 兼容两种便携包结构：
    # 1) 源码绿色版（程序/serve.py 等 .py 文件）
    # 2) PyInstaller Windows 便携版（程序/挂机助手.exe + 程序/_internal/index.html）
    is_frozen_win_pkg = all(
        os.path.isfile(os.path.join(payload_root, *rel.split("/")))
        for rel in REQUIRED_ZIP_FILES_FROZEN
    )
    if not is_frozen_win_pkg:
        missing = [rel for rel in REQUIRED_ZIP_FILES
                   if not os.path.isfile(os.path.join(payload_root, *rel.split("/")))]
        if missing:
            raise ValueError("新版压缩包内容不完整，缺少关键文件：%s" % ", ".join(missing[:3]))

    pkg_ver = _read_version_py(os.path.join(payload_root, "程序", "version.py"))
    if not pkg_ver:
        for rel_cl in (("程序", "_internal", "CHANGELOG.md"), ("CHANGELOG.md",)):
            pkg_ver = _read_version_changelog(os.path.join(payload_root, *rel_cl))
            if pkg_ver:
                break
    return {
        "ok": True,
        "kind": "zip",
        "payload_root": payload_root,
        "version": pkg_ver,
        "files_count": files_count,
    }


def verify_dmg_package(dmg_path):
    """校验 macOS .dmg 安装包基础完整性。

    只判「≥64KB」是不够的：网络中断留下的截断包往往也有几十 MB，
    解压时才发现坏，而那时旧 .app 已经被移走了。DMG 的 UDIF 格式要求
    文件**末尾 512 字节**是 koly trailer（前 4 字节为 b'koly'），
    截断包一定没有。这条能低成本挡住绝大多数下坏的情况。
    """
    if not dmg_path or not os.path.isfile(dmg_path):
        raise ValueError("找不到下载的 DMG 安装包")
    size = os.path.getsize(dmg_path)
    if size < 1024 * 1024:
        raise ValueError("DMG 文件过小（%d 字节），可能下载失败" % size)
    try:
        with open(dmg_path, "rb") as fh:
            fh.seek(max(0, size - 512))
            if fh.read(4) != b"koly":
                raise ValueError("DMG 结构不完整（缺少 koly 尾部签名），文件可能没下完")
    except OSError as exc:
        raise ValueError("无法读取 DMG 校验尾部：%s" % exc)
    return {"ok": True, "kind": "dmg", "dmg_path": dmg_path, "size": size}


# ---------- 快捷方式与启动器/关闭器同步 ----------
def _default_win_shortcut_dirs():
    home = os.path.expanduser("~")
    cands = [
        os.path.join(home, "Desktop"),
        os.path.join(home, "OneDrive", "Desktop"),
        os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"),
                     "Microsoft", "Windows", "Start Menu", "Programs"),
    ]
    out, seen = [], set()
    for d in cands:
        nd = os.path.normcase(os.path.abspath(d))
        if nd not in seen and os.path.isdir(d):
            seen.add(nd)
            out.append(d)
    return out


def _build_win_shortcut_ps_script():
    """返回一段只通过环境变量传参的 PowerShell 脚本，安全扫描并刷新 .lnk 快捷方式。"""
    return r"""
$ErrorActionPreference = 'SilentlyContinue'
$newRoot = $env:AP_NEW_ROOT
$scanDirs = @($env:AP_SCAN_DIRS -split [IO.Path]::PathSeparator | Where-Object { $_ -and (Test-Path $_) })
$oldRoots = @($env:AP_OLD_ROOTS -split [IO.Path]::PathSeparator | Where-Object { $_ })
$targets = @('开始刷课.bat','结束刷课.bat','一键刷课.bat','一键退出.bat','出问题点这个.bat','挂机助手.exe')
$compatMap = @{
  '一键刷课.bat' = '开始刷课.bat'
  '一键退出.bat' = '结束刷课.bat'
  '出问题点这个.bat' = '程序\出问题点这个.bat'
  '挂机助手.exe' = '程序\挂机助手.exe'
}
$brandRe = '挂机助手|开始刷课|结束刷课|一键刷课|一键退出|出问题点这个|autoplay|uooc'
$ws = New-Object -ComObject WScript.Shell
$updated = New-Object System.Collections.ArrayList
$unchanged = New-Object System.Collections.ArrayList
$errors = New-Object System.Collections.ArrayList

foreach ($dir in $scanDirs) {
  Get-ChildItem -Path $dir -Filter '*.lnk' -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
    try {
      $lnk = $ws.CreateShortcut($_.FullName)
      $tp = [string]$lnk.TargetPath
      if (-not $tp) { return }
      $leaf = Split-Path -Leaf $tp
      if ($targets -notcontains $leaf) { return }
      $matchOld = $false
      foreach ($oroot in $oldRoots) {
        if ($tp.StartsWith($oroot, [System.StringComparison]::OrdinalIgnoreCase)) { $matchOld = $true; break }
      }
      if (-not $matchOld) {
        if ($tp -match $brandRe -or $_.BaseName -match $brandRe) { $matchOld = $true }
      }
      if (-not $matchOld) { return }
      $newTarget = Join-Path $newRoot $leaf
      if (-not (Test-Path $newTarget)) {
        if ($compatMap.ContainsKey($leaf)) {
          $alt = Join-Path $newRoot $compatMap[$leaf]
          if (Test-Path $alt) { $newTarget = $alt }
        }
      }
      if (-not (Test-Path $newTarget)) { return }
      $samePath = [string]::Equals([IO.Path]::GetFullPath($tp), [IO.Path]::GetFullPath($newTarget), [System.StringComparison]::OrdinalIgnoreCase)
      $sameWd = [string]::Equals(([string]$lnk.WorkingDirectory).TrimEnd('\'), $newRoot.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)
      if ($samePath -and $sameWd) {
        [void]$unchanged.Add($_.FullName)
        return
      }
      $lnk.TargetPath = $newTarget
      $lnk.WorkingDirectory = $newRoot
      $lnk.Save()
      [void]$updated.Add(@{shortcut=$_.FullName; old_target=$tp; new_target=$newTarget})
    } catch {
      [void]$errors.Add(($_.FullName + ': ' + $_.Exception.Message))
    }
  }
}
@{ok=$true; updated=$updated; unchanged=$unchanged; errors=$errors} | ConvertTo-Json -Depth 4 -Compress
""".strip()


def sync_windows_shortcuts(new_root, old_roots=None, scan_dirs=None, runner=None):
    """Windows：扫描桌面与开始菜单 .lnk，将指向旧版启动器/关闭器的快捷方式刷新到新位置。"""
    new_root = os.path.abspath(new_root)
    dirs = list(scan_dirs) if scan_dirs is not None else _default_win_shortcut_dirs()
    old_list = [os.path.abspath(x) for x in (old_roots or []) if x]
    if not dirs:
        return {"ok": True, "platform": "windows", "updated": [], "unchanged": [], "errors": [],
                "msg": "未找到可扫描的桌面或开始菜单目录"}

    env = dict(os.environ)
    env["AP_NEW_ROOT"] = new_root
    env["AP_SCAN_DIRS"] = os.pathsep.join(dirs)
    env["AP_OLD_ROOTS"] = os.pathsep.join(old_list)
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _build_win_shortcut_ps_script()]

    try:
        if runner is not None:
            r = runner(cmd, env=env)
        else:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                               env=env, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "PowerShell 执行失败").strip()[:160]
            return {"ok": False, "platform": "windows", "updated": [], "unchanged": [],
                    "errors": [err], "msg": "刷新快捷方式失败：%s" % err}
        raw = (r.stdout or "").strip()
        parsed = json.loads(raw) if raw else {}
        upd = parsed.get("updated") or []
        if isinstance(upd, dict):
            upd = [upd]
        unc = parsed.get("unchanged") or []
        if isinstance(unc, str):
            unc = [unc]
        errs = parsed.get("errors") or []
        if isinstance(errs, str):
            errs = [errs]
        return {
            "ok": True,
            "platform": "windows",
            "updated": upd,
            "unchanged": unc,
            "errors": errs,
            "msg": ("已同步更新 %d 个快捷方式" % len(upd)) if upd else "桌面和开始菜单快捷方式均已是最新",
        }
    except Exception as e:
        return {"ok": False, "platform": "windows", "updated": [], "unchanged": [],
                "errors": [str(e)], "msg": "刷新快捷方式异常：%s" % e}


def _resolve_mac_alias(path):
    """检测并读取 macOS Finder 替身（Alias）指向的原路径；非替身或失败返回空串。"""
    if not sysplat.IS_MAC or os.path.islink(path):
        return ""
    try:
        script = (
            'on run argv\n'
            '  set p to POSIX file (item 1 of argv)\n'
            '  tell application "Finder"\n'
            '    if class of item p is alias file then\n'
            '      return POSIX path of (original item of item p as alias)\n'
            '    end if\n'
            '  end tell\n'
            '  return ""\n'
            'end run'
        )
        r = subprocess.run(["osascript", "-e", script, path],
                           capture_output=True, text=True, timeout=4,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0:
            return (r.stdout or "").strip()
    except Exception:
        pass
    return ""


def _replace_symlink(link_path, new_target):
    tmp = link_path + ".ap-link.%d" % os.getpid()
    try:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        os.symlink(new_target, tmp)
        os.replace(tmp, link_path)
    finally:
        if os.path.lexists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def sync_macos_links(new_root, old_roots=None, scan_dirs=None, app_dst="/Applications/挂机助手.app",
                     check_alias=True):
    """macOS：扫描桌面/常用位置的 .command 或 .app 软链与替身，将旧指向同步更新到新版。"""
    new_root = os.path.abspath(new_root)
    old_norm = [os.path.abspath(x) for x in (old_roots or []) if x]
    if scan_dirs is None:
        home = os.path.expanduser("~")
        scan_dirs = [d for d in (os.path.join(home, "Desktop"), home) if os.path.isdir(d)]

    updated, unchanged, errors = [], [], []
    new_root_real = os.path.realpath(new_root)

    for d in scan_dirs:
        if not os.path.isdir(d):
            continue
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        for name in entries:
            full = os.path.join(d, name)
            is_link = os.path.islink(full)
            old_target = ""
            kind = "symlink"
            if is_link:
                try:
                    raw_t = os.readlink(full)
                    old_target = raw_t if os.path.isabs(raw_t) else os.path.normpath(os.path.join(d, raw_t))
                except OSError:
                    continue
            elif check_alias and sysplat.IS_MAC and _BRAND_PAT.search(name):
                old_target = _resolve_mac_alias(full)
                kind = "alias"
                if not old_target:
                    continue
            else:
                continue

            leaf = os.path.basename(old_target.rstrip("/"))
            if leaf not in MAC_LINK_TARGETS:
                continue
            matched = any(old_target.startswith(o.rstrip("/") + "/") or os.path.normpath(old_target) == o
                          for o in old_norm)
            if not matched and not (_BRAND_PAT.search(old_target) or _BRAND_PAT.search(name)):
                continue

            if leaf.endswith(".app"):
                cand = new_root if new_root.endswith(".app") else app_dst
                if not os.path.isdir(cand):
                    continue
                new_target = cand
            else:
                cand = os.path.join(new_root, leaf)
                if not os.path.isfile(cand):
                    compat = {
                        "一键刷课.command": "开始刷课.command",
                        "一键退出.command": "结束刷课.command",
                    }.get(leaf)
                    if compat:
                        cand = os.path.join(new_root, compat)
                if not os.path.isfile(cand):
                    continue
                new_target = cand

            if os.path.realpath(old_target) == os.path.realpath(new_target):
                unchanged.append(full)
                continue
            # 防止把指向当前安装目录内部的有效链接误改
            if os.path.realpath(os.path.dirname(full)) == new_root_real:
                continue
            try:
                if kind == "symlink":
                    _replace_symlink(full, new_target)
                else:
                    # Finder 替身：移到废纸篓后在原位建指向新版的替身/软链
                    import cleanup as _cl
                    _cl.move_to_trash(full)
                    os.symlink(new_target, full)
                updated.append({"link": full, "kind": kind, "old_target": old_target, "new_target": new_target})
            except Exception as e:
                errors.append("%s: %s" % (full, e))

    return {
        "ok": True,
        "platform": "macos",
        "updated": updated,
        "unchanged": unchanged,
        "errors": errors,
        "msg": ("已同步更新 %d 个桌面/快捷入口" % len(updated)) if updated else "桌面启动器与关闭器指向均已是最新",
    }


def sync_shortcuts(new_root=None, old_roots=None, scan_dirs=None, runner=None):
    """按当前系统同步桌面/开始菜单中的启动器与关闭器快捷方式。"""
    info = detect_install_info(install_root=new_root)
    target_root = info["install_root"]
    if sysplat.IS_WIN:
        return sync_windows_shortcuts(target_root, old_roots=old_roots, scan_dirs=scan_dirs, runner=runner)
    return sync_macos_links(target_root, old_roots=old_roots, scan_dirs=scan_dirs,
                            app_dst=info.get("app_bundle") or "/Applications/挂机助手.app")


# ---------- 独立原地升级脚本生成 ----------
def _sh_q(s):
    return "'" + str(s).replace("'", "'\"'\"'") + "'"


def _ps_q(s):
    return "'" + str(s).replace("'", "''") + "'"


def generate_upgrade_script(stage_root, install_root, current_pid, current_version="",
                            new_version="", platform_name=None, data_files=None,
                            dmg_path="", app_bundle_dst="/Applications/挂机助手.app",
                            script_dir=None, auto_restart=True):
    """生成独立接管的升级脚本（与主进程解耦），返回 (script_path, launch_cmd)。

    核心保障：
      1. 等待旧主进程退出后再动文件，绝不在进程运行时原地裸覆盖；
      2. 旧版 程序/ 与旧版启动器/关闭器全部移入系统回收站/废纸篓（反悔可捞回）；
      3. 绝不触碰系统用户数据目录；便携模式则自动保留 程序/ 里的用户数据文件；
      4. 同步刷新桌面/开始菜单快捷方式或软链，最后自动重启新版。
    """
    plat = (platform_name or ("windows" if sysplat.IS_WIN else "macos")).lower()
    sdir = script_dir or tempfile.mkdtemp(prefix="autoplay-upg-script-")
    os.makedirs(sdir, exist_ok=True)
    preserve_list = list(data_files if data_files is not None else sysplat.LEGACY_DATA_FILES)
    managed_list = list(ROOT_MANAGED_FILES)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ver_tag = (current_version or CURRENT_VERSION or "old").replace("/", "_")

    if plat == "windows":
        ps_path = os.path.join(sdir, "apply_upgrade.ps1")
        bat_path = os.path.join(sdir, "run_upgrade.bat")
        preserve_arr = ",".join(_ps_q(x) for x in preserve_list)
        managed_arr = ",".join(_ps_q(x) for x in managed_list)
        restart_block = ""
        if auto_restart:
            restart_block = (
                "$starter = ''\n"
                "foreach ($cand in @('开始刷课.bat','一键刷课.bat','程序\\挂机助手.exe')) {\n"
                "  $p = Join-Path $installRoot $cand\n"
                "  if (Test-Path $p) { $starter = $p; break }\n"
                "}\n"
                "if ($starter) {\n"
                "  if ($starter.EndsWith('.exe')) {\n"
                "    Start-Process -FilePath $starter -WorkingDirectory (Split-Path -Parent $starter)\n"
                "  } else {\n"
                "    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', \"`\"$starter`\"\" -WorkingDirectory $installRoot\n"
                "  }\n"
                "}\n"
            )
        ps_code = "\n".join([
            "$ErrorActionPreference = 'Stop'",
            "Add-Type -AssemblyName Microsoft.VisualBasic",
            # 关键：先把工作目录挪走。launcher/serve 的 CWD 就是安装目录下的 程序\，
            # 本脚本由它拉起、继承同一个 CWD，而第 3 步要 DeleteDirectory(程序\)
            # —— Windows 不允许删除或移动任何进程的当前目录，必然失败；配合
            # $ErrorActionPreference='Stop' 直接中止脚本，重启块永远跑不到，
            # 用户看到的就是「点了更新、面板消失、没有再起来、版本还是旧的」。
            "$safeCwd = if ($env:TEMP) { $env:TEMP } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { 'C:\\' }",
            "Set-Location -Path $safeCwd",
            "$oldPid = %d" % int(current_pid or 0),
            "$stageRoot = %s" % _ps_q(os.path.abspath(stage_root)),
            "$installRoot = %s" % _ps_q(os.path.abspath(install_root)),
            "$preserveDir = Join-Path %s 'preserve-data'" % _ps_q(os.path.abspath(sdir)),
            "$preserveFiles = @(%s)" % preserve_arr,
            "$managedFiles = @(%s)" % managed_arr,
            "",
            "# 1. 等待旧主进程优雅退出（最多 25 秒）",
            "for ($i = 0; $i -lt 50; $i++) {",
            "  if ($oldPid -le 0 -or -not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { break }",
            "  Start-Sleep -Milliseconds 500",
            "}",
            "Start-Sleep -Milliseconds 600",
            "",
            "# 2. 便携模式保护：先备份原 程序/ 内的用户进度与配置（系统用户数据目录本来就独立不碰）",
            "$oldProg = Join-Path $installRoot '程序'",
            "New-Item -ItemType Directory -Force -Path $preserveDir | Out-Null",
            "foreach ($fn in $preserveFiles) {",
            "  $fp = Join-Path $oldProg $fn",
            "  if (Test-Path $fp) { Copy-Item -Path $fp -Destination (Join-Path $preserveDir $fn) -Force }",
            "}",
            "",
            "# 3. 旧版 程序/ 与旧版启动器/关闭器移入系统回收站（不硬删）",
            "if (Test-Path $oldProg) {",
            "  [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($oldProg, 'OnlyErrorDialogs', 'SendToRecycleBin')",
            "}",
            "foreach ($mf in $managedFiles) {",
            "  $mp = Join-Path $installRoot $mf",
            "  if (Test-Path $mp) {",
            "    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($mp, 'OnlyErrorDialogs', 'SendToRecycleBin')",
            "  }",
            "}",
            "",
            "# 4. 放置新版程序目录与启动器/关闭器到原位",
            "$newProg = Join-Path $stageRoot '程序'",
            "Copy-Item -Path $newProg -Destination $oldProg -Recurse -Force",
            "foreach ($mf in $managedFiles) {",
            "  $srcF = Join-Path $stageRoot $mf",
            "  if (Test-Path $srcF) { Copy-Item -Path $srcF -Destination (Join-Path $installRoot $mf) -Force }",
            "}",
            "$newPy = Join-Path $stageRoot 'python'",
            "$oldPy = Join-Path $installRoot 'python'",
            "if ((Test-Path $newPy) -and (-not (Test-Path $oldPy))) {",
            "  Copy-Item -Path $newPy -Destination $oldPy -Recurse -Force",
            "}",
            "",
            "# 5. 无损还原便携模式用户数据文件",
            "foreach ($fn in $preserveFiles) {",
            "  $bp = Join-Path $preserveDir $fn",
            "  if (Test-Path $bp) { Copy-Item -Path $bp -Destination (Join-Path $oldProg $fn) -Force }",
            "}",
            "",
            "# 6. 同步刷新桌面与开始菜单中的旧版启动器/关闭器 .lnk 快捷方式",
            "try {",
            "  $env:AP_NEW_ROOT = $installRoot",
            "  $env:AP_OLD_ROOTS = $installRoot",
            "  $dirs = @((Join-Path $env:USERPROFILE 'Desktop'), (Join-Path $env:USERPROFILE 'OneDrive\\Desktop'), (Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs')) | Where-Object { $_ -and (Test-Path $_) }",
            "  $env:AP_SCAN_DIRS = ($dirs -join [IO.Path]::PathSeparator)",
            "  " + _build_win_shortcut_ps_script().replace("\n", "\n  "),
            "} catch {}",
            "",
            "# 7. 自动启动新版看板",
            restart_block,
        ])
        with open(ps_path, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(ps_code)
        bat_code = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            # cmd 同样继承父进程的 CWD（= 程序\），先在批处理层就切走，
            # 给下面那个 powershell 留一道双保险（ps1 里也 Set-Location 了）。
            "if defined TEMP cd /d \"%%TEMP%%\"\r\n"
            "powershell -NoProfile -ExecutionPolicy Bypass -File \"%s\"\r\n" % ps_path
        )
        with open(bat_path, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write(bat_code)
        return ps_path, ["cmd", "/c", bat_path]

    # macOS / Unix
    sh_path = os.path.join(sdir, "apply_upgrade.sh")
    trash_default = os.environ.get("AUTOPLAY_TRASH_DIR") or os.path.join(os.path.expanduser("~"), ".Trash")

    if dmg_path:
        # macOS .app 替换模式（覆盖 /Applications/挂机助手.app，保持程序坞 Dock 图标有效）
        app_dst = os.path.abspath(app_bundle_dst or "/Applications/挂机助手.app")
        app_base = os.path.basename(app_dst)
        restart_cmd = ("open -a %s >/dev/null 2>&1 &" % _sh_q(app_dst)) if auto_restart else ""
        sh_code = "\n".join([
            "#!/bin/bash",
            "set -e",
            "OLD_PID=%d" % int(current_pid or 0),
            "DMG_PATH=%s" % _sh_q(os.path.abspath(dmg_path)),
            "APP_DST=%s" % _sh_q(app_dst),
            "TRASH_DIR=%s" % _sh_q(trash_default),
            "MNT_DIR=$(mktemp -d /tmp/autoplay-dmg-XXXXXX)",
            "",
            "for i in $(seq 1 50); do",
            "  if [ \"$OLD_PID\" -le 0 ] || ! kill -0 \"$OLD_PID\" 2>/dev/null; then break; fi",
            "  sleep 0.5",
            "done",
            "sleep 0.5",
            "",
            "hdiutil attach \"$DMG_PATH\" -nobrowse -readonly -mountpoint \"$MNT_DIR\" >/dev/null",
            "NEW_APP=$(find \"$MNT_DIR\" -maxdepth 2 -name '*.app' | head -n 1)",
            "if [ -z \"$NEW_APP\" ]; then",
            "  hdiutil detach \"$MNT_DIR\" -force >/dev/null 2>&1 || true",
            "  exit 1",
            "fi",
            "",
            "mkdir -p \"$TRASH_DIR\"",
            "if [ -d \"$APP_DST\" ]; then",
            "  mv \"$APP_DST\" \"$TRASH_DIR/%s-旧版-v%s-%s-$$\"" % (app_base, ver_tag, stamp),
            "fi",
            "ditto \"$NEW_APP\" \"$APP_DST\"",
            "xattr -dr com.apple.quarantine \"$APP_DST\" >/dev/null 2>&1 || true",
            "hdiutil detach \"$MNT_DIR\" >/dev/null 2>&1 || true",
            "rmdir \"$MNT_DIR\" >/dev/null 2>&1 || true",
            "# 同步桌面指向旧 .app 的软链",
            "%s -c %s \"$APP_DST\" >/dev/null 2>&1 || true" % (
                _sh_q(sys.executable or "python3"),
                _sh_q("import os, sys; home=os.path.expanduser('~'); "
                      "d=os.path.join(home,'Desktop'); app=sys.argv[1]; "
                      "os.path.isdir(d) and [os.replace(os.path.join(d,'.ap-tmp-'+n), os.path.join(d,n)) "
                      "for n in os.listdir(d) if os.path.islink(os.path.join(d,n)) and os.path.basename(os.readlink(os.path.join(d,n)).rstrip('/'))=='挂机助手.app' "
                      "and (not os.symlink(app, os.path.join(d,'.ap-tmp-'+n)))]"),
            ),
            "",
            restart_cmd,
        ])
    else:
        # macOS / Unix 绿色目录安全原地替换模式
        preserve_str = " ".join(_sh_q(x) for x in preserve_list)
        managed_str = " ".join(_sh_q(x) for x in managed_list)
        py_bin = sys.executable or "python3"
        restart_cmd = (
            "chmod +x \"$INSTALL_ROOT/开始刷课.command\" \"$INSTALL_ROOT/结束刷课.command\" "
            "\"$INSTALL_ROOT/一键刷课.command\" \"$INSTALL_ROOT/一键退出.command\" 2>/dev/null || true\n"
            "if [ -f \"$INSTALL_ROOT/程序/launcher.py\" ]; then\n"
            "  nohup %s \"$INSTALL_ROOT/程序/launcher.py\" >/dev/null 2>&1 &\n"
            "fi" % _sh_q(py_bin)
        ) if auto_restart else ""
        sh_code = "\n".join([
            "#!/bin/bash",
            "set -e",
            "OLD_PID=%d" % int(current_pid or 0),
            "STAGE_ROOT=%s" % _sh_q(os.path.abspath(stage_root)),
            "INSTALL_ROOT=%s" % _sh_q(os.path.abspath(install_root)),
            "TRASH_DIR=%s" % _sh_q(trash_default),
            # 目录名必须唯一：只带「秒级时间戳」时，同一秒内跑两次（回滚后立刻重试）
            # 会撞名，第二次的 mv 目标已存在 → 旧版被搬进 TRASH_GROUP/程序/程序 里嵌套，
            # 回滚也跟着错位。带上脚本自己的 PID。
            "TRASH_GROUP=\"$TRASH_DIR/挂机助手-旧版-v%s-%s-$$\"" % (ver_tag, stamp),
            "PRESERVE_DIR=%s" % _sh_q(os.path.join(os.path.abspath(sdir), "preserve-data")),
            "",
            # 回滚保护：脚本是「先 mv 旧版 → 再 cp 新版」，set -e 下 cp 一旦失败
            # （磁盘满/权限/被杀软占用）就整体中止，安装目录只剩根启动器、程序/ 没了，
            # 也不会重启。ERR trap 负责把已移进废纸篓组的旧版搬回原位。
            "ROLLBACK_DONE=0",
            "rollback() {",
            "  if [ \"$ROLLBACK_DONE\" = \"1\" ]; then return 0; fi",
            "  ROLLBACK_DONE=1",
            "  set +e",
            "  echo '升级失败，正在回滚旧版…' >&2",
            "  if [ -e \"$INSTALL_ROOT/.程序-new\" ]; then",
            "    mv \"$INSTALL_ROOT/.程序-new\" \"$TRASH_GROUP/程序-未完成-$(date +%s)\" 2>/dev/null || true",
            "  fi",
            "  if [ -d \"$TRASH_GROUP/程序\" ] && [ ! -e \"$INSTALL_ROOT/程序\" ]; then",
            "    mv \"$TRASH_GROUP/程序\" \"$INSTALL_ROOT/程序\"",
            "  fi",
            "  for _mf in %s; do" % managed_str,
            "    if [ -e \"$TRASH_GROUP/$_mf\" ] && [ ! -e \"$INSTALL_ROOT/$_mf\" ]; then",
            "      mv \"$TRASH_GROUP/$_mf\" \"$INSTALL_ROOT/$_mf\"",
            "    fi",
            "  done",
            "  echo '已回滚到升级前的版本，请稍后重试或手动下载新版。' >&2",
            "  exit 1",
            "}",
            "trap rollback ERR",
            "",
            "# 1. 等待旧主进程优雅退出（最多 25 秒）",
            "for i in $(seq 1 50); do",
            "  if [ \"$OLD_PID\" -le 0 ] || ! kill -0 \"$OLD_PID\" 2>/dev/null; then break; fi",
            "  sleep 0.5",
            "done",
            "sleep 0.4",
            "",
            "# 2. 便携模式保护：备份原 程序/ 内用户数据（系统应用数据目录本来独立不碰）",
            "mkdir -p \"$PRESERVE_DIR\"",
            "for fn in %s; do" % preserve_str,
            "  if [ -f \"$INSTALL_ROOT/程序/$fn\" ]; then",
            "    cp -p \"$INSTALL_ROOT/程序/$fn\" \"$PRESERVE_DIR/$fn\"",
            "  fi",
            "done",
            "",
            "# 3. 旧版 程序/ 与根目录启动器/关闭器整体移入废纸篓（绝不硬删）",
            "mkdir -p \"$TRASH_GROUP\"",
            "if [ -d \"$INSTALL_ROOT/程序\" ]; then",
            "  mv \"$INSTALL_ROOT/程序\" \"$TRASH_GROUP/程序\"",
            "fi",
            "for mf in %s; do" % managed_str,
            "  if [ -e \"$INSTALL_ROOT/$mf\" ]; then",
            "    mv \"$INSTALL_ROOT/$mf\" \"$TRASH_GROUP/$mf\"",
            "  fi",
            "done",
            "",
            "# 4. 放置新版：先整体复制到 .程序-new，自检关键文件后再改名到原位。",
            "#    直接 cp -R 到 程序/ 的话，中途失败会留下半个目录，且旧版已在废纸篓组里，",
            "#    程序就彻底起不来了。",
            "NEW_TMP=\"$INSTALL_ROOT/.程序-new\"",
            "# 只清理本脚本自己上一轮失败残留下来的临时目录，不碰任何用户数据",
            "[ -e \"$NEW_TMP\" ] && mv \"$NEW_TMP\" \"$TRASH_GROUP/程序-未完成-$(date +%s)\" 2>/dev/null || true",
            "cp -R \"$STAGE_ROOT/程序\" \"$NEW_TMP\"",
            "if [ ! -f \"$NEW_TMP/launcher.py\" ] || [ ! -f \"$NEW_TMP/version.py\" ]; then",
            "  echo '新版程序复制不完整（缺少 launcher.py / version.py）' >&2",
            "  false",
            "fi",
            "mv \"$NEW_TMP\" \"$INSTALL_ROOT/程序\"",
            "for mf in %s; do" % managed_str,
            "  if [ -e \"$STAGE_ROOT/$mf\" ]; then",
            "    cp -p \"$STAGE_ROOT/$mf\" \"$INSTALL_ROOT/$mf\"",
            "  fi",
            "done",
            "chmod +x \"$INSTALL_ROOT/开始刷课.command\" \"$INSTALL_ROOT/结束刷课.command\" "
            "\"$INSTALL_ROOT/一键刷课.command\" \"$INSTALL_ROOT/一键退出.command\" 2>/dev/null || true",
            "",
            "# 5. 无损还原便携模式用户数据文件",
            "for fn in %s; do" % preserve_str,
            "  if [ -f \"$PRESERVE_DIR/$fn\" ]; then",
            "    cp -p \"$PRESERVE_DIR/$fn\" \"$INSTALL_ROOT/程序/$fn\"",
            "  fi",
            "done",
            "",
            "# 6. 同步刷新桌面软链指向",
            "%s -c %s \"$INSTALL_ROOT\" >/dev/null 2>&1 || true" % (
                _sh_q(py_bin),
                _sh_q("import sys; sys.path.insert(0, sys.argv[1]+'/程序'); import updater; updater.sync_macos_links(sys.argv[1])"),
            ),
            "",
            "# 7. 自动启动新版看板",
            restart_cmd,
        ])

    with open(sh_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(sh_code)
    try:
        os.chmod(sh_path, os.stat(sh_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return sh_path, ["/bin/bash", sh_path]


def _spawn_detached(cmd):
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sysplat.IS_WIN:
        # 升级后重启同样不许弹黑框：DETACHED_PROCESS 会让 Windows 给控制台程序
        # 新分配可见窗口，用 CREATE_NO_WINDOW（2026-12-11 修）。
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        kw["creationflags"] = flags
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


def start_inplace_upgrade(download_url="", asset_name="", target_version="",
                          install_root=None, on_before_exit=None,
                          downloader=None, spawner=None, allow_git_repo=False,
                          run_sync=False):
    """启动安全原地升级：下载 -> 校验完整性 -> 备好独立升级脚本 -> 优雅退出并自动替换重启。"""
    info = detect_install_info(install_root=install_root)
    if info["mode"] == "git_repo" and not allow_git_repo:
        return {"ok": False, "msg": info["reason"], "mode": "git_repo"}

    url = str(download_url or "").strip()
    aname = str(asset_name or "").strip()
    tver = str(target_version or "").strip()

    if not url:
        chk = check_update(force=False)
        if not chk.get("ok"):
            return {"ok": False, "msg": chk.get("msg") or "无法获取新版下载地址"}
        if not chk.get("has_update"):
            return {"ok": False, "msg": "当前已是最新版 v%s，无需更新" % CURRENT_VERSION}
        url = chk.get("download_url") or ""
        aname = aname or chk.get("asset_name") or ""
        tver = tver or chk.get("latest") or ""

    if not url.startswith(("http://", "https://")):
        return {"ok": False, "msg": "没有找到有效的安装包直链，请点「下载新版」手动下载"}

    low_name = (aname or url.split("?", 1)[0]).lower()
    is_dmg = low_name.endswith(".dmg")
    is_zip = low_name.endswith(".zip")
    if not (is_zip or is_dmg):
        return {"ok": False, "msg": "当前直链不是 zip/dmg 安装包（%s），请点「下载新版」手动获取" % (aname or "网页链接")}
    if is_dmg and not sysplat.IS_MAC:
        return {"ok": False, "msg": "当前系统不是 macOS，无法使用 .dmg 包原地升级"}

    with _UPGRADE_LOCK:
        if _UPGRADE_STATE["phase"] in ("downloading", "verifying", "staging", "restarting"):
            return {"ok": False, "msg": "升级正在进行中，请稍候…", "state": dict(_UPGRADE_STATE)}
        _UPGRADE_STATE.update(
            phase="downloading", progress=5, msg="正在下载新版安装包…",
            error="", target_version=tver, asset_name=aname or os.path.basename(low_name),
            started_at=time.time(),
        )

    def _worker():
        work_dir = tempfile.mkdtemp(prefix="autoplay-upgrade-")
        try:
            ext = ".dmg" if is_dmg else ".zip"
            pkg_path = os.path.join(work_dir, safe_pkg_name(aname, ext))
            dl_fn = downloader or download_file

            dl_start_ts = [time.monotonic()]
            cur_route_label = [""]

            def _fmt_speed(bps):
                if bps >= 1024 * 1024:
                    return "%.2f MB/s" % (bps / (1024 * 1024.0))
                if bps >= 1024:
                    return "%.0f KB/s" % (bps / 1024.0)
                return "%d B/s" % int(max(0, bps))

            def _on_prog(written, total, pct):
                p = 5 + int(pct * 0.65)
                dt = max(0.2, time.monotonic() - dl_start_ts[0])
                spd = _fmt_speed(written / dt)
                tag = ("（%s）" % cur_route_label[0]) if cur_route_label[0] else ""
                if total > 0:
                    mb_w = written / (1024 * 1024.0)
                    mb_t = total / (1024 * 1024.0)
                    msg = "正在下载新版%s… %.1f / %.1f MB (%d%%) · %s" % (tag, mb_w, mb_t, pct, spd)
                else:
                    msg = "正在下载新版%s… %.1f MB · %s" % (tag, written / (1024 * 1024.0), spd)
                _set_upgrade_state(phase="downloading", progress=p, msg=msg)

            # 构建候选下载线路并自动并发竞速（用户镜像 + 备用镜像 + 直连 GitHub）
            probe_map = {}
            dl_candidates = [url]
            if downloader is None:
                conf = load_conf()
                direct_u = _strip_mirror(url, conf.get("mirror") or "")
                raw_cands = [url]
                if direct_u.startswith("https://github.com/"):
                    for mir in BACKUP_MIRRORS:
                        mu = _apply_mirror(direct_u, mir)
                        if mu not in raw_cands:
                            raw_cands.append(mu)
                    if direct_u not in raw_cands:
                        raw_cands.append(direct_u)
                elif direct_u != url and direct_u.startswith(("http://", "https://")):
                    raw_cands.append(direct_u)
                _set_upgrade_state(phase="downloading", progress=5, msg="正在测速选择最快的下载线路…")
                raced = _race_download_urls(raw_cands, timeout=6)
                dl_candidates = [r["url"] for r in raced] if raced else raw_cands
                for r in raced:
                    probe_map[r["url"]] = r

            last_dl_err = None
            for idx, cand_url in enumerate(dl_candidates):
                dl_start_ts[0] = time.monotonic()
                cur_route_label[0] = "直连" if cand_url.startswith("https://github.com/") else "加速线路"
                if idx > 0:
                    _set_upgrade_state(phase="downloading", progress=6, msg="当前线路下载失败，正在切换备用线路重试…")
                try:
                    if downloader is None:
                        download_file(cand_url, pkg_path, progress_cb=_on_prog,
                                      workers=4, probe_info=probe_map.get(cand_url))
                    else:
                        dl_fn(cand_url, pkg_path, progress_cb=_on_prog)
                    last_dl_err = None
                    break
                except Exception as dl_err:
                    last_dl_err = dl_err
                    try:
                        if os.path.isfile(pkg_path):
                            os.remove(pkg_path)
                    except OSError:
                        pass
            if last_dl_err is not None:
                raise last_dl_err

            # 下载包哈希校验（走 GitHub 原始域名，不经加速镜像）。
            # 没有校验文件不阻断升级，但要标出来，面板上能看到"未校验"。
            hash_state, hash_msg = "absent", ""
            try:
                sums, sums_note = fetch_sha256sums(repo=_repo_of_conf(), tag=tver)
                if sums:
                    hash_state, hash_msg = verify_file_sha256(
                        pkg_path, sums, aname or os.path.basename(pkg_path))
                    if hash_state == "mismatch":
                        raise ValueError(
                            "安装包 SHA256 与发布页不一致（%s），可能被中间代理篡改，已停止升级"
                            % hash_msg)
                    _set_upgrade_state(msg="安装包 SHA256 校验通过")
                else:
                    hash_msg = sums_note
            except ValueError:
                raise
            except Exception as e:
                hash_state, hash_msg = "absent", str(e)[:120]

            _set_upgrade_state(phase="verifying", progress=75,
                               msg="正在校验安装包完整性与内容…",
                               hash_state=hash_state, hash_msg=hash_msg)

            if is_dmg:
                verify_dmg_package(pkg_path)
                stage_root = work_dir
                dmg_arg = pkg_path
            else:
                extract_dir = os.path.join(work_dir, "extracted")
                vr = verify_zip_package(pkg_path, extract_dir)
                stage_root = vr["payload_root"]
                dmg_arg = ""
                if vr.get("version"):
                    _set_upgrade_state(target_version=vr["version"])

            _set_upgrade_state(phase="staging", progress=90, msg="校验通过！正在准备独立升级脚本…")
            script_path, launch_cmd = generate_upgrade_script(
                stage_root=stage_root,
                install_root=info["install_root"],
                current_pid=os.getpid(),
                current_version=CURRENT_VERSION,
                new_version=tver,
                dmg_path=dmg_arg,
                app_bundle_dst=info.get("app_bundle") or "/Applications/挂机助手.app",
                script_dir=os.path.join(work_dir, "runner"),
            )
            _set_upgrade_state(
                phase="restarting",
                progress=100,
                msg="旧版将安全移入回收站，正在保存进度并重启到新版…",
            )
            spawn_fn = spawner or _spawn_detached
            spawn_fn(launch_cmd)
            if on_before_exit:
                time.sleep(0.35)
                on_before_exit()
            return {"ok": True, "script_path": script_path, "launch_cmd": launch_cmd,
                    "hash_state": hash_state, "hash_msg": hash_msg}
        except Exception as e:
            err = str(e)[:200]
            _set_upgrade_state(phase="error", msg="升级未执行：%s" % err, error=err)
            return {"ok": False, "msg": err}

    if run_sync:
        return _worker()
    threading.Thread(target=_worker, daemon=True, name="inplace-upgrade").start()
    return {"ok": True, "msg": "已开始下载新版安装包，完成后将自动保存进度、把旧版移入回收站并重启新版"}
