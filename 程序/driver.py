#!/usr/bin/env python3
"""UOOC auto-resume / auto-continue driver.

Connects to Edge (--remote-debugging-port=9222), injects a resume script, polls
the video, performs TRUSTED (isTrusted=true) CDP clicks to resume playback,
dismiss prompts, handle quiz popups and advance to the next section.

Also writes status.json for the local dashboard."""
import os, sys, time, json, random, collections, re, signal
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import connect, list_targets
from platforms import get_adapter, all_adapters, get_by_key, key_of, detect
import sysplat
import netnotify
import driver_frames
import driver_risk
import driver_advance

try:                  # 版本号以 程序/version.py 为准
    import version as _v
    APP_VERSION = _v.VERSION
except Exception:
    APP_VERSION = "1.0.0"

PORT = int(os.environ.get("AUTOPLAY_CDP_PORT", "9222"))
# 调试浏览器端口：跟着启动器走（2026-10-24 通用化）。启动器发现 9222 被
# 电脑上其他软件占用时会自动挑空闲端口，并通过环境变量把选中的端口传过来。
HOME_URL = {"uooc": "https://www.uooc.net.cn/",
            "chaoxing": "https://mooc1.chaoxing.com/"}
# 共用日常浏览器模式（2026-10-25）：刷课跑在用户自己的 Edge 里，书签登录都在。
# 这种模式下"跟随你切换的标签页"必须关掉 —— 否则你随手点开一个网页，
# 刷课就跟着跑过去，把视频丢在后台。只保留"原标签没了 → 重新接管平台标签"。
SHARED_BROWSER = os.environ.get("AUTOPLAY_BROWSER_PROFILE", "shared").strip().lower() != "isolated"
HERE = sysplat.app_dir()      # 数据/日志目录（打包后=exe 同级目录）
RES = sysplat.res_dir()       # 只读资源目录（inject_*.js 等）
STATUS_PATH = os.path.join(HERE, "status.json")
MEMORY_PATH = os.path.join(HERE, "progress.json")
PERSIST_PATH = os.path.join(HERE, "memory.json")
TASKS_PATH = os.path.join(HERE, "tasks.json")
CONTROL_PATH = os.path.join(HERE, "control.json")
DRIVER_PID_PATH = os.path.join(HERE, "driver.pid")
PANEL_PID_PATH = os.path.join(HERE, "panel.pid")
_STOP_REQ = {"v": False, "why": ""}
# 阅读类任务（拓展阅读/文档）最多原地挂这么久，超时就放弃等待并跳过
# （可通过环境变量 READING_MAX_MINUTES 调）。实测滚到底后平台几分钟内就会
# 确认完成；超过 12 分钟还没确认的基本是"这节根本不会确认"，早点跳过别耗着：
READING_MAX = int(os.environ.get("READING_MAX_MINUTES", "12")) * 60
READ_RE = None  # 阅读类任务名匹配，_bind_adapter 时按适配器设置
VERIFY_TIMEOUT = 45          # seconds to wait for the platform to confirm completion
QUIZ_RE = re.compile(r"测验|作业|考试|测试")
# frame URL 分诊：不依赖 iframe 里的 JS 是否加载完，换节瞬间也能认出这一节是什么。
MEDIA_FRAME_RE = driver_frames.MEDIA_FRAME_RE
WORK_FRAME_RE = driver_frames.WORK_FRAME_RE
DOC_FRAME_RE = driver_frames.DOC_FRAME_RE
_CTL = {"paused": False, "reason": "", "seen": 0, "_ctl_cache": None}
EVENTS = collections.deque(maxlen=12)
STARTED_AT = time.time()
_LOOP = {"n": 0, "vid_ctx": None}
STATUS_HEARTBEAT_SEC = 9.0
STABLE_SCAN_MIN = 12.0
STABLE_SCAN_MAX = 15.0

# ---- 平台适配（uooc / chaoxing）------------------------------------------------
ADP = None
GUARD = "__UOOC_AP"
KEYWORD = "uooc.net.cn"
INJECT = "1"
STATUS_JS = "null"
QUIZ_STATUS_JS = "null"
LOGIN_JS = "false"
PROGRESS_JS = "null"
MEMORY_JS = "null"
NEXT_JS = "null"
CLICK_VIDEO_JS = "null"
CLICK_FIRST_SECTION_JS = "null"
PROMPT_JS = "null"
RESUME_JS = "null"
SPEED_JS = "null"
QUIZ_JS = "null"
ALERT_JS = "null"
# 阅读任务滚到底的脚本：_bind_adapter 会按适配器覆盖，这里先给个安全默认值。
# 以前只有 _bind_adapter 里赋值、模块级没有初始化，任何早于 bind 的调用都会 NameError。
SCROLL_PDF_JS = "1"


def _reset_inject_state():
    """清空注入检查缓存，让下一轮重新核对默认上下文与全部子帧。"""
    _LOOP.pop("_inject_state", None)


def _reset_catalog_scan():
    """清空目录/进度扫描节流缓存，让下一轮立刻补扫一次最新目录。"""
    _LOOP.pop("_catalog_scan_ts", None)
    _LOOP.pop("_catalog_scan_gap", None)
    _LOOP.pop("_catalog_scan_hash", None)


def _bind_adapter(adp):
    """把适配器里的页面 JS / 关键字绑到模块全局，主循环只认这些全局。"""
    global ADP, GUARD, KEYWORD, INJECT, QUIZ_RE, ALERT_JS
    global STATUS_JS, QUIZ_STATUS_JS, LOGIN_JS, PROGRESS_JS, MEMORY_JS, NEXT_JS
    global CLICK_VIDEO_JS, CLICK_FIRST_SECTION_JS, PROMPT_JS, RESUME_JS, SPEED_JS, QUIZ_JS, READ_RE
    global SCROLL_PDF_JS
    ADP = adp
    GUARD = adp.guard
    KEYWORD = adp.keyword
    INJECT = adp.inject_text(RES)
    STATUS_JS = adp.STATUS_JS
    QUIZ_STATUS_JS = adp.QUIZ_STATUS_JS
    LOGIN_JS = adp.LOGIN_JS
    PROGRESS_JS = adp.PROGRESS_JS
    MEMORY_JS = adp.MEMORY_JS
    NEXT_JS = adp.NEXT_JS
    CLICK_VIDEO_JS = adp.CLICK_VIDEO_JS
    CLICK_FIRST_SECTION_JS = adp.CLICK_FIRST_SECTION_JS
    SCROLL_PDF_JS = getattr(adp, "SCROLL_PDF_JS", "1")
    PROMPT_JS = adp.PROMPT_JS
    RESUME_JS = adp.RESUME_JS
    SPEED_JS = adp.SPEED_JS
    QUIZ_JS = adp.QUIZ_JS
    ALERT_JS = getattr(adp, "ALERT_JS", "null")
    QUIZ_RE = re.compile(adp.quiz_re)
    rr = (getattr(adp, "reading_re", "") or "").strip()
    READ_RE = re.compile(rr) if rr else None
    _LOOP["vid_ctx"] = None
    _LOOP["platform"] = adp.name
    _reset_inject_state()
    return adp


def _title():
    return (ADP.name if ADP else "优课") + "挂机"


def _eval_video(cdp, expr, byref=True):
    """在“视频所在 frame”里求值。

    单页平台（优课）vid_ctx 恒为 None，走默认 context，跟改造前完全一致；
    iframe 平台（学习通）用记录下来的 contextId，context 失效时自动退回默认。
    """
    cid = _LOOP.get("vid_ctx")
    if cid is not None:
        try:
            return cdp.call("Runtime.evaluate",
                            {"expression": expr, "contextId": cid, "returnByValue": byref})
        except Exception:
            _LOOP["vid_ctx"] = None
    return cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": byref})


# 在「某个指定视频 frame」里推一把播放。多任务点并行播放时用它管那些没被选中、但暂停了的视频。
_PLAY_ONE_JS = driver_frames.PLAY_ONE_JS
_WORLD_CACHE = driver_frames._WORLD_CACHE


def _pick_cand(cands, prev_cid=None, section_done=False):
    """转发到 driver_frames.pick_cand（多帧视频候选择优）。"""
    return driver_frames.pick_cand(cands, prev_cid=prev_cid, section_done=section_done)


def _video_score(v):
    """转发到 driver_frames.video_score。"""
    return driver_frames.video_score(v)


def _scan_context_ids(contexts, frames, needs_iframe):
    """本轮 STATUS_JS 要扫哪些 context。

    - 单页平台（优课/雨课堂，needs_iframe=False）：媒体只在顶层默认上下文里，
      只扫那一个。原来把 contexts 全扫一遍、没命中还要在下面再测一次顶层，
      两次求值说的是同一份 DOM（2026-12-13 效率审查 P0-3）。
      **不能直接返回空**：空列表会让 _cands 永远为空、vid_list 拿不到多任务点
      快照，推进判定退回只看 ended（v1.33.31 的回归，v1.33.33 修）。
    - 多 iframe 平台（超星）：文档/作业子帧不可能有 video，跳过它们，
      媒体帧和未归类帧照扫，保证多任务点按住不漏。
    - 找不到默认上下文时返回 []，调用方会退回「不带 contextId 再测一次顶层」。
    """
    cs = contexts or {}
    if not needs_iframe:
        for cid, ctx in cs.items():
            if ((ctx or {}).get("auxData") or {}).get("isDefault"):
                return [cid]
        return []
    fr = dict(frames or ())
    out = []
    for cid, ctx in cs.items():
        fid = ((ctx or {}).get("auxData") or {}).get("frameId")
        u = fr.get(fid, "") if fid is not None else ""
        if u and (DOC_FRAME_RE.search(u) or WORK_FRAME_RE.search(u)):
            continue
        out.append(cid)
    return out


def _frs_walk(cdp):
    """转发到 driver_frames.frs_walk。"""
    return driver_frames.frs_walk(cdp, world_cache=_WORLD_CACHE)


def _isolated(cdp, fid, grant=False):
    """转发到 driver_frames.isolated。"""
    return driver_frames.isolated(cdp, fid, grant=grant, world_cache=_WORLD_CACHE)


def _eval_reader(cdp, expr):
    """转发到 driver_frames.eval_reader。"""
    return driver_frames.eval_reader(cdp, expr, world_cache=_WORLD_CACHE)


def _eval_pdf_module(cdp, expr):
    """转发到 driver_frames.eval_pdf_module。"""
    return driver_frames.eval_pdf_module(cdp, expr, world_cache=_WORLD_CACHE)


def _eval_first_frame(cdp, expr):
    """转发到 driver_frames.eval_first_frame。"""
    return driver_frames.eval_first_frame(cdp, expr, world_cache=_WORLD_CACHE)


def _eval_await_first_frame(cdp, expr, timeout=20):
    """转发到 driver_frames.eval_await_first_frame。"""
    return driver_frames.eval_await_first_frame(cdp, expr, timeout=timeout, world_cache=_WORLD_CACHE)


def _video_dead(cdp):
    """转发到 driver_frames.video_dead（透传 _eval_await_first_frame 以兼容测试桩）。"""
    js = getattr(ADP, "VIDEO_STATUS_JS", "") if ADP else ""
    return driver_frames.video_dead(cdp, js, eval_await_fn=_eval_await_first_frame)


def _frame_url_kind(cdp, frames=None):
    """转发到 driver_frames.frame_url_kind。"""
    return driver_frames.frame_url_kind(cdp, frames=frames, world_cache=_WORLD_CACHE)


def _has_media_frame(cdp, frames=None):
    """转发到 driver_frames.has_media_frame。"""
    return driver_frames.has_media_frame(cdp, frames=frames, world_cache=_WORLD_CACHE)


def _current_chapter_id(cdp):
    """顶层地址栏里的 chapterId（学习通）。

    读失败回 None（调用方不要因此重置状态）；页面上确实没有 chapterId 回空串
    （说明已经离开小节/在课程首页，旧视频状态该作废）。
    """
    try:
        r = cdp.call("Runtime.evaluate", {"expression":
            "(function(){var m=(location.href||'').match(/chapterId=(\\d+)/i);return m?m[1]:'';})()",
            "returnByValue": True})
        v = (r or {}).get("result", {}).get("value")
        return str(v or "")
    except Exception:
        return None


def _reset_section_video_state(reason=""):
    """换到新小节时，把上一节的视频/播放状态全部作废。

    以前换节后旧的视频 frame 还挂在页面里，驱动会把它当成本节视频：
    刚点进 4.1，却还盯着 13.7 的 112/852 在续播；等旧帧消失又误判"没视频"去挂阅读。
    现在按 chapterId 过滤旧帧，同时把这些状态清掉，避免跨节串台。
    """
    for k in ("vid_ctx", "vid_list", "_vid_n", "_hold_key", "_multi_vid", "_video_log_key",
              "_resume_fails", "_play_push_at", "_resume_emit_ts", "_resume_log_ts",
              "_task_tried", "_adv_scan_name", "pending_done_since", "_video_busy_ts",
              "_media_t", "_media_progress_ts", "_active_job", "_done_jobs", "_tp_cache",
              "_verr_cache", "_verr_state",
              "advance_need_play", "advance_need_play_ts", "verify", "reading_since",
              "reading_name", "_reading_task_scan_ts", "_reading_logged", "_reading_stuck_alert",
              "_spin_name", "_spin_n", "_spin_reloads", "_spin_alerted", "no_video_since",
              "_novid_since", "_novid_reloads", "dead_end", "novid_cycles", "_stall",
              "_stall_first", "_stall_pushed", "_stall_warned", "_load_since", "_load_warned",
              "_remaining_note", "quiz_streak", "_work_alert", "kind"):
        _LOOP.pop(k, None)
    _LOOP["video"] = {"exists": None}
    _reset_catalog_scan()
    truth_update(None, reset=True)
    if reason:
        log("[切节] 重置上一节的视频状态:", reason)


def _task_points(cdp, force=False):
    """本节任务点清单（学习通 knowledge/cards 的 .ans-attach-ct）。

    返回 [{kind, jobid, name, done, vis, ...}]；适配器没实现就回空表。
    缓存 8 秒：每 3 秒问一遍整棵 frame 树太浪费，而且任务点状态不会秒变。
    """
    js = getattr(ADP, "TASK_POINTS_JS", "") if ADP else ""
    if not js or js.strip() == "null":
        return []
    now = time.time()
    cache = _LOOP.get("_tp_cache")
    if not force and cache and now - (cache[0] or 0) < 8:
        return cache[1]
    data = []
    try:
        raw = _eval_first_frame(cdp, js)
        if isinstance(raw, str) and raw:
            raw = json.loads(raw)
        if isinstance(raw, list):
            data = [x for x in raw if isinstance(x, dict)]
    except Exception:
        data = []
    _LOOP["_tp_cache"] = (now, data)
    return data


def _media_tasks_left(cdp):
    """本节还有没做完的视频/音频任务点（看任务点卡片，不依赖 iframe 加载到哪一步）。

    2026-10-26 16.4.1「呼吸链的概念」现场：上一节 16.4 是阅读，点进 16.4.1 时
    旧文档 frame 还在、新视频 iframe 还没加载，分诊先认成 doc → 驱动进阅读分支挂
    12 分钟；视频 iframe 后来虽然出现了，但里面一直没有 <video>（要点「视频」任务
    才加载），驱动在阅读分支里 continue，永远点不到它。任务点卡片在 iframe 加载前
    就已经在页面上了，用它判断"这一节其实有视频"，比看 frame 可靠。
    """
    try:
        return [x for x in _task_points(cdp)
                if not x.get("done") and str(x.get("kind") or "") in ("video", "audio")]
    except Exception:
        return []


def _video_error(cdp, force=False):
    """视频模块自己报的 9004/9005 错误（缓存 5 秒，别每轮扫整棵 frame 树）。"""
    js = getattr(ADP, "VIDEO_ERROR_JS", "") if ADP else ""
    if not js or js.strip() == "null":
        return None
    now = time.time()
    cache = _LOOP.get("_verr_cache")
    if not force and cache and now - (cache[0] or 0) < 5:
        return cache[1]
    err = None
    try:
        v = _eval_first_frame(cdp, js)
        if isinstance(v, dict) and (v.get("code") or v.get("text")):
            err = v
    except Exception:
        err = None
    _LOOP["_verr_cache"] = (now, err)
    return err


def _handle_video_error(cdp, err, name):
    """视频加载失败：先确认平台侧还有没有这个视频，再决定要不要重试。

    返回 "retry"（刚重载，等几秒）、"wait"（还在重试窗口）、"skip"（该走了）。

    顺序（2026-10-29 改）：
      1. 问平台 /ananas/status/<objectId>，全部 404 = 视频在平台侧已经没了
         → 立刻跳过，不重载不等 45 秒（reload 也变不出视频来）
      2. 还在 → 重载一次 iframe，给 45 秒窗口
      3. 还不行 → 标记需人工并跳过

    平台 9004 是"视频加载失败，请稍后再试"，9005 是转码失败。两种都只重试一次，
    避免在坏视频上反复重载刷风控。
    """
    code = str(err.get("code") or "")
    text = str(err.get("text") or "")
    key = "%s|%s|%s" % (name or "", code, text)
    st = _LOOP.get("_verr_state")
    now = time.time()
    if not st or st.get("key") != key:
        st = {"key": key, "since": now, "n": 0, "retried": False, "notified": False,
              "dead": False}
        _LOOP["_verr_state"] = st
    # 视频在平台侧已经没了：别耗 45 秒，这一节过不去，直接放行
    if not st.get("dead") and _video_dead(cdp):
        st["dead"] = True
        st["retried"] = True
        st["notified"] = True
        label = "视频文件在平台侧已不存在(%s)" % (code or "9004")
        if name:
            _LOOP.setdefault("failures", {})[name] = label + "，需老师重新上传"
        log("[视频] %s，直接跳过: %s" % (label, name))
        emit("%s,已跳过" % label)
        notify(_title(), "「%s」%s，脚本刷不了，需要老师重新上传这个视频"
               % (name, label))
        return "skip"
    if not st["retried"]:
        st["retried"] = True
        st["n"] = 1
        log("[视频] 平台报视频加载失败(%s): %s，重载视频重试" % (code or "?", text[:90]))
        emit("视频加载失败,正在重试")
        js = getattr(ADP, "VIDEO_RELOAD_JS", "") if ADP else ""
        if js and js.strip() != "null":
            try:
                _eval_first_frame(cdp, js)
            except Exception:
                pass
        return "retry"
    if now - st["since"] < 45:
        return "wait"
    if not st["notified"]:
        st["notified"] = True
        label = "视频加载失败(%s)" % (code or "未知错误")
        if name:
            _LOOP.setdefault("failures", {})[name] = label + "，需人工重试"
        log("[视频] %s 重试后仍失败，标记需人工并跳过: %s" % (label, name))
        emit("%s,已跳过,需人工重试" % label)
        notify(_title(), "「%s」%s，已跳过，请人工重试或联系老师" % (name, label))
    return "skip"


def _remaining_nonvideo_tasks(cdp, name, confirm_now=False):
    """本节视频都刷完后，看看还剩哪些非视频任务点。

    只负责"认出来并提醒人工"，不硬做作业/测验；返回剩余任务列表。
    同一组任务只提醒一次，避免每轮刷屏。
    """
    if confirm_now or not name:
        return []
    try:
        left = [x for x in _task_points(cdp, force=True)
                if not x.get("done") and x.get("kind") not in ("video", "audio")]
    except Exception:
        left = []
    if not left:
        return []
    key = name + "|" + ",".join(sorted(str(x.get("key") or x.get("name") or "") for x in left))
    if _LOOP.get("_remaining_note") == key:
        return left
    _LOOP["_remaining_note"] = key
    kinds = set(str(x.get("kind") or "") for x in left)
    if "work" in kinds:
        label = "作业/测验"
    elif "doc" in kinds:
        label = "文档/阅读"
    else:
        label = "其他"
    _LOOP.setdefault("failures", {})[name] = "视频已完成，剩余%s任务需人工" % label
    log("[任务点] 本节视频已刷完，还剩 %d 个非视频任务点(%s)，需人工" % (len(left), label))
    emit("视频已完成，剩余%s需人工" % label)
    notify(_title(), "「%s」视频已刷完，还剩 %s 任务，请人工处理" % (name, label))
    return left


def _media_hold_js(best_uid):
    """转发到 driver_frames.media_hold_js。"""
    return driver_frames.media_hold_js(best_uid)


def _task_kind(cdp):
    """分诊：当前小节里实际是什么。'video'=视频/音频 'work'/'quiz'=测验作业 'doc'=文档 其他回空串。"""
    # 先看 frame URL：媒体任务优先。以前 `_eval_first_frame` 可能先撞上文档 frame，
    # 把 4.1 这种"有视频、也有文档附件"的节误判成阅读，白挂 5 分钟。
    hint = _frame_url_kind(cdp)
    if hint:
        return hint
    js = getattr(ADP, "TASK_KIND_JS", None)
    if not js or js.strip() == "null":
        return ""
    return _eval_first_frame(cdp, js) or ""


def _active_section(cdp):
    """当前激活小节的名字和完成状态（读顶层目录，出错返回空串）。"""
    try:
        r = cdp.call("Runtime.evaluate", {"expression": MEMORY_JS, "returnByValue": True})
        v = (r or {}).get("result", {}).get("value")
        if isinstance(v, str) and v:
            v = json.loads(v)
        if isinstance(v, dict):
            return (v.get("current") or ""), bool(v.get("current_done"))
    except Exception:
        pass
    return "", False





# memory: current section + finished state of each visible section



# when a chapter row is active/expanded, click its first section (11.1 etc.)



# video.js native speed menu: click the '2倍' item, or the rate button to open the menu



def log(*a):
    try:
        print(time.strftime("%H:%M:%S"), *a, flush=True)
    except Exception:
        pass


def emit(action):
    EVENTS.appendleft({"t": time.strftime("%H:%M:%S"), "a": action})
    _LOOP["last_action"] = action
    _LOOP["last_action_ts"] = time.time()


# 开场自动续接（用户 2026-10-25 要求：从没刷完的地方继续）
# 只在新会话做一次，做成之后再不插手，之后完全跟随页面。
_RESUME = {"done": True, "since": 0.0}


def _course_entry(url):
    """把课程页地址收敛成「可以反复打开」的稳定入口。

    为什么不能直接存当前地址（2026-10-25 实测，三种都复现过）：
      · studentstudy?...&enc=xxx 的 enc 是动态校验串，隔一会儿直接导航只会得到
        「enc校验失败」；
      · 少了 clazzid → 页面只回「温馨提示 / 用户未登录」；
      · 跟随到登录页还会把 passport2/login 存下来，下次启动直接开登录页，
        用户看到的就是"永远登录不上"。
    课程入口 visit/stucoursemiddle?courseid=..&clazzid=.. 不需要 enc，实测能稳定
    进到课程首页；进去以后由 resume_once 点第一个没做完的节。认不出就返回空串，
    调用方据此「不覆盖上次记下的地址」。
    """
    u = (url or "").strip()
    if not u or "/login" in u or "passport" in u:
        return ""
    if not re.search(r"chaoxing|mooc", u, re.I):
        return ""
    try:
        import urllib.parse
        q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
    except Exception:
        return ""
    low = {k.lower(): v for k, v in q.items() if v}
    cid = (low.get("courseid") or [""])[0]
    clz = (low.get("clazzid") or [""])[0]
    if cid.isdigit() and clz.isdigit():
        return ("https://mooc1.chaoxing.com/visit/stucoursemiddle"
                "?courseid=%s&clazzid=%s&vc=1" % (cid, clz))
    return ""


def resume_once(cdp, st):
    """开场自动续接：这一节没刷完就就地继续，刷完了就往前点一格。

    判定一律以页面目录为准（MEMORY_JS 的 done），不看本地记忆 —— 本地会过期，
    平台才是真相。三道闸防止"把你拽回旧位置"（那是 2026-10-24 撤掉的旧行为）：
      · 只做一次，做完永不插手；
      · 你 15 秒内在这一页动过鼠标/键盘 → 立刻放弃；
      · 90 秒内等不到目录/没有视频 → 放弃。
    """
    if _RESUME["done"]:
        return
    now = time.time()
    if not _RESUME["since"]:
        _RESUME["since"] = now
    if _CTL["paused"] or st is None:
        if now - _RESUME["since"] > 90:
            _RESUME["done"] = True
            log("[续接] 等太久没看到视频，放弃自动续接")
        return
    mem = _LOOP.get("memory") or {}
    cur = mem.get("current") or ""
    if not cur:
        if now - _RESUME["since"] > 90:
            _RESUME["done"] = True
        return
    if self_activity(cdp) < 15:
        _RESUME["done"] = True
        log("[续接] 你正在动这个页面，跳过自动续接")
        return
    if not mem.get("current_done"):
        _RESUME["done"] = True
        emit("从「%s」就地继续" % cur)
        log("[续接] 当前节还没刷完，就地继续:", cur)
        return
    _RESUME["done"] = True
    try:
        r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
        coord = r and r.get("result", {}).get("value")
        if coord and coord.get("x"):
            _click_coord(cdp, coord)
            _mark_advance()
            emit("上一节已完成，跳到下一个没做完的")
            log("[续接] 当前节已完成，往前跳:", coord.get("info"))
        else:
            emit("这一门能刷的都刷完了")
            log("[续接] 当前节已完成，但找不到下一个未完成的小节")
            push("这门刷完了", "「%s」没有剩下可刷的小节了，换一门课吧。" % cur,
                 level="info")
    except Exception as e:
        log("[续接] 往前跳失败:", e)


