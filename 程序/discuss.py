#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优课「讨论」自动作答引擎（第一版）。

链路：优课标签页抓话题 → DeepSeek 网页自动提问并读回答 → 写回优课输入框
     →（可选）点发表 → 处理 1 分钟冷却。

不依赖任何第三方库：浏览器控制走本仓库的 cdp.py（纯标准库 WebSocket + CDP）。

三条铁律：
1. **默认不提交**。填完就停，要提交必须显式 --submit。
2. **看不到的东西不猜**。选择器没命中时输出 dump 诊断，不"硬找第一个输入框"。
3. **冷却不能绕，只能等**。等超过上限就退出并说明原因。

用法：
    python3 discuss.py --dump            # 打印优课讨论页结构（第一件事先跑这个）
    python3 discuss.py --dry-run         # 抓题 + 问 DeepSeek + 打印答案，不写页面
    python3 discuss.py --once            # 抓题 → 问 → 填进输入框（不提交）
    python3 discuss.py --once --submit   # 连提交一起做
    python3 discuss.py --loop            # 循环处理（每轮自动处理冷却）
    python3 discuss.py --state           # 看当前状态
    python3 discuss.py --history         # 看答过哪些话题
    python3 discuss.py --stop            # 让正在跑的那一轮停下
    python3 discuss.py --once --force    # 同一题也重答（跳过两小时查重）
