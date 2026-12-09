#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优课定向精准讨论：只读抓列表 + 按勾选 href 串行作答。

本模块不重复实现抓题/提问/填框/提交，只做三件事：
  1. 只读抓话题列表（复用 discuss_cycle.topic_items，含 closed 布尔）
  2. 在顶层做一次暂停/恢复护栏
  3. 按 targets 串行调 discuss.run_once，并把补充要求透传进去

所有页面操作仍由 discuss / discuss_cycle 的 CDP 路径完成；本模块不新增
CSS 选择器，也不启动浏览器。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import discuss
import discuss_cycle

BOARD_LABEL = {
    "com": "综合讨论",
    "discusscom": "综合讨论",
    "seminar": "随堂讨论",
    "discussseminar": "随堂讨论",
}


def _board_label(board):
    b = str(board or "com").strip()
    return BOARD_LABEL.get(b, b)


def _normalize_href(href):
    """看板拿到的是完整 URL 或 hash；uooc_open_topic 只认 hash。"""
    h = str(href or "").strip()
    if not h or h.startswith("#"):
        return h
    if "#" in h:
        return "#" + h.split("#", 1)[1]
    return h


def _merged_hint(hint, global_hint):
    """单条提示优先在前，全局提示叠加在后。"""
    parts = [str(hint or "").strip(), str(global_hint or "").strip()]
    return "\n".join(p for p in parts if p)


def _board_pair(board):
    b = str(board or "com").strip()
    if b in ("com", "discusscom", "综合讨论"):
        return [("discusscom", "综合讨论")]
    if b in ("seminar", "discussseminar", "随堂讨论"):
        return [("discussseminar", "随堂讨论")]
    return None


def fetch_course_topics(course_id, board="com", max_pages=15):
    """只读抓某门课某个板块的话题列表，含 closed 布尔。

    暂停/恢复只在本函数顶层各一次；调用方（serve 路由）不得再暂停。
    """
    label = _board_label(board)
    boards = _board_pair(board)
    try:
        pages = max(1, min(int(max_pages or 15), 20))
    except (TypeError, ValueError):
        pages = 15
    out = {"ok": False, "course_id": str(course_id or ""),
           "board": str(board or "com"), "items": [], "error": ""}
    prev = discuss.pause_driver()
    try:
        discuss.check_stop()
        port = discuss.cdp_port()
        try:
            rows = discuss_cycle.topic_items(port, str(course_id or ""), want=0,
                                             max_pages=pages, include_closed=True,
                                             boards=boards)
        except TypeError:
            rows = discuss_cycle.topic_items(port, str(course_id or ""), want=0,
                                             max_pages=pages, include_closed=True)
        out["items"] = [
            {
                "href": str(x.get("href") or ""),
                "title": str(x.get("title") or ""),
                "author": str(x.get("author") or ""),
                "time": str(x.get("time") or ""),
                "txt": str(x.get("txt") or ""),
                "closed": bool(x.get("closed")),
            }
            for x in rows if (x.get("board") or "") == label
        ]
        out["ok"] = True
    except Exception as e:
        out["error"] = str(e)[:300]
    finally:
        # 只在原本就在跑时才恢复；这是本链路唯一一次暂停/恢复。
        if prev == "running":
            discuss.resume_control()
    return out


def _dup_reason(href, conf, sent, ignore_dup, now=None):
    """复用 discuss_cycle.sent_index 的跨轮去重结果，不另起一套状态。"""
    if ignore_dup:
        return ""
    n, last = sent.get(str(href or ""), (0, 0.0))
    try:
        max_times = int(conf.get("ds_same_post_max", 6) or 0)
    except (TypeError, ValueError):
        max_times = 6
    try:
        gap = int(conf.get("ds_same_post_gap", 0) or 0)
    except (TypeError, ValueError):
        gap = 0
    now = time.time() if now is None else float(now)
    if max_times > 0 and n >= max_times:
        return "已发 %d 次（上限 %d）" % (n, max_times)
    if gap > 0 and last:
        age = now - last
        if age < gap:
            return "上次发了才 %.0f 秒，还要等 %.0f 秒" % (age, gap - age)
    return ""


def _mark_posted(conf):
    """沿用 run_once 已有的发帖节奏时间戳，下一条才等得到间隔。"""
    now = time.time()
    discuss._LAST_POST_TS[0] = now
    discuss._NEXT_POST_AT[0] = now + discuss.natural_gap(conf)


