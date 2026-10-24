#!/usr/bin/env python3
"""手机推送通道：Bark / Server酱 / 企业微信机器人 / PushDeer。

只干一件事 —— 把一条消息推到手机上。设计原则：
  · 任何通道失败都不抛异常、不重试轰炸、不阻塞调用方；
  · 没配任何通道 = 静默不做事，程序照常跑；
  · 同一条消息 5 分钟内只发一次（刷课卡住会每轮都报，不能变成刷屏）。

配置在同目录 notify.json，首次导入会自动生成模板。
自测：python netnotify.py test
"""
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sysplat  # noqa: E402

CONF_PATH = os.path.join(sysplat.app_dir(), "notify.json")
TIMEOUT = 6
DEDUP_SEC = 300
LEVEL_ORDER = {"info": 0, "warn": 1, "alert": 2}
# Bark 的 level：active=正常弹，timeSensitive=专注模式下也弹，critical=无视静音（需 App 内单独授权）
BARK_LEVEL = {"info": "active", "warn": "timeSensitive", "alert": "timeSensitive"}

_TEMPLATE = {
    "_说明": "填哪个就启用哪个通道，留空=不启用。改完保存即可，不用重启驱动。",
    "_怎么拿key": {
        "bark": "iPhone 装 Bark（App Store 免费），首页那条 https://api.day.app/xxxx/ 里的 xxxx 填进 key。安卓用不了 Bark。",
        "serverchan": "https://sct.ftqq.com 微信扫码登录，复制 SendKey。免费 5 条/天，异常才推完全够。",
        "wecom": "企业微信建个群 → 群机器人 → 添加 → 复制 Webhook 地址。免费无限制，安卓 iPhone 都能收。",
        "pushdeer": "PushDeer App 里显示的 Key（开源，可自建）。"
    },
    "enabled": True,
    "min_level": "info",
    "bark": {"key": "", "server": "https://api.day.app", "group": "挂机助手"},
    "serverchan": {"sendkey": ""},
    "wecom": {"webhook": ""},
    "pushdeer": {"key": "", "server": "https://api2.pushdeer.com"},
}

_opener = urllib.request.build_opener()
_lock = threading.Lock()
_recent = {}


