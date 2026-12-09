#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定向精准讨论后端单测：全部 mock，不碰真浏览器与真实 JSON。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import discuss
import discuss_cycle
import discuss_targeted
import serve

LINES = []
FAILS = 0


def ck(name, ok, detail=None):
    global FAILS
    if not ok:
        FAILS += 1
    LINES.append(("PASS  " if ok else "FAIL  ") + name +
                 ("" if detail is None else "  -> " + repr(detail)))


class Patches:
    """临时替换模块属性，退出时无条件还原。"""

    def __init__(self, obj, **kw):
        self.obj = obj
        self.kw = kw
        self.old = {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.obj, k)
            setattr(self.obj, k, v)
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.obj, k, v)
        return False


def _quiet_discuss(**extra):
    """run_once 会碰磁盘的部分一律替换掉。"""
    base = {
        "cdp_port": lambda: 1,
        "pause_driver": lambda: "",
        "resume_control": lambda: True,
        "begin_run": lambda: None,
        "write_state": lambda **kw: None,
        "log": lambda *a: None,
        "check_stop": lambda: None,
        "current_course_id": lambda port: "123",
        "conv_key": lambda x: x or "default",
        "dup_check": lambda q, w: None,
        "wait_cooldown": lambda p, c: None,
        "rate_gate": lambda c: None,
        "rate_record": lambda c, risk=False: None,
        "uooc_check": lambda p: None,
        "scrub_private": lambda t: t,
        "looks_like_nav": lambda t: (False, []),
        "clean_answer": lambda t: t,
        "uooc_fill": lambda p, t: {"ok": True, "method": "stub", "back_len": len(t)},
        "uooc_submit": lambda p: {"ok": True, "text": "发表"},
        "_composer_len": lambda p: 0,
        "history_add": lambda *a: None,
        "run_log": lambda **kw: None,
    }
    base.update(extra)
    return Patches(discuss, **base)


def test_extra_hint():
    prompts = []
    answer = "这是一条足够长的讨论回复内容，专门用来通过最小字数检查，不能太短或者被判成拒答。"

    def fake_ask(port, question, conf, **kw):
        prompts.append(question)
        return answer

    topic = {"title": "如何看待算法推荐对信息获取的影响",
             "body": "请结合本章内容谈谈你的看法，至少说清楚三个理由。"}
    with _quiet_discuss(ds_ask=fake_ask, uooc_topic=lambda p: topic):
        conf = dict(discuss.DEFAULT_CONF)
        discuss.run_once(conf, submit=True, manage_driver=False,
                         extra_hint="要结合本章例子")
        discuss.run_once(conf, submit=True, manage_driver=False)
    ck("extra_hint 拼入 prompt",
       len(prompts) == 2 and "【补充回答要求】\n要结合本章例子" in prompts[0],
       prompts[:1])
    ck("extra_hint 为空时 prompt 不变",
       len(prompts) == 2 and "【补充回答要求】" not in prompts[1],
       prompts[1:])


