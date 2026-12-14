# -*- coding: utf-8 -*-
"""风控拦截探测、404/扫码异常识别、现场截图与风控流水账。"""
import base64
import json
import os
import re
import time

import driver_frames

FRAME_ALERT_RE = re.compile(r"antispider|showVerify|processVerify|riskcheck", re.I)
FRAME_BROKEN_RE = re.compile(r"visit/courses/list", re.I)
GATE_URL_RE = re.compile(r"studentstudyAjax", re.I)
RELOAD_MAX = 3
RISK_MAX_KEEP = 30
_ALERT_SCAN = {"n": 0}


def run_alert_js(cdp, alert_js, ctx_id=None):
    """在指定执行上下文（None=主 frame 主世界）跑平台 ALERT_JS。"""
    if not alert_js or alert_js == "null":
        return None
    try:
        p = {"expression": alert_js, "returnByValue": True}
        if ctx_id is not None:
            p["contextId"] = ctx_id
        r = cdp.call("Runtime.evaluate", p, timeout=6)
        v = (r or {}).get("result", {}).get("value")
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def _alert_context_ids(contexts, frames, limit=8):
    """告警文案要扫哪些执行上下文。

    以前是 `list(contexts.keys())[:8]` 盲取：iframe 一多（超星一节课能挂
    五六个文档/作业帧），真正出告警的那个上下文可能排在 8 名开外，等于没扫。
    现在先按 frame URL 剔掉文档/作业子帧（平台不会把"学习状态异常"写在那儿），
    再按 limit 截断。
    """
    fr = dict(frames or ())
    ids = []
    for cid, ctx in (contexts or {}).items():
        fid = ((ctx or {}).get("auxData") or {}).get("frameId")
        u = fr.get(fid, "") if fid is not None else ""
        if u and (driver_frames.DOC_FRAME_RE.search(u)
                  or driver_frames.WORK_FRAME_RE.search(u)):
            continue
        ids.append(cid)
    return ids[:limit]


def check_alert(cdp, alert_js, contexts=None, frames=None, all_frames_fn=None):
    """平台有没有把我们拦下来（超星 9010 验证页 / 学习状态异常）。"""
    if not alert_js or alert_js == "null":
        return None

    get_frames = all_frames_fn or driver_frames.all_frames
    # 帧树一轮只取一次：URL 判据和下面的上下文筛选共用，别为同一件事拉两遍
    _frames = frames if frames is not None else get_frames(cdp)
    for _fid, _u in _frames:
        if _u and FRAME_ALERT_RE.search(_u):
            return {
                "kind": "verify",
                "code": "9010",
                "text": "操作异常，需要输入图片验证码",
                "url": _u[:140],
            }

    v = run_alert_js(cdp, alert_js, None)
    if v:
        return v

    _ALERT_SCAN["n"] = (_ALERT_SCAN.get("n") or 0) + 1
    if contexts and _ALERT_SCAN["n"] % 3 == 0:
        for cid in _alert_context_ids(contexts, _frames):
            v = run_alert_js(cdp, alert_js, cid)
            if v:
                v.setdefault("frame", True)
                return v
    return None


def check_broken(cdp, frames=None, all_frames_fn=None):
    """内容区是不是被甩到 404 了。坏了返回那个地址，正常返回 None。"""
    get_frames = all_frames_fn or driver_frames.all_frames
    for _fid, _u in (frames if frames is not None else get_frames(cdp)):
        if _u and FRAME_BROKEN_RE.search(_u):
            return _u
    return None


def check_mobile_gate(cdp):
    """顶层页面是不是验证码回跳留下的「手机扫码直接学习」页。"""
    try:
        r = cdp.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, timeout=6)
        u = ((r or {}).get("result") or {}).get("value") or ""
        return u if u and GATE_URL_RE.search(u) else None
    except Exception:
        return None


def grab_shot(cdp, save_dir, tag="alert", log_fn=None):
    """把当前页面截一张图存到 save_dir，只留最近 10 张。"""
    try:
        r = cdp.call("Page.captureScreenshot", {"format": "png"}, timeout=10)
        data = (r or {}).get("data")
        if not data:
            return ""
        name = "shot-%s-%s.png" % (tag, time.strftime("%m%d-%H%M%S"))
        path = os.path.join(save_dir, name)
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))
        if log_fn:
            log_fn("[截图] 已保存:", name)
        try:
            _sh = sorted(
                (os.path.getmtime(os.path.join(save_dir, n)), n)
                for n in os.listdir(save_dir)
                if n.startswith("shot-") and n.endswith(".png")
            )
            for _, _n in _sh[:-10]:
                try:
                    os.remove(os.path.join(save_dir, _n))
                except Exception:
                    pass
        except Exception:
            pass
        return path
    except Exception:
        return ""


