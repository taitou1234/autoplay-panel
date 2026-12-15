#!/usr/bin/env python3
"""作业截止时间：优课作业页自动抓 + 手动兜底。

为什么单独一个文件：serve.py 已经两千多行，抓取（后台标签页 + 表格解析）放进去
既不好测也不好读。

实测结构（2026-11-14，三门课全对上）：
    https://www.uooc.net.cn/home/course/<courseId>#/homework
    table.table-hw tbody tr   （Angular ng-repeat）
      td[0] 名称  td[1] 开始日期  td[2] 截止日期  td[3] 状态  td[4] 分数  td[5] 操作
    日期形如 2026-12-05 12:00:00；状态 未提交 / 已批改 / 已过期。

存储（hw_deadlines.json）：
    items[id] = {name, course, platform, course_id, due, start, status, src, ...}
    src = auto   自动抓的，每次刷新覆盖（用户手改过的会降级成 manual 保住）
    src = manual 用户手设的，抓取不覆盖
    src = task   从 tasks.json 的 state=manual 推出来的章节测验（学习通那类没有作业页）
"""
import json
import os
import re
import sys
import time

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

try:
    import sysplat
    HERE = sysplat.app_dir()
except Exception:
    sysplat = None
    HERE = _SRC_DIR
DUE_PATH = os.path.join(HERE, "hw_deadlines.json")
TASKS_PATH = os.path.join(HERE, "tasks.json")
UOOC_HW_URL = "https://www.uooc.net.cn/home/course/%s#/homework"
MAX_ITEMS = 800

# 抓作业页各阶段的轮询参数（秒）。测试里会调小，避免真的等。
_TAB_WAIT = 10.0     # 后台标签页出现在 /json/list 的上限（原 30×0.4=12 秒）
_TAB_POLL = 0.15
_READY_POLL = 0.25   # 等 table.table-hw 出现的轮询间隔（原 0.5 秒）
_READY_WAIT = 22.0
_ROWS_WAIT = 1.2     # 表格出现后等行渲染出来的上限（以前固定 sleep 0.7 秒再读一次）
_ROWS_POLL = 0.15

# 表格必须已经渲染出来，否则就是登录失效 / 课程不存在
READY_JS = "!!document.querySelector('table.table-hw')"
ROWS_JS = r"""(function(){
  var out=[];
  var rows=document.querySelectorAll('table.table-hw tbody tr');
  for (var i=0;i<rows.length;i++){
    var td=rows[i].children;
    if (!td || td.length<4) continue;
    out.push({
      name:(td[0].innerText||'').replace(/\s+/g,' ').trim(),
      start:(td[1].innerText||'').trim(),
      due:(td[2].innerText||'').trim(),
      status:(td[3].innerText||'').trim(),
      score:((td[4]||{}).innerText||'').trim()
    });
  }
  return JSON.stringify(out);
})()"""


# ---------------------------------------------------------------- id
def _b36(n):
    ds = "0123456789abcdefghijklmnopqrstuvwxyz"
    if n == 0:
        return "0"
    out = []
    while n:
        out.append(ds[n % 36])
        n //= 36
    return "".join(reversed(out))


def item_id(plat_key, course_key, name):
    """和前端 hwHash 必须逐位一致（djb2 over UTF-16 码元 + base36）。

    前端算出来的是同一条作业的 id：两边不一致，用户手设的时间就会
    挂在另一个 id 上，表现成「设了但刷新又变回自动值」。
    """
    h = 5381
    raw = ("%s|%s|%s" % (plat_key or "", course_key or "", name or "")).encode("utf-16-le")
    for i in range(0, len(raw), 2):
        cu = raw[i] | (raw[i + 1] << 8)
        h = (h * 33 + cu) & 0xFFFFFFFF
    return "h" + _b36(h)


# ---------------------------------------------------------------- 存取
def load():
    try:
        with open(DUE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("items"), dict):
        d["items"] = {}
    return d


def save(d):
    os.makedirs(os.path.dirname(DUE_PATH), exist_ok=True)
    tmp = DUE_PATH + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    if sysplat is not None:
        sysplat.replace_retry(tmp, DUE_PATH)
    else:
        os.replace(tmp, DUE_PATH)


