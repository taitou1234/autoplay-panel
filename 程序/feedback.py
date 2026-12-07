#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用户问题反馈通道（Webhook 直推 + 脱敏诊断包兜底）。

设计原则：
  1. 绝不硬编码私人 Webhook 密钥；按优先级 读取：环境变量 > 用户数据目录 feedback.json > 未配置。
  2. 兼容多种常见接收端：
     - 飞书自定义机器人（open.feishu.cn/open-apis/bot/v2/hook/...，支持可选签名密钥）
     - 飞书多维表格 / AnyCross 自动化 Webhook（扁平 JSON 字段，便于直接落表）
     - 企业微信群机器人（qyapi.weixin.qq.com/cgi-bin/webhook/send?...）
     - 钉钉机器人 / 通用 JSON Webhook
  3. 严格脱敏：任何运行摘要、日志片段和前端报错发出前，自动过滤 Cookie、密码、
     Token、SendKey、Webhook 密钥、用户家目录姓名等敏感信息。
  4. 无网络或未配置 Webhook 时，依然可以一键生成脱敏诊断摘要文本或导出 .txt 发给开发者。
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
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

CONF_PATH = os.path.join(sysplat.app_dir(), "feedback.json")
CATEGORIES = ("刷课异常", "讨论问题", "答题问题", "作业成绩", "建议反馈")
WEBHOOK_TYPES = ("auto", "feishu", "feishu_bitable", "wecom", "dingtalk", "generic")
DEFAULT_TIMEOUT = 10
SEND_COOLDOWN_SEC = 10.0
SEND_HOURLY_LIMIT = 20
_SEND_LOCK = threading.Lock()
_SEND_TIMES = []


def reset_rate_limit():
    """清空内存发送频率记录（用于单元测试）。"""
    with _SEND_LOCK:
        _SEND_TIMES.clear()


# ---------- 敏感信息脱敏 ----------
_SECRET_RULES = (
    # HTTP Authorization / Bearer / Basic
    (re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s\"',;]+"), r"\1[已脱敏]"),
    # Cookie / Set-Cookie 整段值
    (re.compile(r"(?i)((?:set-)?cookie\s*[:=]\s*)[^\r\n]+"), r"\1[已脱敏]"),
    # 学习通/常见会话 Cookie 键值
    (re.compile(r"(?i)\b(JSESSIONID|DSSTASH_LOG|vc3|uf|_d|fid|UID|SESSION|PHPSESSID|token|access_token|refresh_token|auth_token|id_token|csrf_token|xsrf_token|sessionid)\s*=\s*[^\s;&\"',}]+"), r"\1=[已脱敏]"),
    # JSON/配置里的密钥字段（password / passwd / pwd / secret / sendkey / pushkey / api_key / device_key / token / webhook / cookie）
    (re.compile(r'(?i)(["\']?(?:password|passwd|pwd|secret|sign_secret|sendkey|pushkey|api_?key|device_?key|access_?token|token|cookie|cookies|auth)["\']?\s*[:=]\s*["\']?)([^"\'\s,;\r\n}]+)(["\']?)'), r"\1[已脱敏]\3"),
    # 中文“密码: xxx”
    (re.compile(r"(密码\s*[:：=]\s*)[^\s,，;；\r\n]+"), r"\1[已脱敏]"),
    # 常见 Webhook / 推送链接中的密钥片段
    (re.compile(r"(https?://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=)[^\s&\"']+"), r"\1[已脱敏]"),
    (re.compile(r"(https?://open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/)[^\s/?&\"']+"), r"\1[已脱敏]"),
    (re.compile(r"(https?://(?:www\.|open\.)?(?:feishu\.cn|larksuite\.com)/(?:base/automation/webhook|anycross/trigger/callback)/)[^\s?&\"']+"), r"\1[已脱敏]"),
    (re.compile(r"(https?://oapi\.dingtalk\.com/robot/send\?access_token=)[^\s&\"']+"), r"\1[已脱敏]"),
    (re.compile(r"(https?://api\.day\.app/)[^/\s\"']+(/?)"), r"\1[已脱敏]\2"),
    (re.compile(r"(https?://sctapi\.ftqq\.com/|https?://\d+\.push\.ft07\.com/send/)[^\s./\"']+"), r"\1[已脱敏]"),
    # Server酱 SendKey (SCTxxxx / sctp123txxx)
    (re.compile(r"\bSCT[a-zA-Z0-9]{8,}\b"), "[已脱敏SendKey]"),
    (re.compile(r"\bsctp\d+t[a-zA-Z0-9]{6,}\b", re.I), "[已脱敏SendKey]"),
    # JWT 令牌（三段 base64url）
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "[已脱敏JWT]"),
    # 本机用户家目录里的用户名（macOS / Linux / Windows 反斜杠与正斜杠）
    (re.compile(r"/Users/[^/\s\"']+"), "/Users/[用户]"),
    (re.compile(r"/home/[^/\s\"']+"), "/home/[用户]"),
    (re.compile(r"(?i)([A-Z]:[/\\]Users[/\\])[^/\\\s\"']+"), r"\1[用户]"),
    # URL query 里的敏感参数
    (re.compile(r"(?i)([?&](?:key|token|secret|password|pwd|access_token|sendkey|pushkey|enc|cookie|sign|signature|auth|session)=)[^&\s\"']+"), r"\1[已脱敏]"),
)


