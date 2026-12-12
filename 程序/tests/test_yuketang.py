#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""雨课堂平台适配器 + 待办/成绩解析 + 作业同步离线单元测试。"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROG = os.path.dirname(HERE)
if PROG not in sys.path:
    sys.path.insert(0, PROG)

import grades_stat  # noqa: E402
import hw  # noqa: E402
import launcher  # noqa: E402
import platform_info  # noqa: E402
import platforms  # noqa: E402
import yuketang_sync as ys  # noqa: E402

PASS, FAIL = [], []


def ck(cond, msg):
    (PASS if cond else FAIL).append(msg)
    print("%s  %s" % ("PASS" if cond else "FAIL", msg))


def test_adapter_and_launcher():
    adp = platforms.get_by_key("yuketang")
    ck(adp is not None and adp.name == "雨课堂", "get_by_key('yuketang') 返回雨课堂适配器")
    ck(platforms.get_by_key("雨课堂").__class__ is adp.__class__, "中文别名「雨课堂」可匹配")

    for url in (
        "https://pro.yuketang.cn/v2/web/studentCards/123456",
        "https://changjiang.yuketang.cn/v2/web/studentLog/654321",
        "https://www.yuketang.cn/v2/web/xcloud/video-student/998877",
        "https://www.yuketang.com/lms/course/112233",
    ):
        a = platforms.get_adapter(url=url)
        ck(a is not None and platforms.key_of(a) == "yuketang", "URL 命中雨课堂: %s" % url)
        ck(a.is_brush(url), "识别为可刷课页: %s" % url)
        ck(launcher._is_brush_url(url, "yuketang"), "launcher 识别为可刷课页: %s" % url)

    ck(not adp.is_brush("https://www.yuketang.cn/v2/web/index"), "首页不算可刷课页")
    ck(adp.tab_sig("https://pro.yuketang.cn/v2/web/studentCards/123456") == "123456", "tab_sig 提取课号")
    ck(adp.tab_sig("https://changjiang.yuketang.cn/v2/web/studentLog/654321") == "654321", "tab_sig 提取日志页课号")
    ck(adp.doc_step_sec == 3.0, "雨课堂 PPT 推进间隔为 3 秒")
    ck("__YKT_AP_INJECTED" in adp.inject_text(PROG), "成功读取 inject_ykt.js")
    ck(platform_info.platform_of_url("https://pro.yuketang.cn/v2/web/index") == "yuketang", "platform_info 识别 yuketang.cn")


def test_login_and_scroll_js():
    """2026-12-12 两处线上事故的回归闸门。

    1) 登录判据：会话过期后页面落到 /web/?next=/v2/web/studentCards/...，
       旧逻辑用 location.href 匹配业务路径会命中 query 里的 next=，
       把登录页判成「已登录」→ 驱动永不暂停，一直刷存不了量的页面。
    2) 缩略图坐标：scrollIntoView 会把容器 scrollTop 改掉（实测 7483），
       和 swiper 自己的 translate 叠加，坐标偏移几千像素 → 点错位置，
       表现成「有的页怎么点都不消」（77 页只认 9 页）。
    """
    adp = platforms.get_by_key("yuketang")
    lg = adp.LOGIN_JS

    ck("location.pathname" in lg, "LOGIN_JS 用 pathname 判业务路径")
    # 只看代码段（注释里提到 href 不算）：「读 href 再匹配」才是那个致命写法
    _code = lg[lg.find("var p ="):] if "var p =" in lg else lg
    ck("location.href" not in _code, "LOGIN_JS 代码段不用 location.href 判业务路径")
    ck("扫码登录" in lg and "账号登录" in lg, "LOGIN_JS 覆盖真实登录页文案「账号登录/扫码登录」")
    ck("二维码失效" in lg or "登录已过期" in lg, "LOGIN_JS 覆盖会话过期文案")
    # 标题判据必须是「以登录结尾」，不能是「含登录」——否则「登录系统设计 - 雨课堂」整门课会被判失效
    ck("登录\\s*$" in lg, "标题判据锚定在结尾（避免课程名含「登录」误伤）")
    # 登录信号必须在业务路径之前判断
    i_login = lg.find("扫码登录")
    i_biz = lg.find("v2\\/web\\/(index|studentlog|studentcards")
    ck(i_login > 0 and i_biz > 0 and i_login < i_biz, "登录信号优先于业务路径兜底")

    sc = adp.SCROLL_PDF_JS
    ck("slideTo" in sc, "SCROLL_PDF_JS 用 swiper.slideTo 定位缩略图")
    ck("scrollTop = 0" in sc or "scrollTop=0" in sc, "SCROLL_PDF_JS 点击前把容器 scrollTop 归零")
    ck(".pptThumbsSwiper" in sc and "swiper" in sc, "SCROLL_PDF_JS 显式取 swiper 实例")

    # 登录页不能采小节名：那一刻 h1/h2 是「手机找回密码」这类文案。
    # 曾经把三个数据文件（status/tasks/progress）全写脏（2026-12-12 真机）。
    for name in ("PROGRESS_JS", "MEMORY_JS"):
        src = getattr(adp, name, "")
        ck("找回密码" in src, "%s 识别登录页文案（找回密码）" % name)
        ck("input[type=password]" in src, "%s 识别密码框" % name)
        ck("return null" in src, "%s 登录页返回 null 而不是给假数据" % name)

    # 语法闸门：注入脚本必须是合法 JS（Python 侧看不出语法错，线上会静默 ppt:err）
    import subprocess
    for name in ("LOGIN_JS", "SCROLL_PDF_JS", "NEXT_JS", "MEMORY_JS", "PROGRESS_JS"):
        src = getattr(adp, name, "")
        if not src:
            ck(False, "%s 为空" % name)
            continue
        p = os.path.join(tempfile.mkdtemp(), name + ".js")
        with open(p, "w", encoding="utf-8") as f:
            f.write("var x = (" + src + ");\n")
        r = subprocess.run(["node", "--check", p], capture_output=True)
        ck(r.returncode == 0, "%s JS 语法合法" % name)

    # 接口挑课件脚本挂在 doc_next_js 上（不是大写常量），单独校验
    dnj = getattr(adp, "doc_next_js", "") or ""
    ck(bool(dnj), "doc_next_js 已挂到雨课堂适配器")
    if dnj:
        p = os.path.join(tempfile.mkdtemp(), "doc_next.js")
        with open(p, "w", encoding="utf-8") as f:
            f.write("var x = (" + dnj + ");\n")
        r = subprocess.run(["node", "--check", p], capture_output=True)
        ck(r.returncode == 0, "doc_next_js JS 语法合法")


