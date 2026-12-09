# -*- coding: utf-8 -*-
"""优课讨论区自动发表 + 进度追踪（综合讨论 + 随堂讨论）。

和旧的 run_to_full（按成绩差额逐帖刷满）分开，是因为这里的遍历维度不一样：
  · 列表 = 学生发的主题帖 / 老师发的讨论题，每条带作者与「最后更新」时间
  · 一轮之内，学生帖每名学生只发 1 条（换人发）；老师发题的板块按题目去重
  · 一个方向走到底后反转方向再完整走一轮（第二轮是新一轮，允许对同一帖再发）
  · 结束依据 = 本轮剩余需发表数量归零；两轮走完仍没归零也如实停下

素材来源（2026-11-12）：以前只进「综合讨论」，那门课随堂讨论再多也用不上，
差额大时素材直接断供。现在每个课的各个讨论区都收集（可回的帖子），
不够就滚到底多抓几轮，还过滤「已关闭/禁止回复」这种回不了的帖子。

每次启动都重算「还差几条」当分母。成绩从 grades 的缓存里取：
看板刚读过（默认 15 分钟内）就直接复用那份数据，不再逐课重抓一遍；
缓存过期或刚发过帖才真去读页面。进度与发表记录写同一份数据，前端可以逐条核对。
"""
import json
import os
import re
import time

import discuss
import grades

PROGRESS_PATH = os.path.join(discuss.HERE, "discuss_progress.json")
BOARD_KEY, BOARD_NAME = "discusscom", "综合讨论"
DIRECTION_LABEL = {"new_first": "新→旧", "old_first": "旧→新"}
ORDER_LABEL = {"asc": "进度少的先", "desc": "进度多的先"}
MAX_PASSES = 8        # 一趟走完再反转走下一趟，最多几趟（由素材量决定实际用几趟）

# ---- 节奏与防刷屏（2026-11-12）--------------------------------------------
# 判据从「发了多少条」改成「发得像不像人」。
#
# 正常的「高频」长这样：目标条数来自成绩页差额（有的课 100 条才满分），
# 每条换一个学生/一个话题，邻居之间隔够平台冷却（默认 60 秒）。
# 这种不管发 30 条还是 100 条，一律放行。
#
# 真异常只有三种，全部与条数无关：
#   1) 节奏：10 分钟内发了 15 条以上 —— 平台每条要冷却几十秒，物理上做不到，
#      说明冷却没生效（页面没提示 + 本地时间戳丢了）
#   2) 复读：连续 3 条答案相似度 ≥ 0.90 —— 模型/脚本在复制同一段话
#   3) 超量：本轮已发超过目标 120% —— 计数或循环出 bug
PACE_WINDOW = 600        # 统计窗口（秒）
PACE_MAX = 15            # 窗口内允许的条数上限
ANSWER_SIM_MAX = 0.90    # 相邻答案相似度红线
ANSWER_SIM_RUN = 3       # 连续几条太像就叫停
OVER_TARGET_K = 1.2      # 超过目标多少倍停手


def answer_sim(a, b):
    """两个答案有多像（0~1）。字符级相似度够用，不引第三方库。"""
    import difflib
    a = (a or "").strip()
    b = (b or "").strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


