#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优课「成绩」解析 + 分课程讨论分值推算。

为什么单独一个文件：讨论刷多少条，取决于这门课讨论项的分值规则，
而每门课的权重/单条分值都不一样（实测 1206288713 权重5、每条10分；
1249260683 权重10、历史4条只累计到4.00分）。所以规则必须按课程分开存。

实测依据（2026-11-10，课程 1206288713）：
    完成数 0 → 平均分数 0.00  → 加权 0.00
    完成数 1 → 平均分数 10.00 → 加权 0.50
    完成数 2 → 平均分数 20.00 → 加权 1.00
页面把「累计得分」写在了「平均分数」这一列里。加权公式是：
    加权得分 = 累计得分 / 100 × 权重
课程总分 = 各考核项加权得分之和。

用法：
    python3 grades.py                     # 打印我所有课程的成绩表 + 讨论还差几条
    python3 grades.py 1206288713          # 只看某门课
    python3 grades.py --set 1206288713 per_post=10   # 手动指定单条分值
    python3 grades.py --json              # 机器可读
"""
import copy
import json
import math
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discuss                                                  # noqa: E402
try:
    import sysplat                                             # noqa: E402
except Exception:                                               # 单文件拷出去跑也能用
    sysplat = None

# ---- 成绩缓存（2026-11-12）-------------------------------------------------
# 以前看板点「只读成绩」读一遍、点「开始自动发表」再逐课读一遍，
# 一门课约 15 秒，3 门课就白等 45 秒。现在同一份结果留在内存里给下一位用，
# 谁能用、能用多久由调用方用 max_age 决定（None = 不用缓存、照旧重抓）。
_CACHE = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(ids):
    return tuple(sorted(str(x) for x in ids)) if ids else None


def cache_age(ids=None):
    """缓存里这份成绩是多少秒前真正从成绩页读的；没有缓存返回 None。

    注意算的是「真读」的时间，不是「最近一次更新」的时间：
    发完帖后我们会按已发条数把缓存往前推（cache_advance），那份数据
    最久只能信 grades_reuse_sec；到点必须重读一次把偏差纠回来。
    """
    with _CACHE_LOCK:
        c = _CACHE.get(_cache_key(ids))
        if not c:
            return None
        return time.time() - float(c.get("read_at") or c.get("ts") or 0)


def cache_clear():
    """成绩变了（发过帖）就把缓存作废，别拿旧分数骗人。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _recalc_plan(p):
    """按缓存里的已发条数/累计分重算计划字段（不碰浏览器）。

    只用于「发完帖把缓存往前推」：差额、还差几条、是否满分都跟着更新，
    免得下一轮拿着上一轮的旧差额又多发一遍。
    """
    cap = float(p.get("cap") or 100)
    weight = float(p.get("weight") or 0)
    done = int(p.get("done") or 0)
    score = min(cap, max(0.0, float(p.get("score") or 0)))
    per = float(p.get("per_post") or 0) or 1.0
    p["done"] = done
    p["score"] = round(score, 2)
    p["weighted"] = round(score / 100.0 * weight, 2)
    p["weighted_max"] = round(cap / 100.0 * weight, 2)
    if weight <= 0 or p.get("unweighted"):
        p["unweighted"] = True
        p["left_score"] = 0.0
        p["need_posts"] = 0
        p["target_posts"] = 0
        p["full"] = True
        return p
    p["unweighted"] = False
    left = max(0.0, cap - score)
    p["left_score"] = round(left, 2)
    p["need_posts"] = int(math.ceil(left / per))
    p["full"] = left <= 0
    part = int(p.get("participate_posts") or 5)
    if p.get("policy") == "participate":
        p["target_posts"] = max(0, min(p["need_posts"], part - done))
    else:
        limit = int(p.get("auto_full_limit") or 200)
        p["target_posts"] = p["need_posts"]
        if limit > 0 and p["target_posts"] > limit:
            p["target_posts"] = limit
    return p