def test_fetch_topics_pause_resume():
    rows = [
        {"href": "#/a", "title": "A", "author": "张三", "time": "2026-11-30 10:00",
         "txt": "正文A", "board": "综合讨论", "closed": False},
        {"href": "#/b", "title": "B", "author": "李四", "time": "",
         "txt": "已关闭", "board": "综合讨论", "closed": True},
        {"href": "#/c", "title": "C", "author": "王五", "time": "",
         "txt": "正文C", "board": "随堂讨论", "closed": False},
    ]
    calls = {"pause": 0, "resume": 0, "include": None}

    def fake_items(port, cid, want=0, max_pages=15, include_closed=False):
        calls["include"] = include_closed
        return rows

    def pause():
        calls["pause"] += 1
        return "running"

    def resume():
        calls["resume"] += 1
        return True

    with Patches(discuss, pause_driver=pause, resume_control=resume,
                 check_stop=lambda: None, cdp_port=lambda: 1), \
         Patches(discuss_cycle, topic_items=fake_items):
        r = discuss_targeted.fetch_course_topics("123", "com", 3)
    ck("fetch 成功且只暂停/恢复一次",
       r["ok"] and calls["pause"] == 1 and calls["resume"] == 1, calls)
    ck("fetch 保留 closed 字段并过滤板块",
       len(r["items"]) == 2 and r["items"][1]["closed"] is True and
       calls["include"] is True, r["items"])

    err = {"pause": 0, "resume": 0}

    def boom(*a, **kw):
        raise RuntimeError("页面坏了")

    with Patches(discuss, pause_driver=lambda: _bump(err, "pause") or "running",
                 resume_control=lambda: _bump(err, "resume"),
                 check_stop=lambda: None, cdp_port=lambda: 1), \
         Patches(discuss_cycle, topic_items=boom):
        r2 = discuss_targeted.fetch_course_topics("123", "com", 3)
    ck("fetch 异常时 finally 仍恢复",
       (not r2["ok"]) and "页面坏了" in r2["error"] and
       err["pause"] == 1 and err["resume"] == 1, err)


def _bump(d, k):
    d[k] += 1
    return None


def test_filled_stops_without_resume():
    calls = {"pause": 0, "resume": 0, "open": [], "run": []}

    def pause():
        calls["pause"] += 1
        return "running"

    def resume():
        calls["resume"] += 1
        return True

    def fake_run(conf, **kw):
        calls["run"].append(kw)
        return {"ok": True, "stage": "filled", "msg": "已填好，等你检查"}

    with Patches(discuss, load_conf=lambda: {"ds_same_post_max": 0},
                 cdp_port=lambda: 1, pause_driver=pause, resume_control=resume,
                 check_stop=lambda: None, run_once=fake_run,
                 uooc_open_topic=lambda p, h: calls["open"].append(h)), \
         Patches(discuss_cycle, sent_index=lambda: {}):
        r = discuss_targeted.run_targeted(
            [{"href": "https://x/#/discussdetail/com/1", "hint": "第一条提示"},
             {"href": "#/discussdetail/com/2", "hint": "第二条"}],
            global_hint="全局提示", submit=False)
    ck("filled 后立刻停止翻页",
       len(r["results"]) == 1 and len(calls["open"]) == 1 and len(calls["run"]) == 1,
       (len(r["results"]), calls["open"]))
    ck("filled 不恢复刷课",
       calls["pause"] == 1 and calls["resume"] == 0, calls)
    ck("单条 hint 与全局 hint 合并且 href 归一化",
       calls["run"][0]["extra_hint"] == "第一条提示\n全局提示" and
       calls["open"][0] == "#/discussdetail/com/1", calls["run"][0]["extra_hint"])


def test_dedup_skip_and_ignore():
    href = "#/discussdetail/com/9"
    conf = {"ds_same_post_max": 2, "ds_same_post_gap": 0}
    seen = []

    def fake_run(conf2, **kw):
        seen.append(kw)
        return {"ok": True, "stage": "submitted", "submit_ok": True,
                "answer": "答案内容", "msg": "已提交"}

    base = dict(load_conf=lambda: conf, cdp_port=lambda: 1,
                pause_driver=lambda: "", resume_control=lambda: True,
                check_stop=lambda: None,
                uooc_open_topic=lambda p, h: None)
    with Patches(discuss, **base), \
         Patches(discuss_cycle, sent_index=lambda: {href: (2, 0)}):
        with Patches(discuss, run_once=fake_run):
            r1 = discuss_targeted.run_targeted([{"href": href}],
                                               ignore_dup=False)
    ck("ignore_dup=False 返回 skipped_dup",
       r1["results"][0]["status"] == "skipped_dup" and
       "已发 2 次" in r1["results"][0]["reason"] and not seen,
       r1["results"])

    with Patches(discuss, **base), \
         Patches(discuss_cycle, sent_index=lambda: {href: (2, 0)}):
        with Patches(discuss, run_once=fake_run):
            r2 = discuss_targeted.run_targeted([{"href": href}],
                                               ignore_dup=True)
    ck("ignore_dup=True 放行且透传 force",
       r2["results"][0]["status"] == "ok" and len(seen) == 1 and
       seen[0]["force"] is True, r2["results"])


