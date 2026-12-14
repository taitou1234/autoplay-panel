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

    HEARTBEAT_SEC = 10.0     # 持有者多久敲一次心跳
    STALE_SEC = 120.0        # 多久没心跳就认为持有者已经死了（可回收）

    def __init__(self, heartbeat_sec=None, stale_sec=None):
        self._lock = threading.Lock()
        self._holder = ""
        self._since = 0.0
        self._beat = 0.0
        self._reclaimed = 0
        self._last_reclaimed = ""
        self.heartbeat_sec = float(heartbeat_sec or self.HEARTBEAT_SEC)
        self.stale_sec = float(stale_sec or self.STALE_SEC)

    def status(self):
        with self._lock:
            h = self._holder
            beat = self._beat
            return {
                "busy": bool(h),
                "holder": h,
                "label": LABELS.get(h, h),
                "since": self._since,
                "beat_age": (time.time() - beat) if h and beat else 0.0,
                "reclaimed": self._reclaimed,
            }

    def is_busy(self):
        with self._lock:
            return bool(self._holder)

    def _touch(self, owner):
        with self._lock:
            if self._holder == owner:
                self._beat = time.time()

    def _owner_dead(self, owner, alive_fn):
        """持有者还算活着吗：先看存活回调，再看有没有按时敲心跳。"""
        if alive_fn is not None:
            try:
                if not alive_fn():
                    return True
            except Exception:
                return True
        with self._lock:
            if self._holder != owner:
                return False
            age = time.time() - (self._beat or self._since or 0.0)
        return age > self.stale_sec

    def start_heartbeat(self, owner, alive_fn=None):
        """给持有者开一个心跳线程，返回 stop()。持有者卡死/线程退出时它自己停。

        只靠 finally 释放是不够的：worker 线程如果死在没走 finally 的路径上
        （或异常被解释器吞在这层之外），租约就永久占着，看板上所有
        「刷新成绩 / 刷新作业 / 拉话题 / 进度扫描」都会一直报「浏览器被占用」，
        只能重启看板。心跳停了，下一次 try_acquire 就会把它回收掉。
        """
        owner = str(owner or "unknown")
        stop_flag = threading.Event()

        def _loop():
            while not stop_flag.wait(self.heartbeat_sec):
                if self._owner_dead(owner, alive_fn):
                    if self.release(owner):
                        with self._lock:
                            self._reclaimed += 1
                    return
                self._touch(owner)

        t = threading.Thread(target=_loop, daemon=True, name="lease-beat-%s" % owner)
        t.start()
        self._touch(owner)

        def stop():
            stop_flag.set()

        return stop

    def try_acquire(self, owner):
        """非阻塞获取租约。成功返回 True；已被占用抛 LeaseBusyError。

        持有者超过 stale_sec 没心跳（线程已死/卡死）就回收后重试一次。
        """
        owner = str(owner or "unknown")
        with self._lock:
            if self._holder:
                if time.time() - (self._beat or self._since or 0.0) > self.stale_sec:
                    stale = self._holder
                    self._holder = owner
                    self._since = time.time()
                    self._beat = self._since
                    self._reclaimed += 1
                    # 回收过期的持有者，日志留给调用方（这里没有 logger）
                    self._last_reclaimed = stale
                    return True
                raise LeaseBusyError(self._holder)
            self._holder = owner
            self._since = time.time()
            self._beat = self._since
            return True

    def release(self, owner=None):
        """释放租约。传入 owner 时只释放匹配持有者，防止误释放他人租约。"""
        with self._lock:
            if owner is not None and self._holder != owner:
                return False
            self._holder = ""
            self._since = 0.0
            self._beat = 0.0
            return True

    @contextlib.contextmanager
    def hold(self, owner, *, pause_driver=True):
        """同步独占上下文：拿租约 →（可选）暂停驱动 → 执行 → 恢复驱动 → 放租约。"""
        self.try_acquire(owner)
        stop = self.start_heartbeat(owner)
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
                stop()
                self.release(owner)


LEASE = BrowserLease()