def sanitize_text(text):
    """对任意文本执行严格脱敏，过滤 Cookie、密码、推送密钥、Token 和用户路径名。"""
    s = str(text or "")
    if not s:
        return ""
    for pat, repl in _SECRET_RULES:
        s = pat.sub(repl, s)
    return s


def mask_webhook(url):
    """给界面回显用的脱敏 Webhook 文本（保留域名和前后几位，遮住密钥段）。"""
    u = str(url or "").strip()
    if not u:
        return ""
    masked = sanitize_text(u)
    if masked != u:
        return masked
    if len(u) <= 28:
        return u[:10] + "…"
    return u[:20] + "…" + u[-6:]


# ---------- 配置读写 ----------
def _conf_path():
    return os.path.join(sysplat.app_dir(), "feedback.json")


def load_conf():
    """读取反馈通道配置：环境变量 > feedback.json > 未配置。"""
    d = {
        "webhook": "",
        "webhook_type": "auto",
        "sign_secret": "",
        "from_env": False,
        "updated": "",
    }
    path = _conf_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh) or {}
        if isinstance(raw, dict):
            if isinstance(raw.get("webhook"), str):
                d["webhook"] = raw["webhook"].strip()
            if raw.get("webhook_type") in WEBHOOK_TYPES:
                d["webhook_type"] = raw["webhook_type"]
            if isinstance(raw.get("sign_secret"), str):
                d["sign_secret"] = raw["sign_secret"].strip()
            if isinstance(raw.get("updated"), str):
                d["updated"] = raw["updated"].strip()
    except Exception:
        pass

    env_hook = (os.environ.get("AUTOPLAY_FEEDBACK_WEBHOOK") or "").strip()
    env_type = (os.environ.get("AUTOPLAY_FEEDBACK_TYPE") or "").strip().lower()
    env_sec = (os.environ.get("AUTOPLAY_FEEDBACK_SECRET") or "").strip()
    if env_hook:
        d["webhook"] = env_hook
        d["from_env"] = True
    if env_type in WEBHOOK_TYPES:
        d["webhook_type"] = env_type
    if env_sec:
        d["sign_secret"] = env_sec
    return d


