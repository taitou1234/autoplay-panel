#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台能力表 + 从已登录浏览器补课程信息。

为什么要单独一张能力表：
    界面必须如实说「哪些数据是真抓的、哪些平台根本没接」，不能把「没读到成绩」
    显示成 0 分，也不能假装所有平台都有成绩页。CAPS 是唯一的口径来源。

抓取范围（2026-11-15 明确）：
    uooc      成绩页 / 作业页 / 课程列表 —— 已实测（grades.py、hw.py）
    chaoxing  只从已登录浏览器的标签页读课程名 / 课程 ID / 平台归属，
              以及 tasks.json 里驱动扫出来的目录节点 —— 这两条是本地既有数据。
              **成绩页、作业页结构没有实测，不猜**，所以 grade_page/hw_page = False。
    zhihuishu / yuketang  只登记名字，未接入。

优先级见 academic.POLICY。本模块不做写盘、不 spawn 浏览器、不改用户标签页。
浏览器不在时返回结构化错误，由 academic 转成一句人话提示。
"""
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))

CAPS = {
    "uooc": {"name": "优课", "grade_page": True, "hw_page": True,
             "course_list": True, "verified": True,
             "note": "成绩页、作业页都实测过，直接抓"},
    "chaoxing": {"name": "学习通", "grade_page": False, "hw_page": False,
                 "course_list": "tasks", "verified": False,
                 "note": "课程信息来自课程目录 / 浏览器标签；成绩页和作业页没实测，不猜结构"},
    "zhihuishu": {"name": "智慧树", "grade_page": False, "hw_page": False,
                  "course_list": False, "verified": False,
                  "note": "只登记，未接入"},
    "yuketang": {"name": "雨课堂", "grade_page": True, "hw_page": True,
                 "course_list": True, "verified": False,
                 "note": "支持 PPT 课件刷课，并从已登录雨课堂页面读取作业/考试待办与成绩"},
}

HOST_PAT = [
    (re.compile(r"chaoxing\.com|edu\.cn/star3", re.I), "chaoxing"),
    (re.compile(r"uooc\.net\.cn|uooc\.unipus", re.I), "uooc"),
    (re.compile(r"zhihuishu\.com", re.I), "zhihuishu"),
    (re.compile(r"yuketang\.(?:cn|com)", re.I), "yuketang"),
]
CID_RE = re.compile(r"(?:courseId|courseid|course_id|clazzid|classId|course/)[=/]?(\d{4,14})", re.I)
TITLE_CLEAN = re.compile(r"\s*[-_|]\s*(学习通|超星|优课|智慧树|雨课堂|课程中心|个人中心).*$")

# 只认通用容器 + 标题，不写死某个站点的 DOM 路径（未实测的站点不猜结构）
COURSE_JS = r"""(function(){
  var sels=['.course-name','.courseName','#courseName','.course_title',
            '.course-title','h1.course','.tit','h1'];
  for (var i=0;i<sels.length;i++){
    var e=document.querySelector(sels[i]);
    if(e && (e.innerText||'').trim()) return (e.innerText||'').trim().slice(0,80);
  }
  return (document.title||'').trim().slice(0,80);
})()"""


def platform_of_url(url):
    u = str(url or "")
    for rx, key in HOST_PAT:
        if rx.search(u):
            return key
    return ""


def caps():
    """给界面用：平台能力 + 是否实测，绝不把未接入说成已接入。"""
    return [dict(key=k, **v) for k, v in CAPS.items()]


def _ev(c, expr):
    try:
        r = c.call("Runtime.evaluate",
                   {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if r and not r.get("exceptionDetails"):
            return (r.get("result") or {}).get("value")
    except Exception:
        return None
    return None


def _browser_ok(port):
    try:
        import cdp
        v = cdp.version_info(port)
        return bool(v and v.get("webSocketDebuggerUrl"))
    except Exception:
        return False


def from_browser(port=9222, limit=12, timeout=12.0):
    """从已登录浏览器读课程信息。只读标签页，不新建、不切换、不改动。

    返回 {ok, browser, courses:[{name,course_id,platform,url,src}],
          errors:[{msg,action}], at, verified:False}

    未实测声明：本会话 9222 不通（浏览器没开），这个函数没有在真站跑过。
    由用户双击「一键刷课」拉起浏览器后，点看板的「刷新」才会真的走到这里。
    """
    out = {"ok": False, "browser": False, "courses": [], "errors": [],
           "at": time.strftime("%Y-%m-%d %H:%M:%S"), "verified": False}
    if not _browser_ok(port):
        out["errors"].append({
            "msg": "刷课用的浏览器没开，读不到平台课程信息",
            "action": "双击「一键刷课」把浏览器拉起来，再回来点刷新"})
        return out
    out["browser"] = True
    try:
        import cdp
        targets = cdp.list_targets(port)
    except Exception as e:
        out["errors"].append({"msg": "连不上浏览器（%s）" % str(e)[:60],
                             "action": "关掉刷课程序再双击「一键刷课」"})
        return out
    pages = [t for t in (targets or [])
             if (t.get("type") or "").lower() == "page" and t.get("webSocketDebuggerUrl")]
    seen = set()
    end = time.time() + timeout
    for t in pages:
        if time.time() > end or len(out["courses"]) >= limit:
            break
        url = str(t.get("url") or "")
        key = platform_of_url(url)
        if not key:
            continue
        ws = t.get("webSocketDebuggerUrl")
        try:
            c = cdp.connect(ws)
        except Exception:
            continue
        try:
            title = str(_ev(c, COURSE_JS) or "") or str(t.get("title") or "")
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
        title = TITLE_CLEAN.sub("", title).strip()
        cid = ""
        m = CID_RE.search(url)
        if m:
            cid = m.group(1)
        if not title and not cid:
            continue
        ck = (key, cid, title[:30])
        if ck in seen:
            continue
        seen.add(ck)
        out["courses"].append({
            "name": title or ("课程 %s" % cid), "course_id": cid,
            "platform": key, "platform_name": CAPS.get(key, {}).get("name", key),
            "url": url[:180], "src": "browser", "verified": False,
        })
    out["ok"] = True
    if not out["courses"]:
        out["errors"].append({
            "msg": "浏览器开着，但没找到优课 / 学习通 / 雨课堂的课程页",
            "action": "在浏览器里打开一门课，再回来点刷新"})
    return out


def status(port=9222):
    """来源状态：浏览器在不在、每个平台能不能读到成绩 / 作业。"""
    b = _browser_ok(port)
    return {
        "ok": True, "browser": b, "port": port,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "platforms": caps(),
        "msg": "浏览器在线" if b else "浏览器没开（双击「一键刷课」后这里会变绿）",
        "action": "" if b else "双击「一键刷课」",
    }


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--caps":
        print(json.dumps(caps(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(from_browser(), ensure_ascii=False, indent=2))
