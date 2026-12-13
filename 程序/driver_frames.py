# -*- coding: utf-8 -*-
"""多帧探测、隔离执行环境复用与视频候选择优。"""
import json
import re

MEDIA_FRAME_RE = re.compile(r"ananas/modules/(video|media|audio)|/video/|/audio/", re.I)
WORK_FRAME_RE = re.compile(r"doHomeWork|doTest|/work/|workPoint|/exam|homework|vote|questionnaire|/live/", re.I)
DOC_FRAME_RE = re.compile(r"pan-yz|panView|ananas/modules/(pdf|doc|ppt|office)|officefile|/pdf/|/doc/", re.I)

PLAY_ONE_JS = (
    "var v=document.querySelector('#video_html5_api')||document.querySelector('video.vjs-tech')"
    "||document.querySelector('video')||document.querySelector('audio');"
    "if(v&&v.paused&&!v.ended){try{v.play()}catch(e){}}"
)

# 隔离执行环境登记表：frameId -> (contextId, 是否放开跨域访问)。
_WORLD_CACHE = {}


def video_score(v):
    """给一个视频状态打分：分数高的那个才是「当前正在刷的视频」。

    优先级：没结束的 > 当前显示着的 > 有总时长 > 有播放进度 > 时长更长。
    """
    d = v.get("d") or 0
    t = v.get("t") or 0
    ended = bool(v.get("ended"))
    vis = bool(v.get("vis"))
    return (
        1 if not ended else 0,
        1 if vis else 0,
        1 if d > 0 else 0,
        1 if t > 1 else 0,
        d,
    )


def pick_cand(cands, prev_cid=None, section_done=False):
    """从本轮所有视频候选里挑出主视频，返回下标。"""
    if not cands:
        return 0
    if section_done:
        for i, (_, v) in enumerate(cands):
            if v.get("ended") and v.get("vis"):
                return i
        if prev_cid is not None:
            for i, (cid, _) in enumerate(cands):
                if cid == prev_cid:
                    return i
        for i, (_, v) in enumerate(cands):
            if v.get("ended"):
                return i
    if prev_cid is not None:
        for i, (cid, v) in enumerate(cands):
            if cid == prev_cid and not v.get("ended"):
                return i
    return max(range(len(cands)), key=lambda i: (video_score(cands[i][1]), -i))


def all_frames(cdp):
    """当前页面所有 frame 的 [(frameId, url)]。"""
    try:
        t = cdp.call("Page.getFrameTree", timeout=6)
    except Exception:
        return []
    out = []

    def walk(node):
        f = (node or {}).get("frame") or {}
        out.append((f.get("id") or "", f.get("url") or ""))
        for ch in (node.get("childFrames") or []):
            walk(ch)

    walk((t or {}).get("frameTree") or {})
    return out


def frs_walk(cdp, world_cache=None):
    """整棵 frame 树的 [(frameId, url)]，顺手清理已销毁 frame 的隔离环境缓存。

    不再每趟调 Page.enable——setup() 里已经开过，这里白发一次同步 CDP 往返
    （2026-12-13 效率审查 P1-4）。
    """
    cache = _WORLD_CACHE if world_cache is None else world_cache
    tre = cdp.call("Page.getFrameTree")
    frs = []

    def walk(n):
        f = n["frame"]
        frs.append((f.get("id"), f.get("url") or ""))
        for ch in (n.get("childFrames") or []):
            walk(ch)

    walk(tre["frameTree"])
    alive = {fid for fid, _ in frs if fid}
    for fid in list(cache):
        if fid not in alive:
            cache.pop(fid, None)
    return frs


def isolated(cdp, fid, grant=False, world_cache=None):
    """给 frame 取一个隔离执行环境：有登记且还活着就复用，没有就新建。

    命中缓存时直接用，不再先发一次 `Runtime.evaluate("0")` 探活——那会让
    eval_first_frame 遍历 K 个 frame 的 CDP 往返翻倍（P1-4）。
    真失效时由调用方 evaluate 抛错，这里兜底剔缓存重建一次。
    """
    cache = _WORLD_CACHE if world_cache is None else world_cache
    hit = cache.get(fid)
    if hit:
        ctx, made_grant = hit
        if made_grant == grant:
            return ctx
    args = {"frameId": fid}
    if grant:
        args["grantUniversalAccess"] = True
    try:
        w = cdp.call("Page.createIsolatedWorld", args)
        ctx = (w or {}).get("executionContextId")
        if ctx is not None:
            cache[fid] = (ctx, grant)
        return ctx
    except Exception:
        return None


def eval_reader(cdp, expr, world_cache=None):
    """在阅读器（pan-yz 跨域 frame）里求值：开隔离世界执行。出错返回 None。"""
    try:
        for fid, u in frs_walk(cdp, world_cache=world_cache):
            if u and "pan-yz" in u:
                for _try in (0, 1):
                    ctx = isolated(cdp, fid, grant=True, world_cache=world_cache)
                    if ctx is None:
                        break
                    try:
                        return cdp.call(
                            "Runtime.evaluate",
                            {"expression": expr, "contextId": ctx, "returnByValue": True},
                        )
                    except Exception:
                        # 世界失效：剔缓存重建一次（isolated 不再探活，靠这里兜底）
                        (_WORLD_CACHE if world_cache is None else world_cache).pop(fid, None)
                return None
    except Exception:
        pass
    return None