"""
import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp  # noqa: E402
try:
    import sysplat  # noqa: E402
    HERE = sysplat.app_dir()
    RES = sysplat.res_dir()
except Exception:                                     # 脱离挂机助手单独跑也能用
    HERE = RES = os.path.dirname(os.path.abspath(__file__))

def _replace_atomic(src, dst):
    try:
        sysplat.replace_retry(src, dst)
    except NameError:
        os.replace(src, dst)


STATE_PATH = os.path.join(HERE, "discuss_state.json")
CONF_PATH = os.path.join(HERE, "discuss.json")
RATE_PATH = os.path.join(HERE, "discuss_rate.json")
LOG_PATH = os.path.join(HERE, "discuss.log")
# 答过的话题指纹。讨论页没有「我回过没」的可靠标记（回复列表结构随版本变），
# 只能自己记：同一道题在两小时内重复跑，直接拦下 —— 否则点两次「自动回复」
# 就是往同一个话题下发两条几乎一样的回复，平台上看着就是刷屏。
HISTORY_PATH = os.path.join(HERE, "discuss_history.json")
HISTORY_MAX = 80

# 逐条讨论的执行流水（jsonl）。每发一条写一行，用来事后核对：
# 哪门课哪个板块、哪个话题、答了什么、提交了没、成绩从多少涨到多少。
# 和 discuss.log（面向过程的滚动日志）分工不同：那个是排障用的，
# 这个是验收用的，字段固定、不会被行数冲掉。
RUNLOG_PATH = os.path.join(HERE, "discuss_runs.jsonl")
RUNLOG_MAX = 600

# 每门课固定用哪个 DeepSeek 会话。课程 id → {url, conv_id, course, updated}。
# 为什么要存：DeepSeek 的会话地址是 /a/chat/s/<id>，认住这个地址就能
# 「换课 = 换会话，同一门课一直用同一个会话」，不会每问一题就多一段对话。
CONV_PATH = os.path.join(HERE, "discuss_convs.json")
CONV_HOME = "https://chat.deepseek.com/"
CONV_KEY_DEFAULT = "default"
CONV_URL_RE = re.compile(r"chat\.deepseek\.com/a/chat/s/([0-9A-Za-z_-]+)")

# ---- 默认配置（可被 discuss.json 覆盖）--------------------------------------
DEFAULT_CONF = {
    # 讨论帖的冷却时间（秒）。页面提示会覆盖它，这个只是页面不提示时的兜底。
    "cooldown": 60,
    # 一轮最多等冷却多久（秒）。超过就放弃，避免程序挂死。
    "max_wait": 240,
    # 等 DeepSeek 出完整答案的上限（秒）
    "ds_timeout": 150,
    # 两次提问之间最短间隔（秒）+ 随机抖动上限。别贴着官网上限打，
    # 免费额度账号被限流一次要等好几分钟。
    "ds_min_gap": 12,
    "ds_jitter": 6,
    # 滚动一小时内最多问几次（超过就停，等窗口过去）。
    # 注意这是「总量」限制，不是单次间隔：发帖这边平台每条约 60 秒冷却，
    # 实际提问本来就隔了 65~75 秒，DeepSeek 的 12 秒短间隔通常用不上。
    # 2026-11-12 从 20 调到 30，21:07 又调到 55：发帖间隔改成 70~90 秒后
    # 每小时最多要问 51 次，30 会把自己卡住（额度用完就干等窗口）。
    "ds_hourly": 55,
    # 两条帖子之间的目标间隔（秒）。2026-11-12 用户口径：
    # 「一条 70-90 秒，DeepSeek 冷却时间在这个里面等」——
    # 也就是从「上一条提交」到「下一条提交」总共这么多，DS 那 12~18 秒
    # 算在里面，不额外叠加。平台冷却 60 秒，70 秒只留 10 秒余量。
    "post_gap_min": 70,
    "post_gap_max": 90,
    # True = 填完自动点「发表」；False = 只填，等人点
    "auto_submit": False,
    # 每门课固定用同一个 DeepSeek 会话：同一门课的话题连在一起，
    # 换课才切到另一段对话。关掉就沿用旧行为（所有课共用当前会话）。
    "one_chat_per_course": True,
    # 提问模板。{q} 会被替换成话题正文。
    "prompt": (
        "你是大学生，请针对下面的课程讨论话题写一条讨论回复。\n"
        "要求：中文，口语但有条理，150~300 字，直接给正文；"
        "不要写「作为一个AI」，不要分点标题，不要复述题目。\n"
        "只输出回复正文，不要任何前后缀说明。\n\n"
        "话题：\n{q}"
    ),
    # 小于这个字数视为答案无效（模型道歉/拒答时通常很短）
    "min_answer": 40,
    # 同一话题多久内不许重复答（秒）。0 = 不查重。
    # 注意：综合讨论连轮（discuss_cycle）里每条都传 force=True 绕过这一层，
    # 那边改用「同一帖最多发几次 + 间隔」控制，见 ds_same_post_max。
    "dup_window": 7200,
    # 同一个帖子（href）最多回复几次 —— 这是**上限**，实际次数按素材总量算：
    # 帖子够多 → 每条只回 1 次，根本不重复；帖子不够（差额摊不平）→
    # 才按 repeat_cap() 摊到每条帖上，封顶在这里。0 = 不限（旧的每轮全刷一遍）。
    "ds_same_post_max": 6,
    # 同一帖两次回复之间至少隔多久（秒）。0 = 不管（2026-11-12 用户明确：
    # 「不用两次之间隔多少，不管的」），只按次数上限控制。
    "ds_same_post_gap": 0,
    # 后台静默模拟聚焦，避免窗口最小化时被浏览器节流导致「点了发送但输入框没清空」。
    # 旧版调用 Page.bringToFront 会在 Windows 上把已最小化的窗口反复强行弹到前台；
    # 现已改为 Emulation.setFocusEmulationEnabled（只让页面以为自己有焦点，不弹窗口）。
    # 默认 False；只有显式设为 "force" 时才会真的把窗口切到前台。
    "focus_ds": False,
    # 整批（按成绩刷满）跑完把「涨了多少分」推到手机（走 netnotify.py）。
    # 没配手机通道时静默跳过；只有真发了帖才推，不发空通知。
    "notify_batch": True,
    # 成绩缓存可以沿用多久（秒）。一轮发完会按已发条数把缓存往前推，
    # 下一轮在这段时间内直接复用，不再逐课重读（每门约 15 秒）。
    # 0 = 每次都重读。
    "grades_reuse_sec": 900,
    # 综合讨论自动发表（discuss_cycle.py）：课程顺序与帖子遍历方向。
    # 放在默认配置里，load_conf() 才会把看板上的选择读回来。
    "cycle_order": "asc",
    "cycle_direction": "new_first",
}
# 模型拒答的典型开头，命中就不往页面里写
BAD_ANSWER_RE = re.compile(r"^(抱歉|对不起|我无法|作为一个?AI|我不能|无法回答|很抱歉)")


def log(*a):
    msg = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass
    try:
        print(msg, flush=True)
    except Exception:
        # 后台看板所依附的终端已关闭时（macOS 会报 [Errno 5] Input/output error），
        # 绝不能让一行控制台打印把讨论/刷课任务直接炸停。
        pass


def notify_phone(title, body, level="info"):
    """推一条到手机。没配通道、推送失败都不抛异常，只记一行日志。

    走的是刷课那套 netnotify（Bark / Server酱 / 企业微信 / PushDeer），
    所以不用在讨论这边再配一遍密钥。同一条文案 5 分钟内只发一次（那边自带去重）。
    """
    try:
        import netnotify
        if not netnotify.available():
            log("[通知] 没配手机通道，跳过推送")
            return False
        netnotify.send(title, body, level=level)
        return True
    except Exception as e:
        log("[通知] 推送失败：%s" % str(e)[:100])
        return False


def _batch_notify_text(out, delta_total, names=None):
    """整批结果的推送文案：标题一句话 + 每门课一行。"""
    names = names or {}
    lines = []
    for c in out.get("courses") or []:
        if not c.get("posted"):
            continue
        cid = str(c.get("course_id"))
        nm = (names.get(cid) or ("课程 %s" % cid)).replace("优课在线-", "")[:16]
        lines.append("%s：发 %d 条，%s→%s 分"
                     % (nm, c["posted"], c.get("score_before", "-"), c.get("score", "-")))
    if delta_total:
        title = "讨论刷分完成 · +%s 分" % delta_total
    else:
        title = "讨论发了 %d 条（分数还没变）" % out.get("posted", 0)
    return title, "\n".join(lines[:8]) or "本轮没有新增"


def load_conf():
    conf = dict(DEFAULT_CONF)
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            for k in DEFAULT_CONF:
                if k in user:
                    conf[k] = user[k]
    except Exception:
        pass
    # 环境变量兜底（打包后改 json 麻烦时用）
    if os.environ.get("DISCUSS_AUTO_SUBMIT") in ("1", "true", "yes"):
        conf["auto_submit"] = True
    return conf


def save_conf(conf):
    """原子写：偏好文件写成半截，读侧会静默回默认值（=用户的选择没了）。"""
    tmp = CONF_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        _replace_atomic(tmp, CONF_PATH)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


def read_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_state(**kw):
    st = read_state()
    st.update(kw)
    st["ts"] = time.time()
    st["ts_h"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = STATE_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        _replace_atomic(tmp, STATE_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return st


def write_step(phase, stage, step_msg, **extra):
    """更新当前微步骤，不覆盖外层批量任务的进度字段（task_course / task_done / task_total 等）。

    当外层正在跑批量任务（已有 task_course 或 task_item）时，同步拼出带上下文的 msg，
    让新老界面都能同时看到「哪门课第几条」和「当前正在做什么」。
    """
    st = read_state()
    task_course = str(st.get("task_course") or "").strip()
    task_item = str(st.get("task_item") or "").strip()
    prefix_parts = [p for p in (task_course, task_item) if p]
    full_msg = (" · ".join(prefix_parts + [step_msg])) if prefix_parts else step_msg
    payload = dict(phase=phase, stage=stage, step=stage, step_msg=step_msg, msg=full_msg)
    payload.update(extra)
    return write_state(**payload)


def emit_event(msg, level="info"):
    """记录一条讨论关键里程碑/异常事件到 discuss_state.json，供主看板日志页同步展示。"""
    text = str(msg or "").strip()
    if not text:
        return []
    st = read_state()
    evs = st.get("events")
    if not isinstance(evs, list):
        evs = []
    now = time.time()
    evs.append({
        "ts": now,
        "t": time.strftime("%H:%M:%S", time.localtime(now)),
        "level": level if level in ("info", "ok", "warn", "err") else "info",
        "msg": text[:240],
    })
    evs = evs[-30:]
    write_state(events=evs)
    return evs


# ---- 已答话题记账（防重复刷同一帖）------------------------------------------
def fp_of(text):
    """话题指纹：去掉所有空白后取 sha1 前 12 位。

    不用完整正文当键 —— 抓题时正文里可能带「3 楼回复」这类会变的小尾巴，
    全文比对会让同一题每次都被当成新题。
    """
    norm = re.sub(r"\s+", "", text or "")
    if len(norm) < 8:
        return ""
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def history_read():
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("items"), dict):
            return d
    except Exception:
        pass
    return {"items": {}}


def run_log(**kw):
    """往 discuss_runs.jsonl 追加一条执行记录（验收用，字段固定）。"""
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    rec.update(kw)
    try:
        with open(RUNLOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            with open(RUNLOG_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) > RUNLOG_MAX:
                with open(RUNLOG_PATH, "w", encoding="utf-8") as f:
                    f.writelines(lines[-RUNLOG_MAX // 2:])
        except Exception:
            pass
    except Exception:
        pass


def run_log_read(limit=50):
    """读最近几条执行记录（给看板/命令行核对用）。"""
    try:
        with open(RUNLOG_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for ln in lines[-limit:]:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
        return out
    except Exception:
        return []


def history_add(fp, title, submitted):
    if not fp:
        return
    d = history_read()
    d["items"][fp] = {"ts": time.time(), "title": (title or "")[:80],
                      "submitted": bool(submitted)}
    # 只留最近的 HISTORY_MAX 条，文件不会越写越大
    items = sorted(d["items"].items(), key=lambda kv: kv[1].get("ts") or 0)
    d["items"] = dict(items[-HISTORY_MAX:])
    tmp = HISTORY_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        _replace_atomic(tmp, HISTORY_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass


def dup_check(qtext, window):
    """同题在这个时间窗内答过就返回那条记录（秒数 + 标题），否则 None。

    window<=0 表示关闭查重。
    """
    if not window or window <= 0:
        return None
    fp = fp_of(qtext)
    if not fp:
        return None
    it = history_read()["items"].get(fp)
    if not it:
        return None
    age = time.time() - float(it.get("ts") or 0)
    if age < 0 or age > float(window):
        return None
    return {"age": age, "title": it.get("title") or "",
            "submitted": bool(it.get("submitted"))}


# ---- 中途停止与掉登录（协作式：不杀线程，只在等待点检查）---------------------
class StopRequested(RuntimeError):
    """用户在看板上点了「停止」。"""


class LoginExpired(RuntimeError):
    """优课登录已失效（页面跳回登录页 / passport）。"""


def is_login_url(url):
    """判断页面 URL 是否已跳回优课/平台登录页。"""
    u = (url or "").lower()
    return ("/login" in u) or ("passport" in u) or ("/user/login" in u)


def extract_course_id(url):
    """从优课 URL 里提取课程 ID（/course/<数字>），拿不到返回空串。"""
    m = re.search(r"/course/(\d+)", str(url or ""))
    return m.group(1) if m else ""


def detect_open_course(tabs, names=None):
    """从浏览器标签页列表中识别当前打开的优课课程（纯逻辑，不发网络请求）。

    返回 {"course_id": str, "url": str, "is_discuss": bool, "name": str} 或 None。
    """
    names = names or {}
    cands = []
    for t in (tabs or []):
        if t.get("type") and t.get("type") != "page":
            continue
        u = str(t.get("url") or "")
        ul = u.lower()
        if "uooc.net.cn" not in ul or is_login_url(ul):
            continue
        cid = extract_course_id(u)
        if not cid:
            continue
        is_disc = bool(re.search(r"discuss|topic|talk|comment|bbs", ul))
        cands.append((0 if is_disc else 1, cid, u, is_disc))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    _, cid, u, is_disc = cands[0]
    return {
        "course_id": cid,
        "url": u,
        "is_discuss": is_disc,
        "name": str(names.get(cid) or ""),
    }


def begin_run():
    """开一轮：记开始时间，并把上一轮的停止标记、掉登录与旧任务进度清掉。

    必须清 —— stop_ts 留在盘上，下一轮一开头就会被自己判成"已停止"。
    """
    ts = time.time()
    write_state(run_started=ts, stop_ts=0, needs_login=False,
                step="", step_msg="",
                task_course="", task_course_id="", task_item="",
                task_done=0, task_total=0, task_pct=-1, task_mode="")
    return ts


def request_stop():
    return bool(write_state(stop_ts=time.time(), phase="stopping", msg="正在停止…"))


def stop_requested():
    st = read_state()
    try:
        return float(st.get("stop_ts") or 0) > float(st.get("run_started") or 0)
    except Exception:
        return False


def check_stop():
    if stop_requested():
        raise StopRequested("已停止（你点了停止）")


def js(name):
    """读同目录下的注入脚本（按 mtime 缓存，改完不用重启）。"""
    p = os.path.join(RES, name)
    if not os.path.exists(p):
        p = os.path.join(HERE, name)
    ck = "_JS_%s" % name
    g = globals()
    try:
        mt = os.path.getmtime(p)
    except Exception:
        mt = 0
    cur = g.get(ck)
    if cur and cur[0] == mt:
        return cur[1]
    with open(p, "r", encoding="utf-8") as f:
        v = f.read()
    g[ck] = (mt, v)
    return v


# ---- 浏览器标签页 -----------------------------------------------------------
def cdp_port():
    if os.environ.get("AUTOPLAY_CDP_PORT"):
        return int(os.environ["AUTOPLAY_CDP_PORT"])
    for d in (HERE, os.path.dirname(HERE)):
        try:
            with open(os.path.join(d, "cdp-port.txt"), "r", encoding="utf-8") as f:
                n = int((f.read() or "").strip())
                if n > 0:
                    return n
        except Exception:
            pass
    return 9222


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _tabs(port):
    try:
        with _LOCAL_OPENER.open("http://127.0.0.1:%d/json/list" % port, timeout=4) as r:
            return [t for t in json.loads(r.read()) if t.get("type") == "page"]
    except Exception as e:
        raise RuntimeError("连不上调试浏览器（端口 %d）：%s\n"
                           "先双击「一键刷课」把浏览器和看板开起来" % (port, e))


def _visible(t):
    c = None
    try:
        c = cdp.connect(t["webSocketDebuggerUrl"])
        r = c.call("Runtime.evaluate", {"expression": "document.visibilityState",
                                        "returnByValue": True}, timeout=3)
        return ((r or {}).get("result") or {}).get("value") == "visible"
    except Exception:
        return False
    finally:
        if c:
            try:
                c.ws.close()
            except Exception:
                pass


def uooc_tab(port, need_composer=False):
    """挑优课的讨论标签页。

    排序依据：URL 里带 discuss/topic 的最优先，其次页面里真有输入框的，
    最后按可见性。如果所有优课标签页都已跳到登录页，直接抛 LoginExpired，
    绝不拿登录页去抓题或填框。
    """
    pool = [t for t in _tabs(port) if "uooc.net.cn" in (t.get("url") or "").lower()]
    if not pool:
        raise RuntimeError("浏览器里没有优课标签页：先打开优课的讨论页再跑")
    non_login = [t for t in pool if not is_login_url(t.get("url"))]
    if not non_login:
        raise LoginExpired("优课登录已失效（浏览器停在登录页），请先在浏览器里重新登录优课")
    pool = non_login
    def score(t):
        u = (t.get("url") or "").lower()
        s = 0
        if re.search(r"discuss|topic|talk|comment|bbs", u):
            s += 50
        if re.search(r"#/\d", u):
            s += 10
        return -s
    pool.sort(key=lambda t: (score(t), 0 if _visible(t) else 1))
    last = ""
    for t in pool[:4]:
        if not need_composer:
            return t
        try:
            c = cdp.connect(t["webSocketDebuggerUrl"])
        except Exception as e:
            last = str(e)
            continue
        try:
            u_now = ((c.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, timeout=5)
                      or {}).get("result") or {}).get("value") or t.get("url") or ""
            if is_login_url(u_now):
                raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
            r = c.call("Runtime.evaluate", {
                "expression": js("discuss_core.js") + ";\n!!(window.__UC && window.__UC.hasComposer())",
                "returnByValue": True}, timeout=10)
            if ((r or {}).get("result") or {}).get("value") is True:
                return t
            last = "页面上没有讨论输入框"
        except LoginExpired:
            raise
        except Exception as e:
            last = str(e)
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
    raise RuntimeError("优课的标签页里找不到讨论输入框（%s）。"
                       "先手动打开讨论页、点开输入框，再跑 --dump 看看结构" % last)


def check_uooc_page(port, expected_course_id=""):
    """统一检测当前优课页面是否掉登录，以及（若指定）是否停在目标课程下。"""
    u = str(_ev(port, "location.href") or "")
    if is_login_url(u):
        raise LoginExpired("优课登录已失效（页面跳到了登录页），请先在浏览器里重新登录优课")
    want = str(expected_course_id or "").strip()
    if want:
        got = extract_course_id(u)
        if ("/home/course/%s" % want not in u) and (got != want):
            raise RuntimeError("页面不在目标课程 %s（当前停在 %s），已中止以防串课"
                               % (want, (u or "未知页面")[:80]))
    return u


def ds_tab(port, open_if_missing=True):
    """DeepSeek 标签页。没有就开一个 —— 它和优课在同一个浏览器实例里，
    所以「切换窗口」只是换一个 CDP target，不需要动窗口焦点。"""
    def pick():
        for t in _tabs(port):
            u = (t.get("url") or "").lower()
            if "chat.deepseek.com" in u or "deepseek.com/chat" in u:
                return t
        return None
    t = pick()
    if t or not open_if_missing:
        return t
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/json/new?%s"
                                     % (port, "https://chat.deepseek.com/"), method="PUT")
        with _LOCAL_OPENER.open(req, timeout=8) as r:
            info = json.loads(r.read())
        for _ in range(20):
            time.sleep(0.5)
            t = pick()
            if t:
                return t
        return pick() or info
    except Exception as e:
        raise RuntimeError("打不开 DeepSeek 标签页：%s" % e)


class Winner:
    """一个标签页的 CDP 连接 + 注入脚本执行。"""

    def __init__(self, tab, script):
        self.tab = tab
        self.script = script
        self.c = cdp.connect(tab["webSocketDebuggerUrl"])

    def ev(self, expr, timeout=15, script=True):
        code = (self.script + ";\n" if script else "") + expr
        r = self.c.call("Runtime.evaluate", {"expression": code, "returnByValue": True},
                        timeout=timeout)
        if (r or {}).get("exceptionDetails"):
            raise RuntimeError("页面脚本报错: %s"
                               % (r["exceptionDetails"].get("text") or "")[:160])
        return ((r or {}).get("result") or {}).get("value")

    def evj(self, expr, timeout=15, script=True):
        """求值并解析成对象（页面返回 JSON.stringify 字符串）。"""
        v = self.ev(expr, timeout=timeout, script=script)
        if v is None:
            return None
        if isinstance(v, (dict, list)):
            return v
        try:
            return json.loads(v)
        except Exception:
            return v

    def close(self):
        try:
            self.c.ws.close()
        except Exception:
            pass


# ---- 每门课一个 DeepSeek 会话 -------------------------------------------------
def conv_read():
    try:
        with open(CONV_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def conv_write(d):
    """整份写回；先写临时文件再替换，避免半截 JSON 被下一次读取。"""
    tmp = CONV_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        _replace_atomic(tmp, CONV_PATH)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def conv_key(course_id):
    return str(course_id or "").strip() or CONV_KEY_DEFAULT


def current_course_id(port):
    """当前优课标签属于哪门课（URL 里的 /course/<数字>）。拿不到返回 default。"""
    urls = []
    try:
        urls.append(uooc_tab(port).get("url") or "")
    except Exception:
        pass
    try:
        urls += [t.get("url") or "" for t in _tabs(port)
                 if "uooc.net.cn" in (t.get("url") or "").lower()]
    except Exception:
        pass
    for u in urls:
        m = re.search(r"/course/(\d+)", u)
        if m:
            return m.group(1)
    return CONV_KEY_DEFAULT


def conv_get(course_id):
    rec = conv_read().get(conv_key(course_id))
    return rec if isinstance(rec, dict) else {}


def conv_save(course_id, course="", url="", conv_id=""):
    key = conv_key(course_id)
    d = conv_read()
    old = d.get(key) if isinstance(d.get(key), dict) else {}
    rec = {"url": url or old.get("url") or "",
           "conv_id": conv_id or old.get("conv_id") or "",
           "course": course or old.get("course") or "",
           "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    d[key] = rec
    conv_write(d)
    return rec


def _ds_navigate(tab, url):
    c = cdp.connect(tab["webSocketDebuggerUrl"])
    try:
        c.call("Page.navigate", {"url": url}, timeout=20)
    finally:
        try:
            c.ws.close()
        except Exception:
            pass


def _ds_wait_ready(tab, timeout=30):
    """等 DeepSeek 页面真正可用：输入框出现 + 历史消息数连续两次不变。

    只等「输入框出现」不够：已有会话的历史消息是异步拉的，早一步发送会
    在历史还没铺完时打指纹，后面可能把旧回答当新回答。宁可多等 1 秒。
    """
    deadline = time.time() + timeout
    w = None
    last, stable, err = -1, 0, ""
    try:
        while time.time() < deadline:
            try:
                if w is None:
                    w = Winner(tab, js("discuss_ds.js"))
                v = w.evj("JSON.stringify({input:!!window.__UCDS.inputEl(),"
                          "count:window.__UCDS.mark().count})", timeout=8) or {}
            except Exception as e:
                err = str(e)
                if w:
                    w.close()
                w = None
                time.sleep(0.5)
                continue
            if not v.get("input"):
                last, stable = -1, 0
                time.sleep(0.5)
                continue
            n = int(v.get("count") or 0)
            if n == last:
                stable += 1
            else:
                last, stable = n, 0
            if stable >= 2:
                return v
            time.sleep(0.5)
    finally:
        if w:
            w.close()
    raise RuntimeError("DeepSeek 页面 %d 秒没准备好（输入框/历史消息没加载完）%s"
                       % (int(timeout), ("：" + err[:120]) if err else ""))


def ds_conv_switch(port, course_id, course_name=""):
    """把这门课切到它固定的会话；第一次用就开一段新对话。

    地址来源只有一处：DeepSeek 自己的 /a/chat/s/<id>。
    换课 = 导航到那门课的地址，同一门课再次运行 = 回到同一段对话。
    """
    key = conv_key(course_id)
    rec = conv_get(course_id)
    target = str(rec.get("url") or CONV_HOME).strip() or CONV_HOME
    t = ds_tab(port)                       # 没有就开一个
    if not t:
        raise RuntimeError("没有 DeepSeek 标签页")
    cur = (t.get("url") or "").strip()
    same = cur.split("#")[0].rstrip("/") == target.split("#")[0].rstrip("/")
    if same:
        _ds_wait_ready(t)
    else:
        _ds_navigate(t, target)
        _ds_wait_ready(t)
        fresh = ds_tab(port, open_if_missing=False)
        cur = ((fresh.get("url") if fresh else "") or cur).strip()
    m = CONV_URL_RE.search(cur)
    log("[DS对话] %s：%s" % (course_name or key,
                           ("沿用 " + m.group(1)[:8]) if m else "新对话"))
    return {"key": key, "url": cur, "conv_id": m.group(1) if m else "",
            "created": not bool(rec.get("url")), "switched": not same}


def ds_conv_capture(port, course_id, course_name="", timeout=8):
    """发送成功后把当前会话地址记到这门课名下。记不住不影响本次回答。

    新对话的 id 不是点发送那一瞬间就出现在地址栏的（先在本页里换路由），
    所以这里等几秒；等不到就不记，下次会重新认一次，绝不瞎编地址。
    """
    deadline = time.time() + timeout
    while True:
        t = ds_tab(port, open_if_missing=False)
        url = (t.get("url") or "").strip() if t else ""
        m = CONV_URL_RE.search(url)
        if m:
            return conv_save(course_id, course=course_name, url=url, conv_id=m.group(1))
        if time.time() >= deadline:
            return {}
        time.sleep(0.4)


# ---- 页面动作 ---------------------------------------------------------------
def uooc_dump(port):
    t = uooc_tab(port)
    w = Winner(t, js("discuss_core.js"))
    try:
        return {"url": t.get("url"), "dump": w.evj("JSON.stringify(window.__UC.dump())")}
    finally:
        w.close()


def uooc_check(port):
    """确认眼前这一页真是讨论页：未掉登录 + 输入框 + 发表按钮都得在。

    实测（2026-11-10）：优课首页也能「找到」一个输入框（顶部搜索框），
    topic() 也能从页面里掐出一段导航文字。不拦住就会把讨论回复写进搜索框、
    或者拿"AI智慧课程"这种导航词去问 AI —— 全程不报错，最难查。
    """
    t = uooc_tab(port)
    w = Winner(t, js("discuss_core.js"))
    try:
        u_now = str(w.ev("location.href", script=False) or t.get("url") or "")
        if is_login_url(u_now):
            raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
        d = w.evj("JSON.stringify((function(){var b=window.__UC.submitBtn();"
                  "return {c:!!window.__UC.composer(), b:!!b, txt:b?b.text:''};})())") or {}
        url = u_now[:70]
        if not d.get("c"):
            raise RuntimeError("没找到讨论输入框（当前页 %s）——"
                               "先在优课里点进具体讨论话题再跑" % url)
        if not d.get("b"):
            raise RuntimeError("页面上没有「发表/回复」按钮，这不像讨论页（当前页 %s）——"
                               "先在优课里点进具体讨论话题再跑" % url)
        return d
    finally:
        w.close()


def uooc_topic(port):
    t = uooc_tab(port, need_composer=True)
    w = Winner(t, js("discuss_core.js"))
    try:
        d = w.evj("JSON.stringify(window.__UC.topic())") or {}
        if not (d.get("body") or d.get("title")):
            raise RuntimeError("抓不到话题文字：页面上没找到标题/正文容器，"
                               "用 --dump 看实际结构")
        return d
    finally:
        w.close()


def uooc_cooldown(port):
    """页面上的冷却提示：(剩余秒数, 原文)。取不到返回 (0, '')。"""
    try:
        t = uooc_tab(port)
    except Exception:
        return (0, "")
    w = Winner(t, js("discuss_core.js"))
    try:
        d = w.evj("JSON.stringify(window.__UC.cooldown())") or {}
        return (int(d.get("left") or 0), d.get("raw") or "")
    except Exception:
        return (0, "")
    finally:
        w.close()


def uooc_notice(port):
    """抓取优课页面当前可见的 toast / 弹窗 / 表单报错提示，用于提交被拦时说明原因。"""
    try:
        t = uooc_tab(port)
        w = Winner(t, js("discuss_core.js"))
    except Exception:
        return ""
    try:
        d = w.evj("JSON.stringify(window.__UC.notice ? window.__UC.notice() : window.__UC.cooldown())") or {}
        txt = str(d.get("text") or d.get("raw") or "").strip()
        return txt[:160]
    except Exception:
        return ""
    finally:
        w.close()


def ds_dump(port):
    t = ds_tab(port, open_if_missing=False)
    if not t:
        raise RuntimeError("没有 DeepSeek 标签页：先手动打开 https://chat.deepseek.com 并登录")
    w = Winner(t, js("discuss_ds.js"))
    try:
        return {"url": t.get("url"), "dump": w.evj("JSON.stringify(window.__UCDS.dump())")}
    finally:
        w.close()


class AnswerGate:
    """判断流式回答写完没有。纯逻辑，不碰浏览器，方便单测。

    改法（2026-11-12 晚）：原来按「连续 N 次采样长度完全不变」判完成。
    实测这个判据太脆 —— 流式渲染时长度会来回抖 1~3 个字（列表符号、
    代码块围栏、光标字符），每次一抖稳定计数就归零，于是正文早就写好了
    还在等，一直等到 150 秒超时、然后整条答案被当「不完整」丢掉。
    日志里 18:19 和 18:25 两次「超时，只拿到 362/274 字」就是这么来的。

    现在按「时间」判：记住读到的**最大**长度和它最后一次往上走的时间。
    长度往下抖不算数（虚拟列表/重渲染），只要最大长度静默超过 idle_sec、
    字数够、页面也不在生成，就认为写完了。
    """

    def __init__(self, min_answer=40, idle_sec=8.0):
        self.min_answer = int(min_answer)
        self.idle_sec = float(idle_sec)
        self.best = 0            # 读到过的最长正文
        self.last_grow = None    # best 最后一次被刷新是什么时候
        self.prev = -1
        self.stable = 0          # 只做日志/兼容，不参与判定

    def feed(self, ln, streaming, ops_bar, now=None):
        import time as _t
        now = _t.time() if now is None else float(now)
        ln = int(ln or 0)
        if ln > self.best:
            self.best = ln
            self.last_grow = now
        elif self.last_grow is None:
            self.last_grow = now
        if ln == self.prev and not streaming:
            self.stable += 1
        else:
            self.stable = 0
        self.prev = ln
        if streaming:
            return False
        if self.best < self.min_answer:
            return False
        if ops_bar:
            return True
        return (now - self.last_grow) >= self.idle_sec


def ds_ask(port, question, conf, course_key="", course_name=""):
    """把问题发到 DeepSeek 网页，等这一轮回答写完，返回正文文本。

    为什么要打指纹：发送后新回答容器不是立刻出现的（先占位、再插 DOM）。
    只取「最后一条 .ds-markdown」会在前 1~2 秒读到**上一轮**的答案 —— 表现成
    「答案驴唇不对马嘴」，而且不报错，最难查。

    完成判据（四个信号，按可靠度排）：
      ① 指纹变了 = 新回答真的出现了（没有它，后面全部不成立）
      ② 页面不再显示「停止生成」
      ③ 文本长度连续两轮不变（间隔 1.2s），且长度不低于 min_answer
      ④ 出现「复制/重新生成」操作条 —— 生成结束才渲染，最硬
    ④有就直接收；没有的话稳定轮数提到 3 轮再收（不同版本可能没这根条）。
    长度**变短**要当作「容器被重建」重置稳定计数，不能算完成。
    """
    t = ds_tab(port)
    if not t:
        raise RuntimeError("DeepSeek 标签页不见了")
    # 每门课固定同一段对话：同一门课连续问，换课才切会话。
    # 关掉开关（discuss.json 的 one_chat_per_course=false）就沿用旧行为。
    if conf.get("one_chat_per_course", True):
        ds_conv_switch(port, course_key, course_name)
        t = ds_tab(port)
        if not t:
            raise RuntimeError("DeepSeek 标签页不见了")
    w = Winner(t, js("discuss_ds.js"))
    try:
        # ① 先确认账号状态：要登录 / 被限流 / 额度用完，一律不碰页面，直接停
        rk = w.evj("JSON.stringify(window.__UCDS.risk())") or {}
        if rk.get("login"):
            dl = w.evj("JSON.stringify(window.__UCDS.dump())") or {}
            if not dl.get("input"):
                raise RuntimeError("DeepSeek 要登录：在浏览器里登录一次再跑"
                                   "（程序不代登录、不碰账号密码）")
        if rk.get("hit"):
            raise DsRisk("DeepSeek 页面提示「%s」——先别问，等一会儿再跑" % rk.get("word"))

        # 后台标签会被浏览器节流：点了发送，页面却不处理输入框和 DOM，
        # 表现就是「点了一次发送但输入框没清空」。2026-11-12 下午连挂 3 轮
        # 全因这个。但旧版用 Page.bringToFront 会在 Windows 上把已最小化的
        # 浏览器窗口反复强行还原并弹到最前抢焦点。
        # 改为 Emulation.setFocusEmulationEnabled：只在 CDP 会话内让页面
        # 以为自己处于聚焦状态（随 w.close() 自动恢复），完全不还原/前置窗口。
        try:
            w.c.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, timeout=5)
        except Exception as e:
            log("[DS] 后台聚焦模拟失败（继续跑）：%s" % str(e)[:80])
        if conf.get("focus_ds") == "force":
            try:
                w.c.call("Page.bringToFront", {}, timeout=5)
                time.sleep(0.4)
            except Exception as e:
                log("[DS] 切前台失败（继续跑）：%s" % str(e)[:80])

        m = w.evj("JSON.stringify(window.__UCDS.mark())") or {}
        if not m.get("count") and not m.get("sig"):
            # 页面上一条回答都没有，属于正常（新会话），mark 里 count=0 就行
            pass
        base_count = int(m.get("count") or 0)

        wr = w.evj("JSON.stringify(window.__UCDS.setText(%s))" % json.dumps(question),
                   timeout=20) or {}
        if not wr.get("ok"):
            raise RuntimeError("写不进 DeepSeek 输入框：%s" % wr.get("msg"))
        r = w.evj("JSON.stringify(window.__UCDS.send())") or {}
        if not r.get("ok"):
            raise RuntimeError("发送失败：%s" % r.get("msg"))

        # 发送成功的最硬证据：输入框被页面清空。
        # 但不能「等 1.6 秒看一眼、没清就再点一次」——第二次很可能点到
        # 已经变成「停止生成」的那个按钮（同一个位置、同一套 primary 类名），
        # 把刚发出去的回答掐掉。所以改成：
        #   点一次 → 最多等 10 秒，每 0.4 秒看三个信号（任一命中即成功）
        #     ① 输入框空了  ② 出现「停止生成」  ③ 回答容器变多
        #   3.5 秒还一条都没有、页面也没在生成，才补点第二次。
        SER_WAIT = 10.0
        ser_deadline = time.time() + SER_WAIT
        emptied, clicks = False, 1
        next_click = time.time() + 3.5
        last = {}
        while time.time() < ser_deadline:
            time.sleep(0.4)
            last = w.evj("JSON.stringify((function(){"
                         "var i=window.__UCDS.inputEl();"
                         "var t=i?((i.value!==undefined?i.value:(i.innerText||''))||''):'';"
                         "return {empty:t.trim().length===0,"
                         " n:window.__UCDS.answers().length,"
                         " streaming:window.__UCDS.streaming()};})())") or {}
            if last.get("empty") or int(last.get("n") or 0) > base_count \
                    or last.get("streaming"):
                emptied = True
                break
            if clicks < 2 and time.time() >= next_click:
                w.evj("JSON.stringify(window.__UCDS.send())")
                clicks += 1
                next_click = time.time() + 4.0
                log("[DS] 3.5 秒没动静，补点一次发送（共 %d 次）" % clicks)
        if not emptied:
            raise RuntimeError("点了 %d 次发送，%.0f 秒内输入框没清空、也没开始生成"
                               "（页面可能卡住/要求人机验证），去 DeepSeek 页面看一眼"
                               % (clicks, SER_WAIT))
        # 发送成功后新会话地址才会出现（新对话是发第一条时才生成 id）。
        # 立刻记下来：哪怕这一轮答案读失败，下次也还回同一段对话。
        if conf.get("one_chat_per_course", True):
            try:
                ds_conv_capture(port, course_key, course_name)
            except Exception as e:
                log("[DS对话] 记录失败（不影响本次回答）：%s" % str(e)[:120])
        log("[DS] 已发送（%s），指纹 %s，等回答…" % (r.get("how"), str(m.get("sig"))[:18]))

        deadline = time.time() + float(conf["ds_timeout"])
        gate = AnswerGate(conf["min_answer"])
        best, waited_new = "", 0
        tick = 0
        while time.time() < deadline:
            time.sleep(1.2)
            tick += 1
            check_stop()          # 点「停止」后最多 1.2 秒就退出，不用等超时
            d = w.evj("JSON.stringify(window.__UCDS.read(%s))" % json.dumps(m)) or {}

            # 每 5 轮查一次风控提示（查太密会拖慢轮询）
            if tick % 5 == 0:
                rk = w.evj("JSON.stringify(window.__UCDS.risk())") or {}
                if rk.get("hit"):
                    raise DsRisk("回答途中 DeepSeek 提示「%s」" % rk.get("word"))

            if not d.get("found"):
                waited_new += 1
                if waited_new == 8:
                    # 等太久还没新回答：把页面末尾打出来，比空白日志有用得多
                    try:
                        tail = w.ev("document.body?document.body.innerText.slice(-300):''") or ""
                    except Exception:
                        tail = ""
                    log("[DS] 新回答还没出现（已等 %.0fs）。页面末尾：%s"
                        % (waited_new * 1.2, str(tail).replace("\n", " ")[:150]))
                continue

            txt = (d.get("text") or "").strip()
            # 只留最长的那一版：流式中途 extract 偶尔只拿到片段（容器重建/
            # 局部重渲染），用短的去覆盖长的，最后交付出去的就是个半截答案。
            if len(txt) > len(best):
                best = txt
            if gate.feed(d.get("len"), d.get("streaming"), d.get("opsBar")):
                log("[DS] 回答完成，%d 字（静默 %.0f 秒%s）"
                    % (gate.best, time.time() - (gate.last_grow or time.time()),
                       "，见到操作条" if d.get("opsBar") else ""))
                return best

        if best:
            # 有正文就别丢。讨论回复不需要「100% 生成完毕」，少个收尾标点
            # 也比白等 150 秒后整条报废强。best 只在指纹变过之后才赋值，
            # 所以它一定是这一轮的新内容，不会拿上一轮的答案顶包。
            log("[DS] 回答超时（%ds），已读到 %d 字，按这部分继续"
                % (conf["ds_timeout"], len(best)))
            return best
        raise RuntimeError("DeepSeek 在 %ds 内没有输出任何内容（可能排队/限流，"
                           "或页面结构变了，跑 --dump-ds 看看）" % conf["ds_timeout"])
    finally:
        w.close()


class DsRisk(RuntimeError):
    """DeepSeek 侧的风控/额度提示：不重试，等一会儿再来。"""


# ---- 提问频率控制 -----------------------------------------------------------
# 账号安全的第一条不是「伪装»,而是「别超过正常人提问的频率」。
# 这里只做节流，不做任何反检测处理（改 UA、伪造指纹那类反而更容易被识别）。
def _rate_read():
    try:
        with open(RATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {"calls": [], "backoff_until": 0}


def _rate_write(d):
    tmp = RATE_PATH + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        _replace_atomic(tmp, RATE_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass


def rate_gate(conf):
    """提问前过闸：冷却退避 → 每小时节奏 → 最小间隔。返回实际等了多久。"""
    now = time.time()
    st = _rate_read()
    calls = [float(x) for x in (st.get("calls") or []) if now - float(x) < 3600]
    st["calls"] = calls

    backoff = float(st.get("backoff_until") or 0)
    if backoff > now:
        raise DsRisk("上次被限流，还要等 %.0f 秒（翻 backoff_until 可手动清）"
                     % (backoff - now))

    hourly = int(conf.get("ds_hourly") or 30)
    waited = 0.0
    if len(calls) >= hourly:
        # 每小时 N 条是「节奏」，不是「发满就杀」（2026-11-12）：
        # 额度用完就等最老一条滚出这一小时再继续，整批不用重启。
        oldest = min(calls)
        left = oldest + 3600 - now + 2
        log("[频率] 这一小时已问 %d 次（上限 %d），等 %.0f 分钟让额度滚过去"
            % (len(calls), hourly, left / 60.0))
        write_step("pacing", "pacing",
                   "每小时 %d 条已用完，等 %.0f 分钟继续" % (hourly, left / 60.0),
                   next_post_at=time.time() + left)
        t0 = time.time()
        while time.time() - t0 < left:
            time.sleep(min(1.5, left - (time.time() - t0)))
            check_stop()
        waited += time.time() - t0
        now = time.time()
        calls = [x for x in calls if now - x < 3600]

    gap = float(conf.get("ds_min_gap") or 0) + random.uniform(0, float(conf.get("ds_jitter") or 0))
    if calls:
        left = calls[-1] + gap - now
        if left > 0:
            log("[频率] 距上次提问不到 %.0f 秒，等 %.0f 秒" % (gap, left))
            write_step("pacing", "pacing", "等提问间隔 %.0fs" % left)
            t0 = time.time()
            while time.time() - t0 < left:
                time.sleep(min(1.5, left - (time.time() - t0)))
                check_stop()
            waited += time.time() - t0
    return waited


def rate_record(conf, risk=False):
    """记一次提问。risk=True 时按指数退避（60→120→240，封顶 15 分钟）。"""
    now = time.time()
    st = _rate_read()
    calls = [float(x) for x in (st.get("calls") or []) if now - float(x) < 3600]
    calls.append(now)
    st["calls"] = calls[-200:]
    if risk:
        prev = int(st.get("risk_hits") or 0) + 1
        st["risk_hits"] = prev
        st["backoff_until"] = now + min(900, 60 * (2 ** (prev - 1)))
        log("[频率] 记一次限流，退避 %d 秒" % min(900, 60 * (2 ** (prev - 1))))
    else:
        st["risk_hits"] = 0
    _rate_write(st)


# ---- 发帖节奏：每小时 ds_hourly 条，摊开发（2026-11-12）--------------------
# 「每小时 30 条」不光是上限，还要摊进整小时：贴着平台冷却 60 秒连发 30 条
# （半个多小时发完、然后干等）不像人。两条真帖子之间按 3600/ds_hourly 秒做
# 基准、±30% 随机抖动（30/小时 → 约 84~156 秒），快了就等、慢了不追。
_LAST_POST_TS = [0.0]
# 下一条的发帖时间点：上一条发出去那一刻就算好，写进 state（next_post_at）
# 给看板倒计时，pace_for_next 等的也是这个点 —— 展示和实际共用一个时间戳。
_NEXT_POST_AT = [0.0]


def natural_gap(conf):
    """两条帖子之间的总间隔（秒）：从上一条提交到下一条提交。

    2026-11-12 改成直接读 post_gap_min/max（默认 70~90），
    不再用 3600/ds_hourly 反推 —— 那个算法给的是 84~156 秒，
    比用户要的慢一截，而且 DeepSeek 的 12~18 秒等待是**算在里面**的
    （流程是：提交 → 平台冷却 60s → 问 DS(12~18s) → 填 → 提交，
    所以自然间隔只要 ≥ 那几段之和就行，不会额外叠加）。

    没有配 post_gap_min/max 时退回老算法（按 ds_hourly 摊）。
    """
    lo = conf.get("post_gap_min")
    hi = conf.get("post_gap_max")
    if lo and hi:
        try:
            lo, hi = float(lo), float(hi)
            if hi < lo:
                lo, hi = hi, lo
            # 平台硬冷却兜底：比 cooldown 还短就是无效等待
            floor = float(conf.get("cooldown") or 60) + 5
            return max(floor, random.uniform(lo, hi))
        except (TypeError, ValueError):
            pass
    hourly = max(1, int(conf.get("ds_hourly") or 30))
    base = 3600.0 / hourly
    return min(240.0, max(75.0, base * random.uniform(0.7, 1.3)))


def _pace_left(last, gap, now):
    """距「上条帖子 + 自然间隔」还差多少秒；没发过就不等。"""
    if not last:
        return 0.0
    return max(0.0, last + gap - now)


def pace_for_next(conf):
    """发下一条真帖子之前，等到预告的时间点。返回实际等了多久。

    时间点优先用上一条提交时排好的 _NEXT_POST_AT（看板倒计时用的同一个值），
    没有就按「上条 + 自然间隔」现算。展示与实际发帖永远对得上。
    """
    now = time.time()
    last = _LAST_POST_TS[0]
    deadline = _NEXT_POST_AT[0]
    if last <= 0 or deadline <= 0:
        try:
            st = read_state()
            last = last or float(st.get("last_post_at") or 0)
            deadline = deadline or float(st.get("next_post_at") or 0)
        except Exception:
            pass
    left = max(0.0, deadline - now) if deadline > 0 \
        else _pace_left(last, natural_gap(conf), now)
    if left <= 0:
        return 0.0
    if deadline <= 0:
        deadline = now + left
    log("[节奏] 距上条帖子 %.0f 秒，下一条 %s 发，再等 %.0f 秒"
        % (now - last if last else 0,
           time.strftime("%H:%M:%S", time.localtime(deadline)), left))
    write_step("pacing", "pacing",
               "下一条 %s 发" % time.strftime("%H:%M:%S", time.localtime(deadline)),
               next_post_at=deadline)
    t0 = time.time()
    while time.time() - t0 < left:
        time.sleep(min(1.5, left - (time.time() - t0)))
        check_stop()
    return time.time() - t0


_PRIVATE_RE = re.compile(
    r"(?:姓名|学号|学号/工号|提交人|发布人|作者|班级|学院|专业)\s*[:：]\s*[^\s，,。;；]{1,20}")

# 课程页的导航栏文字（2026-11-12 晚）。抓题偶尔会抓到这个而不是帖子正文：
# 日志里出现过「[抓题] 643 字：作业 1周 开始学习 线上成绩进度 课程公告 直播 课程内容
# 课程文档 课堂笔记 课程讨论 学生提问 随堂讨论 综合讨论」—— 页面没进到具体话题，
# 结果照样拿去问 AI、照样发出去一条驴唇不对马嘴的回复。
# 正常帖子可能顺嘴提一个（"随堂讨论挺有用"），所以命中 4 个以上才算导航。
_NAV_WORDS = ("课程公告", "课程内容", "课程文档", "课堂笔记", "课程讨论",
              "学生提问", "随堂讨论", "综合讨论", "线上成绩", "开始学习",
              "直播", "课程信息", "成绩进度", "学习记录")


def looks_like_nav(text):
    """这段文字像不像课程页导航栏（而不是讨论帖正文）。"""
    t = text or ""
    hits = [w for w in _NAV_WORDS if w in t]
    return len(hits) >= 4, hits



def scrub_private(text):
    """把「姓名：张三」这类字段连值一起删掉。

    讨论题目本身不该有这些，但有些课程页会把发帖人信息拼进正文。
    只发题目、不发身份，这条成本很低，不做没理由。
    """
    return _PRIVATE_RE.sub("", text or "").strip()


def clean_answer(text):
    """把模型回复清成「能直接贴进讨论框的一段话」。"""
    t = (text or "").strip()
    # 模型爱加的包装
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    t = re.sub(r"^(答|回复|讨论回复)[:：]\s*", "", t)
    # Markdown 残留：讨论框里不渲染 md，留着就是一堆星号和井号
    t = re.sub(r"(?m)^#{1,6}\s*", "", t)
    t = t.replace("**", "").replace("`", "")
    # 引用角标 [1] [2]
    t = re.sub(r"\[\d{1,3}\]", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def uooc_fill(port, text):
    t = uooc_tab(port, need_composer=True)
    w = Winner(t, js("discuss_core.js"))
    try:
        u_now = str(w.ev("location.href", script=False) or t.get("url") or "")
        if is_login_url(u_now):
            raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
        r = w.evj("JSON.stringify(window.__UC.setText(%s))" % json.dumps(text), timeout=20)
        if not (r or {}).get("ok"):
            raise RuntimeError("写进输入框失败：%s" % (r or {}).get("msg"))
        # 回读校验：写得进去但提交时是空的（框架没收到事件）是最阴的一种失败
        back = w.ev("(function(){var c=window.__UC.composer();if(!c)return '';"
                    "return (c.el.value!==undefined?c.el.value:c.el.innerText||'').length;})()")
        try:
            back_n = int(back or 0)
        except Exception:
            back_n = 0
        if back_n and back_n < max(10, len(text) * 0.5):
            raise RuntimeError("写进去的内容被页面清掉了（%d/%d 字）——大概率是框架没收到输入事件"
                               % (back_n, len(text)))
        return {"ok": True, "method": r.get("method"), "back_len": back_n,
                "sel": r.get("sel")}
    finally:
        w.close()


def uooc_submit(port):
    t = uooc_tab(port, need_composer=True)
    w = Winner(t, js("discuss_core.js"))
    try:
        u_now = str(w.ev("location.href", script=False) or t.get("url") or "")
        if is_login_url(u_now):
            raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
        r = w.evj("JSON.stringify(window.__UC.submit())")
        if not (r or {}).get("ok"):
            raise RuntimeError("点发表失败：%s" % (r or {}).get("msg"))
        return r
    finally:
        w.close()


def _composer_len(port):
    """提交后看一眼输入框还剩多少字。取不到就返回 -1（不当作失败）。

    这一下只等 1.5 秒：优课提交成功会立刻清空编辑器，等太久没意义；
    有的版本提交后整块重渲染、composer 暂时找不到，这时返回 -1 而不是报错。
    """
    time.sleep(1.5)
    try:
        t = uooc_tab(port)
        w = Winner(t, js("discuss_core.js"))
    except Exception:
        return -1
    try:
        v = w.ev("(function(){var c=window.__UC.composer();if(!c)return -1;"
                 "var el=c.el;var s=(el.value!==undefined?el.value:(el.innerText||''));"
                 "return s.length;})()")
        return int(v) if v is not None else -1
    except Exception:
        return -1
    finally:
        w.close()


# ---- 主流程 -----------------------------------------------------------------
def wait_cooldown(port, conf, on_tick=None):
    """等到下一个帖子可以发。

    两条判据取大的：页面提示（可能是真值）和本地时间戳（页面不提示也有效）。
    每 5 秒重新看一眼页面，提示消失就提前结束。
    """
    cd = float(conf["cooldown"])
    st = read_state()
    last = float(st.get("last_post_at") or 0)
    local_left = max(0.0, cd - (time.time() - last)) if last else 0.0
    page_left, raw = uooc_cooldown(port)
    if page_left < 0:                      # 提示有但没写秒数 → 用配置值
        page_left = cd
    left = max(local_left, float(page_left))
    if left <= 0.5:
        return 0.0
    if left > float(conf["max_wait"]):
        raise RuntimeError("平台要求等 %.0f 秒才能再发（%s），超过上限 %ds。"
                           "等一会儿再来，或把 discuss.json 里的 max_wait 调大"
                           % (left, raw or "页面提示", conf["max_wait"]))
    # 2026-11-12：冷却只是发帖节奏，不是「提醒」。
    # 面板上不再写倒计时（一门课要发 100 条时，它会整晚挂着一句「等冷却 55s」，
    # 看着像卡住了）；只在技术日志里留一行，状态行保持「谁 · 第几条」。
    log("[节奏] 下一条还要等 %.0f 秒（%s）" % (left, raw or "本地记录"))
    write_step("cooldown", "cooldown", "等待平台冷却 %.0fs" % left,
               cooldown_until=time.time() + left)
    t0 = time.time()
    while True:
        left = max(0.0, left - 1.5)
        if left <= 0.5:
            break
        if time.time() - t0 > float(conf["max_wait"]):
            raise RuntimeError("平台要求等 %.0f 秒才能再发，超过上限 %ds" % (left, conf["max_wait"]))
        time.sleep(1.5)
        if on_tick:
            on_tick(left)
        check_stop()          # 冷却最长 4 分钟，用户点停止不该干等
        # 每隔 6 秒复核一次页面提示，页面说可以了就不再干等
        if int(time.time() - t0) % 6 < 2:
            pl, _ = uooc_cooldown(port)
            if 0 < pl < left:
                left = float(pl)
    log("[节奏] 可以发下一条了")
    return time.time() - t0


def _driver_alive():
    try:
        with open(os.path.join(HERE, "driver.pid"), "r", encoding="utf-8") as f:
            pid = int((f.read() or "0").strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def pause_driver():
    """让自动刷课停手再抓讨论。

    driver 只认「有视频的页」，但它会 follow 用户切标签；讨论页 URL 也带
    #/课程号，容易被当成课页接管，把页面翻走。写 control.json 暂停最省事，
    跟看板答题是同一套约定。

    返回暂停前的 desired（""=driver 本来就没跑，没动过）。失败时用它恢复，
    免得「抓题失败留下一个暂停态」，用户下次点开始发现刷课不动。
    """
    if not _driver_alive():
        return ""
    prev = ""
    try:
        with open(os.path.join(HERE, "control.json"), "r", encoding="utf-8") as f:
            prev = str((json.load(f) or {}).get("desired") or "")
    except Exception:
        prev = ""
    tmp = os.path.join(HERE, "control.json.%d.tmp" % os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cmd": "pause", "ts": time.time(), "desired": "paused"}, f,
                      ensure_ascii=False)
        _replace_atomic(tmp, os.path.join(HERE, "control.json"))
        return prev or "running"      # 读不到旧值就按"本来在跑"处理
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return ""


def resume_control():
    """把刷课从暂停里放出来（只在原本是在跑、且本轮不会再写页面时用）。"""
    tmp = os.path.join(HERE, "control.json.%d.tmp" % os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cmd": "resume", "ts": time.time(), "desired": "running"}, f,
                      ensure_ascii=False)
        _replace_atomic(tmp, os.path.join(HERE, "control.json"))
        log("[驱动] 已把刷课恢复")
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def should_resume(prev, stage):
    """本轮结束后要不要把刷课放回去。

    prev 是暂停前 control.json 里的 desired：
      · "running" —— 本来在跑，是我们停的 → 该放回去
      · "paused" / "" —— 本来就暂停着，或者驱动没开 → 别动
    stage="filled" 例外：输入框里刚填好答案等人点发表，这时恢复刷课，
    驱动一翻身就把讨论页切走，填的内容直接白填。
    """
    return prev == "running" and stage != "filled"


def run_once(conf, submit=None, dry=False, verbose=True, force=False, manage_driver=True,
             meta=None, log_run=True, reset_stop=True, course_key="", course_name="",
             pace=False, extra_hint: str = "", expected_course_id: str = ""):
    """跑一轮：查重 → 抓题 → 问 → 填 →（可选）提交。返回结果字典，不抛异常。

    返回值约定（新调用方必读）：
      ok        流程有没有走完。**不代表帖子发出去了** —— 点了发表但输入框没清空时
                ok 仍为 True、submit_ok 为 False（见 1720 行附近说明）。
      submit_ok True=确认发出；False=点了但被页面拦下；None=发了但读不回输入框。
      stage     extract / ask / fill / submitted / dup / login / stopped …
      只判"到底发没发出去"，用 `r.get("submit_ok") is not False`，别只看 ok。
    
    manage_driver=False 用于批量模式（run_all）：外层整批只暂停/恢复一次，
    不然每轮都写 control.json，驱动会在轮与轮之间翻身把讨论页切走。
    reset_stop=False 用于批量模式：整批只在开头清一次停止标记，否则每发一条
    都把用户刚点的「停止」抹掉（discuss_cycle 的整批停止靠这个才生效）。
    pace=True 用于批量模式：提交前把和上条帖子的间隔拉到自然值（每小时
    ds_hourly 条摊开），单条手动跑不等。
    extra_hint 非空时追加到 prompt 末尾，不改变旧调用方的 prompt。
    expected_course_id 非空时，抓题/填框/提交前均校验当前页确实属于该课程，防串课。
    """
    port = cdp_port()
    submit = conf["auto_submit"] if submit is None else submit
    # 调用方知道课程 id 就直接用；单条模式（看板/命令行）从当前优课地址里认。
    # 认不出时落到 default：所有情况至少共用一段「默认对话」，不会一题一个。
    if conf.get("one_chat_per_course", True):
        course_key = conv_key(course_key or current_course_id(port))
    out = {"ok": False, "stage": "", "msg": ""}
    if reset_stop:
        begin_run()

    def fail(stage, msg, phase="error", needs_login=False):
        out.update(ok=False, stage=stage, msg=msg)
        if needs_login:
            out["needs_login"] = True
        write_state(phase=phase, stage=stage, step=stage, step_msg=msg,
                    msg=msg, needs_login=bool(needs_login))
        log("[失败:%s] %s" % (stage, msg))
        # 这一轮没在页面上留下要人接手的东西，就失败退出了 —— 把刷课恢复回去。
        # 留个暂停态会让人以为程序坏了（"我点开始它不动"）。
        # 2026-11-10 实测踩到：serve 里先暂停过一次，这里读到的 prev 已经是
        # "paused"，旧判据 `!= "paused"` 永远不成立 → 讨论一失败刷课就卡死。
        if manage_driver and should_resume(out.get("driver_prev"), stage):
            resume_control()
        return out

    out["stage"] = "extract"
    if manage_driver:
        out["driver_prev"] = pause_driver()
        out["driver_paused"] = out["driver_prev"] == "running"
        if out["driver_paused"]:
            log("[驱动] 已暂停自动刷课，免得它把讨论页切走")
    try:
        write_step("extract", "extract", "抓话题")
        if expected_course_id:
            check_uooc_page(port, expected_course_id=expected_course_id)
        uooc_check(port)                # 不是讨论页/掉登录立刻失败，别白花一次提问
        topic = uooc_topic(port)
        qtext = (topic.get("title", "") + "\n" + topic.get("body", "")).strip()
        # 只把题目本身发出去：万一话题正文里带了「提交人：张三」这类行，
        # 剔除掉再发给 AI（少一分把身份信息送出去的可能）
        qtext = scrub_private(qtext)
        log("[抓题] %d 字：%s" % (len(qtext), qtext[:60].replace("\n", " ")))
        out.update(stage="extract", topic=topic, question=qtext)
        # 15 字以下基本是导航/按钮文字（实测首页会抓到「AI智慧课程」6 个字）
        if len(qtext) < 15:
            return fail("extract", "抓到的内容只有 %d 字（%s），不像讨论题 ——"
                                   "多半没进到具体话题页" % (len(qtext), qtext[:20]))
        # 字数够也可能是导航栏拼出来的一大段（2026-11-12 19:15 抓过 643 字）。
        # 这种必须拦，否则会拿导航文字去问 AI，再把无关回复发进帖子。
        _nav, _hits = looks_like_nav(qtext)
        if _nav:
            return fail("extract", "抓到的是课程页导航栏（命中 %s），不是帖子正文 ——"
                                   "页面没进到具体话题，先别发"
                        % "、".join(_hits[:5]))

        # 查重：同一题刚答过就停手。挡的是「连点两次自动回复」和
        # 「--loop 停在同一页反复跑」两种重复刷屏，不限制正常换题。
        dup = None if force else dup_check(qtext, conf.get("dup_window"))
        if dup:
            # 说人话：不提命令行开关，只告诉用户「为什么停了」和「想继续点哪」
            return fail("dup", "这题 %.0f 分钟前刚答过（%s），换一个话题再答。"
                               "确实要重答，展开「只处理当前这一题」点「重答」。"
                        % (dup["age"] / 60.0,
                           "已发表" if dup["submitted"] else "只填没发"))

        wait_cooldown(port, conf)
        rate_gate(conf)                 # 提问间隔/每小时上限；这里的 DsRisk 不记次数
        check_stop()
        write_step("ask", "ask", "问 DeepSeek")
        # stage 必须同时写进 out：失败时 fail(out.get("stage")) 拿的是这个值。
        # 不写的话从抓题阶段带过来还是 "extract"，上层会把「DeepSeek 发不出去」
        # 误判成「这帖打不开/不能回」——2026-11-12 就是这么把整门课的素材判死的。
        out.update(stage="ask")
        prompt = str(conf["prompt"]).replace("{q}", qtext)
        # 定向讨论的补充要求（由 discuss_targeted 传入）。空字符串时完全不改原
        # prompt，保证旧路径 100% 向后兼容。
        if extra_hint and str(extra_hint).strip():
            prompt += "\n\n【补充回答要求】\n" + str(extra_hint).strip()
        try:
            ans = clean_answer(ds_ask(port, prompt, conf,
                                      course_key=course_key, course_name=course_name))
        except DsRisk:
            rate_record(conf, risk=True)     # 被限流：记一次并退避
            raise
        except Exception:
            rate_record(conf)                # 请求已经发出去了，也算一次
            raise
        else:
            rate_record(conf)
        out.update(stage="ask", answer=ans)
        if len(ans) < int(conf["min_answer"]):
            return fail("ask", "答案太短（%d 字），可能是模型拒答：%s" % (len(ans), ans[:60]))
        if BAD_ANSWER_RE.match(ans):
            return fail("ask", "模型拒答：%s" % ans[:80])

        if dry:
            out.update(ok=True, stage="dry", msg="dry-run：没写进页面")
            write_step("idle", "dry", "dry-run 完成", answer=ans)
            # dry 没碰页面，刷课可以立刻回去
            if manage_driver and should_resume(out.get("driver_prev"), "dry"):
                resume_control()
            return out

        write_step("fill", "fill", "写进输入框")
        out.update(stage="fill")
        if expected_course_id:
            check_uooc_page(port, expected_course_id=expected_course_id)
        f = uooc_fill(port, ans)
        out.update(stage="fill", fill=f)
        log("[填写] %s，回读 %d 字" % (f.get("method"), f.get("back_len")))
        # 填成功就记账：填了也算「答过」，否则同一题点两次会各填一遍
        history_add(fp_of(qtext), topic.get("title") or qtext[:40], bool(submit))

        if not submit:
            out.update(ok=True, stage="filled", msg="已填好，等你检查后自己点发表")
            write_step("waiting", "filled", "已填，等人工发表",
                       answer=ans, question=qtext[:200])
            if log_run:
                run_log(action="fill", **(meta or {}),
                        title=(topic.get("title") or "")[:60],
                        answer=ans, chars=len(ans), submitted=False)
            return out

        if pace:
            # 自然节奏：和上条真帖子隔开 3600/ds_hourly±30% 秒再点「发表」，
            # 填好等这一下也像人写完在检查。只等真提交，dry/只填不发不等。
            pace_for_next(conf)
        write_step("submit", "submit", "提交发表")
        out.update(stage="submit")
        if expected_course_id:
            check_uooc_page(port, expected_course_id=expected_course_id)
        s = uooc_submit(port)
        # 提交后回读：点了按钮不等于发出去了。输入框被页面清空是最硬的信号，
        # 没清空就说明校验没过（字数不够/内容重复/误点按钮/冷却），抓出页面可见提示。
        left = _composer_len(port)
        notice = ""
        submit_reason = ""
        if left < 0:
            sent, msg2 = None, "已提交（%s），没能回读输入框" % s.get("text")
        elif left == 0:
            sent, msg2 = True, "已提交（%s），输入框已清空" % s.get("text")
        else:
            sent = False
            notice = uooc_notice(port)
            if notice:
                submit_reason = "点了「%s」但输入框还剩 %d 字（页面提示：%s）" % (
                    s.get("text"), left, notice)
            else:
                submit_reason = "点了「%s」但输入框还剩 %d 字（可能被页面拦下或点错按钮）" % (
                    s.get("text"), left)
            msg2 = submit_reason
        now = time.time()
        nxt = 0.0
        if sent is not False:
            if pace:
                # 下一条的时间点在发出去这一刻就算好，看板按它倒计时
                _LAST_POST_TS[0] = now
                nxt = now + natural_gap(conf)
                _NEXT_POST_AT[0] = nxt
            history_add(fp_of(qtext), topic.get("title") or qtext[:40], True)
        # ok=True ≠ 发出去了：ok 只代表"流程走完了"。点了发表但输入框没清空时
        # ok 仍为 True、submit_ok 为 False —— 这是刻意保留的语义：
        #   · discuss_cycle / run_all_to_full 用 stage+submit_ok 判"提交被拦"并止损，
        #     改成 ok=False 会让它们走"环境故障"分支，失去连续 N 次止损的保护；
        #   · discuss_targeted 的 status 也是 ok && !submit_failed 两个条件与。
        # 新调用方要判"真的发出去了"，必须看 `submit_ok is not False`，别只看 ok。
        out.update(ok=True, stage="submitted", submit=s, submit_ok=sent,
                   submit_reason=submit_reason, page_notice=notice, msg=msg2)
        write_step("idle", "submitted", msg2, submit_ok=sent,
                   answer=ans, last_post_at=now, next_post_at=nxt)
        log("[提交] %s" % msg2)
        if log_run:
            run_log(action="submit", **(meta or {}),
                    title=(topic.get("title") or "")[:60],
                    answer=ans, chars=len(ans), submitted=(sent is not False),
                    submit_ok=sent, fail_reason=submit_reason, page_notice=notice)
        if manage_driver and should_resume(out.get("driver_prev"), "submitted"):
            resume_control()
        return out
    except LoginExpired as e:
        emit_event(str(e), level="warn")
        return fail("login", str(e)[:300], phase="login", needs_login=True)
    except StopRequested as e:
        out["stopped"] = True
        return fail("stopped", str(e))
    except Exception as e:
        return fail(out.get("stage") or "run", str(e)[:300])


# ---- 批量：把所有课程的讨论各答一条 -----------------------------------------
# 2026-11-10 实测的真实路由（优课在线）：
#   /home/course/<课程id>#/discusscom          综合讨论（列表）
#   /home/course/<课程id>#/discussseminar      随堂讨论（列表，可能 0 条）
#   列表项 <a href="#/discussdetail/com/<id>">  ← com = 综合讨论
# 详情页：h2.thesis-title + div.thesis-content + textarea[placeholder=请输入内容]
#         + button.replay-editor-btn（文字「回复」，可见）；「发送」那两个是隐藏的。
BOARDS = [("discusscom", "综合讨论"), ("discussseminar", "随堂讨论")]
COURSE_URL = "https://www.uooc.net.cn/home/course/%s"
MY_COURSES_URL = "https://www.uooc.net.cn/home#/center/course/learn"


def _ev(port, expr, timeout=20, wait=0.0):
    """在优课标签页里求值（不注入适配层脚本，只做导航/读取）。"""
    if wait:
        time.sleep(wait)
    t = uooc_tab(port)
    c = cdp.connect(t["webSocketDebuggerUrl"])
    try:
        r = c.call("Runtime.evaluate",
                   {"expression": expr, "returnByValue": True}, timeout=timeout)
        if (r or {}).get("exceptionDetails"):
            raise RuntimeError("页面脚本报错: %s"
                               % str(r["exceptionDetails"].get("text"))[:160])
        return ((r or {}).get("result") or {}).get("value")
    finally:
        try:
            c.ws.close()
        except Exception:
            pass


_COURSES_JS = r"""
(function(){
  var out=[], seen={};
  document.querySelectorAll('a[href^="/home/course/"]').forEach(function(a){
    var m=(a.getAttribute('href')||'').match(/\/home\/course\/(\d+)/);
    if(!m || seen[m[1]]) return;
    seen[m[1]]=1;
    /* 2026-11-12 修：以前用 a.closest('[class*=course]')，命中的是最近那层
       div.course-statue —— 里面只有「待完成作业:5 待完成测验:13」，
       课程名反而在后面两层（div.course-info）里。
       结果课名全是空的，界面只能显示「课程 1206288713」。 */
    var card=a.closest('.course-info')||a.closest('.course-item')
            ||a.closest('[class*=course]')||a.parentElement;
    var nm=((card&&card.innerText)||'').replace(/\s+/g,' ').trim();
    /* 卡片文字 = 「课名 (学期) 老师（学校） 待完成作业:5 … 继续学习 申请退课」，
       课名在「待完成作业」之前，直接切掉后面那一堆。 */
    nm = nm.split(/待完成作业|待完成测验|继续学习|申请退课|开课中|即将开始/)[0].trim();
    out.push({id:m[1], name:nm.slice(0,60)});
  });
  return JSON.stringify(out);
})()
"""

_TOPICS_JS = r"""
(function(limit){
  var out=[], seen={};
  document.querySelectorAll('a[href*="discussdetail"]').forEach(function(a){
    var h=a.getAttribute('href')||'';
    if(h && !seen[h]){ seen[h]=1; out.push(h); }
  });
  return JSON.stringify(out.slice(0, limit));
})(%d)
"""

# 列表是懒加载的：只抓 DOM 里现有的链接，刷 10 条以上往往不够。
# 这个脚本把「装话题链接的那个容器」滚到底，触发下一批渲染。
_SCROLL_TOPICS_JS = r"""
(function(){
  var a=document.querySelector('a[href*="discussdetail"]');
  if(!a) return "no-topic";
  var box=a, target=null;
  while(box && box!==document.body){
    var st=getComputedStyle(box);
    if((st.overflowY==='auto'||st.overflowY==='scroll') && box.scrollHeight>box.clientHeight+20){
      target=box; break;
    }
    box=box.parentElement;
  }
  var t=target||document.scrollingElement||document.documentElement;
  var before=t.scrollTop;
  t.scrollTop=t.scrollHeight;
  return JSON.stringify({container: target? 'inner':'page',
                         scrolled: t.scrollTop!==before,
                         top: t.scrollTop, h: t.scrollHeight});
})()
"""


# 讨论列表是**分页**的，不是无限滚动（2026-11-12 实测：随堂讨论「共117条」、
# 每页 12 条，页面没有内部滚动容器，滚到底还是那 12 条）。
# 只抓第一页 → 素材凭空少 90%，于是同一批帖被反复回 4~5 次。
# 返回 'clicked' / 'last'（已到最后一页）/ 'none'（没分页控件）。
_NEXT_PAGE_JS = r"""
(function(){
  var as=[].slice.call(document.querySelectorAll('.pagination a'));
  for(var i=0;i<as.length;i++){
    if((as[i].innerText||'').trim()==='下一页'){
      var li=as[i].closest('li');
      if(li && /disabled/.test(String(li.className||''))) return 'last';
      try{ as[i].click(); }catch(e){ return 'none'; }
      return 'clicked';
    }
  }
  return 'none';
})()
"""



_COURSES_WAIT = 8.0   # 等「我的课程」列表出现的上限（秒）；测试里可调小


def wait_courses(port, timeout=None, poll=0.35):
    """跳到「我的课程」页后轮询课程列表，出现有 id 的课程就返回。

    原来固定 sleep(5)/sleep(6) 再读一次：页面快时白等好几秒，页面慢时又未必够。
    现在拿到课程就返回，最多等到 timeout（默认 _COURSES_WAIT 秒），超时返回已读到的（可能为空）。
    """
    deadline = time.time() + float(_COURSES_WAIT if timeout is None else timeout)
    while True:
        try:
            raw = _ev(port, _COURSES_JS) or "[]"
            items = [x for x in json.loads(raw) if x.get("id")]
        except Exception:
            items = []
        if items or time.time() >= deadline:
            return items
        time.sleep(poll)


def uooc_courses(port):
    """我学的课：从个人中心抓课程 id（真实链接 /home/course/<id>）。"""
    _ev(port, "location.href=%s" % json.dumps(MY_COURSES_URL))
    return wait_courses(port)


def uooc_open_board(port, course_id, board):
    """切到「某门课 + 某个讨论版块」，强校验 URL 确实进入目标课程，绝不串课。

    若第一次跳转后浏览器仍停在别的课（或没切过去），自动重试 1 次；
    一旦发现跳到了登录页立刻抛 LoginExpired；重试后仍不在目标课程则抛明确中文错误。
    """
    cid = str(course_id or "").strip()
    target = "/home/course/%s" % cid
    full_url = COURSE_URL % cid + "#/" + board
    last_url = ""
    for attempt in (1, 2):
        cur = str(_ev(port, "location.href") or "")
        if is_login_url(cur):
            raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
        if attempt == 1 and target in cur:
            _ev(port, "location.hash='#/%s'" % board)
        else:
            _ev(port, "location.href=%s" % json.dumps(full_url))
        # 等页面切到目标课程 + Angular 渲染列表
        time.sleep(4.5)
        after = str(_ev(port, "location.href") or "")
        last_url = after
        if is_login_url(after):
            raise LoginExpired("优课登录已失效（切课后跳到了登录页），请在浏览器里重新登录优课")
        if (target in after) or (extract_course_id(after) == cid):
            return after
        log("[切课] 第 %d 次切到课程 %s 未生效（当前停在 %s），准备重试…"
            % (attempt, cid, after[:80]))
    raise RuntimeError("切课失败：目标课程 %s，但浏览器仍停在 %s（已拦截，防止把别的课当成本课）"
                       % (cid, (last_url or "未知页面")[:80]))


def uooc_topic_links(port, limit=5):
    raw = _ev(port, _TOPICS_JS % int(max(1, limit))) or "[]"
    try:
        return [h for h in json.loads(raw) if h]
    except Exception:
        return []


def uooc_open_topic(port, href, expected_course_id=""):
    """打开某个话题详情页。href 形如 #/discussdetail/com/123。

    传入 expected_course_id 时，切页前后均核对仍在目标课程下，且绝不忽略掉登录。
    """
    h = href if href.startswith("#") else "#" + href
    cid = str(expected_course_id or "").strip()
    cur = str(_ev(port, "location.href") or "")
    if is_login_url(cur):
        raise LoginExpired("优课登录已失效（页面跳到了登录页），请在浏览器里重新登录优课")
    if cid and ("/home/course/%s" % cid not in cur) and (extract_course_id(cur) != cid):
        _ev(port, "location.href=%s" % json.dumps(COURSE_URL % cid + h))
    else:
        _ev(port, "location.hash=%s" % json.dumps(h))
    time.sleep(4.5)
    after = str(_ev(port, "location.href") or "")
    if is_login_url(after):
        raise LoginExpired("优课登录已失效（打开话题后跳到了登录页），请在浏览器里重新登录优课")
    if cid and ("/home/course/%s" % cid not in after) and (extract_course_id(after) != cid):
        raise RuntimeError("打开话题失败：目标课程 %s，但浏览器仍停在 %s（已拦截，防止串课）"
                           % (cid, (after or "未知页面")[:80]))
    return after


def plan_all(port=None):
    """规划：每门课 × 每个讨论版块，取列表里第一个话题。

    返回 [{course_id, course, board, href, skip}]，skip 非空表示这个版块跳过。
    这个函数只读页面、不写任何东西，可以先跑一遍看计划对不对。
    """
    port = port or cdp_port()
    courses = uooc_courses(port)
    plan = []
    for c in courses:
        for board, label in BOARDS:
            uooc_open_board(port, c["id"], board)
            links = uooc_topic_links(port)
            plan.append({
                "course_id": c["id"], "course": (c.get("name") or c["id"])[:18],
                "board": label, "href": (links[0] if links else ""),
                "skip": "" if links else "这个版块没有话题",
            })
    return plan


def run_all(conf, submit=None, dry=False, on_step=None, plan=None):
    """按 plan 逐条跑；整批只暂停/恢复刷课一次。

    冷却由 run_once 内部负责（每次提交前等 cooldown 秒）。
    on_step(i, total, item) 用来把进度写进状态文件给看板轮询。
    """
    port = cdp_port()
    submit = conf["auto_submit"] if submit is None else submit
    started = time.time()
    plan = plan or plan_all(port)
    prev = pause_driver()
    out = {"ok": True, "total": len(plan), "done": 0, "results": [],
           "driver_prev": prev, "driver_paused": prev == "running"}
    if out["driver_paused"]:
        log("[批量] 已暂停刷课，整批跑完再恢复")

    def stopped():
        st = read_state()
        try:
            return float(st.get("stop_ts") or 0) > started
        except Exception:
            return False

    try:
        for i, item in enumerate(plan):
            if stopped():
                log("[批量] 收到停止请求，第 %d/%d 条起不再跑" % (i + 1, len(plan)))
                out.update(ok=False, stage="stopped", msg="已停止（跑到第 %d 条）" % i)
                break
            if on_step:
                on_step(i, len(plan), item)
            tag = "%s · %s" % (item["course"], item["board"])
            if item.get("skip"):
                log("[批量] %d/%d 跳过：%s（%s）" % (i + 1, len(plan), tag, item["skip"]))
                out["results"].append({"tag": tag, "ok": True, "stage": "skipped",
                                       "msg": item["skip"]})
                continue
            log("[批量] %d/%d 打开：%s" % (i + 1, len(plan), tag))
            uooc_open_topic(port, item["href"])
            r = run_once(conf, submit=submit, dry=dry, manage_driver=False,
                         course_key=item.get("course_id", ""),
                         course_name=item.get("course", ""), pace=True)
            r["tag"] = tag
            out["results"].append(r)
            out["done"] = i + 1
            if r.get("ok"):
                log("[批量] %d/%d 完成：%s" % (i + 1, len(plan), r.get("msg")))
            elif r.get("stage") == "dup":
                log("[批量] %d/%d 这题答过，跳过" % (i + 1, len(plan)))
                # 查重不算失败，继续下一个版块
                r["ok"] = True
            else:
                log("[批量] %d/%d 失败：%s" % (i + 1, len(plan), r.get("msg")))
        last = out["results"][-1] if out["results"] else {}
        out["msg"] = "跑完 %d/%d 条（最后一条：%s）" % (
            out["done"], len(plan), last.get("msg") or last.get("stage") or "-")
        write_state(phase="idle", stage="batch_done", msg=out["msg"],
                    batch_done=out["done"], batch_total=len(plan))
    except Exception as e:
        out.update(ok=False, stage="batch", msg=str(e)[:300])
        write_state(phase="error", stage="batch", msg=str(e)[:300])
        log("[批量] 出错：%s" % str(e)[:200])
    finally:
        # 整批结束（成功/失败/停止）都要把刷课放回去
        if should_resume(prev, "submitted"):
            resume_control()
    return out


def topic_pool(port, course_id, want=0, max_per_board=40, rounds=3):
    """收集某门课所有板块的话题链接（去重，按板块顺序）。

    一条讨论只回复一个话题。同一话题回复两次在平台上就是刷屏，
    所以池子里的 href 是消耗品，用过就不再取。

    want>0 时抓到够数就收工；不够就把列表滚到底再抓一轮（Angular 懒加载），
    最多 rounds 轮。原来写死只取前 5 条，刷 10 条以上就不够了（2026-11-11 改）。
    """
    pool, seen = [], set()
    for board, label in BOARDS:
        try:
            uooc_open_board(port, course_id, board)
        except LoginExpired:
            raise
        except Exception as e:
            log("[话题池] %s 打开失败：%s" % (label, str(e)[:80]))
            continue
        cap = max_per_board
        if want:
            cap = min(max_per_board, max(10, want - len(pool)))
        got = 0
        for rd in range(max(1, rounds)):
            links = uooc_topic_links(port, cap)
            fresh = [h for h in links if h and h not in seen]
            for h in fresh:
                seen.add(h)
                pool.append({"board": label, "href": h})
            got += len(fresh)
            if want and len(pool) >= want:
                break
            if not fresh and rd > 0:
                break          # 滚过了还是没有新的 → 这个板块到头了
            _ev(port, _SCROLL_TOPICS_JS)
            time.sleep(1.5)
        log("[话题池] %s：%d 条（累计 %d）" % (label, got, len(pool)))
    return pool


def run_to_full(conf, submit=True, dry=False, on_step=None, only=None, max_posts=None):
    """按成绩页算出来的差额，把每门课的讨论分值刷到满。

    每门课独立：
      1. 读该课成绩页的「讨论」行（权重 / 已发条数 / 累计分）
      2. 推单条分值：课程配置 > 两次采样差值 > 累计分/条数 > 兜底1分
      3. 差额 = (100 - 累计分) / 单条分值 条
      4. 若单条分值来源不可靠，先发 1 条实测校准，再回读重算
    """
    import grades
    port = cdp_port()
    submit = conf["auto_submit"] if submit is None else submit
    gconf = grades.load_conf()
    hist = grades.hist_read()
    started = time.time()
    prev = pause_driver()
    out = {"ok": True, "courses": [], "posted": 0, "driver_prev": prev,
           "driver_paused": prev == "running"}
    if out["driver_paused"]:
        log("[刷满] 已暂停刷课，整批跑完再恢复")

    def stopped():
        try:
            return float(read_state().get("stop_ts") or 0) > started
        except Exception:
            return False

    try:
        ids = only or [c["id"] for c in uooc_courses(port)]
        # 复用刚读到的成绩：看板读完马上点「按成绩刷满」时，别再逐课重抓一遍
        cached = {}
        try:
            window = int(conf.get("grades_reuse_sec", 900) or 0)
            age = grades.cache_age(ids)
            if window > 0 and age is not None and age <= window:
                for r in grades.all_courses(port, ids=ids, max_age=window):
                    if r.get("discuss"):
                        cached[str(r["course_id"])] = r["discuss"]
                log("[刷满] 复用 %d 秒前的成绩，%d 门课不再重读" % (int(age), len(cached)))
        except Exception:
            cached = {}
        for ci, cid in enumerate(ids):
            if stopped():
                out.update(ok=False, stage="stopped", msg="已停止")
                break
            plan = cached.get(str(cid))
            if plan is None:
                d = grades.read_course(port, cid)
                item = d["by_name"].get("讨论")
                if not item:
                    log("[刷满] %s 成绩页没有讨论项，跳过" % cid)
                    out["courses"].append({"course_id": str(cid), "skip": "无讨论项"})
                    continue
                plan = grades.plan_discuss(cid, item, gconf, hist)
                grades.hist_write(hist)
            tag = "课程%s" % cid
            score0 = plan["score"] or 0.0
            done0 = plan["done"] or 0
            log("[刷满] %s 累计 %s/%s 分，每条 %s 分（%s），刷满还差 %d 条，本轮计划 %d 条（%s）"
                % (tag, plan["score"], plan["cap"], plan["per_post"],
                   plan["per_post_src"], plan["need_posts"], plan["target_posts"],
                   "满档" if plan["policy"] == "full" else "参与档"))
            if plan.get("unweighted") or float(plan.get("weight") or 0) <= 0:
                log("[刷满] %s 讨论权重为 0%%（不计分），跳过" % tag)
                out["courses"].append(dict(plan, posted=0, delta_score=0, skip="不计分/权重0%"))
                continue
            if plan["full"]:
                out["courses"].append(dict(plan, posted=0, delta_score=0))
                continue
            if not plan.get("target_posts"):
                # 参与档已发够（1 分/条那类课）—— 再发就是刷屏，停手
                log("[刷满] %s 参与档已发满 %d 条，不再发"
                    % (tag, plan.get("participate_posts") or 0))
                out["courses"].append(dict(plan, posted=0, delta_score=0,
                                           skip="参与档已达标"))
                continue

            pool = topic_pool(port, cid, want=plan["target_posts"])
            if not pool:
                log("[刷满] %s 所有板块都没有话题，跳过" % tag)
                out["courses"].append(dict(plan, skip="无话题", posted=0, delta_score=0))
                continue

            need = plan["target_posts"]
            posting = 0
            i = 0
            miss = 0        # 连续几条打不开/不能回
            submit_fail = 0 # 连续提交未清空次数
            cap = max_posts if max_posts else need   # 默认不额外限条数，目标由差额决定
            while i < len(pool) and posting < need and posting < cap:
                if stopped():
                    break
                it = pool[i]
                i += 1
                if on_step:
                    on_step({"course_id": cid, "index": posting + 1,
                             "total": need, "board": it["board"]})
                write_state(phase="running", stage="to_full",
                            task_mode="to_full", task_course=tag,
                            task_course_id=str(cid),
                            task_item="第 %d/%d 条" % (posting + 1, need),
                            task_done=posting, task_total=need,
                            task_pct=round(posting * 100.0 / need) if need else 0)
                log("[刷满] %s 第 %d/%d 条 → %s" % (tag, posting + 1, need, it["board"]))
                uooc_open_topic(port, it["href"], expected_course_id=str(cid))
                r = run_once(conf, submit=submit, dry=dry, force=True,
                             manage_driver=False, log_run=False,
                             course_key=cid, course_name="课程%s" % cid,
                             pace=True, expected_course_id=str(cid))
                if r.get("needs_login") or r.get("stage") == "login":
                    out.update(ok=False, stage="login", needs_login=True,
                               msg=r.get("msg") or "优课登录已失效")
                    break
                if r.get("stage") == "dup":
                    log("[刷满] 这条话题答过，换下一个")
                    continue
                if not r.get("ok"):
                    log("[刷满] 失败：%s" % str(r.get("msg"))[:120])
                    if r.get("stage") == "cdp":
                        break
                    if r.get("stage") == "extract":
                        # 回不了的帖子跳过换下一帖；连续 3 条才认为页面真坏了
                        miss += 1
                        if miss >= 3:
                            log("[刷满] 连续 %d 条打不开或不能回，这门课先放下" % miss)
                            break
                    continue
                if submit and not dry and r.get("submit_ok") is False:
                    submit_fail += 1
                    reason = r.get("submit_reason") or r.get("msg") or "提交后输入框未清空"
                    run_log(action="submit", course_id=str(cid), board=it["board"],
                            href=it["href"],
                            title=((r.get("topic") or {}).get("title") or "")[:60],
                            answer=r.get("answer", ""), chars=len(r.get("answer") or ""),
                            submitted=False, submit_ok=False,
                            fail_reason=reason, page_notice=r.get("page_notice") or "")
                    log("[刷满] 提交被拦下（连续 %d 次）：%s" % (submit_fail, reason))
                    if submit_fail >= 2:
                        emit_event("「%s」连续 %d 次提交被拦下已暂停：%s" % (tag, submit_fail, reason), level="err")
                        break
                    continue
                miss = 0
                submit_fail = 0
                posting += 1
                out["posted"] += 1
                rec = {"course_id": str(cid), "board": it["board"], "href": it["href"],
                       "title": ((r.get("topic") or {}).get("title") or "")[:60],
                       "answer": r.get("answer", ""),
                       "chars": len(r.get("answer") or ""),
                       "submitted": bool(r.get("submit_ok")),
                       "done_before": plan["done"], "score_before": plan["score"],
                       "per_post_used": plan["per_post"]}
                # 第一条发完必须回读：单条分值是猜的就校准，猜对的也确认没白干。
                # 之后每 3 条抽检一次，避免每条都等 20 秒把整批拖长。
                if posting == 1 or posting % 3 == 0:
                    d2, hit = grades.read_until_changed(
                        port, cid, (plan["done"] or 0) + posting)
                    it2 = d2["by_name"].get("讨论") if d2 else None
                    if it2:
                        plan2 = grades.plan_discuss(cid, it2, gconf, hist)
                        grades.hist_write(hist)
                        rec.update(done_after=plan2["done"], score_after=plan2["score"],
                                   delta_score=round((plan2["score"] or 0)
                                                     - (plan["score"] or 0), 2),
                                   per_post_real=plan2["per_post"],
                                   per_post_src=plan2["per_post_src"],
                                   grade_updated=hit)
                        if plan2["per_post"] != plan["per_post"]:
                            log("[刷满] %s 校准：每条 %s→%s 分，差额改为 %d 条"
                                % (tag, plan["per_post"], plan2["per_post"],
                                   posting + (plan2["need_posts"] or 0)))
                        plan = plan2
                        need = posting + (plan2["target_posts"] or 0)
                        if plan2["full"]:
                            run_log(**rec)
                            log("[刷满] %s 已经满分，停止" % tag)
                            break
                run_log(**rec)
            out["courses"].append(dict(plan, posted=posting,
                                       score_before=score0, done_before=done0,
                                       delta_score=round((plan.get("score") or 0) - score0, 2)))
            if out.get("needs_login"):
                break

        if out.get("needs_login"):
            write_state(phase="login", stage="login", needs_login=True,
                        msg=out.get("msg") or "优课登录已失效，请重新登录")
            log("[刷满] %s" % out.get("msg"))
            return out

        total_posted = out["posted"]
        done_full = sum(1 for c in out["courses"] if c.get("full"))
        delta_total = round(sum((c.get("delta_score") or 0) for c in out["courses"]), 2)
        out["delta_score"] = delta_total
        out["msg"] = "共发 %d 条，讨论分 %s，%d 门课已满分" % (
            total_posted, ("+%s" % delta_total) if delta_total else "没变化", done_full)
        write_state(phase="idle", stage="to_full_done", msg=out["msg"],
                    batch_done=total_posted, batch_delta=delta_total)
        log("[刷满] %s" % out["msg"])
        # 整批跑完推一条到手机：只在真发了帖时推，别发空通知
        if total_posted > 0 and conf.get("notify_batch", True):
            try:
                title, body = _batch_notify_text(out, delta_total, grades.local_names())
                notify_phone(title, body, level="info" if out.get("ok") else "warn")
            except Exception as e:
                log("[通知] 组文案失败：%s" % str(e)[:80])
    except LoginExpired as e:
        out.update(ok=False, stage="login", needs_login=True, msg=str(e)[:300])
        write_state(phase="login", stage="login", needs_login=True, msg=out["msg"])
        emit_event(out["msg"], level="warn")
        log("[刷满] 登录失效：%s" % str(e)[:200])
    except Exception as e:
        out.update(ok=False, stage="to_full", msg=str(e)[:300])
        write_state(phase="error", stage="to_full", msg=str(e)[:300])
        log("[刷满] 出错：%s" % str(e)[:200])
    finally:
        # 「按成绩刷满」中途会重读成绩校准单条分值，缓存里的旧数已经对不上了；
        # 这条路径不做推算，直接清掉，下次启动重读一次（准确优先）。
        if out.get("posted"):
            try:
                grades.cache_clear()
            except Exception:
                pass
        if should_resume(prev, "submitted"):
            resume_control()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="优课讨论自动作答（第一版）")
    ap.add_argument("--dump", action="store_true", help="打印优课讨论页结构")
    ap.add_argument("--dump-ds", action="store_true", help="打印 DeepSeek 页结构")
    ap.add_argument("--once", action="store_true", help="跑一轮")
    ap.add_argument("--loop", action="store_true", help="循环跑")
    ap.add_argument("--dry-run", action="store_true", help="只抓题+问，不写页面")
    ap.add_argument("--submit", action="store_true", help="跑完自动点发表")
    ap.add_argument("--no-submit", action="store_true", help="只填不交（默认）")
    ap.add_argument("--ask", default="", help="直接把这段文字发给 DeepSeek 试通道")
    ap.add_argument("--state", action="store_true", help="看状态")
    ap.add_argument("--history", action="store_true", help="看答过的话题")
    ap.add_argument("--runs", action="store_true",
                    help="看逐条执行记录（课程/话题/答案/涨分），配 --max 控制条数")
    ap.add_argument("--stop", action="store_true", help="让正在跑的那一轮停下")
    ap.add_argument("--force", action="store_true", help="同一题也重答（跳过查重）")
    ap.add_argument("--plan", action="store_true", help="只列计划：哪些课哪些版块，不写页面")
    ap.add_argument("--all", action="store_true", help="批量：所有课程的讨论各答一条")
    ap.add_argument("--to-full", action="store_true",
                    help="按成绩页差额，把每门课的讨论分刷到满（会真提交）")
    ap.add_argument("--course", default="", help="--to-full 时只跑这些课程 id，逗号分隔")
    ap.add_argument("--max", type=int, default=30, help="--to-full 每门课最多发几条")
    ap.add_argument("--rounds", type=int, default=0, help="--loop 最多几轮（0=不限）")
    a = ap.parse_args(argv)

    conf = load_conf()
    port = cdp_port()

    if a.stop:
        print("已请求停止" if request_stop() else "写不进状态文件")
        return 0
    if a.history:
        print(json.dumps(history_read(), ensure_ascii=False, indent=2))
        return 0
    if a.runs:
        rows = run_log_read(max(1, a.max))
        for r in rows:
            print("%s  %-10s %-8s %-24s %s字 提交:%s 分数:%s→%s(%s)" % (
                r.get("ts", ""), r.get("course_id", "-"), r.get("board", "-"),
                (r.get("title") or "")[:24], r.get("chars", "-"),
                "是" if r.get("submitted") else "否",
                r.get("score_before", "-"), r.get("score_after", "-"),
                r.get("delta_score", "-")))
        if not rows:
            print("还没有执行记录（%s）" % RUNLOG_PATH)
        return 0
    if a.plan:
        try:
            p = plan_all(port)
        except Exception as e:
            print("失败: %s" % e)
            return 2
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return 0
    if a.state:
        print(json.dumps(read_state(), ensure_ascii=False, indent=2))
        return 0
    if a.dump:
        try:
            print(json.dumps(uooc_dump(port), ensure_ascii=False, indent=2))
            return 0
        except Exception as e:
            print("失败: %s" % e)
            return 2
    if a.dump_ds:
        try:
            print(json.dumps(ds_dump(port), ensure_ascii=False, indent=2))
            return 0
        except Exception as e:
            print("失败: %s" % e)
            return 2
    if a.ask:
        try:
            print(ds_ask(port, a.ask, conf))
            return 0
        except Exception as e:
            print("失败: %s" % e)
            return 2

    submit = True if a.submit else (False if a.no_submit else conf["auto_submit"])

    if a.all:
        def on_step(i, total, item):
            write_state(phase="batch", stage="batch",
                        msg="第 %d/%d 条：%s · %s" % (i + 1, total, item["course"], item["board"]),
                        batch_i=i + 1, batch_total=total)
        r = run_all(conf, submit=submit, on_step=on_step)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 2

    if a.to_full:
        def on_step(cur):
            write_state(phase="batch", stage="to_full",
                        msg="课程%s 第 %d/%d 条（%s）" % (
                            cur["course_id"], cur["index"], cur["total"], cur["board"]),
                        batch_i=cur["index"], batch_total=cur["total"])
        only = [x.strip() for x in a.course.split(",") if x.strip()] or None
        r = run_to_full(conf, submit=submit, on_step=on_step, only=only,
                        max_posts=max(1, a.max))
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 2

    if not (a.once or a.loop or a.dry_run):
        ap.print_help()
        return 1

    if a.once or a.dry_run:
        r = run_once(conf, submit=submit, dry=a.dry_run, force=a.force)
        print(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 2

    n = 0
    while True:
        n += 1
        r = run_once(conf, submit=submit, force=a.force)
        log("[第 %d 轮] %s %s" % (n, "OK" if r.get("ok") else "失败", r.get("msg")))
        if a.rounds and n >= a.rounds:
            break
        # 同一页反复跑时，查重会把它拦下来（stage=dup）。这不是错误，
        # 是「这题答过了」—— 继续循环只会每 3 秒刷一条同样的失败日志。
        if r.get("stage") == "dup":
            log("[第 %d 轮] 同一话题已答过，循环结束" % n)
            break
        if r.get("stopped"):
            log("[第 %d 轮] 收到停止请求，循环结束" % n)
            break
        # 两轮之间留一点缓冲，别把冷却判断得太紧
        time.sleep(3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