class SpamGuard:
    """边发边看：正常高频放行，真异常才叫停。

    只用发帖时间和答案文本做判断，不抓页面、不算「应该发多少条」——
    后者是成绩页的事（grades.plan_discuss），两边不掺和。
    """

    def __init__(self):
        self.stamps = []       # 最近 PACE_WINDOW 内每条的发帖时间
        self.last_answer = ""
        self.last_href = ""
        self.same_run = 0      # 连续相似条数

    def note(self, answer, posted, target, href="", now=None):
        """发完一条后调用。返回 (ok, reason)；ok=False 表示该停下整轮。

        now 只给测试用（注入时间轴），正常调用留空取当前时间。
        href 用来区分「换了话题」和「同一帖再发」：同一帖再发答案当然像，
        那是第二轮反转方向造成的，不算复读；换了话题还几乎一样才可疑。
        """
        now = time.time() if now is None else float(now)
        self.stamps.append(now)
        self.stamps = [x for x in self.stamps if now - x <= PACE_WINDOW]
        if len(self.stamps) > PACE_MAX:
            return False, ("%d 分钟里发了 %d 条，超过平台冷却允许的上限"
                           % (PACE_WINDOW // 60, len(self.stamps)))
        if self.last_answer and href != self.last_href:
            if answer_sim(self.last_answer, answer) >= ANSWER_SIM_MAX:
                self.same_run += 1
            else:
                self.same_run = 0
        else:
            self.same_run = 0
        self.last_answer = answer or self.last_answer
        if href:
            self.last_href = href
        if self.same_run >= ANSWER_SIM_RUN - 1:
            return False, ("连续 %d 条换了话题答案却几乎一样，先停下看看 DeepSeek 是不是在复读"
                           % (self.same_run + 1))
        if target and int(target * OVER_TARGET_K) < posted:
            return False, ("已发 %d 条，超过本轮目标 %d 条的 120%%，停下防跑偏"
                           % (posted, target))
        return True, ""

# 列表项：作者名在 .discuzData-item-name，时间在「最后更新：」后面。
# 抓不到作者时给个占位，避免把无名帖全都当成同一个学生。
_TOPIC_ITEMS_JS = r"""
(function(){
  var as=[].slice.call(document.querySelectorAll('a[href*="discussdetail"]'));
  return JSON.stringify(as.map(function(a,i){
    var g=function(s){var e=a.querySelector(s);return e?(e.innerText||'').replace(/\s+/g,' ').trim():''};
    var txt=(a.innerText||'').replace(/\s+/g,' ').trim();
    var m=txt.match(/(?:最后更新|发表于)[：:]\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})/);
    return {href:a.getAttribute('href')||'', author:g('.discuzData-item-name'),
            title:g('.discuzData-item-subject')||txt.slice(0,50),
            time:m?m[1]:'', txt:txt.slice(0,200), dom_index:i};
  }));
})()
"""


def now_h():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def flip(direction):
    return "old_first" if direction == "new_first" else "new_first"


def progress_read():
    try:
        with open(PROGRESS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def progress_write(d):
    tmp = PROGRESS_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        discuss._replace_atomic(tmp, PROGRESS_PATH)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


# 列表里「已关闭/禁止回复」这类标记：这种帖子回不了，收集时直接跳过
_CLOSED_RE = re.compile(r"已关闭|已截止|禁止回复|已锁定|不可回复|仅可阅读")


def _open_topic_checked(port, href, course_id=""):
    """打开话题并优先传 expected_course_id 做防串课校验（兼容旧单测两参 mock）。"""
    try:
        return discuss.uooc_open_topic(port, href, expected_course_id=str(course_id or ""))
    except TypeError:
        return discuss.uooc_open_topic(port, href)


def topic_items(port, course_id, want=0, max_pages=15, include_closed=False,
                boards=None):
    """收集该课各个讨论区里可回的全量帖子（含作者、时间、板块）。

    综合讨论 → 随堂讨论逐板块抓。带「已关闭」标记的帖子默认跳过，
    include_closed=True 时保留并写入 closed=True。
    2026-11-12：以前只抓综合讨论 —— 环境化学这类随堂讨论素材充足的课，
    差额大时素材直接断供；现在哪个板块有可回的帖子就用哪个。

    2026-11-12 晚（关键修正）：列表是**分页**的，不是无限滚动。
    实测随堂讨论「共117条」、每页 12 条，页面没有内部滚动容器，
    滚到底还是那 12 条 —— 之前只抓第一页，117 条素材里只用了 12 条，
    于是同一批帖被反复回 4~5 次、还刷不满。现在点「下一页」逐页抓。

    want：抓够这么多条就停止翻页（0 = 有多少抓多少）。
    max_pages：最多翻几页，防止死循环。
    include_closed：True 时保留已关闭帖并写 closed=True，供定向勾选灰显；
    默认 False 保持旧行为（直接丢弃）。
    """
    out, seen = [], set()
    open_ok = 0
    last_open_err = None
    target_boards = discuss.BOARDS if boards is None else list(boards)
    for board_key, board_name in target_boards:
        discuss.check_stop()
        try:
            discuss.uooc_open_board(port, course_id, board_key)
            open_ok += 1
        except discuss.LoginExpired:
            raise
        except Exception as e:
            last_open_err = e
            discuss.log("[循环] %s 打开失败：%s" % (board_name, str(e)[:120]))
            continue
        time.sleep(2)

        def grab():
            raw = discuss._ev(port, _TOPIC_ITEMS_JS) or "[]"
            try:
                return [x for x in json.loads(raw) if x.get("href")]
            except Exception:
                return []

        rows = grab()
        if not rows:
            time.sleep(4)
            rows = grab()
        collected = list(rows)
        # 先按分页翻（优课的真实形态）
        page = 1
        while page < max_pages:
            discuss.check_stop()
            if want and len(out) + len(collected) >= want:
                break
            try:
                r = discuss._ev(port, discuss._NEXT_PAGE_JS)
            except Exception:
                break
            if r != "clicked":
                break                  # 没有分页控件 / 已经是最后一页
            page += 1
            time.sleep(1.8)
            have = set(x.get("href") for x in collected)
            fresh = [x for x in grab() if x.get("href") not in have]
            if not fresh:
                # 翻页偶发渲染稍慢时多等一次，避免把还没刷出的下一页当成到头了
                time.sleep(2.0)
                fresh = [x for x in grab() if x.get("href") not in have]
            if not fresh:
                break                  # 翻过去还是同一批 → 到头了
            collected.extend(fresh)
        if page > 1:
            discuss.log("[循环] %s 翻了 %d 页，共拿到 %d 条" % (board_name, page, len(collected)))
        # 兜底：万一是无限滚动的形态（别的平台/改版），再滚两轮
        for rd in range(2):
            try:
                discuss._ev(port, discuss._SCROLL_TOPICS_JS)
            except Exception:
                break
            time.sleep(1.5)
            have = set(x.get("href") for x in collected)
            fresh = [x for x in grab() if x.get("href") not in have]
            if not fresh:
                break
            collected.extend(fresh)
        n0 = len(out)
        for x in collected:
            h = x.get("href") or ""
            if not h or h in seen:
                continue
            closed = bool(_CLOSED_RE.search((x.get("txt") or "") + (x.get("title") or "")))
            if closed and not include_closed:
                continue
            seen.add(h)
            x["board"] = board_name
            x["closed"] = closed
            out.append(x)
        discuss.log("[循环] 课程%s %s：%d 条可回的帖子（累计 %d）"
                    % (course_id, board_name, len(out) - n0, len(out)))
    if open_ok == 0 and last_open_err is not None:
        raise last_open_err
    discuss.log("[循环] 课程%s 共 %d 条帖子，%d 名学生"
                % (course_id, len(out),
                   len(set((x.get("author") or "") for x in out))))
    return out


def sort_items(items, direction):
    """按「最后更新」时间排：新→旧 / 旧→新。

    时间抓不到时退回 DOM 原始顺序（稳定排序保证同时间的帖子不乱序）。
    """
    base = sorted(items, key=lambda x: int(x.get("dom_index") or 0))
    ordered = sorted(base, key=lambda x: (x.get("time") or ""),
                     reverse=(direction != "old_first"))
    return ordered


def _parse_ts(v):
    """流水里的 'YYYY-MM-DD HH:MM:SS' → 时间戳；认不出来返回 0。"""
    try:
        return time.mktime(time.strptime(str(v), "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return 0.0


def sent_index(rows=None):
    """每条帖子（href）真发过几次、最后一次是什么时候。

    数据来源就是执行流水 discuss_runs.jsonl —— 不再另存一份状态，
    免得两边对不上。只统计「确实发出去了」的记录（submitted/submit_ok
    为 False 的跳过）。

    2026-11-12 晚：以前 pass_picks 的去重只活在一次调用里（局部 seen），
    换一轮就清空 → 同一个帖子被反复回。实测 21 个帖里 12 个发了 2 次以上，
    「讨论」那种只有 1~2 个作者的帖被回了 4 次。
    """
    if rows is None:
        rows = discuss.run_log_read(limit=8000)
    idx = {}
    for r in rows:
        if r.get("action") not in ("cycle", "submit"):
            continue
        if r.get("submitted") is False or r.get("submit_ok") is False:
            continue
        h = r.get("href")
        if not h:
            continue
        n, last = idx.get(h, (0, 0.0))
        ts = _parse_ts(r.get("ts"))
        idx[h] = (n + 1, max(last, ts))
    return idx


def pass_picks(items, direction, sent=None, max_times=0, gap=0, now=None,
               skip=None):
    """一整轮要发的帖子：按方向走，板块内去重，随即换下一个。

    综合讨论是学生主题帖 → 每名学生只取遇到的第一条（换人发，别逮着一个人刷）；
    随堂讨论多是老师发题、大家回帖 → 一个板块 ≤2 名作者就按题目去重，
    否则整轮只剩 1 条可发（2026-11-12 修）。

    sent / max_times / gap：跨轮次的重复限制（2026-11-12 晚加）。
      sent = sent_index() 的结果 {href: (发过几次, 最后一次)}
      max_times > 0 时，发够次数的帖直接排除；gap > 0 时，离上次不足
      这么多秒的也排除。skip（list）会被塞进被跳过的条目，方便统计。
      max_times=0 且 gap=0 就是旧行为（不做跨轮限制），单元测试照旧。

    返回 [(条目, 该条在方向列表中的 1-based 位置, 列表总条数)]。
    """
    ordered = sort_items(items, direction)
    if sent:
        # 先发没回过的（2026-11-12 晚，用户：「每次开始重新刷都会把以前刷过的
        # 再过一遍」）。按「已回次数」升序排在最前，次数相同的保持时间方向不变
        # （sort 是稳定的）。这样新一轮先去把 0 次的帖清掉，全清完才回头重复，
        # 而不是新旧混着洗一遍。
        ordered.sort(key=lambda x: sent.get(x.get("href") or "", (0, 0.0))[0])
    total = len(ordered)
    by_board = {}
    for x in ordered:
        by_board.setdefault(x.get("board") or "", []).append(x)
    per_topic = set()
    for b, xs in by_board.items():
        uniq = set((x.get("author") or "").strip() for x in xs
                   if (x.get("author") or "").strip())
        if len(uniq) <= 2:
            per_topic.add(b)      # 老师/助教发题的板块：每题一条
    now = time.time() if now is None else float(now)
    seen = set()
    picks = []
    for i, it in enumerate(ordered, 1):
        b = it.get("board") or ""
        author = (it.get("author") or "").strip() or ("无名%d" % i)
        key = (b, it.get("href") or ("#%d" % i)) if b in per_topic else (b, author)
        if key in seen:
            continue
        seen.add(key)
        if sent:
            h = it.get("href") or ""
            n, last = sent.get(h, (0, 0.0))
            why = ""
            if max_times > 0 and n >= max_times:
                why = "已发 %d 次（上限 %d）" % (n, max_times)
            elif gap > 0 and last and (now - last) < gap:
                why = "上次发了才 %.0f 分钟" % ((now - last) / 60.0)
            if why:
                if skip is not None:
                    skip.append({"href": h, "title": it.get("title") or "",
                                 "author": author, "why": why})
                continue
        picks.append((dict(it, author=author), i, total))
    return picks


def repeat_cap(hist_max, per_pass, left, hi=6):
    """这门课每条帖最多回几次 —— 由「素材总量 vs 还差多少」算，不写死。

    用户口径（2026-11-12）：先看总帖数；帖数不够才允许重复；
    连重复都补不上满分，就换别的讨论区 / 换课。

      per_pass = 一趟实际能发几条（按作者/题目去重之后的数，不是原帖数）
      left     = 这门课还差几条
      hist_max = 这些帖里，历史上被回得最多的那条回了几次

    本轮需要的趟数 = ceil(left / per_pass)。上限 = 历史最多 + 本轮趟数，
    封顶在 hi。帖子够多时 left/per_pass = 1，上限就是「历史最多 + 1」，
    那一趟就发完了，根本走不到第二轮 —— 所以不会平白重复。
    """
    per_pass = max(1, int(per_pass or 1))
    left = max(0, int(left or 0))
    need = -(-left // per_pass)          # ceil
    return max(1, min(int(hi), int(hist_max or 0) + need))


def order_courses(courses, order):
    """按启动时的讨论发表进度排课：少的先 / 多的先。

    进度 = 成绩页已发条数 / (已发 + 本轮还差)，各课不同，排序才有意义。
    """
    return sorted(courses,
                  key=lambda c: (float(c.get("pct0") or 0), str(c.get("course_id") or "")),
                  reverse=(order == "desc"))


def total_of(courses):
    # 不计分（权重 0%）的课程不参与讨论进度的分子分母汇总，
    # 避免它们历史发过的帖子把真正要刷的课程进度拉虚高。
    active = [c for c in courses if not (c.get("unweighted") or c.get("status") == "不计分")]
    done = sum(int(c.get("done") or 0) for c in active)
    target = sum(int(c.get("target") or 0) for c in active)
    need = sum(int(c.get("need") or 0) for c in active)
    posted = sum(int(c.get("posted") or 0) for c in active)
    return {"courses": len(courses), "done": done, "target": target,
            "need": need, "posted": posted, "left": max(0, need - posted),
            "pct": (round(done * 100.0 / target) if target else 100)}


def refresh_courses(port, only=None, max_age=None):
    """启动前取一次成绩，重新算分母。

    max_age=秒数 且缓存够新 → 复用上次读到的成绩，不再逐课重抓（2026-11-12）。
    返回按原始顺序的课程列表。
    """
    rows = grades.all_courses(port, max_age=max_age)
    out = []
    for r in rows:
        cid = str(r.get("course_id") or "")
        if not cid or (only and cid not in only):
            continue
        p = r.get("discuss")
        name = (r.get("course") or "").strip() or ("课程 " + cid)
        if not p:
            out.append({"course_id": cid, "course": name, "status": "无讨论项",
                        "weight": 0, "unweighted": False,
                        "done0": 0, "need": 0, "target": 0, "done": 0,
                        "posted": 0, "left": 0, "pct0": 100, "pct": 100,
                        "score": 0, "cap": 0, "per_post": 0, "policy": "",
                        "topics": 0, "students": 0, "msg": "成绩页没有讨论项"})
            continue
        weight = float(p.get("weight") or 0)
        done0 = int(p.get("done") or 0)
        if p.get("unweighted") or weight <= 0:
            out.append({"course_id": cid, "course": name, "status": "不计分",
                        "weight": 0.0, "unweighted": True,
                        "done0": done0, "need": 0, "target": done0, "done": done0,
                        "posted": 0, "left": 0, "pct0": 100, "pct": 100,
                        "score": p.get("score"), "cap": p.get("cap"),
                        "per_post": p.get("per_post"),
                        "per_post_src": p.get("per_post_src"),
                        "policy": "skip", "topics": 0, "students": 0,
                        "msg": "不计分（权重 0%），不参与自动发表"})
            continue
        need = int(p.get("target_posts") or 0)
        target = done0 + need
        pct0 = round(done0 * 100.0 / target) if target else 100
        if p.get("full") or need <= 0:
            status = "已满分" if p.get("full") else "参与档已达标"
        else:
            status = "待发表"
        out.append({"course_id": cid, "course": name, "status": status,
                    "weight": weight, "unweighted": False,
                    "done0": done0, "need": need, "target": target,
                    "done": done0, "posted": 0, "left": need,
                    "pct0": pct0, "pct": pct0, "score": p.get("score"),
                    "cap": p.get("cap"), "per_post": p.get("per_post"),
                    "per_post_src": p.get("per_post_src"),
                    "policy": p.get("policy"), "topics": 0, "students": 0,
                    "msg": "%s：已发 %d 条，还差 %d 条" % (status, done0, need)})
    return out


def _write(d, courses, **kw):
    d["courses"] = courses
    d["total"] = total_of(courses)
    d.update(kw)
    d["ts"] = time.time()
    d["ts_h"] = now_h()
    progress_write(d)
    return d["total"]


def run_cycle(conf, submit=True, dry=False, order="asc", direction="new_first",
              only=None, on_step=None, max_passes=MAX_PASSES, reuse_sec=None):
    """跑一整个批次。返回结果字典，不抛异常给看板线程。

    reuse_sec：成绩缓存可复用的秒数。看板刚读过成绩时（几十秒内），
    这一轮直接拿那份数据算分母，不再逐课重抓一遍 —— 一门课 15 秒，
    3 门课就是白等 45 秒，而且读的是同一份页面。
    None = 读 discuss.json 里的 grades_reuse_sec（默认 900 秒）。
    """
    port = discuss.cdp_port()
    order = order if order in ORDER_LABEL else "asc"
    direction = direction if direction in DIRECTION_LABEL else "new_first"
    if reuse_sec is None:
        try:
            reuse_sec = int(conf.get("grades_reuse_sec", 900))
        except (TypeError, ValueError):
            reuse_sec = 900
    reuse_sec = max(0, reuse_sec)
    age0 = grades.cache_age(only)
    reused = bool(age0 is not None and reuse_sec > 0 and age0 <= reuse_sec)
    discuss.begin_run()                     # 清掉上一轮的停止标记
    prev = discuss.pause_driver()           # 刷课别来抢页面
    started = time.time()
    out = {"ok": True, "posted": 0, "courses": [], "msg": "",
           "driver_prev": prev, "driver_paused": prev == "running",
           "grades_reused": reused}
    # 同一帖重复回复的限制（2026-11-12 晚）。0 = 不限，退回旧行为。
    try:
        post_max = int(conf.get("ds_same_post_max", 2))
    except (TypeError, ValueError):
        post_max = 2
    try:
        post_gap = int(conf.get("ds_same_post_gap", 0))
    except (TypeError, ValueError):
        post_gap = 0

    dup_skipped = []          # 本轮因为「同一帖」被跳过的条目
    d = {"round": int(progress_read().get("round") or 0) + 1,
         "started_at": now_h(), "refreshed_at": "", "finished_at": "",
         "order": order, "direction": direction, "board": "综合讨论+随堂讨论",
         "phase": "refresh", "msg": "正在取各课成绩…" if not reused else "复用刚读到的成绩…",
         "grades_reused": reused, "grades_age": int(age0 or 0),
         "pass": 0, "direction_now": direction, "courses": [], "total": {}}
    progress_write(d)
    discuss.write_state(phase="refresh", stage="refresh",
                        step="refresh",
                        step_msg="复用刚读到的成绩…" if reused else "重抓各课成绩…",
                        msg="复用刚读到的成绩…" if reused else "重抓各课成绩…",
                        task_mode="cycle", cycle_round=d["round"])

    def stopped():
        try:
            return float(discuss.read_state().get("stop_ts") or 0) > started
        except Exception:
            return False

    try:
        courses = refresh_courses(port, only=only, max_age=reuse_sec)
        courses = order_courses(courses, order)
        d["refreshed_at"] = now_h() if not reused else time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(time.time() - float(age0 or 0)))
        if reused:
            src = "复用 %d 秒前读到的成绩" % int(age0)
            if grades.cache_advanced(only):
                src += "（已按上一轮发出条数更新）"
        else:
            src = "成绩已重抓"
        todo_cnt = sum(1 for x in courses if x.get("status") == "待发表" and int(x.get("need") or 0) > 0)
        t = _write(d, courses, phase="running",
                   msg="%s：%d 门待刷（共 %d 门），本轮共需发 %d 条（%s / %s）"
                       % (src, todo_cnt, len(courses), total_of(courses)["need"],
                          ORDER_LABEL[order], DIRECTION_LABEL[direction]))
        discuss.write_state(phase="running", stage="cycle",
                            step="cycle", step_msg="准备进入课程讨论区",
                            msg=d["msg"], cycle_round=d["round"],
                            cycle_total=t["need"], cycle_done=0,
                            task_mode="cycle", task_course="", task_course_id="",
                            task_item="", task_done=0, task_total=t["need"],
                            task_pct=0 if t["need"] else 100)
        discuss.log("[循环] 第 %d 轮：%s" % (d["round"], d["msg"]))
        discuss.emit_event("第 %d 轮开始：%s" % (d["round"], d["msg"]), level="info")

        guard = SpamGuard()
        halt = {"why": "", "needs_login": False}
        for c in courses:
            if halt["why"] or t["left"] <= 0 or stopped():
                break
            if c["status"] != "待发表" or c["need"] <= 0:
                continue
            discuss.check_stop()
            discuss.write_state(phase="running", stage="cycle",
                                step="open_board", step_msg="切换课程并抓取话题列表",
                                msg="正在切到「%s」抓取话题…" % c["course"],
                                task_mode="cycle", task_course=c["course"],
                                task_course_id=str(c["course_id"]),
                                task_item="还差 %d 条" % c["left"],
                                task_done=t["posted"], task_total=t["need"],
                                task_pct=round(t["posted"] * 100.0 / t["need"]) if t["need"] else 100,
                                cycle_total=t["need"], cycle_done=t["posted"])
            # want=0：把这个板块的帖子尽量抓全（翻页）。素材够多才不用重复回同一个帖，
            # 所以这里不按差额截断 —— 118 条素材 vs 差 65 条，每帖只需回 1 次。
            try:
                items = topic_items(port, c["course_id"], want=0)
            except discuss.LoginExpired as e:
                halt["why"] = str(e)
                halt["needs_login"] = True
                discuss.log("[循环] 登录失效：%s" % str(e))
                discuss.emit_event(str(e), level="warn")
                break
            except Exception as e:
                err_msg = str(e)[:200]
                c["status"] = "切课失败"
                c["msg"] = err_msg
                _write(d, courses, msg="「%s」切课失败：%s" % (c["course"], err_msg))
                discuss.log("[循环] 课程%s 切课失败：%s" % (c["course_id"], err_msg))
                discuss.emit_event("「%s」切课失败：%s" % (c["course"], err_msg), level="err")
                continue
            c["topics"] = len(items)
            c["students"] = len(set(x["author"] for x in items if x.get("author")))
            _write(d, courses, msg="课程「%s」：%d 条帖子 / %d 名学生"
                   % (c["course"], c["topics"], c["students"]))
            if not items:
                c["status"] = "无话题"
                c["msg"] = "各讨论区都没有可回的帖子"
                continue

            miss = 0              # 连续几条打不开/不能回（已关闭、页面坏了）
            env_miss = 0          # 连续几次环境/提交故障（DeepSeek 发不出去/填不进/提交未清空）
            submit_fail_run = 0   # 连续几次点击提交后输入框未清空
            last_fail_msg = ""    # 最近一次提交被拦/环境故障的原因（含页面提示）
            dup_c = 0             # 这门课因为「同一帖回够了」跳过的条数
            # 要不要重复、重复几次，由「帖子总量 vs 还差多少」决定（2026-11-12 用户口径）：
            # 帖子够 → 一趟就发完，根本不该出现重复；帖子不够 → 按差额摊到每条帖上。
            # 光靠限制次数是拍脑袋，先算一遍再决定。
            sent_now = sent_index()
            per_pass = max(1, len(pass_picks(items, direction)))
            hist_max = max([sent_now.get(x.get("href") or "", (0, 0))[0]
                            for x in items] or [0])
            cap = repeat_cap(hist_max, per_pass, c["left"], hi=post_max)
            # 本轮实际要跑几趟 = ceil(差额 / 每趟能发几条)，别用 cap 当趟数 ——
            # cap 只是「单帖上限」，被历史最多次数抬起来后会出现「准备跑 6 趟」
            # 但其实一趟就发完的误导日志。
            need_pass = -(-int(c["left"]) // per_pass) if c["left"] > 0 else 1
            passes_here = max(1, min(int(max_passes), need_pass))
            discuss.log("[循环] 课程%s：%d 条帖、还差 %d 条 → 每趟约发 %d 条，"
                        "跑 %d 趟；单帖上限 %d 次"
                        % (c["course_id"], len(items), c["left"], per_pass,
                           passes_here, cap))
            for pno in range(1, passes_here + 1):
                dir_now = direction if pno % 2 == 1 else flip(direction)
                # 每个 pass 开始时重算：上一趟刚发的帖子要立刻计入，
                # 否则 pass2 反转时还以为自己没发过。
                skip = []
                picks = pass_picks(items, dir_now, sent=sent_index(),
                                   max_times=post_max, gap=post_gap,
                                   skip=skip)
                if skip:
                    dup_skipped.extend(skip)
                    dup_c += len(skip)
                    discuss.log("[循环] 课程%s 这段跳过 %d 条重复帖（%s）"
                                % (c["course_id"], len(skip),
                                   "；".join("%s：%s" % (x["title"][:14] or "无题", x["why"])
                                             for x in skip[:3])))
                d["pass"] = pno
                d["direction_now"] = dir_now
                if not picks:
                    # 全被「同一帖回够了」挡住：别再空跑一趟，直接交差，
                    # 由上层按「素材不够」处理（否则每轮白等重抓成绩的时间）。
                    discuss.log("[循环] 课程%s 第 %d 轮没有可发的帖子（%d 条都已回够次数）"
                                % (c["course_id"], pno, len(skip)))
                    break
                discuss.log("[循环] 课程%s 第 %d 轮方向 %s，可发 %d 条"
                            % (c["course_id"], pno, DIRECTION_LABEL[dir_now], len(picks)))
                for it, idx, tot in picks:
                    if halt["why"] or t["left"] <= 0 or c["left"] <= 0 or stopped():
                        break
                    discuss.check_stop()
                    if on_step:
                        on_step("%s → %s（第 %d/%d 条）"
                                % (c["course"], it["author"], idx, tot))
                    item_desc = "%s · 第 %d/%d 条" % (it["author"], idx, tot)
                    cur_pct = round(t["posted"] * 100.0 / t["need"]) if t["need"] else 100
                    discuss.write_state(phase="running", stage="cycle",
                                        step="open_topic", step_msg="打开话题",
                                        msg="%s：%s · 第 %d/%d 条 · 第 %d 轮%s"
                                            % (c["course"], it["author"], idx, tot,
                                               pno, DIRECTION_LABEL[dir_now]),
                                        task_mode="cycle", task_course=c["course"],
                                        task_course_id=str(c["course_id"]),
                                        task_item=item_desc,
                                        task_done=t["posted"], task_total=t["need"],
                                        task_pct=cur_pct,
                                        cycle_total=t["need"],
                                        cycle_done=t["posted"])
                    try:
                        _open_topic_checked(port, it["href"], c["course_id"])
                    except discuss.LoginExpired as e:
                        halt["why"] = str(e)
                        halt["needs_login"] = True
                        discuss.log("[循环] 登录失效：%s" % str(e))
                        discuss.emit_event(str(e), level="warn")
                        break
                    except Exception as e:
                        err_msg = str(e)[:180]
                        discuss.log("[循环] 打开话题失败：%s" % err_msg)
                        env_miss += 1
                        last_fail_msg = err_msg
                        if env_miss >= 2:
                            discuss.emit_event("「%s」连续 %d 次切帖异常已暂停：%s"
                                               % (c["course"], env_miss, err_msg), level="err")
                            break
                        continue
                    r = discuss.run_once(conf, submit=submit, dry=dry, force=True,
                                         manage_driver=False, log_run=False,
                                         reset_stop=False, pace=True,
                                         course_key=c["course_id"],
                                         course_name=c["course"],
                                         expected_course_id=str(c["course_id"]))
                    if r.get("needs_login") or r.get("stage") == "login":
                        halt["why"] = r.get("msg") or "优课登录已失效，请重新登录"
                        halt["needs_login"] = True
                        discuss.log("[循环] 登录失效：%s" % halt["why"])
                        break
                    if not r.get("ok"):
                        st = r.get("stage")
                        last_fail_msg = str(r.get("msg") or "")[:180]
                        discuss.log("[循环] 跳过（%s）：%s"
                                    % (st, last_fail_msg[:100]))
                        if st == "cdp":
                            break
                        if st in ("ask", "fill", "submit"):
                            # 环境故障：DeepSeek 发不出去 / 填不进输入框 / 点了发表
                            # 但没被页面认。换一帖重来结果一样，所以不算「这帖回不了」，
                            # 也不能把整门课的素材判死（2026-11-12 就是这么连挂 3 轮、
                            # 整轮 0 条的）。连着 2 次就停这门课，剩下的课照跑。
                            env_miss += 1
                            if env_miss >= 2:
                                discuss.log("[循环] 连续 %d 次卡在「%s」，"
                                            "「%s」这一轮先跳过（不是帖子的问题）"
                                            % (env_miss, st, c["course"]))
                                discuss.emit_event("「%s」连续 %d 次卡在「%s」已暂停：%s"
                                                   % (c["course"], env_miss, st, last_fail_msg),
                                                   level="err")
                                break
                            continue
                        if st == "extract":
                            # 这帖打不开/回不了（已关闭之类），换下一帖；
                            # 连续 3 条都这样才是页面真不对劲，这门课先放下
                            miss += 1
                            if miss >= 3:
                                discuss.log("[循环] 连续 %d 条打不开或不能回，"
                                            "「%s」先放下" % (miss, c["course"]))
                                break
                        continue

                    # 关键防呆：点了提交但输入框未清空（submit_ok is False）
                    # 绝不能清零 env_miss，必须计入连续提交失败并写入流水！
                    submit_blocked = bool(submit and not dry and r.get("submit_ok") is False)
                    counted = bool(submit and not dry and r.get("submit_ok") is not False)
                    fail_reason = (r.get("submit_reason") or r.get("msg") or "点击提交后输入框未清空") if submit_blocked else ""
                    page_notice = str(r.get("page_notice") or "") if submit_blocked else ""

                    rec = {"action": "cycle", "round": d["round"],
                           "course_id": c["course_id"], "course": c["course"],
                           "board": it.get("board") or BOARD_NAME,
                           "author": it["author"],
                           "list_index": idx, "list_total": tot,
                           "direction": dir_now, "pass": pno,
                           "href": it["href"], "title": it["title"],
                           "answer": r.get("answer") or "",
                           "chars": len(r.get("answer") or ""),
                           "submitted": bool(r.get("submit_ok")) if r.get("submit_ok") is not None else counted,
                           "submit_ok": r.get("submit_ok"), "counted": counted,
                           "fail_reason": fail_reason, "page_notice": page_notice,
                           "score_start": c["score"], "per_post": c["per_post"],
                           "need": c["need"], "posted_before": c["posted"]}
                    if submit_blocked:
                        env_miss += 1
                        submit_fail_run += 1
                        last_fail_msg = fail_reason
                        rec.update(posted_after=c["posted"], left_after=c["left"],
                                   pct_after=c["pct"], total_posted=t["posted"],
                                   total_left=t["left"])
                        discuss.run_log(**rec)
                        discuss.log("[循环] 提交被拦下（连续 %d 次）：%s"
                                    % (submit_fail_run, fail_reason))
                        if submit_fail_run >= 2 or env_miss >= 2:
                            discuss.log("[循环] 连续 %d 次提交后输入框未清空，「%s」先暂停"
                                        % (submit_fail_run, c["course"]))
                            discuss.emit_event(
                                "「%s」连续 %d 次提交被拦下已暂停：%s"
                                % (c["course"], submit_fail_run, fail_reason),
                                level="err")
                            break
                        continue

                    miss = 0
                    env_miss = 0
                    submit_fail_run = 0
                    if counted:
                        c["posted"] += 1
                        c["done"] = c["done0"] + c["posted"]
                        c["left"] = max(0, c["need"] - c["posted"])
                        c["pct"] = (round(c["done"] * 100.0 / c["target"])
                                    if c["target"] else 100)
                        out["posted"] += 1
                        t = _write(d, courses)
                        discuss.write_state(
                            task_done=t["posted"], task_total=t["need"],
                            task_pct=round(t["posted"] * 100.0 / t["need"]) if t["need"] else 100,
                            cycle_done=t["posted"], cycle_total=t["need"])
                    rec.update(posted_after=c["posted"], left_after=c["left"],
                               pct_after=c["pct"], total_posted=t["posted"],
                               total_left=t["left"])
                    discuss.run_log(**rec)
                    ok_go, why = guard.note(rec["answer"], t["posted"], t["need"],
                                            href=rec["href"])
                    if not ok_go:
                        halt["why"] = why
                        discuss.log("[防刷屏] %s" % why)
                        discuss.emit_event("触发防刷屏保护已停下：%s" % why, level="warn")
                        break
                    if c["left"] <= 0:
                        break
                if halt["why"] or t["left"] <= 0 or c["left"] <= 0 or stopped() \
                        or miss >= 3 or env_miss >= 2 or submit_fail_run >= 2:
                    break
            if halt["needs_login"]:
                c["status"] = "需登录"
                c["msg"] = halt["why"]
            elif c["left"] <= 0:
                c["status"] = "已发满"
            elif submit_fail_run >= 2:
                c["status"] = "提交被拦"
                c["msg"] = "连续 %d 次提交后输入框未清空，已暂停该课：%s" % (
                    submit_fail_run, last_fail_msg or "请检查优课讨论页提示")
            elif env_miss >= 2:
                c["status"] = "部分完成"
                # 这条要说清「不是没素材」，否则用户以为是课程帖子回完了
                c["msg"] = ("卡在环境/提交故障（%s），这一轮先跳过——不是这课没帖子可回"
                            % (last_fail_msg or "DeepSeek 没发出去 / 填不进 / 提交没被页面认"))
            elif miss >= 3:
                c["status"] = "部分完成"
                c["msg"] = "连续几条帖子打不开或不能回，先跳过这门课"
            else:
                c["status"] = "部分完成"
                c["msg"] = ("素材不够：讨论区只找到 %d 条可回的帖子，"
                            "两轮走完还差 %d 条" % (c["topics"], c["left"]))
                if dup_c:
                    c["msg"] += "（其中 %d 条已回够次数被跳过）" % dup_c
            _write(d, courses)

        t = total_of(courses)
        out["courses"] = courses
        out["left"] = t["left"]
        out["pct"] = t["pct"]
        out["stopped"] = stopped()
        if halt["needs_login"]:
            out["ok"] = False
            out["stage"] = "login"
            out["needs_login"] = True
            out["halt_reason"] = halt["why"]
            out["msg"] = halt["why"]
            d["finished_at"] = now_h()
            _write(d, courses, phase="login", msg=out["msg"])
            discuss.write_state(phase="login", stage="login", needs_login=True,
                                step="login", step_msg="登录已失效，请重新登录",
                                msg=out["msg"],
                                task_done=t["posted"], task_total=t["need"],
                                task_pct=round(t["posted"] * 100.0 / t["need"]) if t["need"] else 100,
                                cycle_total=t["need"], cycle_done=t["posted"])
            discuss.log("[循环] %s" % out["msg"])
            return out
        out["msg"] = ("第 %d 轮结束：已发 %d 条，总进度 %d%%，还剩 %d 条%s"
                      % (d["round"], t["posted"], t["pct"], t["left"],
                         "（你点了停止）" if out["stopped"] else ""))
        # 若本轮有课程因「提交被拦 / 切课失败」中止，把原因直接带进总结文案
        block_notes = [
            "%s：%s" % (x.get("course") or x.get("course_id"), x.get("msg") or x.get("status"))
            for x in courses if x.get("status") in ("提交被拦", "切课失败")
        ]
        if block_notes and t["posted"] == 0:
            out["msg"] += "；" + "；".join(block_notes[:2])
        if dup_skipped:
            # 差值算不清的时候，用户第一个疑问就是「为什么不继续发」——
            # 直接写清楚是「帖子已经回过太多次」被主动跳过的，不是程序坏了。
            out["dup_skipped"] = len(dup_skipped)
            out["msg"] += ("；另跳过 %d 条已回够次数的帖（同一帖上限 %s 次）"
                           % (len(dup_skipped), post_max if post_max > 0 else "不限"))
        if halt["why"]:
            out["halt_reason"] = halt["why"]
            out["msg"] += "；已自动停下：%s" % halt["why"]
        d["finished_at"] = now_h()
        _write(d, courses, phase="stopped" if out["stopped"] else "done", msg=out["msg"])
        discuss.write_state(phase="idle" if not out["stopped"] else "error",
                            stage="cycle_done", step="cycle_done", step_msg=out["msg"],
                            msg=out["msg"],
                            task_done=t["posted"], task_total=t["need"],
                            task_pct=round(t["posted"] * 100.0 / t["need"]) if t["need"] else 100,
                            cycle_total=t["need"], cycle_done=t["posted"])
        discuss.log("[循环] %s" % out["msg"])
        discuss.emit_event(out["msg"], level="ok" if t["posted"] > 0 else ("warn" if block_notes else "info"))
        if out["posted"] > 0 and conf.get("notify_batch", True):
            try:
                title = "讨论本轮发了 %d 条" % out["posted"]
                body = "%s\n总进度 %d%%，还剩 %d 条" % (out["msg"], t["pct"], t["left"])
                discuss.notify_phone(title, body, level="info")
            except Exception as e:
                discuss.log("[通知] 组文案失败：%s" % str(e)[:80])
    except discuss.LoginExpired as e:
        out.update(ok=False, stage="login", needs_login=True, msg=str(e)[:300])
        d["finished_at"] = now_h()
        _write(d, d["courses"], phase="login", msg=out["msg"])
        discuss.write_state(phase="login", stage="login", needs_login=True,
                            step="login", step_msg="登录已失效，请重新登录",
                            msg=out["msg"])
        discuss.emit_event(out["msg"], level="warn")
        discuss.log("[循环] 登录失效：%s" % str(e)[:200])
    except discuss.StopRequested:
        out.update(ok=False, stopped=True, msg="已停止（你点了停止）")
        _write(d, out.get("courses") or d["courses"], phase="stopped", msg=out["msg"])
        discuss.write_state(phase="error", stage="stopped", msg=out["msg"])
    except Exception as e:
        out.update(ok=False, stage="cycle", msg=str(e)[:300])
        d["finished_at"] = now_h()
        _write(d, d["courses"], phase="error", msg=out["msg"])
        discuss.write_state(phase="error", stage="cycle", msg=out["msg"])
        discuss.log("[循环] 出错：%s" % str(e)[:200])
    finally:
        if out.get("posted"):
            # 以前这里直接清空成绩缓存，下一轮就必定逐课重读（3 门课白等 45 秒）。
            # 现在改成「按本轮确认发出的条数把缓存往前推」：数字和看板进度条同源，
            # 下一轮可以直接复用；最多信 grades_reuse_sec（默认 15 分钟），
            # 到点后照旧真读一次把偏差纠回来。
            try:
                n = grades.cache_advance(out.get("courses") or d.get("courses") or [])
                if n:
                    discuss.log("[成绩] 缓存已按本轮发出的 %d 条推进，下一轮不用重读"
                                % out["posted"])
                else:
                    grades.cache_clear()
            except Exception as e:
                grades.cache_clear()
                discuss.log("[成绩] 推进缓存失败，下次重读：%s" % str(e)[:80])
        if discuss.should_resume(prev, "submitted"):
            discuss.resume_control()
    return out
