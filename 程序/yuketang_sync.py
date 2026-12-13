#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""雨课堂作业/考试待办与成绩抓取模块。

数据来源：复用浏览器里已登录的雨课堂标签页（pro/changjiang/www.yuketang.cn 等），
通过同源 fetch 调用雨课堂 Web API：
  - 课程列表：/v2/api/web/courses/list?identity=2
  - 学习日志：/v2/api/web/logs/learn/{classroom_id}?actype=-1&page=0&offset=200&sort=-1
  - 成绩接口（如有开放）：/v2/api/web/grades/student/{classroom_id}

纯函数层（norm_ts / classify_activity / extract_todos / build_grade_rows）可完全离线单测。
"""
import json
import os
import re
import sys
import time
import urllib.parse

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

HOST_RE = re.compile(r"yuketang\.(?:cn|com)", re.I)
LOGIN_RE = re.compile(r"/login|passport", re.I)
TODO_TITLE_RE = re.compile(r"作业|考试|测验|测试|试卷|习题|实验|报告|大作业|小测|quiz|exam|homework", re.I)
EXAM_RE = re.compile(r"考试|期中|期末|试卷|exam", re.I)
QUIZ_RE = re.compile(r"测验|测试|小测|quiz", re.I)

# 雨课堂常见活动类型：4/5=试卷/作业，17/19=线上作业/练习（type=2 为 PPT 课件，type=14 为课堂考勤）
TODO_TYPES = {4, 5, 17, 19}

# 整份课件都是题目的（「第十三章测试题(2)」这种），翻页刷它没有意义，标人工
CH_QUIZ_TITLE_RE = re.compile(r"测试题|测验|习题|作业|考试|试卷|小测", re.I)

_CN_NUM = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    "十": 10, "十一": 11, "十二": 12, "十三": 13, "十四": 14, "十五": 15, "十六": 16,
    "十七": 17, "十八": 18, "十九": 19, "二十": 20, "二十一": 21, "二十二": 22,
    "二十三": 23, "二十四": 24, "二十五": 25, "二十六": 26, "二十七": 27,
    "二十八": 28, "二十九": 29, "三十": 30,
}


def parse_chapter(title):
    """从课件标题里抠章号（支持中文数字「第十二章」和阿拉伯数字「第3讲」）。

    雨课堂目录是平铺流水，接口 activities 也没有 chapter 字段（2026-12-12 实测
    38 条只有 type/id/courseware_id/title/create_time/view 等键），章号只能
    从标题解析。返回 int（0 = 解析不出）。
    """
    s = str(title or "")
    m = re.search(r"第\s*([一二三四五六七八九十百\d]{1,4})\s*[章讲]", s)
    if not m:
        return 0
    tok = m.group(1)
    if tok.isdigit():
        try:
            return int(tok)
        except ValueError:
            return 0
    return _CN_NUM.get(tok, 0)


def norm_ts(val):
    """将毫秒/秒时间戳或日期字符串统一转为 YYYY-MM-DDTHH:MM（本地时间）。"""
    if val is None or val == "" or val is False:
        return ""
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts <= 0:
            return ""
        if ts > 1e12:
            ts /= 1000.0
        try:
            return time.strftime("%Y-%m-%dT%H:%M", time.localtime(ts))
        except Exception:
            return ""
    s = str(val).strip()
    if not s:
        return ""
    if s.isdigit():
        return norm_ts(int(s))
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T ](\d{1,2}):(\d{1,2}))?", s)
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh = int(m.group(4) or 23)
    mm = int(m.group(5) or 59)
    return "%04d-%02d-%02dT%02d:%02d" % (y, mo, d, hh, mm)


def _to_epoch_sec(val):
    if val is None or val == "" or val is False:
        return 0.0
    if isinstance(val, (int, float)):
        ts = float(val)
        return ts / 1000.0 if ts > 1e12 else ts
    s = str(val).strip()
    if s.isdigit():
        ts = float(s)
        return ts / 1000.0 if ts > 1e12 else ts
    norm = norm_ts(s)
    if not norm:
        return 0.0
    try:
        return time.mktime(time.strptime(norm, "%Y-%m-%dT%H:%M"))
    except Exception:
        return 0.0


def _act_score(act):
    for k in ("score", "student_score", "user_score", "final_score", "get_score"):
        v = act.get(k)
        if v is not None and v != "":
            return str(v).strip()
    view = act.get("view")
    if isinstance(view, dict):
        v = view.get("score")
        if v is not None and v != "":
            return str(v).strip()
    return ""


def classify_activity(act, now_ts=None):
    """判定雨课堂活动是否为作业/考试待办，并归一状态与分类。

    返回 None 表示普通课件/视频等非作业项；否则返回：
    {is_todo: True, kind: "作业"|"考试"|"测验", status: "未提交"|"已提交"|"已批改"|"已截止",
     score: str, due: str, start: str}
    """
    if not isinstance(act, dict):
        return None
    title = str(act.get("title") or act.get("name") or "").strip()
    if not title:
        return None
    try:
        atype = int(act.get("type")) if act.get("type") is not None else -1
    except (TypeError, ValueError):
        atype = -1

    if atype in (2, 14):
        return None
    if atype not in TODO_TYPES and not TODO_TITLE_RE.search(title):
        return None

    if EXAM_RE.search(title) or atype in (4, 5):
        kind = "考试"
    elif QUIZ_RE.search(title):
        kind = "测验"
    else:
        kind = "作业"

    due_raw = act.get("deadline") or act.get("end_time") or act.get("end") or act.get("due")
    start_raw = act.get("start_time") or act.get("start") or act.get("create_time")
    due = norm_ts(due_raw)
    start = norm_ts(start_raw)
    score = _act_score(act)

    view = act.get("view") if isinstance(act.get("view"), dict) else {}
    done_flag = bool(
        act.get("is_submit")
        or act.get("submitted")
        or act.get("is_finished")
        or view.get("done")
        or view.get("submitted")
    )
    raw_st = str(act.get("status_text") or act.get("status_str") or "").strip()
    st_code = act.get("status")

    now_sec = float(now_ts) if now_ts is not None else time.time()
    due_sec = _to_epoch_sec(due_raw)
    expired = bool(due_sec and due_sec < now_sec)

    # 「有 score 字段」不等于「已批改」：雨课堂对没交的作业也常常返回 score=0，
    # 以前 score != "" 就判已批改，待办列表会把没交的作业显示成"已完成"。
    # 现在只有非零分数（或页面明说已批改）才算评过；0 分且没有提交标记 →
    # 按未提交处理（宁可多提醒一次，也不能让人以为交了）。
    score_txt = str(score or "").strip()
    score_has_value = score_txt not in ("", "0", "0.0", "0.00", "0.000")
    if "已批改" in raw_st or "已评分" in raw_st or score_has_value:
        status = "已批改"
    elif done_flag or "已提交" in raw_st or "已完成" in raw_st or st_code in (2, 3, "done", "submitted"):
        status = "已提交"
    elif expired or "已截止" in raw_st or "已过期" in raw_st:
        status = "已截止"
    else:
        status = "未提交"

    return {
        "is_todo": True,
        "kind": kind,
        "status": status,
        "score": score,
        "due": due,
        "start": start,
    }


def _safe_int(v, default=0):
    """接口字段可能是数字、"12"、"12.0"、null 或奇葩字符串，转不动就回默认值。

    以前直接用 int(act.get("count") or 0)：某门课返回 count="6页" 时整个
    build_progress_items 抛 ValueError，一条脏数据把所有课程的进度面板一起打空。
    """
    if v is None or v == "" or v is False:
        return default
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _course_id_name(c):
    if not isinstance(c, dict):
        return "", ""
    cid = str(c.get("classroom_id") or c.get("course_id") or c.get("id") or "").strip()
    # course 多数时候是 {"name": ...}，但个别学校返回的是字符串或 null；
    # 直接 (c.get("course") or {}).get("name") 在字符串上会 AttributeError，
    # 同样会一条脏数据打空整个课程列表。
    cobj = c.get("course")
    name = ""
    if isinstance(cobj, dict):
        name = str(cobj.get("name") or "").strip()
    elif isinstance(cobj, str):
        name = cobj.strip()
    if not name:
        name = str(c.get("course_name") or c.get("name") or "").strip()
    return cid, name or ("雨课堂课程 %s" % cid if cid else "")


def extract_todos(courses, activities_by_cid, now_ts=None):
    """把雨课堂课程与活动列表转为标准作业待办清单。"""
    out = []
    seen = set()
    for c in courses or []:
        cid, cname = _course_id_name(c)
        if not cid:
            continue
        acts = (activities_by_cid or {}).get(cid) or []
        for act in acts:
            info = classify_activity(act, now_ts=now_ts)
            if not info:
                continue
            title = str(act.get("title") or act.get("name") or "").strip()
            k = (cid, title)
            if k in seen:
                continue
            seen.add(k)
            out.append({
                "course_id": cid,
                "course": cname,
                "platform": "雨课堂",
                "name": title,
                "kind": info["kind"],
                "start": info["start"],
                "due": info["due"],
                "status": info["status"],
                "score": info["score"],
            })
    return out


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def build_grade_rows(courses, grade_payloads=None, activities_by_cid=None):
    """把雨课堂成绩接口与学习日志得分汇总为兼容 grades_stat.build() 的课程列表。"""
    rows = []
    grade_payloads = grade_payloads or {}
    activities_by_cid = activities_by_cid or {}

    for c in courses or []:
        cid, cname = _course_id_name(c)
        if not cid:
            continue
        gdata = grade_payloads.get(cid)
        items = []
        total = None

        if isinstance(gdata, dict):
            raw_items = gdata.get("items") or gdata.get("score_items") or gdata.get("list") or []
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                iname = str(it.get("name") or it.get("title") or "").strip()
                if not iname:
                    continue
                weight = _f(it.get("weight") or it.get("proportion"), 0.0)
                score = _f(it.get("score") if it.get("score") is not None else it.get("value"), 0.0)
                weighted = _f(it.get("weighted") if it.get("weighted") is not None else it.get("weighted_score"),
                              round(score / 100.0 * weight, 2) if weight else 0.0)
                items.append({
                    "name": iname,
                    "weight": "%g%%" % weight if weight else "—",
                    "weight_v": weight,
                    "score": "%.2f" % score,
                    "score_v": round(score, 2),
                    "done": _safe_int(it.get("done"), 0),
                    "weighted": "%.2f" % weighted,
                    "weighted_v": round(weighted, 2),
                })
            if gdata.get("total") is not None:
                total = round(_f(gdata.get("total")), 2)

        # 若官方总评接口未返回明细，则从学习日志的已批改/已完成项做透明汇总（不虚构 0 分）
        if not items:
            acts = activities_by_cid.get(cid) or []
            graded_scores = []
            hw_done = 0
            hw_total = 0
            cw_done = 0
            cw_total = 0
            att_done = 0
            att_total = 0
            for act in acts:
                try:
                    atype = int(act.get("type")) if act.get("type") is not None else -1
                except (TypeError, ValueError):
                    atype = -1
                title = str(act.get("title") or act.get("name") or "").strip()
                info = classify_activity(act)
                if info:
                    hw_total += 1
                    if info["status"] in ("已提交", "已批改"):
                        hw_done += 1
                    if info["score"] != "":
                        try:
                            graded_scores.append(float(info["score"]))
                        except ValueError:
                            pass
                elif atype == 2:
                    # 测试题类课件（整份是题、翻页刷不动）不算完成率分母，
                    # 否则分数永远到不了 100%（与 build_progress_items 口径一致）
                    if CH_QUIZ_TITLE_RE.search(title or ""):
                        continue
                    cw_total += 1
                    view = act.get("view") if isinstance(act.get("view"), dict) else {}
                    if view.get("done") or act.get("is_finished"):
                        cw_done += 1
                elif atype == 14:
                    att_total += 1
                    # 同 build_progress_items：缺勤行 is_finished 也是 true，
                    # 有 attend_status 字段时只认它
                    if "attend_status" in act:
                        att_done += 1 if act.get("attend_status") else 0
                    elif act.get("is_finished"):
                        att_done += 1

            if graded_scores:
                avg_s = round(sum(graded_scores) / len(graded_scores), 2)
                items.append({
                    "name": "作业/测验均分",
                    "weight": "—",
                    "weight_v": 0.0,
                    "score": "%.2f" % avg_s,
                    "score_v": avg_s,
                    "done": len(graded_scores),
                    "weighted": "%.2f" % avg_s,
                    "weighted_v": avg_s,
                })
                total = avg_s
            if cw_total > 0:
                cw_pct = round(cw_done * 100.0 / cw_total, 2)
                items.append({
                    "name": "PPT 课件完成率",
                    "weight": "—",
                    "weight_v": 0.0,
                    "score": "%.2f" % cw_pct,
                    "score_v": cw_pct,
                    "done": cw_done,
                    "weighted": "0.00",
                    "weighted_v": 0.0,
                })
            if hw_total > 0 and not graded_scores:
                hw_pct = round(hw_done * 100.0 / hw_total, 2)
                items.append({
                    "name": "作业/考试完成率",
                    "weight": "—",
                    "weight_v": 0.0,
                    "score": "%.2f" % hw_pct,
                    "score_v": hw_pct,
                    "done": hw_done,
                    "weighted": "0.00",
                    "weighted_v": 0.0,
                })
            if att_total > 0:
                att_pct = round(att_done * 100.0 / att_total, 2)
                absent_n = att_total - att_done
                items.append({
                    "name": "课堂出勤率" + ("（缺勤 %d 次）" % absent_n if absent_n else "（全勤）"),
                    "weight": "—",
                    "weight_v": 0.0,
                    "score": "%.2f" % att_pct,
                    "score_v": att_pct,
                    "done": att_done,
                    "weighted": "0.00",
                    "weighted_v": 0.0,
                    "absent": absent_n,
                    "attend": att_total,
                })

        if total is None:
            total = round(sum(x["weighted_v"] for x in items), 2) if items else 0.0

        rows.append({
            "course_id": cid,
            "course": cname,
            "platform": "yuketang",
            "platform_src": "雨课堂接口",
            "total": total,
            "items": items,
        })
    return rows


# ---------------------------------------------------------------- CDP 抓取层
def find_yuketang_tab(port=9222):
    """寻找一个已打开的非登录态雨课堂标签页，返回 (target_dict, origin)。"""
    import cdp
    targets = cdp.list_targets(port) or []
    cands = []
    for t in targets:
        if (t.get("type") or "").lower() != "page":
            continue
        url = str(t.get("url") or "")
        if not HOST_RE.search(url):
            continue
        if not t.get("webSocketDebuggerUrl"):
            continue
        cands.append(t)
    if not cands:
        return None, ""
    non_login = [t for t in cands if not LOGIN_RE.search(str(t.get("url") or ""))]
    pick = non_login[0] if non_login else cands[0]
    p = urllib.parse.urlparse(str(pick.get("url") or ""))
    origin = "%s://%s" % (p.scheme or "https", p.netloc) if p.netloc else "https://www.yuketang.cn"
    return pick, origin


def _fetch_json(c, url):
    expr = (
        "(async function(){"
        "try{"
        "var r=await fetch(%s,{credentials:'include',headers:{'xtbz':'ykt'}});"
        "if(!r.ok) return JSON.stringify({__err:'HTTP '+r.status});"
        "var j=await r.json();"
        "return JSON.stringify(j);"
        "}catch(e){return JSON.stringify({__err:String(e)});}"
        "})()"
    ) % json.dumps(url)
    res = c.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
    val = ((res or {}).get("result") or {}).get("value")
    if not isinstance(val, str) or not val:
        return None, "接口无响应"
    try:
        data = json.loads(val)
    except Exception:
        return None, "返回不是有效 JSON"
    if isinstance(data, dict) and data.get("__err"):
        return None, str(data.get("__err"))
    return data, ""


def _fetch_json_many(c, urls, concurrency=3, timeout=60):
    """浏览器内并发 fetch 多个接口，一次 CDP 往返取回全部结果（P1-7）。

    以前逐课串行 `await fetch`：10 门课 = 21 次 HTTP + 21 次 CDP RTT（3~8 秒）。
    并发度 3：温和不触发雨课堂限流，又吃掉串行空闲等待。
    返回 list，与 urls 一一对应，每项是 (data, err)。
    """
    if not urls:
        return []
    expr = (
        "(async function(){"
        "var urls=%s;"
        "var conc=%d;"
        "var out=new Array(urls.length);"
        "var i=0;"
        "async function one(k){"
        "try{"
        "var r=await fetch(urls[k],{credentials:'include',headers:{'xtbz':'ykt'}});"
        "if(!r.ok){out[k]={__err:'HTTP '+r.status};return;}"
        "out[k]=await r.json();"
        "}catch(e){out[k]={__err:String(e)};}"
        "}"
        "async function worker(){while(true){var k=i++;if(k>=urls.length)return;await one(k);}}"
        "var ws=[];for(var w=0;w<conc&&w<urls.length;w++)ws.push(worker());"
        "await Promise.all(ws);"
        "return JSON.stringify(out.map(function(x){return (x==null)?{__err:'空响应'}:x;}));"
        "})()"
    ) % (json.dumps(urls), max(1, int(concurrency)))
    res = c.call("Runtime.evaluate",
                 {"expression": expr, "returnByValue": True, "awaitPromise": True},
                 timeout=timeout)
    val = ((res or {}).get("result") or {}).get("value")
    if not isinstance(val, str) or not val:
        return [(None, "接口无响应")] * len(urls)
    try:
        arr = json.loads(val)
    except Exception:
        return [(None, "返回不是有效 JSON")] * len(urls)
    if not isinstance(arr, list):
        return [(None, "返回不是列表")] * len(urls)
    out = []
    for i in range(len(urls)):
        data = arr[i] if i < len(arr) else None
        if isinstance(data, dict) and data.get("__err"):
            out.append((None, str(data.get("__err"))))
        elif data is None:
            out.append((None, "空响应"))
        else:
            out.append((data, ""))
    return out


def _parse_courses_resp(data):
    if not isinstance(data, dict):
        return []
    inner = data.get("data")
    if isinstance(inner, dict):
        return inner.get("list") or inner.get("courses") or []
    if isinstance(inner, list):
        return inner
    return data.get("list") or []


def _parse_acts_resp(data):
    if not isinstance(data, dict):
        return []
    inner = data.get("data")
    if isinstance(inner, dict):
        return inner.get("activities") or inner.get("list") or []
    if isinstance(inner, list):
        return inner
    return []


def _collect_from_browser(port=9222, with_grades=False):
    import cdp
    out = {
        "ok": False, "courses_ok": 0, "courses_all": 0,
        "courses": [], "activities": {}, "grade_payloads": {}, "errors": [],
    }
    try:
        v = cdp.version_info(port)
        if not v or not v.get("webSocketDebuggerUrl"):
            out["errors"].append({"course": "雨课堂", "msg": "调试浏览器未开启，请先双击「一键刷课」"})
            return out
    except Exception:
        out["errors"].append({"course": "雨课堂", "msg": "连不上调试浏览器"})
        return out

    tab, origin = find_yuketang_tab(port)
    if not tab:
        out["errors"].append({"course": "雨课堂", "msg": "浏览器里还没打开雨课堂标签页，请先打开并登录雨课堂"})
        return out

    c = cdp.connect(tab["webSocketDebuggerUrl"])
    try:
        cdata, err = _fetch_json(c, "%s/v2/api/web/courses/list?identity=2" % origin)
        if err or not cdata:
            out["errors"].append({"course": "雨课堂", "msg": "读取雨课堂课程列表失败（%s）" % (err or "未登录")})
            return out
        courses = _parse_courses_resp(cdata)
        out["courses"] = courses
        out["courses_all"] = len(courses)
        # P1-7：学习日志/成绩从逐课串行 fetch 改成浏览器内并发 3 批量取，
        # 2 次 CDP 往返拉完（以前 2N+1 次，10 门课要 3~8 秒）。
        need = []
        for cs in courses:
            cid, cname = _course_id_name(cs)
            if not cid:
                continue
            need.append((cid, cname,
                         "%s/v2/api/web/logs/learn/%s?actype=-1&page=0&offset=200&sort=-1" % (origin, cid)))
        aresults = _fetch_json_many(c, [u for _cid, _nm, u in need])
        grade_cids = []
        for (cid, cname, _u), (adata, aerr) in zip(need, aresults):
            if aerr or not adata:
                out["errors"].append({"course": cname, "msg": aerr or "学习日志读取失败"})
                continue
            out["courses_ok"] += 1
            out["activities"][cid] = _parse_acts_resp(adata)
            grade_cids.append(cid)
        if with_grades and grade_cids:
            gresults = _fetch_json_many(
                c, ["%s/v2/api/web/grades/student/%s" % (origin, cid) for cid in grade_cids])
            for cid, (gdata, _gerr) in zip(grade_cids, gresults):
                if isinstance(gdata, dict) and isinstance(gdata.get("data"), dict):
                    out["grade_payloads"][cid] = gdata.get("data")
        out["ok"] = True
        return out
    finally:
        try:
            c.ws.close()
        except Exception:
            pass


def sync_todos(port=9222):
    """抓取雨课堂所有课程的作业/考试待办与截止时间。

    course_ids = 这次**成功读到学习日志**的课程号。调用方（hw.sync）必须用它
    判断「这门的待办是被抓过了」—— 以前只按有 todo 的行来判断，于是某门课
    所有作业都交完、这次一条待办都没返回时，cids 不在白名单里，上一次自动抓
    进来的旧待办就永远留着了（显示"还没交"，点进去发现早交了）。
    """
    raw = _collect_from_browser(port=port, with_grades=False)
    items = extract_todos(raw["courses"], raw["activities"])
    return {
        "ok": raw["ok"],
        "courses_ok": raw["courses_ok"],
        "courses_all": raw["courses_all"],
        "items": items,
        "course_ids": [str(k) for k in (raw.get("activities") or {}).keys()],
        "errors": raw["errors"],
    }


def fetch_grades(port=9222):
    """抓取雨课堂所有课程的成绩与考核项明细。"""
    raw = _collect_from_browser(port=port, with_grades=True)
    rows = build_grade_rows(raw["courses"], raw["grade_payloads"], raw["activities"])
    return {
        "ok": raw["ok"],
        "courses_ok": raw["courses_ok"],
        "courses_all": raw["courses_all"],
        "courses": rows,
        "errors": raw["errors"],
    }


def build_progress_items(courses, activities_by_cid):
    """把雨课堂课程与活动列表转为看板课程板块与任务树结构。

    任务带 chapter 字段（parse_chapter 从标题抠的章号，0=未知）；
    type=14 考勤行进 tasks 并统计 absent（缺勤次数），看板/成绩页要用。
    """
    items = []
    for c in courses or []:
        cid, cname = _course_id_name(c)
        if not cid:
            continue
        t_obj = c.get("teacher") if isinstance(c.get("teacher"), dict) else {}
        teacher = str(t_obj.get("name") or "").strip() or "—"
        acts = (activities_by_cid or {}).get(cid) or []
        tasks = []
        ppt_done = 0
        ppt_total = 0
        manual_cnt = 0
        absent_cnt = 0
        attend_cnt = 0
        for act in acts:
            if not isinstance(act, dict):
                continue
            title = str(act.get("title") or act.get("name") or "").strip()
            if not title:
                continue
            try:
                atype = int(act.get("type")) if act.get("type") is not None else -1
            except (TypeError, ValueError):
                atype = -1
            chapter = parse_chapter(title)
            if atype == 2:
                view = act.get("view") if isinstance(act.get("view"), dict) else {}
                cnt = _safe_int(act.get("count"), 0)
                depth = _safe_int(view.get("depth"), 0)
                done = bool(view.get("done") or act.get("is_finished") or (cnt > 0 and depth >= cnt))
                label = "%s（%d/%d页）" % (title, depth, cnt) if cnt > 0 else title
                # 整份是题目的课件（测试题/习题/作业…）翻页刷没有意义，标人工别卡进度
                if CH_QUIZ_TITLE_RE.search(title):
                    if not done:
                        manual_cnt += 1
                    tasks.append({
                        "name": label,
                        "state": "done" if done else "manual",
                        "reason": "测验类课件，需人工完成",
                        "kind": "测验",
                        "done": done,
                        "chapter": chapter,
                    })
                    continue
                ppt_total += 1
                if done:
                    ppt_done += 1
                state = "done" if done else ("in_progress" if depth > 0 else "pending")
                tasks.append({
                    "name": label,
                    "state": state,
                    "kind": "ppt",
                    "done": done,
                    "chapter": chapter,
                })
                continue
            if atype == 14:
                # 课堂考勤：attend_status=True 已签到 / False 缺勤。
                # 别用 is_finished 兜底——实测缺勤行 is_finished 也是 true（2026-12-12），
                # 只有 attend_status 字段真实反映签到与否。
                attend_cnt += 1
                if "attend_status" in act:
                    attended = bool(act.get("attend_status"))
                else:
                    attended = bool(act.get("is_finished"))
                if not attended:
                    absent_cnt += 1
                tasks.append({
                    "name": "[考勤] %s" % title,
                    "state": "done" if attended else "absent",
                    "reason": "" if attended else "课堂缺勤",
                    "kind": "考勤",
                    "done": attended,
                    "chapter": chapter,
                })
                continue
            info = classify_activity(act)
            if info:
                done_hw = info["status"] in ("已提交", "已批改")
                if not done_hw:
                    manual_cnt += 1
                tasks.append({
                    "name": "[%s] %s" % (info["kind"], title),
                    "state": "done" if done_hw else "manual",
                    "reason": "雨课堂%s，需人工完成" % info["kind"],
                    "kind": info["kind"],
                    "done": done_hw,
                    "chapter": chapter,
                })
        pct = round(ppt_done * 100 / ppt_total) if ppt_total > 0 else 0
        items.append({
            "id": cid,
            "name": cname,
            "teacher": teacher,
            "done": ppt_done,
            "total": ppt_total,
            "pct": pct,
            "manual": manual_cnt,
            "absent": absent_cnt,
            "attend": attend_cnt,
            "tasks": tasks,
        })
    return items


def fetch_progress(port=9222):
    """抓取雨课堂所有课程的 PPT 课件与作业任务树进度。

    ok_ids = 这次真正读到学习日志的课程号。调用方必须拿它做合并：换页/导航那
    一瞬间单门课的日志请求很容易失败，build_progress_items 仍会给它产出一条
    total=0 的空记录，直接覆盖缓存的话看板上那门课会瞬间变成「0 未刷」
    （用户看到的就是「驱动换页时进度显示未刷」）。
    """
    raw = _collect_from_browser(port=port, with_grades=False)
    items = build_progress_items(raw["courses"], raw["activities"])
    return {
        "ok": raw["ok"],
        "courses_ok": raw["courses_ok"],
        "courses_all": raw["courses_all"],
        "items": items,
        "ok_ids": [str(k) for k in (raw.get("activities") or {}).keys()],
        "errors": raw["errors"],
    }