def cache_advance(courses):
    """一轮发完，把缓存里的成绩按「已发条数」往前推（不发浏览器）。

    这样下一轮启动可以接着用这份成绩，不用再花每门约 15 秒重读。
    数字来源和看板进度条完全一致：本轮已确认提交的条数 × 单条分值。
    最多信到 grades_reuse_sec（默认 15 分钟）为止，之后照旧真读一次。
    """
    bump = {}
    for c in courses or []:
        cid = str(c.get("course_id") or "")
        if cid and int(c.get("posted") or 0) > 0:
            bump[cid] = c
    if not bump:
        return 0
    n = 0
    with _CACHE_LOCK:
        for entry in _CACHE.values():
            for r in entry.get("rows") or []:
                b = bump.get(str(r.get("course_id") or ""))
                p = r.get("discuss")
                if not b or not p:
                    continue
                posted = int(b.get("posted") or 0)
                per = float(p.get("per_post") or 0)
                # done 用本轮结束时的条数（done0 + 已发），比缓存里的旧值准
                p["done"] = int(b.get("done") if b.get("done") is not None
                                else (p.get("done") or 0))
                p["score"] = round(float(p.get("score") or 0) + posted * per, 2)
                _recalc_plan(p)
                n += 1
            entry["ts"] = time.time()          # 数据已经推到本轮结束
            entry["advanced"] = True
    return n


def cache_advanced(ids=None):
    """这份缓存是不是「按已发条数推过」的（界面上要说清楚，别冒充刚读的）。"""
    with _CACHE_LOCK:
        c = _CACHE.get(_cache_key(ids))
    return bool(c and c.get("advanced"))


# 课程名兜底：课程列表卡片的 innerText 前 40 字会带上「待完成作业: 5 待完成测验: 13」，
# 直接当课名显示等于没有名字（2026-11-12 看板上就是这种情况）。
_NAME_NOISE = re.compile(r"^(?:待完成(?:作业|测验)[:：]\s*\d+\s*)+")


