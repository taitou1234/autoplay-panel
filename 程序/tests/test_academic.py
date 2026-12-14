#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总层回归：优先级、缺失、冲突、旧数据、提示。跑：python3 -m unittest tests.test_academic"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import academic as A  # noqa: E402

# 固定成 2026-11-15，别随系统时钟飘；用 strptime 算，不手写时间戳
NOW = time.mktime(time.strptime("2026-11-15 23:00:00", "%Y-%m-%d %H:%M:%S"))


def tasks():
    return {"groups": [
        {"key": "default", "name": "当前课程", "platform": "优课", "tasks": []},
        {"key": "826159103", "name": "计算机网络 (2026秋季)", "platform": "优课",
         "tasks": [{"name": "1.1", "state": "done"}]},
        {"key": "265876361", "name": "基础生物化学", "platform": "学习通",
         "tasks": [{"name": "1.1", "state": "manual"}, {"name": "1.2", "state": "done"}]},
        {"key": "1206288713", "name": "Java语言程序设计", "platform": "",
         "tasks": []},
    ]}


def snapshot(at="2026-11-15 10:00:00"):
    return {"cached_at": at, "courses": [
        {"course_id": "826159103", "total": 58.89, "items": [{"name": "视频"}]},
        {"course_id": "1206288713", "total": 34.6, "items": []},
        {"course_id": "999", "read_empty": True},       # 读了但空，不算成绩
    ]}


def hw():
    return {"auto_at": "2026-11-15 10:00:00", "items": {
        "h1": {"name": "作业6", "course_id": "826159103", "due": "2026-12-05T12:00",
               "src": "auto"},
        "h2": {"name": "作业1", "course_id": "826159103", "due": "2026-11-01T12:00",
               "src": "manual"},
        "h3": {"name": "章节测验", "course_id": "265876361", "due": "", "src": "task"},
    }}


def base(**kw):
    d = {"tasks": tasks(), "grades_snapshot": snapshot(), "hw": hw(),
         "mail_fields": [], "mail_pending": [], "platform_courses": [],
         "overrides": {}, "browser": {"browser": True}, "browser_errors": [],
         "now": NOW}
    d.update(kw)
    return A.build(**d)


def course(r, cid):
    return next(c for c in r["courses"] if c["course_id"] == cid)


class TestPriority(unittest.TestCase):

    def test_platform_grade_beats_mail_and_conflict_is_visible(self):
        mail = [{"kind": "score", "value": 70.0, "course_id": "826159103",
                 "confidence": "high", "mail_at": "2026-11-15 12:00:00"}]
        r = base(mail_fields=mail)
        g = course(r, "826159103")["grade"]
        self.assertEqual(g["value"], 58.89, "平台成绩页优先，邮件不能覆盖")
        self.assertEqual(g["mail_value"], 70.0)
        self.assertTrue(g.get("conflict"))
        self.assertTrue(any(i["code"] == "grade_conflict" for i in course(r, "826159103")["issues"]))

    def test_mail_fills_grade_only_when_platform_has_none(self):
        mail = [{"kind": "score", "value": 81.0, "course_id": "265876361",
                 "confidence": "high", "mail_at": "2026-11-15 12:00:00"}]
        r = base(mail_fields=mail)
        g = course(r, "265876361")["grade"]
        self.assertEqual(g["value"], 81.0)
        self.assertEqual(g["src"], "mail")
        self.assertFalse(g.get("conflict"))

    def test_manual_deadline_beats_auto(self):
        r = base()
        d = course(r, "826159103")["deadline"]
        self.assertEqual(d["src"], "hw")
        # h1(12-05 auto) 与 h2(11-01 manual) 都在，取最近一条（已过期的 manual 排后）
        self.assertEqual(d["value"], "2026-12-05T12:00")

    def test_all_overdue_reports_latest_and_flags(self):
        """全都过期时：报「最近过的那条」并明确标过期，不能当成还来得及。"""
        later = time.mktime(time.strptime("2027-01-10 12:00:00", "%Y-%m-%d %H:%M:%S"))
        r = base(now=later)
        c = course(r, "826159103")
        d = c["deadline"]
        self.assertTrue(d.get("overdue"), d)
        self.assertEqual(d["value"], "2026-12-05T12:00", "应取最近过期的一条，不是最早那条")
        self.assertTrue(any(i["code"] == "hw_overdue" for i in c["issues"]), c["issues"])

    def test_override_beats_everything(self):
        r = base(overrides={"826159103:grade": "99", "826159103:due": "2026-12-31T20:00"})
        c = course(r, "826159103")
        self.assertEqual(c["grade"]["value"], 99.0)
        self.assertEqual(c["grade"]["src"], "override")
        self.assertEqual(c["deadline"]["value"], "2026-12-31T20:00")

    def test_empty_read_is_not_zero(self):
        r = base()
        self.assertEqual(len(r["courses"]), 3, "read_empty 的 999 不该变成一门 0 分课")