# ---- 播放真相 -----------------------------------------------------------------
# `paused` 和 `playbackRate` 都会撒谎：视频元素可以 paused=false、rate=1.5，
# 实际 currentTime 一秒都不走（媒体管线卡死时就是这样）。唯一可信的证据是
# currentTime 真的在增长。看板上"播放中 / 1.5x"必须由这里说了算。
_TRUTH = collections.deque(maxlen=10)
PLAY_STATE_WORDS = {"playing": "播放中", "stalled": "画面卡住", "paused": "视频被暂停",
                    "loading": "视频加载中", "ended": "本节播完", "novideo": "没有视频"}


def truth_update(st, reset=False):
    """按最近 8 秒 currentTime 的实际增长判断状态。

    返回 (state, speed)：speed 是实测每秒推进几秒（不是设定的 playbackRate）。
    """
    if reset:
        _TRUTH.clear()
        return "novideo", 0.0
    now = time.time()
    if not st:
        return "novideo", 0.0
    if st.get("ended"):
        return "ended", 0.0
    t = st.get("t")
    if t is None:
        return "novideo", 0.0
    t = float(t)
    try:
        # 上一条采样是旧视频的片尾（t≈d），点了“下一节”后新视频从 0 开始：
        # 不清采样的话窗口里全是倒退，会被误判成“画面卡住”，还会对新视频
        # 去做重启播放管线/seek 自救（诊断为切节误报卡住，2026-10-24 修复）。
        if _TRUTH and t < _TRUTH[-1][1] - 5:
            _TRUTH.clear()
    except Exception:
        pass
    _TRUTH.append((now, t, bool(st.get("paused"))))
    if len(_TRUTH) < 2:
        return ("paused" if st.get("paused") else "loading"), 0.0
    while len(_TRUTH) > 2 and now - _TRUTH[0][0] > 8:
        _TRUTH.popleft()
    span = _TRUTH[-1][0] - _TRUTH[0][0]
    moved = _TRUTH[-1][1] - _TRUTH[0][1]
    if span < 1.0:
        return ("paused" if st.get("paused") else "loading"), 0.0
    if moved >= 0.6:
        return "playing", max(0.0, moved / span)
    if st.get("paused"):
        return "paused", 0.0
    if not st.get("d"):
        return "loading", 0.0
    return "stalled", 0.0


def write_status(extra=None, force=False):
    now = time.time()
    st = {
        "running": _LOOP.get("running", True),
        "pid": os.getpid(),
        "ts": now,
        "ts_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        "started_at": time.strftime("%H:%M:%S", time.localtime(STARTED_AT)),
        "loop": _LOOP["n"],
        "connected": _LOOP.get("connected", False),
        "tab_url": _LOOP.get("tab_url", ""),
        # 完整地址（不截断）：启动器靠它把上次那一节原样打开。
        # studentstudy 带着 chapterId/courseId/clazzid 三个参数，120 字符会被截坏。
        "tab_url_full": _LOOP.get("tab_url_full", ""),
        "platform": _LOOP.get("platform", (ADP.name if ADP else "")),
        "platform_key": _LOOP.get("platform_key", ""),
        "tabs": _LOOP.get("tabs", {}),
        "tab_list": _LOOP.get("tab_list", []),
        "adapter": (getattr(ADP, "keyword", "") if ADP else ""),
        "rate_target": target_rate(),     # 生效倍速（含看板设置覆盖+风控退避），前端 hNote 显示的就是它
        "risk": risk_summary(),           # 风控记录/分析/退避状态，看板"设置→风控自适应"用
        # 实测出来的真相，前端只认这两个字段，不再自己猜
        "play_state": _LOOP.get("play_state", ""),
        "play_word": PLAY_STATE_WORDS.get(_LOOP.get("play_state", ""), ""),
        "x_speed": round(_LOOP.get("x_speed", 0.0), 2),
        "os": ("windows" if sysplat.IS_WIN else ("macos" if sysplat.IS_MAC else "linux")),
        "video": _LOOP.get("video", {"exists": False}),
        "ppt": _LOOP.get("ppt") or {"active": False},
        "quiz": _LOOP.get("quiz", {"active": False, "kind": None}),
        "needs_login": _LOOP.get("needs_login", False),
        "alert": _LOOP.get("alert"),
        "rest_until": _LOOP.get("rest_until", 0),
        "paused": _CTL["paused"],
        "pause_reason": _CTL["reason"],
        # 任务清单不写进 status.json：看板本来另有一份 /tasks.json 在拉，
        # 同一份 500+ 条的任务表在这里再打一遍，等于把 110KB 的状态文件
        # 里 66KB 全是重复内容，而这个文件每 3 秒（休息时每 1 秒）重写一次
        # （诊断为状态文件过大、写盘过量，2026-10-25 修复）。
        # 前端 2600 行会把 tasks.json 的内容灌进 st.tasks / st.task_groups，展示不变。
        "failures": _LOOP.get("failures", {}),
        "course": _LOOP.get("course"),
        "course_name": _LOOP.get("course_name", ""),
        "memory": _LOOP.get("memory"),
        "session": {"elapsed_sec": int(now - STARTED_AT),
                    "videos_done": _LOOP.get("videos_done", 0),
                    "switched": _LOOP.get("switched", 0)},
        "last_action": _LOOP.get("last_action", ""),
        "last_action_ts": _LOOP.get("last_action_ts", 0),
        "events": list(EVENTS),
    }
    if extra:
        st.update(extra)
    # 签名只在「可能跳过写盘」或「还没存过签名」时才算。
    # force / extra / 超过心跳期且已有签名 → 必写路径，跳过这遍 json.dumps（P2-9）。
    _skipable = (
        (not force) and (not extra) and st.get("running", True)
        and os.path.isfile(STATUS_PATH)
        and (now - (_LOOP.get("_status_write_ts") or 0.0) < STATUS_HEARTBEAT_SEC)
    )
    _sig = None
    if _skipable or _LOOP.get("_status_sig") is None:
        _sig_obj = dict(st)
        for _k in ("ts", "ts_str", "loop"):
            _sig_obj.pop(_k, None)
        if isinstance(_sig_obj.get("session"), dict):
            _sess = dict(_sig_obj["session"])
            _sess.pop("elapsed_sec", None)
            _sig_obj["session"] = _sess
        _sig = json.dumps(_sig_obj, ensure_ascii=False, sort_keys=True, default=str)
        if _skipable and _LOOP.get("_status_sig") == _sig:
            return False
    try:
        tmp = STATUS_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        sysplat.replace_retry(tmp, STATUS_PATH)
        if _sig is not None:
            _LOOP["_status_sig"] = _sig
        _LOOP["_status_write_ts"] = now
        return True
    except Exception:
        return False