def _is_public_ip(ip_str):
    """判断单个 IP 是否为合法公网地址（自动解包 IPv4-mapped IPv6 如 ::ffff:127.0.0.1）。"""
    try:
        addr = ipaddress.ip_address(str(ip_str).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if (addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_multicast or addr.is_reserved or addr.is_unspecified):
        return False
    return bool(addr.is_global)


def validate_webhook_url(url, resolve_dns=False):
    """严格校验 Webhook URL，防止 SSRF 访问本机、内网或保留地址。"""
    u = str(url or "").strip()
    if not u:
        return False, "Webhook 地址不能为空"
    try:
        parsed = urllib.parse.urlparse(u)
    except Exception:
        return False, "Webhook 地址格式无效"
    if parsed.scheme not in ("http", "https"):
        return False, "Webhook 地址必须以 http:// 或 https:// 开头"
    if parsed.username or parsed.password:
        return False, "Webhook 地址不允许包含账号或密码凭据"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Webhook 地址缺少有效域名"
    try:
        port = parsed.port
    except ValueError:
        return False, "Webhook 端口号无效"
    if port is not None and not (1 <= port <= 65535):
        return False, "Webhook 端口号超出合法范围"

    if host in ("localhost", "localhost.localdomain") or host.endswith((".localhost", ".local", ".internal")):
        return False, "出于安全保护，禁止向本机或内网域名发送反馈"

    # 若 host 本身就是字面量 IP，直接拦截一切非公网地址
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        if not _is_public_ip(host):
            return False, "出于安全保护，禁止向本机或内网 IP 发送反馈"
        return True, ""
    except ValueError:
        pass

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except Exception as e:
            return False, "Webhook 域名解析失败: %s" % sanitize_text(str(e))[:80]
        if not infos:
            return False, "Webhook 域名未解析到有效 IP"
        for info in infos:
            ip_val = info[4][0]
            if not _is_public_ip(ip_val):
                return False, "出于安全保护，禁止向解析为内网或本机 IP 的地址发送反馈"
    return True, ""


def _read_local_conf_file():
    """仅读取本地 feedback.json（不含环境变量覆盖），用于增量保存时保留未修改的密钥。"""
    d = {"webhook": "", "webhook_type": "auto", "sign_secret": "", "updated": ""}
    path = _conf_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh) or {}
        if isinstance(raw, dict):
            if isinstance(raw.get("webhook"), str):
                d["webhook"] = raw["webhook"].strip()
            if raw.get("webhook_type") in WEBHOOK_TYPES:
                d["webhook_type"] = raw["webhook_type"]
            if isinstance(raw.get("sign_secret"), str):
                d["sign_secret"] = raw["sign_secret"].strip()
            if isinstance(raw.get("updated"), str):
                d["updated"] = raw["updated"].strip()
    except Exception:
        pass
    return d


