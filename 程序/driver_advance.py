# -*- coding: utf-8 -*-
"""完播翻页判定、跳过名单、回头补刷与节间停顿调度。"""
import json
import random
import time

BACKFILL_LIMIT = 5

PACES = {
    "normal": {"section": (6, 20), "break": (90, 240), "course": (20, 50), "every": (5, 8)},
    "fast": {"section": (2, 6), "break": (45, 120), "course": (8, 25), "every": (9, 14)},
    "slow": {"section": (15, 40), "break": (150, 300), "course": (30, 70), "every": (3, 5)},
}
REST_SECTION = (6, 20)
REST_BREAK = (90, 240)
REST_COURSE = (20, 50)
REST_EVERY = (5, 8)


def mark_advance(loop_state, reset_catalog_fn=None):
    """记一次刚翻过节：设置节流时间戳与必须真播过闸门。"""
    loop_state["advance_ts"] = time.time()
    loop_state["advance_need_play"] = True
    loop_state["advance_need_play_ts"] = time.time()
    loop_state.pop("pending_done_since", None)
    loop_state.pop("_vid_n", None)
    loop_state.pop("_task_tried", None)
    if reset_catalog_fn:
        reset_catalog_fn()


def decide_move_on(fin_mode, confirm_now, vid_list, ratio_now, ended):
    """这一节能不能翻页。返回 (能不能走, 是否全播完, 最短进度, 有效视频列表)。"""
    vlist = [x for x in (vid_list or []) if (x.get("d") or 0) > 0]
    all_ended = all(x.get("ended") for x in vlist) if vlist else bool(ended)
    try:
        min_ratio = (
            min(min(1.0, (x.get("t") or 0) / float(x["d"])) for x in vlist)
            if vlist else ratio_now
        )
    except Exception:
        min_ratio = ratio_now
    if confirm_now:
        move_on = True
    elif fin_mode == "skip":
        move_on = min_ratio >= 0.9
    else:
        move_on = all_ended
    return move_on, all_ended, min_ratio, vlist


def skip_names(loop_state):
    """汇总本轮已确认无法完成/已跳过的小节名。"""
    seen, out = set(), []
    for k in (loop_state.get("failures") or {}).keys():
        s = str(k or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    for k in (loop_state.get("skipped_sections") or ()):
        s = str(k or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def mark_section_skipped(loop_state, name, reason=""):
    """将无法完成的小节登记进跳过/失败名单。"""
    nm = str(name or "").strip()
    if not nm:
        return
    loop_state.setdefault("skipped_sections", set()).add(nm)
    if reason and nm not in (loop_state.get("failures") or {}):
        loop_state.setdefault("failures", {})[nm] = reason


def next_expr(next_js, loop_state):
    """NEXT_JS 的调用表达式，附带本轮跳过名单。"""
    if not next_js or next_js.strip() == "null":
        return "null"
    return ("window.__cxSkipNames=%s;" % json.dumps(skip_names(loop_state), ensure_ascii=False)) + next_js


def cfs_expr(cfs_js, loop_state):
    """CLICK_FIRST_SECTION_JS 的调用表达式，附带本轮跳过名单。"""
    if not cfs_js:
        return ""
    return ("window.__cxSkipNames=%s;" % json.dumps(skip_names(loop_state), ensure_ascii=False)) + cfs_js


def try_backfill(cdp, backfill_js, loop_state, click_fn, log_fn=None, emit_fn=None):
    """往后没有下一节了，回头补目录里最早一个还没完成的小节。"""
    js = backfill_js or ""
    if not js:
        return ""
    bf = loop_state.setdefault("backfill", {"done": [], "calls": 0})
    if bf.get("calls", 0) >= BACKFILL_LIMIT:
        return ""
    try:
        _skip = list(bf.get("done") or []) + skip_names(loop_state)
        expr = js.replace("__SKIP_NAMES__", json.dumps(_skip, ensure_ascii=False))
        r = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        c2 = r and r.get("result", {}).get("value")
    except Exception:
        return ""
    if not (c2 and c2.get("x")):
        return ""
    name = (c2.get("info") or "").replace("backfill:", "").strip()
    if not name or name in (bf.get("done") or []) or name in skip_names(loop_state):
        return ""
    bf.setdefault("done", []).append(name)
    bf["calls"] = bf.get("calls", 0) + 1
    click_fn(cdp, c2["x"], c2["y"])
    if log_fn:
        log_fn("[补刷] 回头补刷漏掉的节:", name)
    if emit_fn:
        emit_fn("回头补刷:" + name)
    return name


def try_next_task(cdp, next_task_js, click_fn, log_fn=None, emit_fn=None):
    """本节顶部有多个任务点标签时，点下一个还没完成的那个。"""
    js = next_task_js or ""
    if not js:
        return ""
    try:
        r = cdp.call("Runtime.evaluate", {"expression": js, "returnByValue": True})
        c2 = r and r.get("result", {}).get("value")
    except Exception:
        return ""
    if not (c2 and c2.get("x")):
        return ""
    click_fn(cdp, c2["x"], c2["y"])
    if log_fn:
        log_fn("[任务点] 切到本节下一个任务点:", c2.get("info"))
    if emit_fn:
        emit_fn("切到本节下一个任务点")
    return c2.get("info") or "task"


def schedule_rest(loop_state, settings, kind="section", pace_word_fn=None, log_fn=None):
    """安排一次节间/阶段性停顿。"""
    try:
        now = time.time()
        pace_name = (settings or {}).get("pace") or "normal"
        pace = PACES.get(pace_name) or PACES["normal"]
        _section, _breakr, _course, _every = pace["section"], pace["break"], pace["course"], pace["every"]
        if kind == "course":
            wait = random.uniform(*_course)
        elif kind == "break":
            wait = random.uniform(*_breakr)
        else:
            cnt = loop_state.get("_rest_cnt", 0) + 1
            every = loop_state.get("_rest_every") or random.randint(*_every)
            loop_state["_rest_every"] = every
            if cnt >= every:
                loop_state["_rest_cnt"] = 0
                loop_state["_rest_every"] = random.randint(*_every)
                wait = random.uniform(*_breakr)
            else:
                loop_state["_rest_cnt"] = cnt
                wait = random.uniform(*_section)
        loop_state["rest_until"] = now + wait
        if log_fn:
            pword = pace_word_fn() if pace_word_fn else pace_name
            log_fn("[停顿] %.0f 秒后继续（%s·%s）" % (wait, pword, kind))
        return wait
    except Exception:
        return 0