def due_norm(s):
    """"2026-12-05 12:00:00" → "2026-12-05T12:00"（datetime-local 的值）"""
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", s or "")
    if not m:
        return ""
    return "%s-%s-%sT%s:%s" % m.groups()


# ---------------------------------------------------------------- 课程
def courses():
    """优课课程：tasks.json 里 platform 不是学习通、key 是课号的那些。

    Java 那门 platform 字段实测是空串（驱动没标），但课程号确实在优课；
    所以这里只排除学习通，不搞「必须是优课」的白名单，否则会漏课。
    """
    try:
        with open(TASKS_PATH, "r", encoding="utf-8") as f:
            td = json.load(f)
    except Exception:
        td = {}
    out = []
    for g in td.get("groups") or []:
        key = str(g.get("key") or "")
        if not key.isdigit():
            continue
        if (g.get("platform") or "").strip() in ("学习通", "雨课堂"):
            continue
        out.append({"course_id": key, "name": g.get("name") or ""})
    return out


def tasks_manual():
    """tasks.json 里 state==='manual' 的章节测验 —— 作业页上没有它们（那是目录节点）。"""
    try:
        with open(TASKS_PATH, "r", encoding="utf-8") as f:
            td = json.load(f)
    except Exception:
        return []
    out = []
    for g in td.get("groups") or []:
        plat = (g.get("platform") or "").strip()
        pkey = {"学习通": "chaoxing", "优课": "uooc", "雨课堂": "yuketang"}.get(plat, "")
        for t in g.get("tasks") or []:
            if t.get("state") != "manual":
                continue
            name = str(t.get("name") or "").strip()
            if not name:
                continue
            out.append({
                "id": item_id(pkey, str(g.get("key") or ""), name),
                "name": name, "course": g.get("name") or "",
                "platform": plat or "未知", "course_id": str(g.get("key") or ""),
                "due": "", "start": "", "status": "", "src": "task",
            })
    return out


# ---------------------------------------------------------------- 抓取
def _ev(c, expr):
    r = c.call("Runtime.evaluate",
               {"expression": expr, "returnByValue": True, "awaitPromise": True})
    if not r or r.get("exceptionDetails"):
        return None
    return (r.get("result") or {}).get("value")


def fetch_course(port, cid, wait=_READY_WAIT):
    """后台标签页打开作业页读表格。返回 (rows, err)；rows=None 表示失败。"""
    import cdp
    b = None
    tid = None
    try:
        b = cdp.connect(cdp.version_info(port)["webSocketDebuggerUrl"])
        r = b.call("Target.createTarget",
                   {"url": UOOC_HW_URL % cid, "background": True})
        tid = (r or {}).get("targetId")
        if not tid:
            return None, "打不开后台标签页"
        # 先查再睡、间隔 0.15 秒：原来睡 0.4 秒才第一次查，每门课白等 0.4 秒起
        page = None
        tab_end = time.time() + _TAB_WAIT
        while True:
            try:
                page = next((t for t in cdp.list_targets(port)
                             if t.get("id") == tid), None)
            except Exception:
                page = None
            if page and page.get("webSocketDebuggerUrl"):
                break
            if time.time() >= tab_end:
                break
            time.sleep(_TAB_POLL)
        if not (page and page.get("webSocketDebuggerUrl")):
            return None, "标签页没起来"
        c = cdp.connect(page["webSocketDebuggerUrl"])
        try:
            end = time.time() + wait
            ready = False
            while time.time() < end:
                if _ev(c, READY_JS) is True:
                    ready = True
                    break
                time.sleep(_READY_POLL)
            if not ready:
                title = str(_ev(c, "document.title") or "")
                href = str(_ev(c, "location.href") or "")
                if "login" in href.lower() or "登录" in title:
                    return None, "登录失效，请先在浏览器里登录优课"
                return None, "作业页没加载出来（%s）" % (title or href)[:50]
            # 表格出来时行往往已经渲染好：轮询到有行就走，不再固定睡 0.7 秒。
            # 真的有 0 条作业（空表）则最多等 _ROWS_WAIT 后按空列表返回。
            rows_end = time.time() + _ROWS_WAIT
            rows = []
            while True:
                raw = _ev(c, ROWS_JS)
                try:
                    rows = json.loads(raw) if isinstance(raw, str) and raw else []
                except Exception:
                    rows = []
                if rows or time.time() >= rows_end:
                    break
                time.sleep(_ROWS_POLL)
            return rows, ""
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
    except Exception as e:
        # 原始异常是英文的 "<urlopen error [Errno 61] Connection refused>"，
        # 直接摆到面板上等于没说人话（用户 2026-11-23 反馈过文案问题）。
        _m = str(e)
        if ("Connection refused" in _m or "Errno 61" in _m or "10061" in _m
                or "拒绝" in _m):
            _m = "打不开刷课浏览器（调试端口没在监听）—— 先双击「一键刷课」把它拉起来"
        elif "timed out" in _m or "超时" in _m:
            _m = "浏览器没响应（超时）—— 关掉重开一次「一键刷课」再试"
        return None, _m[:110]
    finally:
        if b is not None:
            if tid:
                try:
                    b.call("Target.closeTarget", {"targetId": tid})
                except Exception:
                    pass
            try:
                b.ws.close()
            except Exception:
                pass


