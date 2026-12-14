#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""discuss_cycle.py 离线验证：方向遍历 / 每学生一条 / 反转第二轮 / 进度与记录一致。

不连浏览器、不真发帖。所有外部动作（成绩抓取、开帖、run_once、写盘）都换成假的，
文件走 tempfile 隔离，跑完还原。
用法：python3 tests/test_discuss_cycle.py
"""
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import discuss  # noqa: E402
import discuss_cycle as dc  # noqa: E402
import grades  # noqa: E402

LINES = []
FAILS = [0]


def ck(name, cond, extra=""):
    LINES.append(("PASS  " if cond else "FAIL  ") + name
                 + (("  -> %s" % (extra,)) if extra != "" else ""))
    if not cond:
        FAILS[0] += 1


# 假答案池：每帖内容都不一样（真实场景就是换题换答案），
# 免得撞上「连续多条答案雷同」的复读判定。
ANSWERS = [
    "封装把数据藏起来，只留方法对外，改内部实现不影响调用方。",
    "多态靠父类引用调子类方法，运行时才决定走哪个实现。",
    "继承让子类复用父类字段和方法，但别为了复用硬套继承关系。",
    "接口只约定行为不写实现，实现类各自负责，调用方只认接口。",
    "抽象类可以带状态和部分实现，接口更适合纯约定。",
]


def items():
    return [
        {"href": "#/d/1", "author": "卢金凤", "title": "封装", "time": "2026-11-12 10:48", "dom_index": 0},
        {"href": "#/d/2", "author": "谢影", "title": "getter", "time": "2026-11-12 10:46", "dom_index": 1},
        {"href": "#/d/3", "author": "谢影", "title": "继承", "time": "2026-11-12 10:45", "dom_index": 2},
        {"href": "#/d/4", "author": "邵思涵", "title": "接口", "time": "2026-11-12 10:44", "dom_index": 3},
        {"href": "#/d/5", "author": "卢金凤", "title": "多态前提", "time": "2026-11-12 10:40", "dom_index": 4},
        {"href": "#/d/6", "author": "沈蜜", "title": "回调", "time": "2026-11-08 09:00", "dom_index": 5},
    ]


def fake_plan(done, need, score=40.0):
    return {"done": done, "score": score, "cap": 100, "per_post": 10,
            "per_post_src": "累计均摊", "policy": "full", "full": need <= 0,
            "need_posts": need, "target_posts": need, "weight": 10}


def main():
    LINES.clear()
    FAILS[0] = 0
    # ---- 1. 方向排序 --------------------------------------------------------
    a = dc.sort_items(items(), "new_first")
    b = dc.sort_items(items(), "old_first")
    ck("新→旧 第一条是最新的", a[0]["title"] == "封装", a[0]["title"])
    ck("旧→新 第一条是最旧的", b[0]["title"] == "回调", b[0]["title"])
    ck("两个方向条数一致", len(a) == len(b) == 6)
    ck("反转后顺序正好相反（时间互异时）",
       [x["href"] for x in a] == [x["href"] for x in b][::-1])
    no_time = [{"href": "#/x%d" % i, "author": "A%d" % i, "title": "t",
                "time": "", "dom_index": i} for i in range(3)]
    ck("缺时间时保持 DOM 顺序",
       [x["href"] for x in dc.sort_items(no_time, "old_first")] ==
       ["#/x0", "#/x1", "#/x2"])

    # ---- 2. 每学生每轮一条、位置可核对 --------------------------------------
    p1 = dc.pass_picks(items(), "new_first")
    p2 = dc.pass_picks(items(), "old_first")
    ck("一轮内每名学生只发 1 条", len(p1) == 4, str([x[0]["author"] for x in p1]))
    ck("作者不重复", len(set(x[0]["author"] for x in p1)) == 4)
    ck("帖子的 href 不重复", len(set(x[0]["href"] for x in p1)) == 4)
    ck("位置是方向列表里的真实位置",
       all(x[1] == [y["href"] for y in a].index(x[0]["href"]) + 1 for x in p1))
    ck("列表总数带在返回值里", all(x[2] == 6 for x in p1))
    ck("反转方向后同一学生换到另一条帖",
       next(x[0]["title"] for x in p2 if x[0]["author"] == "卢金凤") == "多态前提")
    ck("只有一条帖的学生，第二轮允许再发（用户选的规则）",
       any(x[0]["title"] == "接口" for x in p1) and
       any(x[0]["title"] == "接口" for x in p2))
    # ---- 2b. 同一帖跨轮次重复回复的限制（2026-11-12 晚）--------------------
    # 起因：真实流水里 21 个帖有 12 个被回 2 次以上（「讨论」那种只有一两个
    # 作者的帖被回了 4 次）。pass_picks 的去重原来只活在单次调用里。
    now = time.time()
    rows = [
        {"action": "cycle", "href": "#/a", "submitted": True, "ts": "2026-11-12 10:00:00"},
        {"action": "cycle", "href": "#/a", "submitted": True, "ts": "2026-11-12 11:00:00"},
        {"action": "cycle", "href": "#/a", "submitted": False, "ts": "2026-11-12 12:00:00"},
        {"action": "cycle", "href": "#/b", "submit_ok": False, "ts": "2026-11-12 12:10:00"},
        {"action": "fill", "href": "#/c", "submitted": True, "ts": "2026-11-12 12:20:00"},
    ]
    idx = dc.sent_index(rows)
    ck("sent_index 只数真发出去的（False 的不算）", idx["#/a"][0] == 2, str(idx.get("#/a")))
    ck("sent_index 不统计填了没发的", "#/b" not in idx, str(sorted(idx)))
    ck("sent_index 取最后一次成功的时间",
       dc._parse_ts("2026-11-12 11:00:00") == idx["#/a"][1])

    sk = []
    got = dc.pass_picks(items(), "new_first",
                        sent={"#/d/6": (2, now - 60)}, max_times=2, gap=0,
                        now=now, skip=sk)
    ck("发满 2 次的帖不再被选中", all(x[0]["href"] != "#/d/6" for x in got),
       str([x[0]["href"] for x in got]))
    ck("被跳过的帖记进 skip 且写明原因",
       any(x["href"] == "#/d/6" and "2" in x["why"] for x in sk), str(sk))

    got_gap = dc.pass_picks(items(), "new_first",
                            sent={"#/d/6": (1, now - 60)}, max_times=2, gap=900, now=now)
    ck("离上次不足 15 分钟也跳过", all(x[0]["href"] != "#/d/6" for x in got_gap))

    got_ok = dc.pass_picks(items(), "new_first",
                           sent={"#/d/6": (1, now - 1200)}, max_times=2, gap=900, now=now)
    ck("超过 15 分钟可以再发", any(x[0]["href"] == "#/d/6" for x in got_ok))

    ck("不传 sent 时行为与旧版一致（不限制重复）",
       len(dc.pass_picks(items(), "new_first")) == len(p1))

    # ---- 2c. 重复次数由「素材总量」算，不写死 ------------------------------
    # 用户口径：先看总帖数；帖数不够才允许重复；连重复都补不上就换讨论区。
    ck("20 帖一趟发 20 条、已回 4 次、还差 76 → 上限 6（4+ceil(76/20)=8，封顶 6）",
       dc.repeat_cap(4, 20, 76, hi=6) == 6, str(dc.repeat_cap(4, 20, 76, hi=6)))
    ck("200 帖一趟 200 条、还差 96 → 上限 1（一趟就发完，不该重复）",
       dc.repeat_cap(0, 200, 96, hi=6) == 1, str(dc.repeat_cap(0, 200, 96, hi=6)))
    ck("只有 5 帖一趟 5 条、还差 100 → 封顶 6，不会无限刷同一帖",
       dc.repeat_cap(0, 5, 100, hi=6) == 6)
    ck("历史最多回过 3 次时，上限往上抬（不会把本轮挡死）",
       dc.repeat_cap(3, 20, 40, hi=6) == 5, str(dc.repeat_cap(3, 20, 40, hi=6)))
    ck("还差 0 条时也不返回 0 趟",
       dc.repeat_cap(0, 20, 0, hi=6) == 1)
    ck("per_pass 传 0 时不炸（按 1 算，再栽到 hi）",
       dc.repeat_cap(0, 0, 50, hi=6) == 6)

    # 优先发没回过的：回过 1 次的帖要排到队尾，不能挡住新帖
    a2 = dc.pass_picks(items(), "old_first")
    b2 = dc.pass_picks(items(), "old_first", sent={"#/d/6": (1, 0)},
                       max_times=6, gap=0, now=now)
    ck("old_first 下回过的 #/d/6 本来排第一", a2[0][0]["href"] == "#/d/6",
       str([x[0]["href"] for x in a2]))
    ck("带上历史后 #/d/6 被排到后面（先发没回过的）",
       b2[0][0]["href"] != "#/d/6" and b2[-1][0]["href"] == "#/d/6",
       str([x[0]["href"] for x in b2]))

    ck("换方向函数正确", dc.flip("new_first") == "old_first" and
       dc.flip("old_first") == "new_first")

    # 老师发题、学生回帖的板块（如「随堂讨论」）：按题目去重，
    # 否则 5 道题全算「胡超」一个人，一轮只剩 1 条可发（2026-11-12）
    teacher = [{"href": "#/s/%d" % i, "author": "胡超", "title": "随堂题%d" % i,
                "time": "2026-11-12 10:%02d" % i, "dom_index": 10 + i}
               for i in range(5)]
    pt = dc.pass_picks(teacher, "new_first")
    ck("老师发题板块按题目去重，一轮可发 5 条", len(pt) == 5,
       str([x[0]["title"] for x in pt]))
    both = items() + [dict(x, board="随堂讨论") for x in teacher]
    pb = dc.pass_picks(both, "new_first")
    ck("混合板块：学生帖按人 4 条 + 老师题按题 5 条，互不挤占",
       len(pb) == 9, str(len(pb)))
    ck("混合板块里学生帖仍然每人一条",
       len([x for x in pb if (x[0].get("board") or "") != "随堂讨论"]) == 4)

    # ---- 3. 课程排序与进度口径 ----------------------------------------------
    cs = [{"course_id": "1", "pct0": 20}, {"course_id": "2", "pct0": 80},
          {"course_id": "3", "pct0": 50}]
    ck("升序 = 进度少的先", [x["course_id"] for x in dc.order_courses(cs, "asc")] ==
       ["1", "3", "2"])
    ck("降序 = 进度多的先", [x["course_id"] for x in dc.order_courses(cs, "desc")] ==
       ["2", "3", "1"])
    t = dc.total_of([{"done": 4, "target": 8, "need": 4, "posted": 0},
                     {"done": 2, "target": 4, "need": 2, "posted": 1},
                     {"done": 10, "target": 10, "need": 0, "posted": 0, "unweighted": True}])
    ck("总进度 = 累计已发/目标（不计分课程不拉虚高）", t["pct"] == 50 and t["done"] == 6 and t["target"] == 12, str(t))
    ck("本轮剩余 = 需发-已发", t["left"] == 5, str(t))
    ck("课程总数", t["courses"] == 3)

    # ---- 4. 重抓成绩重算分母，不沿用旧值 ------------------------------------
    tmpdir = tempfile.mkdtemp(prefix="cyc-test-")
    old_progress, old_runlog = dc.PROGRESS_PATH, discuss.RUNLOG_PATH
    dc.PROGRESS_PATH = os.path.join(tmpdir, "progress.json")
    discuss.RUNLOG_PATH = os.path.join(tmpdir, "runs.jsonl")
    orig = (grades.all_courses, discuss.pause_driver, discuss.resume_control,
            discuss.should_resume, discuss.begin_run, discuss.write_state,
            discuss.read_state, discuss.check_stop, discuss.cdp_port,
            discuss.uooc_open_topic, discuss.run_once, discuss.run_log,
            discuss.notify_phone, discuss.log, dc.topic_items, dc.refresh_courses)
    calls = {"refresh": 0, "once": 0, "open": 0, "order": [], "stop_reset": []}
    fake_rows = [
        {"course_id": "101", "course": "Java", "discuss": fake_plan(2, 5, 20.0)},
        {"course_id": "102", "course": "生物", "discuss": fake_plan(8, 1, 80.0)},
    ]

    def fake_refresh(port, only=None, max_age=None):
        calls["refresh"] += 1
        return dc._real_refresh_shim(fake_rows)

    try:
        dc.refresh_courses = fake_refresh
        discuss.cdp_port = lambda: 9222
        discuss.pause_driver = lambda: ""
        discuss.resume_control = lambda: True
        discuss.should_resume = lambda prev, stage: False
        discuss.begin_run = lambda: None
        discuss.write_state = lambda **kw: kw
        discuss.read_state = lambda: {"stop_ts": 0, "run_started": 0}
        discuss.check_stop = lambda: None
        discuss.uooc_open_topic = lambda port, href: calls.__setitem__("open", calls["open"] + 1)
        dc.topic_items = lambda port, cid, **kw: (calls["order"].append(cid), items())[1]
        discuss.log = lambda *a, **kw: None

        def fake_once(conf, **kw):
            calls["once"] += 1
            calls["stop_reset"].append(kw.get("reset_stop"))
            # 每帖答案不一样（真实场景就是换题换答案），避免撞上「复读」判定
            return {"ok": True, "stage": "submitted", "submit_ok": True,
                    "answer": ANSWERS[calls["once"] % len(ANSWERS)],
                    "topic": {"title": "题目"}}

        discuss.run_once = fake_once
        discuss.notify_phone = lambda *a, **kw: True
        # ds_same_post_gap=0：这两次 run_cycle 在测试里相隔毫秒，
        # 真实场景是隔了几分钟/几小时。间隔限制单独在下面 dup_cases 里测。
        conf = {"notify_batch": False, "ds_same_post_gap": 0,
                "ds_same_post_max": 2}

        r = dc.run_cycle(conf, submit=True, order="asc", direction="new_first")
        ck("整批正常结束", r.get("ok") is True, str(r.get("msg"))[:80])
        ck("启动时只重抓一次成绩", calls["refresh"] == 1, str(calls["refresh"]))
        ck("升序：进度少的 Java 先处理",
           calls["order"] == ["101", "102"], str(calls["order"]))
        ck("run_once 没重置批次停止标记",
           bool(calls["stop_reset"]) and all(x is False for x in calls["stop_reset"]),
           str(calls["stop_reset"]))
        ck("本轮共发满 6 条（5+1）", r.get("posted") == 6, str(r.get("posted")))
        ck("剩余归零作为结束依据", r.get("left") == 0, str(r.get("left")))

        d = dc.progress_read()
        ck("进度文件已落盘且回读一致", d.get("round") == 1 and
           d.get("phase") == "done", str(d.get("phase")))
        ck("每门课进度随发表更新", d["courses"][0]["posted"] == 5 and
           d["courses"][1]["posted"] == 1,
           str([(c["course"], c["posted"]) for c in d["courses"]]))
        ck("总进度 = 发表记录条数", d["total"]["posted"] == 6)
        ck("进度快照记下了排序与方向",
           d["order"] == "asc" and d["direction"] == "new_first")

        rows = [json.loads(x) for x in open(discuss.RUNLOG_PATH, encoding="utf-8")
                if x.strip()]
        ck("流水条数 = 进度已发条数", len(rows) == d["total"]["posted"], str(len(rows)))
        need_fields = ("round", "course_id", "course", "author", "list_index",
                       "list_total", "direction", "pass", "ts", "answer",
                       "submitted", "counted", "posted_after", "total_posted")
        ck("每条记录字段齐全", all(all(k in x for k in need_fields) for x in rows),
           str([k for k in need_fields if k not in rows[0]]))
        ck("记录含完整内容", all(len(x["answer"]) > 20 for x in rows))
        ck("记录带所属课程与目标学生",
           all(x["course"] and x["author"] for x in rows))
        ck("发表位置 = 方向列表中的 1-based 位置",
           all(1 <= x["list_index"] <= x["list_total"] for x in rows))
        ck("记录与进度同源：最后一条 total_posted = 6",
           rows[-1]["total_posted"] == 6, str(rows[-1]["total_posted"]))
        ck("第二轮确实反转了方向",
           any(x["pass"] == 2 and x["direction"] == "old_first" for x in rows),
           str([(x["pass"], x["direction"]) for x in rows]))
        ck("同一轮内不重复发同一学生的同一帖",
           len(set((x["pass"], x["course_id"], x["href"]) for x in rows)) == len(rows))

        # 第二次启动：模拟成绩已变（分数涨了、差额变了），必须重算而非沿用
        fake_rows2 = [
            {"course_id": "101", "course": "Java", "discuss": fake_plan(5, 1, 50.0)},
            {"course_id": "102", "course": "生物", "discuss": fake_plan(9, 0, 90.0)},
        ]
        def fake_refresh2(port, only=None, max_age=None):
            calls["refresh"] += 1
            return dc._real_refresh_shim(fake_rows2)

        dc.refresh_courses = fake_refresh2
        r2 = dc.run_cycle(conf, submit=True, order="desc", direction="old_first")
        d2 = dc.progress_read()
        java2 = next(c for c in d2["courses"] if c["course_id"] == "101")
        ck("第二次启动 round 递增", d2["round"] == 2, str(d2["round"]))
        ck("第二次启动重算分母（不沿用上轮 need=5）",
           java2["need"] == 1, str(java2["need"]))
        ck("第二次按降序与旧→新生效",
           d2["order"] == "desc" and d2["direction"] == "old_first")
        ck("第二次只发 1 条就结束", r2["posted"] == 1, str(r2["posted"]))
        ck("重抓成绩每次都调用", calls["refresh"] == 2, str(calls["refresh"]))
    finally:
        (grades.all_courses, discuss.pause_driver, discuss.resume_control,
         discuss.should_resume, discuss.begin_run, discuss.write_state,
         discuss.read_state, discuss.check_stop, discuss.cdp_port,
         discuss.uooc_open_topic, discuss.run_once, discuss.run_log,
         discuss.notify_phone, discuss.log, dc.topic_items, dc.refresh_courses) = orig
        dc.PROGRESS_PATH, discuss.RUNLOG_PATH = old_progress, old_runlog
        for f in (os.path.join(tmpdir, "progress.json"),
                  os.path.join(tmpdir, "runs.jsonl")):
            try:
                os.remove(f)
            except Exception:
                pass
        try:
            os.rmdir(tmpdir)
        except Exception:
            pass

    # ---- 6. 成绩缓存：读过一次就别再开浏览器重读（2026-11-12）--------------
    # 真实场景：看板点「只读成绩」读了 3 门课（约 45 秒），紧接着点
    # 「开始自动发表」，旧代码又逐课重读一遍。这里只验缓存这一层。
    grades.cache_clear()
    stat = {"read": 0}
    keep = (grades.read_course, grades.load_conf, grades.hist_read,
            grades.hist_write, discuss._ev)
    item = {"name": "讨论", "weight_v": 10.0, "score_v": 20.0, "done_v": 2}

    def fake_read(port, cid):
        stat["read"] += 1
        return {"by_name": {"讨论": item}, "total": 2.0, "items": [item]}
    try:
        grades.read_course = fake_read
        grades.load_conf = lambda: {"courses": {}, "default": {}}
        grades.hist_read = lambda: {}
        grades.hist_write = lambda d: None
        discuss._ev = lambda port, js: ""
        r1 = grades.all_courses(9222, ids=["9"], max_age=900)
        ck("首次读成绩会真的读页面", stat["read"] == 1, str(stat["read"]))
        ck("首次结果带上讨论计划", bool(r1 and r1[0]["discuss"]))
        r2 = grades.all_courses(9222, ids=["9"], max_age=900)
        ck("缓存够新时不再读页面（重复请求去掉了）", stat["read"] == 1,
           str(stat["read"]))
        ck("复用拿到的内容和第一次一致", r2 == r1)
        ck("缓存年龄可查", grades.cache_age(["9"]) is not None)
        grades.all_courses(9222, ids=["9"])
        ck("不带 max_age = 强制重读", stat["read"] == 2, str(stat["read"]))
        ck("refresh_courses 把 max_age 透传下去（复用同一份）",
           (dc.refresh_courses(9222, max_age=900), stat["read"])[1] == 2)
        grades.cache_clear()
        ck("作废后没有缓存", grades.cache_age(["9"]) is None)
    finally:
        (grades.read_course, grades.load_conf, grades.hist_read,
         grades.hist_write, discuss._ev) = keep
        grades.cache_clear()

    # ---- 7. 防刷屏：正常高频放行，只拦真异常（2026-11-12）------------------
    # 判据与条数无关，只看节奏 / 复读 / 超量。
    pool = "封装多态继承接口抽象类对象方法字段构造重写重载泛型集合线程锁异常缓存"
    def diff_answer(i):
        return "".join(pool[(i * 7 + j * 3) % len(pool)] for j in range(40))

    g = dc.SpamGuard()
    ok_all = True
    for i in range(30):                       # 30 条，每条隔 60 秒 = 平台正常节奏
        ok, why = g.note(diff_answer(i), i + 1, 30, href="#/d/%d" % i,
                         now=1000 + i * 60)
        if not ok:
            ok_all = False
    ck("30 条 × 60 秒 = 正常高频，全部放行", ok_all)

    g2 = dc.SpamGuard()
    stop_at = None
    for i in range(20):                       # 20 条全挤在 30 秒内
        ok, why = g2.note(diff_answer(i + 100), i + 1, 200,
                          href="#/e/%d" % i, now=2000 + i * 1.5)
        if not ok:
            stop_at = i + 1
            break
    ck("30 秒内发 20 条 → 判节奏异常并停下", stop_at == dc.PACE_MAX + 1, stop_at)

    g3 = dc.SpamGuard()
    same = "封装就是把数据藏起来，只留方法对外，改内部实现不影响调用方。"
    g3.note(same, 1, 100, href="#/f/1", now=3000)
    g3.note(same + " ", 2, 100, href="#/f/2", now=3060)
    ok3, why3 = g3.note(same + "。", 3, 100, href="#/f/3", now=3120)
    ck("换了话题答案却几乎一样 → 判复读并停下", ok3 is False and "复读" in why3, why3)

    g3b = dc.SpamGuard()
    g3b.note(same, 1, 100, href="#/g/1", now=3200)
    ok3b, _ = g3b.note(same, 2, 100, href="#/g/1", now=3260)
    ck("同一条帖再发（第二轮反转）不算复读", ok3b is True)

    g4 = dc.SpamGuard()
    g4.note("封装是隐藏实现细节。", 1, 10, href="#/h/1", now=4000)
    ok4, _ = g4.note("多态是同一个接口不同实现，靠父类引用调用子类方法。", 2, 10,
                     href="#/h/2", now=4060)
    ck("答案不同的正常连发不受影响", ok4 is True)
    ok5, why5 = g4.note("继承让子类复用父类的字段和方法。", 13, 10, href="#/h/3",
                        now=4120)
    ck("已发 13 条 > 目标 10 条 120% → 停下防跑偏", ok5 is False and "跑偏" in why5, why5)

    # ---- 8. 发帖节奏：每小时 N 条摊开，不贴着冷却连发（2026-11-12）--------
    # 「每小时 30 条」是总量也是节奏：间隔均值 3600/30 = 120 秒，±30% 抖动。
    gaps = [discuss.natural_gap({"ds_hourly": 30}) for _ in range(300)]
    ck("30 条/小时 → 间隔约 120 秒（84~156）",
       all(84 <= x <= 156 for x in gaps) and abs(sum(gaps) / len(gaps) - 120) < 10,
       "范围 %.0f~%.0f 均值 %.0f" % (min(gaps), max(gaps), sum(gaps) / len(gaps)))
    ck("没发过帖子就不等", discuss._pace_left(0, 120, 1000) == 0)
    ck("间隔没到要等足", abs(discuss._pace_left(950, 120, 1000) - 70) < 1e-6)
    ck("间隔已过就不等", discuss._pace_left(800, 120, 1000) == 0)
    ck("间隔有 75 秒下限，不会贴着平台冷却打",
       discuss.natural_gap({"ds_hourly": 120}) == 75.0)

    # ---- 9. 防呆回归：0权重过滤 / 连续submit_ok=False止损 / 切课失败 / 掉登录 ----
    tmpdir2 = tempfile.mkdtemp(prefix="cyc-guard-")
    old_p2, old_r2 = dc.PROGRESS_PATH, discuss.RUNLOG_PATH
    dc.PROGRESS_PATH = os.path.join(tmpdir2, "progress.json")
    discuss.RUNLOG_PATH = os.path.join(tmpdir2, "runs.jsonl")
    orig2 = (grades.all_courses, discuss.pause_driver, discuss.resume_control,
             discuss.should_resume, discuss.begin_run, discuss.write_state,
             discuss.read_state, discuss.check_stop, discuss.cdp_port,
             discuss.uooc_open_topic, discuss.run_once, discuss.notify_phone,
             discuss.log, dc.topic_items, dc.refresh_courses)
    try:
        st_box = {"stop_ts": 0, "run_started": 0, "events": []}
        discuss.cdp_port = lambda: 9222
        discuss.pause_driver = lambda: ""
        discuss.resume_control = lambda: True
        discuss.should_resume = lambda prev, stage: False
        discuss.begin_run = lambda: st_box.update(stop_ts=0, needs_login=False)
        discuss.write_state = lambda **kw: (st_box.update(kw), st_box)[1]
        discuss.read_state = lambda: dict(st_box)
        discuss.check_stop = lambda: None
        discuss.notify_phone = lambda *a, **kw: True
        discuss.log = lambda *a, **kw: None
        discuss.uooc_open_topic = lambda port, href, expected_course_id="": ""

        # 9a. 权重 0 课程被标为「不计分」，在 asc 模式下绝不排到待刷课前面
        zero_plan = grades.plan_discuss(
            "1337647066",
            {"name": "讨论", "weight_v": 0.0, "score_v": 0.0, "done_v": 0},
            {"courses": {}, "default": dict(grades.DEFAULT_CONF)}, {})
        real_plan = grades.plan_discuss(
            "1249260683",
            {"name": "讨论", "weight_v": 10.0, "score_v": 4.0, "done_v": 4},
            {"courses": {}, "default": dict(grades.DEFAULT_CONF)}, {})
        ref_rows = dc._real_refresh_shim([
            {"course_id": "1337647066", "course": "生活中的化学", "discuss": zero_plan},
            {"course_id": "1249260683", "course": "环境化学", "discuss": real_plan},
        ])
        ordered_c = dc.order_courses(ref_rows, "asc")
        ck("权重 0 课程标为不计分且 need=0",
           any(x["course_id"] == "1337647066" and x["status"] == "不计分" and x["need"] == 0 for x in ref_rows),
           ref_rows)
        ck("asc 排序下真实待刷课排在 0 权重课程前面",
           ordered_c[0]["course_id"] == "1249260683",
           [x["course_id"] for x in ordered_c])

        # 9b. 连续 2 次 submit_ok=False（提交后输入框未清空）触发止损，不空转
        once_cnt = [0]
        dc.refresh_courses = lambda port, only=None, max_age=None: dc._real_refresh_shim([
            {"course_id": "1249260683", "course": "环境化学", "discuss": fake_plan(0, 5, 0.0)},
        ])
        dc.topic_items = lambda port, cid, **kw: items()

        def fake_once_blocked(conf, **kw):
            once_cnt[0] += 1
            return {"ok": True, "stage": "submitted", "submit_ok": False,
                    "submit_reason": "点了「回复」但输入框还剩 120 字（页面提示：内容包含敏感词）",
                    "page_notice": "内容包含敏感词",
                    "answer": ANSWERS[once_cnt[0] % len(ANSWERS)],
                    "msg": "点了「回复」但输入框还剩 120 字（页面提示：内容包含敏感词）"}

        discuss.run_once = fake_once_blocked
        rb = dc.run_cycle({"notify_batch": False, "ds_same_post_max": 6, "ds_same_post_gap": 0},
                          submit=True, order="asc", direction="new_first")
        c_res = rb["courses"][0]
        fail_runs = [json.loads(ln) for ln in open(discuss.RUNLOG_PATH, encoding="utf-8") if ln.strip()]
        ck("连续 2 次 submit_ok=False 立刻止损（只试 2 次不空转）",
           once_cnt[0] == 2 and rb["posted"] == 0,
           (once_cnt[0], rb["posted"]))
        ck("课程标为「提交被拦」且带出页面提示",
           c_res["status"] == "提交被拦" and "敏感词" in c_res["msg"],
           (c_res["status"], c_res["msg"]))
        ck("失败记录写入流水且带 fail_reason 与 submit_ok=False",
           len(fail_runs) == 2 and all(x.get("submit_ok") is False and "敏感词" in (x.get("fail_reason") or "")
                                       for x in fail_runs),
           fail_runs[:1])

        # 9c. 切课失败不谎报「无话题」，明确记为「切课失败」
        def boom_switch(port, cid, **kw):
            raise RuntimeError("切课失败：目标课程 1249260683，但浏览器仍停在别的课")

        dc.topic_items = boom_switch
        rs = dc.run_cycle({"notify_batch": False}, submit=True)
        ck("切课失败标为「切课失败」而非「无话题」",
           rs["courses"][0]["status"] == "切课失败" and "切课失败" in rs["courses"][0]["msg"],
           rs["courses"][0])

        # 9d. 掉登录立即中止整轮，返回 needs_login=True 且 phase=login
        dc.topic_items = lambda port, cid, **kw: items()
        discuss.run_once = lambda conf, **kw: {
            "ok": False, "stage": "login", "needs_login": True,
            "msg": "优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课"
        }
        rl = dc.run_cycle({"notify_batch": False}, submit=True)
        ck("掉登录立即中止本轮并标为 login 提醒",
           rl["ok"] is False and rl.get("needs_login") is True
           and rl.get("stage") == "login" and st_box.get("phase") == "login",
           (rl.get("ok"), rl.get("needs_login"), rl.get("stage"), st_box.get("phase")))
    finally:
        (grades.all_courses, discuss.pause_driver, discuss.resume_control,
         discuss.should_resume, discuss.begin_run, discuss.write_state,
         discuss.read_state, discuss.check_stop, discuss.cdp_port,
         discuss.uooc_open_topic, discuss.run_once, discuss.notify_phone,
         discuss.log, dc.topic_items, dc.refresh_courses) = orig2
        dc.PROGRESS_PATH, discuss.RUNLOG_PATH = old_p2, old_r2
        for fn in ("progress.json", "runs.jsonl"):
            try:
                os.remove(os.path.join(tmpdir2, fn))
            except Exception:
                pass
        try:
            os.rmdir(tmpdir2)
        except Exception:
            pass

    # ---- 10. 返回契约：点了发表但被拦下时 ok=True / submit_ok=False ----
    # 这是刻意保留的语义（批量/循环靠 stage+submit_ok 止损，改了会让它们走成"环境故障"）。
    # 新调用方只看 ok 就会把"没发出去"记成成功，所以在这里锁死。
    _conf = dict(discuss.load_conf())
    _conf.update({"auto_submit": True, "min_answer": 5, "dup_window": 7200})
    _stub = {
        "cdp_port": lambda: 9222,
        "uooc_check": lambda port: None,
        "uooc_topic": lambda port: {"title": "测试话题标题够长", "body": "正文也够长了吧"},
        "wait_cooldown": lambda port, conf: 0,
        "rate_gate": lambda conf: 0,
        "check_stop": lambda: None,
        "ds_ask": lambda port, prompt, conf, **kw: "这是一个足够长的回答内容，用来过最短字数限制。",
        "uooc_fill": lambda port, ans: {"method": "test", "back_len": len(ans), "ok": True},
        "uooc_submit": lambda port: {"text": "发表", "ok": True},
        "_composer_len": lambda port: 12,           # 输入框没清空 = 被页面拦下
        "uooc_notice": lambda port: "内容包含敏感词",
        "history_add": lambda *a, **k: None,
        "write_step": lambda *a, **k: None,
        "write_state": lambda **k: None,
        "run_log": lambda **k: None,
        "begin_run": lambda: None,
        "dup_check": lambda q, w=None: None,
    }
    _saved = {k: getattr(discuss, k, None) for k in _stub}
    for k, v in _stub.items():
        setattr(discuss, k, v)
    try:
        _r = discuss.run_once(_conf, submit=True, dry=False, force=True, manage_driver=False)
    finally:
        for k, v in _saved.items():
            setattr(discuss, k, v)
    ck("提交被拦时 ok=True 但 submit_ok=False（只看 ok 会误判）",
       _r.get("ok") is True and _r.get("stage") == "submitted"
       and _r.get("submit_ok") is False,
       (_r.get("ok"), _r.get("stage"), _r.get("submit_ok")))
    ck("提交被拦时 reason 带输入框残留字数与页面提示",
       "还剩 12 字" in (_r.get("submit_reason") or "")
       and "敏感词" in (_r.get("page_notice") or ""),
       _r.get("submit_reason"))

    print("\n".join(LINES))
    print("\n结果：%s（%d 项）" % ("全部通过" if FAILS[0] == 0 else
                                "有 %d 项失败" % FAILS[0], len(LINES)))
    return 1 if FAILS[0] else 0


class TestDiscussCycle(unittest.TestCase):
    def test_all(self):
        self.assertEqual(main(), 0)


# 用真实的 refresh_courses 逻辑处理假成绩行，保证「重抓」走的是同一套算法
def _real_refresh_shim(rows):
    saved = grades.all_courses
    grades.all_courses = lambda port=None, ids=None, max_age=None: rows
    try:
        return dc._refresh_courses_orig(9222, max_age=None)
    finally:
        grades.all_courses = saved


dc._refresh_courses_orig = dc.refresh_courses
dc._real_refresh_shim = _real_refresh_shim

if __name__ == "__main__":
    sys.exit(main())
