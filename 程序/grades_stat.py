#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成绩统计：把 grades.all_courses() 的原始成绩按「平台 → 课程 → 考核项」汇总。

口径（照抄 grades.py 的实测结论，不另造公式）：
  - 考核项加权得分取成绩页「加权得分」列 weighted_v，这是平台自己的口径；
    grades.plan_discuss() 的 score/100*weight 只用来做一致性校验，不参与合计。
  - 课程总分 total 由 grades.parse() 给出：页面「当前得分」行，
    缺失时 = Σ 考核项加权得分。
  - 平台小计、全局合计一律由明细逐项累加，不另给公式，保证能手工核对。

去重：
  - 课程键 = (platform, course_id)；考核项键 = (platform, course_id, name)
  - 重复项不参与合计，但计入 audit.dropped_*，方便发现上游重复。

平台归属（三种来源都写进 platform_src，界面可核对，不做静默猜测）：
  1) overrides：grades_platforms.json 人工指定
  2) tasks.json 的 groups[].platform（中文名/别名经归一转短名）
  3) 兜底 uooc：grades.py 的 RESULT_URL 是优课成绩页专属，成绩只可能来自这里
"""
import json
import os
import time

SNAPSHOT = "grades_snapshot.json"

PLANNED = [{"key": "zhihuishu", "name": "智慧树"}]

ALIAS = {
    "uooc": "uooc", "优课": "uooc", "uooc.net.cn": "uooc",
    "chaoxing": "chaoxing", "xuexitong": "chaoxing", "学习通": "chaoxing",
    "超星": "chaoxing", "chaoxing.com": "chaoxing",
    "zhihuishu": "zhihuishu", "智慧树": "zhihuishu",
    "yuketang": "yuketang", "雨课堂": "yuketang",
}


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _r2(v):
    return round(v + 0.0, 2)


def normalize_platform(v):
    """中文名 / 别名 / 短名 -> 平台短名；认不出返回空串。"""
    s = str(v or "").strip()
    if not s:
        return ""
    hit = ALIAS.get(s) or ALIAS.get(s.lower())
    if hit:
        return hit
    try:
        import platforms
        a = platforms.get_by_key(s)
        if a:
            return platforms.key_of(a) or ""
    except Exception:
        pass
    return ""


def known_platforms():
    """真实适配器两家 + 前端已登记但未接入的两家。has_source = 有没有成绩页接口。"""
    out = []
    try:
        import platforms
        for d in platforms.describe():
            out.append({"key": d["key"], "name": d["name"],
                        "has_source": d["key"] in ("uooc", "yuketang"), "planned": False})
    except Exception:
        out = [{"key": "uooc", "name": "优课", "has_source": True, "planned": False},
               {"key": "chaoxing", "name": "学习通", "has_source": False, "planned": False},
               {"key": "yuketang", "name": "雨课堂", "has_source": True, "planned": False}]
    for p in PLANNED:
        out.append({"key": p["key"], "name": p["name"],
                    "has_source": False, "planned": True})
    return out


def groups_from_tasks(tasks):
    """tasks.json -> {课程ID: 平台原始值}。default 组是占位，不算课程。"""
    out = {}
    for g in (tasks or {}).get("groups") or []:
        key = str((g or {}).get("key") or "").strip()
        if key and key != "default":
            out[key] = (g or {}).get("platform", "")
    return out


def platform_of(course_id, group_map=None, overrides=None):
    """返回 (平台短名, 归属来源)。兜底永远是「按成绩页来源推断」的优课。"""
    c = str(course_id or "").strip()
    k = normalize_platform((overrides or {}).get(c))
    if k:
        return k, "人工指定"
    k = normalize_platform((group_map or {}).get(c))
    if k:
        return k, "tasks.json"
    return "uooc", "按成绩页来源推断"


def build(courses, tasks=None, overrides=None, generated_at=None,
          cached_at="", source="grades.all_courses"):
    """把 all_courses() 的原始行汇总成可核对的统计结果。

    纯函数：不读文件、不碰浏览器、不写盘。测试可以直接喂假数据。
    """
    rows = list(courses or [])
    gmap = groups_from_tasks(tasks)
    ov = overrides or {}

    buckets = {}
    seen_course = set()
    dropped_courses = 0
    read_empty_courses = 0
    source_items = 0
    unique_items = 0
    dropped_items = 0
    formula_diff_items = 0
    diff_courses = []

    for row in rows:
        row = row or {}
        cid = str(row.get("course_id") or "").strip()
        if not cid:
            continue
        # 成绩页没读出来（read_empty，grades.read_course 重试 3 次仍为空）：
        # total=0/items=[] 是假 0 分课，不进统计，只留痕。
        if row.get("read_empty"):
            read_empty_courses += 1
            continue
        explicit_plat = normalize_platform(row.get("platform"))
        if normalize_platform(ov.get(cid)):
            plat, psrc = platform_of(cid, gmap, ov)
        elif explicit_plat:
            plat = explicit_plat
            psrc = str(row.get("platform_src") or "平台成绩接口")
        else:
            plat, psrc = platform_of(cid, gmap, ov)
        ckey = (plat, cid)
        if ckey in seen_course:
            dropped_courses += 1
            continue
        seen_course.add(ckey)

        items = []
        seen_item = set()
        for it in (row.get("items") or []):
            it = it or {}
            source_items += 1
            name = str(it.get("name") or "").strip() or "(未命名)"
            ikey = (plat, cid, name)
            if ikey in seen_item:
                dropped_items += 1
                continue
            seen_item.add(ikey)
            wv = _f(it.get("weight_v"), 0.0)
            sv = _f(it.get("score_v"), 0.0)
            wdv = _f(it.get("weighted_v"), 0.0)
            calc = _r2(sv / 100.0 * wv)
            if abs(wdv - calc) > 0.005:
                formula_diff_items += 1
            items.append({
                "name": name,
                "weight": wv,
                "weight_raw": str(it.get("weight") or ""),
                "score": sv,
                "score_raw": str(it.get("score") or ""),
                "done": int(_f(it.get("done_v"), 0)),
                "weighted": wdv,
                "weighted_calc": calc,
            })
        unique_items += len(items)

        weighted_sum = _r2(sum(x["weighted"] for x in items))
        total = _f(row.get("total"), weighted_sum)
        diff = _r2(total - weighted_sum)
        if abs(diff) > 0.05:
            diff_courses.append({"course_id": cid, "course": str(row.get("course") or ""),
                                 "diff": diff})
        buckets.setdefault(plat, []).append({
            "course_id": cid,
            "course": str(row.get("course") or cid),
            "platform": plat,
            "platform_src": psrc,
            "total": _r2(total),
            "weighted_sum": weighted_sum,
            "diff": diff,
            "item_count": len(items),
            "items": items,
        })

    plats = []
    for p in known_platforms():
        cs = buckets.get(p["key"], [])
        tsum = _r2(sum(c["total"] for c in cs))
        wsum = _r2(sum(c["weighted_sum"] for c in cs))
        icount = sum(c["item_count"] for c in cs)
        plats.append({
            "key": p["key"], "name": p["name"],
            "has_source": bool(p["has_source"]), "planned": bool(p["planned"]),
            "course_count": len(cs), "item_count": icount,
            "total_sum": tsum,
            "total_avg": _r2(tsum / len(cs)) if cs else 0.0,
            "weighted_sum": wsum,
            "courses": cs,
        })

    course_count = sum(p["course_count"] for p in plats)
    item_count = sum(p["item_count"] for p in plats)
    total_sum = _r2(sum(p["total_sum"] for p in plats))
    weighted_sum = _r2(sum(p["weighted_sum"] for p in plats))

    return {
        "ok": True,
        "generated_at": generated_at or time.strftime("%Y-%m-%d %H:%M:%S"),
        "cached_at": cached_at or "",
        "source": source,
        "platforms": plats,
        "totals": {
            "course_count": course_count,
            "item_count": item_count,
            "total_sum": total_sum,
            "total_avg": _r2(total_sum / course_count) if course_count else 0.0,
            "weighted_sum": weighted_sum,
        },
        "audit": {
            "source_courses": len(rows),
            "unique_courses": course_count,
            "dropped_courses": dropped_courses,
            "read_empty_courses": read_empty_courses,
            "source_items": source_items,
            "unique_items": unique_items,
            "dropped_items": dropped_items,
            "coverage_ok": (course_count == len(seen_course)
                            and item_count == unique_items
                            and weighted_sum == _r2(sum(
                                c["weighted_sum"] for p in plats for c in p["courses"]))),
            "dedup_key": "platform+course_id / platform+course_id+item.name",
            "formula": "考核项取页面「加权得分」列；课程总分取页面「当前得分」（缺失时 Σ 加权）",
            "check_formula": "score/100×weight 仅作校验，不参与合计",
            "formula_diff_items": formula_diff_items,
            "total_diff_courses": diff_courses,
        },
    }


def snapshot_path(path=None):
    if path:
        return path
    import sysplat
    return os.path.join(sysplat.app_dir(), SNAPSHOT)


def snapshot_save(rows, path=None, cached_at=""):
    """真读成绩后落一份快照：服务重启不丢，日常查看秒开。原子写。"""
    p = snapshot_path(path)
    d = {"updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
         "source": "grades.all_courses", "cached_at": cached_at,
         "courses": list(rows or [])}
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    import sysplat
    sysplat.replace_retry(tmp, p)
    return d


def snapshot_load(path=None):
    try:
        with open(snapshot_path(path), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("courses"), list):
            return d
    except (OSError, ValueError):
        pass
    return None


def overrides_load(path=None):
    """可选的人工平台映射；文件不存在就当没有，绝不猜。"""
    try:
        import sysplat
        p = path or os.path.join(sysplat.app_dir(), "grades_platforms.json")
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, ValueError, ImportError):
        pass
    return {}