def save_conf(webhook="", webhook_type="auto", sign_secret="", clear_webhook=False, clear_secret=False):
    """原子保存反馈 Webhook 配置到用户数据目录 feedback.json。

    安全与防误清空约定：
      - webhook 留空且 clear_webhook=False 时，保留原已保存的 webhook；
      - sign_secret 留空且 clear_secret=False 时，保留原已保存的签名密钥；
      - 写盘后在 Unix 系统设为 0600（仅当前用户可读）。
    """
    prev = _read_local_conf_file()
    raw_hook = str(webhook or "").strip()
    if clear_webhook:
        final_hook = ""
    elif raw_hook:
        ok_u, err_u = validate_webhook_url(raw_hook, resolve_dns=False)
        if not ok_u:
            return False, {"msg": err_u}
        final_hook = raw_hook
    else:
        final_hook = prev.get("webhook", "")

    wtype = str(webhook_type or "auto").strip().lower()
    if wtype not in WEBHOOK_TYPES:
        wtype = "auto"

    raw_sec = str(sign_secret or "").strip()
    if clear_secret or (clear_webhook and not raw_sec):
        final_sec = ""
    elif raw_sec:
        final_sec = raw_sec
    else:
        final_sec = prev.get("sign_secret", "")

    data = {
        "webhook": final_hook,
        "webhook_type": wtype,
        "sign_secret": final_sec,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    path = _conf_path()
    tmp = path + ".%d.tmp" % os.getpid()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        if not sysplat.IS_WIN:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        sysplat.replace_retry(tmp, path)
        return True, data
    except Exception as e:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False, {"msg": "写盘失败: %s" % e}


def public_conf():
    """给前端展示用的配置摘要（绝不向 GET 接口回显明文 Webhook 或签名密钥）。"""
    c = load_conf()
    hook = c.get("webhook") or ""
    from_env = bool(c.get("from_env"))
    return {
        "configured": bool(hook),
        "from_env": from_env,
        "webhook": "",
        "webhook_masked": mask_webhook(hook),
        "webhook_type": c.get("webhook_type") or "auto",
        "detected_type": detect_webhook_type(hook, c.get("webhook_type") or "auto"),
        "has_secret": bool(c.get("sign_secret")),
        "updated": c.get("updated") or "",
    }


def detect_webhook_type(url, hint="auto"):
    """识别 Webhook 类型：feishu / feishu_bitable / wecom / dingtalk / generic。"""
    h = str(hint or "auto").strip().lower()
    if h in WEBHOOK_TYPES and h != "auto":
        return h
    u = str(url or "").strip().lower()
    if not u:
        return "generic"
    if "qyapi.weixin.qq.com/cgi-bin/webhook/send" in u:
        return "wecom"
    if "feishu.cn/base/automation/webhook" in u or "larksuite.com/base/automation/webhook" in u or "/anycross/trigger/" in u:
        return "feishu_bitable"
    if "open.feishu.cn/open-apis/bot/v2/hook" in u or "open.larksuite.com/open-apis/bot/v2/hook" in u:
        return "feishu"
    if "oapi.dingtalk.com/robot/send" in u:
        return "dingtalk"
    return "generic"


# ---------- 脱敏运行摘要收集 ----------
def _tail_lines(path, max_lines=30, max_bytes=32768):
    if not path or not os.path.isfile(path):
        return []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read().decode("utf-8", "replace")
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return lines[-max_lines:]
    except Exception:
        return []


def _pick_key_log_lines(lines, limit=18):
    """优先保留带异常/警告/状态变化的日志行，同时保留末尾若干行上下文。"""
    if not lines:
        return []
    key_pat = re.compile(r"(异常|失败|报错|错误|超时|拦截|卡住|暂停|退出|重连|404|500|Traceback|Error|Exception|WARN|跳|任务点|核验)", re.I)
    picked = []
    tail_keep = lines[-8:]
    for ln in lines[:-8]:
        if key_pat.search(ln):
            picked.append(ln)
    merged = (picked[-max(0, limit - len(tail_keep)):] + tail_keep)[-limit:]
    return [sanitize_text(ln)[:240] for ln in merged]


def _read_status_brief(app_dir):
    out = {}
    p = os.path.join(app_dir, "status.json")
    try:
        with open(p, "r", encoding="utf-8") as fh:
            st = json.load(fh) or {}
        if not isinstance(st, dict):
            return out
        out["platform"] = str(st.get("platform") or st.get("platform_key") or "")
        out["running"] = bool(st.get("running"))
        out["paused"] = bool(st.get("paused"))
        out["connected"] = bool(st.get("connected"))
        out["play_state"] = str(st.get("play_state") or "")
        out["course_name"] = sanitize_text(str(st.get("course_name") or ""))[:60]
        mem = st.get("memory") if isinstance(st.get("memory"), dict) else {}
        out["current_section"] = sanitize_text(str(mem.get("current") or ""))[:60]
        if st.get("reason"):
            out["reason"] = sanitize_text(str(st.get("reason")))[:120]
        if st.get("last_event"):
            out["last_event"] = sanitize_text(str(st.get("last_event")))[:120]
        alert = st.get("alert") if isinstance(st.get("alert"), dict) else {}
        if alert.get("text"):
            out["alert"] = sanitize_text(str(alert.get("text")))[:120]
        fails = st.get("failures") if isinstance(st.get("failures"), dict) else {}
        if fails:
            out["failures_count"] = len(fails)
            out["failures_sample"] = [
                "%s: %s" % (sanitize_text(str(k))[:40], sanitize_text(str(v))[:60])
                for k, v in list(fails.items())[:5]
            ]
    except Exception:
        pass
    return out


def collect_summary(board="", client_errors=None, include_logs=True, app_dir=None):
    """收集脱敏运行摘要，返回包含结构化字段与纯文本 text 的 dict。"""
    ad = app_dir or sysplat.app_dir()
    os_info = "%s %s (%s) · Python %s · %s" % (
        platform.system(),
        platform.release(),
        platform.machine(),
        platform.python_version(),
        "打包版" if getattr(sys, "frozen", False) else "脚本版",
    )
    board_clean = sanitize_text(str(board or "未知")).strip()[:40] or "未知"
    st_brief = _read_status_brief(ad)

    fe_errs = []
    if isinstance(client_errors, list):
        for item in client_errors[-15:]:
            s = sanitize_text(str(item or "")).strip()
            if s:
                fe_errs.append(s[:220])
    elif isinstance(client_errors, str) and client_errors.strip():
        for ln in client_errors.splitlines()[-15:]:
            s = sanitize_text(ln).strip()
            if s:
                fe_errs.append(s[:220])

    log_sections = {}
    if include_logs:
        for fn, lim in (("driver.log", 18), ("launcher.log", 10), ("discuss.log", 10)):
            lines = _pick_key_log_lines(_tail_lines(os.path.join(ad, fn), max_lines=60), limit=lim)
            if lines:
                log_sections[fn] = lines

    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    lines_out = [
        "【挂机助手 · 脱敏运行摘要】",
        "生成时间：%s" % now_str,
        "软件版本：v%s" % CURRENT_VERSION,
        "系统环境：%s" % os_info,
        "当前板块：%s" % board_clean,
    ]
    if st_brief:
        st_parts = []
        if st_brief.get("platform"):
            st_parts.append("平台=%s" % st_brief["platform"])
        st_parts.append("运行=%s" % ("是" if st_brief.get("running") else "否"))
        if st_brief.get("paused"):
            st_parts.append("已暂停")
        if st_brief.get("play_state"):
            st_parts.append("播放=%s" % st_brief["play_state"])
        if st_brief.get("course_name"):
            st_parts.append("课程=%s" % st_brief["course_name"])
        if st_brief.get("current_section"):
            st_parts.append("小节=%s" % st_brief["current_section"])
        lines_out.append("运行状态：" + " | ".join(st_parts))
        if st_brief.get("reason"):
            lines_out.append("状态说明：%s" % st_brief["reason"])
        if st_brief.get("alert"):
            lines_out.append("风控提示：%s" % st_brief["alert"])
        if st_brief.get("failures_sample"):
            lines_out.append("异常小节(%d)：%s" % (
                st_brief.get("failures_count", len(st_brief["failures_sample"])),
                "；".join(st_brief["failures_sample"]),
            ))
    if fe_errs:
        lines_out.append("")
        lines_out.append("--- 前端最近报错/警告 (%d 条) ---" % len(fe_errs))
        for e in fe_errs:
            lines_out.append("  " + e)
    if log_sections:
        for fn, lns in log_sections.items():
            lines_out.append("")
            lines_out.append("--- 后端 %s 尾部关键行 (%d 条) ---" % (fn, len(lns)))
            for ln in lns:
                lines_out.append("  " + ln)

    text = sanitize_text("\n".join(lines_out))
    return {
        "generated_at": now_str,
        "version": CURRENT_VERSION,
        "os": os_info,
        "board": board_clean,
        "status": st_brief,
        "frontend_errors": fe_errs,
        "backend_logs": log_sections,
        "text": text,
    }


def format_feedback_text(category, description, contact="", summary_text=""):
    """把用户输入与脱敏摘要拼成完整可读的诊断反馈文本（用于复制、导出 .txt、推送正文）。"""
    cat = str(category or "建议反馈").strip()
    if cat not in CATEGORIES:
        cat = "建议反馈"
    desc = sanitize_text(str(description or "").strip())
    cont = sanitize_text(str(contact or "").strip())[:100]
    parts = [
        "【挂机助手 · 用户反馈】",
        "问题类型：%s" % cat,
        "反馈时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"),
        "软件版本：v%s" % CURRENT_VERSION,
    ]
    if cont:
        parts.append("联系方式：%s" % cont)
    parts.append("")
    parts.append("问题描述：")
    parts.append(desc or "（未填写）")
    if summary_text:
        parts.append("")
        parts.append(sanitize_text(summary_text))
    return "\n".join(parts)


