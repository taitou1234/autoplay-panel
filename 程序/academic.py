#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程数据统一汇总层：多来源、优先级、缺失、提示。

一句话口径：**平台真抓的 > 邮件里人确认过的 > 手设的 > 没有**。
「没有」永远是空值 + 一句人话，绝不填 0 分、绝不编截止时间。

数据来源与抓取范围（2026-11-15 明确，和 platform_info.CAPS 对齐）
    S1 tasks.json       驱动扫出来的课程目录：课程名 / 课程 ID / 平台 / 章节任务数。
                        本地既有数据，学习通这类没有成绩页的课主要靠它。已验证。
    S2 优课成绩页       grades_snapshot.json（grades.all_courses 真读后落的快照）。已实测。
                        只有优课有成绩页；别家没接，不能拿 0 冒充。
    S3 优课作业页       hw_deadlines.json（hw.sync 抓的表格），含手设值。已实测。
    S4 浏览器课程信息   platform_info.from_browser() 从已登录标签页读课程名 / 课程 ID。
                        只读、不切页；**本会话未实测**（9222 没开），结果标 verified:false。
    S5 邮件导入         mailparse 解析、**已采信（confirmed）** 的候选。
                        未确认的一律只在待确认区，不进汇总。
    S6 人工指定         grades_platforms.json 的平台归属 / academic_overrides.json 的字段值。

优先级（谁覆盖谁，写进 POLICY，界面可以逐条看）
    课程身份：S1 > S4（只补字段，不新建）> S5（只在 S1/S4 都没有时建一条「邮件里出现过」的弱记录）
    平台归属：S6 人工 > S1 platform > S5 邮件判定的平台 > S4 标签域名 > 按成绩页推断（优课）
    成绩：    S6 手设 > S2 平台成绩页 > S5 邮件采信成绩 > 空（不拿作业单项分冒充总分）
              S2 与 S5 冲突时保留 S2，把邮件值单独列出来让人核对，不静默覆盖。
    截止时间：S3 手设(manual) > S3 作业页(auto) > S5 邮件采信 > S1 章节测验(无时间，只计数) > 空

去重键
    课程 = (platform, course_id)；没有 course_id 时退化为课程名归一后的 hash，标 weak_key，
    不自动和别的课合并。截止项沿用 hw.item_id（前端 hwHash 同算法）。

缺失值处理
    字段一律 {state, value:null, msg, action}；state = ok / stale / unsupported / missing / failed。
    - 平台没接成绩页（学习通等）→ unsupported，写「这门课平台没接成绩页」，不是 0 分。
    - 数据超过 stale_days(7 天) → stale，保留数值但提示重抓，不删。
    - 邮件只写了日期没写时分 → value 保留 "YYYY-MM-DD"，precision=day，不补 23:59。
    - 低置信度 / 没对上课程的邮件候选 → 不进汇总，进 unassigned。

提示策略
    绿 ok / 橙 warn（部分缺、数据旧、待确认、未实测）/ 红 err（浏览器没开、抓取失败、登录失效）。
    每条提示必须「现象 + 下一步动作」两句都有；不写技术名词。
    顶部总览永远给四个数：几门课 / 几门缺成绩 / 几门没截止时间 / 几个来源出问题。
