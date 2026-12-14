#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""驱动层离线回归：不需要浏览器，用假 CDP 验纯逻辑。

目前覆盖：
  · frame 树一轮只取一次（check_alert / check_broken 共用）
  · 9010 拦截仍能只看子 frame URL 就认出来（不能因为合并取树而漏报）
  · 内容区 404 仍能认出来

用法：python3 tests/test_driver.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import driver  # noqa: E402
from platforms.chaoxing import ChaoxingAdapter  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


class FakeCDP(object):
    """只回答两种方法：Page.getFrameTree 给假树，Runtime.evaluate 一律 null。"""

    def __init__(self, tree, eval_value=None):
        self.calls = []
        self.tree = tree
        self.eval_value = eval_value

    def call(self, method, params=None, timeout=25):
        self.calls.append(method)
        if method == "Page.getFrameTree":
            return {"frameTree": self.tree}
        if method == "Page.enable":
            return {}
        if method == "Runtime.evaluate":
            return {"result": {"value": self.eval_value}}
        return {}

    def count(self, method):
        return sum(1 for c in self.calls if c == method)


def node(fid, url, children=None):
    return {"frame": {"id": fid, "url": url}, "childFrames": children or []}


MAIN = "https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=123"
ALERT = "https://mooc1.chaoxing.com/antispiderShowVerify.ac?x=1"
BROKEN = "https://mooc1.chaoxing.com/visit/courses/list?x=1"


