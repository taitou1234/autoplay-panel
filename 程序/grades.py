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
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp                                                      # noqa: E402
import discuss                                                  # noqa: E402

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
    # full        = 照差额刷满
    # participate = 只保证参与（累计发到 participate_posts 条就停）
    # auto        = 需要条数 > auto_full_limit 时自动降成参与档
    # 实测 1249260683 每条只 +1 分，刷满要 94 条 —— 那已经不是学习，
    # 是刷屏，平台侧也有被判异常的风险，所以默认不干。
    "policy": "auto",
    "auto_full_limit": 30,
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


def save_conf(d):
    with open(CONF_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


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
        with open(HIST_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def local_names():
    """本地课程名表：courses.json（扫到的）先垫，course_names.json（手工登记）覆盖。

    只取「键是数字、值是字符串」的项，course_names.json 里那两条说明/例子不会被当成课程。
    """
    out = {}
    for fn in ("courses.json", "course_names.json"):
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

    # 刷多少条：满档照差额刷；参与档只保证累计到 participate_posts 条。
    # auto 在「刷满要发的条数 > auto_full_limit」时降成参与档（1 分/条那门课）。
    policy = str(rule.get("policy") or "auto").lower()
    limit = int(rule.get("auto_full_limit") or 30)
    part = int(rule.get("participate_posts") or 5)
    if policy == "auto":
        policy = "participate" if (need or 0) > limit else "full"
    if policy == "participate":
        target = max(0, min(need or 0, part - done))
    else:
        target = need or 0

    return {
        "course_id": str(course_id),
        "weight": weight,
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
        "full": left_score <= 0,
    }


def read_rows(port, course_id):
    discuss._ev(port, "location.href=%s" % json.dumps(RESULT_URL % course_id))
    import time as _t
    _t.sleep(6)
    discuss._ev(port, "location.reload()")
    _t.sleep(8)
    raw = discuss._ev(port, ROWS_JS) or "[]"
    try:
        return json.loads(raw)
    except Exception:
        return []


def read_course(port, course_id):
    rows = read_rows(port, course_id)
    d = parse(rows)
    d["course_id"] = str(course_id)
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
        d = read_course(port, course_id)
        it = d["by_name"].get("讨论")
        got = None
        if it:
            got = it.get("done_v")
        if got is not None and want_done is not None and got >= want_done:
            return d, True
        if i + 1 < tries:
            _t.sleep(gap)
    return d, False


def all_courses(port=None, ids=None):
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
            import time as _t
            _t.sleep(6)
            raw = discuss._ev(port, COURSES_JS) or "[]"
            try:
                items = [x for x in json.loads(raw) if x.get("id")]
            except Exception:
                items = []
            ids = [x["id"] for x in items]
            # 页面上的课名补进名字表（本地表里手工登记过的优先，不覆盖）
            for x in items:
                nm = (x.get("name") or "").strip()
                if nm and not names.get(str(x["id"])):
                    names[str(x["id"])] = nm
        conf = load_conf()
        hist = hist_read()
        out = []
        for cid in ids:
            d = read_course(port, cid)
            item = d["by_name"].get("讨论")
            plan = plan_discuss(cid, item, conf, hist) if item else None
            out.append({"course_id": cid, "course": names.get(str(cid), ""),
                        "total": d["total"], "items": d["items"], "discuss": plan})
        hist_write(hist)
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