def _read_control_raw():
    """control.json 的 mtime 缓存读取，read_control / _peek_stop_control 共用。

    文件没变就直接吃缓存，主循环每轮都调也不再白 open。
    文件不存在时缓存哨兵 "__missing__"——建出来的那一拍 stat 会变，立刻重读（P0-2）。
    """
    try:
        st = os.stat(CONTROL_PATH)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = "__missing__"
    c = _CTL.get("_ctl_cache")
    if c and c.get("key") == key:
        return c.get("data")
    data = None
    if key != "__missing__":
        try:
            with open(CONTROL_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = None
    _CTL["_ctl_cache"] = {"key": key, "data": data}
    return data


def read_control():
    d = _read_control_raw()
    if not isinstance(d, dict):
        return None
    try:
        ts = float(d.get("ts", 0))
        if ts > _CTL["seen"]:
            _CTL["seen"] = ts
            return d.get("cmd")
    except Exception:
        pass
    return None


def _wait_reload_or_cmd(cdp, max_sec=8.0):
    """reload / navigate 之后的等待：能被停止指令打断，页面就绪就提前继续。

    以前是整段 `time.sleep(8)`，用户点停止也要干等满 8 秒（P2-8）。
    只 peek 不消费 control.json —— 指令留给主循环去执行。
    """
    t0 = time.time()
    while time.time() - t0 < float(max_sec):
        if _STOP_REQ.get("v"):
            return False
        d = _read_control_raw()
        if isinstance(d, dict):
            try:
                if float(d.get("ts", 0) or 0) > _CTL["seen"] and (d.get("cmd") or "").strip():
                    return False
            except Exception:
                pass
        if time.time() - t0 >= 2.0:
            try:
                r = cdp.call("Runtime.evaluate", {
                    "expression": (
                        "document.readyState==='complete'&&"
                        "!!(document.querySelector('video,audio')||"
                        "document.querySelector('.activity__wrap,.studentCard,"
                        "[class*=\"activity-item\"],.pptThumbsSwiper,#catalog'))"
                    ),
                    "returnByValue": True}, timeout=6)
                if ((r or {}).get("result") or {}).get("value"):
                    return True
            except Exception:
                pass
        time.sleep(0.8)
    return True


def prime_control():
    """启动时把 control.json 里的“选标签页/切平台”先收好。

    面板的 select/switch 是“先把驱动拉活，再把命令写进去”：写入发生在驱动还在
    启动的过程中。以前 _CTL["seen"] 在 attach 之后才设成 time.time()，那些命令的
    时间戳永远比它旧，直接被当垃圾扔了——表现为驱动刚拉起来的那次，看的不是你
    点的那个标签页（诊断为启动吞命令，2026-10-24 修复）。旧时间戳依然只当"读过了"
    处理，避免历史命令在启动时重放。
    2026-10-24 补充：select/switch 只有 60 秒以内的新鲜指令才补发。以前不过期，
    上次看板点过的“切到某平台”会永远留在文件里，每次开机都被重放一遍——
    智能识别开机选好的平台会被这条陈年指令拽走（相当于白识别）。
    面板真实点击距离拉起驱动最多一两秒，60 秒窗口不可能误伤真实意图。
    """
    try:
        with open(CONTROL_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        _CTL["seen"] = float(d.get("ts", 0) or 0)
        _cmd = (d.get("cmd") or "").strip()
        # 复活时继承"用户想要的暂停状态"：暂停是用户的意图，不能被一次驱动重启
        # 抹掉（页面卡两分钟 → 看门狗杀掉重拉 → 自己开刷，诊断为复活丢暂停，
        # 2026-10-25 修复）。只有看门狗复活（带 AUTOPLAY_RESUME_KEY）才继承；
        # 面板上亲手点"开始刷课"拉起的进程一律按"要跑"处理，别被旧状态卡住。
        _desired = (d.get("desired") or "").strip().lower()
        if _desired in ("paused", "running") and os.environ.get("AUTOPLAY_RESUME_KEY"):
            _CTL["paused"] = (_desired == "paused")
            _CTL["reason"] = "手动暂停" if _CTL["paused"] else ""
            if _CTL["paused"]:
                log("[启动] 复活时继承上次的暂停状态（面板点「继续」才会开刷）")
        if _cmd.startswith(("select:", "switch:")):
            try:
                _age = time.time() - float(d.get("ts", 0) or 0)
            except Exception:
                _age = 1e9
            if _age <= 60:
                _CTL["_startup_cmd"] = _cmd
            else:
                log("[启动] 纸条里的旧指令 %s 已过 %s 分钟，当过期丢弃（开机自己挑平台）"
                    % (_cmd[:24], max(1, int(_age // 60))))
    except Exception:
        _CTL["seen"] = 0


def notify(title, msg):
    """桌面通知（macOS osascript / Windows toast）；失败静默，不影响主循环。"""
    sysplat.notify(title, msg)


def push(title, msg, level="info"):
    """桌面 + 手机一起发。level: info / warn / alert（alert 会穿透专注模式）。

    通知弹窗在 macOS 上可能被系统静默吞掉（后台脚本没拿到"允许通知"授权
    时连报错都没有），所以 alert 级同时补两道保底：响一声 + 弹一个
    需要点"知道了"的系统对话框（对话框不走通知中心，弹得出这点已实测）。
    手机这头完全取决于 notify.json 里填了哪个通道；没填就只弹桌面。
    任何失败都吞掉 —— 通知不能反过来搞挂刷课。
    """
    try:
        if str(level or "").lower() == "alert":
            sysplat.play_alert_sound()
            sysplat.alert_dialog(_title(), (title + "：" if title else "") + "\n" + msg)
        notify(_title(), msg)
    except Exception:
        pass
    try:
        pname = ADP.name if ADP else ""
        head = "挂机助手 · " + pname if pname else "挂机助手"
        netnotify.send("%s · %s" % (head, title), msg, level=level)
    except Exception:
        pass


def alert_remind(min_gap=600):
    """被拦下/页面坏了挂起期间，每 min_gap 秒（默认 10 分钟）再喊一次。

    第一条提醒人可能正睡着或手机静音，只喊一次等于没喊；后面每次带上
    次数编号，手机推送去重也不会把它当重复消息扔掉。调用前提：
    _LOOP["alert"] 已创建好（首次提醒发生在创建处，不走这里）。
    """
    now = time.time()
    if now - (_LOOP.get("_alert_push_ts") or 0) < min_gap:
        return
    _LOOP["_alert_push_ts"] = now
    n = (_LOOP.get("_alert_push_n") or 0) + 1
    _LOOP["_alert_push_n"] = n
    a = _LOOP.get("alert") or {}
    msg = "还停着没恢复，需要人去浏览器窗口处理（第 %d 次提醒）：%s" % (n, a.get("text") or "")
    notify(_title(), msg)
    push("还没人处理（第 %d 次）" % n, msg, level="alert")


FRAME_ALERT_RE = driver_risk.FRAME_ALERT_RE
FRAME_BROKEN_RE = driver_risk.FRAME_BROKEN_RE
RELOAD_MAX = driver_risk.RELOAD_MAX
_ALERT_SCAN = driver_risk._ALERT_SCAN
GATE_URL_RE = driver_risk.GATE_URL_RE


def _all_frames(cdp):
    """转发到 driver_frames.all_frames。"""
    return driver_frames.all_frames(cdp)


def _run_alert_js(cdp, ctx_id=None):
    """转发到 driver_risk.run_alert_js。"""
    return driver_risk.run_alert_js(cdp, ALERT_JS, ctx_id=ctx_id)


def check_alert(cdp, contexts=None, frames=None):
    """转发到 driver_risk.check_alert。"""
    return driver_risk.check_alert(cdp, ALERT_JS, contexts=contexts, frames=frames, all_frames_fn=_all_frames)


def check_broken(cdp, frames=None):
    """转发到 driver_risk.check_broken。"""
    return driver_risk.check_broken(cdp, frames=frames, all_frames_fn=_all_frames)


def check_mobile_gate(cdp):
    """转发到 driver_risk.check_mobile_gate。"""
    return driver_risk.check_mobile_gate(cdp)


def grab_shot(cdp, tag="alert"):
    """转发到 driver_risk.grab_shot。"""
    return driver_risk.grab_shot(cdp, HERE, tag=tag, log_fn=log)


PACES = driver_advance.PACES
REST_SECTION = driver_advance.REST_SECTION
REST_BREAK = driver_advance.REST_BREAK
REST_COURSE = driver_advance.REST_COURSE
REST_EVERY = driver_advance.REST_EVERY

SETT_PATH = os.path.join(HERE, "settings.json")
_SETT_CACHE = {"key": object(), "data": {}}

RISK_PATH = os.path.join(HERE, "risk.json")
RISK_MAX_KEEP = driver_risk.RISK_MAX_KEEP
_RISK_CACHE = {"key": object(), "data": {"records": []}}


def risk_state():
    """转发到 driver_risk.risk_state。"""
    return driver_risk.risk_state(RISK_PATH, _RISK_CACHE)


def _risk_write():
    """转发到 driver_risk.risk_write。"""
    return driver_risk.risk_write(RISK_PATH, _RISK_CACHE, sysplat.replace_retry)


def risk_note_open(code, plat, rate_eff, videos_done):
    """转发到 driver_risk.risk_note_open。"""
    return driver_risk.risk_note_open(
        RISK_PATH, _RISK_CACHE, sysplat.replace_retry, code, plat, rate_eff, videos_done, log_fn=log
    )


def risk_note_close():
    """转发到 driver_risk.risk_note_close。"""
    return driver_risk.risk_note_close(RISK_PATH, _RISK_CACHE, sysplat.replace_retry)


def risk_summary():
    """转发到 driver_risk.risk_summary。"""
    return driver_risk.risk_summary(RISK_PATH, _RISK_CACHE)


def load_settings():
    """settings.json（看板"设置"弹层落盘的用户偏好）。

    节奏档 / 倍速覆盖 / 是否允许出声。旧文件没有的字段一律回默认，
    不认识的字段忽略——设置项往后加不用改读的那边。按 mtime 缓存，
    主循环每轮调一次也不费 IO。
    """
    try:
        st0 = os.stat(SETT_PATH)
        key = (st0.st_mtime, st0.st_size)
    except OSError:
        # 文件不存在也要能命中缓存。以前这里写 None，而下面判断是
        # `key is not None and cache["key"]==key` —— 文件缺失时缓存 100% 失效，
        # 每轮 tick 都 open() 抛异常再洗一遍默认值（2026-12-13 效率审查 P0-2）。
        key = "__missing__"
    if _SETT_CACHE["key"] == key:
        return _SETT_CACHE["data"]
    d = {}
    try:
        with open(SETT_PATH, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
        if not isinstance(d, dict):
            d = {}
    except Exception:
        d = {}
    # 非法值一边倒回默认，宁可慢一点也不刷崩
    try:
        r = float(d.get("rate") or 0)
        if not (0.5 <= r <= 2.0):
            r = 0.0
        d["rate"] = r
    except Exception:
        d["rate"] = 0.0
    d["allow_sound"] = bool(d.get("allow_sound", False))
    if d.get("pace") not in PACES:
        d["pace"] = "normal"
    # 任务点到手后的行为：finish=把尾巴看完（观感最像真人）；skip=一到点随机过几秒就走
    if d.get("finish_action") not in ("finish", "skip"):
        d["finish_action"] = "finish"
    d.setdefault("updated", "")
    _SETT_CACHE["data"] = d
    _SETT_CACHE["key"] = key
    return d


def target_rate():
    """当前生效的播放倍速：设置里挑了就用 TA 的；没挑就平台建议值。"""
    s = load_settings()
    if s.get("rate"):
        return float(s["rate"])
    try:
        return float(ADP.rate) if ADP else 2.0
    except Exception:
        return 2.0


# 把「目标倍速」告诉页面里的常驻脚本（inject_chx.js 读 window.__CX_RATE）。
# 以前这个变量全项目没人赋值，注入脚本只能按写死的 2 倍跑 —— 看板里选 1.5 等于没选。
RATE_ENV_JS = "try{window.__CX_RATE=%g;}catch(e){}"


def push_rate_env(cdp, contexts, rate, mark=True):
    """下发目标倍速：注册到"每个新文档"，并当场对各执行环境求值一次。

    注册用 identifier 记账、下次先删旧的再注册，换倍速不会越积越多。
    mark=False 时不动 _rate_pushed（attach 阶段 contexts 还没收集齐，
    要让主循环在环境就绪后再补一遍）。
    """
    old = _LOOP.pop("_rate_script_id", "")
    if old:
        try:
            cdp.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": old})
        except Exception:
            pass
    src = RATE_ENV_JS % float(rate)
    try:
        r = cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": src})
        sid = (r or {}).get("identifier")
        if sid:
            _LOOP["_rate_script_id"] = sid
    except Exception:
        pass
    for cid in [None] + list((contexts or {}).keys()):
        p = {"expression": src, "returnByValue": True}
        if cid is not None:
            p["contextId"] = cid
        try:
            cdp.call("Runtime.evaluate", p)
        except Exception:
            continue
    if mark:
        _LOOP["_rate_pushed"] = float(rate)
    return True


def pace_words():
    """给日志/看板一句话说清现在用的节奏。"""
    p = load_settings().get("pace") or "normal"
    return {"fast": "紧凑", "normal": "稳妥", "slow": "悠着点"}[p]


def settings_sound():
    return bool(load_settings().get("allow_sound"))


def _mark_advance():
    """转发到 driver_advance.mark_advance。"""
    return driver_advance.mark_advance(_LOOP, reset_catalog_fn=_reset_catalog_scan)


BACKFILL_LIMIT = driver_advance.BACKFILL_LIMIT


def _decide_move_on(fin_mode, confirm_now, vid_list, ratio_now, ended):
    """转发到 driver_advance.decide_move_on。"""
    return driver_advance.decide_move_on(fin_mode, confirm_now, vid_list, ratio_now, ended)


def _skip_names():
    """转发到 driver_advance.skip_names。"""
    return driver_advance.skip_names(_LOOP)


def _next_expr():
    """转发到 driver_advance.next_expr。"""
    return driver_advance.next_expr(NEXT_JS, _LOOP)


def _mark_section_skipped(name, reason=""):
    """转发到 driver_advance.mark_section_skipped。"""
    return driver_advance.mark_section_skipped(_LOOP, name, reason=reason)


def _try_backfill(cdp):
    """转发到 driver_advance.try_backfill。"""
    js = getattr(ADP, "BACKFILL_JS", "") if ADP else ""
    return driver_advance.try_backfill(cdp, js, _LOOP, click, log_fn=log, emit_fn=emit)


def _cfs_expr():
    """转发到 driver_advance.cfs_expr。"""
    js = getattr(ADP, "CLICK_FIRST_SECTION_JS", "") if ADP else ""
    return driver_advance.cfs_expr(js, _LOOP)


def _try_next_task(cdp):
    """转发到 driver_advance.try_next_task。"""
    js = getattr(ADP, "NEXT_TASK_JS", "") if ADP else ""
    return driver_advance.try_next_task(cdp, js, click, log_fn=log, emit_fn=emit)


def schedule_rest(kind="section"):
    """转发到 driver_advance.schedule_rest。"""
    return driver_advance.schedule_rest(_LOOP, load_settings(), kind=kind, pace_word_fn=pace_words, log_fn=log)


_CNS_CACHE = {"key": None, "names": {}}


def _course_names():
    """courses.json 里扫到的课程 courseId -> 名称,外加 course_names.json 手工登记表。

    主循环每轮都要查课名（tab_list 标注 / course_name 显示），两个 json 各读一遍
    会溅一地 IO —— 按文件 mtime 做缓存，变了才重读。
    """
    p1 = os.path.join(HERE, "courses.json")
    p2 = os.path.join(HERE, "course_names.json")

    def _mt(p):
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0

    key = (_mt(p1), _mt(p2))
    if _CNS_CACHE["key"] == key:
        return _CNS_CACHE["names"]
    names = {}
    try:
        with open(p1, "r", encoding="utf-8") as f:
            scanned = (json.load(f) or {}).get("scanned", []) or []
        names = {str(x.get("courseid", "")): (x.get("name") or "") for x in scanned}
    except Exception:
        names = {}
    try:
        with open(p2, "r", encoding="utf-8") as f:
            reg = json.load(f) or {}
        if isinstance(reg, dict):
            for k, v in reg.items():
                if isinstance(v, str) and v.strip() and k not in ("说明", "例子"):
                    names[str(k)] = v.strip()
    except Exception:
        pass
    _CNS_CACHE["key"] = key
    _CNS_CACHE["names"] = names
    return names


# 从页面上认课名：先按常见位置找，找不到再退回页面标题（学习通的通用标题“学生学习页面”会被拒掉）
COURSE_NAME_JS = """(function(){
  var sels = ['.course-name','.course_name','#courseName','.course-title','.coursename',
              '.courseinfo .name','.crumb .name','.bread .name','.path .name',
              '#courseTitle','.courseInfo .name','.info .name','.layui-nav .cName'];
  for (var i=0;i<sels.length;i++){
    var e = document.querySelector(sels[i]);
    if (e){ var t = (e.textContent||'').trim(); if (t) return t; }
  }
  return (document.title||'').trim();
})()"""


def tab_label(adp, url, title):
    """给一个标签页起人话名字：课名优先（course_names 里登记过的），
    其次清洗过还没被拒掉的标题（“学生学习页面”这种会被拒），最后回“课程页”。
    """
    sig = ""
    try:
        sig = (adp.tab_sig(url) if adp else "") or ""
    except Exception:
        sig = ""
    if sig:
        nm = _name_looks_real(_course_names().get(str(sig), ""))
        if nm:
            return nm
    return _name_looks_real(_cleanup_course_name(title)) or "课程页"


def _cleanup_course_name(t):
    """标题常带站点后缀（“高等数学 - 优课联盟”），把站点尾巴剥掉。"""
    t = str(t or "").strip()
    if not t:
        return ""
    parts = re.split(r"\s+[-—|]\s+", t)
    if len(parts) > 1:
        if any(re.search(r"优课|学习通|超星|MOOC|mooc|平台|课堂|在线", p) for p in parts[1:]):
            t = parts[0]
    return t.strip()


def _name_looks_real(s):
    """像课名：有汉字/字母、不太长、不是纯数字、不含页面杂词。"""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if not s or len(s) > 60:
        return ""
    if re.fullmatch(r"[0-9\s.\-#/·]+", s):
        return ""
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", s):
        return ""
    if re.search(r"学生学习|挂机|登录|新建标签|播放中|http", s):
        return ""
    # 平台名 / 宣传语不是课名。2026-11-12：优课课程页的 title 是
    # 「优课在线——共建共享，学分互认」，COURSE_NAME_JS 找不到课名元素就退回
    # title，于是这个平台名被当成课名写进名字表 —— 两门不同的课都叫
    # 「优课在线-专注在线教育 专注高等教育」，看板上根本分不清是哪个。
    if re.search(r"优课在线|共建共享|学分互认|专注在线教育|超星尔雅|尔雅通识", s):
        return ""
    return s


def _upsert_course_scan(courseid, name):
    """把认出来的课名补进 courses.json 的名册（scanned）。

    这个文件以前只有读、没有写 —— 名册永远停在上一次手工扫描的快照，新加的课
    在看板右侧课程表里根本不出现（诊断于 2026-10-25）。这里只增量补一条：
    按 courseid 去重，已有条目的老师/班级一律保留，只补空名字。
    """
    cid = str(courseid or "").strip()
    nm = (name or "").strip()
    if not cid or not nm:
        return
    p = os.path.join(HERE, "courses.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    scanned = d.get("scanned")
    if not isinstance(scanned, list):
        scanned = []
    hit = None
    for x in scanned:
        if isinstance(x, dict) and str(x.get("courseid", "")) == cid:
            hit = x
            break
    if hit is None:
        scanned.append({"courseid": cid, "name": nm, "teacher": ""})
    elif not str(hit.get("name") or "").strip():
        hit["name"] = nm
    else:
        return                       # 已有名字：一个字都不动
    d["scanned"] = scanned
    d["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = p + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    sysplat.replace_retry(tmp, p)


def learn_course_name(cdp, sig):
    """页面里认出的课名登记到 course_names.json。
    只填“还没有名字”的键：你手写登记过的名字永远不会被自动覆盖。"""
    key = str(sig or "")
    if not key:
        return
    try:
        r = cdp.call("Runtime.evaluate", {"expression": COURSE_NAME_JS, "returnByValue": True})
        nm = _cleanup_course_name((r or {}).get("result", {}).get("value") or "")
        nm = _name_looks_real(nm)
        if not nm:
            return
        try:
            with open(os.path.join(HERE, "course_names.json"), "r", encoding="utf-8") as f:
                reg = json.load(f) or {}
        except Exception:
            reg = {}
        if not isinstance(reg, dict):
            reg = {}
        if reg.get(key) not in (None, ""):
            # 名字早就登记过，但名册里可能缺这门课（老版本不写 courses.json），补一条
            _upsert_course_scan(key, reg.get(key))
            return
        reg[key] = nm
        tmp = os.path.join(HERE, "course_names.json.%d.tmp" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(reg, f, ensure_ascii=False, indent=2)
        sysplat.replace_retry(tmp, os.path.join(HERE, "course_names.json"))
        _LOOP["course_name"] = nm
        _upsert_course_scan(key, nm)      # 名册同步补一条，看板课程表才看得见新加的课
        log("[课名] 已从页面识别并登记:", nm, "(" + key + ")")
        emit("已识别课程名:" + nm)
    except Exception:
        pass


def _plain_title(s):
    """标题删掉数字/标点后什么都不剩 = 平台占位项（章节没名字）。"""
    return re.sub(r"[\d\s.·：:、,\-—_]+", "", str(s or "")) == ""


def build_tasks(mem, failures):
    tasks = []
    cur = (mem or {}).get("current", "")
    for s in (mem or {}).get("sections", []) or []:
        name = s.get("n", "")
        if s.get("done"):
            state, reason = "done", ""
        elif QUIZ_RE.search(name):
            state, reason = "manual", "测验/作业,需要人工处理"
        elif name == cur:
            state, reason = "in_progress", ""
        elif name in failures:
            # 只有「平台自己没给名字、驱动又确认加载不出来」的占位项才自动忽略；
            # 有正经名字的小节哪怕失败过也保留原样，等待重试。
            if _plain_title(name):
                state, reason = "ignored", "平台占位项(章节没名字)· 已自动确认忽略"
            else:
                state, reason = "failed", failures.get(name, "")
        else:
            state, reason = "pending", ""
        tasks.append({"name": name, "state": state, "reason": reason})
    return tasks


def write_tasks(mem, failures, sig=None, platform=None):
    """任务按『课程』分组写到 tasks.json,不同课程不串在一起。

    groups 里每项 = 一门课的全部小节(key=courseId,name=课名,platform=平台)。
    旧版是所有课糊成的一条平表,第一次跑会尽量按 memory 拆回各课,拆不动的
    进『旧记录』组;之后每门课刷的时候自己那组会整体刷新。
    """
    try:
        names = _course_names()
        # 3 秒一调，绝大多数轮次内容一模一样 —— 先比签名，没变就不落盘。
        # tasks.json 现在 80KB 上下，以前每轮读旧文件 + 全量重写一遍
        # （诊断为任务表写盘过量，2026-10-25 优化）。文件被外部删掉时强制重写。
        _secs = (mem or {}).get("sections") or []
        _key = (str(sig or ""), (mem or {}).get("current", ""),
                tuple((s.get("n", ""), bool(s.get("done"))) for s in _secs),
                tuple(sorted((str(k), str(v)) for k, v in (failures or {}).items())),
                str(_LOOP.get("course_name") or ""), str(platform or ""),
                tuple(sorted(names.items())))
        if _LOOP.get("_tasks_sig") == _key and os.path.isfile(TASKS_PATH):
            return
        # 签名在写盘成功之后才记（和 write_progress 一致）：提前记的话，Windows 上
        # 杀软/索引短暂占用导致 replace 失败时，同内容会一直被跳过，任务表永远停在旧版本。
        ckey = str(sig or "") or "default"
        cgroup = {
            "key": ckey,
            "name": names.get(str(sig or ""), "") or (_LOOP.get("course_name") or "") or "当前课程",
            "platform": platform or _LOOP.get("platform", ""),
            "current": (mem or {}).get("current", ""),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tasks": build_tasks(mem, failures),
        }
        # quiz/homework sections are never "failed"; they need manual handling
        for t in cgroup["tasks"]:
            if QUIZ_RE.search(t.get("name", "")) and t.get("state") == "failed":
                t["state"] = "manual"
                t["reason"] = "测验/作业,需要人工处理"
        old = None
        try:
            with open(TASKS_PATH, "r", encoding="utf-8") as f:
                old = json.load(f) or {}
        except Exception:
            old = None
        groups = []
        if old and isinstance(old.get("groups"), list):
            for g in old["groups"]:
                if isinstance(g, dict) and g.get("key") not in (None, "", cgroup["key"]):
                    groups.append(g)
        elif old and old.get("tasks"):  # 旧版平表:按名字对回 memory 里各课,拆不动的留"旧记录"
            known = {}
            try:
                with open(PERSIST_PATH, "r", encoding="utf-8") as f:
                    for k, c in ((json.load(f) or {}).get("courses", {}) or {}).items():
                        nms = set(c.get("done_sections", {}) or {}) | set(c.get("failures", {}) or {})
                        for n in nms:
                            known.setdefault(n, k)
            except Exception:
                pass
            misc = []
            for t in old.get("tasks", []) or []:
                k = known.get(t.get("name", ""))
                if k:
                    g = next((g for g in groups if g["key"] == k), None)
                    if not g:
                        g = {"key": k, "name": names.get(str(k), "") or "",
                             "platform": "", "current": "", "updated": old.get("updated", ""),
                             "tasks": []}
                        groups.append(g)
                    g["tasks"].append(t)
                else:
                    misc.append(t)
            # 名字对不上的,再按章节号归:比如“10.6 第10章测验”归到有小节“10.x”的那门课。
            # 小数编号("1.1")只归到同样用小数编号的组,避免和“1 第一讲”这种课串号。
            for t in list(misc):
                m2 = re.match(r"\s*(\d+(?:\.\d+)?)", t.get("name", ""))
                if not m2:
                    continue
                base = m2.group(1).split(".")[0]
                pat = (r"\s*%s\." % re.escape(base)) if "." in m2.group(1) \
                    else (r"\s*%s(\s|第)" % re.escape(m2.group(1)))
                g2 = next((g for g in groups
                           if g["key"] != "_legacy"
                           and any(re.match(pat, x.get("name", "")) for x in g.get("tasks", []))), None)
                if g2 is not None:
                    if t.get("state") == "in_progress":
                        t["state"] = "pending"
                    g2["tasks"].append(t)
                    misc.remove(t)
            misc.sort(key=lambda t: t.get("name", ""))
            if misc:
                groups.append({"key": "_legacy", "name": "旧记录(没分到课)", "platform": "",
                               "current": "", "updated": old.get("updated", ""),
                               "tasks": misc})
        # 同内容的无名/占位组只留一份（像「当前课程/default」这种陈旧组）。
        # 比对只看小节名字：占位组的状态总是有过期的，按状态比会漏掉真重复。
        def _gsig(g):
            return "|".join(t.get("name", "") for t in g.get("tasks", []))
        def _placeholder(g):
            return (not g.get("name")) or g.get("name") == "当前课程" \
                or str(g.get("key", "")) == "default"
        seen_sig = set()
        kept = [None] * len(groups)
        for idx, g in enumerate(groups):
            if _placeholder(g):
                continue
            seen_sig.add(_gsig(g))
            kept[idx] = g
        for idx, g in enumerate(groups):
            if kept[idx] is None and _placeholder(g):
                s = _gsig(g)
                if s not in seen_sig:
                    seen_sig.add(s)
                    kept[idx] = g
        groups = [g for g in kept if g is not None]
        for g in groups:
            g.setdefault("name", "")
            g.setdefault("platform", "")
            g.setdefault("key", "unknown")
        # “旧记录”组里,名字已经在某个课程组里出现的,去掉,免得两边都显示
        lg = next((g for g in groups if g["key"] == "_legacy"), None)
        if lg:
            seen = {t.get("name", "") for g in groups if g is not lg for t in g.get("tasks", [])}
            lg["tasks"] = [t for t in lg.get("tasks", []) if t.get("name", "") not in seen]
            if not lg["tasks"]:
                groups.remove(lg)
        # 当前课排最前,其余按最后更新时间倒序
        groups.insert(0, cgroup)
        groups[1:] = sorted(groups[1:], key=lambda g: g.get("updated") or "", reverse=True)
        flat = [t for g in groups for t in g.get("tasks", [])]
        failures = {k: v for k, v in (failures or {}).items() if not QUIZ_RE.search(k)}
        data = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "current": (mem or {}).get("current", ""),
                "platform": platform or _LOOP.get("platform", ""),
                "groups": groups,
                "tasks": flat,
                "failures": failures}
        tmp = TASKS_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        sysplat.replace_retry(tmp, TASKS_PATH)
        _LOOP["_tasks_sig"] = _key
        _LOOP["tasks"] = flat
        _LOOP["task_groups"] = groups
    except Exception:
        pass


def save_memory(sig, href, section, mem, failures):
    """Per-course memory: last position + completed sections, persisted across restarts."""
    try:
        key = sig or "default"
        # 同样先比签名：这份文件 3 秒一写，内容几乎每轮都一样
        # （诊断为进度文件写盘过量，2026-10-25 优化）。
        _secs = (mem or {}).get("sections") or []
        _sig = (key, section or "", href or "",
                tuple(s.get("n", "") for s in _secs if s.get("done")),
                tuple(sorted((str(k), str(v)) for k, v in (failures or {}).items())),
                tuple(s.get("n", "") for s in _secs))
        if _LOOP.get("_mem_sig") == _sig and os.path.isfile(PERSIST_PATH):
            return
        data = {}
        try:
            with open(PERSIST_PATH, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
        except Exception:
            data = {}
        courses = data.setdefault("courses", {})
        key = sig or "default"
        c = courses.setdefault(key, {})
        if section:
            c["last_section"] = section
        if href:
            c["last_hash"] = href
        c["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        done = c.setdefault("done_sections", {})
        for s in (mem or {}).get("sections", []) or []:
            if s.get("done"):
                done[s.get("n", "")] = True
        # failures 是全局收集的，直接整份写会让每门课都背上一堆不属于自己的失败记录
        # （垃圾串课就是这么来的）。只记本课出现过的小节。
        known = {s.get("n", "") for s in (mem or {}).get("sections", []) or []} | set(done)
        c["failures"] = {k: v for k, v in (failures or {}).items() if k in known}
        tmp = PERSIST_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        sysplat.replace_retry(tmp, PERSIST_PATH)
        # 写成功才记签名：写失败（Windows 文件被占用等）时下一轮还要重试，
        # 提前记会让「已完成的小节」永远落不了盘。
        _LOOP["_mem_sig"] = _sig
    except Exception:
        pass


def write_progress(mem):
    """写 progress.json（当前课程目录与进度快照），内容没变且文件存在时跳过写盘。"""
    if not mem:
        return False
    try:
        sig = json.dumps(mem, ensure_ascii=False, sort_keys=True, default=str)
        if _LOOP.get("_progress_sig") == sig and os.path.isfile(MEMORY_PATH):
            return False
        payload = dict(mem)
        payload["ts_str"] = time.strftime("%Y-%m-%d %H:%M:%S")
        tmp = MEMORY_PATH + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        sysplat.replace_retry(tmp, MEMORY_PATH)
        _LOOP["_progress_sig"] = sig
        return True
    except Exception:
        return False


def _ensure_injected(cdp, contexts, state, guard, inject_js):
    """按上下文增量检查并注入页面脚本，稳定期不再每轮扫全部 context。"""
    if not guard or not inject_js:
        return 0, 0
    if state.get("guard") != guard:
        state.clear()
        state["guard"] = guard
    ok_cids = state.setdefault("ok_cids", set())
    fail_counts = state.setdefault("fail_counts", {})
    live_cids = set(contexts.keys())
    for cid in list(ok_cids):
        if cid not in live_cids:
            ok_cids.discard(cid)
    for cid in list(fail_counts.keys()):
        if cid not in live_cids:
            fail_counts.pop(cid, None)

    ctx_sig = tuple(sorted(live_cids))
    ctx_changed = (state.get("ctx_sig") != ctx_sig)
    checked = 0
    injected = 0

    if (not state.get("default_ok")) or ctx_changed:
        checked += 1
        try:
            r0 = cdp.call("Runtime.evaluate", {"expression": "window.%s?1:0" % guard, "returnByValue": True})
            if r0 and r0.get("result", {}).get("value"):
                state["default_ok"] = True
            else:
                ir0 = cdp.call("Runtime.evaluate", {"expression": inject_js, "returnByValue": True})
                if ir0 is not None and not ir0.get("exceptionDetails"):
                    state["default_ok"] = True
                    injected += 1
                    log("injected into default context")
        except Exception:
            pass

    for cid in ctx_sig:
        if cid in ok_cids or fail_counts.get(cid, 0) >= 3:
            continue
        checked += 1
        try:
            r = cdp.call("Runtime.evaluate", {"expression": "window.%s?1:0" % guard,
                                               "contextId": cid, "returnByValue": True})
            if r and r.get("result", {}).get("value"):
                ok_cids.add(cid)
                fail_counts.pop(cid, None)
            else:
                ir = cdp.call("Runtime.evaluate", {"expression": inject_js, "contextId": cid,
                                                   "returnByValue": True})
                if ir is not None and not ir.get("exceptionDetails"):
                    ok_cids.add(cid)
                    fail_counts.pop(cid, None)
                    injected += 1
                else:
                    fail_counts[cid] = fail_counts.get(cid, 0) + 1
        except Exception:
            fail_counts[cid] = fail_counts.get(cid, 0) + 1

    state["ctx_sig"] = ctx_sig
    return checked, injected


def _should_scan_catalog(st, now, last_scan_ts, next_gap, loop_state=None, resume_done=True, paused=False):
    """判断本轮是否需要扫描整门课目录与进度（稳定播放时降频到 12~15 秒）。"""
    lp = loop_state if loop_state is not None else _LOOP
    if not last_scan_ts:
        return True
    if not lp.get("memory") or not lp.get("course") or not lp.get("course_name"):
        return True
    if (not resume_done) or (not lp.get("resume_checked")):
        return True
    if paused or (not st):
        return True
    if lp.get("play_state") != "playing":
        return True
    if st.get("ended") or lp.get("verify") or lp.get("advance_need_play"):
        return True
    if now - (lp.get("advance_ts") or 0) < 20:
        return True
    if (lp.get("memory") or {}).get("current_done"):
        return True
    cur_hash = (st.get("hash") or "")
    if cur_hash and cur_hash != (lp.get("_catalog_scan_hash") or ""):
        return True
    try:
        d = float(st.get("d") or 0)
        t = float(st.get("t") or 0)
        if d > 0 and (t / d >= 0.85 or (d - t) <= 25.0):
            return True
    except Exception:
        pass
    gap = float(next_gap or STABLE_SCAN_MIN)
    return (now - float(last_scan_ts)) >= gap


def click(cdp, x, y):
    x, y = round(float(x), 1), round(float(y), 1)
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    time.sleep(random.uniform(0.04, 0.12))
    cdp.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y,
             "button": "left", "buttons": 1, "clickCount": 1})
    time.sleep(random.uniform(0.05, 0.11))
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y,
             "button": "left", "buttons": 0, "clickCount": 1})


def _click_coord(cdp, coord):
    """按脚本返回的坐标点击；坐标落在视口外时退化成页内直点。

    2026-10-25 22:57 现场：NEXT_JS 对 15.2.7 返回 y=1010，而视口只有 997 ——
    鼠标事件被派发到窗口外，页面毫无反应，驱动却以为“点过了”，于是死等。
    越界且脚本给了 sel 就直接在页里 .click()，事件照常冒泡到 SPA 的监听上。
    """
    if not coord or not coord.get("x"):
        return False
    x, y = float(coord["x"]), float(coord["y"])
    try:
        vp = cdp.call("Runtime.evaluate",
                      {"expression": "JSON.stringify([innerWidth,innerHeight])",
                       "returnByValue": True})
        iw, ih = json.loads((vp or {}).get("result", {}).get("value") or "[0,0]")
    except Exception:
        iw, ih = 0, 0
    if iw and ih and (x < 2 or y < 2 or x > iw - 2 or y > ih - 2):
        sel = coord.get("sel") or ""
        log("[点击] 目标在视口外(%.0f,%.0f / %.0fx%.0f)%s"
            % (x, y, iw, ih, "，改用页内直点 " + sel if sel else ""))
        if sel:
            try:
                # 雨课堂目录条目点外层容器不跳转（列表行只是布局，真正带跳转的是
                # 标题/链接/内容块）。这里按「最像入口的」顺序逐个派发完整事件序列，
                # 比只点根节点可靠（2026-12-11 实测 .activity__wrap.click() 无效）。
                r = cdp.call("Runtime.evaluate", {"expression":
                    "(function(){var root=document.querySelector(%s);if(!root)return 'no';"
                    "var c=[root.querySelector('.posCatalog_name'),root.querySelector('a[href]'),"
                    "root.querySelector('.content-box'),root.querySelector('.title'),"
                    "root.querySelector('.thumbImg-container'),root];"
                    "for(var i=0;i<c.length;i++){var e=c[i];if(!e)continue;"
                    "try{var r=e.getBoundingClientRect();if(r.width<=0||r.height<=0)continue;"
                    "e.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true,view:window}));"
                    "e.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,cancelable:true,view:window}));"
                    "e.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window}));"
                    "return 'ok';}catch(x){}}return 'no';})()"
                    % json.dumps(sel), "returnByValue": True})
                if (r or {}).get("result", {}).get("value") == "ok":
                    return True
            except Exception:
                pass
        return False
    click(cdp, x, y)
    return True


# 把“视频 frame 里的坐标”换算成顶层视口坐标：学习通弹题/继续播放按钮坐标来自
# 视频 iframe，而鼠标事件按顶层视口发，不换算必然点偏（点去别的章节最坏发生）。
_FRAME_OFFSET_JS = ("(function(){var x=0,y=0,w=window;try{while(w&&w!==w.top){var f=w.frameElement;"
                    "if(!f)break;var r=f.getBoundingClientRect();x+=r.left;y+=r.top;"
                    "w=f.ownerDocument.defaultView||null;}}catch(e){}return JSON.stringify({x:x,y:y});})()")


def click_video_ctx(cdp, x, y):
    """click 的 iframe 感知版：在视频 frame 里返回的坐标先加上 frame 相对顶层的偏移。"""
    if _LOOP.get("vid_ctx"):
        try:
            r = _eval_video(cdp, _FRAME_OFFSET_JS)
            v = (r or {}).get("result", {}).get("value")
            d = json.loads(v) if v else {}
            x += float(d.get("x") or 0)
            y += float(d.get("y") or 0)
        except Exception:
            pass
    click(cdp, x, y)


def setup(cdp, contexts):
    # 注意：Runtime.executionContextCreated 的 params 形如 {"context": {"id": 3, ...}}，
    # 早前版本误取 params["id"]，导致 contexts 永远是空的 —— iframe 平台（学习通）因此
    # 完全无法工作（只在默认 context 里注入）。这里按 CDP 规范取 context.id。
    def on_ctx(params, obj=None):
        ctx = (params or {}).get("context") or {}
        # 只登记主世界。调试工具（Page.createIsolatedWorld 等）会创建 isolated 上下文，
        # 它们共享同一份 DOM（STATUS_JS 也会命中同一个 <video>），如果把它们记进 contexts，
        # 暂停/静音/倍速会发到隔离世界——window.__CX_HOLD 标记主世界看不见，暂停会被自动续播脚本秒解除。
        aux = ctx.get("auxData") or {}
        if aux.get("type") == "isolated":
            return
        cid = ctx.get("id", params.get("id") if params else None)
        if cid is not None:
            # 只登记，不要在这里调 cdp.call —— 回调跑在读线程上，同步调用会自己等自己（死锁）。
            # 注入由主循环统一做（见 main 里的 contexts 遍历）。
            contexts[cid] = ctx

    def on_destroyed(params, obj=None):
        params = params or {}
        contexts.pop(params.get("executionContextId", params.get("id")), None)

    cdp.on("Runtime.executionContextCreated", on_ctx)
    cdp.on("Runtime.executionContextDestroyed", on_destroyed)
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    return on_ctx, on_destroyed


def _resync_contexts(cdp, contexts):
    """让浏览器把当前所有执行上下文重放一遍（自愈用）。

    长跑进程里 CDP 会话会漏掉 executionContextCreated（重连、整页重载之后最典型）：
    驱动手里全是已经销毁的 contextId，STATUS_JS 逐个抛 "Cannot find context" 又都被
    内层 except 吞掉 → st 永远是 None，日志只剩「没有课程目录 / 连续无视频」，可浏览器
    里视频好好挂着（2026-10-27 现场：20:30 重连后 1 小时 45 分钟一次都没认出视频，
    重启进程立刻恢复）。
    Runtime.disable + Runtime.enable 会让 Chrome 重新发一遍全部上下文（实测 40 个全回来；
    只发 enable 不重放）。
    """
    try:
        cdp.call("Runtime.disable")
    except Exception:
        pass
    try:
        contexts.clear()
    except Exception:
        pass
    out = None
    try:
        out = cdp.call("Runtime.enable")
    except Exception:
        pass
    _LOOP["vid_ctx"] = None
    _reset_inject_state()
    return out


_INTERNAL_SCAN_HINTS = (
    "mooc2-ans/visit/interaction",
)
_LOGIN_URL_HINTS = (
    "passport2.",
    "passport.chaoxing",
    "/login",
    "/cas/login",
)


def _is_internal_scan_url(url):
    u = (url or "").lower()
    return bool(u) and any(h in u for h in _INTERNAL_SCAN_HINTS)


def _is_login_url(url):
    u = (url or "").lower()
    return bool(u) and any(h in u for h in _LOGIN_URL_HINTS)


def _page_tabs():
    """调试实例里所有可接管的网页标签（排除看板自身与后台进度扫描临时页）。"""
    try:
        tabs = [t for t in list_targets(PORT) if t.get("type") == "page"]
    except Exception:
        return []
    out = []
    for t in tabs:
        u = (t.get("url") or "").lower()
        if u.startswith(("http://127.0.0.1", "http://localhost")):
            continue
        if _is_internal_scan_url(u):
            continue
        out.append(t)
    return out


def tabs_by_platform():
    """{平台key: [tab, ...]}，只收 URL 认得出平台的标签。"""
    out = {}
    for t in _page_tabs():
        k = detect(t.get("url"))
        if k:
            out.setdefault(k, []).append(t)
    return out


def find_tab(platform=None, prefer_url=None):
    """挑一个可控制的标签页。

    platform 给了就只在那家的标签里挑（没有就返回 None，让调用方决定要不要开一个）；
    不给就全平台一起挑，命中 url_hints 的优先、再按 prefer_hints 排优先级。
    prefer_url 是"尽量留在原来的标签页"的提示。
    """
    tabs = _page_tabs()
    if platform:
        pool = [t for t in tabs if detect(t.get("url")) == platform]
        prefer = [h.lower() for h in getattr(get_by_key(platform) or object, "prefer_hints", ())]
    else:
        hint_list, prefer = [], []
        for a in all_adapters():
            hint_list.extend([h.lower() for h in a.url_hints])
            prefer.extend([h.lower() for h in getattr(a, "prefer_hints", ())])
        # 只认得出平台的标签页才接管。拿优课的选择器去糊别的站，比"没找到"更糟。
        pool = [t for t in tabs if any(h in (t.get("url") or "").lower() for h in hint_list)]
    if not pool:
        return None
    # 「可刷页」优先：按每个标签自己所属平台的适配器判断 is_brush，
    # 不再借用全局 ADP（冷启动或切平台前 ADP 是 None 或旧平台，会导致多标签误判）。
    # 明确三档：0=真课页 > 1=普通课程/首页 > 2=登录页（passport2 / /login）。
    def _is_brush(u):
        k = platform or detect(u)
        adp = get_by_key(k) if k else None
        if adp is not None:
            return bool(adp.is_brush(u))
        _brush = (ADP.brush_re if ADP else "") or ""
        return bool(_brush) and bool(re.search(_brush, u or "", re.I))

    def _tier(u):
        if _is_brush(u):
            return 0
        if not _is_login_url(u):
            return 1
        return 2

    if prefer_url:
        same = [t for t in pool if (t.get("url") or "") == prefer_url]
        if same and _is_brush(same[0].get("url")):
            return same[0]
        # 上次停的那一页不能刷（个人空间/登录页/课程列表）→ 不粘着它，往下走正常排序
    pool.sort(key=lambda t: (_tier(t.get("url")),
                             -sum(1 for p in prefer if p in (t.get("url") or "").lower()),
                             t.get("url") or ""))
    return pool[0]


def other_brush_tab(exclude_key=""):
    """另一家平台上真正能刷的标签页，返回 (平台key, tab)；没有返回 None。

    用于“当前这页没视频也没目录”的兜底：别抱着课程门户/列表页空等，
    旁边另一家开着真课页就去刷那家。只认 is_brush 的页面，不接管登录页/首页。
    """
    for t in _page_tabs():
        k = detect(t.get("url"))
        if not k or k == exclude_key:
            continue
        adp = get_by_key(k)
        if adp and adp.is_brush(t.get("url")):
            return k, t
    return None


PROBE_JS = r"""(function(){
  if (!window.__AP_HOOK) {
    window.__AP_HOOK = 1; window.__AP_ACT = 0;
    ['mousemove','mousedown','keydown','wheel','scroll','touchstart','pointerdown']
      .forEach(function(e){
        window.addEventListener(e, function(){ window.__AP_ACT = Date.now(); }, true);
      });
  }
  return JSON.stringify({vis: document.visibilityState, act: window.__AP_ACT || 0});
})()"""


def tab_probe(t):
    """(是否可见, 距离用户上次在这页操作过了几秒)。

    光看 visibilityState 不够：调试实例开两个窗口时，两个标签都报 visible，
    所以再挂一个输入探针 —— 真正有人在动的那个才配叫"当前标签"。
    act 为 0 表示这个页面还没被注入过探针（第一轮），当成很久以前。
    """
    try:
        c = connect(t["webSocketDebuggerUrl"])
    except Exception:
        return (False, 1e9)
    try:
        r = c.call("Runtime.evaluate", {"expression": PROBE_JS, "returnByValue": True}, timeout=3)
        v = json.loads((r or {}).get("result", {}).get("value") or "{}")
        act = v.get("act") or 0
        age = (time.time() * 1000 - act) / 1000.0 if act else 1e9
        return (v.get("vis") == "visible", age)
    except Exception:
        return (False, 1e9)
    finally:
        try:
            c.ws.sock.close()
        except Exception:
            pass


def self_activity(cdp):
    """当前接管的标签页：用户多久以前在这里操作过（秒）。"""
    try:
        r = cdp.call("Runtime.evaluate", {"expression": PROBE_JS, "returnByValue": True}, timeout=3)
        v = json.loads((r or {}).get("result", {}).get("value") or "{}")
        act = v.get("act") or 0
        return (time.time() * 1000 - act) / 1000.0 if act else 1e9
    except Exception:
        return 1e9


def tab_visible(t):
    """这个标签页是不是用户眼前那个（active tab）。

    CDP 的 /json/list 不给"哪个是激活的"，只能连上去问 visibilityState。
    连一次几十毫秒，只在需要判断"用户是不是切走了"时才调。
    """
    try:
        c = connect(t["webSocketDebuggerUrl"])
    except Exception:
        return False
    try:
        r = c.call("Runtime.evaluate", {"expression": "document.visibilityState",
                                        "returnByValue": True}, timeout=3)
        return (r or {}).get("result", {}).get("value") == "visible"
    except Exception:
        return False
    finally:
        try:
            c.ws.sock.close()
        except Exception:
            pass


def pick_tab(platform):
    """在同平台的标签里挑最该刷的那个：真课页优先，其次用户眼前非登录页，最后登录页。"""
    pool = [t for t in _page_tabs() if detect(t.get("url")) == platform]
    if not pool:
        return None
    if len(pool) == 1:
        return pool[0]
    adp = get_by_key(platform)
    brush_pool = [t for t in pool if adp and adp.is_brush(t.get("url"))]
    # 用户正看着的如果是真课页（或当前没有真课页且不是登录页），优先接它
    for t in (brush_pool or [x for x in pool if not _is_login_url(x.get("url"))]):
        if tab_visible(t):
            return t
    return find_tab(platform=platform)


def first_target():
    """开机挑第一个接管的标签页：打分制，谁像“正在刷”接谁。

    以前是“挑第一个 visible 的”，但调试实例多开窗口时 CDP 的 visibilityState
    不可靠（代码里 tab_probe 注释就写了两个标签都报 visible），实际效果等于
    “按 /json/list 顺序拿第一个”——launcher 明确点了“学习通”，驱动照样接优课。
    现在打分（分数高者优先）：
      先分两档：is_brush（真在课页）永远排在“课程门户/个人空间/首页”这类
                非课页前面 —— 门户页没视频没目录，接了也只会空等，
                哪怕它正是“上次刷的那家”（2026-10-30 现场：学习通新版
                课程门户压过优课真课页，两家都不刷）。
      同档再看：+4 用户双击启动明确点过的平台（环境变量 AUTOPLAY_LAUNCH_KEY）；
                +3 上次开机刷的平台（status.json 里的 platform_key）；
                +4 启动器按"上次刷的那家"恢复（环境变量 AUTOPLAY_RESTORE_KEY）；
                +1/0 眼前可见探针 —— 只作最后决胜，不当主裁判。
    选谁必须写日志，让用户能看懂“为什么接了它”。

    注意：此函数只在“用户亲手启动”时调用。看门狗复活走 pick_first_target
    的续接分支，不进打分——复活的驱动不许换刷课目标。
    """
    tabs = [t for t in _page_tabs() if detect(t.get("url"))]
    if not tabs:
        return None
    launch_key = (os.environ.get("AUTOPLAY_LAUNCH_KEY") or "").strip().lower()
    launch_name = get_by_key(launch_key) if launch_key else None
    # 启动器按"上次刷的那家"恢复时会给这个变量：同分情况下它必须赢
    restore_key = (os.environ.get("AUTOPLAY_RESTORE_KEY") or "").strip().lower()
    last_key = ""
    try:
        with open(STATUS_PATH, "r", encoding="utf-8") as f:
            _st = json.load(f)
        last_key = (_st.get("platform_key") or "").strip().lower()
    except Exception:
        last_key = ""

    scored = []
    for t in tabs:
        k = detect(t.get("url"))
        adp = get_by_key(k)
        brush = bool(adp and adp.is_brush(t.get("url")))
        s = 3 if brush else 1
        why = "课页" if brush else "平台页"
        if launch_key and k == launch_key:
            s += 4
            why += "·你点过它"
        if restore_key and k == restore_key:
            s += 4
            why += "·上次就在刷它"
        if last_key and k == last_key:
            s += 3
            why += "·上次刷它"
        # 第一关键字是“是不是真课页”，第二才是加分。门户页分数再高也不接。
        # 可见性探针（tab_visible 每次新建 WebSocket）先不算——只对并列最高分决胜（P2-8）
        scored.append([1 if brush else 0, s, 0, why, k, t])
    # 档位降序、分数降序；同分保持列表原顺序（stable sort）
    scored.sort(key=lambda x: (-x[0], -x[1]))
    # 只有最高分并列时才逐个 tab_visible 决胜：多开标签时逐个建 WS 要多花数百毫秒
    if len(scored) > 1 and scored[0][:2] == scored[1][:2]:
        n_tie = 1
        while n_tie < len(scored) and scored[n_tie][:2] == scored[0][:2]:
            n_tie += 1
        for x in scored[:n_tie]:
            x[2] = tab_visible(x[5])
        scored[:n_tie] = sorted(scored[:n_tie], key=lambda x: -x[2])
    parts = []
    for _b, s, _vis, why, k, t in scored:
        nm = getattr(get_by_key(k), "name", k)
        parts.append("%s·%s(%d分)" % (nm, why, s))
    _b0, s0, _v0, why0, k0, t0 = scored[0]
    nm0 = getattr(get_by_key(k0), "name", k0)
    if launch_key:
        log("[智能启动] 你这台点的是「%s」: 候选 %s" %
            (getattr(launch_name, "name", launch_key), " | ".join(parts)))
    else:
        log("[智能启动] 候选 %s" % " | ".join(parts))
    log("[智能启动] 对齐选择: 接 %s (%d 分)" % (nm0, s0))
    return t0


def pick_first_target():
    """开机首标签页总入口：复活优先续接上次平台，用户亲手启动才打分。

    serve 每 8 秒把挂掉的驱动拉活（watchdog）。那是“复活”，不是“开机”——
    复活必须回到用户上次刷的那家，不许重新猜（否则刷完优课后自己退出 →
    复活 → 看到学习通课页开着就默默换目标，看着像程序随机跳）。
    复活的判据是 spawn_driver 打进环境的 AUTOPLAY_RESUME_KEY；
    面板点“开始刷课”的 spawn 不带这个变量，会走打分。
    """
    resume_key = (os.environ.get("AUTOPLAY_RESUME_KEY") or "").strip().lower()
    if resume_key and get_by_key(resume_key):
        t = find_tab(platform=resume_key)
        if t and get_by_key(resume_key).is_brush(t.get("url")):
            log("[复活] 看门狗重启，直接续「%s」（不重新挑页）" %
                getattr(get_by_key(resume_key), "name", resume_key))
            return t
        if t:
            # 上次那页已经不是课页（课程门户/个人空间/登录页/列表页）：
            # 抱着它只会空等。另一家开着真课页就接那家（2026-10-30）。
            _alt = other_brush_tab(resume_key)
            if _alt:
                log("[复活] 上次那页不是课页(%s)，改接「%s」的课页" %
                    ((t.get("url") or "")[:60],
                     getattr(get_by_key(_alt[0]), "name", _alt[0])))
                return _alt[1]
        log("[复活] %s 的标签页没开了或不是课页，退回打分挑页" %
            getattr(get_by_key(resume_key), "name", resume_key))
    return first_target()


def open_tab(url):
    """在调试实例里新开一个标签页（CDP HTTP /json/new，新版必须 PUT；带防双开保护）。"""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    before_ids = {t.get("id") for t in _page_tabs() if t.get("id")}
    for method in ("PUT", "GET"):
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/json/new?%s" % (PORT, url),
                                         method=method)
            with opener.open(req, timeout=6) as r:
                if r.status == 200:
                    log("[标签] 已新开:", url)
                    return True
        except Exception:
            after_ids = {t.get("id") for t in _page_tabs() if t.get("id")}
            if after_ids - before_ids:
                log("[标签] 新标签已存在（跳过重试）:", url)
                return True
            continue
    log("[标签] /json/new 打不开（浏览器版本限制），请手动在新窗口输入:", url)
    return False


_DRIVER_SCRIPT_RE = re.compile(r"(?:^|[\s/\"'\\])driver\.py(?=$|[\s\"'\\])", re.I)
_PANEL_SCRIPT_RE = re.compile(r"(?:^|[\s/\"'\\])(?:launcher|serve)\.py(?=$|[\s\"'\\])", re.I)
_PACKAGED_EXE_RE = re.compile(
    r"(?:挂机助手\.app/Contents/MacOS/挂机助手|(?:^|[\s/\"'])挂机助手(?:\.exe)?)(?=$|[\s\"'])"
)


def _read_pid_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            s = f.read().strip()
        return int(s) if s.isdigit() else 0
    except Exception:
        return 0


def _cmd_looks_driver(cmd):
    if not cmd:
        return True
    c = cmd.replace("\\", "/")
    return bool(_DRIVER_SCRIPT_RE.search(c)) or ("--driver" in c.split())


def _cmd_looks_panel(cmd):
    if not cmd:
        return True
    c = cmd.replace("\\", "/")
    if _DRIVER_SCRIPT_RE.search(c) or ("--driver" in c.split()):
        return False
    return bool(_PANEL_SCRIPT_RE.search(c) or _PACKAGED_EXE_RE.search(c))


def _peek_stop_control():
    """不消费 _CTL['seen']，只检查是否出现比已读时间戳更新的 stop 指令。"""
    d = _read_control_raw()
    if not isinstance(d, dict):
        return False
    try:
        ts = float(d.get("ts", 0) or 0)
        if ts > _CTL["seen"] and (d.get("cmd") or "").strip() == "stop":
            return True
    except Exception:
        pass
    return False


def _init_panel_guard():
    """初始化驱动自保状态：跟踪归属看板 PID 与孤儿宽限期。

    只当由 serve.py 启动（注入了 AUTOPLAY_PANEL_PID）时启用孤儿检测，
    开发者手动运行 `python3 driver.py` 单独调试不会被误退。
    """
    raw_pid = (os.environ.get("AUTOPLAY_PANEL_PID") or "").strip()
    panel_pid = int(raw_pid) if raw_pid.isdigit() else 0
    try:
        grace = float(os.environ.get("AUTOPLAY_ORPHAN_GRACE", "15") or 15)
    except Exception:
        grace = 15.0
    return {"panel_pid": panel_pid, "missing_since": 0.0, "grace": max(0.5, grace)}


def _check_self_guard(guard, now=None):
    """驱动自保检查：发现自己被新驱动取代，或归属看板已消失（孤儿化）时返回退出原因。

    返回 (reason_code, message) 或 (None, "")。
    """
    if _STOP_REQ.get("v"):
        return "signal", _STOP_REQ.get("why") or "收到终止信号"
    now = time.time() if now is None else float(now)
    # pid 文件/进程存活最多每 3s 查一轮（P0-2）。_STOP_REQ 上面每轮都直查，
    # 孤儿宽限期 15s、被取代退出延迟 3s 都不敏感，但能省掉每 tick 两次 open
    # + 可能的 ps/powershell 子进程。
    if now - float((guard or {}).get("_last_chk") or 0) < 3.0:
        return None, ""
    if isinstance(guard, dict):
        guard["_last_chk"] = now
    me = os.getpid()

    # 1) 被新驱动取代：driver.pid 已被更新为另一个存活的驱动进程
    cur_drv = _read_pid_file(DRIVER_PID_PATH)
    if cur_drv and cur_drv != me and sysplat.pid_alive(cur_drv):
        if _cmd_looks_driver(sysplat.pid_cmdline(cur_drv)):
            return "replaced", "检测到新驱动(pid %d)已接管，旧驱动自动退出" % cur_drv

    # 2) 归属看板消失检测（仅当由看板拉起时启用）
    panel_pid = int((guard or {}).get("panel_pid") or 0)
    if panel_pid > 0:
        # 兼容 Windows 热重载（换新 PID 但刷新了 panel.pid）：若 panel.pid 已更新为活看板则跟随
        file_panel = _read_pid_file(PANEL_PID_PATH)
        if file_panel and file_panel != panel_pid and sysplat.pid_alive(file_panel):
            if _cmd_looks_panel(sysplat.pid_cmdline(file_panel)):
                guard["panel_pid"] = file_panel
                guard["missing_since"] = 0.0
                return None, ""
        if sysplat.pid_alive(panel_pid):
            guard["missing_since"] = 0.0
            return None, ""
        if not guard.get("missing_since"):
            guard["missing_since"] = now
            return None, ""
        if now - guard["missing_since"] >= float(guard.get("grace", 15.0)):
            return "orphan", "归属看板(pid %d)已退出，孤儿驱动自动退出" % panel_pid
    return None, ""


def _install_signal_handlers():
    """注册 SIGTERM/SIGINT 优雅退出标记，保证走 finally 释放防休眠与 driver.pid。"""
    def _on_sig(signum, _frame):
        _STOP_REQ["v"] = True
        _STOP_REQ["why"] = "收到系统信号(%s)" % signum

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _on_sig)
        except Exception:
            pass


def _cleanup_on_exit(cdp=None):
    """驱动任何退出路径的统一收尾：释放防休眠、关 CDP、清自身 driver.pid。"""
    try:
        if cdp is not None:
            cdp.ws.sock.close()
    except Exception:
        pass
    try:
        sysplat.allow_sleep()
    except Exception:
        pass
    try:
        if _read_pid_file(DRIVER_PID_PATH) == os.getpid():
            os.remove(DRIVER_PID_PATH)
    except Exception:
        pass


def main():
    sysplat.fix_console()
    _STOP_REQ["v"] = False
    _STOP_REQ["why"] = ""
    _install_signal_handlers()
    panel_guard = _init_panel_guard()
    log("挂机助手 v%s 启动（端口 %d）" % (APP_VERSION, PORT))
    prime_control()     # 启动瞬间先把面板留下的 select/switch 收好，别让它过期被扔
    # 防休眠：macOS 走 caffeinate 子进程，Windows 走 SetThreadExecutionState。
    if sysplat.prevent_sleep():
        log("[防休眠] 已持有电源断言（%s）" % sysplat.sleep_state().get("why"))
    else:
        log("[防休眠] 获取失败，机器可能休眠导致视频卡住")
    try:
        write_status({"connected": False})
        target = None
        for _ in range(40):
            if _peek_stop_control():
                log("[控制] 启动等待期间收到停止指令，驱动退出")
                _LOOP["running"] = False
                write_status()
                return
            _gr, _gm = _check_self_guard(panel_guard)
            if _gr:
                log("[自保]", _gm)
                _LOOP["running"] = False
                write_status()
                return
            try:
                target = pick_first_target()
            except Exception:
                pass
            if target:
                break
            time.sleep(1)
        if not target:
            log("ERROR: no Edge debug tab reachable on port", PORT)
            write_status({"connected": False, "error": "no tab"})
            return
        _run_driver_loop(target, panel_guard)
    finally:
        _cleanup_on_exit()


def _run_driver_loop(target, panel_guard):
    cdp = None
    contexts = {}
    on_ctx = on_destroyed = None

    def attach(t):
        """连上标签页 → 按页面 URL 绑平台适配器 → 前置注入。

        切换平台、标签页被关、用户在地址栏换站，全部走这一个入口。
        """
        nonlocal cdp, contexts, on_ctx, on_destroyed
        try:
            if cdp is not None:
                cdp.ws.sock.close()
        except Exception:
            pass
        cdp = connect(t["webSocketDebuggerUrl"])
        contexts = {}
        on_ctx, on_destroyed = setup(cdp, contexts)
        adp = get_adapter(t.get("url")) or get_by_key(_LOOP.get("platform_key") or "chaoxing")
        _bind_adapter(adp)
        _LOOP["tab_url"] = (t.get("url") or "")[:120]
        # 只记"认得出来的课程入口"，认不出就保留上次的（登录页/提示页不许覆盖）
        _ent = _course_entry(t.get("url"))
        if _ent:
            _LOOP["tab_url_full"] = _ent
        _LOOP["target_id"] = t.get("id")
        _LOOP["platform"] = adp.name
        _LOOP["platform_key"] = key_of(adp)
        _LOOP["vid_ctx"] = None
        _reset_inject_state()
        _reset_catalog_scan()
        _RESUME["done"] = False          # 新会话：允许做一次开场续接
        _RESUME["since"] = 0.0
        # 换了标签页/平台，页面里的 __CX_RATE 和注入注册都跟着新文档走，旧的作废：
        # 清掉标记让主循环下一轮重新下发倍速（2026-10-25）。
        _LOOP.pop("_rate_pushed", None)
        # 换了标签页/平台，旧的拦截状态作废，重新判。旧告警如果正是“暂停理由”，
        # 暂停也一起解除——之前只清告警不清暂停，用户把被拦的标签页一关，
        # 面板就永远显示“已暂停：操作异常”，得人工去点继续
        # （诊断为关掉被拦页后永久暂停，2026-10-24 修复）。
        _old_alert = _LOOP.get("alert")
        _LOOP.pop("alert", None)
        if _old_alert and _CTL.get("reason") == (_old_alert.get("text") or ""):
            _CTL["paused"] = False
            _CTL["reason"] = ""
        # 前置注入：每个新文档（含所有 iframe）在页面脚本跑之前就带上我们的脚本。
        # 学习通播放器是 iframe 里初始化的，晚一步再注入就赶不上剥离 crossorigin。
        try:
            cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
        except Exception as e:
            log("[注入] 前置注册失败:", e)
        # 目标倍速也一起注册到"每个新文档"：新开的节/iframe 一出生就是对的，
        # 不用等主循环 3 秒后才发现倍速不对（mark=False：等 contexts 齐了再补一遍）
        try:
            push_rate_env(cdp, contexts, target_rate(), mark=False)
        except Exception:
            pass
        log("connected tab:", _LOOP["tab_url"][:70])
        log("[平台] %s  倍速 %.2g  iframe=%s" % (adp.name, adp.rate, adp.needs_iframe))
        return adp

    def scan_tabs(tabs=None):
        """刷新"哪几家平台开着 / 具体开了哪几个标签页"给看板用。"""
        try:
            tabs = tabs if tabs is not None else _page_tabs()
            cur_id = _LOOP.get("target_id")
            by, lst = {}, []
            for t in tabs:
                k = detect(t.get("url"))
                if not k:
                    continue
                adp_k = get_by_key(k)
                u = t.get("url") or ""
                by.setdefault(k, u[:90])
                lst.append({"id": t.get("id"), "key": k,
                            "name": getattr(adp_k, "name", k) if adp_k else k,
                            "title": (t.get("title") or "")[:38],
                            "url": u[:120],
                            "current": t.get("id") == cur_id,
                            # 是不是“能刷的课页”（个人空间/平台首页不算）+
                            # 人话标签（课名优先，认不出退标题）
                            "brush": (adp_k.is_brush(u) if adp_k else True),
                            "label": tab_label(adp_k, u, t.get("title") or "")})
            _LOOP["tabs"] = by
            _LOOP["tab_list"] = lst
        except Exception:
            pass

    def do_switch(key, tab=None):
        """切到指定平台：先找它的标签页，没有就新开一个，然后重连 + 重绑适配器。"""
        nonlocal last_video_click_ts, last_end_ts, last_prompt_ts, last_quiz_ts
        nonlocal last_resume_ts, last_speed_ts, last_kind_ts, last_manskip_ts, last_flip_ts
        want = get_by_key(key)
        if want is None:
            emit("切换失败：不认识平台「%s」" % key)
            return False
        t = tab or pick_tab(key_of(want))
        if t is None:
            # 给看板刚打开但尚在重定向的标签留 2.5 秒落地窗口，防止重复补开第二个首页
            for _ in range(5):
                time.sleep(0.5)
                t = pick_tab(key_of(want))
                if t:
                    break
        if t is None:
            log("[切换] %s 没开标签页，新开一个首页" % want.name)
            open_tab(HOME_URL.get(key_of(want), ""))
            for _ in range(15):
                time.sleep(1)
                t = pick_tab(key_of(want))
                if t:
                    break
        if t is None:
            emit("切换失败：打不开「%s」页面，请手动开一下" % want.name)
            log("[切换] 没等到 %s 的标签页" % want.name)
            return False
        if (tab is None and t.get("id") and t.get("id") == _LOOP.get("target_id")
                and _LOOP.get("platform_key") == key_of(want)):
            scan_tabs()
            emit("当前已在「%s」" % want.name)
            return True
        attach(t)
        # 换平台 = 一切从头算：旧平台的上次操作/卡点/失败记录都不能带过来
        for k in ("video", "quiz", "course", "memory", "tasks", "task_groups", "verify",
                  "finished_all", "no_video_since", "advance_ts", "kind", "reading_since",
                  "reading_name", "_page_ident", "_ident_since", "resume_checked", "dead_end",
                  "novid_cycles", "failures", "skipped_sections", "course_sig", "wait_unlock", "_work_alert",
                  "quiz_streak", "course_name", "_login_alerted",
                  "alert", "_alert_clean_n", "rest_until", "_stall_first", "_stall_pushed", "_rest_cnt", "_rest_word",
                  "_stall", "_stall_warned", "_reading_stuck_alert", "_video_log_key",
                  "_novid_since", "_load_since", "_load_warned", "_reload_cnt",
                  "_broken_giveup", "_alert_push_ts", "_alert_push_n", "_pause_enforce_ts",
                  "_rate_pushed", "_rate_script_id"):
            _LOOP.pop(k, None)
        _CTL["paused"] = False
        _CTL["reason"] = ""
        truth_update(None, reset=True)      # 换平台后旧的推进采样全部作废
        _LOOP["play_state"] = ""
        _LOOP["x_speed"] = 0.0
        _reset_inject_state()
        _reset_catalog_scan()
        last_video_click_ts = 0
        last_end_ts = last_prompt_ts = last_quiz_ts = last_resume_ts = 0
        last_speed_ts = last_kind_ts = last_manskip_ts = 0
        last_flip_ts = 0.0
        scan_tabs()
        emit("已切换到「%s」" % want.name)
        log("[切换] 现在刷:", want.name, "|", _LOOP["tab_url"][:60])
        notify(_title(), "已切换到「%s」，继续刷课" % want.name)
        return True

    def _self_visible():
        """兼容旧调用：现在语义是"用户最近是不是就在这个页面上活动"。"""
        return self_activity(cdp) < 15

    def follow_tabs():
        """跟着用户走：标签页被关 / 换站 / 点了另一个标签页，都自动接管。"""
        try:
            cur_id = _LOOP.get("target_id")
            tabs = _page_tabs()
            scan_tabs(tabs)          # 顺手把标签页清单写给看板
            cur = next((t for t in tabs if t.get("id") == cur_id), None)
            if cur is None:
                pk = _LOOP.get("platform_key") or ""
                # 共用日常浏览器时，绝不接管用户自己开的网页 —— 只找平台标签
                t = find_tab(platform=pk) or (None if SHARED_BROWSER else find_tab())
                if t is None:
                    _LOOP["connected"] = False
                    return
                log("[跟随] 原标签页没了，改接管:", (t.get("url") or "")[:60])
                attach(t)
                _LOOP["connected"] = True
                emit("标签页已更换，重新接管")
                return
            # 用户跑去另一个标签页动手了 → 跟过去。
            # 判据是"那个页 15 秒内有过鼠标/键盘"，而且要明显比当前页新。
            # 只看 visibilityState 不行：调试实例开两个窗口时两边都报 visible。
            if not SHARED_BROWSER and time.time() - _LOOP.get("_follow_switch_ts", 0) > 20:
                mine = self_activity(cdp)
                cur_is_brush = bool(ADP and ADP.is_brush(cur.get("url")))
                best, best_age = None, 1e9
                for t in tabs:
                    tu = t.get("url") or ""
                    tk = detect(tu)
                    if t.get("id") == cur_id or not tk or _is_login_url(tu):
                        continue
                    # 当前已经在真课页稳定刷课时，不跟随切到非课页（登录页/课程首页/列表页），
                    # 防止用户在多标签里顺手看一眼首页就把刷课驱动拽走。
                    if cur_is_brush:
                        tadp = get_by_key(tk)
                        if not (tadp and tadp.is_brush(tu)):
                            continue
                    _vis, age = tab_probe(t)
                    if age < best_age:
                        best, best_age = t, age
                if best is not None and best_age < 15 and best_age + 5 < mine:
                    log("[跟随] 你在别的标签页动了手，改接管:",
                        (best.get("url") or "")[:60])
                    attach(best)
                    truth_update(None, reset=True)
                    _LOOP["_follow_switch_ts"] = time.time()
                    emit("已跟随你切换的标签页")
                    return
            newk = detect(cur.get("url"))
            if newk and newk != _LOOP.get("platform_key"):
                log("[跟随] 页面变成 %s，换适配器" % newk)
                attach(cur)
                truth_update(None, reset=True)
                _LOOP["vid_ctx"] = None
                _LOOP["video"] = {"exists": None}
                _LOOP["verify"] = None
                _LOOP["finished_all"] = False
                emit("页面已切到「%s」" % (ADP.name if ADP else newk))
        except Exception as e:
            log("[跟随] 检查标签页失败:", e)

    adp = None
    for _i in range(5):
        try:
            adp = attach(target)
            break
        except Exception as e:
            # attach 在主 try 外面：握手失败直接崩出去，看门狗 8 秒一轮反复拉起，
            # driver.log 疯狂重写。先原地试几次（诊断为启动 attach 无重试，2026-10-24 修复）
            log("[连接] attach 失败 (%d/5): %s" % (_i + 1, e))
            write_status({"connected": False})
            time.sleep(2)
    if adp is None:
        log("ERROR: attach failed 5 times, exit for watchdog to retry")
        write_status({"connected": False, "error": "attach failed"})
        return
    _LOOP["connected"] = True
    try:
        with open(TASKS_PATH, "r", encoding="utf-8") as f:
            _LOOP["failures"] = (json.load(f) or {}).get("failures", {}) or {}
    except Exception:
        _LOOP["failures"] = {}
    _LOOP["no_video_since"] = 0
    scan_tabs()
    emit("已连接课程页面")

    # 记忆只用于记录,不再自动跳转。
    # 旧逻辑会 location.hash = last_hash 把页面拽回上次那一节,用户手动切课/切节后
    # 一重启驱动就被拖回旧位置(表现为"还是已经刷完的课程")。现在完全跟随当前页面。
    try:
        with open(PERSIST_PATH, "r", encoding="utf-8") as f:
            _memdata = json.load(f) or {}
        cur = cdp.call("Runtime.evaluate", {"expression":
            "JSON.stringify({sig:(location.hash||'').split('/')[1]||'',hash:location.hash,hasVideo:!!document.querySelector('video')})",
            "returnByValue": True})
        cinfo = json.loads(cur["result"]["value"]) if cur and cur.get("result", {}).get("value") else {}
        entry = (_memdata.get("courses", {}) or {}).get(cinfo.get("sig") or "default")
        if entry and entry.get("last_section"):
            log("[记忆] 该课程上次停在:", entry.get("last_section"), "| 当前页面优先,不自动跳转")
    except Exception:
        pass

    last_end_ts = 0
    last_prompt_ts = 0
    last_quiz_ts = 0
    last_resume_ts = 0
    last_speed_ts = 0
    last_video_click_ts = 0
    last_idle_ts = time.time()
    last_flip_ts = 0.0
    last_kind_ts = 0.0
    last_manskip_ts = 0.0
    _LOOP["videos_done"] = _LOOP.get("videos_done", 0)
    _LOOP["switched"] = _LOOP.get("switched", 0)
    viewport = None
    try:
      while True:
        _LOOP["n"] += 1
        _gr, _gm = _check_self_guard(panel_guard)
        if _gr:
            emit("驱动自动退出")
            _LOOP["running"] = False
            write_status()
            log("[自保]", _gm)
            return
        try:
            # 每 8 秒看一眼标签页：被关了、或用户在地址栏换了平台，都自动跟过去
            if time.time() - _LOOP.get("_follow_ts", 0) > 8:
                _LOOP["_follow_ts"] = time.time()
                follow_tabs()
            cmd = read_control()
            # 启动期间收到的 select/switch：在 seen 初始化前写入的，read_control
            # 永远不会再吐出来（时间戳还是旧的），这里补发执行一次
            _startup = _CTL.pop("_startup_cmd", None)
            if not cmd and _startup:
                cmd = _startup
            # 看板上点「标签页」= 直接接管那一个（同平台开了多个时靠它指定）
            if isinstance(cmd, str) and cmd.startswith("select:"):
                _tid = cmd.split(":", 1)[1].strip()
                _t = next((x for x in _page_tabs() if x.get("id") == _tid), None)
                if _t:
                    log("[选择] 手动指定标签页:", (_t.get("url") or "")[:60])
                    attach(_t)
                    truth_update(None, reset=True)
                    _LOOP["_follow_switch_ts"] = time.time()
                    scan_tabs()
                    emit("已切到你选的标签页")
                else:
                    emit("那个标签页已经关掉了")
                write_status()
                time.sleep(0.5)
                continue
            # 看板上点平台 = 切到那家的标签页接着刷，不用重启整个程序
            if isinstance(cmd, str) and cmd.startswith("switch"):
                _k = cmd.split(":", 1)[1].strip() if ":" in cmd else ""
                log("[控制] 收到切换指令:", _k)
                if _k and do_switch(_k):
                    write_status()
                    time.sleep(1)
                    continue
                write_status()
            if cmd == "stop":
                emit("已停止(手动)")
                _LOOP["running"] = False
                write_status()
                log("[控制] 收到停止指令,驱动退出")
                return
            elif cmd == "pause":
                _CTL["paused"] = True; _CTL["reason"] = "手动暂停"
                try:
                    _eval_video(cdp, ADP.PAUSE_JS)
                except Exception:
                    pass
                emit("已暂停"); log("[控制] 手动暂停")
            elif cmd == "resume":
                _CTL["paused"] = False; _CTL["reason"] = ""
                try:
                    _eval_video(cdp, ADP.UNPAUSE_JS)
                except Exception:
                    pass
                emit("已继续"); log("[控制] 手动继续")
            elif cmd == "retry":
                _CTL["paused"] = False; _CTL["reason"] = ""
                _LOOP.pop("skipped_sections", None)
                _LOOP.pop("_verr_state", None)
                emit("已清空跳过记录，重新尝试"); log("[控制] 收到重试指令，清空跳过记录")
            # —— 平台风控拦截（超星 9010 验证码等）：优先级最高，命中就整轮什么都不做 ——
            # 为什么必须放在所有动作之前：验证页里没有 video，旧逻辑会以为"视频丢了"，
            # 40 秒后跑去点"找视频"，白折腾几分钟还可能点到别的章节。
            # frame 树这轮只取一次：check_alert 和 check_broken 都要用，各取一次等于
            # 每轮多一趟 Page.getFrameTree 往返（2026-10-25 合并）。
            _frs = _all_frames(cdp)
            _al = check_alert(cdp, contexts, _frs)
            if _al:
                _LOOP.pop("_alert_clean_n", None)    # 真拦住了：连续干净计数清零
            if _al:
                if not _LOOP.get("alert"):
                    # 9010 这种验证码页不截图：日志里已经写清"操作异常、要输验证码"，
                    # 图上一模一样的提示没有新信息，纯占地方（用户 2026-10-25 要求）。
                    # 只有"页面白了/404 重载也救不回来"那种才截（见下面的 404 分支）。
                    _LOOP["alert"] = {
                        "kind": _al.get("kind") or "verify",
                        "code": _al.get("code") or "",
                        "text": _al.get("text") or "被平台拦截",
                        "url": (_al.get("url") or "")[:140],
                        "since": time.time(),
                        "shot": "",
                    }
                    _CTL["paused"] = True
                    _CTL["reason"] = _LOOP["alert"]["text"]
                    _LOOP["_alert_push_ts"] = time.time()
                    _LOOP["_alert_push_n"] = 0
                    # 被拦＝风控事件：落 risk.json 并算好这次退避到几点
                    risk_note_open(_LOOP["alert"]["code"],
                                   _LOOP.get("platform_key") or _LOOP.get("platform") or "",
                                   target_rate(), _LOOP.get("videos_done", 0))
                    emit("⚠️ " + _LOOP["alert"]["text"] + "，已停手")
                    log("[告警] 平台拦截:", _al)
                    push("被平台拦下来了",
                         "%s\n已自动停手，请到这个窗口人工处理。%s" %
                         (_LOOP["alert"]["text"],
                          ("\n现场截图：" + _LOOP["alert"]["shot"]) if _LOOP["alert"]["shot"] else ""),
                         level="alert")
                else:
                    # 一直被拦着：每 10 分钟把人再喊一次（第一条可能被错过）
                    alert_remind()
                write_status()
                time.sleep(3)
                continue
            elif _LOOP.get("alert") and not _LOOP.get("_broken_giveup"):
                # 撤告警要“连续两轮都是干净的”才认：页面卡顿时三层探测可能一轮
                # 全部失败（返回空），那不是解除，是没问到。以前一轮空就撤，
                # 下一轮又建回来，手机来回收打架的两条消息。
                _n = _LOOP.get("_alert_clean_n", 0) + 1
                if _n < 2:
                    _LOOP["_alert_clean_n"] = _n
                    write_status()
                    time.sleep(3)
                    continue
                _LOOP.pop("_alert_clean_n", None)
                _old = _LOOP.pop("alert") or {}
                _LOOP.pop("_alert_push_ts", None)
                _LOOP.pop("_alert_push_n", None)
                if _CTL["reason"] == _old.get("text"):
                    _CTL["paused"] = False
                    _CTL["reason"] = ""
                emit("拦截已解除，继续刷课")
                log("[告警] 已恢复:", _old.get("text"))
                push("拦截已解除", "页面恢复正常，继续刷课。", level="info")
                risk_note_close()      # 刚才那条记录补上"人工花了多久处理"

            # —— 内容区 404（验证码过完之后常见）：整页重载自愈 ——
            # 只在没被拦截时处理：拦截状态下重载会把用户正在输的验证码刷掉。
            _bk = check_broken(cdp, _frs)
            if _bk and _LOOP.get("_broken_giveup"):
                # 重载放弃后的稳定挂起：不再反复"建告警-撤告警"抽风，
                # 每 10 分钟提醒一次，等这个坏地址消失（人工修好/页面自己好了）。
                alert_remind()
                write_status()
                time.sleep(3)
                continue
            if not _bk and _LOOP.get("_broken_giveup"):
                # 坏地址没了 = 有人把它修好了：撤掉挂起，恢复干活
                _LOOP.pop("_broken_giveup", None)
                _old = _LOOP.pop("alert", None) or {}
                _LOOP.pop("_alert_push_ts", None)
                _LOOP.pop("_alert_push_n", None)
                if _CTL["reason"] == _old.get("text"):
                    _CTL["paused"] = False
                    _CTL["reason"] = ""
                emit("404 页面已恢复，继续刷课")
                log("[恢复] 404 状态解除:", _old.get("text"))
            if _bk and not _LOOP.get("alert"):
                _rn = (_LOOP.get("_reload_cnt") or 0) + 1
                _LOOP["_reload_cnt"] = _rn
                if _rn <= RELOAD_MAX:
                    log("[恢复] 内容区 404，整页重载 (%d/%d): %s" % (_rn, RELOAD_MAX, _bk[:90]))
                    emit("页面 404，正在重新加载")
                    try:
                        cdp.call("Page.reload", {"ignoreCache": True}, timeout=15)
                        _reset_inject_state()
                        _reset_catalog_scan()
                    except Exception as e:
                        log("[恢复] 重载失败:", e)
                    write_status()
                    _wait_reload_or_cmd(cdp, 8.0)   # 可被打断，页面就绪提前走
                    continue
                # 重载几次依旧坏 → 停手，别再空转
                _shot = grab_shot(cdp, "alert")
                _LOOP["alert"] = {
                    "kind": "broken",
                    "code": "404",
                    "text": "页面打不开(404)，重载 %d 次都没恢复" % RELOAD_MAX,
                    "url": _bk[:140],
                    "since": time.time(),
                    "shot": os.path.basename(_shot) if _shot else "",
                }
                _CTL["paused"] = True
                _CTL["reason"] = _LOOP["alert"]["text"]
                _LOOP["_alert_push_ts"] = time.time()
                _LOOP["_alert_push_n"] = 0
                _LOOP["_broken_giveup"] = _bk
                emit("⚠️ " + _LOOP["alert"]["text"])
                log("[告警] 404 自愈失败:", _bk)
                push("页面打不开了", "%s\n重载 %d 次没恢复，请手动看一下这个窗口。"
                     % (_bk[:100], RELOAD_MAX), level="alert")
                write_status()
                time.sleep(3)
                continue
            elif _LOOP.get("_reload_cnt"):
                _LOOP["_reload_cnt"] = 0   # 页面正常了，计数清零

            # —— 验证码回跳落在「手机扫码直接学习」页：回课程入口自愈 ——
            _gate = check_mobile_gate(cdp)
            if _gate:
                _gn = (_LOOP.get("_gate_n") or 0) + 1
                _LOOP["_gate_n"] = _gn
                _m1 = re.search(r"courseid=(\d+)", _gate, re.I)
                _m2 = re.search(r"clazzid=(\d+)", _gate, re.I)
                if _m1 and _m2 and _gn <= RELOAD_MAX and not _LOOP.get("alert"):
                    _entry = ("https://mooc1.chaoxing.com/visit/stucoursemiddle"
                              "?courseid=%s&clazzid=%s&vc=1" % (_m1.group(1), _m2.group(1)))
                    log("[恢复] 验证码回跳到扫码页，回课程入口 (%d/%d): %s"
                        % (_gn, RELOAD_MAX, _entry[:90]))
                    emit("页面跳到扫码页，正在回到课程")
                    try:
                        cdp.call("Page.navigate", {"url": _entry}, timeout=15)
                        _reset_inject_state()
                        _reset_catalog_scan()
                    except Exception as e:
                        log("[恢复] 回课程入口失败:", e)
                    write_status()
                    _wait_reload_or_cmd(cdp, 8.0)
                    continue
                if _gn > RELOAD_MAX and not _LOOP.get("alert"):
                    _LOOP["alert"] = {
                        "kind": "broken", "code": "gate",
                        "text": "验证码之后跳到手机扫码页，回课程入口 %d 次都没恢复" % RELOAD_MAX,
                        "url": _gate[:140], "since": time.time(),
                    }
                    _CTL["paused"] = True
                    _CTL["reason"] = _LOOP["alert"]["text"]
                    emit("⚠️ " + _LOOP["alert"]["text"])
                    log("[告警] 扫码页自愈失败:", _gate[:90])
                    push("页面跳到扫码页", "验证码之后学习通跳到「手机扫码直接学习」，自动回课程入口 "
                         "%d 次没成功，请在浏览器里手动回到课程页。" % RELOAD_MAX, level="alert")
                    write_status()
                    time.sleep(3)
                    continue
            elif _LOOP.get("_gate_n"):
                _LOOP["_gate_n"] = 0

            # —— 随机停顿：每节之间 / 阶段性休息，让节奏像人 ——
            _rest = _LOOP.get("rest_until", 0)
            if _rest and time.time() < _rest:
                _left = int(_rest - time.time())
                if _LOOP.get("_rest_word") != _left // 30:
                    _LOOP["_rest_word"] = _left // 30
                    emit("休息一下（还剩 %d 分 %d 秒）" % (_left // 60, _left % 60))
                    log("[停顿] 还剩 %d 秒" % _left)
                # 倒计时靠 rest_until 在前端本地跑，状态文件不用每秒重写一遍
                # （以前休息 4 分钟要写 240 次 110KB，诊断见 2026-10-25 写盘过量）
                if time.time() - _LOOP.get("_rest_dw", 0) > 3:
                    _LOOP["_rest_dw"] = time.time()
                    write_status()
                time.sleep(1)
                continue
            elif _rest:
                _LOOP["rest_until"] = 0
                _LOOP["_rest_word"] = None
                emit("休息结束，继续刷课")
                log("[停顿] 休息结束")

            # —— 闯关/测验"等待人工"模式：不点任何东西（免得打扰人在答题），
            #    每 30 秒看一眼目录；人把测验做完（或目录进度变了）就自动继续。超时 90 分钟才放弃。
            if _LOOP.get("wait_unlock"):
                _wu = _LOOP["wait_unlock"]
                _wcur, _wdone = _active_section(cdp)
                if _wdone or (_wcur and _wcur != (_wu.get("section") or "")):
                    _LOOP.pop("wait_unlock", None)
                    _LOOP["_page_ident"] = None
                    _LOOP["_ident_since"] = None
                    emit("关卡已过,自动继续")
                    log("[等待] 解锁:", _wcur or _wu.get("section"))
                    notify(_title(), "关卡已过,继续刷课:" + (_wcur or _wu.get("section") or ""))
                elif time.time() - _wu["since"] > 5400:
                    _LOOP.pop("wait_unlock", None)
                    _CTL["paused"] = True
                    _CTL["reason"] = "等待人工超过 90 分钟,已暂停"
                    emit("⚠️ 等待人工超时,已暂停")
                    notify(_title(), "等了 90 分钟还没解锁,驱动已暂停,请检查课程页面")
                    log("[等待] 超时放弃:", _wu.get("section"))
                    write_status(); time.sleep(3); continue
                else:
                    if time.time() - (_wu.get("_hb") or 0) > 30:
                        _wu["_hb"] = time.time()
                        emit("等待人工完成:%s" % (_wu.get("section") or "当前关卡"))
                        log("[等待] 仍在等人工(测验/关卡):", _wu.get("section"))
                        write_status()
                    time.sleep(3); continue
            _ensure_injected(cdp, contexts, _LOOP.setdefault("_inject_state", {}), GUARD, INJECT)

            st = None
            ended = False
            # —— 换节识别：地址栏 chapterId 变了就作废旧视频状态 ——
            # 换节瞬间旧视频 frame 往往还挂在页面里；不按 chapterId 过滤，驱动会把
            # 上一节的 112/852 当成这一节的视频继续续播（4.1/13.7 串台现场），
            # 等旧帧消失又误判"没视频"去挂阅读。
            _cur_ch = _current_chapter_id(cdp)
            if _cur_ch is None:                 # 这一轮读地址失败：沿用上一节，别乱重置
                _cur_ch = _LOOP.get("_chapter") or ""
            _old_ch = _LOOP.get("_chapter")
            _left_section = False
            if _cur_ch and _old_ch and _cur_ch != _old_ch:
                _reset_section_video_state("%s -> %s" % (_old_ch, _cur_ch))
            elif (not _cur_ch) and _old_ch:
                # 回到课程首页/目录了：旧小节的视频 frame 可能还挂着，全部作废。
                _reset_section_video_state("离开小节")
                _LOOP.pop("_chapter", None)
                _left_section = True
                _LOOP["_left_section"] = True
            if _cur_ch:
                _LOOP["_chapter"] = _cur_ch
                _LOOP.pop("_left_section", None)
            # 这里把所有能报出视频/音频的 frame 都收上来，按
            # 「未结束 > 当前显示 > 有总时长 > 有进度 > 时长更长」挑一个。
            _cands = []
            _stale_n = 0
            # 扫描范围收口在 _scan_context_ids：
            #   单页平台（优课/雨课堂）只扫顶层默认上下文，其它 context 共享同一份
            #   DOM，扫了也是重复求值；
            #   多 iframe 平台（超星）跳过文档/作业子帧，媒体帧与未归类帧照扫，
            #   保证 MULTI_MEDIA_HOLD 不漏按。
            _scan_cids = _scan_context_ids(
                contexts, _frs, True if ADP is None else bool(ADP.needs_iframe))
            for cid in _scan_cids:
                try:
                    r = cdp.call("Runtime.evaluate", {"expression": STATUS_JS, "contextId": cid,
                             "returnByValue": True})
                    val = r and r.get("result", {}).get("value")
                    if val:
                        # 上一节的残留 frame：chapterId 对不上就丢掉，一个都不能留。
                        if _cur_ch and val.get("chapter") and str(val["chapter"]) != _cur_ch:
                            _stale_n += 1
                            continue
                        _cands.append((cid, val))
                except Exception:
                    pass
            if _stale_n and _LOOP.get("_stale_log") != _cur_ch:
                _LOOP["_stale_log"] = _cur_ch
                log("[切节] 已忽略 %d 个上一节的残留视频帧" % _stale_n)
            if _left_section or _LOOP.get("_left_section"):
                _cands = []
            if _cands:
                # 同一个媒体元素会被好几层同源 iframe / 隔离世界各报一遍。
                # 按 DOM 属性 data-cx-vid 去重 —— 同元素同号、不同元素不同号；
                # 同一页真挂着 3 个任务点的话，3 个号会都留着，一个都不能少。
                _seen_uid = set()
                _uniq = []
                for _c9 in _cands:
                    _u9 = (_c9[1].get("vid") or "").strip()
                    if _u9:
                        if _u9 in _seen_uid:
                            continue
                        _seen_uid.add(_u9)
                    _uniq.append(_c9)
                _cands = _uniq
                # 挑主视频：优先沿用上一轮那个（还在播），避免每轮换 frame。
                # 平台已确认整节完成时，留在当前/可见的已结束副本上，不再开新副本。
                _sec_done = bool((_LOOP.get("memory") or {}).get("current_done"))
                _best = _pick_cand(_cands, _LOOP.get("vid_ctx"), section_done=_sec_done)
                cid, st = _cands[_best]
                _LOOP["vid_ctx"] = cid if (ADP and ADP.needs_iframe) else None
                if st.get("ended"):
                    ended = True
                # 本节所有媒体任务点快照：ended 只认真实播放进度，不拿任务点图标
                # 的 done 来冒充（图标可能是旧状态，会把没看完的任务点漏掉）。
                _LOOP["vid_list"] = [{"t": c[1].get("t"), "d": c[1].get("d"),
                                      "ended": bool(c[1].get("ended")),
                                      "done": bool(c[1].get("done")),
                                      "jobid": c[1].get("jobid") or "",
                                      "name": c[1].get("name") or "",
                                      "src": c[1].get("src") or ""} for c in _cands]
                _LOOP["vid_list_ts"] = time.time()   # 快照新鲜度，给阅读分支的"别捣乱"闸门用
                if any((not x.get("ended")) and (x.get("d") or 0) > 0
                       for x in _LOOP["vid_list"]):
                    _LOOP["_video_busy_ts"] = time.time()
                # —— 多任务点串行化：只放主视频，其余任务点媒体按住 ——
                # 现场实测：一节挂 2~3 个任务点时页面一加载它们会一起自动播，
                # 风控看到多个视频同时报进度，30 秒内必甩 9010 验证码。
                # 主视频 = _pick_cand 选中的那个；其余挂 data-cx-hold（注入脚本的
                # 自动续播钩子见到这个标记就收手）并按下暂停。
                # 关键：按住时按 data-cx-vid 精确匹配，绝不把选中的那个一起按暂停
                # （以前按 frame 整帧暂停，同一帧有多个视频时会误伤主视频，来回 play/pause）。
                _best_uid = str(st.get("vid") or "").strip()
                _job_done = sum(1 for _, v in _cands if v.get("done"))
                _total = len(_cands)
                _label = ""
                if _total > 1:
                    _names = set((v.get("name") or "").strip() for _, v in _cands)
                    _same = len(_names) == 1 and next(iter(_names), "")
                    _label = "同名" if _same else ""
                    _mk = tuple(sorted((str(v.get("vid") or ""), v.get("d") or 0,
                                        bool(v.get("done"))) for _, v in _cands))
                    if _LOOP.get("_multi_vid") != _mk:
                        _LOOP["_multi_vid"] = _mk
                        log("[任务点] 本节有 %d 个%s视频任务点（%s），逐个完成；"
                            "平台按任务点分别计数，不是重复播放"
                            % (_total, _label,
                               ", ".join("%s/%s" % (v.get("t"), v.get("d")) for _, v in _cands)))
                if _best_uid and _best_uid != _LOOP.get("_active_job") and not all(
                        v.get("done") for _, v in _cands):
                    _LOOP["_active_job"] = _best_uid
                    _nm = (st.get("name") or "").strip()
                    log("[任务点] 正在刷第 %d/%d 个%s任务点%s"
                        % (_job_done + 1, _total, _label,
                           ("：" + _nm[:32]) if _nm else ""))
                if getattr(ADP, "MULTI_MEDIA_HOLD", False) and not _CTL["paused"]:
                    if not _best_uid:
                        if _LOOP.get("_hold_no_uid") != _cur_ch:
                            _LOOP["_hold_no_uid"] = _cur_ch
                            log("[任务点] 媒体缺身份证号,跳过按住处理")
                    else:
                        _mk2 = tuple(sorted((str(c[1].get("vid") or ""), c[1].get("d") or 0,
                                             bool(c[1].get("done"))) for c in _cands))
                        _hkey = (_mk2, _best_uid)
                        if _LOOP.get("_hold_key") != _hkey:
                            _LOOP["_hold_key"] = _hkey
                            _held = 0
                            for _cid2, _v2 in _cands:
                                try:
                                    cdp.call("Runtime.evaluate",
                                             {"expression": _media_hold_js(_best_uid),
                                              "contextId": _cid2, "returnByValue": True})
                                except Exception:
                                    pass
                                if str(_v2.get("vid") or "").strip() != _best_uid:
                                    _held += 1
                            if _held:
                                log("[任务点] 其余 %d 个任务点媒体已按住，只放当前这一个（防同时播触发风控）" % _held)
            else:
                _LOOP.pop("_multi_vid", None)
                _LOOP.pop("_active_job", None)
                _LOOP["vid_list"] = []
            if st is None:
                try:
                    r = cdp.call("Runtime.evaluate", {"expression": STATUS_JS, "returnByValue": True})
                    st = r and r.get("result", {}).get("value")
                    if st and _cur_ch and st.get("chapter") and str(st["chapter"]) != _cur_ch:
                        st = None
                    if st:
                        _LOOP["vid_ctx"] = None
                    if st and st.get("ended"):
                        ended = True
                    if st and not st.get("ended") and (st.get("d") or 0) > 0:
                        _LOOP["_video_busy_ts"] = time.time()
                except Exception:
                    pass
            # 健康检查:所有 evaluate 都被内层 try/except 吞掉,连接变成僵尸时
            # st 会永远是 None,死循环"无视频/跳过"。读线程已退出即判定僵尸连接,强制重连。
            if st is None:
                alive = True
                try:
                    alive = bool(cdp._reader.is_alive())
                except Exception:
                    alive = False
                if not alive:
                    raise ConnectionError("CDP 读线程已退出(僵尸连接),强制重连")
            if st:
                # 记录 currentTime 最后一次真的往前走的时间。
                # 续播不再"看见 paused 就每 5 秒 play 一次"：平台短暂暂停后注入脚本
                # 200ms/1.5s 就会拉回来，驱动再补一脚只会让画面闪、日志刷屏。
                # 只有连续 8 秒一点没动，才轮到驱动出手。
                _t_now = st.get("t")
                if not st.get("ended") and _t_now is not None:
                    if _t_now != _LOOP.get("_media_t"):
                        _LOOP["_media_t"] = _t_now
                        _LOOP["_media_progress_ts"] = time.time()
                # —— 续播退避记账（2026-10-26）：play() 推了、8 秒后又看见它停着 = 平台不认，
                #    记一次失败，续播间隔随之拉长（8s→25s→60s），别跟平台拉锯出 9010。
                #    视频稳稳播起来了就把账清零。
                if st.get("paused"):
                    if _LOOP.get("_play_push_at") and time.time() - _LOOP["_play_push_at"] > 8:
                        _LOOP["_resume_fails"] = (_LOOP.get("_resume_fails") or 0) + 1
                        _LOOP.pop("_play_push_at", None)
                        if _LOOP["_resume_fails"] == 1:
                            log("[续播] 推了又被按住,开始退避:续播间隔拉长")
                else:
                    if _LOOP.pop("_play_push_at", None) or _LOOP.get("_resume_fails"):
                        _LOOP["_resume_fails"] = 0
                        log("[续播] 播放稳定,退避解除")
                _LOOP["video"] = {"exists": True, "paused": st.get("paused"),
                                  "ended": st.get("ended"), "t": st.get("t"),
                                  "d": st.get("d"), "rate": st.get("rate"),
                                  "muted": st.get("muted"),
                                  "kind": st.get("kind") or "video",
                                  "done": st.get("done"),
                                  "jobid": st.get("jobid") or "",
                                  "name": st.get("name") or "",
                                  "vis": st.get("vis"),
                                  "hold": st.get("hold")}
                sig = st.get("sig")
                if sig and _LOOP.get("course_sig") and sig != _LOOP["course_sig"]:
                    _LOOP["finished_all"] = False
                    _LOOP["verify"] = None
                    _LOOP["advance_ts"] = 0
                    _LOOP["no_video_since"] = 0
                    _LOOP["resume_checked"] = False
                    _LOOP.pop("_tp_cache", None)
                    _LOOP.pop("_remaining_note", None)
                    _LOOP.pop("skipped_sections", None)
                    _LOOP.pop("backfill", None)
                    emit("检测到切换课程,已重置进度状态")
                    log("[课程] 检测到切换课程,重置进度状态")
                    schedule_rest("course")
                if sig:
                    _LOOP["course_sig"] = sig
                # 新视频真播起来了（推进过 2 秒、没结束）→ 解除“翻节后不许判完成”的闸门
                if _LOOP.get("advance_need_play") and not st.get("ended") and (st.get("t") or 0) > 2:
                    _LOOP.pop("advance_need_play", None)
                    _LOOP.pop("advance_need_play_ts", None)
                # 闸门超时自解（2026-10-25 22:52 现场：15.2.5 翻节后页面里只剩上一个
                # 已结束的视频帧 503/503，新视频根本没加载，闸门永远等不到“推进 2 秒”，
                # 于是死等 5 分钟——日志每 30 秒刷一行 video 就没了下文）。
                # 闸门只是防连翻，不是防卡死，超时就必须放手，交给无视频/翻页兜底处理。
                elif _LOOP.get("advance_need_play") and \
                        time.time() - _LOOP.get("advance_need_play_ts", 0) > 60:
                    _LOOP.pop("advance_need_play", None)
                    _LOOP.pop("advance_need_play_ts", None)
                    log("[闸门] 翻节后 60 秒仍没有新视频推进,解除“必须真播过”限制")
                if _LOOP.get("finished_all") and not st.get("ended"):
                    _LOOP["finished_all"] = False
                    emit("检测到新播放,恢复推进")
            else:
                _LOOP["video"] = {"exists": False}
            if st and _LOOP.get("wait_unlock"):
                _LOOP.pop("wait_unlock", None)
                emit("卡点已过,继续刷课")
                log("[等待] 检测到视频页面,退出等待模式")
            if not st:
                try:
                    lg = cdp.call("Runtime.evaluate", {"expression": LOGIN_JS, "returnByValue": True})
                    need = bool(lg and lg.get("result", {}).get("value"))
                    _LOOP["needs_login"] = need
                    if need:
                        # 要登录就必须一直保持暂停。原来暂停只写在「首次告警」那个分支里，
                        # 用户点一次「继续」（以为什么都好了）之后 _login_alerted 已经是 True，
                        # 这里就不再暂停，驱动会在登录页上空转，看板显示 running 却半天没进度
                        # （2026-12-12 真机：17:26 两次手动继续后 paused=False / needs_login=True 悬空）。
                        # 告警和手机推送仍然只发一次。
                        _CTL["paused"] = True
                        _CTL["reason"] = "登录已失效,请重新登录"
                        if not _LOOP.get("_login_alerted"):
                            _LOOP["_login_alerted"] = True
                            emit("⚠️ 登录失效,已自动暂停")
                            push("登录失效了", "请在刷课浏览器窗口重新登录，登录后会自动继续。", level="alert")
                except Exception:
                    pass
            else:
                _LOOP["needs_login"] = False
                _LOOP["_login_alerted"] = False
                if _CTL["paused"] and _CTL["reason"].startswith("登录"):
                    _CTL["paused"] = False; _CTL["reason"] = ""
                    emit("登录已恢复,自动继续")
            # no video -> (a) resource page: click 视频; (b) active chapter: click its first section
            if (not st) and (not _LOOP.get("needs_login")) and (not _CTL["paused"]) and time.time() - last_video_click_ts > 5:
                # 结构分诊：这一节里实际是什么（视频/测验作业/文档）？整棵 frame 树问一圈，4 秒最多问一次
                if time.time() - last_kind_ts > 4:
                    last_kind_ts = time.time()
                    _LOOP["kind"] = _task_kind(cdp)
                _kind = _LOOP.get("kind", "")
                # 先读一眼当前小节：阅读类任务在此分支一次性处理完（挂时长 + 自动翻页 + 完成后点下一节）。
                # 不能反复点当前节——那会重载阅读页打断计时。
                _name_now, _done_hint = _active_section(cdp)
                # 视频模块自己报 9004/9005：先重载一次，45 秒还不行就标记需人工并跳过。
                # 不能让它落进阅读分支干等 12 分钟（2026-10-26 16.4.1 现场）。
                _verr = _video_error(cdp)
                if _verr and not (_LOOP.get("_verr_state") or {}).get("skip_done"):
                    _act = _handle_video_error(cdp, _verr, _name_now or "")
                    if _act == "retry":
                        time.sleep(4)
                        continue
                    if _act == "wait":
                        time.sleep(3)
                        continue
                    # skip：先试本节下一个任务点，没有再翻下一节
                    _hit = None
                    try:
                        _hit = _try_next_task(cdp)
                    except Exception:
                        _hit = None
                    if _hit:
                        time.sleep(4)
                        continue
                    _nc = None
                    try:
                        _nr = cdp.call("Runtime.evaluate", {"expression": _next_expr(),
                                                            "returnByValue": True})
                        _nc = _nr and _nr.get("result", {}).get("value")
                    except Exception:
                        _nc = None
                    if _nc and _nc.get("x"):
                        _click_coord(cdp, _nc)
                        _mark_advance()
                        log("[视频] 已跳过加载失败的视频,进入下一节")
                        # 别用 sleep(4) 抢节奏：9004 的节连着来的时候，4 秒一节
                        # 比人快得多，只会把风控招来。走正常的节间停顿。
                        schedule_rest("section")
                        time.sleep(2)
                        continue
                    try:
                        _sr = cdp.call("Runtime.evaluate",
                                       {"expression": _cfs_expr(),
                                        "returnByValue": True})
                        _sc = _sr and _sr.get("result", {}).get("value")
                    except Exception:
                        _sc = None
                    if _sc and _sc.get("x"):
                        click(cdp, _sc["x"], _sc["y"])
                        _mark_advance()
                        log("[视频] 没有下一节,点目录里其他未完成节:", _sc.get("info"))
                        schedule_rest("section")
                        time.sleep(2)
                        continue
                    # 真的没有可点的节了：别再重复报错，交给下面的无视频兜底
                    _LOOP.setdefault("_verr_state", {})["skip_done"] = True
                # 这一节只要还有视频/音频 frame（哪怕还在加载），就绝不进阅读分支。
                # 以前 4.1/13.7 这种"视频 + 文档附件"的节，分诊先撞上文档 frame，
                # 驱动把整节视频丢下去挂 5 分钟阅读；现在按 frame URL 先认媒体。
                _has_media = _has_media_frame(cdp)
                # 更硬的闸门：任务点卡片上还有没做完的视频/音频任务点，就绝不进阅读。
                # 16.4.1 现场（2026-10-26）就是视频 iframe 还没加载、任务点卡片已经在了，
                # 只看 frame 会把它当阅读挂 12 分钟。卡片清单不依赖 iframe。
                _media_left = _media_tasks_left(cdp)
                _is_reading_now = bool(READ_RE and _name_now and READ_RE.search(_name_now)
                                       and not (QUIZ_RE.search(_name_now) if _name_now else False)
                                       and not _has_media and not _media_left)
                # 标题看不出来但页面里确实是文档浏览器的 → 也按阅读挂时长处理
                if not _is_reading_now and _kind == "doc" and not _has_media and not _media_left:
                    _is_reading_now = True
                if _is_reading_now:
                    # 进来之后任务点卡片才刷出来，或上一节残留的文档 frame 刚消失：
                    # 只要发现本节还有没做完的视频/音频任务点，就先退出阅读去刷视频。
                    # 16.4.1 现场（2026-10-26）视频 iframe 里一直没有 <video>，
                    # 驱动在阅读分支里 continue，永远点不到「视频」任务。
                    if _media_left and time.time() - (_LOOP.get("reading_since") or 0) > 10:
                        _LOOP["reading_since"] = None
                        _LOOP["reading_name"] = None
                        _LOOP["ppt"] = {"active": False}
                        _LOOP["kind"] = "video"
                        _LOOP.pop("_reading_task_scan_ts", None)
                        log("[阅读] 本节还有未完成的视频任务点,退出阅读去刷视频:", _name_now)
                        emit("发现视频任务点,切回视频")
                        time.sleep(2)
                        continue
                    # 计时跟小节走：换了小节（人手动点进另一节阅读/文档）就重新计时。
                    # 以前只在空的时候设，第二节直接继承第一节的已挂秒数，一分钟
                    # 就被当成“超时”跳过（诊断为阅读计时跨节继承，2026-10-24 修复）。
                    if _LOOP.get("reading_name") != _name_now:
                        _LOOP["reading_name"] = _name_now
                        _LOOP["reading_since"] = time.time()
                        last_flip_ts = 0.0
                        _LOOP.pop("_reading_stuck_alert", None)
                        # 第一次进来先老实挂 45 秒再扫任务点。以前这里 pop 掉时间戳，
                        # 扫描条件 "now - 0 > 45" 立刻成立，进入阅读 1 秒就去点任务点，
                        # 把正在加载的视频点没了（2026-10-26 4.1 现场）。
                        _LOOP["_reading_task_scan_ts"] = time.time()
                        _eval_reader(cdp, "document.documentElement.setAttribute('data-cxpage','0');'ok'")
                        if _LOOP.get("_reading_logged") != _name_now:
                            _LOOP["_reading_logged"] = _name_now
                            emit("阅读任务,自动挂阅读时长")
                            log("[阅读] 进入阅读任务:", _name_now)
                            notify(_title(), "进入阅读任务,自动挂时长:" + _name_now)
                    # 同一节可能不止一个任务点（视频 + 词云图/文档都有）。分诊把
                    # "内容页面貌像文档"当成了阅读（2026-10-26 现场：4.1 维生素概述
                    # 被误判成阅读挂时长，它本体是两个视频任务点），干等 READING_MAX
                    # 会把整节视频都跳过。所以挂着的同时，每 45 秒扫一眼任务点标签：
                    # 还有没做完的非测验任务点就切过去，撤掉阅读状态重分诊；
                    # 真的只有阅读一个任务的节，这个扫描返回空，不影响挂时长。
                    if time.time() - (_LOOP.get("_reading_task_scan_ts") or 0) > 45:
                        _LOOP["_reading_task_scan_ts"] = time.time()
                        # 只有视频真的在往前走（近 15 秒 currentTime 变过、且没暂停）
                        # 才不出手。2026-10-26 21:04 现场——一节里 3 段视频刚开 6 秒，
                        # 页面抖了一下误入阅读分支，扫描立刻点了前一个任务点的按钮，
                        # 把进行中的视频全丢掉又翻到下一节；但反过来，只要 frame 存在
                        # 就不出手也不对：16.4.1 的 video frame 在、里面一直没有 <video>，
                        # 结果在阅读里干等 12 分钟（2026-10-26 现场）。
                        _vl_playing = (
                            time.time() - (_LOOP.get("_media_progress_ts") or 0) < 15
                            and not bool((_LOOP.get("video") or {}).get("paused"))
                        )
                        _vl_busy = _vl_playing
                        if not _vl_busy:
                            _hit = None
                            try:
                                _hit = _try_next_task(cdp)
                            except Exception:
                                _hit = None
                            if _hit:
                                emit("阅读页里发现未完成任务点,切过去")
                                log("[阅读] 发现别的未完成任务点,切过去重分诊")
                                _LOOP["reading_since"] = None
                                _LOOP["reading_name"] = None
                                _LOOP["kind"] = ""
                                _LOOP.pop("_reading_task_scan_ts", None)
                                time.sleep(3)
                                continue
                    # 超时兜底：不管平台有没有给"已完成"，挂满 READING_MAX 就往前走。
                    # 原来的条件写反了 —— 要求先拿到"已完成"标记才允许超时跳过，
                    # 可一拿到标记，下面的正常推进本身就会走，超时分支永远轮不到；
                    # 平台一直不确认时驱动会无限卡在这一节上，不跳也不提醒。
                    if time.time() - _LOOP["reading_since"] > READING_MAX:
                        log("[阅读] 挂了 %d 分钟仍未被平台确认,跳过" % (READING_MAX // 60))
                        emit("阅读挂时超限,跳过")
                        _mark_section_skipped(_name_now, "阅读挂时超限未确认,已跳过")
                        _LOOP["reading_since"] = None
                        _LOOP["reading_name"] = None
                        _LOOP["ppt"] = {"active": False}
                        _moved = False
                        try:
                            r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                            coord = r and r.get("result", {}).get("value")
                            if coord and coord.get("x"):
                                _click_coord(cdp, coord)
                                _mark_advance()
                                _moved = True
                        except Exception:
                            pass
                        if not _moved and _LOOP.get("_reading_stuck_alert") != _name_now:
                            _LOOP["_reading_stuck_alert"] = _name_now
                            notify(_title(), "阅读任务 %s 挂了 %d 分钟没确认,点下一节也没点动,请人工看一眼"
                                   % (_name_now, READING_MAX // 60))
                            push("阅读任务跳不动",
                                 "「%s」挂满 %d 分钟没等到平台确认，也找不到下一节，请人工处理。"
                                 % (_name_now, READING_MAX // 60), level="warn")
                        last_video_click_ts = time.time()
                        continue
                    if _done_hint:
                        # 原地打转看门狗（2026-10-25 现场：14.10 平台已确认完成，
                        # 但点下一节点不动，页面每 6 秒刷一次"确认完成"空转 3 分钟，
                        # 最后被无视频兜底暂停 —— 用户看到的就是"又卡住了"）。
                        # NEXT_JS 能返回坐标 ≠ 翻页成功，所以这里必须核对节名有没有真的变。
                        if _LOOP.get("_spin_name") == _name_now:
                            _LOOP["_spin_n"] = _LOOP.get("_spin_n", 0) + 1
                        else:
                            # 节名真的变了 = 上一节脱困成功，重置全部计数
                            _LOOP["_spin_name"] = _name_now
                            _LOOP["_spin_n"] = 1
                            _LOOP["_spin_reloads"] = 0
                            _LOOP.pop("_spin_alerted", None)
                        if _LOOP["_spin_n"] >= 3:
                            _rl = _LOOP.get("_spin_reloads", 0) + 1
                            _LOOP["_spin_reloads"] = _rl
                            _LOOP["_spin_n"] = 0
                            if _rl <= 3:
                                log("[卡住] 同一节连续 3 次判定完成却翻不动,整页重载 (%d/3): %s" % (_rl, _name_now))
                                emit("同一节翻不动，重新加载页面")
                                _LOOP["reading_since"] = None
                                _LOOP["reading_name"] = None
                                # 注意：这里不能再清 _spin_name。以前清了，下一轮名字对不上
                                # 就走 else 把 _spin_reloads 重置回 0，日志永远是 (1/3)，
                                # 无限重载 25 分钟也升不到「叫人」（2026-12-11 现场）。
                                try:
                                    cdp.call("Page.reload", {"ignoreCache": True}, timeout=15)
                                    _reset_inject_state()
                                    _reset_catalog_scan()
                                except Exception as _e:
                                    log("[卡住] 重载失败:", _e)
                                write_status()
                                _wait_reload_or_cmd(cdp, 8.0)
                                last_video_click_ts = time.time()
                                continue
                            if not _LOOP.get("_spin_alerted"):
                                _LOOP["_spin_alerted"] = True
                                notify(_title(), "「%s」平台说已完成但页面翻不动,重载 3 次没恢复,请人工看一眼" % _name_now)
                                push("翻页卡死", "「%s」平台已确认完成，但页面反复翻不动，重载 3 次无效，请人工处理。"
                                     % _name_now, level="warn")
                                emit("⚠️ 翻页卡死，需要人工:" + _name_now)
                        _LOOP["reading_since"] = None
                        _LOOP["reading_name"] = None
                        _LOOP["ppt"] = {"active": False}
                        emit("阅读任务完成确认,进入下一节")
                        log("[阅读] 平台确认阅读完成:", _name_now)
                        try:
                            r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                            coord = r and r.get("result", {}).get("value")
                            if coord and coord.get("x"):
                                _click_coord(cdp, coord)
                                _mark_advance()
                        except Exception:
                            pass
                        last_video_click_ts = time.time()
                        continue
                    # 等待完成：把阅读容器直接滚到底或逐页推进 PPT（学习通以“读过底部”+阅读时长授予任务点，雨课堂逐页点击）。
                    _doc_gap = float(getattr(ADP, "doc_step_sec", 12) or 12)
                    if time.time() - last_flip_ts > _doc_gap:
                        last_flip_ts = time.time()
                        fr = _eval_pdf_module(cdp, SCROLL_PDF_JS) if getattr(ADP, "needs_iframe", False) else None
                        if fr is None:
                            try:
                                fr = cdp.call("Runtime.evaluate", {"expression": SCROLL_PDF_JS, "returnByValue": True})
                            except Exception:
                                fr = None
                        fv = (fr or {}).get("result", {}).get("value")
                        if fv:
                            _fvs = str(fv)[:50]
                            if _fvs == "ppt:no-thumbs":
                                # 这个课件根本没有可点的缩略图（随堂测验转的课件、纯图文、
                                # 或者页面结构变了）。以前会每 3 秒空按一次方向键，挂满 12 分钟
                                # 才超时跳过（2026-12-11 现场 261 次）。现在连续两次就换下一份。
                                if _LOOP.get("_no_thumbs_name") != _name_now:
                                    _LOOP["_no_thumbs_name"] = _name_now
                                    _LOOP["_no_thumbs_n"] = 0
                                _LOOP["_no_thumbs_n"] = _LOOP.get("_no_thumbs_n", 0) + 1
                                if _LOOP["_no_thumbs_n"] >= 2:
                                    log("[PPT] 课件没有可点缩略图,跳过:", _name_now)
                                    emit("跳过无缩略图课件:" + (_name_now or "雨课堂"))
                                    _mark_section_skipped(_name_now, "课件无可点缩略图(多半是随堂测验/图文),已跳过")
                                    _LOOP["reading_since"] = None
                                    _LOOP["reading_name"] = None
                                    _LOOP["ppt"] = {"active": False}
                                    _LOOP["_no_thumbs_n"] = 0
                                    try:
                                        r = cdp.call("Runtime.evaluate",
                                                     {"expression": _next_expr(), "returnByValue": True})
                                        coord = r and r.get("result", {}).get("value")
                                        if coord and coord.get("x"):
                                            _click_coord(cdp, coord)
                                            _mark_advance()
                                    except Exception:
                                        pass
                                    time.sleep(3)
                                    continue
                                time.sleep(2)
                                continue
                            if _fvs.startswith("ppt:"):
                                log("[PPT] 推进:", _fvs)
                                emit("刷 PPT 进度: " + _fvs)
                                try:
                                    _ps = cdp.call("Runtime.evaluate", {"expression": "window.__YKT_PPT_STATE||null", "returnByValue": True})
                                    _pv = (_ps or {}).get("result", {}).get("value")
                                    if isinstance(_pv, dict) and int(_pv.get("total") or 0) > 0:
                                        _LOOP["ppt"] = {
                                            "active": True,
                                            "cur": int(_pv.get("cur") or 0),
                                            "total": int(_pv.get("total") or 0),
                                            "unread": int(_pv.get("unread") or 0),
                                            "done": bool(_pv.get("done")),
                                            "title": str(_pv.get("title") or _name_now or "")[:40],
                                        }
                                        write_status()
                                except Exception:
                                    pass
                            else:
                                log("[阅读] 滚到底:", _fvs)
                    # 阅读期间也要刷新状态文件，防止看门狗把正常挂时长的驱动当卡死重启
                    if time.time() - _LOOP.get("_last_dw_ts", 0) > 8:
                        _LOOP["_last_dw_ts"] = time.time()
                        write_status()
                    if time.time() - _LOOP.get("_last_dw_log", 0) > 25:
                        _LOOP["_last_dw_log"] = time.time()
                        log("[阅读] 挂阅读时长 (%ds, %s)" % (time.time() - _LOOP["reading_since"], _name_now))
                    # 1.5s 而不是 0.4s：翻页节奏由 _doc_gap（雨课堂 3s / 超星 12s）控制，
                    # 这里只是"没事干等下一拍"。0.4s 会让整条主循环每 0.4s 全套重跑
                    # （读 3 个状态文件 + 全 contexts STATUS_JS + 目录 DOM），阅读/PPT 页
                    # 每秒白做 30~80 次 CDP 往返（2026-12-13 效率审查 P0-1）。
                    time.sleep(1.5)
                    continue
                # 分诊没认出来时，再看一眼本节任务点清单兜底（只收真正的任务点）。
                if not _kind:
                    _tps = _task_points(cdp)
                    _left_kinds = set(str(x.get("kind") or "") for x in _tps if not x.get("done"))
                    if "work" in _left_kinds:
                        _kind = "work"
                    elif "doc" in _left_kinds:
                        _kind = "doc"
                    elif "video" in _left_kinds or "audio" in _left_kinds:
                        _kind = "video"
                    if _kind:
                        _LOOP["kind"] = _kind
                # —— 非视频任务分诊：页面里确实是测验/作业页 → 记一笔、提醒人工，然后试着点下一节 ——
                if _kind in ("work", "quiz"):
                    _mf = _name_now or (_LOOP.get("memory") or {}).get("current", "")
                    if _mf and _LOOP.get("_work_alert") != _mf:
                        _LOOP["_work_alert"] = _mf
                        _LOOP.setdefault("failures", {})[_mf] = "测验/作业/资料页面,需人工"
                        emit("非视频任务,提醒人工:" + _mf)
                        notify(_title(), "非视频任务需要人工:" + _mf)
                        log("[分诊] 非视频任务(%s):" % _kind, _mf)
                    if time.time() - last_manskip_ts > 90:
                        last_manskip_ts = time.time()
                        try:
                            nr = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                            nc = nr and nr.get("result", {}).get("value")
                            if nc and nc.get("x"):
                                click(cdp, nc["x"], nc["y"]); emit("跳过非视频任务")
                                _mark_advance()
                        except Exception:
                            pass
                    last_video_click_ts = time.time()
                    # 同上：非视频页 90s 才尝试点下一节，0.4s 空转纯浪费（P0-1）
                    time.sleep(1.5)
                    continue
                # —— 卡点检测：页面 90 秒纹丝不动 + 还有下一节可点 + 当前节没做完 →
                #    大概率是优课闯关锁（做完这节才解锁下一节）或弹窗挡路。转"等待人工"，
                #    不再瞎点以免打断人做测验；人做完后由顶部的等待轮询自动继续。
                try:
                    _ir = cdp.call("Runtime.evaluate", {"expression": "(location.href||'').slice(-140)", "returnByValue": True})
                    _page_now = (_ir or {}).get("result", {}).get("value") or ""
                except Exception:
                    _page_now = ""
                if _page_now:
                    if _page_now == _LOOP.get("_page_ident"):
                        if not _LOOP.get("_ident_since"):
                            _LOOP["_ident_since"] = time.time()
                    else:
                        _LOOP["_page_ident"] = _page_now
                        _LOOP["_ident_since"] = time.time()
                _stall = time.time() - (_LOOP.get("_ident_since") or time.time())
                if _stall > 90 and not _LOOP.get("wait_unlock"):
                    _cur, _done = _active_section(cdp)
                    if _cur and not _done and not QUIZ_RE.search(_cur):
                        try:
                            _nr = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                            _nc = _nr and _nr.get("result", {}).get("value")
                        except Exception:
                            _nc = None
                        if _nc and _nc.get("x"):
                            _LOOP["wait_unlock"] = {"since": time.time(), "section": _cur}
                            emit("疑似闯关卡点,等待人工:" + _cur)
                            notify(_title(), "可能被闯关卡住:" + _cur + "。请人工完成上面的测验/题目,我会每30秒检查一次并自动继续")
                            log("[等待] 页面 90 秒未动,疑似闯关,转入等待人工:", _cur)
                            last_video_click_ts = time.time()
                            write_status()
                            time.sleep(3)
                            continue
                # 文档优先平台（雨课堂）不在这里点目录条目：实测「学习日志」页每条只是
                # 「标题 缺勤/已签到」的流水，合成点击后 URL 根本不跳，驱动每 6 秒重复点
                # 同一条，还会挑到「第十三章测试题(2)」这种整份是题目的课件
                # （2026-12-11 现场 23:45:51 起连续两轮点同一条不动）。
                # 这类平台交给下面的 doc_first 分支用接口直接拿课件地址。
                if not getattr(ADP, "doc_first", False):
                    try:
                        vr = cdp.call("Runtime.evaluate", {"expression": CLICK_VIDEO_JS, "returnByValue": True})
                        vc = vr and vr.get("result", {}).get("value")
                        if vc and vc.get("x"):
                            log("section page -> click 视频 resource")
                            click(cdp, vc["x"], vc["y"]); emit("加载视频资源"); last_video_click_ts = time.time()
                        else:
                            sr = cdp.call("Runtime.evaluate", {"expression": _cfs_expr(), "returnByValue": True})
                            sc = sr and sr.get("result", {}).get("value")
                            if sc and sc.get("x"):
                                log("chapter expanded -> click first section:", sc.get("info"))
                                click(cdp, sc["x"], sc["y"]); emit("进入下一章首节"); last_video_click_ts = time.time()
                                _mark_advance()
                    except Exception:
                        pass
            if (not st) and (not _LOOP.get("needs_login")) and (not _CTL["paused"]):
                # —— 标签页跑偏自检（2026-10-27）——
                # 驱动抱着一个 target 就不再核对了：用户在浏览器里点回目录、或平台把学习页
                # 换到别的标签之后，evaluate 还是通的，但问到的是个人空间/平台首页 ——
                # 没 chapterId、没课程目录、没视频，日志只剩「没有课程目录 / 连续无视频」，
                # 一直卡到重启（2026-10-27 现场：22:15 之后 1 小时一次视频都没认出）。
                # 这里每 30 秒核一次"我连的还是不是能刷的页"，不是就抛出去走重连、重新挑标签。
                if time.time() - (_LOOP.get("_url_check_ts") or 0) > 30:
                    _LOOP["_url_check_ts"] = time.time()
                    try:
                        _hu = cdp.call("Runtime.evaluate", {"expression": "(location.href||'')",
                                                            "returnByValue": True})
                        _hu = (_hu or {}).get("result", {}).get("value") or ""
                    except Exception:
                        _hu = ""
                    _brush = (getattr(ADP, "brush_re", "") or "")
                    if _hu and _brush and not re.search(_brush, _hu, re.I):
                        # 先看有没有其它更好的标签页（尤其是已进入课程页的）；
                        # 如果全浏览器只有当前这一张首页，就不反复断连重连刷屏。
                        _alt = None
                        try:
                            _alt = find_tab(platform=_LOOP.get("platform_key") or None) or find_tab()
                        except Exception:
                            _alt = None
                        if _alt and _alt.get("id") != _LOOP.get("target_id"):
                            raise ConnectionError("当前标签已不是课程页(%s),重新挑标签" % _hu[:70])
                # —— 上下文自愈（2026-10-27）——
                # 页面里明明挂着视频 iframe，却一个视频都认不出来 → 多半是执行上下文列表
                # 废了（见 _resync_contexts 的注释）。每 60 秒最多重放一次。
                if time.time() - (_LOOP.get("_ctx_heal_ts") or 0) > 60:
                    try:
                        _vi = cdp.call("Runtime.evaluate", {"expression":
                            "document.querySelectorAll('iframe[src*=\"/ananas/modules/video\"],"
                            "iframe[src*=\"video\"]').length", "returnByValue": True})
                        _vi_n = int((_vi or {}).get("result", {}).get("value") or 0)
                    except Exception:
                        _vi_n = 0
                    if _vi_n > 0:
                        _LOOP["_ctx_heal_ts"] = time.time()
                        _n_old = len(contexts)
                        _resync_contexts(cdp, contexts)
                        log("[自愈] 页面上有视频帧但认不出视频，已重放页面上下文(原 %d 个)" % _n_old)
                        time.sleep(0.5)
                # —— 文档优先平台的「无视频」兜底（2026-12-11）——
                # 雨课堂这类以 PPT/图文为主的平台，页面没有 <video> 是常态。
                # 老逻辑会把它当异常：40 秒后标「长时间无视频/页面加载失败」，
                # 3 分钟再整页重载，最后自动暂停（今日误报 33 次、误暂停 4 次）。
                # 这里改成：安静地找下一份可刷课件，找不到就等，不报错不暂停。
                if getattr(ADP, "doc_first", False):
                    _LOOP["no_video_since"] = 0
                    _LOOP["dead_end"] = 0
                    _LOOP.pop("_novid_since", None)
                    # 刚用接口导航到新课件时给页面加载时间。雨课堂一份 200+ 页的 PPT
                    # 要好几秒才渲染出缩略图；以前导航后 3 秒就开始判定，页面还空着，
                    # NEXT_JS 只找到「返回」按钮，驱动把它点掉 → 回目录 → 接口再开 →
                    # 来回跳（2026-12-11 现场 23:49:08 打开、23:49:17 就点返回）。
                    _nav_since = _LOOP.get("_doc_nav_since", 0)
                    if _nav_since and time.time() - _nav_since < 15:
                        time.sleep(2)
                        continue
                    _adv = False
                    _dn_js = getattr(ADP, "doc_next_js", "") or ""
                    # 接口优先：雨课堂的目录页（学习日志）条目点了不跳转，靠点击只是
                    # 原地打转；接口能直接给出「下一份未完成课件」的播放页地址。
                    # 每 60 秒最多问一次，避免 6 秒一请求被平台当异常流量。
                    # 间隔 120 秒；调用失败时把时间戳推到 4 分钟后（负差值 → 不进分支）。
                    # 2026-12-11 00:10 现场：连调几次后页面里的 fetch 直接挂住不返回，
                    # 同步 evaluate 却正常 —— 是平台接口在限流，越重试越回不来。
                    if _dn_js and time.time() - _LOOP.get("_dn_ts", 0) > 120:
                        _LOOP["_dn_ts"] = time.time()
                        try:
                            # 30 秒：这个脚本要先 fetch 学习日志接口再返回，
                            # PPT 页本身在渲染缩略图时会把 evaluate 拖慢，
                            # 25 秒实测会超时（2026-12-11 00:10:05 现场）。
                            _nr = cdp.call("Runtime.evaluate",
                                           {"expression": _dn_js, "returnByValue": True,
                                            "awaitPromise": True}, timeout=30)
                            _nu = (_nr or {}).get("result", {}).get("value")
                        except Exception as _e:
                            _nu = None
                            _LOOP["_dn_ts"] = time.time() + 240   # 失败后退避 4 分钟
                            log("[PPT] 接口挑课件失败(退避4分钟):", _e)
                        if isinstance(_nu, str) and _nu.startswith("http"):
                            log("[PPT] 接口挑到下一份课件:", _nu[-46:])
                            emit("打开下一份课件")
                            try:
                                cdp.call("Page.navigate", {"url": _nu}, timeout=15)
                                _mark_advance()
                                _reset_catalog_scan()
                                _LOOP.pop("_wait_doc_log_ts", None)
                                _LOOP["_doc_nav_since"] = time.time()
                                time.sleep(2)
                                continue
                            except Exception as _e:
                                log("[PPT] 打开下一份课件失败:", _e)
                        elif _nu == "__ALL_DONE__":
                            # 整门课件收尾：与视频平台 finished_all 对齐——
                            # 标完成 + 手机推送 + 停止推进，不再空转刷接口。
                            if not _LOOP.get("finished_all"):
                                _LOOP["finished_all"] = True
                                emit("这门课的课件都刷完了")
                                log("[PPT] 这门课的课件都刷完了")
                                _ykt_title = str(_LOOP.get("course_name") or "").strip()
                                push("雨课堂刷完了",
                                     "「%s」的课件都刷完了，测验/作业还需要你手动做。" % (_ykt_title or "这门课"),
                                     level="info")
                    if not _adv:
                        # 接口没给（限频期内 / 平台没这个能力）时，退回点目录条目兜底。
                        # doc_next_js 为空串 = 老平台，行为与改动前一模一样。
                        try:
                            _r = cdp.call("Runtime.evaluate", {"expression": _next_expr(),
                                                               "returnByValue": True})
                            _c = _r and _r.get("result", {}).get("value")
                            # 有接口挑课件能力的平台，别用「返回课程目录」兜底：
                            # 接口偶尔超时时会落到这条路径上，一点就离开还没刷完的
                            # 课件（2026-12-11 00:10:10 现场，158/169 就走了）。
                            if _c and _c.get("x") and _dn_js and "返回" in str(_c.get("info") or ""):
                                _c = None
                            if _c and _c.get("x"):
                                _click_coord(cdp, _c)
                                _mark_advance()
                                _adv = True
                                log("[PPT] 当前页没有可刷内容,进入下一份课件:", (_c.get("info") or "")[:40])
                        except Exception:
                            pass
                    if not _adv:
                        # 限频：原来每 6 秒刷一条，EVENTS 只有 12 条，几轮就把
                        # 「跳过无缩略图课件」这类有效信息挤出去了。
                        if time.time() - _LOOP.get("_wait_doc_log_ts", 0) > 60:
                            _LOOP["_wait_doc_log_ts"] = time.time()
                            emit("等页面上出现可刷课件")
                    time.sleep(6)
                    continue
                if not _LOOP.get("no_video_since"):
                    _LOOP["no_video_since"] = time.time()
                elif time.time() - _LOOP["no_video_since"] > 40:
                    f = (_LOOP.get("memory") or {}).get("current", "")
                    if f:
                        _LOOP.setdefault("failures", {})[f] = ("测验/作业(需人工)" if QUIZ_RE.search(f)
                                                              else "页面加载失败/无视频")
                        log("[异常] 长时间无视频,标记失败并尝试跳过:", f)
                        if QUIZ_RE.search(f):
                            emit("遇到非视频小节,提醒人工:" + f)
                            notify(_title(), "遇到测验/作业:" + f)
                        else:
                            emit("页面加载失败,尝试跳过")
                            notify(_title(), "任务加载失败:" + f)
                    if f and QUIZ_RE.search(f):
                        _LOOP["quiz_streak"] = _LOOP.get("quiz_streak", 0) + 1
                        if _LOOP["quiz_streak"] >= 2 and not _LOOP.get("wait_unlock"):
                            # 停在测验上不动 → 不硬暂停了，转"等待人工"：人把测验做完自动继续
                            _LOOP["quiz_streak"] = 0
                            _LOOP["wait_unlock"] = {"since": time.time(), "section": f}
                            emit("⚠️ 遇到测验/作业:" + f + ",等待人工完成后自动继续")
                            log("[等待] 停在测验任务上,转入等待人工:", f)
                            notify(_title(), "遇到测验:" + f + "。请人工完成,我每30秒检查一次,做完自动继续")
                            write_status()
                            time.sleep(3)
                            continue
                    else:
                        _LOOP["quiz_streak"] = 0
                    _LOOP["no_video_since"] = 0
                    # 兜底：真的长时间（3 分钟）没有视频才停。原来按"轮数"算，
                    # 每轮 3 秒，4 轮 ≈ 12 秒就暂停，页面抖一下就"卡住"了。
                    if not _LOOP.get("_novid_since"):
                        _LOOP["_novid_since"] = time.time()
                    if time.time() - _LOOP["_novid_since"] > 180:
                        # 先别急着停：3 分钟没视频绝大多数是页面/播放器卡死，
                        # 整页重载能救回来（2026-10-25 14.10 就是重载后才恢复）。
                        _nr = _LOOP.get("_novid_reloads", 0)
                        if _nr < 2:
                            _LOOP["_novid_reloads"] = _nr + 1
                            _LOOP["_novid_since"] = 0
                            log("[异常] 连续 3 分钟无视频,先整页重载再试 (%d/2)" % (_nr + 1))
                            emit("长时间无视频，正在重新加载页面")
                            try:
                                cdp.call("Page.reload", {"ignoreCache": True}, timeout=15)
                                _reset_inject_state()
                                _reset_catalog_scan()
                            except Exception as _e:
                                log("[异常] 重载失败:", _e)
                            write_status()
                            _wait_reload_or_cmd(cdp, 8.0)
                            continue
                        _LOOP["_novid_reloads"] = 0
                        _CTL["paused"] = True
                        _CTL["reason"] = "连续 3 分钟没有任何视频(可能只剩测验/页面异常),已暂停"
                        emit("⚠️ 连续无视频,已自动暂停")
                        log("[暂停] 连续 3 分钟找不到可播视频,自动暂停")
                        notify(_title(), "连续 3 分钟无视频,已自动暂停,请检查页面")
                        _LOOP["_novid_since"] = 0
                        write_status()
                        time.sleep(3)
                        continue
                    advanced = False
                    try:
                        r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                        coord = r and r.get("result", {}).get("value")
                        if coord and coord.get("x"):
                            _click_coord(cdp, coord); emit("跳过异常任务")
                            _mark_advance()
                            advanced = True
                    except Exception:
                        pass
                    # 找不到"下一个未完成任务"：先看课程是不是真做完了，
                    # 还有任务点就绝不判"全刷完"——之前这里直接暂停，页面一抖就再也不动，
                    # 用户看到的就是"卡住了刷不了"。
                    if advanced:
                        _LOOP["dead_end"] = 0
                    else:
                        _LOOP["dead_end"] = _LOOP.get("dead_end", 0) + 1
                        if _LOOP["dead_end"] >= 3:
                            _c = _LOOP.get("course") or {}
                            _left = (_c.get("sections_total") or 0) - (_c.get("sections_done") or 0)
                            # 先确认页面真的在课程里。页面被甩去登录页 / 个人空间 / enc 校验失败时，
                            # sections_total 是旧的或空的，_left 会算成 0 —— 于是误判「本课程已无剩余
                            # 可刷任务」并自动暂停（2026-10-25 踩过：明明还有 338 个任务点没做，
                            # 面板却说刷完了）。这种时候要的是「等你打开课程」，不是「宣布完工」。
                            try:
                                _cat_js = (getattr(ADP, "CATALOG_JS", "")
                                           or "document.querySelectorAll('.posCatalog_select, "
                                              ".chapter_item, .timeline h3').length")
                                _nt = cdp.call("Runtime.evaluate", {"expression": _cat_js,
                                                                    "returnByValue": True})
                                _cat_n = int((_nt or {}).get("result", {}).get("value") or 0)
                            except Exception:
                                _cat_n = 0
                            if _cat_n <= 0:
                                _LOOP["dead_end"] = 0
                                _LOOP["novid_cycles"] = 0
                                # 这页既没视频也没课程目录（新版课程门户 / 列表 / 登录页）：
                                # 别一直原地劝用户“点进任意一节”。另一家开着真课页就切过去
                                # （2026-10-30 现场：学习通门户占着，优课真课页一直没被刷）。
                                try:
                                    _hu2 = cdp.call("Runtime.evaluate", {
                                        "expression": "(location.href||'')",
                                        "returnByValue": True})
                                    _hu2 = (_hu2 or {}).get("result", {}).get("value") or ""
                                except Exception:
                                    _hu2 = _LOOP.get("tab_url") or ""
                                _brush2 = (getattr(ADP, "brush_re", "") or "")
                                _cur_is_brush = bool(
                                    _brush2 and _hu2 and re.search(_brush2, _hu2, re.I))
                                _alt = None if _cur_is_brush else other_brush_tab(
                                    _LOOP.get("platform_key") or "")
                                if _alt and time.time() - (_LOOP.get("_cross_switch_ts") or 0) > 120:
                                    _LOOP["_cross_switch_ts"] = time.time()
                                    _alt_name = getattr(get_by_key(_alt[0]), "name", _alt[0])
                                    log("[等待] 当前页没有视频和课程目录，改接「%s」的真课页: %s" %
                                        (_alt_name, (_alt[1].get("url") or "")[:60]))
                                    if do_switch(_alt[0], _alt[1]):
                                        emit("当前页不能刷，已自动切到「%s」" % _alt_name)
                                        continue
                                emit("页面不在课程里 —— 请在浏览器打开课程，点进任意一节")
                                log("[等待] 页面上没有课程目录，不判定「刷完了」")
                                time.sleep(10)
                            elif _left > 0:
                                _LOOP["dead_end"] = 0
                                _LOOP["novid_cycles"] = 0
                                emit("没找到下一节，但还有 %d 个任务点 —— 请在浏览器里点进任意一节" % _left)
                                log("[重试] 还有 %d 个任务点没做，不判定结束，10 秒后再试" % _left)
                                time.sleep(10)
                            else:
                                _CTL["paused"] = True
                                _CTL["reason"] = "本课程已无剩余可刷任务(仅剩测验/作业)"
                                emit("⚠️ 本课程已无剩余视频任务,已自动暂停")
                                log("[完成] 连续 %d 次找不到下一个未完成任务,自动暂停" % _LOOP["dead_end"])
                                notify(_title(), "本课程已无剩余视频任务,已自动暂停")
            elif st:
                _LOOP["no_video_since"] = 0
                _LOOP["dead_end"] = 0
                _LOOP["novid_cycles"] = 0
                _LOOP.pop("_novid_since", None)
            try:
                qs = _eval_video(cdp, ADP.QUIZ_STATUS_JS)
                _LOOP["quiz"] = (qs and qs.get("result", {}).get("value")) or {"active": False, "kind": None}
            except Exception:
                pass

            # 手动暂停的真话校验：pause 命令发出去了，但视频还在播？
            # vid_ctx 还没建立/上下文失效时 PAUSE_JS 会空转，面板却显示“已暂停”。
            # 这里每 2 秒补发一次，直到实测确认停住（诊断为暂停可能落空，2026-10-24 修复）。
            if _CTL["paused"] and st and not st.get("paused") and not st.get("ended") \
                    and time.time() - (_LOOP.get("_pause_enforce_ts") or 0) > 2:
                _LOOP["_pause_enforce_ts"] = time.time()
                try:
                    _eval_video(cdp, ADP.PAUSE_JS)
                except Exception:
                    pass

            # keep it silent (background playback must not disturb the user)
            if settings_sound():
                # 设置里允许出声：视频自己把静音关掉（mp3/视频都管）
                if st and st.get("muted") is True:
                    try:
                        _eval_video(cdp, getattr(ADP, "UNMUTE_JS", ""))
                        _LOOP["_mute_note"] = "已开声"
                    except Exception:
                        pass
            elif st and st.get("muted") is False:
                try:
                    _eval_video(cdp, ADP.MUTE_JS)
                    emit("已静音")
                except Exception:
                    pass

            if st:
                # 状态没变就至少隔 30 秒记一条，别让这行把 driver.log 刷成天级 MB
                _vsig = "%s/%s/%s/%s" % (st.get("paused"), st.get("ended"), st.get("rate"),
                                         (_LOOP["quiz"] or {}).get("kind"))
                if _vsig != _LOOP.get("_video_log_key") or \
                        time.time() - _LOOP.get("_video_log_ts", 0) > 30:
                    _LOOP["_video_log_key"] = _vsig
                    _LOOP["_video_log_ts"] = time.time()
                    log("video paused=%s ended=%s %s/%s rate=%s quiz=%s" % (
                        st.get("paused"), st.get("ended"), st.get("t"), st.get("d"), st.get("rate"),
                        (_LOOP["quiz"] or {}).get("kind")))

            # ---- 播没播，由实测推进说了算（paused/rate 都会骗人）----
            _ps, _xs = truth_update(st)
            _LOOP["play_state"] = _ps
            _LOOP["x_speed"] = _xs

            # ---- 卡住 5 分钟就喊人（自救逻辑在后面，这里只负责通知）----
            if st and _ps == "stalled" and not _CTL["paused"]:
                _LOOP["_last_stall_ts"] = time.time()
                if not _LOOP.get("_stall_first"):
                    _LOOP["_stall_first"] = time.time()
                elif (time.time() - _LOOP["_stall_first"] > 300) and not _LOOP.get("_stall_pushed"):
                    _LOOP["_stall_pushed"] = True
                    log("[卡住] 5 分钟没推进，已通知")
                    push("视频卡住了", "已经 5 分钟没有推进，正在自动重试。一直不动多半是网络或平台限流。",
                         level="warn")
            elif _ps != "stalled":
                # 不能一不是 stalled 就清零：下面自救的 pause→play 会让视频闪
                # 一下暂停态（一两秒），一闪清零 → 5 分钟提醒永远到不了。
                # 距上一次 stalled 满 15 秒，才算真的缓过来（2026-10-24 修复）。
                if time.time() - _LOOP.get("_last_stall_ts", 0) > 15:
                    _LOOP["_stall_first"] = 0
                    _LOOP["_stall_pushed"] = False

            # ---- 卡住自救：实测确认没推进 25 秒，才动手 ----
            if st and _ps == "stalled" and not _CTL["paused"]:
                _LOOP["_last_stall_ts"] = time.time()
                _lk = _LOOP.get("_stall") or {}
                if not _lk.get("since"):
                    _LOOP["_stall"] = {"since": time.time(), "tries": 0}
                elif time.time() - _lk["since"] > 25:
                    _tries = _lk.get("tries", 0)
                    _LOOP["_stall"] = {"since": time.time(), "tries": _tries + 1}
                    _v_uid = str((st or {}).get("vid") or "").strip()
                    _v_pick = (
                        "var v=(%s?document.querySelector('[data-cx-vid=\"'+%s+'\"]'):null)"
                        "||document.querySelector('video:not([data-cx-hold]),audio:not([data-cx-hold])')"
                        "||document.querySelector('video,audio');"
                        % (json.dumps(_v_uid), json.dumps(_v_uid))
                    )
                    if _tries == 0:
                        log("[卡死] 25 秒没推进，重启播放管线")
                        emit("视频卡住 → 重启播放")
                        try:
                            _eval_video(cdp, _v_pick +
                                             "if(v){try{v.pause();setTimeout(function(){v.play()},200)}catch(e){}}")
                        except Exception:
                            pass
                    elif _tries == 1:
                        log("[卡死] 仍未推进，往前 seek 1 秒")
                        emit("视频卡住 → 微调进度")
                        try:
                            _eval_video(cdp, _v_pick +
                                             "if(v){try{v.currentTime=v.currentTime+1;v.play()}catch(e){}}")
                        except Exception:
                            pass
                    elif _tries >= 2 and not _LOOP.get("_stall_warned"):
                        # 不再瞎折腾：这基本是浏览器自己的媒体管线坏了，只有重开窗口能救
                        _LOOP["_stall_warned"] = True
                        emit("⚠️ 视频一直不动：关掉刷课浏览器窗口重开")
                        push("视频一直不动",
                             "多半是刷课那个浏览器窗口卡了。关掉它（整个 Edge 窗口），"
                             "重新双击「开始刷课」即可，进度不会丢。",
                             level="alert")
                        log("[卡死] 两招都无效，判定浏览器媒体管线异常，已弹窗提醒重开窗口")
            else:
                # 自救动作自己会让视频闪一下暂停态；一闪就把 _stall 清零的话，
                # 计数永远停在第一招（暂停/播放），seek 微调和弹窗提醒全轮不上
                # —— 今晚实测卡在 717 秒 3 分钟、同一招重复 6 次（2026-10-24 修复）。
                # 距上次 stalled 满 15 秒才算真缓过来；顺便重新武装弹窗提醒。
                if time.time() - _LOOP.get("_last_stall_ts", 0) > 15:
                    _LOOP.pop("_stall", None)
                    _LOOP.pop("_stall_warned", None)

            # ---- 加载不出来也要说话：一直 loading 说明这个浏览器拿不到视频流 ----
            if st and _ps == "loading":
                _ls = _LOOP.get("_load_since")
                if not _ls:
                    _LOOP["_load_since"] = _ls = time.time()
                if time.time() - _ls > 90 and not _LOOP.get("_load_warned"):
                    _LOOP["_load_warned"] = True
                    emit("⚠️ 视频 90 秒还没加载出来：关掉刷课浏览器窗口重开")
                    notify(_title(), "视频一直加载不出来。关掉刷课那个浏览器窗口，"
                                     "重新双击一键刷课就好。")
                    log("[加载] 90 秒没拿到视频元数据，判断浏览器取流失败，已提醒用户")
            else:
                _LOOP.pop("_load_since", None)
                _LOOP.pop("_load_warned", None)

            # 4b) 把倍速顶到目标值。优课走原生菜单（TRUSTED 点击），学习通直接改 playbackRate。
            #     目标值：看板设置里选了就用 TA 的；没选（rate=0）用平台建议（训练脚本原生最高档）。
            #     设的不是平台原生 2x 档时，优课的原生菜单点不准，改走直接赋值。
            target_rate_v = target_rate()
            # 倍速变了（看板改了设置 / 换了平台）就下发一次给页面脚本，
            # 让 inject_chx.js 的 __CX_RATE 跟着走，否则它没目标值只能干看着
            if _LOOP.get("_rate_pushed") != target_rate_v:
                try:
                    push_rate_env(cdp, contexts, target_rate_v)
                except Exception:
                    pass
            _native_menu_ok = abs(target_rate_v - 2.0) < 0.01
            if st and (not _CTL["paused"]) and st.get("rate") is not None and st.get("rate") < target_rate_v - 0.01 and time.time() - last_speed_ts > 6:
                last_speed_ts = time.time()
                done_speed = False
                if _native_menu_ok and SPEED_JS and SPEED_JS.strip() != "null":
                    try:
                        cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 180, "y": 280})
                    except Exception:
                        pass
                    time.sleep(0.25)
                    r = cdp.call("Runtime.evaluate", {"expression": SPEED_JS, "returnByValue": True})
                    a = r and r.get("result", {}).get("value")
                    if a and a.get("act") == "item":
                        click(cdp, a["x"], a["y"]); done_speed = True
                        log("set %.2gx (native menu item)" % target_rate_v); emit("已设置 %g 倍速(原生菜单)" % target_rate_v)
                    elif a and a.get("act") == "btn":
                        click(cdp, a["x"], a["y"]); time.sleep(0.35)
                        r2 = cdp.call("Runtime.evaluate", {"expression": SPEED_JS, "returnByValue": True})
                        a2 = r2 and r2.get("result", {}).get("value")
                        if a2 and a2.get("act") == "item":
                            click(cdp, a2["x"], a2["y"]); done_speed = True
                            log("set %.2gx (native menu item)" % target_rate_v); emit("已设置 %g 倍速(原生菜单)" % target_rate_v)
                if not done_speed:
                    try:
                        _eval_video(cdp, ADP.rate_js())
                        log("set rate -> %.2g (direct)" % target_rate_v); emit("已设置 %g 倍速" % target_rate_v)
                    except Exception:
                        pass

            # —— 一节刷完后的去留：看板设置里的“完成后” ——
            # finish（默认）：播到本节结束，再等平台确认，观感最像真人；
            # skip：任务点一到账（播放到 90% 左右平台就给点数）随机过几秒就切下一节，省一点时间。
            _fin_mode = load_settings().get("finish_action") or "finish"
            _mem_now = _LOOP.get("memory") or {}
            _confirm_now = bool(_mem_now.get("current_done"))
            _ratio_now = 0.0
            try:
                if st and st.get("d"):
                    _ratio_now = (st.get("t") or 0) / float(st["d"])
            except Exception:
                _ratio_now = 0.0
            _move_on, _all_ended, _min_ratio, _vlist = _decide_move_on(
                _fin_mode, _confirm_now, _LOOP.get("vid_list"), _ratio_now, ended)
            # 多任务点的说明已经在上面按任务点身份打印过了（同名视频会明确写
            # “平台按任务点分别计数，不是重复播放”），这里不再重复刷一行。
            # 翻节后的“必须真播过”闸门：换节瞬间旧视频帧常常还挂在页面里
            # （ended=True, t=d），驱动会立刻又判“这节播完了”→ 再翻一次 → 原地打转/来回跳。
            # 所以翻了节就先挂上 advance_need_play，只有真看到新视频推进过（t>2 且没结束）
            # 才允许下一次判完成。别用时间冷却硬等——页面加载快慢差很多，等短了没用、等长了白等。
            if _move_on and _LOOP.get("advance_need_play"):
                _move_on = False
            if _move_on and _mem_now.get("current") and (not _CTL["paused"]) and (not _LOOP.get("finished_all")) and (time.time() - _LOOP.get("advance_ts", 0) > 10):
                ver = _LOOP.get("verify")
                cur_name = _mem_now.get("current", "")
                if ver and ver.get("name") and ver["name"] != cur_name:
                    _LOOP["verify"] = None
                    ver = None
                if not ver:
                    # skip 档在这里摇一个“再晾几秒”的随机数：既不是 0 秒刹走，
                    # 也不是固定值——像真人看完一处就翻页
                    _LOOP["verify"] = {"name": cur_name, "since": time.time(),
                                       "wait": random.uniform(3, 10)}
                    if _fin_mode == "skip":
                        log("[核验] 已到 %d%%，%s 档：随机晾 %.1f 秒就走"
                            % (round(_ratio_now * 100), _fin_mode, _LOOP["verify"]["wait"]))
                        emit("到点数了，过几秒进下一节…")
                    else:
                        log("[核验] 视频播完,等待平台确认完成:", cur_name)
                        emit("等待平台确认完成…")
                    try:
                        _eval_video(cdp, ADP.CLEAR_OVERLAY_JS)
                    except Exception:
                        pass
                else:
                    elapsed = time.time() - ver["since"]
                    # 放行条件：
                    # · finish 档：平台确认整节完成就立刻走；平台不给标记但本节视频确实全播完了，
                    #   等满 20 秒也走（有的节平台就是不回写完成，一直等就永远卡在这一节）
                    # · skip 档：都到 90%/确认后，再晾满随机 wait 秒就走
                    if _fin_mode == "skip":
                        _go = (bool(_confirm_now) or _min_ratio >= 0.9) and elapsed >= (ver.get("wait") or 5)
                    elif _confirm_now:
                        _go = True
                    elif _all_ended and _vlist:
                        _pd = _LOOP.get("pending_done_since")
                        if not _pd:
                            _LOOP["pending_done_since"] = time.time()
                            _go = False
                            log("[多视频] 视频都播完了但平台没确认整节完成，等 20 秒看有没有别的任务点")
                        elif time.time() - _pd >= 20:
                            # 等够了还不认：顶部要是挂着「1 / 2 / 3」任务点标签，点下一个继续刷
                            if (not _LOOP.get("_task_tried")) and _try_next_task(cdp):
                                _LOOP["_task_tried"] = True
                                _LOOP.pop("pending_done_since", None)
                                _mark_advance()
                                _go = False
                            else:
                                # 本节视频确实都播完了，平台还不认：先放行，
                                # 翻页前会统一扫一遍剩下的作业/文档任务点并记"需人工"。
                                _go = True
                        else:
                            _go = False
                    else:
                        _go = False
                    if _go:
                        _LOOP.pop("pending_done_since", None)
                        _LOOP["verify"] = None
                        if not _confirm_now:
                            _remaining_nonvideo_tasks(cdp, cur_name, False)
                            # 本节视频都播完但平台仍未确认完成（如存在无法自动完成的任务点）：
                            # 务必记入跳过/失败名单，避免后续翻页兜底或补刷一直往回跳到这一节。
                            _mark_section_skipped(cur_name, "视频已播完但任务点未确认,已跳过")
                        # 翻走之前先扫一眼：本节顶部「1 / 2 / 3」里还有没有没做完的任务点。
                        # 有的节挂 3 个任务点：前两个视频一播完平台就先认「完成」，
                        # 直接翻页就把第三个丢给人工了（2026-10-26 4.1 现场）。有就点过去
                        # 继续刷；没有（都做完了/本来只有这一个）才正常翻页。
                        # 每个小节只扫一次，防止「平台先认了完成但标签没点亮」时原地打转。
                        _ts_scan = None
                        try:
                            _nt_js = getattr(ADP, "NEXT_TASK_JS", "") if ADP else ""
                            if _nt_js:
                                _tsr = cdp.call("Runtime.evaluate", {"expression": _nt_js, "returnByValue": True})
                                _ts_scan = _tsr and _tsr.get("result", {}).get("value")
                        except Exception:
                            _ts_scan = None
                        if _ts_scan and _ts_scan.get("x") and _LOOP.get("_adv_scan_name") != cur_name:
                            click(cdp, _ts_scan["x"], _ts_scan["y"])
                            _LOOP["_adv_scan_name"] = cur_name
                            log("[任务点] 平台已认完成,但本节还有未完成任务点(%s),继续刷本节" % _ts_scan.get("info"))
                            emit("本节还有没刷的任务点,继续")
                            time.sleep(3)
                            continue
                        _LOOP.pop("_adv_scan_name", None)
                        emit("平台已确认完成" if _confirm_now else "到点了，进下一节")
                        log("[核验] 完成确认:", ver.get("name"))
                        try:
                            _eval_video(cdp, ADP.CLEAR_OVERLAY_JS)
                        except Exception:
                            pass
                        r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                        coord = r and r.get("result", {}).get("value")
                        if coord and coord.get("x"):
                            log("[核验] 进入下一节")
                            _click_coord(cdp, coord); emit("进入下一节")
                            _mark_advance()
                            _LOOP["videos_done"] = _LOOP.get("videos_done", 0) + 1
                            _LOOP["switched"] = _LOOP.get("switched", 0) + 1
                            schedule_rest("section")
                        else:
                            # 往后没有可刷的节了 —— 先回头补：一个知识点两个视频任务点、
                            # 中途登录掉线、平台没回写完成标记，都会在身后留下没刷完的节。
                            if _try_backfill(cdp):
                                _LOOP["videos_done"] = _LOOP.get("videos_done", 0) + 1
                                _LOOP["switched"] = _LOOP.get("switched", 0) + 1
                                _mark_advance()
                                schedule_rest("section")
                            else:
                                _LOOP["finished_all"] = True
                                tks = build_tasks(_LOOP.get("memory"), _LOOP.get("failures", {}))
                                cnt = {"done": 0, "failed": 0, "manual": 0, "pending": 0, "in_progress": 0}
                                for t in tks:
                                    cnt[t["state"]] = cnt.get(t["state"], 0) + 1
                                emit("已完成全部可刷小节")
                                log("[完成] 本轮统计:", cnt)
                                notify(_title(), "本轮结束:完成%d,失败%d,待人工%d" %
                                       (cnt["done"], cnt["failed"], cnt["manual"]))
                                push("本轮刷完了",
                                     "完成 %d 节，失败 %d 节，待人工处理 %d 节。" %
                                     (cnt["done"], cnt["failed"], cnt["manual"]), level="info")
                    elif elapsed > VERIFY_TIMEOUT:
                        _LOOP["verify"] = None
                        f = ver.get("name") or cur_name
                        _mark_section_skipped(f, "等待平台确认超时")
                        emit("确认超时,标记失败")
                        log("[核验] 超时未确认,标记失败:", f)
                        notify(_title(), "任务确认超时:" + f)
                        try:
                            r = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                            coord = r and r.get("result", {}).get("value")
                            if coord and coord.get("x"):
                                _click_coord(cdp, coord); emit("跳过失败任务")
                                _mark_advance()
                                schedule_rest("section")
                            else:
                                _LOOP["finished_all"] = True
                        except Exception:
                            pass

            # quiz overlay may appear DURING playback (video keeps playing) -> handle it
            if st and (not _CTL["paused"]) and time.time() - last_quiz_ts > 2:
                try:
                    qr = _eval_video(cdp, ADP.QUIZ_JS)
                    qc = qr and qr.get("result", {}).get("value")
                    if qc and qc.get("x"):
                        log("quiz overlay -> click option/confirm")
                        click_video_ctx(cdp, qc["x"], qc["y"]); last_quiz_ts = time.time(); emit("弹题 → 自动作答")
                except Exception:
                    pass

            # 续播只在"真的连续 8 秒没动"时出手：
            # 平台短暂暂停后注入脚本 200ms/1.5s 就会拉回来，驱动每 5 秒再补一脚
            # 只会让播放按钮来回闪、面板一直刷"暂停→自动续播"（用户看到的就是轮回）。
            _paused_stuck = bool(
                st and st.get("paused") and not ended and (not _CTL["paused"])
                and not bool((_LOOP.get("memory") or {}).get("current_done"))
                and time.time() - (_LOOP.get("_media_progress_ts") or 0) > 8
            )
            if _paused_stuck:
                handled = False
                # 暂停时先更勤地找"继续学习/知道了"弹窗：弹窗没点掉就 play，
                # 平台会立刻再暂停，这也是暂停/播放轮回的一个来源。
                if time.time() - last_prompt_ts > 6:
                    r = _eval_video(cdp, ADP.PROMPT_JS)
                    p = r and r.get("result", {}).get("value")
                    if p and p.get("x"):
                        log("resume prompt -> click:", p.get("info"))
                        click_video_ctx(cdp, p["x"], p["y"]); last_prompt_ts = time.time()
                        emit("点掉继续观看提示"); handled = True
                if not handled and time.time() - last_resume_ts > \
                        (8 if (_LOOP.get("_resume_fails") or 0) <= 1
                         else 25 if (_LOOP.get("_resume_fails") or 0) <= 4 else 60):
                    # iframe 平台（学习通）先直接起播：RESUME_JS 给的是 frame 内坐标，
                    # Input.dispatchMouseEvent 用顶层视口坐标去点必然打偏，表现为
                    # "日志一直 paused -> click play to resume，但时间一动不动"。
                    if ADP and ADP.needs_iframe:
                        try:
                            # 选中的这个如果还带着按住标记（上一轮切换残留），先摘掉再 play；
                            # 否则注入脚本的自动续播会一直不认，驱动只能每 8 秒硬推一次。
                            if st.get("hold"):
                                try:
                                    _eval_video(cdp, "var v=document.querySelector('video,audio');"
                                                     "if(v){try{v.removeAttribute('data-cx-hold')}catch(e){}}")
                                except Exception:
                                    pass
                            pr = _eval_video(cdp, ADP.PLAY_JS)
                            pv = (pr or {}).get("result", {}).get("value")
                            if pv == "playing":
                                last_resume_ts = time.time()
                                _LOOP["_play_push_at"] = time.time()   # 给退避记账：8 秒后还停着算失败
                                # 每 60 秒带一次"谁按的暂停"（脚本里记了 pause() 的调用栈）：
                                # 学习通每二三十秒自己暂停一次，光看 paused 查不出元凶
                                # （2026-10-25 加，排查"老是不自动播放"）。
                                _why = ""
                                if time.time() - _LOOP.get("_why_ts", 0) > 60:
                                    _LOOP["_why_ts"] = time.time()
                                    try:
                                        _wr = _eval_video(cdp,
                                            "window.__CX_LASTPAUSE&&Date.now()-window.__CX_LASTPAUSE.t<15000"
                                            "?window.__CX_LASTPAUSE.s:''")
                                        _why = (_wr or {}).get("result", {}).get("value") or ""
                                    except Exception:
                                        _why = ""
                                # 日志/面板事件都限频：正常的一次平台暂停不该让看板
                                # 每 3 秒闪一次"暂停→自动续播"。
                                _now2 = time.time()
                                if _now2 - (_LOOP.get("_resume_log_ts") or 0) > 15:
                                    _LOOP["_resume_log_ts"] = _now2
                                    log("paused -> play() in video frame" + ("  ← " + _why if _why else ""))
                                if _now2 - (_LOOP.get("_resume_emit_ts") or 0) > 20:
                                    _LOOP["_resume_emit_ts"] = _now2
                                    emit("暂停 → 自动续播")
                                handled = True
                            elif pv not in (None, "novideo"):
                                if time.time() - (_LOOP.get("_resume_log_ts") or 0) > 15:
                                    _LOOP["_resume_log_ts"] = time.time()
                                    log("paused -> play() 被挡:", pv)
                        except Exception:
                            pass
                    if not handled:
                        r = _eval_video(cdp, ADP.RESUME_JS)
                        u = r and r.get("result", {}).get("value")
                        if u and u.get("x"):
                            _now3 = time.time()
                            if _now3 - (_LOOP.get("_resume_log_ts") or 0) > 15:
                                _LOOP["_resume_log_ts"] = _now3
                                log("paused -> click play to resume")
                            click_video_ctx(cdp, u["x"], u["y"]); last_resume_ts = time.time()
                            _LOOP["_play_push_at"] = time.time()
                            if _now3 - (_LOOP.get("_resume_emit_ts") or 0) > 20:
                                _LOOP["_resume_emit_ts"] = _now3
                                emit("暂停 → 自动续播")
                            handled = True

            if time.time() - last_idle_ts > random.uniform(22, 40):
                if viewport is None:
                    try:
                        r = cdp.call("Runtime.evaluate", {"expression":
                                 "JSON.stringify({w:innerWidth,h:innerHeight})", "returnByValue": True})
                        viewport = json.loads(r["result"]["value"]) if r else None
                    except Exception:
                        viewport = None
                if viewport:
                    x = random.uniform(viewport["w"] * 0.3, viewport["w"] * 0.7)
                    y = random.uniform(viewport["h"] * 0.4, viewport["h"] * 0.7)
                    cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": round(x, 1),
                             "y": round(y, 1)})
                last_idle_ts = time.time()

            _scan_now = time.time()
            if _should_scan_catalog(
                st,
                _scan_now,
                _LOOP.get("_catalog_scan_ts") or 0.0,
                _LOOP.get("_catalog_scan_gap") or STABLE_SCAN_MIN,
                loop_state=_LOOP,
                resume_done=_RESUME.get("done", False),
                paused=_CTL["paused"],
            ):
                _LOOP["_catalog_scan_ts"] = _scan_now
                _LOOP["_catalog_scan_gap"] = random.uniform(STABLE_SCAN_MIN, STABLE_SCAN_MAX)
                _LOOP["_catalog_scan_hash"] = (st or {}).get("hash") or ""
                try:
                    pr = cdp.call("Runtime.evaluate", {"expression": PROGRESS_JS, "returnByValue": True})
                    pv = pr and pr.get("result", {}).get("value")
                    _LOOP["course"] = json.loads(pv) if pv else None
                except Exception:
                    pass
                try:
                    mr = cdp.call("Runtime.evaluate", {"expression": MEMORY_JS, "returnByValue": True})
                    mv = mr and mr.get("result", {}).get("value")
                    _LOOP["memory"] = json.loads(mv) if mv else None
                    if _LOOP.get("memory"):
                        write_progress(_LOOP.get("memory"))
                        _sig_now = str((st or {}).get("sig", "") or "")
                        _LOOP["course_name"] = _course_names().get(_sig_now, "") or ""
                        if not _LOOP["course_name"]:
                            learn_course_name(cdp, _sig_now)  # 页面里认课名,登记后下次直接命中
                        write_tasks(_LOOP.get("memory"), _LOOP.get("failures", {}),
                                    (st or {}).get("sig"),
                                    _LOOP.get("platform", (ADP.name if ADP else "")))
                        save_memory((st or {}).get("sig"), (st or {}).get("hash"),
                                    (_LOOP["memory"].get("current") or ""), _LOOP.get("memory"),
                                    _LOOP.get("failures", {}))
                except Exception:
                    pass
            resume_once(cdp, st)

            if (not _LOOP.get("resume_checked")) and st and (not _CTL["paused"]):
                _LOOP["resume_checked"] = True
                _LOOP["verify"] = None
                # 只有"这一节的视频确实播完"才跳过;否则尊重用户刚点开的那一节
                _done_now = bool(
                    st.get("ended")
                    or ((st.get("d") or 0) > 0 and (st.get("t") or 0) / float(st["d"]) >= 0.95)
                )
                if (_LOOP.get("memory") or {}).get("current_done") and _done_now:
                    try:
                        rr = cdp.call("Runtime.evaluate", {"expression": _next_expr(), "returnByValue": True})
                        rc = rr and rr.get("result", {}).get("value")
                        if rc and rc.get("x"):
                            log("resume: current section finished -> skip to next unfinished")
                            _click_coord(cdp, rc); emit("跳过已刷完的小节")
                            _mark_advance()
                            schedule_rest("section")
                    except Exception:
                        pass
            write_status()
            time.sleep(3)
        except Exception as e:
            _LOOP["reconn_fail"] = _LOOP.get("reconn_fail", 0) + 1
            log("[连接异常] 与页面通信失败,4 秒后自动重连(第 %d 次)。原因: %s" % (_LOOP["reconn_fail"], e))
            _LOOP["connected"] = False
            emit("连接断开,自动重连中(若持续失败请检查刷课 Edge 窗口)")
            if _LOOP["reconn_fail"] == 5:
                notify(_title(), "连续重连失败,请检查刷课 Edge 窗口是否还在")
                emit("连续重连失败,请检查刷课 Edge 窗口")
            write_status()
            if _peek_stop_control():
                emit("已停止(手动)")
                _LOOP["running"] = False
                write_status()
                log("[控制] 重连期间收到停止指令，驱动退出")
                return
            _gr2, _gm2 = _check_self_guard(panel_guard)
            if _gr2:
                emit("驱动自动退出")
                _LOOP["running"] = False
                write_status()
                log("[自保]", _gm2)
                return
            time.sleep(4)
            try:
                t = find_tab(platform=_LOOP.get("platform_key") or None) or find_tab()
                if not t:
                    log("[重连] 未找到可用课程标签页，稍后重试")
                if t:
                    try:
                        cdp.ws.sock.close()
                    except Exception:
                        pass
                    cdp = connect(t["webSocketDebuggerUrl"])
                    contexts.clear()
                    on_ctx, on_destroyed = setup(cdp, contexts)
                    # addScriptToEvaluateOnNewDocument 的注册跟会话走：重连不补注册的话，
                    # 之后每个新文档（下一节/iframe）都要等主循环 3 秒兜底注入才起作用，
                    # 学习通“赶在播放器脚本之前”的窗口就输了（诊断为重连丢注入，2026-10-24 修复）
                    try:
                        cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
                    except Exception as e:
                        log("[注入] 重连后前置注册失败:", e)
                    _LOOP["connected"] = True
                    _LOOP["reconn_fail"] = 0
                    _LOOP["tab_url"] = (t.get("url") or "")[:120]
                    _ent = _course_entry(t.get("url"))
                    if _ent:
                        _LOOP["tab_url_full"] = _ent
                    _LOOP["target_id"] = t.get("id")
                    _new = get_adapter(t.get("url"))
                    if _new is not None and (ADP is None or _new.name != ADP.name):
                        _bind_adapter(_new)
                        log("[平台] 切换适配器:", _new.name)
                    if _new is not None:
                        _LOOP["platform"] = _new.name
                        _LOOP["platform_key"] = key_of(_new)
                    _LOOP["no_video_since"] = 0
                    _LOOP["video"] = {"exists": None}
                    _LOOP["resume_checked"] = False
                    _reset_inject_state()
                    _reset_catalog_scan()
                    # 重连是新会话：倍速脚本的注册跟着旧会话没了，重下一遍
                    _LOOP.pop("_rate_pushed", None)
                    _LOOP.pop("_rate_script_id", None)
                    emit("已重新连接")
                    log("[恢复] 已重新连接页面:", _LOOP["tab_url"][:60])
            except Exception as e2:
                log("reconnect failed:", e2)
    finally:
        try:
            if cdp is not None:
                cdp.ws.sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