def run_targeted(targets, *, course_id="", global_hint="", submit=False,
                 ignore_dup=False, on_progress=None):
    """按勾选顺序串行跑定向讨论；顶层只暂停一次。"""
    rows = []
    for t in (targets or []):
        if not isinstance(t, dict):
            continue
        h = str(t.get("href") or "").strip()
        if h:
            rows.append({"href": h, "hint": str(t.get("hint") or "")})

    out = {"ok": True, "total": len(rows), "done": 0, "posted": 0,
           "results": [], "msg": "", "stage": "",
           "driver_prev": "", "driver_paused": False}
    if not rows:
        out.update(ok=False, stage="targets", msg="targets 不能为空")
        return out

    def _emit(stage, index, total, current=None):
        """把逐条进度推给看板；回调失败不能拖垮讨论主流程。"""
        if not on_progress:
            return
        snapshot = list(out["results"])
        if current:
            snapshot.append(dict(current))
        try:
            on_progress({"targeted_stage": stage, "targeted_index": index,
                         "targeted_total": total, "targeted_results": snapshot})
        except Exception as e:
            discuss.log("[定向] 进度回调失败：%s" % str(e)[:120])

    conf = discuss.load_conf()
    port = discuss.cdp_port()
    prev = discuss.pause_driver()
    out["driver_prev"] = prev
    out["driver_paused"] = prev == "running"
    sent = discuss_cycle.sent_index()
    spam = discuss_cycle.SpamGuard()
    posted = 0
    last_stage = ""

    try:
        for i, t in enumerate(rows):
            href = t["href"]
            stage = ""
            try:
                discuss.check_stop()
                _emit("running", i + 1, len(rows),
                      {"href": href, "stage": "running", "status": "running", "reason": ""})
                reason = _dup_reason(href, conf, sent, ignore_dup)
                if reason:
                    out["results"].append({"href": href, "stage": "dup",
                                           "status": "skipped_dup", "reason": reason})
                    _emit("skipped_dup", i + 1, len(rows))
                    continue
                # 已有真帖要发下一条：走现有节奏闸门，不无间隔连发。
                if submit and posted > 0:
                    discuss.pace_for_next(conf)
                discuss_cycle._open_topic_checked(port, _normalize_href(href), course_id)
                r = discuss.run_once(
                    conf,
                    submit=submit,
                    force=ignore_dup,
                    manage_driver=False,          # 顶层已暂停，禁止嵌套
                    reset_stop=False,             # 别把用户刚点的停止抹掉
                    course_key=str(course_id or ""),
                    course_name=("课程%s" % course_id) if course_id else "",
                    meta={"href": href, "course_id": str(course_id or "")},
                    pace=False,                   # 节奏由本函数显式控制
                    extra_hint=_merged_hint(t["hint"], global_hint),
                    expected_course_id=str(course_id or ""),
                )
                stage = str(r.get("stage") or "")
                last_stage = stage
                submit_failed = bool(submit and r.get("submit_ok") is False)
                out["results"].append({
                    "href": href, "stage": stage,
                    "status": "ok" if (r.get("ok") and not submit_failed) else "error",
                    "reason": str(r.get("submit_reason") or r.get("msg") or ""),
                })
                _emit(stage or "done", i + 1, len(rows))
                if r.get("needs_login") or stage == "login":
                    out["ok"] = False
                    out["stage"] = "login"
                    out["needs_login"] = True
                    break
                if not r.get("ok") or submit_failed:
                    continue
                # 半自动填框态：立刻停，再翻页会冲掉已经填好的输入框。
                if stage == "filled":
                    out["stage"] = "filled"
                    break
                if submit and r.get("submit_ok") is not False:
                    posted += 1
                    _mark_posted(conf)
                    go, why = spam.note(str(r.get("answer") or ""), posted,
                                        len(rows), href=href)
                    if not go:
                        out["results"].append({"href": "", "stage": "spam",
                                               "status": "stopped_spam", "reason": why})
                        _emit("spam", i + 1, len(rows))
                        out["stage"] = "spam"
                        break
            except discuss.LoginExpired as e:
                out["results"].append({"href": href, "stage": "login",
                                       "status": "error", "reason": str(e)[:200]})
                _emit("login", i + 1, len(rows))
                out["ok"] = False
                out["stage"] = "login"
                out["needs_login"] = True
                last_stage = "login"
                break
            except discuss.StopRequested as e:
                out["results"].append({"href": href, "stage": "stopped",
                                       "status": "stopped", "reason": str(e)[:200]})
                _emit("stopped", i + 1, len(rows))
                out["stage"] = "stopped"
                last_stage = "stopped"
                break
            except Exception as e:
                out["results"].append({"href": href, "stage": stage or "run",
                                       "status": "error", "reason": str(e)[:300]})
                _emit("error", i + 1, len(rows))
                last_stage = stage or "run"
        out["done"] = len(out["results"])
        out["posted"] = posted
        if not out["stage"]:
            out["stage"] = "done"
        out["msg"] = "处理 %d/%d 条，发出 %d 条" % (out["done"], out["total"], posted)
        _emit(out["stage"], out["done"], out["total"])
    finally:
        # 铁律不动：只在原本在跑、且没有停在 filled 时恢复。
        if discuss.should_resume(prev, last_stage or "submitted"):
            discuss.resume_control()
    return out