# ---------- Webhook 构造与发送 ----------
def _feishu_sign(timestamp_str, secret):
    string_to_sign = "%s\n%s" % (timestamp_str, secret)
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _dingtalk_signed_url(url, secret):
    """按钉钉自定义机器人规范在 URL query 上附加 timestamp 与 sign。"""
    if not secret:
        return url
    ts = str(int(time.time() * 1000))
    string_to_sign = "%s\n%s" % (ts, secret)
    hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code).decode("utf-8"))
    sep = "&" if "?" in url else "?"
    return "%s%stimestamp=%s&sign=%s" % (url, sep, ts, sign)


def build_payload(webhook_type, category, description, contact="", summary=None, full_text="", sign_secret=""):
    """按不同 Webhook 类型构造请求体 dict。"""
    summary = summary or {}
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    cat = str(category or "建议反馈").strip()
    desc = sanitize_text(str(description or "").strip())
    cont = sanitize_text(str(contact or "").strip())[:100]
    body_text = full_text or format_feedback_text(cat, desc, cont, summary.get("text", ""))

    if webhook_type == "feishu":
        payload = {
            "msg_type": "text",
            "content": {"text": body_text[:4500]},
        }
        if sign_secret:
            ts = str(int(time.time()))
            payload["timestamp"] = ts
            payload["sign"] = _feishu_sign(ts, sign_secret)
        return payload

    if webhook_type == "feishu_bitable":
        return {
            "app": "挂机助手",
            "category": cat,
            "description": desc[:2000],
            "contact": cont,
            "version": summary.get("version") or CURRENT_VERSION,
            "os": summary.get("os") or ("%s %s" % (platform.system(), platform.release())),
            "board": summary.get("board") or "",
            "summary": sanitize_text(summary.get("text") or "")[:4000],
            "created_at": now_str,
        }

    if webhook_type == "wecom":
        md_lines = [
            "### 挂机助手 · 用户反馈（%s）" % cat,
            "> **版本**：v%s" % (summary.get("version") or CURRENT_VERSION),
            "> **系统**：%s" % (summary.get("os") or platform.system()),
            "> **板块**：%s" % (summary.get("board") or "未知"),
        ]
        if cont:
            md_lines.append("> **联系**：%s" % cont)
        md_lines.append("")
        md_lines.append("**问题描述**：\n%s" % desc[:1500])
        if summary.get("text"):
            md_lines.append("")
            md_lines.append("```\n%s\n```" % sanitize_text(summary["text"])[:2000])
        return {"msgtype": "markdown", "markdown": {"content": "\n".join(md_lines)[:4000]}}

    if webhook_type == "dingtalk":
        return {
            "msgtype": "text",
            "text": {"content": body_text[:4000]},
        }

    # generic JSON Webhook
    return {
        "app": "挂机助手",
        "version": summary.get("version") or CURRENT_VERSION,
        "category": cat,
        "description": desc[:2500],
        "contact": cont,
        "os": summary.get("os") or ("%s %s" % (platform.system(), platform.release())),
        "board": summary.get("board") or "",
        "summary": summary if summary else None,
        "text": body_text[:6000],
        "created_at": now_str,
    }