class TestMissing(unittest.TestCase):

    def test_unsupported_platform_is_not_zero(self):
        r = base()
        g = course(r, "265876361")["grade"]
        self.assertEqual(g["state"], "unsupported")
        self.assertIsNone(g["value"])
        self.assertIn("不是 0 分", g["msg"])

    def test_missing_deadline_has_action(self):
        r = base()
        d = course(r, "265876361")["deadline"]
        self.assertEqual(d["state"], "missing")
        self.assertIsNone(d["value"])
        self.assertTrue(d["action"])
        self.assertGreater(d["pending_tasks"], 0, "章节测验数量要带上")

    def test_stale_grade_kept_but_flagged(self):
        r = base(grades_snapshot=snapshot("2026-10-01 10:00:00"))
        g = course(r, "826159103")["grade"]
        self.assertEqual(g["state"], "stale")
        self.assertEqual(g["value"], 58.89, "旧数据不能删，但要提示重抓")
        self.assertTrue(g["action"])

    def test_notices_have_msg_and_action(self):
        r = base(browser={"browser": False})
        for n in r["notices"]:
            if n["level"] != "ok":
                self.assertTrue(n["msg"] and n["action"])
        self.assertTrue(any(n["code"] == "browser_off" for n in r["notices"]))

    def test_pending_mail_not_in_summary(self):
        r = base(mail_pending=[{"kind": "score", "value": 100}])
        self.assertEqual(course(r, "265876361")["grade"]["state"], "unsupported")
        self.assertTrue(any(n["code"] == "mail_pending" for n in r["notices"]))

    def test_unassigned_mail_field(self):
        mail = [{"kind": "score", "value": 88, "course_id": "",
                 "mail_subject": "某门没扫到的课", "raw": "", "id": "f01"}]
        r = base(mail_fields=mail)
        self.assertEqual(len(r["unassigned"]), 1)
        self.assertTrue(r["unassigned"][0]["action"])


class TestPolicy(unittest.TestCase):

    def test_policy_declared(self):
        r = base()
        p = r["policy"]
        self.assertEqual(len(p["priority"]["grade"]), 4)
        self.assertIn("不填 0 分", " ".join(p["missing"]))
        self.assertEqual(set(p["notice"]), {"ok", "warn", "err"})

    def test_platform_caps(self):
        r = base()
        chx = next(p for p in r["platforms"] if p["key"] == "chaoxing")
        self.assertFalse(chx["grade_page"])
        self.assertFalse(chx["verified"], "学习通成绩页没实测，不能标成已验证")
        uooc = next(p for p in r["platforms"] if p["key"] == "uooc")
        self.assertTrue(uooc["grade_page"] and uooc["verified"])

    def test_totals_consistent(self):
        r = base()
        t = r["totals"]
        self.assertEqual(t["courses"], t["with_grade"] + t["without_grade"])
        self.assertEqual(t["courses"], t["with_deadline"] + t["without_deadline"])


if __name__ == "__main__":
    unittest.main()