# ---------------------------------------------------------------- 配置
def load_conf():
    """读配置；不存在就落一份模板。任何异常都退回模板（=全部关闭）。"""
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            conf = json.load(f) or {}
        if not isinstance(conf, dict):
            return dict(_TEMPLATE)
        return conf
    except FileNotFoundError:
        try:
            with open(CONF_PATH, "w", encoding="utf-8") as f:
                json.dump(_TEMPLATE, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return dict(_TEMPLATE)
    except Exception:
        return dict(_TEMPLATE)


def _get(conf, path, default=""):
    cur = conf
    for k in path.split("."):
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur if cur != "" else default


def channels(conf=None):
    """已配置好的通道名列表。空列表 = 手机推送未启用。"""
    conf = conf if conf is not None else load_conf()
    out = []
    if _get(conf, "bark.key"):
        out.append("bark")
    if _get(conf, "serverchan.sendkey"):
        out.append("serverchan")
    if _get(conf, "wecom.webhook"):
        out.append("wecom")
    if _get(conf, "pushdeer.key"):
        out.append("pushdeer")
    return out


def available():
    return bool(channels())


# ---------------------------------------------------------------- 各通道
def _post_json(url, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with _opener.open(req, timeout=TIMEOUT) as r:
        return r.status, r.read()[:200]


def _post_form(url, payload):
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with _opener.open(req, timeout=TIMEOUT) as r:
        return r.status, r.read()[:200]


def _bark(conf, title, body, level, jump_url=None):
    key = str(_get(conf, "bark.key")).strip().strip("/")
    server = str(_get(conf, "bark.server", "https://api.day.app")).rstrip("/")
    payload = {
        "device_key": key,
        "title": title,
        "body": body,
        "group": str(_get(conf, "bark.group", "挂机助手")),
        "level": BARK_LEVEL.get(level, "active"),
        "icon": "https://api.day.app/static/img/icon.png",
    }
    if jump_url:
        payload["url"] = jump_url
    _post_json(server + "/push", payload)
    return True


def _serverchan(conf, title, body, level, jump_url=None):
    token = str(_get(conf, "serverchan.sendkey")).strip()
    if token.lower().startswith("sctp"):
        # 新版权限：sctp{uid}t{xxx} → 走独立域名
        mid = token[4:].split("t")[0]
        url = "https://%s.push.ft07.com/send/%s.send" % (mid, token)
    else:
        url = "https://sctapi.ftqq.com/%s.send" % token
    desp = body
    if jump_url:
        desp += "\n\n[打开看板](%s)" % jump_url
    _post_form(url, {"title": title[:32], "desp": desp})
    return True


def _wecom(conf, title, body, level, jump_url=None):
    hook = str(_get(conf, "wecom.webhook")).strip()
    color = {"alert": "warning", "warn": "warning", "info": "info"}.get(level, "info")
    content = '### %s\n> <font color="%s">%s</font>' % (title, color, body.replace("\n", "\n> "))
    if jump_url:
        content += "\n\n[打开看板](%s)" % jump_url
    _post_json(hook, {"msgtype": "markdown", "markdown": {"content": content}})
    return True


def _pushdeer(conf, title, body, level, jump_url=None):
    key = str(_get(conf, "pushdeer.key")).strip()
    server = str(_get(conf, "pushdeer.server", "https://api2.pushdeer.com")).rstrip("/")
    if key.lower() == "localserver":
        return False
    text = title if not body else "%s\n\n%s" % (title, body)
    _post_form(server + "/message/push", {"pushkey": key, "text": text, "type": "text"})
    return True


_SENDERS = {"bark": _bark, "serverchan": _serverchan, "wecom": _wecom, "pushdeer": _pushdeer}


# ---------------------------------------------------------------- 对外
def send(title, body="", level="info", url=None, wait=False, force=False):
    """推一条到手机。

    level: info / warn / alert（配 min_level 可过滤掉不重要的）
    返回 True 表示「至少配了一个通道、且消息已交给发送线程」。
    永远不抛异常 —— 调用方是刷课主循环，不能被通知拖死。
    """
    try:
        conf = load_conf()
        if not conf.get("enabled", True):
            return False
        if LEVEL_ORDER.get(level, 0) < LEVEL_ORDER.get(str(conf.get("min_level", "info")), 0):
            return False
        names = channels(conf)
        if not names:
            return False

        key = "%s|%s" % (title, body)
        now = time.time()
        with _lock:
            last = _recent.get(key, 0)
            if not force and now - last < DEDUP_SEC:
                return False
            _recent[key] = now
            if len(_recent) > 200:                     # 防止无限长
                for k, ts in list(_recent.items()):
                    if now - ts > DEDUP_SEC * 4:
                        _recent.pop(k, None)

        def _run():
            ok = False
            for name in names:
                fn = _SENDERS.get(name)
                if not fn:
                    continue
                try:
                    fn(conf, title, body, level, url)
                    ok = True
                    return True                     # 一个成功就够，不群发骚扰
                except Exception:
                    continue
            if not ok:
                # 四个通道全没送出去：把刚记的去重记录撤掉，否则这条告警在
                # DEDUP_SEC 内重发也会被当成重复拦下，手机上第一口警报就丢了
                # （诊断为推送去重吞警报，2026-10-24 修复）。
                with _lock:
                    if _recent.get(key) == now:
                        _recent.pop(key, None)
            return False

        if wait:
            # 同步模式要的是真实结果（面板上的「发一条试试」靠它判断成败）
            return _run()
        threading.Thread(target=_run, daemon=True).start()
        return True
    except Exception:
        return False


def status_text():
    """给看板/日志用的一句话说明。"""
    names = channels()
    if not names:
        return "手机推送未配置"
    label = {"bark": "Bark", "serverchan": "Server酱", "wecom": "企业微信", "pushdeer": "PushDeer"}
    return "手机推送已启用：" + " / ".join(label.get(n, n) for n in names)


def _main():
    arg = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    if arg == "test" or arg == "":
        conf = load_conf()
        names = channels(conf)
        print("配置文件: %s" % CONF_PATH)
        if not names:
            print("状态: 未配置任何通道")
            print("")
            print("怎么配（挑一个就够）：")
            for k, v in _TEMPLATE["_怎么拿key"].items():
                print("  [%s] %s" % (k, v))
            print("")
            print("填好 notify.json 后再跑: python netnotify.py test")
            return 1
        print("状态: %s" % status_text())
        title = sys.argv[2] if len(sys.argv) > 2 else "挂机助手 · 测试"
        body = sys.argv[3] if len(sys.argv) > 3 else "如果你在手机上看到这条，说明推送通了。"
        send(title, body, level="info", wait=True, force=True)
        print("已发送: %s / %s" % (title, body))
        return 0
    print("用法: python netnotify.py test [标题] [内容]")
    return 1


if __name__ == "__main__":
    sys.exit(_main())
