#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""邮件解析回归：字段规则、置信度、存取。跑：python3 -m unittest tests.test_mailparse"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mailparse as M  # noqa: E402

KNOWN = [
    {"name": "计算机网络 (2026秋季-湖工公选课) (业余学习，不提供学分)",
     "course_id": "826159103", "platform": "uooc"},
    {"name": "基础生物化学", "course_id": "265876361", "platform": "chaoxing"},
    {"name": "环境化学 (2026年秋季学期)", "course_id": "1249260683", "platform": "uooc"},
]

EML = ("From: 教务 <n@edu.cn>\n"
       "Subject: 【计算机网络】作业成绩与提交截止提醒\n"
       "Date: Sun, 15 Nov 2026 10:00:00 +0800\n\n"
       "《计算机网络 (2026秋季-湖工公选课)》课程：计算机网络\n"
       "本次作业成绩：95.5 分。\n"
       "下次作业提交截止时间：2026-12-05 12:00，请按时完成。")


def kinds(r):
    return [f for f in r["fields"]]


def one(r, kind):
    return [f for f in r["fields"] if f["kind"] == kind]


class TestParse(unittest.TestCase):

    def test_eml_three_fields_and_course_match(self):
        r = M.parse_message(EML, known_courses=KNOWN)
        self.assertEqual(r["kind"], "eml")
        self.assertEqual(r["missing"], [])
        c = one(r, "course")
        self.assertEqual(len(c), 1, "《》和【】同一门课不能出两条")
        self.assertEqual(c[0]["course_id"], "826159103")
        self.assertEqual(c[0]["confidence"], "high")
        self.assertEqual(one(r, "score")[0]["value"], 95.5)
        self.assertEqual(one(r, "score")[0]["confidence"], "high")
        self.assertEqual(one(r, "due")[0]["value"], "2026-12-05T12:00")
        self.assertEqual(one(r, "due")[0]["precision"], "minute")

    def test_date_not_taken_as_score(self):
        raw = ("Subject: 成绩单\nDate: Sun, 15 Nov 2026 10:00:00 +0800\n\n"
               "课程：计算机网络\n成绩：2026-12-05 之后的作业，本次得分 0 分")
        r = M.parse_message(raw, known_courses=KNOWN)
        scores = one(r, "score")
        self.assertEqual(len(scores), 1, "日期里的数字和跨句的数字都不能另算一条成绩")
        self.assertEqual(scores[0]["value"], 0.0)

    def test_day_only_no_fake_time(self):
        raw = ("Subject: 课程通知\nDate: Sun, 15 Nov 2026 10:00:00 +0800\n\n"
               "《环境化学》截止日期：2026年12月20日，请按时提交。")
        d = one(M.parse_message(raw, known_courses=KNOWN), "due")[0]
        self.assertEqual(d["value"], "2026-12-20")
        self.assertEqual(d["precision"], "day")
        self.assertNotIn("23:59", d["value"])
        self.assertEqual(d["confidence"], "medium")

    def test_missing_year_is_low_and_empty(self):
        r = M.parse_message("《基础生物化学》作业截止时间：12月5日 18:00\n成绩为 88 分",
                            known_courses=KNOWN)
        d = one(r, "due")[0]
        self.assertEqual(d["confidence"], "low")
        self.assertEqual(d["value"], "")

    def test_missing_fields_reported(self):
        r = M.parse_message("《中华民族共同体概论》请查收课程通知", known_courses=KNOWN)
        self.assertIn("没找到成绩", r["missing"])
        self.assertIn("没找到截止时间", r["missing"])

    def test_platform_guess_from_sender(self):
        raw = ("From: 学习通 <n@chaoxing.com>\nSubject: 作业提醒\n"
               "Date: Sun, 15 Nov 2026 10:00:00 +0800\n\n《基础生物化学》成绩：77 分")
        r = M.parse_message(raw, known_courses=KNOWN)
        self.assertEqual(r["platform_guess"], "chaoxing")
        self.assertEqual(one(r, "platform")[0]["confidence"], "high")

    def test_platform_inferred_from_course_is_medium(self):
        r = M.parse_message(EML, known_courses=KNOWN)
        p = one(r, "platform")
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["confidence"], "medium")
        self.assertEqual(p[0]["value"], "uooc")

    def test_rules_and_scope_declared(self):
        self.assertEqual(len(M.RULES), 4)
        self.assertFalse(M.SCOPE["auto_receive"], "邮箱没开通，不能谎称自动收信")


class TestStore(unittest.TestCase):

    def setUp(self):
        self.p = os.path.join(tempfile.mkdtemp(), "mail_items.json")

    def test_add_dedup_confirm_reject_drop(self):
        r = M.parse_message(EML, known_courses=KNOWN)
        r["raw_text"] = EML
        a = M.add(r, self.p)
        self.assertTrue(a["ok"] and not a["duplicate"])
        self.assertTrue(M.add(r, self.p)["duplicate"], "同一封不能重复入库")
        fs = r["fields"]
        score = next(f for f in fs if f["kind"] == "score")
        course = next(f for f in fs if f["kind"] == "course")
        self.assertFalse(M.confirmed_fields(self.p), "默认全是 pending，不进汇总")
        M.set_state(a["id"], score["id"], "confirmed", self.p)
        M.set_state(a["id"], course["id"], "rejected", self.p)
        cf = M.confirmed_fields(self.p)
        self.assertEqual(len(cf), 1)
        self.assertEqual(cf[0]["value"], 95.5)
        self.assertEqual(len(M.pending_fields(self.p)), len(fs) - 2)
        self.assertTrue(M.drop(a["id"], self.p)["ok"])
        self.assertEqual(M.collect(self.p)["mails"], [])

    def test_bad_state_rejected(self):
        with self.assertRaises(ValueError):
            M.set_state("x", "y", "whatever", self.p)


if __name__ == "__main__":
    unittest.main()