def _ssl_context():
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


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止跟随 3xx 重定向，防止通过 302 跳转绕过 SSRF 校验访问内网。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "出于安全保护，拒绝 Webhook 重定向（HTTP %s）" % code, headers, fp)


def _http_post_json(url, payload, timeout=DEFAULT_TIMEOUT):
    ok_u, err_u = validate_webhook_url(url, resolve_dns=True)
    if not ok_u:
        raise ValueError(err_u)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "autoplay-panel/%s" % CURRENT_VERSION,
        },
    )
    opener = urllib.request.build_opener(
        _NoRedirectHandler(),
        urllib.request.HTTPSHandler(context=_ssl_context()),
    )
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(4096).decode("utf-8", "replace")
        return resp.status, raw


def _check_provider_resp(webhook_type, status, raw):
    """检查飞书/企微/钉钉返回的业务错误码（HTTP 200 但 code != 0）。"""
    if status < 200 or status >= 300:
        return False, "服务端返回 HTTP %d" % status
    if not raw:
        return True, ""
    try:
        j = json.loads(raw)
    except Exception:
        return True, ""
    if not isinstance(j, dict):
        return True, ""
    if webhook_type in ("feishu", "feishu_bitable"):
        code = j.get("code")
        if code is None:
            code = j.get("StatusCode")
        if code not in (None, 0):
            return False, "飞书返回错误(%s): %s" % (code, str(j.get("msg") or j.get("StatusMessage") or "")[:120])
    elif webhook_type in ("wecom", "dingtalk"):
        ec = j.get("errcode")
        if ec not in (None, 0):
            return False, "接口返回错误(%s): %s" % (ec, str(j.get("errmsg") or "")[:120])
    return True, ""


