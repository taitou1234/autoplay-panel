#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grades.py 纯逻辑验证：成绩表解析 / 单条分值推算 / 刷多少条的策略。

不连浏览器、不写用户数据（走 tempfile 隔离 HIST_PATH / CONF_PATH）。

用法：python3 tests/test_grades.py
"""
import json
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import grades  # noqa: E402
import discuss  # noqa: E402

LINES = []
FAILS = [0]


def ck(name, cond, extra=""):
    LINES.append(("PASS  " if cond else "FAIL  ") + name
                 + (("  -> %s" % (extra,)) if extra != "" else ""))
    if not cond:
        FAILS[0] += 1


def item(weight, score, done):
    return {"name": "讨论", "weight": str(weight), "task_num": "-",
            "done_num": str(done), "score": "%.2f" % score,
            "progress": "-", "weighted": "-",
            "weight_v": float(weight), "score_v": float(score),
            "weighted_v": 0.0, "done_v": int(done)}


def main():
    LINES.clear()
    FAILS[0] = 0
    conf = {"courses": {}, "default": dict(grades.DEFAULT_CONF)}

    # 1. 解析：成绩表文本行 → 结构化
    rows = ["考核项 权重 任务数 完成数 平均分数 完成进度 加权得分",
            "讨论 10 5 4 4.00 80% 0.40",
            "作业 20 3 3 90.00 100% 18.00",
            "当前得分 18.40"]
    d = grades.parse(rows)
    ck("解析出 2 个考核项", len(d["items"]) == 2, len(d["items"]))
    ck("讨论行累计分 4.00", d["by_name"]["讨论"]["score_v"] == 4.0)
    ck("总分读到 18.40", d["total"] == 18.40, d["total"])

    # 2. 1 分/条、满档要 96 条 —— 2026-11-12 起照差额发（不再按条数降档）
    p = grades.plan_discuss("1249260683", item(10, 4, 4), conf, {})
    ck("1分/条识别为每条 1.0", p["per_post"] == 1.0, p["per_post"])
    ck("刷满还差 96 条", p["need_posts"] == 96, p["need_posts"])
    ck("auto → 满档（条数多不算刷屏）", p["policy"] == "full", p["policy"])
    ck("目标 = 差额 96 条", p["target_posts"] == 96, p["target_posts"])
    ck("加权 0.40 / 满分 10.00",
       p["weighted"] == 0.40 and p["weighted_max"] == 10.0,
       (p["weighted"], p["weighted_max"]))

    # 3. 10 分/条 + 差 8 条 → 满档，计划 8 条
    p2 = grades.plan_discuss("1206288713", item(5, 20, 2), conf, {})
    ck("10分/条识别为每条 10.0", p2["per_post"] == 10.0, p2["per_post"])
    ck("auto → 满档", p2["policy"] == "full", p2["policy"])
    ck("满档计划 8 条", p2["target_posts"] == 8, p2["target_posts"])

    # 4. 课程级配置能强推策略（老师真按条给分时改这里）
    conf2 = {"courses": {"1249260683": {"policy": "full"}},
             "default": dict(grades.DEFAULT_CONF)}
    p3 = grades.plan_discuss("1249260683", item(10, 4, 4), conf2, {})
    ck("policy=full 覆盖 auto", p3["policy"] == "full", p3["policy"])
    ck("强制满档时目标 = 差额", p3["target_posts"] == 96, p3["target_posts"])

    # 5. 参与档只在显式配置时用（老用户的保守选择还留着）
    conf4 = {"courses": {"1249260683": {"policy": "participate"}},
             "default": dict(grades.DEFAULT_CONF)}
    p4 = grades.plan_discuss("1249260683", item(10, 8, 8), conf4, {})
    ck("policy=participate 才降参与档", p4["policy"] == "participate", p4["policy"])
    ck("已发 8 条 > 参与档 5 条 → 目标 0", p4["target_posts"] == 0, p4["target_posts"])
    ck("但还差 92 条才满分", p4["need_posts"] == 92, p4["need_posts"])

    # 6. auto_full_limit 是「单轮上限」，不是刷屏阈值：超了截断，下一轮接着发
    conf5 = {"courses": {}, "default": dict(grades.DEFAULT_CONF, auto_full_limit=10)}
    p5 = grades.plan_discuss("1249260683", item(10, 4, 4), conf5, {})
    ck("单轮上限 10 → 本轮只发 10 条", p5["target_posts"] == 10, p5["target_posts"])
    ck("但差额仍算 96 条（不是降档）", p5["need_posts"] == 96, p5["need_posts"])
    ck("策略仍是满档", p5["policy"] == "full", p5["policy"])

    # 6. 已满分 → full，目标 0
    p5 = grades.plan_discuss("1206288713", item(5, 100, 10), conf, {})
    ck("累计 100 分算满分", p5["full"] is True)
    ck("满分时目标 0 条", p5["target_posts"] == 0, p5["target_posts"])

    # 7. 单条分值来源：两次采样差值优先于累计均摊
    hist = {"1206288713": {"done": 2, "score": 20.0}}
    got = grades.infer_per_post(hist, "1206288713", item(5, 50, 5))
    ck("差值法推 10 分/条（50-20)/(5-2)", got == 10.0, got)

    # 8. 本地课程名表（数字键才是课程）
    names = grades.local_names()
    ck("课程名表不含说明键", "说明" not in names and "例子" not in names, names)
    ck("课程名表键都是数字", all(k.isdigit() for k in names), list(names)[:3])

    # 9. 手机推送文案
    out = {"ok": True, "posted": 3, "courses": [
        {"course_id": "1249260683", "posted": 1, "score_before": 4.0, "score": 5.0},
        {"course_id": "1206288713", "posted": 2, "score_before": 20.0, "score": 40.0}]}
    title, body = discuss._batch_notify_text(out, 21.0, {"1206288713": "Java程序设计"})
    ck("标题带涨分", "+21.0 分" in title, title)
    ck("正文每门课一行", body.count("\n") == 1, body)
    ck("没名字的课用 ID 兜底", "1249260683" in body, body)

    # 10. 发完一轮：缓存按已发条数往前推，下一轮不用重读
    grades.cache_clear()
    import time as _t
    base = _t.time() - 100
    with grades._CACHE_LOCK:
        grades._CACHE[None] = {
            "ts": base, "read_at": base, "advanced": False,
            "rows": [{"course_id": "1206288713", "course": "Java",
                      "total": 0, "items": [],
                      "discuss": grades.plan_discuss(
                          "1206288713", item(5, 20, 2), conf, {})}]}
    n = grades.cache_advance([{"course_id": "1206288713", "posted": 2,
                               "done": 4, "per_post": 10}])
    p6 = grades._CACHE[None]["rows"][0]["discuss"]
    ck("缓存按已发 2 条推进到 40 分",
       (n, p6["done"], p6["score"]) == (1, 4, 40.0),
       (n, p6["done"], p6["score"]))
    ck("推进后差额 8→6 条", (p6["need_posts"], p6["target_posts"]) == (6, 6),
       (p6["need_posts"], p6["target_posts"]))
    ck("推算过的缓存有标记", grades.cache_advanced() is True)
    ck("推算不篡改「真读」时间（仍约 100 秒前）",
       99 < (grades.cache_age() or 0) < 103, grades.cache_age())
    grades.cache_clear()

    # 11. 权重为 0（不计分）的课程：直接跳过，不算出 need_posts=100 抢跑
    p0 = grades.plan_discuss("1337647066", item(0, 0, 0), conf, {})
    ck("权重 0% 课程标记为 unweighted=True", p0.get("unweighted") is True, p0)
    ck("权重 0% 课程 need_posts=0 且 target_posts=0",
       p0["need_posts"] == 0 and p0["target_posts"] == 0 and p0["full"] is True,
       (p0["need_posts"], p0["target_posts"], p0["full"]))
    p0_re = grades._recalc_plan(dict(p0, score=0, done=0))
    ck("_recalc_plan 仍保持 0 权重课程不计分",
       p0_re["need_posts"] == 0 and p0_re["target_posts"] == 0 and p0_re["full"] is True,
       p0_re)

    # ---- 7. 抓成绩不再硬睡 14 秒：轮询到表出来就走 ----
    # 现场：navigate→sleep(6)→reload→sleep(8)，每门课 14 秒起；12 门课 3~9 分钟。
    real_ev = discuss._ev
    old_wait = grades._ROWS_WAIT
    grades._ROWS_WAIT = 1.0           # 要够轮询 2 轮（0.35s 一次），比真实的 8 秒小很多
    table = ["考核项 权重 任务数 完成数 平均分数 完成进度 加权得分",
             "讨论 10 5 4 4.00 80% 0.40",
             "当前得分 4.00"]
    script = {"calls": [], "rows": [table[0], table]}   # 第 1 次只读到表头
    def fake_ev(port, expr, timeout=20, wait=0.0):
        script["calls"].append(expr)
        if expr == grades.ROWS_JS:
            got = script["rows"].pop(0) if script["rows"] else table
            return json.dumps(got)
        return ""
    discuss._ev = fake_ev
    try:
        t0 = time.time()
        rows = grades.read_rows(9222, "826159103")
        cost = time.time() - t0
        ck("read_rows 轮询到成绩表就返回（不再硬等 14 秒）", cost < 3.0, "%.1fs" % cost)
        ck("read_rows 读到的是真成绩表", len(grades.parse(rows)["items"]) == 1, rows)
        reloads = [c for c in script["calls"] if "reload" in str(c)]
        ck("首轮就成功时不额外 reload", reloads == [], reloads)

        # 首屏一直空 → 刷新一次再等，仍空则返回空列表（read_empty 交给上层）
        script["rows"] = [[], []]
        empty = []
        def fake_empty(port, expr, timeout=20, wait=0.0):
            if expr == grades.ROWS_JS:
                return json.dumps([])
            if "reload" in str(expr):
                empty.append(1)
            return ""
        discuss._ev = fake_empty
        rows = grades.read_rows(9222, "826159103")
        ck("首屏空时会 reload 一次补抓", len(empty) == 1 and rows == [], (len(empty), rows))

        # 发完帖回读分数：URL 不变，必须强制 reload 才拿得到新值
        script["calls"] = []
        script["rows"] = [table, table, table]
        discuss._ev = fake_ev
        grades.read_rows(9222, "826159103", force_reload=True)
        ck("force_reload=True 即使在成绩页也刷新一次（否则回读永远是旧分）",
           any("reload" in str(c) for c in script["calls"]),
           [c[:22] for c in script["calls"]])
    finally:
        discuss._ev = real_ev
        grades._ROWS_WAIT = old_wait

    # ---- 8. 选课列表不再固定 sleep(6)：轮询到课程出现就返回 ----
    old_cwait = grades._COURSES_WAIT
    grades._COURSES_WAIT = 1.5
    seq = ["[]", "[]", json.dumps([{"id": "1249260683", "name": "环境化学"}])]
    list_calls = []

    def fake_list(port, expr, timeout=20, wait=0.0):
        list_calls.append(expr)
        if expr == grades.COURSES_JS:
            return seq.pop(0) if seq else "[]"
        return ""

    discuss._ev = fake_list
    try:
        t0 = time.time()
        items = grades._wait_courses(9222, poll=0.05)
        cost = time.time() - t0
        ck("_wait_courses 轮询到课程就返回（不再硬等 6 秒）",
           cost < 1.2 and len(items) == 1 and items[0]["id"] == "1249260683",
           "%.2fs %s" % (cost, items))
        ck("_wait_courses 空列表会继续轮询（共读 3 次）",
           len(list_calls) == 3, len(list_calls))

        seq[:] = []  # 一直读不到 → 到上限返回空，不无限转
        t0 = time.time()
        empty_items = grades._wait_courses(9222, timeout=0.2, poll=0.05)
        cost = time.time() - t0
        ck("_wait_courses 超时返回空且耗时有上限",
           empty_items == [] and cost < 1.0, "%.2fs" % cost)

        # discuss.uooc_courses 同样改成轮询（原来固定 sleep(5)）
        old_dwait = discuss._COURSES_WAIT
        discuss._COURSES_WAIT = 1.5
        seq[:] = ["[]", json.dumps([{"id": "1206288713", "name": "Java"}])]
        navs = []

        def fake_list2(port, expr, timeout=20, wait=0.0):
            if "location.href" in str(expr):
                navs.append(expr)
                return ""
            if expr == discuss._COURSES_JS:
                return seq.pop(0) if seq else "[]"
            return ""

        discuss._ev = fake_list2
        try:
            t0 = time.time()
            cs = discuss.uooc_courses(9222)
            cost = time.time() - t0
            ck("uooc_courses 轮询到课程就返回（不再硬等 5 秒）",
               len(cs) == 1 and cs[0]["id"] == "1206288713"
               and cost < 1.2 and len(navs) == 1,
               "%.2fs %s" % (cost, cs))
        finally:
            discuss._COURSES_WAIT = old_dwait
    finally:
        discuss._ev = real_ev
        grades._COURSES_WAIT = old_cwait

    print("\n".join(LINES))
    print("\n结果：%s" % ("全部通过（%d 项）" % len(LINES) if not FAILS[0]
                        else "失败 %d 项" % FAILS[0]))
    return 0 if not FAILS[0] else 1


class TestGrades(unittest.TestCase):
    def test_all(self):
        self.assertEqual(main(), 0)


if __name__ == "__main__":
    sys.exit(main())