def risk_state(risk_path, cache):
    """risk.json 的内存视图：mtime 变了才重读。

    文件缺失时 key 用哨兵 "__missing__"（不是 None）——否则缓存永不命中，
    每轮 tick 都白 open 一次（2026-12-13 效率审查 P0-2）。
    """
    try:
        st0 = os.stat(risk_path)
        key = (st0.st_mtime, st0.st_size)
    except OSError:
        key = "__missing__"
    if cache.get("key") == key:
        return cache.get("data") or {"records": []}
    d = {"records": []}
    if key != "__missing__":
        try:
            with open(risk_path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            if isinstance(raw, dict) and isinstance(raw.get("records"), list):
                d["records"] = raw["records"]
        except Exception:
            pass
    cache["data"] = d
    cache["key"] = key
    return d


def risk_write(risk_path, cache, replace_fn):
    """把风控流水账写回 risk.json。"""
    d = cache["data"]
    d["records"] = d["records"][-RISK_MAX_KEEP:]
    tmp = risk_path + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        replace_fn(tmp, risk_path)
        # 写完立刻刷新缓存 key，否则下次 risk_state 必多读一次盘
        try:
            st0 = os.stat(risk_path)
            cache["key"] = (st0.st_mtime, st0.st_size)
        except OSError:
            cache["key"] = "__missing__"
    except Exception:
        pass


def risk_note_open(risk_path, cache, replace_fn, code, plat, rate_eff, videos_done, log_fn=None):
    """被平台拦下时记一笔流水账。"""
    try:
        d = risk_state(risk_path, cache)
        recs = d.get("records") or []
        last_ts = 0
        for r in reversed(recs):
            if r.get("ts"):
                last_ts = r["ts"]
                break
        gap_min = (time.time() - last_ts) / 60.0 if last_ts else None
        rec = {
            "ts": time.time(),
            "t": time.strftime("%m-%d %H:%M"),
            "kind": code or "risk",
            "plat": plat or "",
            "gap_min": round(gap_min, 1) if gap_min else None,
            "rate": round(rate_eff, 2),
            "videos_done": videos_done or 0,
            "handling_min": None,
        }
        recs.append(rec)
        d["records"] = recs[-RISK_MAX_KEEP:]
        cache["data"] = d
        risk_write(risk_path, cache, replace_fn)
        if log_fn:
            log_fn("[风控] 记第 %d 条 · 距上次 %s" % (len(recs), ("%.0f 分" % gap_min) if gap_min else "-"))
    except Exception:
        pass


def risk_note_close(risk_path, cache, replace_fn):
    """拦截解除时补上人工处理耗时。"""
    try:
        d = risk_state(risk_path, cache)
        for r in reversed(d.get("records") or []):
            if r.get("handling_min") is None:
                r["handling_min"] = round(max(0.0, (time.time() - r.get("ts", 0)) / 60.0), 1)
                cache["data"] = d
                risk_write(risk_path, cache, replace_fn)
                break
    except Exception:
        pass


def risk_summary(risk_path, cache):
    """给 status.json / 看板用的风控概括。"""
    try:
        recs = risk_state(risk_path, cache).get("records") or []
        gaps = [r.get("gap_min") for r in recs if isinstance(r.get("gap_min"), (int, float))]
        n = len(recs)
        avg = round(sum(gaps) / len(gaps), 1) if gaps else None
        trend = ""
        if len(gaps) >= 2:
            last, mean = gaps[-1], (sum(gaps) / len(gaps)) or 1
            if last < mean * 0.6:
                trend = "最近拦得更紧了，悠着点"
            elif last > mean * 1.6:
                trend = "间隔在拉开，风头过去"
            else:
                trend = "间隔如常"
        note = ("共拦 %d 次 · 平均隔 %.0f 分拦一次" % (n, avg or 0)) if n else ""
        return {
            "total": n,
            "avg_gap_min": avg,
            "min_gap_min": round(min(gaps), 1) if gaps else None,
            "last": recs[-1] if recs else None,
            "note": note,
            "trend": trend,
            "records": recs[-30:],
        }
    except Exception:
        return {"total": 0, "note": "", "trend": "", "records": []}