def _check_rate_limit():
    """检查发送冷却与小时配额；允许发送时返回 (True, '')，否则返回 (False, 原因)。"""
    now = time.monotonic()
    with _SEND_LOCK:
        cutoff = now - 3600.0
        while _SEND_TIMES and _SEND_TIMES[0] < cutoff:
            _SEND_TIMES.pop(0)
        if _SEND_TIMES and (now - _SEND_TIMES[-1]) < SEND_COOLDOWN_SEC:
            wait = int(SEND_COOLDOWN_SEC - (now - _SEND_TIMES[-1]) + 0.99)
            return False, "发送太频繁，请 %d 秒后再试" % max(1, wait)
        if len(_SEND_TIMES) >= SEND_HOURLY_LIMIT:
            return False, "本小时发送次数已达上限（%d 次），请稍后再试或直接复制摘要发送" % SEND_HOURLY_LIMIT
        _SEND_TIMES.append(now)
    return True, ""


def send_feedback(category, description, contact="", attach_summary=True, board="",
                  client_errors=None, webhook_override="", webhook_type_override="",
                  sign_secret_override="", timeout=DEFAULT_TIMEOUT, poster=None, app_dir=None,
                  bypass_rate_limit=False):
    """发送用户反馈到 Webhook，始终返回结构化 dict，不抛未捕获异常。"""
    cat = str(category or "").strip()
    if cat not in CATEGORIES:
        cat = "建议反馈"
    desc = str(description or "").strip()
    if not desc:
        return {"ok": False, "msg": "请先填写问题描述再提交"}
    if len(desc) > 5000:
        desc = desc[:5000]

    summary = collect_summary(board=board, client_errors=client_errors, include_logs=True, app_dir=app_dir) if attach_summary else {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": CURRENT_VERSION,
        "os": "%s %s (%s)" % (platform.system(), platform.release(), platform.machine()),
        "board": sanitize_text(str(board or "未知")).strip()[:40],
        "text": "",
    }
    full_text = format_feedback_text(cat, desc, contact, summary.get("text", "") if attach_summary else "")

    conf = load_conf()
    override_hook = str(webhook_override or "").strip()
    hook = override_hook or (conf.get("webhook") or "")
    if override_hook:
        wtype_hint = str(webhook_type_override or "").strip() or "auto"
    else:
        wtype_hint = str(webhook_type_override or "").strip() or (conf.get("webhook_type") or "auto")
    secret = str(sign_secret_override or "").strip() or (conf.get("sign_secret") or "")

    if not hook:
        return {
            "ok": False,
            "no_webhook": True,
            "msg": "还没有配置接收 Webhook，请点下方「一键复制摘要」或「导出诊断包 .txt」直接发给开发者，或在下方填入 Webhook 地址。",
            "fallback_text": full_text,
        }
    ok_u, err_u = validate_webhook_url(hook, resolve_dns=False)
    if not ok_u:
        return {
            "ok": False,
            "msg": err_u,
            "fallback_text": full_text,
        }

    if not bypass_rate_limit:
        ok_rl, err_rl = _check_rate_limit()
        if not ok_rl:
            return {
                "ok": False,
                "rate_limited": True,
                "msg": err_rl,
                "fallback_text": full_text,
            }

    wtype = detect_webhook_type(hook, wtype_hint)
    target_url = _dingtalk_signed_url(hook, secret) if wtype == "dingtalk" else hook
    payload = build_payload(
        webhook_type=wtype,
        category=cat,
        description=desc,
        contact=contact,
        summary=summary if attach_summary else None,
        full_text=full_text,
        sign_secret=secret,
    )
    fn = poster or _http_post_json
    try:
        status, raw = fn(target_url, payload, timeout=timeout)
        ok, err_msg = _check_provider_resp(wtype, int(status), raw)
        if not ok:
            return {
                "ok": False,
                "webhook_type": wtype,
                "msg": "直推未成功（%s），可点「一键复制摘要」或「导出诊断包 .txt」发给开发者" % sanitize_text(err_msg),
                "fallback_text": full_text,
            }
        return {
            "ok": True,
            "webhook_type": wtype,
            "msg": "反馈已成功发出！感谢你的反馈，我们会尽快查看处理。",
            "fallback_text": full_text,
        }
    except Exception as e:
        return {
            "ok": False,
            "webhook_type": wtype,
            "msg": "网络发送失败（%s），可点「一键复制摘要」或「导出诊断包 .txt」发给开发者" % sanitize_text(str(e))[:120],
            "fallback_text": full_text,
        }