def sync(port=None, ids=None):
    """逐课抓一遍，合并进 hw_deadlines.json。"""
    if port is None:
        port = 9222
    d = load()
    items = d["items"]
    cs = courses()
    if ids:
        cs = [c for c in cs if c["course_id"] in ids]
    st = {"ok": True, "courses_ok": 0, "courses_all": len(cs),
          "auto": 0, "kept_manual": 0, "dropped": 0, "errors": []}
    seen = set()
    done = set()
    for c in cs:
        rows, err = fetch_course(port, c["course_id"])
        if rows is None:
            st["errors"].append({"course": c["name"], "msg": err})
            continue
        st["courses_ok"] += 1
        done.add(c["course_id"])
        for r in rows:
            name = (r.get("name") or "").strip()
            due = due_norm(r.get("due"))
            if not name or not due:
                continue
            iid = item_id("uooc", c["course_id"], name)
            old = items.get(iid) or {}
            rec = {
                "name": name, "course": c["name"], "platform": "优课",
                "course_id": c["course_id"], "due": due,
                "start": due_norm(r.get("start")), "status": (r.get("status") or "").strip(),
                "score": (r.get("score") or "").strip(),
                # 平台原始值永远单独留一份：用户手改后 due 变成他的值，
                # 清除手改时得能回落到这里（丢了就只能连记录一起删掉）
                "auto_due": due,
                "src": "auto", "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            if old.get("src") == "manual":
                # 用户手改过时间：保住他的值，只把平台状态带回来
                rec["due"] = old.get("due") or due
                rec["src"] = "manual"
                st["kept_manual"] += 1
            items[iid] = rec
            seen.add(iid)
            st["auto"] += 1

    # 同步雨课堂作业/考试待办（如果浏览器里开着雨课堂）
    ykt_res = {"ok": False, "courses_ok": 0, "courses_all": 0, "items": [], "errors": []}
    try:
        import yuketang_sync
        ykt_res = yuketang_sync.sync_todos(port=port)
    except Exception:
        pass
    ykt_done = set()
    if ykt_res.get("ok"):
        st["courses_all"] += int(ykt_res.get("courses_all") or 0)
        st["courses_ok"] += int(ykt_res.get("courses_ok") or 0)
        # 先把「这次确实读到学习日志的课」全部登记进来，再往里塞具体待办。
        # 只按「有 todo 的行」登记的话，某门课全交完、这次 0 条待办时，
        # 它的 cids 不在集合里，下面 gone 的判定就会跳掉它，旧待办永久残留。
        for _c in ykt_res.get("course_ids") or []:
            _c = str(_c or "").strip()
            if _c:
                ykt_done.add(_c)
        for r in ykt_res.get("items") or []:
            cid = str(r.get("course_id") or "").strip()
            name = (r.get("name") or "").strip()
            if not cid or not name:
                continue
            ykt_done.add(cid)
            due = due_norm(r.get("due")) or (r.get("due") or "")
            iid = item_id("yuketang", cid, name)
            old = items.get(iid) or {}
            rec = {
                "name": name, "course": r.get("course") or "", "platform": "雨课堂",
                "course_id": cid, "due": due,
                "start": due_norm(r.get("start")) or (r.get("start") or ""),
                "status": (r.get("status") or "").strip(),
                "score": (r.get("score") or "").strip(),
                "kind": r.get("kind") or "作业",
                "auto_due": due,
                "src": "auto", "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            if old.get("src") == "manual":
                rec["due"] = old.get("due") or due
                rec["src"] = "manual"
                st["kept_manual"] += 1
            items[iid] = rec
            seen.add(iid)
            st["auto"] += 1
    elif not cs and ykt_res.get("errors"):
        st["errors"].extend(ykt_res.get("errors") or [])

    if not cs and not ykt_res.get("ok"):
        st["msg"] = "还没扫到课程：先打开优课或雨课堂课程页，再回来刷新"
        st["hint"] = "no_courses"
        return st

    # 抓成功的课里，上次还在、这次没了的 auto 项 = 平台删了/改名了
    done_all = done | ykt_done
    gone = [k for k, v in items.items()
            if v.get("src") == "auto" and v.get("course_id") in done_all and k not in seen]
    for k in gone:
        items.pop(k, None)
    st["dropped"] = len(gone)
    if len(items) > MAX_ITEMS:
        st["ok"] = False
        st["msg"] = "作业条数超过上限，已跳过写入"
        return st
    # auto_at 只在真抓到东西时才更新。
    # 原来是无条件写：一门课都抓不到（登录失效 / 页面改版 / 行结构变了）也把时间
    # 刷成「刚刚」，界面上显示一个假的抓取时间，让人以为数据是新的 —— 实际 items
    # 还停在上一次成功的那天（2026-11-23 用户发现：auto_at 18:03，11 条全是 11-14 抓的）。
    if st["courses_ok"] and st["auto"]:
        d["auto_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d.pop("auto_fail", None)
    else:
        d["auto_fail"] = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "msg": (st["errors"][0]["msg"] if st.get("errors") else "没读到任何作业行"),
        }
    save(d)
    return st


def collect():
    """给前端的一份完整清单：抓到的 + 手设的 + tasks.json 的章节测验。

    优课那几门有作业页的，目录里的「章节测验」不再重复列 —— 作业页是平台
    自己维护的清单，比目录节点准；两套都列会让人以为多了十几项待办。
    """
    d = load()
    items = dict(d["items"])
    uooc_ids = {c["course_id"] for c in courses()}
    for t in tasks_manual():
        if t["course_id"] in uooc_ids:
            continue
        if t["id"] in items and items[t["id"]].get("src") != "task":
            continue      # 用户已经给它手设过时间，别被目录版本覆盖
        items[t["id"]] = t
    return {"ok": True, "items": items, "updated": d.get("updated") or "",
            "auto_at": d.get("auto_at") or "",
            "auto_fail": d.get("auto_fail") or {}}


def put(hid, name="", course="", platform="", due=""):
    """手设 / 清除。due 空 = 清除；如果原来是自动抓的，清掉后回落到自动值。"""
    d = load()
    items = d["items"]
    hid = str(hid or "").strip()
    if not hid or len(hid) > 80:
        raise ValueError("缺作业 id")
    if due:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", str(due).strip())
        if not m:
            raise ValueError("截止时间格式不对")
        due = "%s-%s-%sT%s:%s" % m.groups()
        old = items.get(hid) or {}
        items[hid] = {
            "name": str(name or old.get("name") or "")[:200],
            "course": str(course or old.get("course") or "")[:200],
            "platform": str(platform or old.get("platform") or "")[:40],
            "course_id": old.get("course_id") or "",
            "start": old.get("start") or "",
            "status": old.get("status") or "",
            "score": old.get("score") or "",
            "src": "manual", "due": due,
            "auto_due": old.get("auto_due") or (old.get("due") if old.get("src") == "auto" else ""),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    else:
        old = items.get(hid)
        if old and old.get("src") == "manual":
            auto = old.get("auto_due") or ""
            if auto:
                old["due"] = auto
                old["src"] = "auto"
                items[hid] = old
            else:
                items.pop(hid, None)
        else:
            items.pop(hid, None)
    d["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save(d)
    return collect()


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "courses":
        for c in courses():
            print(c)
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "list":
        print(json.dumps(collect(), ensure_ascii=False, indent=1))
        sys.exit(0)
    t0 = time.time()
    r = sync()
    print(json.dumps(r, ensure_ascii=False, indent=1))
    print("耗时 %.1f 秒" % (time.time() - t0))