def eval_pdf_module(cdp, expr, world_cache=None):
    """在 ananas PDF/doc 模块 frame 里执行表达式。"""
    try:
        for fid, u in frs_walk(cdp, world_cache=world_cache):
            if u and ("ananas/modules/pdf" in u or "ananas/modules/doc" in u):
                for _try in (0, 1):
                    ctx = isolated(cdp, fid, world_cache=world_cache)
                    if ctx is None:
                        break
                    try:
                        return cdp.call(
                            "Runtime.evaluate",
                            {"expression": expr, "contextId": ctx, "returnByValue": True},
                        )
                    except Exception:
                        (_WORLD_CACHE if world_cache is None else world_cache).pop(fid, None)
                return None
    except Exception:
        pass
    return None


def eval_first_frame(cdp, expr, world_cache=None):
    """整棵 frame 树每个 frame 依次求值，返回第一个非空结果。"""
    try:
        for fid, _u in frs_walk(cdp, world_cache=world_cache):
            for _try in (0, 1):
                ctx = isolated(cdp, fid, world_cache=world_cache)
                if ctx is None:
                    break
                try:
                    r = cdp.call(
                        "Runtime.evaluate",
                        {"expression": expr, "contextId": ctx, "returnByValue": True},
                    )
                    v = (r or {}).get("result", {}).get("value")
                    if v:
                        return v
                    break   # 求值成功只是没值，不用重建世界
                except Exception:
                    (_WORLD_CACHE if world_cache is None else world_cache).pop(fid, None)
    except Exception:
        pass
    return None


def eval_await_first_frame(cdp, expr, timeout=20, world_cache=None):
    """同 eval_first_frame，但等待 Promise 返回非空结果。"""
    try:
        for fid, _u in frs_walk(cdp, world_cache=world_cache):
            for _try in (0, 1):
                ctx = isolated(cdp, fid, world_cache=world_cache)
                if ctx is None:
                    break
                try:
                    r = cdp.call(
                        "Runtime.evaluate",
                        {"expression": expr, "contextId": ctx, "returnByValue": True, "awaitPromise": True},
                        timeout=timeout,
                    )
                    v = (r or {}).get("result", {}).get("value")
                    if v:
                        return v
                    break
                except Exception:
                    (_WORLD_CACHE if world_cache is None else world_cache).pop(fid, None)
    except Exception:
        pass
    return None


def video_dead(cdp, video_status_js, eval_await_fn=None):
    """判断本节视频在平台侧是否已全部 404 失效（9004 真因）。"""
    js = video_status_js or ""
    if not js or js.strip() == "null":
        return False
    fn = eval_await_fn or eval_await_first_frame
    try:
        lst = fn(cdp, js)
    except Exception:
        return False
    if not isinstance(lst, list) or not lst:
        return False
    codes = []
    for x in lst:
        if isinstance(x, dict) and isinstance(x.get("st"), int):
            codes.append(x["st"])
    if not codes:
        return False
    return all(c == 404 for c in codes)


def frame_url_kind(cdp, frames=None, world_cache=None):
    """只看 frame URL 分诊：媒体 > 作业 > 文档。"""
    try:
        src_frames = frames if frames is not None else frs_walk(cdp, world_cache=world_cache)
        urls = [u for _, u in src_frames if u]
    except Exception:
        return ""
    for u in urls:
        if MEDIA_FRAME_RE.search(u):
            return "video"
    for u in urls:
        if WORK_FRAME_RE.search(u):
            return "work"
    for u in urls:
        if DOC_FRAME_RE.search(u):
            return "doc"
    return ""


def has_media_frame(cdp, frames=None, world_cache=None):
    """这一节里有没有视频/音频 frame。"""
    try:
        src_frames = frames if frames is not None else frs_walk(cdp, world_cache=world_cache)
        return any(MEDIA_FRAME_RE.search(u) for _, u in src_frames if u)
    except Exception:
        return False


def media_hold_js(best_uid):
    """按 data-cx-vid 精确按住非主视频，防止多任务点并行偷跑。"""
    return (
        "(function(best){var vs=document.querySelectorAll('video,audio');"
        "for(var i=0;i<vs.length;i++){var v=vs[i];var u='';"
        "try{u=v.getAttribute('data-cx-vid')||''}catch(e){}"
        "if(best&&u===best){try{v.removeAttribute('data-cx-hold')}catch(e){};continue;}"
        "try{v.setAttribute('data-cx-hold','1')}catch(e){}"
        "try{if(!v.paused&&!v.ended)v.pause()}catch(e){}}})(" + json.dumps(best_uid) + ")"
    )