def main():
    driver._bind_adapter(ChaoxingAdapter())
    check("适配器已绑定(ALERT_JS 不是 null)", driver.ALERT_JS not in (None, "", "null"))

    # ---- 1) 9010：只看子 frame URL 就认出来，且复用传入的 frame 树 ----
    tree = node("A", MAIN, [node("B", ALERT)])
    cdp = FakeCDP(tree)
    frames = driver._all_frames(cdp)
    n_before = cdp.count("Page.getFrameTree")
    al = driver.check_alert(cdp, None, frames)
    check("9010 仍能被识别", isinstance(al, dict) and al.get("code") == "9010", al)
    check("check_alert 复用传入的 frame 树(没再取树)",
          cdp.count("Page.getFrameTree") == n_before, cdp.count("Page.getFrameTree"))

    # ---- 2) 404 同样复用 ----
    tree2 = node("A", MAIN, [node("B", BROKEN)])
    cdp2 = FakeCDP(tree2)
    frames2 = driver._all_frames(cdp2)
    n2 = cdp2.count("Page.getFrameTree")
    bk = driver.check_broken(cdp2, frames2)
    check("内容区 404 仍能被识别", bk == BROKEN, bk)
    check("check_broken 复用传入的 frame 树", cdp2.count("Page.getFrameTree") == n2)

    # ---- 3) 正常页面不误报 ----
    tree3 = node("A", MAIN, [node("B", "https://mooc1.chaoxing.com/knowledge/cards?x=1")])
    cdp3 = FakeCDP(tree3)
    frames3 = driver._all_frames(cdp3)
    check("正常页面不报 9010", driver.check_alert(cdp3, None, frames3) is None)
    check("正常页面不报 404", driver.check_broken(cdp3, frames3) is None)

    # ---- 4) 不传 frames 时仍能自己取（旧调用方式兼容）----
    cdp4 = FakeCDP(node("A", MAIN, [node("B", ALERT)]))
    al4 = driver.check_alert(cdp4)
    check("不传 frames 也能工作(向后兼容)", isinstance(al4, dict) and al4.get("code") == "9010")

    # ---- 5) 状态文件瘦身：任务清单不再进 status.json ----
    # 全部写盘都指向临时目录，绝不碰正在跑的真身文件
    import json
    import tempfile
    import time
    tmp = tempfile.mkdtemp(prefix="drvtest-")
    driver.STATUS_PATH = os.path.join(tmp, "status.json")
    driver.TASKS_PATH = os.path.join(tmp, "tasks.json")
    driver.PERSIST_PATH = os.path.join(tmp, "progress.json")

    secs = [{"n": "1.%d 小节名称测试" % i, "done": i % 3 == 0} for i in range(538)]
    mem = {"current": "1.1 小节名称测试", "current_done": False, "sections": secs}
    driver._LOOP["memory"] = mem
    driver._LOOP["tasks"] = [{"name": s["n"], "state": "done"} for s in secs]
    driver._LOOP["task_groups"] = [{"key": "x", "tasks": [{"name": s["n"]} for s in secs]}]
    driver.write_status()
    with open(driver.STATUS_PATH, encoding="utf-8") as f:
        st = json.load(f)
    size = os.path.getsize(driver.STATUS_PATH)
    check("status.json 不再带 tasks", "tasks" not in st)
    check("status.json 不再带 task_groups", "task_groups" not in st)
    check("status.json 仍带 memory(看板小节口径要用)", isinstance(st.get("memory"), dict))
    check("status.json 体积明显变小", size < 40 * 1024, "%d bytes" % size)

    # ---- 6) 任务表 / 进度文件：内容没变就不重写 ----
    driver.write_tasks(mem, {}, "123456", "学习通")
    m1 = os.stat(driver.TASKS_PATH).st_mtime_ns
    time.sleep(0.02)
    driver.write_tasks(mem, {}, "123456", "学习通")     # 同内容
    m2 = os.stat(driver.TASKS_PATH).st_mtime_ns
    check("任务表同内容不重写", m1 == m2, "%s/%s" % (m1, m2))
    mem2 = json.loads(json.dumps(mem))
    mem2["sections"][0]["done"] = not mem2["sections"][0]["done"]
    driver.write_tasks(mem2, {}, "123456", "学习通")     # 内容变了
    m3 = os.stat(driver.TASKS_PATH).st_mtime_ns
    check("任务表内容变了会重写", m3 != m2, "%s/%s" % (m3, m2))

    driver.save_memory("123456", "#/123456/1", "1.1 小节名称测试", mem, {})
    p1 = os.stat(driver.PERSIST_PATH).st_mtime_ns
    time.sleep(0.02)
    driver.save_memory("123456", "#/123456/1", "1.1 小节名称测试", mem, {})
    p2 = os.stat(driver.PERSIST_PATH).st_mtime_ns
    check("进度文件同内容不重写", p1 == p2, "%s/%s" % (p1, p2))
    driver.save_memory("123456", "#/123456/2", "1.2 小节名称测试", mem, {})
    p3 = os.stat(driver.PERSIST_PATH).st_mtime_ns
    check("进度文件换小节会重写", p3 != p2, "%s/%s" % (p3, p2))

    # ---- 6.2) 写盘失败时不能记签名：否则同内容永远不再重试 ----
    # 现场：Windows 杀软/索引短暂占用目标文件 → replace 失败 → 进度停在旧内容。
    _real_replace = driver.sysplat.replace_retry
    def _boom(src, dst):
        raise OSError("目标文件被占用(测试模拟)")
    driver.sysplat.replace_retry = _boom
    try:
        mem3 = json.loads(json.dumps(mem))
        mem3["sections"][1]["done"] = not mem3["sections"][1]["done"]
        driver.write_tasks(mem3, {}, "123456", "学习通")      # 这次写盘会失败
        driver.save_memory("123456", "#/123456/3", "1.3 小节名称测试", mem3, {})
    finally:
        driver.sysplat.replace_retry = _real_replace
    t_fail = os.stat(driver.TASKS_PATH).st_mtime_ns
    time.sleep(0.02)
    driver.write_tasks(mem3, {}, "123456", "学习通")          # 同样的内容，必须再写一次
    t_retry = os.stat(driver.TASKS_PATH).st_mtime_ns
    check("任务表写盘失败后同内容仍会重试", t_retry != t_fail, "%s/%s" % (t_retry, t_fail))
    p_fail = os.stat(driver.PERSIST_PATH).st_mtime_ns
    time.sleep(0.02)
    driver.save_memory("123456", "#/123456/3", "1.3 小节名称测试", mem3, {})
    p_retry = os.stat(driver.PERSIST_PATH).st_mtime_ns
    check("进度文件写盘失败后同内容仍会重试", p_retry != p_fail, "%s/%s" % (p_retry, p_fail))

    # ---- 6.5) 开场自动续接：只做一次、看页面目录、你一动就收手 ----
    class ResumeCDP(object):
        def __init__(self, act_age=1e9, coord=None):
            self.act_age = act_age
            self.coord = coord
            self.calls = []

        def call(self, method, params=None, timeout=25):
            e = (params or {}).get("expression", "")
            self.calls.append(e[:24])
            if "__AP_HOOK" in e:                       # PROBE_JS：问"你多久前动过"
                act = 0
                if self.act_age < 900:
                    act = int((time.time() - self.act_age) * 1000)
                return {"result": {"value": json.dumps({"vis": "visible", "act": act})}}
            return {"result": {"value": self.coord}}

    clicked = []
    real_click = driver.click
    driver.click = lambda c, x, y: clicked.append((x, y))
    try:
        # A 当前节没刷完 → 就地继续，不点任何东西
        driver._RESUME.update({"done": False, "since": 0.0})
        driver._LOOP["memory"] = {"current": "1.1 绪论", "current_done": False,
                                  "sections": []}
        clicked.clear()
        driver.resume_once(ResumeCDP(), {"paused": False})
        check("当前节未完成 → 不点、就地继续",
              driver._RESUME["done"] is True and not clicked, clicked)

        # B 当前节已完成 → 往前点一格
        driver._RESUME.update({"done": False, "since": 0.0})
        driver._LOOP["memory"] = {"current": "1.1 绪论", "current_done": True,
                                  "sections": []}
        clicked.clear()
        driver._LOOP.pop("advance_ts", None)
        driver.resume_once(ResumeCDP(coord={"x": 12.5, "y": 33.5}), {"paused": False})
        check("当前节已完成 → 往前点一格", clicked == [(12.5, 33.5)], clicked)
        check("续接后算了下一个动作的时间",
              (driver._LOOP.get("advance_ts") or 0) > 0)

        # C 你正在动这个页面 → 立刻收手
        driver._RESUME.update({"done": False, "since": 0.0})
        driver._LOOP["memory"] = {"current": "1.1 绪论", "current_done": True,
                                  "sections": []}
        clicked.clear()
        driver.resume_once(ResumeCDP(act_age=3, coord={"x": 1, "y": 1}), {"paused": False})
        check("检测到你在操作 → 放弃自动续接",
              driver._RESUME["done"] is True and not clicked, clicked)

        # D 等不到视频/目录 → 90 秒后放弃，不会几分钟后突然跳一下
        driver._RESUME.update({"done": False, "since": 0.0})
        driver._LOOP["memory"] = {"current": "", "current_done": False, "sections": []}
        driver._RESUME["since"] = time.time() - 91
        driver.resume_once(ResumeCDP(), None)
        check("90 秒等不到页面 → 放弃", driver._RESUME["done"] is True)
    finally:
        driver.click = real_click
        driver._RESUME.update({"done": True, "since": 0.0})

    # ---- 7) 暂停状态在复活后要继承（用户亲手启动则不继承）----
    ctl = os.path.join(tmp, "control.json")
    driver.CONTROL_PATH = ctl

    def write_ctl(cmd, desired):
        with open(ctl, "w", encoding="utf-8") as f:
            json.dump({"cmd": cmd, "ts": time.time(), "desired": desired}, f)

    def prime(with_resume_env):
        driver._CTL["paused"] = False
        driver._CTL["reason"] = ""
        driver._CTL["seen"] = 0
        if with_resume_env:
            os.environ["AUTOPLAY_RESUME_KEY"] = "chaoxing"
        else:
            os.environ.pop("AUTOPLAY_RESUME_KEY", None)
        driver.prime_control()
        return driver._CTL["paused"]

    write_ctl("pause", "paused")
    check("复活时继承暂停", prime(True) is True)
    check("用户亲手启动不继承暂停", prime(False) is False)
    write_ctl("resume", "running")
    check("复活时继承继续", prime(True) is False)
    os.environ.pop("AUTOPLAY_RESUME_KEY", None)

    # ---- 9) 倍速下发：注册到新文档 + 当场求值 + 换档时先删旧注册 ----
    class RateCDP(object):
        def __init__(self):
            self.calls = []
            self.n = 0

        def call(self, method, params=None, timeout=25):
            self.calls.append((method, dict(params or {})))
            if method == "Page.addScriptToEvaluateOnNewDocument":
                self.n += 1
                return {"identifier": "sid-%d" % self.n}
            return {}

    rc = RateCDP()
    driver._LOOP.pop("_rate_pushed", None)
    driver._LOOP.pop("_rate_script_id", None)
    driver.push_rate_env(rc, {11: {}, 12: {}}, 1.5)
    adds = [p for m, p in rc.calls if m == "Page.addScriptToEvaluateOnNewDocument"]
    evals = [p for m, p in rc.calls if m == "Runtime.evaluate"]
    check("注册了『新文档』脚本且带 1.5", len(adds) == 1 and "1.5" in adds[0]["source"], adds)
    check("当场对主世界+2 个子世界求值", len(evals) == 3, len(evals))
    check("求值带上了 contextId", sum(1 for p in evals if p.get("contextId")) == 2)
    check("记住已下发的倍速", driver._LOOP.get("_rate_pushed") == 1.5, driver._LOOP.get("_rate_pushed"))

    rc2 = RateCDP()
    driver.push_rate_env(rc2, {}, 1.0)
    removes = [p for m, p in rc2.calls if m == "Page.removeScriptToEvaluateOnNewDocument"]
    if removes:
        print("PASS  换倍速时先删旧注册  -> %s" % (removes[0].get("identifier"),))
        PASS.append("换倍速时先删旧注册")
    else:
        FAIL.append("换倍速时先删旧注册")
        print("FAIL  换倍速时先删旧注册")
    driver._LOOP.pop("_rate_pushed", None)
    driver._LOOP.pop("_rate_script_id", None)

    # ---- 7.5) 开机挑页：真课页永远优先；同档内才看“上次刷它/点过它” ----
    real_tabs, real_vis = driver._page_tabs, driver.tab_visible
    real_status = driver.STATUS_PATH
    try:
        driver.STATUS_PATH = os.path.join(tmp, "status_empty.json")
        driver.tab_visible = lambda t: False
        # 上次刷的是优课，但那页不是课页（联赛/活动页）；学习通开着真课页。
        driver._page_tabs = lambda: [
            {"id": "a", "url": "https://www.uooc.net.cn/league/union",
             "webSocketDebuggerUrl": "ws://x/a"},
            {"id": "b", "url": "https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=1",
             "webSocketDebuggerUrl": "ws://x/b"},
        ]
        os.environ.pop("AUTOPLAY_LAUNCH_KEY", None)
        os.environ["AUTOPLAY_RESTORE_KEY"] = "uooc"
        t = driver.first_target()
        check("真课页优先于'上次刷的那家'的非课页", (t or {}).get("id") == "b", (t or {}).get("id"))
        # 学习通新版课程门户（mooc2-ans/mycourse/stu）没有视频也没有目录，不算课页
        driver._page_tabs = lambda: [
            {"id": "a", "url": "https://www.uooc.net.cn/home/learn/index#/1/2/3/4/5/subsection",
             "webSocketDebuggerUrl": "ws://x/a"},
            {"id": "b", "url": "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu?courseid=1",
             "webSocketDebuggerUrl": "ws://x/b"},
        ]
        t3 = driver.first_target()
        check("课程门户压不过另一家的真课页", (t3 or {}).get("id") == "a", (t3 or {}).get("id"))
        check("门户页不再算课页",
              not driver.get_by_key("chaoxing").is_brush(
                  "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu?courseid=1"))
        # 两家都是真课页：恢复标记仍然优先
        driver._page_tabs = lambda: [
            {"id": "a", "url": "https://www.uooc.net.cn/home/learn/index#/1/2/3/4/5/subsection",
             "webSocketDebuggerUrl": "ws://x/a"},
            {"id": "b", "url": "https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=1",
             "webSocketDebuggerUrl": "ws://x/b"},
        ]
        os.environ["AUTOPLAY_RESTORE_KEY"] = "uooc"
        t2 = driver.first_target()
        check("同档内恢复标记仍然优先", (t2 or {}).get("id") == "a", (t2 or {}).get("id"))
        os.environ.pop("AUTOPLAY_RESTORE_KEY", None)
        os.environ["AUTOPLAY_LAUNCH_KEY"] = "uooc"
        t4 = driver.first_target()
        check("同档内显式点过的平台仍然优先", (t4 or {}).get("id") == "a", (t4 or {}).get("id"))
        os.environ.pop("AUTOPLAY_LAUNCH_KEY", None)
    finally:
        driver._page_tabs, driver.tab_visible = real_tabs, real_vis
        driver.STATUS_PATH = real_status

    # ---- 8) 认出的课名要顺手补进 courses.json 名册（以前只有读没有写）----
    tmp2 = tempfile.mkdtemp(prefix="drvcourses-")
    old_here = driver.HERE
    driver.HERE = tmp2
    try:
        with open(os.path.join(tmp2, "courses.json"), "w", encoding="utf-8") as f:
            json.dump({"scanned": [{"courseid": "111", "name": "已有课",
                                    "teacher": "张老师", "clazzid": "9"}]}, f, ensure_ascii=False)

        driver.learn_course_name(FakeCDP({}, eval_value="生物化学 A"), "222")
        d = json.load(open(os.path.join(tmp2, "courses.json"), encoding="utf-8"))
        ids = {str(x.get("courseid")): x for x in d.get("scanned", [])}
        check("新课补进名册", "222" in ids and ids["222"]["name"] == "生物化学 A", list(ids))
        check("老条目的老师和班级没被冲掉",
              ids.get("111", {}).get("teacher") == "张老师" and ids["111"].get("clazzid") == "9",
              ids.get("111"))
        check("名册条数 = 2", len(d.get("scanned", [])) == 2, len(d.get("scanned", [])))

        # 同一个 courseid 再认一次：不许改已有名字、也不许加重复条目
        driver.learn_course_name(FakeCDP({}, eval_value="改个名字试试"), "111")
        d2 = json.load(open(os.path.join(tmp2, "courses.json"), encoding="utf-8"))
        ids2 = [(str(x.get("courseid")), x.get("name")) for x in d2.get("scanned", [])]
        check("已有课名不被覆盖、不新增重复行",
              ("111", "已有课") in ids2 and len(ids2) == 2, ids2)
        names = json.load(open(os.path.join(tmp2, "course_names.json"), encoding="utf-8"))
        check("course_names.json 也登记了", names.get("222") == "生物化学 A", names)
    finally:
        driver.HERE = old_here
        import shutil as _sh
        _sh.rmtree(tmp2, ignore_errors=True)

    # 视频帧择优（2026-10-25 修复点）：换节瞬间旧的视频帧还挂着（已播完），
    # 新视频刚创建（d=0 / 刚开播）。挑错那个就会判「这节播完了」→ 反复翻节原地打转。
    old_done = {"t": 182, "d": 182, "ended": True}
    new_playing = {"t": 5, "d": 986, "ended": False}
    new_loading = {"t": 0, "d": 0, "ended": False}
    check("择优：刚开播的新视频压过已播完的旧视频",
          driver._video_score(new_playing) > driver._video_score(old_done),
          (driver._video_score(new_playing), driver._video_score(old_done)))
    check("择优：还在加载的新视频也压过已播完的旧视频",
          driver._video_score(new_loading) > driver._video_score(old_done),
          (driver._video_score(new_loading), driver._video_score(old_done)))
    check("择优：两个都在播时选时长长的",
          driver._video_score({"t": 300, "d": 986, "ended": False})
          > driver._video_score({"t": 3, "d": 12, "ended": False}))

    # 同一个视频挂成多个任务点（13.7 实测 3 个同 objectid、不同 jobid）：
    # A 已完成且显示着，B 未完成但藏在编辑器副本里 —— 必须换到 B，不能继续播 A。
    a_done = (11, {"t": 852, "d": 852, "ended": True, "done": True, "vis": True})
    b_undone = (22, {"t": 112, "d": 852, "ended": False, "done": False, "vis": False})
    check("多任务点：已完成的可见副本不再压过未完成的副本",
          driver._pick_cand([a_done, b_undone], 11) == 1)
    # 平台已确认整节完成时，留在可见的已结束副本上准备翻页，别再开新副本从头播。
    c_done = (33, {"t": 852, "d": 852, "ended": True, "done": True, "vis": False})
    check("多任务点：整节已确认完成时留在已结束的可见副本上",
          driver._pick_cand([a_done, c_done], 33, section_done=True) == 0)
    check("多任务点：整节未确认时仍优先未播完的副本",
          driver._pick_cand([a_done, b_undone], 33, section_done=False) == 1)

    # 任务点按住脚本必须按 data-cx-vid 精确匹配，不能整帧暂停（会误伤主视频）。
    hold_js = driver._media_hold_js("vid-123")
    check("按住脚本按 data-cx-vid 精确匹配",
          "data-cx-vid" in hold_js and '"vid-123"' in hold_js and "querySelectorAll('video,audio')" in hold_js)

    # 16.4.1 现场（2026-10-26）：上一节是阅读，新视频 iframe 还没加载，
    # 任务点卡片已经写着"未完成的视频任务点"——绝不能进阅读分支干等 12 分钟。
    _orig_tp = driver._task_points
    try:
        driver._task_points = lambda cdp, force=False: [
            {"kind": "video", "done": False, "key": "v1"},
            {"kind": "audio", "done": False, "key": "a1"},
            {"kind": "doc", "done": False, "key": "d1"},
            {"kind": "video", "done": True, "key": "v2"},
        ]
        left = driver._media_tasks_left(object())
        check("任务点闸门：只剩未完成的视频/音频才算媒体任务", len(left) == 2, left)
    finally:
        driver._task_points = _orig_tp

    # 视频模块报 9004（16.4.1 现场）：先重载一次，45 秒还不行就跳过并记人工。
    class _ErrAdp(object):
        VIDEO_ERROR_JS = "1"
        VIDEO_RELOAD_JS = ""
        name = "学习通"
    _old_adp = driver.ADP
    _old_notify = driver.notify
    _old_fail = driver._LOOP.get("failures")
    try:
        driver.ADP = _ErrAdp()
        driver.notify = lambda *a, **k: None
        driver._LOOP.pop("_verr_state", None)
        driver._LOOP["failures"] = {}
        act1 = driver._handle_video_error(
            None, {"code": "9004", "text": "视频加载失败"}, "16.4.1 呼吸链的概念")
        check("视频 9004：第一次先重试", act1 == "retry", act1)
        driver._LOOP["_verr_state"]["since"] = driver.time.time() - 46
        act2 = driver._handle_video_error(
            None, {"code": "9004", "text": "视频加载失败"}, "16.4.1 呼吸链的概念")
        check("视频 9004：45 秒后跳过并记人工",
              act2 == "skip" and "9004" in (driver._LOOP["failures"].get("16.4.1 呼吸链的概念") or ""),
              (act2, driver._LOOP["failures"]))
    finally:
        driver.ADP = _old_adp
        driver.notify = _old_notify
        driver._LOOP.pop("_verr_state", None)
        if _old_fail is None:
            driver._LOOP.pop("failures", None)
        else:
            driver._LOOP["failures"] = _old_fail

    # 视频在平台侧已经没了（2026-10-29 现场，16.4.1 / 22.11.1 / 22.11.2）：
    # /ananas/status/<objectId> 全 404 → 立刻跳过，不再白等 45 秒。
    class _DeadAdp(object):
        VIDEO_ERROR_JS = "1"
        VIDEO_RELOAD_JS = ""
        VIDEO_STATUS_JS = "1"
        name = "学习通"
    _old_aw = driver._eval_await_first_frame
    try:
        driver.ADP = _DeadAdp()
        driver.notify = lambda *a, **k: None
        driver._LOOP.pop("_verr_state", None)
        driver._LOOP["failures"] = {}
        driver._eval_await_first_frame = lambda cdp, js, timeout=20: [
            {"id": "f1d6dc5cff91279b09b5d932c0ec6998", "st": 404},
            {"id": "dbf65653c3d04744a85ad7d41ec78d2d", "st": 404},
        ]
        act = driver._handle_video_error(
            None, {"code": "9004", "text": "视频加载失败"}, "16.4.1 呼吸链的概念")
        check("视频 9004 且平台侧 404：第一次就直接跳过",
              act == "skip" and "重新上传" in (driver._LOOP["failures"].get("16.4.1 呼吸链的概念") or ""),
              (act, driver._LOOP["failures"]))
        # 多任务点的节：只要还有一个 objectId 活着就不能判死，照旧重试一次
        driver._LOOP.pop("_verr_state", None)
        driver._LOOP["failures"] = {}
        driver._eval_await_first_frame = lambda cdp, js, timeout=20: [
            {"id": "aaa", "st": 404}, {"id": "bbb", "st": 200}]
        act2 = driver._handle_video_error(
            None, {"code": "9004", "text": "视频加载失败"}, "8.1 概述")
        check("视频 9004 但还有一个活着：照旧先重试", act2 == "retry", act2)
    finally:
        driver._eval_await_first_frame = _old_aw
        driver.ADP = _old_adp
        driver.notify = _old_notify
        driver._LOOP.pop("_verr_state", None)
        if _old_fail is None:
            driver._LOOP.pop("failures", None)
        else:
            driver._LOOP["failures"] = _old_fail

    # 只看 frame URL 也能分诊：换节瞬间 iframe 里 JS 还没跑，靠它避免误入阅读。
    tree_v = node("A", MAIN, [node("B", "https://mooc1.chaoxing.com/ananas/modules/video/index.html"),
                              node("C", "https://mooc1.chaoxing.com/ananas/modules/work/index.html")])
    check("frame 分诊：媒体优先", driver._frame_url_kind(FakeCDP(tree_v)) == "video")
    tree_w = node("A", MAIN, [node("B", "https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?x=1")])
    check("frame 分诊：作业", driver._frame_url_kind(FakeCDP(tree_w)) == "work")
    tree_d = node("A", MAIN, [node("B", "https://mooc1.chaoxing.com/ananas/modules/pdf/index.html")])
    check("frame 分诊：文档", driver._frame_url_kind(FakeCDP(tree_d)) == "doc")
    check("frame 分诊：有媒体 frame 就不许进阅读", driver._has_media_frame(FakeCDP(tree_v)) is True)

    # 换节清理：旧视频状态不能带到下一节
    driver._LOOP["vid_ctx"] = 11
    driver._LOOP["vid_list"] = [{"t": 1, "d": 2}]
    driver._LOOP["_hold_key"] = ("x",)
    driver._reset_section_video_state()
    check("换节清理：vid_ctx/vid_list/_hold_key 都清掉",
          driver._LOOP.get("vid_ctx") is None and driver._LOOP.get("vid_list") is None
          and driver._LOOP.get("_hold_key") is None)

    # 同节两个视频（8.1 / 12.5 这种一知识点两个任务点）：
    # 选中的 frame 必须稳定，不能每轮重新挑 —— 换来换去就是用户说的「两个视频跳来跳去」。
    a = (11, {"t": 100, "d": 561, "ended": False})
    b = (22, {"t": 95, "d": 600, "ended": False})
    pick1 = driver._pick_cand([a, b], None)
    pick2 = driver._pick_cand([a, b], 11)
    pick3 = driver._pick_cand([a, b], 22)
    check("多视频：上一轮选中的还活着就继续用它（换了 frame 号也认）",
          (pick1, pick2, pick3) == (1, 0, 1), (pick1, pick2, pick3))
    ended_b = (22, {"t": 600, "d": 600, "ended": True})
    check("多视频：上一轮那个播完了才换人",
          driver._pick_cand([a, ended_b], 22) == 0)

    # 翻页判定：一个知识点两个视频任务点（8.1 / 12.5 这种），第一个播完不能就走
    one_done = [{"t": 611, "d": 611, "ended": True}, {"t": 168, "d": 561, "ended": False}]
    both_done = [{"t": 611, "d": 611, "ended": True}, {"t": 561, "d": 561, "ended": True}]
    mv1, ae1, mr1, _ = driver._decide_move_on("finish", False, one_done, 1.0, True)
    check("多视频：还有一个没播完就不许翻页", (mv1, ae1) == (False, False), (mv1, round(mr1, 2)))
    mv2, ae2, _, _ = driver._decide_move_on("finish", False, both_done, 1.0, True)
    check("多视频：都播完了才翻页", (mv2, ae2) == (True, True))
    mv3, _, mr3, _ = driver._decide_move_on(
        "skip", False, [{"t": 550, "d": 611, "ended": False}, {"t": 500, "d": 561, "ended": False}], .9, False)
    check("多视频 skip 档：按最慢那个算 90%", mv3 is False and 0.88 < mr3 < 0.90, round(mr3, 3))
    mv4, _, _, _ = driver._decide_move_on("finish", True, [{"t": 100, "d": 611, "ended": False}], .16, False)
    check("平台已确认整节完成时无条件放行", mv4 is True)
    mv5, _, _, _ = driver._decide_move_on("finish", False, [{"t": 182, "d": 182, "ended": True}], 1.0, True)
    check("单视频：播完就翻页（向后兼容）", mv5 is True)

    # ---- 7) 目录/进度扫描降频 (_should_scan_catalog) ----
    base_lp = {
        "memory": {"current": "1.1 绪论", "current_done": False, "sections": []},
        "course": {"pct": 10},
        "course_name": "测试课程",
        "resume_checked": True,
        "play_state": "playing",
        "verify": None,
        "advance_need_play": False,
        "advance_ts": 100.0,
        "_catalog_scan_hash": "#/c/1",
    }
    st_mid = {"t": 100, "d": 600, "ended": False, "hash": "#/c/1"}
    check("稳定播放 3 秒不扫描目录",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0, base_lp, True, False) is False)
    check("稳定播放 10 秒不扫描目录",
          driver._should_scan_catalog(st_mid, 210.0, 200.0, 14.0, base_lp, True, False) is False)
    check("稳定播放满 14 秒触发目录扫描",
          driver._should_scan_catalog(st_mid, 214.0, 200.0, 14.0, base_lp, True, False) is True)
    check("临近完播 (>=85%) 即使只过 3 秒也立刻扫描",
          driver._should_scan_catalog({"t": 520, "d": 600, "ended": False, "hash": "#/c/1"},
                                      203.0, 200.0, 14.0, base_lp, True, False) is True)
    check("剩余 <=25 秒即使只过 3 秒也立刻扫描",
          driver._should_scan_catalog({"t": 580, "d": 600, "ended": False, "hash": "#/c/1"},
                                      203.0, 200.0, 14.0, base_lp, True, False) is True)
    check("处于核验中立刻扫描",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0,
                                      dict(base_lp, verify={"name": "1.1"}), True, False) is True)
    check("ended=True 立刻扫描",
          driver._should_scan_catalog({"t": 600, "d": 600, "ended": True, "hash": "#/c/1"},
                                      203.0, 200.0, 14.0, base_lp, True, False) is True)
    check("暂停态立刻扫描",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0, base_lp, True, True) is True)
    check("非 playing 状态立刻扫描",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0,
                                      dict(base_lp, play_state="paused"), True, False) is True)
    check("刚翻节 20 秒内立刻扫描",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0,
                                      dict(base_lp, advance_ts=195.0), True, False) is True)
    check("hash 变化立刻扫描",
          driver._should_scan_catalog({"t": 100, "d": 600, "ended": False, "hash": "#/c/2"},
                                      203.0, 200.0, 14.0, base_lp, True, False) is True)
    check("memory 为空立刻扫描",
          driver._should_scan_catalog(st_mid, 203.0, 200.0, 14.0,
                                      dict(base_lp, memory=None), True, False) is True)

    # ---- 8) 上下文变化才检查注入 (_ensure_injected) ----
    class InjectFakeCDP(object):
        def __init__(self):
            self.evals = []
            self.injected_cids = set()
            self.fail_cids = set()

        def call(self, method, params=None, timeout=25):
            p = params or {}
            expr = p.get("expression", "")
            cid = p.get("contextId")
            self.evals.append((cid, expr))
            if cid in self.fail_cids:
                raise RuntimeError("context destroyed")
            if "?1:0" in expr:
                g = expr.split("?")[0].strip()
                return {"result": {"value": 1 if (cid, g) in self.injected_cids else 0}}
            g = expr.split("=")[0].strip()
            self.injected_cids.add((cid, g))
            return {"result": {"value": True}}

    icdp = InjectFakeCDP()
    istate = {}
    ctxs = {10: {}, 20: {}}
    c1, i1 = driver._ensure_injected(icdp, ctxs, istate, "__TEST_G", "window.__TEST_G=1;")
    check("首次注入检查默认+2个子上下文并完成注入", (c1, i1) == (3, 3), (c1, i1))
    ev_before = len(icdp.evals)
    c2, i2 = driver._ensure_injected(icdp, ctxs, istate, "__TEST_G", "window.__TEST_G=1;")
    check("上下文未变时跳过全部注入检查",
          (c2, i2) == (0, 0) and len(icdp.evals) == ev_before, (c2, i2))
    ctxs[30] = {}
    c3, i3 = driver._ensure_injected(icdp, ctxs, istate, "__TEST_G", "window.__TEST_G=1;")
    check("新增上下文仅复核默认+检查新增子上下文", (c3, i3) == (2, 1), (c3, i3))
    c4, i4 = driver._ensure_injected(icdp, ctxs, istate, "__OTHER_G", "window.__OTHER_G=1;")
    check("guard 变更触发全量重检", (c4, i4) == (4, 4), (c4, i4))
    icdp.fail_cids.add(40)
    ctxs[40] = {}
    for _ in range(3):
        driver._ensure_injected(icdp, ctxs, istate, "__OTHER_G", "window.__OTHER_G=1;")
    ev_fail = len(icdp.evals)
    c5, _ = driver._ensure_injected(icdp, ctxs, istate, "__OTHER_G", "window.__OTHER_G=1;")
    check("坏上下文连续失败 3 次后不再每轮空转",
          c5 == 0 and len(icdp.evals) == ev_fail, (c5, len(icdp.evals) - ev_fail))

    # ---- 9) 写盘节流 (write_progress 与 write_status) ----
    real_mem_path = driver.MEMORY_PATH
    try:
        driver.MEMORY_PATH = os.path.join(tmp, "progress_throttle.json")
        driver._LOOP.pop("_progress_sig", None)
        prog_mem = {"current": "1.1 绪论", "current_done": False, "sections": [{"n": "1.1 绪论", "done": False}]}
        w1 = driver.write_progress(prog_mem)
        pm1 = os.stat(driver.MEMORY_PATH).st_mtime_ns
        time.sleep(0.02)
        w2 = driver.write_progress(prog_mem)
        pm2 = os.stat(driver.MEMORY_PATH).st_mtime_ns
        check("write_progress 同内容跳过写盘", w1 is True and w2 is False and pm1 == pm2, (w1, w2))
        prog_mem2 = {"current": "1.2 第二节", "current_done": False, "sections": [{"n": "1.2 第二节", "done": False}]}
        w3 = driver.write_progress(prog_mem2)
        pm3 = os.stat(driver.MEMORY_PATH).st_mtime_ns
        check("write_progress 内容变化立刻写盘", w3 is True and pm3 != pm2, w3)
        os.remove(driver.MEMORY_PATH)
        w4 = driver.write_progress(prog_mem2)
        check("write_progress 文件被删后重新写盘", w4 is True and os.path.isfile(driver.MEMORY_PATH), w4)
    finally:
        driver.MEMORY_PATH = real_mem_path

    driver.STATUS_PATH = os.path.join(tmp, "status_throttle.json")
    driver._LOOP.pop("_status_sig", None)
    driver._LOOP.pop("_status_write_ts", None)
    driver._LOOP["running"] = True
    driver._LOOP["video"] = {"exists": True, "t": 10, "d": 100, "ended": False}
    s1 = driver.write_status()
    sm1 = os.stat(driver.STATUS_PATH).st_mtime_ns
    time.sleep(0.02)
    s2 = driver.write_status()
    sm2 = os.stat(driver.STATUS_PATH).st_mtime_ns
    check("write_status 同内容且未到心跳阈值跳过写盘", s1 is True and s2 is False and sm1 == sm2, (s1, s2))
    driver._LOOP["video"] = {"exists": True, "t": 13, "d": 100, "ended": False}
    s3 = driver.write_status()
    sm3 = os.stat(driver.STATUS_PATH).st_mtime_ns
    check("write_status video.t 变化立刻写盘", s3 is True and sm3 != sm2, s3)
    driver._LOOP["_status_write_ts"] = time.time() - (driver.STATUS_HEARTBEAT_SEC + 1.0)
    s4 = driver.write_status()
    check("write_status 超过 9 秒心跳即使同内容也写盘保活", s4 is True, s4)
    s5 = driver.write_status({"connected": False})
    check("write_status 传 extra 时强制写盘", s5 is True, s5)
    driver._LOOP["running"] = False
    s6 = driver.write_status()
    check("write_status running=False 时强制写盘", s6 is True, s6)

    # ---- 10) 拆分后的三个小模块 (driver_frames / driver_risk / driver_advance) ----
    import driver_frames
    import driver_risk
    import driver_advance

    check("driver_frames.pick_cand 与 driver._pick_cand 一致",
          driver_frames.pick_cand([a, b], 22) == driver._pick_cand([a, b], 22))
    check("driver_frames.media_hold_js 与 driver._media_hold_js 一致",
          driver_frames.media_hold_js("v1") == driver._media_hold_js("v1"))

    risk_tmp = os.path.join(tmp, "risk.json")
    rcache = {"key": None, "data": {"records": []}}
    driver_risk.risk_note_open(risk_tmp, rcache, driver.sysplat.replace_retry, "9010", "chaoxing", 1.5, 3)
    driver_risk.risk_note_close(risk_tmp, rcache, driver.sysplat.replace_retry)
    rsum = driver_risk.risk_summary(risk_tmp, rcache)
    check("driver_risk 记账与统计正常",
          rsum.get("total") == 1 and os.path.isfile(risk_tmp)
          and rsum["records"][0].get("handling_min") is not None, rsum)

    adv_loop = {}
    driver_advance.mark_section_skipped(adv_loop, "3.2 坏节", "测试跳过")
    names = driver_advance.skip_names(adv_loop)
    expr = driver_advance.next_expr("return 1;", adv_loop)
    check("driver_advance 跳过名单与 next_expr 正常",
          names == ["3.2 坏节"] and "__cxSkipNames" in expr and "3.2 坏节" in expr, expr)

    # ---- 11) STATUS_JS 扫描范围（单页平台必须扫默认上下文，不能返回空）----
    # v1.33.31 的回归：单页平台直接跳过 contexts 遍历，_cands 永远为空，
    # vid_list 拿不到多任务点快照，推进判定退回只看 ended。
    ctxs = {
        1: {"auxData": {"isDefault": True, "frameId": "MAIN", "type": "default"}},
        2: {"auxData": {"isDefault": False, "frameId": "F-VIDEO", "type": "default"}},
    }
    check("单页平台只扫顶层默认上下文",
          driver._scan_context_ids(ctxs, [], False) == [1],
          driver._scan_context_ids(ctxs, [], False))
    check("单页平台没有默认上下文时返回空(交给顶层兜底)",
          driver._scan_context_ids({2: ctxs[2]}, [], False) == [])
    ids = driver._scan_context_ids(ctxs, [("MAIN", "https://mooc1.chaoxing.com/course"),
                                          ("F-VIDEO", "https://mooc1.chaoxing.com/ananas/modules/video/index.html")],
                                   True)
    check("多 iframe 平台跳过文档帧、保留媒体帧", ids == [1, 2], ids)
    ids2 = driver._scan_context_ids(
        {1: {"auxData": {"frameId": "MAIN"}},
         3: {"auxData": {"frameId": "F-DOC"}}},
        [("MAIN", "https://mooc1.chaoxing.com/course"),
         ("F-DOC", "https://mooc1.chaoxing.com/ananas/modules/pdf/index.html")], True)
    check("多 iframe 平台跳开 pdf/doc 子帧", ids2 == [1], ids2)

    # ---- 12) 告警扫描范围：先剔文档/作业帧，再截断 ----
    # 旧实现是 list(contexts)[:8] 盲取：文档帧够多时，真正挂告警的媒体帧被挤出去。
    actx = {1: {"auxData": {"frameId": "MAIN"}}}
    afr = [("MAIN", "https://mooc1.chaoxing.com/course/studentstudy")]
    for i in range(2, 9):                                  # 2..8 全文档帧
        actx[i] = {"auxData": {"frameId": "D%d" % i}}
        afr.append(("D%d" % i, "https://mooc1.chaoxing.com/ananas/modules/pdf/index.html"))
    actx[9] = {"auxData": {"frameId": "V9"}}
    afr.append(("V9", "https://mooc1.chaoxing.com/ananas/modules/video/index.html"))
    picked = driver_risk._alert_context_ids(actx, afr)
    check("告警扫描跳过文档帧、不再被前 8 个挤掉媒体帧", picked == [1, 9], picked)
    check("告警扫描上限仍生效",
          len(driver_risk._alert_context_ids(
              {i: {"auxData": {"frameId": "M%d" % i}} for i in range(20)},
              [("M%d" % i, "https://x/y") for i in range(20)], limit=3)) == 3)

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