def test_pace_and_single_pause():
    calls = {"pause": 0, "resume": 0, "pace": 0, "open": 0, "run": 0}

    def pause():
        calls["pause"] += 1
        return "running"

    def resume():
        calls["resume"] += 1
        return True

    def fake_run(conf, **kw):
        calls["run"] += 1
        return {"ok": True, "stage": "submitted", "submit_ok": True,
                "answer": "这是第%d条不同的讨论回复内容" % calls["run"],
                "msg": "已提交"}

    conf = {"ds_same_post_max": 0, "post_gap_min": 70, "post_gap_max": 90}
    old = (discuss._LAST_POST_TS[0], discuss._NEXT_POST_AT[0])
    try:
        with Patches(discuss, load_conf=lambda: conf, cdp_port=lambda: 1,
                     pause_driver=pause, resume_control=resume,
                     check_stop=lambda: None,
                     uooc_open_topic=lambda p, h: calls.__setitem__(
                         "open", calls["open"] + 1),
                     pace_for_next=lambda c: calls.__setitem__(
                         "pace", calls["pace"] + 1),
                     natural_gap=lambda c: 70, run_once=fake_run), \
             Patches(discuss_cycle, sent_index=lambda: {}):
            r = discuss_targeted.run_targeted(
                [{"href": "#/1"}, {"href": "#/2"}, {"href": "#/3"}],
                submit=True)
    finally:
        discuss._LAST_POST_TS[0], discuss._NEXT_POST_AT[0] = old
    ck("多条提交走节奏闸门", calls["pace"] == 2 and calls["run"] == 3, calls)
    ck("整批只暂停一次且结束后恢复",
       calls["pause"] == 1 and calls["resume"] == 1 and r["posted"] == 3,
       (calls, r["posted"]))


def test_serve_busy_conflict():
    old = serve._DISCUSS["busy"]
    serve._DISCUSS["busy"] = True

    def boom(*a, **kw):
        raise AssertionError("忙时不应该调用抓取函数")

    try:
        with Patches(discuss_targeted, fetch_course_topics=boom):
            code, obj = serve.discuss_topics_response("123")
    finally:
        serve._DISCUSS["busy"] = old
    ck("任务运行中 /discuss/topics 返回 409",
       code == 409 and "讨论任务运行中，请先停止" in obj.get("msg", ""),
       (code, obj))


def test_fetch_mutex_conflict():
    inner = {}
    observed = {}

    def fake_fetch(cid, board, pages):
        inner["topics"] = serve.discuss_topics_response(cid, board, pages)
        inner["run"] = serve.discuss_run_conflict_response()
        return {"ok": True, "course_id": cid, "board": board,
                "items": [], "error": ""}

    old_busy, old_fetching = serve._DISCUSS["busy"], serve._DISCUSS["fetching"]
    try:
        with Patches(discuss_targeted, fetch_course_topics=fake_fetch):
            code, obj = serve.discuss_topics_response("123")
        observed["busy"] = serve._DISCUSS["busy"]
        observed["fetching"] = serve._DISCUSS["fetching"]
    finally:
        serve._DISCUSS["busy"] = old_busy
        serve._DISCUSS["fetching"] = old_fetching
    ck("拉取中再次 /discuss/topics 返回 409",
       inner["topics"][0] == 409 and "讨论任务运行中" in inner["topics"][1]["msg"],
       inner["topics"])
    ck("拉取中 /discuss/run 返回 409 且 finally 释放锁",
       inner["run"][0] == 409 and code == 200 and obj["ok"] and
       observed["busy"] is False and observed["fetching"] is False,
       (inner["run"], observed))


