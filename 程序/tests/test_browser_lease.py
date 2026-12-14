#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BrowserLease 统一浏览器租约锁与 serve.py 跨路由互斥单测（纯 mock，不碰真浏览器）。"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import browser_lease
import discuss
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


def test_hold_pause_resume():
    lease = browser_lease.BrowserLease()
    calls = {"pause": 0, "resume": 0}

    def pause_running():
        calls["pause"] += 1
        return "running"

    def resume():
        calls["resume"] += 1
        return True

    with Patches(discuss, pause_driver=pause_running, resume_control=resume):
        with lease.hold("grades") as h:
            ck("hold 期间 status 标记忙碌",
               lease.is_busy() and lease.status()["holder"] == "grades" and h.driver_prev == "running",
               lease.status())
    ck("hold 正常退出后恢复驱动并释放租约",
       (not lease.is_busy()) and calls == {"pause": 1, "resume": 1}, calls)

    # 原本 paused 时退出绝不误恢复
    calls2 = {"pause": 0, "resume": 0}
    with Patches(discuss,
                 pause_driver=lambda: calls2.__setitem__("pause", calls2["pause"] + 1) or "paused",
                 resume_control=lambda: calls2.__setitem__("resume", calls2["resume"] + 1)):
        with lease.hold("hw"):
            pass
    ck("原本 paused 时退出不恢复刷课",
       (not lease.is_busy()) and calls2 == {"pause": 1, "resume": 0}, calls2)

    # 调用方否决 resume（如 filled 态）
    calls3 = {"pause": 0, "resume": 0}
    with Patches(discuss,
                 pause_driver=lambda: calls3.__setitem__("pause", calls3["pause"] + 1) or "running",
                 resume_control=lambda: calls3.__setitem__("resume", calls3["resume"] + 1)):
        with lease.hold("grades") as h:
            h.resume = False
    ck("handle.resume=False 时不恢复刷课",
       (not lease.is_busy()) and calls3 == {"pause": 1, "resume": 0}, calls3)

    # 异常时仍恢复并释放租约
    calls4 = {"pause": 0, "resume": 0}
    raised = False
    with Patches(discuss,
                 pause_driver=lambda: calls4.__setitem__("pause", calls4["pause"] + 1) or "running",
                 resume_control=lambda: calls4.__setitem__("resume", calls4["resume"] + 1)):
        try:
            with lease.hold("academic"):
                raise RuntimeError("CDP 挂了")
        except RuntimeError:
            raised = True
    ck("异常时 finally 仍恢复驱动并释放租约",
       raised and (not lease.is_busy()) and calls4 == {"pause": 1, "resume": 1}, calls4)


def test_cross_route_exclusivity():
    lease = browser_lease.BrowserLease()
    got_busy = None
    with Patches(discuss, pause_driver=lambda: "paused", resume_control=lambda: True):
        with lease.hold("grades"):
            try:
                with lease.hold("hw"):
                    pass
            except browser_lease.LeaseBusyError as e:
                got_busy = (e.holder, e.msg)
    ck("grades 持有期间 hw 被 LeaseBusyError 拦截",
       got_busy is not None and got_busy[0] == "grades" and "成绩刷新" in got_busy[1],
       got_busy)

    # 错误 owner 无法误释放他人租约
    lease.try_acquire("grades")
    wrong_rel = lease.release("hw")
    still_busy = lease.is_busy()
    right_rel = lease.release("grades")
    ck("release(owner) 不允许误释放他人租约",
       (not wrong_rel) and still_busy and right_rel and (not lease.is_busy()),
       (wrong_rel, still_busy, right_rel))


def test_serve_cross_conflict():
    # 模拟 /grades/refresh 持有全局 LEASE 时，/discuss/topics 与 /discuss/run 均返回 409
    serve.LEASE.release()
    old_busy, old_fetching = serve._DISCUSS["busy"], serve._DISCUSS["fetching"]
    old_standby, old_stopped = serve.STANDBY["v"], serve.STOPPED["v"]
    serve._DISCUSS["busy"] = False
    serve._DISCUSS["fetching"] = False
    serve.STANDBY["v"] = False
    serve.STOPPED["v"] = False
    try:
        with Patches(discuss, pause_driver=lambda: "paused", resume_control=lambda: True), \
             Patches(discuss_targeted, fetch_course_topics=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不应进入抓取"))), \
             Patches(serve, _browser_port_up=lambda: True):
            with serve.LEASE.hold("grades"):
                code_t, obj_t = serve.discuss_topics_response("123")
                conflict_r = serve.discuss_run_conflict_response()
                # 后台进度扫描在租约忙碌时也不应启动线程
                uo = serve.uooc_progress_tick(force=False)
    finally:
        serve.LEASE.release()
        serve._DISCUSS["busy"] = old_busy
        serve._DISCUSS["fetching"] = old_fetching
        serve.STANDBY["v"] = old_standby
        serve.STOPPED["v"] = old_stopped
    ck("成绩刷新期间 /discuss/topics 返回 409",
       code_t == 409 and "成绩刷新" in obj_t.get("msg", ""), (code_t, obj_t))
    ck("成绩刷新期间 /discuss/run 冲突校验返回 409",
       conflict_r is not None and conflict_r[0] == 409 and "成绩刷新" in conflict_r[1].get("msg", ""),
       conflict_r)
    ck("租约忙碌期间优课自动进度扫描避让",
       "成绩刷新" in (uo.get("note") or "") and (not uo.get("scanning")), uo)


def test_stale_lease_reclaim():
    """租约不能永久占着：持有者死了/卡死要能被回收，活着的长任务不能被抢。"""
    # 1) 没心跳 + 超过 stale → 下一位可以拿到
    lease = browser_lease.BrowserLease(heartbeat_sec=0.05, stale_sec=0.2)
    lease.try_acquire("grades")
    time.sleep(0.3)
    got = False
    try:
        got = lease.try_acquire("hw")
    except browser_lease.LeaseBusyError:
        got = False
    ck("持有者没心跳且超时 → 租约被回收，别人能拿到", got and lease.status()["holder"] == "hw",
       lease.status())

    # 2) 有心跳 → 超过 stale 也不抢（正常长任务：12 门课读成绩/连轮发表）
    lease2 = browser_lease.BrowserLease(heartbeat_sec=0.05, stale_sec=0.2)
    lease2.try_acquire("grades")
    stop = lease2.start_heartbeat("grades")
    try:
        time.sleep(0.6)
        blocked = False
        try:
            lease2.try_acquire("hw")
        except browser_lease.LeaseBusyError:
            blocked = True
        ck("有心跳的长任务不会被误抢", blocked and lease2.status()["holder"] == "grades",
           lease2.status())
    finally:
        stop()
        lease2.release("grades")

    # 3) 持有线程已死（alive_fn=False）→ 心跳线程自己把租约释放掉
    lease3 = browser_lease.BrowserLease(heartbeat_sec=0.05, stale_sec=60)
    lease3.try_acquire("discuss_run")
    stop3 = lease3.start_heartbeat("discuss_run", alive_fn=lambda: False)
    try:
        time.sleep(0.3)
        ck("worker 线程已死 → 心跳线程自动释放租约（不用等 120 秒）",
           not lease3.is_busy(), lease3.status())
    finally:
        stop3()


def main():
    test_hold_pause_resume()
    test_cross_route_exclusivity()
    test_serve_cross_conflict()
    test_stale_lease_reclaim()
    print("\n".join(LINES))
    print("TOTAL %d  FAIL %d" % (len(LINES), FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
