#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""作业抓取（hw.fetch_course）轮询路径验证：不连浏览器，用假 CDP 连接。

覆盖：
  · 表格有行就走（不再固定 sleep 0.7 秒）
  · 行晚一轮出现会继续等
  · 空表等到上限就返回空列表
  · 标签页列表先查再睡（原来先睡 0.4 秒）
  · 未登录页给出「登录失效」并关掉后台标签页
"""
import json
import os
import sys
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import hw  # noqa: E402


class _FakeWS:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _FakeConn:
    def __init__(self, kind, state):
        self.kind = kind
        self.state = state
        self.ws = _FakeWS()

    def call(self, method, params=None, timeout=None):
        st = self.state
        if self.kind == "browser":
            if method == "Target.createTarget":
                return {"targetId": "T1"}
            if method == "Target.closeTarget":
                st["closed_target"] = (params or {}).get("targetId")
                return {}
            raise AssertionError(method)
        if method == "Runtime.evaluate":
            expr = (params or {}).get("expression")
            if expr == hw.READY_JS:
                st["ready_calls"] += 1
                return {"result": {"value": st.get("ready", True)}}
            if expr == hw.ROWS_JS:
                st["rows_calls"] += 1
                seq = st.get("rows_seq", "[]")
                if isinstance(seq, list):
                    val = seq.pop(0) if seq else "[]"
                else:
                    val = seq
                return {"result": {"value": val}}
            if expr == "document.title":
                return {"result": {"value": st.get("title", "")}}
            if expr == "location.href":
                return {"result": {"value": st.get("href", "")}}
            return {"result": {"value": None}}
        raise AssertionError(method)


def _make_fake_cdp(state):
    m = types.ModuleType("cdp")
    m.version_info = lambda port: {"webSocketDebuggerUrl": "ws://browser"}

    def connect(url):
        return _FakeConn("page" if url == "ws://page" else "browser", state)

    def list_targets(port):
        state["list_calls"] += 1
        seq = state.get("targets")
        if isinstance(seq, list):
            return seq.pop(0) if seq else []
        return seq

    m.connect = connect
    m.list_targets = list_targets
    return m


def _run_fetch(state, wait=0.2):
    old = sys.modules.get("cdp")
    sys.modules["cdp"] = _make_fake_cdp(state)
    try:
        return hw.fetch_course(9222, "826159103", wait=wait)
    finally:
        if old is None:
            sys.modules.pop("cdp", None)
        else:
            sys.modules["cdp"] = old


class TestHwFetch(unittest.TestCase):
    def setUp(self):
        self._saved = (hw._TAB_WAIT, hw._TAB_POLL, hw._READY_POLL,
                       hw._READY_WAIT, hw._ROWS_WAIT, hw._ROWS_POLL)
        hw._TAB_WAIT = 1.0
        hw._TAB_POLL = 0.01
        hw._READY_POLL = 0.01
        hw._ROWS_WAIT = 0.15
        hw._ROWS_POLL = 0.01

    def tearDown(self):
        (hw._TAB_WAIT, hw._TAB_POLL, hw._READY_POLL,
         hw._READY_WAIT, hw._ROWS_WAIT, hw._ROWS_POLL) = self._saved

    def test_rows_ready_returns_without_fixed_wait(self):
        row = [{"name": "作业一", "start": "", "due": "2026-12-20 12:00:00",
                "status": "未提交", "score": ""}]
        state = {"ready_calls": 0, "rows_calls": 0, "list_calls": 0,
                 "ready": True, "rows_seq": json.dumps(row, ensure_ascii=False),
                 "targets": [[], [{"id": "T1", "webSocketDebuggerUrl": "ws://page"}]]}
        t0 = time.time()
        rows, err = _run_fetch(state)
        cost = time.time() - t0
        self.assertEqual(err, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "作业一")
        # 标签页列表先查再睡：第一次空、第二次查到 → 共 2 次
        self.assertEqual(state["list_calls"], 2)
        # 行一读就有 → 只读 1 次，且没有旧的固定 0.7 秒等待
        self.assertEqual(state["rows_calls"], 1)
        self.assertLess(cost, 0.5, "仍像以前那样固定等 0.7 秒：%.2fs" % cost)

    def test_rows_appear_later_keep_polling(self):
        row = [{"name": "作业二", "start": "", "due": "2026-12-21 12:00:00",
                "status": "未提交", "score": ""}]
        state = {"ready_calls": 0, "rows_calls": 0, "list_calls": 0,
                 "ready": True,
                 "rows_seq": ["[]", "[]", json.dumps(row, ensure_ascii=False)],
                 "targets": [[{"id": "T1", "webSocketDebuggerUrl": "ws://page"}]]}
        rows, err = _run_fetch(state)
        self.assertEqual(err, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(state["rows_calls"], 3)

    def test_empty_table_bounded(self):
        state = {"ready_calls": 0, "rows_calls": 0, "list_calls": 0,
                 "ready": True, "rows_seq": "[]",
                 "targets": [[{"id": "T1", "webSocketDebuggerUrl": "ws://page"}]]}
        t0 = time.time()
        rows, err = _run_fetch(state)
        cost = time.time() - t0
        self.assertEqual(err, "")
        self.assertEqual(rows, [])
        self.assertGreaterEqual(state["rows_calls"], 2)
        self.assertEqual(state["closed_target"], "T1")
        self.assertLess(cost, 0.8)

    def test_login_redirect_reports_and_closes_tab(self):
        state = {"ready_calls": 0, "rows_calls": 0, "list_calls": 0,
                 "ready": False, "rows_seq": "[]", "title": "登录",
                 "href": "https://www.uooc.net.cn/login",
                 "targets": [[{"id": "T1", "webSocketDebuggerUrl": "ws://page"}]]}
        rows, err = _run_fetch(state, wait=0.05)
        self.assertIsNone(rows)
        self.assertIn("登录失效", err)
        self.assertEqual(state["closed_target"], "T1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