def clean_name(s):
    t = _NAME_NOISE.sub("", (s or "").strip())
    # 卡片文字还带着「郑艳君（ 湖北工程学院）」这种老师+学校，课名在它前面。
    t = re.sub(r"\s+\S{2,6}\s*[（(][^）)]*[）)]\s*$", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    # 2026-11-12：30 字会把「计算机网络 (2026秋季-湖工公选课) (业余学习，不提供学分)」
    # 截在「不提供」上，看着难受。界面是两行显示，42 字放得下。
    return t[:42]

HERE = discuss.HERE
CONF_PATH = os.path.join(HERE, "grades.json")
HIST_PATH = os.path.join(HERE, "grades_hist.json")
RESULT_URL = "https://www.uooc.net.cn/home/course/%s#/result"
MY_COURSES_URL = discuss.MY_COURSES_URL
COURSES_JS = discuss._COURSES_JS

ROWS_JS = r"""
(function(){
  var o=[];
  document.querySelectorAll('tr').forEach(function(t){
    var x=(t.innerText||'').replace(/\s+/g,' ').trim();
    if(x) o.push(x);
  });
  return JSON.stringify(o);
})()
"""

# 成绩表列顺序：考核项 权重 任务数 完成数 平均分数 完成进度 加权得分
COLS = ["name", "weight", "task_num", "done_num", "score", "progress", "weighted"]


def _num(s):
    try:
        return float(str(s).replace("%", "").strip())
    except Exception:
        return None


def parse(rows):
    """把成绩表文本行解析成结构化数据。

    返回 {"items": [...], "total": float, "by_name": {名字: item}}
    """
    items, total = [], None
    for raw in rows:
        t = (raw or "").strip()
        if not t:
            continue
        if t.startswith("考核项"):
            continue
        if t.startswith("当前得分"):
            parts = t.split()
            if parts:
                total = _num(parts[-1])
            continue
        parts = t.split()
        if len(parts) < 7:
            continue
        name = parts[0]
        it = {"name": name}
        for i, key in enumerate(COLS[1:], start=1):
            it[key] = parts[i] if i < len(parts) else ""
        it["weight_v"] = _num(it["weight"])
        it["score_v"] = _num(it["score"])
        it["weighted_v"] = _num(it["weighted"])
        done = _num(it["done_num"])
        it["done_v"] = int(done) if done is not None else None
        items.append(it)
    by_name = {it["name"]: it for it in items}
    if total is None:
        total = round(sum((it["weighted_v"] or 0) for it in items), 2)
    return {"items": items, "total": total, "by_name": by_name}


# ---- 配置：每门课独立规则 --------------------------------------------------
DEFAULT_CONF = {
    # 讨论累计分的册顶。实测发到 100 即满（页面公式 累计/100×权重）。
    "cap": 100,
    # 单条讨论给出的累计分。None = 自动从历史采样里推。
    "per_post": None,
    # 单条分也不会低于这个值，防止采样偶发 0 分把计划算飞
    "min_per_post": 1,
    # ---- 刷多少条：满档 / 参与档 --------------------------------------------
    # full        = 照差额刷满（auto 也落到这里）
    # participate = 只保证参与（累计发到 participate_posts 条就停），要按课显式配
    # auto        = 同 full：条数多少不构成「刷屏」证据，只认成绩页差额
    # 实测 1249260683 每条只 +1 分、刷满要 94 条 —— 那是平台规定的量，
    # 现在照发。真异常的判定在 discuss_cycle.SpamGuard（节奏/复读/超量）。
    "policy": "auto",
    # 单轮上限：一次启动最多连发多少条，防算错时跑几千条；不是刷屏阈值。
    "auto_full_limit": 200,
    "participate_posts": 5,
}


def load_conf():
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {"courses": {}, "default": dict(DEFAULT_CONF)}


def _write_json_atomic(path, data, indent=2):
    """先写同目录临时文件再原子替换。

    以前直接 open(目标,"w")：写到一半断电/崩溃就留下半截 JSON，读回来
    `except → 默认值`，用户手设的单条分值和历史成绩会静默变回「没配过」。
    """
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
        if sysplat is not None:
            sysplat.replace_retry(tmp, path)
        else:
            os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def save_conf(d):
    _write_json_atomic(CONF_PATH, d, indent=2)


def course_rule(conf, course_id):
    """取某门课的规则：课程级 > 全局默认。"""
    base = dict(DEFAULT_CONF)
    base.update(conf.get("default") or {})
    base.update((conf.get("courses") or {}).get(str(course_id)) or {})
    return base


def hist_read():
    try:
        with open(HIST_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def hist_write(d):
    try:
        _write_json_atomic(HIST_PATH, d, indent=2)
    except Exception:
        pass


AUTO_NAMES_PATH = os.path.join(discuss.HERE, "course_names_auto.json")


def names_auto_read():
    """自动抓到的课名（页面上的真名），用来在下次抓不到时兜底。"""
    try:
        with open(AUTO_NAMES_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def names_auto_write(d):
    tmp = AUTO_NAMES_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        discuss._replace_atomic(tmp, AUTO_NAMES_PATH)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def local_names():
    """本地课程名表，后读的覆盖先读的：
         courses.json（超星扫到的） → course_names_auto.json（上一次从页面抓到的真名）
         → course_names.json（手工登记，优先级最高）

    只取「键是数字、值是字符串」的项，course_names.json 里那两条说明/例子不会被当成课程。
    """
    out = {}
    for fn in ("courses.json", "course_names_auto.json", "course_names.json"):
        try:
            with open(os.path.join(HERE, fn), "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            k = str(k)
            if k.isdigit() and isinstance(v, str) and v.strip():
                out[k] = v.strip()
    return out


def infer_per_post(hist, course_id, item):
    """从两次采样推单条分值：完成数 +1 且累计分涨了 Δ，就记下 Δ。

    这是唯一有实证的推法，推不出来就返回 None（不猜）。
    """
    cid = str(course_id)
    done, score = item.get("done_v"), item.get("score_v")
    if done is None or score is None:
        return None
    prev = (hist.get(cid) or {})
    hist[cid] = {"done": done, "score": score}
    if prev.get("done") is not None and done > prev["done"] and score > prev.get("score", 0):
        delta_posts = done - prev["done"]
        delta_score = score - prev.get("score", 0)
        if delta_posts > 0 and delta_score > 0:
            return round(delta_score / delta_posts, 2)
    return None


def plan_discuss(course_id, item, conf, hist=None):
    """算：这门课讨论现在多少分、满分多少、还差几条。"""
    rule = course_rule(conf, course_id)
    cap = float(rule.get("cap") or 100)
    weight = item.get("weight_v") or 0.0
    score = item.get("score_v") or 0.0
    done = item.get("done_v") or 0

    per_post = rule.get("per_post")
    src = "课程配置"
    if per_post is None and hist is not None:
        per_post = infer_per_post(hist, course_id, item)
        src = "实测差值" if per_post else ""
    if per_post is None and done > 0 and score > 0:
        # 累加制下，「累计分 / 已发条数」就是单条分值。
        # 实测：2 条 → 20.00 → 10/条；另一门 4 条 → 4.00 → 1/条。
        per_post = round(score / done, 2)
        src = "累计均摊"
    if per_post is None:
        per_post = rule.get("min_per_post") or 1
        src = "兜底下限"
    if per_post and per_post < (rule.get("min_per_post") or 1):
        per_post = rule.get("min_per_post") or 1

    left_score = max(0.0, cap - score)
    need = int(math.ceil(left_score / per_post)) if per_post else None

    # 权重 <= 0 的课程不计入课程总分（如讨论权重 0%）：
    # 直接标记 unweighted=True、need_posts=0、target_posts=0、full=True，
    # 防止在「全部课程 + 进度少的先」排序时排到真正需要刷分的课前面。
    if weight <= 0:
        return {
            "course_id": str(course_id),
            "weight": weight,
            "unweighted": True,
            "done": done,
            "score": score,
            "cap": cap,
            "per_post": per_post,
            "per_post_src": src,
            "weighted": 0.0,
            "weighted_max": 0.0,
            "left_score": 0.0,
            "need_posts": 0,
            "target_posts": 0,
            "policy": "skip",
            "policy_auto": str(rule.get("policy") or "auto").lower() == "auto",
            "participate_posts": int(rule.get("participate_posts") or 5),
            "auto_full_limit": int(rule.get("auto_full_limit") or 200),
            "full": True,
        }

    # 刷多少条：只认成绩页差额，不再因为「条数多」降成参与档。
    #
    # 2026-11-12 改：以前 policy=auto 遇到差额 > auto_full_limit（30 条）就
    # 自动降成参与档，理由是「刷 94 条等于刷屏」。但有的课讨论满分本来就要求
    # 100 条（单条 1 分），那是平台规定的量，不是脚本在刷屏 —— 按条数判会把
    # 正常任务砍掉。现在：
    #   participate = 用户显式要求「只保证参与」（grades.json 里按课配）
    #   full        = 照差额发（auto 和 full 都落到这里）
    # auto_full_limit 的语义改成「单轮上限」：一次启动最多连发多少条，
    # 只为防算错时一口气跑几千条；超出的下一轮接着发，不降档。
    policy = str(rule.get("policy") or "auto").lower()
    limit = int(rule.get("auto_full_limit") or 200)
    part = int(rule.get("participate_posts") or 5)
    if policy == "participate":
        target = max(0, min(need or 0, part - done))
    else:
        policy = "full"
        target = need or 0
        if limit > 0 and target > limit:
            target = limit

    return {
        "course_id": str(course_id),
        "weight": weight,
        "unweighted": False,
        "done": done,
        "score": score,
        "cap": cap,
        "per_post": per_post,
        "per_post_src": src,
        "weighted": round(score / 100.0 * weight, 2),
        "weighted_max": round(cap / 100.0 * weight, 2),
        "left_score": round(left_score, 2),
        # need_posts = 刷满还差几条（只用于显示），target_posts = 本轮实际打算发几条
        "need_posts": need,
        "target_posts": target,
        "policy": policy,
        "policy_auto": str(rule.get("policy") or "auto").lower() == "auto",
        "participate_posts": part,
        "auto_full_limit": limit,
        "full": left_score <= 0,
    }


def _grade_rows_ready(rows):
    """这一批 tr 文本里已经出现成绩表了吗（有考核项就算渲染完了）。

    判据用 parse 出来的 items，而不是「有没有 tr」：优课页面导航壳子里也有表格，
    只数行数会在成绩还没渲染时就说"好了"，读回一堆空行。
    """
    try:
        return bool(parse(rows)["items"])
    except Exception:
        return False


_ROWS_WAIT = 8.0    # 单次等成绩表出现的上限（秒）；测试里会调小，别写死进函数默认值


def _wait_rows(port, timeout=None, poll=0.35):
    """导航/刷新后轮询，直到成绩表出现或超时。返回最后一次读到的行。

    以前是 sleep(6) + reload + sleep(8) 硬等 14 秒（每门课，读空还要再来两轮）。
    实测页面 1~2 秒就渲染完了，剩下 12 秒纯等。轮询后正常课 1~2 秒返回。
    导航瞬间 evaluate 可能因为 context 被销毁而抛错，这里逐次吞掉重试。
    """
    deadline = time.time() + float(_ROWS_WAIT if timeout is None else timeout)
    rows = []
    while True:
        time.sleep(poll)
        try:
            raw = discuss._ev(port, ROWS_JS) or "[]"
            got = json.loads(raw)
            if isinstance(got, list) and got:
                rows = got
                if _grade_rows_ready(got):
                    return got
        except Exception:
            pass
        if time.time() >= deadline:
            return rows


def read_rows(port, course_id, force_reload=False):
    """读一门课的成绩表行。

    force_reload=True：已经在成绩页、要拿服务端最新算分时用（发完帖回读）。
    以前每次无条件 reload；现在只在首屏没渲染或 force_reload 时才刷，
    否则等同 URL 复用时读到的是旧 DOM，回读分数会一直是旧值。
    """
    discuss._ev(port, "location.href=%s" % json.dumps(RESULT_URL % course_id))
    rows = _wait_rows(port)
    if not force_reload and rows and _grade_rows_ready(rows):
        return rows
    # 首屏没渲染出来（Angular 偶发白页）或调用方要最新值：刷新一次再等
    try:
        discuss._ev(port, "location.reload()")
    except Exception:
        pass
    rows = _wait_rows(port)
    return rows


def read_course(port, course_id, force_reload=False):
    # 成绩页是 Angular 异步渲染，没加载完时 tr 是空的 —— 空行 parse 出来
    # 会变成 total=0/items=[] 的假「0 分课」（2026-11-14 审计实测）。
    # 读到空就重试，最多 3 次；仍为空就打 read_empty 标记，
    # 上游 all_courses 不缓存它、grades_stat 不统计它。
    d = {"items": [], "total": 0, "by_name": {}}
    for _try in range(3):
        rows = read_rows(port, course_id, force_reload=force_reload)
        d = parse(rows)
        if d["items"]:
            break
        if _try < 2:
            # read_rows 内部已经轮询过 8+8 秒，这里不再叠加 sleep(5)：
            # 三轮空读本来就是"这课没成绩页"的信号，多等 5 秒只是拖时间。
            pass
    d["course_id"] = str(course_id)
    d["read_empty"] = not d["items"]
    return d


def read_until_changed(port, course_id, want_done, tries=3, gap=20):
    """发完一条后等成绩页刷新。

    实测：提交后 10 秒内成绩页可能还是旧值（服务端异步算分），
    所以按「完成数是否达到预期」轮询，而不是读一次就信。
    返回 (成绩, 是否达到预期)
    """
    import time as _t
    d = None
    for i in range(max(1, tries)):
        # 必须强制刷新：URL 不变时不会重新导航，读到的是旧 DOM（旧分数），
        # 会让「发完等分数变」永远等不到。
        d = read_course(port, course_id, force_reload=True)
        it = d["by_name"].get("讨论")
        got = None
        if it:
            got = it.get("done_v")
        if got is not None and want_done is not None and got >= want_done:
            return d, True
        if i + 1 < tries:
            _t.sleep(gap)
    return d, False


_COURSES_WAIT = 8.0  # 等「我的课程」列表出现的上限（秒）；测试里会调小


def _wait_courses(port, timeout=None, poll=0.35):
    """跳到「我的课程」页后轮询课程列表（复用 discuss.wait_courses）。

    以前固定 sleep(6) 再读一次：页面快时白等 5 秒多，页面慢时 6 秒又未必够。
    """
    return discuss.wait_courses(
        port, timeout=_COURSES_WAIT if timeout is None else timeout, poll=poll)


def all_courses(port=None, ids=None, max_age=None):
    """读所有课程的讨论成绩。max_age=秒数 时，缓存够新就直接复用、不碰浏览器。

    返回值与以前一致（列表，每项含 course / discuss）。
    """
    key = _cache_key(ids)
    if max_age is not None and max_age > 0:
        with _CACHE_LOCK:
            c = _CACHE.get(key)
        if c and (time.time() - c["ts"]) <= max_age:
            return copy.deepcopy(c["rows"])
    port = port or discuss.cdp_port()
    names = local_names()
    # 读成绩要逐课跳成绩页，读完把标签页放回原来的地址 ——
    # 否则用户点完「只读成绩」再点「自动回复」就会报「没找到讨论输入框」。
    try:
        back = discuss._ev(port, "location.href") or ""
    except Exception:
        back = ""
    try:
        if not ids:
            discuss._ev(port, "location.href=%s" % json.dumps(MY_COURSES_URL))
            items = _wait_courses(port)
            ids = [x["id"] for x in items]
            # 页面上的课名补进名字表（本地表里手工登记过的优先，不覆盖）
            # 抓到的真名顺手落盘（course_names_auto.json）：
            # 下次页面抓不到名字时还能显示人话，而不是「课程 1206288713」。
            auto = names_auto_read()
            for x in items:
                nm = clean_name(x.get("name") or "")
                if nm and not names.get(str(x["id"])):
                    names[str(x["id"])] = nm
                if nm and auto.get(str(x["id"])) != nm:
                    auto[str(x["id"])] = nm
            if auto:
                names_auto_write(auto)
        conf = load_conf()
        hist = hist_read()
        out = []
        for cid in ids:
            d = read_course(port, cid)
            item = d["by_name"].get("讨论")
            plan = plan_discuss(cid, item, conf, hist) if item else None
            out.append({"course_id": cid, "course": names.get(str(cid), ""),
                        "total": d["total"], "items": d["items"], "discuss": plan,
                        "read_empty": bool(d.get("read_empty"))})
        hist_write(hist)
        # 空结果不进缓存：课程列表没加载出来时 ids 会是空的，
        # 那种「0 门课」要是被缓存住，后面十五分钟都会显示没课可发。
        # 单课读空（read_empty）同理：假 0 分课不进缓存，下次照旧真读。
        cacheable = [r for r in out if not r.get("read_empty")]
        if cacheable:
            with _CACHE_LOCK:
                now = time.time()
                _CACHE[key] = {"ts": now, "read_at": now,
                               "rows": copy.deepcopy(cacheable), "advanced": False}
        return out
    finally:
        if back.startswith("http"):
            try:
                discuss._ev(port, "location.href=%s" % json.dumps(back))
            except Exception:
                pass


def render(res):
    lines = []
    for r in res:
        lines.append("=" * 46)
        lines.append("课程 %s   当前得分 %.2f" % (r["course_id"], r["total"]))
        for it in r["items"]:
            lines.append("  %-6s 权重%-4s 完成%-4s 累计%-7s 加权%s"
                         % (it["name"], it["weight"], it["done_num"],
                            it["score"], it["weighted"]))
        p = r.get("discuss")
        if p:
            if p.get("unweighted") or float(p.get("weight") or 0) <= 0:
                lines.append("  ---- 讨论: 权重 0%%（不计分，跳过自动发表） 已发%s条"
                             % (p["done"],))
            else:
                lines.append("  ---- 讨论: 权重%s 已发%s条 累计%s/%s 分（每条%s，来源：%s）"
                             % (p["weight"], p["done"], p["score"], p["cap"],
                                p["per_post"], p["per_post_src"] or "未知"))
                lines.append("       当前加权 %.2f / 满分 %.2f，刷满还差 %d 条；本轮计划 %d 条（%s）"
                             % (p["weighted"], p["weighted_max"], p["need_posts"],
                                p["target_posts"],
                                "满档" if p["policy"] == "full" else "参与档"))
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]

    if "--set" in argv:
        i = argv.index("--set")
        cid = argv[i + 1]
        kv = argv[i + 2]
        k, v = kv.split("=", 1)
        conf = load_conf()
        cell = conf.setdefault("courses", {}).setdefault(str(cid), {})
        # policy 是字符串（full / participate / auto），其余是数字
        if k == "policy":
            if v not in ("full", "participate", "auto"):
                print("policy 只能是 full / participate / auto")
                return 2
            cell[k] = v
        else:
            cell[k] = float(v)
        save_conf(conf)
        print("已保存：课程 %s 的 %s = %s" % (cid, k, cell[k]))
        return 0

    port = discuss.cdp_port()
    prev = discuss.pause_driver()
    try:
        res = all_courses(port, ids=[a for a in argv if a.isdigit()] or None)
    finally:
        if prev == "running":
            discuss.resume_control()
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