def test_yuketang_sync_parsers():
    ck(ys.norm_ts("2026-12-20 23:59:00") == "2026-12-20T23:59", "字符串时间归一化")
    ck(ys.norm_ts("2026/12/05") == "2026-12-05T23:59", "纯日期补 23:59")
    ts_str = ys.norm_ts(1797782340000)
    ck(len(ts_str) == 16 and ts_str[10] == "T", "毫秒时间戳归一化: %s" % ts_str)
    ck(ys.parse_chapter("第十二章活性污泥法 第七节 二次沉淀池") == 12, "中文数字章号：第十二章 → 12")
    ck(ys.parse_chapter("第十三章  生物膜法（2）") == 13, "中文数字章号：第十三章 → 13")
    ck(ys.parse_chapter("第1章 绪论 PPT") == 1, "阿拉伯数字章号：第1章 → 1")
    ck(ys.parse_chapter("第3讲 病毒") == 3, "「第N讲」也算章号")
    ck(ys.parse_chapter("绪论") == 0, "无章号标题 → 0")

    now = 1796000000.0
    courses = [{"classroom_id": 10001, "name": "0253014942", "course": {"name": "人工智能导论"}}]
    acts = {
        "10001": [
            {"type": 2, "title": "第1章 绪论 PPT", "view": {"done": True}},
            {"type": 2, "title": "第十三章测试题(2)", "count": 10, "view": {"depth": 1, "done": False}},
            {"type": 14, "title": "4 酶--03（2）", "attend_status": True, "is_finished": True},
            {"type": 19, "title": "第一次课后作业", "deadline": (now + 86400) * 1000, "view": {"done": False}},
            {"type": 4, "title": "期中在线考试", "deadline": (now - 3600) * 1000, "view": {"done": False}},
            {"type": 19, "title": "第二次作业", "deadline": (now + 86400) * 1000, "score": 95, "view": {"done": True}},
            {"type": 17, "title": "随堂小测", "deadline": (now + 86400) * 1000, "is_submit": True},
        ]
    }
    todos = ys.extract_todos(courses, acts, now_ts=now)
    ck(len(todos) == 4, "过滤掉 type=2 PPT（含测试题标题）与 type=14 课堂考勤，保留 4 条作业/考试/测验")
    ck(todos[0]["course"] == "人工智能导论", "优先取 course.name 而不是班级号")

    fallback_rows = ys.build_grade_rows(courses, grade_payloads={}, activities_by_cid=acts)
    fb_names = {it["name"]: it for it in fallback_rows[0]["items"]}
    ck("PPT 课件完成率" in fb_names and fb_names["PPT 课件完成率"]["score_v"] == 100.0,
       "无总评接口时 PPT 完成率排除测试题类课件 (1/1=100%)")
    ck(any(n.startswith("课堂出勤率") and it["score_v"] == 100.0 for n, it in fb_names.items()),
       "无总评接口时正确统计课堂出勤率 (1/1=100%)")

    prog_items = ys.build_progress_items(courses, acts)
    ck(len(prog_items) == 1 and prog_items[0]["done"] == 1 and prog_items[0]["total"] == 1,
       "build_progress_items 测试题课件不计 PPT 份数 (1/1)")
    ck(prog_items[0].get("absent") == 0 and prog_items[0].get("attend") == 1,
       "build_progress_items 统计考勤：全勤 absent=0")
    p_tasks = prog_items[0]["tasks"]
    ck(any("第十三章测试题(2)（1/10页）" in t["name"] and t["state"] == "manual" for t in p_tasks),
       "测试题类课件标 manual 需人工，不再卡 in_progress")
    ck(any(t.get("chapter") == 13 for t in p_tasks if "第十三章" in t["name"]),
       "build_progress_items 任务带解析出的章号")
    ck(any(t["name"] == "[作业] 第一次课后作业" and t["state"] == "manual" for t in p_tasks),
       "build_progress_items 正确标注需人工处理的作业")
    # 缺勤统计：type=14 + attend_status=false → absent
    abs_prog = ys.build_progress_items(
        courses,
        {"10001": [{"type": 14, "title": "第十五章 污水处理（2）", "attend_status": False, "is_finished": True},
                   {"type": 14, "title": "第十五章 污水处理", "attend_status": True, "is_finished": True}]},
    )
    ck(abs_prog[0]["absent"] == 1 and abs_prog[0]["attend"] == 2,
       "缺勤统计：2 次考勤 1 次缺勤")
    ck(any(t["state"] == "absent" and "缺勤" in t.get("reason", "") for t in abs_prog[0]["tasks"]),
       "缺勤行 state=absent + reason")
    abs_gr = ys.build_grade_rows(courses, {}, {"10001": [
        {"type": 14, "title": "A", "attend_status": False, "is_finished": True},
        {"type": 14, "title": "B", "attend_status": True, "is_finished": True}]})
    att_row = next((it for it in abs_gr[0]["items"] if it["name"].startswith("课堂出勤率")), None)
    ck(att_row is not None and "缺勤 1 次" in att_row["name"] and att_row.get("absent") == 1,
       "成绩行「课堂出勤率」带缺勤次数")
    by_name = {t["name"]: t for t in todos}
    ck(by_name["第一次课后作业"]["status"] == "未提交" and by_name["第一次课后作业"]["kind"] == "作业", "未提交作业识别")
    ck(by_name["期中在线考试"]["status"] == "已截止" and by_name["期中在线考试"]["kind"] == "考试", "已截止考试识别")
    ck(by_name["第二次作业"]["status"] == "已批改" and by_name["第二次作业"]["score"] == "95", "已批改带分数识别")
    ck(by_name["随堂小测"]["status"] == "已提交" and by_name["随堂小测"]["kind"] == "测验", "已提交测验识别")

    rows = ys.build_grade_rows(
        courses,
        grade_payloads={
            "10001": {
                "total": 88.5,
                "items": [
                    {"name": "平时作业", "weight": 30, "score": 90, "weighted": 27.0, "done": 2},
                    {"name": "期末考试", "weight": 70, "score": 87.86, "weighted": 61.5, "done": 1},
                ],
            }
        },
        activities_by_cid=acts,
    )
    ck(len(rows) == 1 and rows[0]["platform"] == "yuketang", "build_grade_rows 输出带 platform=yuketang")
    st = grades_stat.build(rows, tasks={})
    ykt_plat = next((p for p in st["platforms"] if p["key"] == "yuketang"), None)
    ck(ykt_plat is not None and ykt_plat["course_count"] == 1 and ykt_plat["total_sum"] == 88.5,
       "grades_stat.build 正确归属雨课堂并汇总总分")