"""
import hashlib
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))

POLICY = {
    "stale_days": 7,
    "priority": {
        "identity": ["tasks.json 课程目录", "浏览器标签页（只补字段）", "邮件（只建弱记录）"],
        "platform": ["人工指定", "tasks.json 的 platform", "邮件判定的平台",
                     "浏览器标签域名", "按成绩页来源推断（优课）"],
        "grade": ["人工指定", "平台成绩页", "邮件里采信的成绩", "空（不拿作业单项分冒充总分）"],
        "deadline": ["手设时间", "平台作业页", "邮件里采信的截止时间",
                     "课程目录里的章节测验（只有名字，没有时间）", "空"],
    },
    "dedup": "课程=(platform, course_id)；无 course_id 时用课程名归一 hash，标 weak_key 不自动合并",
    "missing": ["不填 0 分、不编截止时间、不用空字符串冒充数值",
                "平台没接成绩页 = unsupported，不是 0 分",
                "超过 7 天 = stale，保留数值并提示重抓",
                "邮件只写日期 = precision:day，不补 23:59",
                "未采信的邮件候选不进汇总"],
    "notice": {"ok": "绿 · 数据齐", "warn": "橙 · 部分缺 / 数据旧 / 待确认 / 未实测",
               "err": "红 · 浏览器没开 / 抓取失败 / 登录失效"},
    "conflict": "平台值与邮件值不一致时保留平台值，把邮件值单列供核对，不静默覆盖",
}

SEASON_RE = re.compile(r"[（(][^）)]*(?:学期|秋季|春季|学年|学分|公选|业余)[^）)]*[）)]")
SPACE_RE = re.compile(r"[\s\u3000·、,，.。_\-—（）()【】《》]+")
YEAR_RE = re.compile(r"20\d{2}\s*[-/年]?\s*\d{0,2}\s*[-/月]?")

PLAT_ALIAS = {"优课": "uooc", "uooc": "uooc", "学习通": "chaoxing",
              "超星": "chaoxing", "chaoxing": "chaoxing",
              "智慧树": "zhihuishu", "雨课堂": "yuketang"}
PLAT_NAME = {"uooc": "优课", "chaoxing": "学习通",
             "zhihuishu": "智慧树", "yuketang": "雨课堂"}

SRC_NAME = {
    "tasks": "刷课扫到的课程目录", "grades": "优课成绩页", "hw": "优课作业页",
    "hw_manual": "自己设的时间", "mail": "邮件（已采信）", "browser": "浏览器课程页",
    "override": "人工指定", "inferred": "按成绩页推断",
}
STALE_SEC = POLICY["stale_days"] * 86400


def _norm(s):
    s = SEASON_RE.sub("", str(s or ""))
    s = YEAR_RE.sub("", s)
    return SPACE_RE.sub("", s).strip().lower()


def _ts(s):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return time.mktime(time.strptime(str(s or "")[:19], fmt))
        except Exception:
            pass
    return 0.0


def _field(state, value=None, src="", at="", msg="", action="", **extra):
    d = {"state": state, "value": value, "src": src,
         "src_name": SRC_NAME.get(src, src or "无"),
         "at": at, "msg": msg, "action": action}
    d.update(extra)
    return d


def _issue(level, code, msg, action):
    return {"level": level, "code": code, "msg": msg, "action": action}


# ---------------------------------------------------------------- 输入整理
def courses_from_tasks(tasks):
    out = []
    for g in (tasks or {}).get("groups") or []:
        key = str(g.get("key") or "").strip()
        if not key or key == "default":
            continue
        ts = g.get("tasks") or []
        out.append({
            "course_id": key, "name": str(g.get("name") or key),
            "platform": PLAT_ALIAS.get(str(g.get("platform") or "").strip(), ""),
            "platform_raw": str(g.get("platform") or "").strip(),
            "task_count": len(ts),
            "done_count": sum(1 for t in ts if str(t.get("state") or "") == "done"),
            "manual_count": sum(1 for t in ts if str(t.get("state") or "") == "manual"),
        })
    return out


def grade_map(snapshot):
    """course_id -> 成绩行。read_empty 的（读了但空）不算有成绩。"""
    out = {}
    d = snapshot or {}
    at = d.get("cached_at") or d.get("updated_at") or ""
    for r in d.get("courses") or []:
        cid = str(r.get("course_id") or "").strip()
        if not cid or r.get("read_empty"):
            continue
        out[cid] = {"total": r.get("total"), "items": r.get("items") or [],
                    "course": r.get("course") or "", "at": at}
    return out


def hw_map(hw, now=None):
    """course_id -> {最近未过期的截止项, 全部条数, 抓取时间}

    now 可注入：build(now=...) 用它算「今天」，不然传入的历史时刻和这里读的
    系统时钟会对不上（离线回归里表现为一到日期就红）。
    """
    out = {}
    items = (hw or {}).get("items") or {}
    today = time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))
    for it in items.values():
        cid = str(it.get("course_id") or "").strip()
        if not cid:
            continue
        e = out.setdefault(cid, {"items": [], "at": (hw or {}).get("auto_at") or ""})
        e["items"].append(it)
    for cid, e in out.items():
        due = [x for x in e["items"] if x.get("due")]
        future = [x for x in due if str(x.get("due"))[:10] >= today]
        # 全都过期时取「最近过的那条」（sorted 末尾），不是最早那条：
        # 过期一个月和过期三天的作业，显然后者对用户更有用。
        pick = sorted(future or due, key=lambda x: str(x.get("due")))[:1] if future \
            else sorted(due, key=lambda x: str(x.get("due")))[-1:]
        e["next"] = pick[0] if pick else {}
        e["overdue"] = bool(pick) and not future
        e["count"] = len(due)
        e["no_due"] = len(e["items"]) - len(due)
        e["at"] = e["at"] or (pick[0].get("fetched_at") if pick else "")
    return out


def _match_course(f, courses):
    cid = str(f.get("course_id") or "").strip()
    if cid:
        for c in courses:
            if c["course_id"] == cid:
                return c
    blob = _norm(" ".join([str(f.get("value") or ""), str(f.get("raw") or ""),
                           str(f.get("mail_subject") or "")]))
    if len(blob) < 2:
        return None
    for c in courses:
        cn = _norm(c["name"])
        if cn and len(cn) >= 2 and (cn in blob or blob in cn):
            return c
    return None


# ---------------------------------------------------------------- 主汇总
def build(tasks=None, grades_snapshot=None, hw=None, mail_fields=None,
          mail_pending=None, platform_courses=None, overrides=None,
          browser=None, browser_errors=None, now=None, stale_sec=STALE_SEC):
    """纯函数：不读文件、不碰浏览器、不写盘。所有输入可注入，测试直接喂假数据。"""
    now = float(now if now is not None else time.time())
    ov = overrides or {}
    bcourses = list(platform_courses or [])
    cs = courses_from_tasks(tasks)
    gmap = grade_map(grades_snapshot)
    hmap = hw_map(hw, now=now)
    mails = list(mail_fields or [])
    pending = list(mail_pending or [])
    berrs = list(browser_errors or [])

    # 浏览器课程信息只补字段，不新建课程
    for b in bcourses:
        hit = next((c for c in cs if c["course_id"] and c["course_id"] == b.get("course_id")), None)
        if not hit:
            bn = _norm(b.get("name"))
            hit = next((c for c in cs if _norm(c["name"]) == bn), None)
        if hit:
            hit["browser_name"] = b.get("name") or ""
            hit["browser_url"] = b.get("url") or ""
            hit["browser_verified"] = bool(b.get("verified"))
            if not hit.get("platform") and b.get("platform"):
                hit["platform"] = b["platform"]
                hit["platform_src"] = "browser"

    # 邮件里出现、但课程目录里没有的课程：只建弱记录，明确标「只在一封邮件里出现过」
    for f in mails:
        if f.get("kind") != "course" or _match_course(f, cs):
            continue
        nm = str(f.get("value") or "").strip()
        if not nm or any(_norm(c["name"]) == _norm(nm) for c in cs):
            continue
        cs.append({
            "course_id": "", "name": nm,
            "platform": PLAT_ALIAS.get(str(f.get("platform") or ""), ""),
            "platform_raw": "", "task_count": 0, "done_count": 0, "manual_count": 0,
            "weak_key": True, "mail_only": True,
        })

    out_courses = []
    unassigned = []
    for c in cs:
        cid = c["course_id"]
        plat = PLAT_ALIAS.get(str(ov.get(cid) or ""), "") or c.get("platform") or ""
        psrc = ("override" if ov.get(cid) else
                c.get("platform_src") or ("tasks" if c.get("platform") else "inferred"))
        if not plat:
            plat = "uooc" if cid in gmap else ""
        pname = PLAT_NAME.get(plat, plat or "未知平台")
        weak = bool(c.get("weak_key"))
        key = "%s|%s" % (plat, cid or ("n" + hashlib.sha1(
            _norm(c["name"]).encode("utf-8")).hexdigest()[:10]))
        issues, sources = [], []
        sources.append({"src": "tasks" if not weak else "mail",
                        "name": SRC_NAME["tasks"] if not weak else "邮件（弱记录）",
                        "at": "", "verified": not weak})

        # ---------- 课程信息 ----------
        info = {"src": "tasks" if not weak else "mail", "at": "",
                "task_count": c.get("task_count") or 0,
                "done_count": c.get("done_count") or 0,
                "manual_count": c.get("manual_count") or 0,
                "verified": not weak,
                "msg": "", "action": ""}
        if c.get("browser_name"):
            info["src"] = "browser"
            info["verified"] = bool(c.get("browser_verified"))
            info["msg"] = "浏览器标签页读到「%s」" % c["browser_name"][:40]
            if not info["verified"]:
                issues.append(_issue("warn", "browser_unverified",
                                     "浏览器读到的课程名还没在真站核对过",
                                     "对照课程页看一眼名字对不对"))
        if weak:
            info["msg"] = "这门课只在一封邮件里出现过，刷课程序还没扫到"
            info["action"] = "先让刷课跑几分钟扫到课程，或到待确认里指认"
            issues.append(_issue("warn", "mail_only_course", info["msg"], info["action"]))

        # ---------- 成绩 ----------
        g = gmap.get(cid)
        mail_scores = [f for f in mails
                       if f.get("kind") == "score" and _match_course(f, cs) is c]
        unsupported = bool(plat and plat != "uooc")
        grade = None
        if str(ov.get(cid + ":grade") or "") not in ("", "None"):
            grade = _field("ok", _to_num(ov[cid + ":grade"]), "override", "",
                           "人工填的成绩", "")
        elif g:
            at = g.get("at") or ""
            age = now - _ts(at) if _ts(at) else 0
            grade = _field("stale" if age > stale_sec else "ok",
                           _to_num(g.get("total")), "grades", at,
                           "平台成绩页读到的总分" if age <= stale_sec else "这份成绩已经放了一段时间",
                           "点「刷新成绩」重读一次" if age > stale_sec else "",
                           items_count=len(g.get("items") or []))
            sources.append({"src": "grades", "name": SRC_NAME["grades"],
                            "at": at, "verified": True})
            if grade["state"] == "stale":
                issues.append(_issue("warn", "grade_stale", grade["msg"], grade["action"]))
        elif mail_scores:
            f = sorted(mail_scores, key=lambda x: (x.get("confidence") != "high",
                                                   str(x.get("mail_at") or "")), reverse=False)[0]
            grade = _field("ok", _to_num(f.get("value")), "mail",
                           f.get("mail_at") or "", "邮件里采信的成绩",
                           "对一下原始邮件，数字不对就点「忽略」",
                           confidence=f.get("confidence"), precision="")
            sources.append({"src": "mail", "name": SRC_NAME["mail"],
                            "at": f.get("mail_at") or "", "verified": False})
            issues.append(_issue("warn", "grade_from_mail",
                                 "这门课的成绩是从邮件里认出来的，不是平台读的",
                                 "对一下原始邮件；以后接了平台成绩页会以平台为准"))
        else:
            if unsupported:
                grade = _field("unsupported", None, "", "",
                               "%s 这门平台没接成绩页，不是 0 分" % pname,
                               "可以从邮件导入成绩，或点「自己填」手填一个")
                issues.append(_issue("warn", "grade_unsupported", grade["msg"], grade["action"]))
            else:
                grade = _field("missing", None, "", "", "还没读到这门课的成绩",
                               "点「刷新成绩」读一次；读不到就检查是不是登录掉了")
                issues.append(_issue("warn", "grade_missing", grade["msg"], grade["action"]))
        # 平台值与邮件值冲突：保留平台值，把邮件值单列
        if g and mail_scores:
            grade["mail_value"] = _to_num(mail_scores[0].get("value"))
            if grade.get("value") is not None and grade["mail_value"] != grade["value"]:
                grade["conflict"] = True
                issues.append(_issue("warn", "grade_conflict",
                                     "邮件里写的是 %s 分，平台成绩页是 %s 分" %
                                     (grade["mail_value"], grade["value"]),
                                     "以平台为准；邮件那条可以点「忽略」"))

        # ---------- 截止时间 ----------
        he = hmap.get(cid) or {}
        nxt = he.get("next") or {}
        mail_dues = [f for f in mails
                     if f.get("kind") == "due" and f.get("value") and _match_course(f, cs) is c]
        deadline = None
        if str(ov.get(cid + ":due") or "") not in ("", "None"):
            deadline = _field("ok", str(ov[cid + ":due"]), "override", "", "人工填的截止时间", "")
        elif nxt.get("due"):
            src = "hw_manual" if nxt.get("src") == "manual" else "hw"
            deadline = _field("ok", nxt["due"], src, he.get("at") or "",
                              "最近一个待办：%s" % (nxt.get("name") or "作业"), "",
                              count=he.get("count") or 0, precision="minute")
            sources.append({"src": src, "name": SRC_NAME[src],
                            "at": he.get("at") or "", "verified": src == "hw"})
            # 所有作业都过期了：仍然报最近那条，但必须说清楚是过期，别再让人当成
            # 「还来得及」。以前这里状态一律 ok，列表是绿的、文案写「最近一个待办」。
            if he.get("overdue"):
                deadline["overdue"] = True
                deadline["msg"] = "最近一条已过期：%s（%s）" % (
                    nxt.get("name") or "作业", str(nxt.get("due")).replace("T", " "))
                issues.append(_issue("warn", "hw_overdue",
                                     "%s 的作业都已经过了截止时间" % c["name"],
                                     "到「作业」板块确认是否还能补交；不能就手动标记完成"))
            if he.get("no_due"):
                deadline["no_due"] = he["no_due"]
                issues.append(_issue("warn", "hw_no_due",
                                     "有 %d 项作业还没写截止时间" % he["no_due"],
                                     "到「作业」板块给它们设个时间"))
        elif mail_dues:
            f = sorted(mail_dues, key=lambda x: str(x.get("value") or ""))[0]
            deadline = _field("ok", f["value"], "mail", f.get("mail_at") or "",
                              "邮件里采信的截止时间", "对一下原始邮件",
                              count=len(mail_dues),
                              precision=f.get("precision") or "minute",
                              confidence=f.get("confidence"))
            sources.append({"src": "mail", "name": SRC_NAME["mail"],
                            "at": f.get("mail_at") or "", "verified": False})
            if f.get("precision") == "day":
                issues.append(_issue("warn", "due_day_only",
                                     "邮件只写了哪天截止，没写几点",
                                     "到「作业」板块补一个具体时间"))
        else:
            deadline = _field("missing", None, "", "", "还没读到截止时间",
                              "到「作业」板块点「刷新」，或从邮件导入",
                              count=0, pending_tasks=c.get("manual_count") or 0)
            issues.append(_issue("warn", "due_missing", deadline["msg"], deadline["action"]))
            if c.get("manual_count"):
                deadline["msg"] = "有 %d 个章节测验，但都没写截止时间" % c["manual_count"]
                deadline["action"] = "到「作业」板块给要交的几个设个时间"

        # ---------- 完整度 ----------
        good = sum(1 for x in (grade, deadline) if x["state"] in ("ok", "stale")
                   and x.get("value") is not None)
        completeness = "full" if good == 2 else ("partial" if good == 1 else "none")
        out_courses.append({
            "key": key, "course_id": cid, "name": c["name"],
            "platform": plat, "platform_name": pname,
            "platform_src": SRC_NAME.get(psrc, psrc), "weak_key": weak,
            "info": info, "grade": grade, "deadline": deadline,
            "completeness": completeness, "issues": issues, "sources": sources,
        })

    # 邮件候选没对上课程：不进汇总，单列让人指认
    for f in mails:
        if f.get("kind") in ("course", "platform"):
            continue
        if not _match_course(f, cs):
            unassigned.append({"id": f.get("id"), "kind": f.get("kind"),
                               "value": f.get("value"), "subject": f.get("mail_subject") or "",
                               "msg": "这条邮件信息没对上任何课程",
                               "action": "到待确认里指认是哪门课，或点「忽略」"})

    totals = {
        "courses": len(out_courses),
        "with_grade": sum(1 for c in out_courses if c["grade"]["value"] is not None),
        "without_grade": sum(1 for c in out_courses if c["grade"]["value"] is None),
        "with_deadline": sum(1 for c in out_courses if c["deadline"]["value"]),
        "without_deadline": sum(1 for c in out_courses if not c["deadline"]["value"]),
        "full": sum(1 for c in out_courses if c["completeness"] == "full"),
        "partial": sum(1 for c in out_courses if c["completeness"] == "partial"),
        "issues": sum(len(c["issues"]) for c in out_courses),
        "pending_mail": len(pending), "unassigned": len(unassigned),
    }

    notices = []
    if not (browser or {}).get("browser", True):
        notices.append(_issue("err", "browser_off",
                              "刷课用的浏览器没开，平台上的新数据现在读不到",
                              "双击「一键刷课」，再回来点刷新"))
    for e in berrs:
        notices.append(_issue("err", "fetch_failed", e.get("msg") or "抓取失败",
                              e.get("action") or "先在浏览器里登录，再点刷新"))
    if totals["without_grade"]:
        notices.append(_issue("warn", "grade_gap",
                              "%d 门课还没有成绩（没接成绩页的课不算 0 分）" % totals["without_grade"],
                              "从邮件导入成绩，或点「自己填」"))
    if totals["without_deadline"]:
        notices.append(_issue("warn", "due_gap",
                              "%d 门课还没有截止时间" % totals["without_deadline"],
                              "到「作业」板块刷新或手设"))
    if pending:
        notices.append(_issue("warn", "mail_pending",
                              "有 %d 条邮件信息还没确认，暂时没算进汇总" % len(pending),
                              "到「待确认」里逐条采信或忽略"))
    if unassigned:
        notices.append(_issue("warn", "mail_unassigned",
                              "%d 条邮件信息没对上课程" % len(unassigned),
                              "去待确认里指认是哪门课"))
    if not notices:
        notices.append(_issue("ok", "all_good", "各门课的成绩和截止时间都齐了", ""))

    return {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "policy": POLICY,
        "sources": _source_list(grades_snapshot, hw, browser, mail_fields, mails, pending),
        "platforms": _platform_list(out_courses),
        "courses": sorted(out_courses, key=lambda c: (c["platform"], c["name"])),
        "totals": totals, "notices": notices, "unassigned": unassigned,
    }


def _to_num(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def _source_list(snap, hw, browser, mail_all, mails, pending):
    out = [
        {"key": "tasks", "name": "课程目录（刷课程序扫的）", "status": "ok",
         "at": "", "msg": "本地已有数据，不用联网", "verified": True},
    ]
    at = (snap or {}).get("cached_at") or (snap or {}).get("updated_at") or ""
    out.append({"key": "grades", "name": "优课成绩页", "status": "ok" if at else "empty",
                "at": at, "msg": "读于 %s" % at if at else "还没读过成绩",
                "action": "" if at else "点「刷新成绩」读一次", "verified": True})
    hat = (hw or {}).get("auto_at") or ""
    out.append({"key": "hw", "name": "优课作业页", "status": "ok" if hat else "empty",
                "at": hat, "msg": "抓于 %s" % hat if hat else "还没抓过作业页",
                "action": "" if hat else "到「作业」板块点刷新", "verified": True})
    b = browser or {}
    out.append({"key": "browser", "name": "浏览器课程信息（学习通等）",
                "status": "ok" if b.get("browser") else "err",
                "at": b.get("at") or "", "msg": b.get("msg") or "浏览器没开",
                "action": b.get("action") or "", "verified": False})
    out.append({"key": "mail", "name": "邮件导入（粘贴 / .eml）",
                "status": "ok" if mails else "empty", "at": "",
                "msg": "已采信 %d 条 / 待确认 %d 条" % (len(mails), len(pending)),
                "action": "到「邮件导入」粘一封邮件", "verified": False})
    out.append({"key": "mailbox", "name": "邮箱自动收信", "status": "off", "at": "",
                "msg": "没接：智能体邮箱未开通，程序里也没有邮箱账号配置",
                "action": "把邮件正文粘进来，或放一个 .eml 文件", "verified": False})
    return out


def _platform_list(courses):
    import platform_info
    caps = {c["key"]: c for c in platform_info.caps()}
    out = []
    for k, cap in caps.items():
        cs = [c["name"] for c in courses if c["platform"] == k]
        out.append({"key": k, "name": cap["name"], "course_count": len(cs),
                    "grade_page": cap["grade_page"], "hw_page": cap["hw_page"],
                    "verified": cap["verified"], "note": cap["note"], "courses": cs})
    return out


# ---------------------------------------------------------------- 文件 IO
def _read_json(p, default):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def data_path(name, app_dir=None):
    if app_dir:
        return os.path.join(app_dir, name)
    import sysplat
    return os.path.join(sysplat.app_dir(), name)


def load_inputs(app_dir=None, with_browser=True):
    """从各来源现有的落盘文件读输入。纯读，不触发任何抓取。"""
    dp = lambda n: data_path(n, app_dir)
    browser = {}
    berrs = []
    if with_browser:
        try:
            import platform_info
            browser = platform_info.status()
            if not browser.get("browser"):
                berrs = []          # 浏览器没开统一由 notices 给一条，不重复报
        except Exception as e:
            berrs = [{"msg": "查不了浏览器状态（%s）" % str(e)[:60],
                      "action": "重启刷课程序"}]
    try:
        import mailparse
        mf = mailparse.confirmed_fields(dp("mail_items.json"))
        mp = mailparse.pending_fields(dp("mail_items.json"))
    except Exception:
        mf, mp = [], []
    try:
        import hw
        hwdata = hw.collect()
    except Exception:
        hwdata = {}
    return {
        "tasks": _read_json(dp("tasks.json"), {}),
        "grades_snapshot": _read_json(dp("grades_snapshot.json"), {}),
        "hw": hwdata,
        "mail_fields": mf, "mail_pending": mp,
        "platform_courses": _read_json(dp("platform_courses.json"), {}).get("courses") or [],
        "overrides": _read_json(dp("academic_overrides.json"), {}),
        "browser": browser, "browser_errors": berrs,
    }


def summary(app_dir=None, with_browser=True):
    return build(**load_inputs(app_dir, with_browser))


def refresh_browser(port=9222, app_dir=None):
    """主动读一次浏览器课程信息，落缓存。浏览器不在时不写空数据覆盖旧缓存。"""
    import platform_info
    r = platform_info.from_browser(port)
    p = data_path("platform_courses.json", app_dir)
    if r.get("ok") and r.get("courses"):
        d = {"updated_at": r.get("at") or "", "verified": False,
             "source": "platform_info.from_browser", "courses": r["courses"]}
        tmp = p + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        import sysplat
        sysplat.replace_retry(tmp, p)
    return r


def set_override(key, value, app_dir=None):
    """人工填一个字段：key 形如 '<course_id>:grade' / '<course_id>:due' / '<course_id>'（平台）。"""
    p = data_path("academic_overrides.json", app_dir)
    d = _read_json(p, {})
    if not isinstance(d, dict):
        d = {}
    key = str(key or "").strip()
    if not key or len(key) > 120:
        raise ValueError("缺课程 id")
    if value in (None, ""):
        d.pop(key, None)
    else:
        d[key] = str(value)[:60]
    tmp = p + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    import sysplat
    sysplat.replace_retry(tmp, p)
    return {"ok": True, "overrides": d}


if __name__ == "__main__":
    import sys
    r = summary()
    if len(sys.argv) > 1 and sys.argv[1] == "--policy":
        print(json.dumps(POLICY, ensure_ascii=False, indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "--short":
        print(json.dumps({"totals": r["totals"], "notices": r["notices"],
                          "courses": [{"name": c["name"], "platform": c["platform_name"],
                                       "grade": c["grade"]["state"],
                                       "g": c["grade"]["value"],
                                       "deadline": c["deadline"]["state"],
                                       "d": c["deadline"]["value"]}
                                      for c in r["courses"]]}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(r, ensure_ascii=False, indent=2))
