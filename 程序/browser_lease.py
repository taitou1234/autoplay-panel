#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一浏览器租约锁（BrowserLease）：协调所有后台 CDP 任务与刷课驱动。

为什么必须统一收口：
  看板的 5 路后台任务（刷新成绩 / 刷新作业 / 课程总览 / 拉取讨论话题 / 讨论自动发表）
  以及后台进度扫描，都会连到同一个 Edge 调试端口（9222）开标签或导航。
  以前各路由各自调 discuss.pause_driver() / resume_control()，并发触发时会互相
  覆盖 prev 状态（后进来的看到 paused，先走完的提前恢复驱动抢走另一个任务的标签）。

设计原则（零外部依赖、无死锁、兼容现有测试）：
  1. 非阻塞租约：同一时刻只允许一个独占任务持有浏览器；冲突时立刻抛 LeaseBusyError，
     由 HTTP 路由返回 409 与中文提示，不排队卡死请求线程。
  2. 统一暂停/恢复：hold(owner, pause_driver=True) 在拿到租约后调一次 pause_driver()，
     退出时只在原本 running 且未被调用方否决（如 filled 态）时才 resume_control()。
  3. 支持跨线程异步任务：try_acquire(owner) + release(owner) 供后台 worker 使用。
"""
import contextlib
import threading
import time

LABELS = {
    "grades": "成绩刷新",
    "hw": "作业刷新",
    "academic": "课程总览刷新",
    "discuss_topics": "话题拉取",
    "discuss_run": "讨论任务",
    "progress": "课程进度扫描",
}


class LeaseBusyError(RuntimeError):
    """浏览器正被另一个独占任务占用。"""

    def __init__(self, holder, msg=""):
        self.holder = str(holder or "")
        self.label = LABELS.get(self.holder, self.holder or "其他任务")
        self.msg = msg or ("浏览器正被「%s」占用，请稍候再试" % self.label)
        super().__init__(self.msg)


class LeaseHandle:
    """租约句柄：允许调用方在退出前否决自动恢复（例如停在 filled 态）。"""

    def __init__(self, owner, driver_prev=""):
        self.owner = owner
        self.driver_prev = driver_prev
        self.resume = True


class BrowserLease:
    """进程内单例浏览器租约锁。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._holder = ""
        self._since = 0.0

    def status(self):
        with self._lock:
            h = self._holder
            return {
                "busy": bool(h),
                "holder": h,
                "label": LABELS.get(h, h),
                "since": self._since,
            }

    def is_busy(self):
        with self._lock:
            return bool(self._holder)

    def try_acquire(self, owner):
        """非阻塞获取租约。成功返回 True；已被占用抛 LeaseBusyError。"""
        owner = str(owner or "unknown")
        with self._lock:
            if self._holder:
                raise LeaseBusyError(self._holder)
            self._holder = owner
            self._since = time.time()
            return True

    def release(self, owner=None):
        """释放租约。传入 owner 时只释放匹配持有者，防止误释放他人租约。"""
        with self._lock:
            if owner is not None and self._holder != owner:
                return False
            self._holder = ""
            self._since = 0.0
            return True

    @contextlib.contextmanager
    def hold(self, owner, *, pause_driver=True):
        """同步独占上下文：拿租约 →（可选）暂停驱动 → 执行 → 恢复驱动 → 放租约。"""
        self.try_acquire(owner)
        prev = ""
        handle = LeaseHandle(owner=owner, driver_prev="")
        try:
            if pause_driver:
                import discuss
                prev = discuss.pause_driver()
                handle.driver_prev = prev
            yield handle
        finally:
            try:
                if pause_driver and prev == "running" and handle.resume:
                    import discuss
                    discuss.resume_control()
            finally:
                self.release(owner)


LEASE = BrowserLease()
