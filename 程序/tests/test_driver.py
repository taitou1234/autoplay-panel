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

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