def test_hw_sync_merge_yuketang():
    old_due = hw.DUE_PATH
    old_tasks = hw.TASKS_PATH
    old_sync_todos = ys.sync_todos
    try:
        with tempfile.TemporaryDirectory() as td:
            hw.DUE_PATH = os.path.join(td, "hw_deadlines.json")
            hw.TASKS_PATH = os.path.join(td, "tasks.json")
            ys.sync_todos = lambda port=9222: {
                "ok": True,
                "courses_ok": 1,
                "courses_all": 1,
                "items": [{
                    "course_id": "20002",
                    "course": "数据结构",
                    "platform": "雨课堂",
                    "name": "实验一",
                    "kind": "作业",
                    "start": "2026-12-01T08:00",
                    "due": "2026-12-25T23:59",
                    "status": "未提交",
                    "score": "",
                }],
                "errors": [],
            }
            st = hw.sync(port=9222)
            ck(st["ok"] is True and st["auto"] == 1, "hw.sync 成功合并雨课堂作业待办")
            col = hw.collect()["items"]
            iid = hw.item_id("yuketang", "20002", "实验一")
            ck(iid in col and col[iid]["platform"] == "雨课堂" and col[iid]["status"] == "未提交",
               "hw_deadlines.json 落盘且含雨课堂作业")

            # 手改时间后再次同步，应保留手改时间
            hw.put(iid, "实验一", "数据结构", "雨课堂", "2026-12-26T12:00")
            st2 = hw.sync(port=9222)
            col2 = hw.collect()["items"]
            ck(st2["kept_manual"] == 1 and col2[iid]["due"] == "2026-12-26T12:00",
               "再次同步保留用户手改截止时间")
    finally:
        hw.DUE_PATH = old_due
        hw.TASKS_PATH = old_tasks
        ys.sync_todos = old_sync_todos


def main():
    test_adapter_and_launcher()
    test_login_and_scroll_js()
    test_yuketang_sync_parsers()
    test_hw_sync_merge_yuketang()
    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