def test_on_progress_realtime():
    snaps = []
    calls = {"run": 0}

    def fake_run(conf, **kw):
        calls["run"] += 1
        return {"ok": True, "stage": "submitted", "submit_ok": True,
                "answer": "这是第%d条足够长的讨论回复内容，用于通过字数检查。" % calls["run"],
                "msg": "已提交"}

    with Patches(discuss, load_conf=lambda: {"ds_same_post_max": 0},
                 cdp_port=lambda: 1, pause_driver=lambda: "",
                 resume_control=lambda: True, check_stop=lambda: None,
                 uooc_open_topic=lambda p, h: None, run_once=fake_run), \
         Patches(discuss_cycle, sent_index=lambda: {}):
        r = discuss_targeted.run_targeted(
            [{"href": "#/1"}, {"href": "#/2"}], submit=False,
            on_progress=lambda snap: snaps.append(snap))
    ck("on_progress 每开始一条就回写 running",
       len(snaps) >= 4 and snaps[0]["targeted_index"] == 1 and
       snaps[0]["targeted_results"][0]["status"] == "running",
       snaps[:1])
    ck("on_progress 最终回写每条 status/reason",
       snaps[-1]["targeted_index"] == 2 and
       len(snaps[-1]["targeted_results"]) == 2 and
       all(x["status"] == "ok" and x["reason"] == "已提交"
           for x in snaps[-1]["targeted_results"]) and r["posted"] == 0,
       snaps[-1:])


def test_submit_blocked_and_login_abort():
    def fake_run_blocked(conf, **kw):
        return {"ok": True, "stage": "submitted", "submit_ok": False,
                "submit_reason": "点了「发表」但输入框还剩 80 字（页面提示：发帖过于频繁）",
                "msg": "点了「发表」但输入框还剩 80 字"}

    with Patches(discuss, load_conf=lambda: {"ds_same_post_max": 0},
                 cdp_port=lambda: 1, pause_driver=lambda: "",
                 resume_control=lambda: True, check_stop=lambda: None,
                 uooc_open_topic=lambda p, h: None, run_once=fake_run_blocked), \
         Patches(discuss_cycle, sent_index=lambda: {}):
        r = discuss_targeted.run_targeted([{"href": "#/b1"}], submit=True)
    ck("定向模式 submit_ok=False 标为 error 且不计 posted",
       r["posted"] == 0 and r["results"][0]["status"] == "error"
       and "过于频繁" in r["results"][0]["reason"],
       (r["posted"], r["results"]))

    calls_login = [0]

    def fake_run_login(conf, **kw):
        calls_login[0] += 1
        return {"ok": False, "stage": "login", "needs_login": True,
                "msg": "优课登录已失效，请重新登录"}

    with Patches(discuss, load_conf=lambda: {"ds_same_post_max": 0},
                 cdp_port=lambda: 1, pause_driver=lambda: "",
                 resume_control=lambda: True, check_stop=lambda: None,
                 uooc_open_topic=lambda p, h: None, run_once=fake_run_login), \
         Patches(discuss_cycle, sent_index=lambda: {}):
        rl = discuss_targeted.run_targeted([{"href": "#/l1"}, {"href": "#/l2"}], submit=True)
    ck("定向模式掉登录立即中止后续条目",
       calls_login[0] == 1 and rl["ok"] is False and rl.get("needs_login") is True,
       (calls_login[0], rl))


def main():
    global FAILS
    LINES.clear()
    FAILS = 0
    test_extra_hint()
    test_fetch_topics_pause_resume()
    test_filled_stops_without_resume()
    test_dedup_skip_and_ignore()
    test_pace_and_single_pause()
    test_serve_busy_conflict()
    test_fetch_mutex_conflict()
    test_on_progress_realtime()
    test_submit_blocked_and_login_abort()
    print("\n".join(LINES))
    print("TOTAL %d  FAIL %d" % (len(LINES), FAILS))
    return 1 if FAILS else 0


class TestDiscussTargeted(unittest.TestCase):
    def test_all(self):
        self.assertEqual(main(), 0)


if __name__ == "__main__":
    sys.exit(main())
