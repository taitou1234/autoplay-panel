#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成绩统计纯逻辑回归：去重、不遗漏、口径一致、可核对。

跑法：cd ~/挂机助手/程序 && python3 tests/test_grades_stat.py
不碰浏览器、不写项目数据目录（快照测试走 tempfile）。
"""
import copy
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import grades_stat as G  # noqa: E402

PASS = 0
FAIL = 0


def ck(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL:", msg)


def item(name, weight, score, done, weighted=None):
    if weighted is None:
        weighted = round(score / 100.0 * weight, 2)
    return {"name": name, "weight": str(weight) + "%", "weight_v": weight,
            "score": "%.2f" % score, "score_v": score, "done_v": done,
            "weighted": "%.2f" % weighted, "weighted_v": weighted}


def course(cid, name, total, items):
    return {"course_id": cid, "course": name, "total": total,
            "items": items, "discuss": None}


def fixtures():
    rows = [
        course("1001", "计算机网络", 88.0,
               [item("视频", 40, 90, 18), item("作业", 20, 80, 8),
                item("讨论", 10, 70, 7), item("测验", 30, 100, 5)]),
        course("1002", "环境化学", 96.0,
               [item("视频", 50, 95, 20), item("讨论", 10, 100, 10)]),
        course("1003", "Java 程序设计", 56.0,
               [item("视频", 60, 50, 12), item("测验", 40, 65, 3)]),
    ]
    tasks = {"groups": [
        {"key": "default", "platform": "学习通"},
        {"key": "1001", "platform": "学习通"},
        {"key": "1002", "platform": "优课"},
        {"key": "1003", "platform": "优课"},
    ]}
    return rows, tasks


def main():
    # --- 平台名归一 ---
    ck(G.normalize_platform("学习通") == "chaoxing", "中文名 -> 短名")
    ck(G.normalize_platform("超星") == "chaoxing", "别名 -> 短名")
    ck(G.normalize_platform("优课") == "uooc", "优课 -> uooc")
    ck(G.normalize_platform("UOOC") == "uooc", "大小写不敏感")
    ck(G.normalize_platform("") == "", "空值不猜")
    ck(G.normalize_platform("某个没接的站") == "", "认不出返回空")

    # --- tasks.json 分组表 ---
    rows, tasks = fixtures()
    gm = G.groups_from_tasks(tasks)
    ck(gm == {"1001": "学习通", "1002": "优课", "1003": "优课"}, "default 占位组不算课程")
    ck(G.groups_from_tasks({}) == {}, "空 tasks 不炸")
    ck(G.groups_from_tasks(None) == {}, "None 不炸")

    # --- 归属优先级 ---
    ck(G.platform_of("1001", gm) == ("chaoxing", "tasks.json"), "tasks 来源")
    ck(G.platform_of("1001", gm, {"1001": "优课"}) == ("uooc", "人工指定"), "人工指定优先")
    ck(G.platform_of("9999", gm) == ("uooc", "按成绩页来源推断"), "缺失时兜底并标注推断")

    # --- 平台清单 ---
    plats = G.known_platforms()
    ck([p["key"] for p in plats] == ["uooc", "chaoxing", "zhihuishu", "yuketang"],
       "四家平台都登记，顺序固定")
    ck(sum(1 for p in plats if p["has_source"]) == 1, "只有优课有成绩页数据源")
    ck(all(p["planned"] for p in plats if p["key"] in ("zhihuishu", "yuketang")),
       "未接入的两家标 planned")

    # --- 基础统计：不遗漏 + 口径 + 可核对 ---
    before = copy.deepcopy(rows)
    st = G.build(rows, tasks)
    ck(rows == before, "build 是纯函数，不改输入")
    ck(st["ok"] is True, "ok=True")
    ck(st["totals"]["course_count"] == 3, "三门课都在")
    ck(st["totals"]["item_count"] == 8, "8 个考核项都在（4+2+2）")
    ck(st["audit"]["coverage_ok"] is True, "平台小计与全局合计对得上")
    by_key = {p["key"]: p for p in st["platforms"]}
    ck(by_key["chaoxing"]["course_count"] == 1, "学习通 1 门")
    ck(by_key["uooc"]["course_count"] == 2, "优课 2 门")
    ck(by_key["chaoxing"]["item_count"] + by_key["uooc"]["item_count"] == 8,
       "各平台考核项之和 = 全局")
    ck(by_key["chaoxing"]["total_sum"] + by_key["uooc"]["total_sum"]
       == st["totals"]["total_sum"], "各平台总分之和 = 全局总分")
    ck(st["totals"]["total_avg"] == round((88.0 + 96.0 + 56.0) / 3, 2), "平均分口径")
    c1 = by_key["chaoxing"]["courses"][0]
    ck(c1["course"] == "计算机网络" and c1["course_id"] == "1001", "课程名与 ID 保留")
    ck(c1["platform_src"] == "tasks.json", "归属来源写进结果")
    ck(c1["item_count"] == len(c1["items"]) == 4, "该课 4 个考核项完整")
    ck(c1["weighted_sum"] == round(sum(i["weighted"] for i in c1["items"]), 2),
       "课程加权合计 = 明细逐项累加")
    ck(c1["diff"] == round(88.0 - c1["weighted_sum"], 2),
       "页面总分与 Σ加权 的差额可核对")

    # --- 去重：重复课程 / 重复考核项 ---
    dup = copy.deepcopy(rows) + [copy.deepcopy(rows[0])]
    dup[0]["items"] = dup[0]["items"] + [copy.deepcopy(dup[0]["items"][0])]
    st2 = G.build(dup, tasks)
    ck(st2["audit"]["source_courses"] == 4, "上游给了 4 行")
    ck(st2["audit"]["unique_courses"] == 3, "重复课程只算一次")
    ck(st2["audit"]["dropped_courses"] == 1, "重复课程被记录")
    ck(st2["audit"]["dropped_items"] == 1, "同名考核项被记录")
    ck(st2["totals"]["item_count"] == 8, "重复项不参与合计")
    ck(st2["totals"] == st["totals"], "去重前后合计完全一致")
    ck(st2["audit"]["coverage_ok"] is True, "去重后仍可核对")

    # --- 缺失 total：用 Σ 加权兜底，不编数 ---
    no_total = [course("2001", "缺总分的课", None,
                       [item("视频", 50, 80, 10), item("作业", 50, 60, 4)])]
    st3 = G.build(no_total, {})
    c3 = st3["platforms"][0]["courses"][0] if st3["platforms"][0]["courses"] else None
    if not c3:
        c3 = next(c for p in st3["platforms"] for c in p["courses"])
    ck(c3["total"] == c3["weighted_sum"], "缺总分时用 Σ 加权兜底")
    ck(c3["diff"] == 0, "兜底后差额为 0")
    ck(st3["audit"]["total_diff_courses"] == [], "不误报口径差")

    # --- 公式校验不参与合计 ---
    odd = [course("3001", "页面加权不等于公式", 12.0,
                  [item("讨论", 10, 50, 5, weighted=9.99)])]
    st4 = G.build(odd, {})
    c4 = next(c for p in st4["platforms"] for c in p["courses"])
    ck(c4["items"][0]["weighted"] == 9.99, "主口径用页面加权值")
    ck(c4["items"][0]["weighted_calc"] == 5.0, "公式值只作校验")
    ck(st4["audit"]["formula_diff_items"] == 1, "差异项被记下")
    ck(c4["weighted_sum"] == 9.99, "合计不被公式值改写")
    ck(st4["audit"]["total_diff_courses"] and
       st4["audit"]["total_diff_courses"][0]["diff"] == 2.01, "总分与 Σ加权 差额如实报出")

    # --- 空数据：平台桶不能消失 ---
    st5 = G.build([], {})
    ck(len(st5["platforms"]) == 4, "没成绩也列出四个平台")
    ck(st5["totals"]["course_count"] == 0 and st5["totals"]["total_avg"] == 0,
       "空数据合计为 0，不除零")
    ck(st5["audit"]["coverage_ok"] is True, "空数据核对通过")
    ck(all(p["course_count"] == 0 for p in st5["platforms"]), "每个平台课程数为 0")

    # --- 快照往返 ---
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "grades_snapshot.json")
        ck(G.snapshot_load(p) is None, "快照不存在返回 None")
        d = G.snapshot_save(rows, path=p, cached_at="2026-11-13 21:00:00")
        ck(d["cached_at"] == "2026-11-13 21:00:00", "快照记住读取时间")
        back = G.snapshot_load(p)
        ck(back and len(back["courses"]) == 3, "快照读回 3 门课")
        ck(back["courses"] == rows, "快照逐字段无损")
        ck(json.loads(open(p, encoding="utf-8").read())["courses"] == rows,
           "磁盘内容也是原始数据")
        st6 = G.build(back["courses"], tasks, cached_at=back["cached_at"])
        ck(st6["totals"] == st["totals"], "从快照重建的统计与直读一致")

    # --- 人工映射覆盖 ---
    st7 = G.build(rows, tasks, overrides={"1001": "优课"})
    b7 = {p["key"]: p for p in st7["platforms"]}
    ck(b7["uooc"]["course_count"] == 3 and b7["chaoxing"]["course_count"] == 0,
       "人工指定把 1001 挪到优课")
    ck(st7["totals"]["course_count"] == 3, "挪平台不丢课")
    ck(st7["totals"] == st["totals"], "挪平台不改分数口径")

    # --- 读空的课不进统计、不污染小计（2026-11-14 审计补）---
    bad = course("9999", "页面没加载完的课", 0.0, [])
    bad["read_empty"] = True
    st8 = G.build(rows + [bad], tasks)
    ck(st8["totals"]["course_count"] == 3, "read_empty 的课不计入课程数")
    ck(st8["totals"]["total_sum"] == st["totals"]["total_sum"],
       "read_empty 的假 0 分不进合计")
    ck(st8["audit"]["read_empty_courses"] == 1, "audit 里留痕读空课数")
    ck(not any(c["course_id"] == "9999" for p in st8["platforms"]
               for c in p["courses"]), "read_empty 的课不出现在课程明细")

    print("test_grades_stat: %d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
