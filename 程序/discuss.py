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
"""
import argparse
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

STATE_PATH = os.path.join(HERE, "discuss_state.json")
CONF_PATH = os.path.join(HERE, "discuss.json")
RATE_PATH = os.path.join(HERE, "discuss_rate.json")
LOG_PATH = os.path.join(HERE, "discuss.log")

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
    # 一小时内最多问几次（超过就停，明天再来）
    "ds_hourly": 20,
    # True = 填完自动点「发表」；False = 只填，等人点
    "auto_submit": False,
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
    # 填完之后是否把输入框滚到可见
    "focus_ds": False,
}
# 模型拒答的典型开头，命中就不往页面里写
BAD_ANSWER_RE = re.compile(r"^(抱歉|对不起|我无法|作为一个?AI|我不能|无法回答|很抱歉)")


def log(*a):
    msg = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(msg, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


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
    try:
        with open(CONF_PATH, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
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
        os.replace(tmp, STATE_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return st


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
    最后按可见性。不靠单一 URL 规则 —— 优课讨论页的 hash 路由带不带
    discuss 这个词还不确定。
    """
    pool = [t for t in _tabs(port) if "uooc.net.cn" in (t.get("url") or "").lower()]
    if not pool:
        raise RuntimeError("浏览器里没有优课标签页：先打开优课的讨论页再跑")
    def score(t):
        u = (t.get("url") or "").lower()
        s = 0
        if re.search(r"discuss|topic|talk|comment|bbs", u):
            s += 50
        if re.search(r"#/\d", u):
            s += 10
        if "/login" in u or "passport" in u:
            s -= 100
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
            r = c.call("Runtime.evaluate", {
                "expression": js("discuss_core.js") + ";\n!!(window.__UC && window.__UC.hasComposer())",
                "returnByValue": True}, timeout=10)
            if ((r or {}).get("result") or {}).get("value") is True:
                return t
            last = "页面上没有讨论输入框"
        except Exception as e:
            last = str(e)
        finally:
            try:
                c.ws.close()
            except Exception:
                pass
    raise RuntimeError("优课的标签页里找不到讨论输入框（%s）。"
                       "先手动打开讨论页、点开输入框，再跑 --dump 看看结构" % last)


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


# ---- 页面动作 ---------------------------------------------------------------
def uooc_dump(port):
    t = uooc_tab(port)
    w = Winner(t, js("discuss_core.js"))
    try:
        return {"url": t.get("url"), "dump": w.evj("JSON.stringify(window.__UC.dump())")}
    finally:
        w.close()


def uooc_check(port):
    """确认眼前这一页真是讨论页：输入框 + 发表按钮都得在。

    实测（2026-11-10）：优课首页也能「找到」一个输入框（顶部搜索框），
    topic() 也能从页面里掐出一段导航文字。不拦住就会把讨论回复写进搜索框、
    或者拿"AI智慧课程"这种导航词去问 AI —— 全程不报错，最难查。
    """
    t = uooc_tab(port)
    w = Winner(t, js("discuss_core.js"))
    try:
        d = w.evj("JSON.stringify((function(){var b=window.__UC.submitBtn();"
                  "return {c:!!window.__UC.composer(), b:!!b, txt:b?b.text:''};})())") or {}
        url = (t.get("url") or "")[:70]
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

    三个输入：这一轮读到的字数、页面还在不在生成、操作条有没有出现。
    规则：
      · 字数**变少** = 容器被重建（重新生成/虚拟列表复用）→ 稳定计数清零
      · 字数没变且不在生成 → 稳定 +1
      · 其它情况（字数在涨、还在生成）→ 清零
      · 稳定 2 轮 + 字数够 + 不在生成 → 只有出现操作条才算完
      · 没有操作条（版本不同）→ 稳定 3 轮也算完
    """

    def __init__(self, min_answer=40):
        self.min_answer = int(min_answer)
        self.prev = -1
        self.stable = 0

    def feed(self, ln, streaming, ops_bar):
        ln = int(ln or 0)
        if ln < self.prev:
            self.stable = 0
        elif ln == self.prev and not streaming:
            self.stable += 1
        else:
            self.stable = 0
        self.prev = ln
        if self.stable >= 2 and ln >= self.min_answer and not streaming:
            return bool(ops_bar) or self.stable >= 3
        return False


def ds_ask(port, question, conf):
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

        m = w.evj("JSON.stringify(window.__UCDS.mark())") or {}
        if not m.get("count") and not m.get("sig"):
            # 页面上一条回答都没有，属于正常（新会话），mark 里 count=0 就行
            pass

        wr = w.evj("JSON.stringify(window.__UCDS.setText(%s))" % json.dumps(question),
                   timeout=20) or {}
        if not wr.get("ok"):
            raise RuntimeError("写不进 DeepSeek 输入框：%s" % wr.get("msg"))
        r = w.evj("JSON.stringify(window.__UCDS.send())") or {}
        if not r.get("ok"):
            raise RuntimeError("发送失败：%s" % r.get("msg"))

        # 发送成功最硬的证据：输入框被页面清空了。点了按钮但消息没进队列时，
        # 输入框里字还在 —— 不查这一下，就得干等 90 秒才报"没有输出"。
        emptied = False
        for attempt in (1, 2):
            time.sleep(1.6)
            emptied = w.ev("(function(){var i=window.__UCDS.inputEl();"
                           "return i ? i.value.length === 0 : false;})()") is True
            if emptied:
                break
            log("[DS] 点了一次发送但输入框没清空（第 %d 次），重试" % attempt)
            w.evj("JSON.stringify(window.__UCDS.send())")
        if not emptied:
            raise RuntimeError("点了发送但输入框没清空，消息没发出去"
                               "（页面可能卡住/要求人机验证）")
        log("[DS] 已发送（%s），指纹 %s，等回答…" % (r.get("how"), str(m.get("sig"))[:18]))

        deadline = time.time() + float(conf["ds_timeout"])
        gate = AnswerGate(conf["min_answer"])
        best, waited_new = "", 0
        tick = 0
        while time.time() < deadline:
            time.sleep(1.2)
            tick += 1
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
            if txt:
                best = txt
            if gate.feed(d.get("len"), d.get("streaming"), d.get("opsBar")):
                log("[DS] 回答完成，%d 字（稳定 %d 轮%s）"
                    % (gate.prev, gate.stable, "，见到操作条" if d.get("opsBar") else ""))
                return best

        if best:
            raise RuntimeError("DeepSeek 回答超时（%ds），只拿到 %d 字，按不完整处理"
                               % (conf["ds_timeout"], len(best)))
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
        os.replace(tmp, RATE_PATH)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass


def rate_gate(conf):
    """提问前过闸：冷却退避 → 每小时上限 → 最小间隔。返回实际等了多久。"""
    now = time.time()
    st = _rate_read()
    calls = [float(x) for x in (st.get("calls") or []) if now - float(x) < 3600]
    st["calls"] = calls

    backoff = float(st.get("backoff_until") or 0)
    if backoff > now:
        raise DsRisk("上次被限流，还要等 %.0f 秒（翻 backoff_until 可手动清）"
                     % (backoff - now))

    hourly = int(conf.get("ds_hourly") or 20)
    if len(calls) >= hourly:
        oldest = min(calls)
        raise DsRisk("这一小时已经问了 %d 次（上限 %d），%.0f 分钟后再来"
                     % (len(calls), hourly, (oldest + 3600 - now) / 60.0))

    gap = float(conf.get("ds_min_gap") or 0) + random.uniform(0, float(conf.get("ds_jitter") or 0))
    waited = 0.0
    if calls:
        left = calls[-1] + gap - now
        if left > 0:
            log("[频率] 距上次提问不到 %.0f 秒，等 %.0f 秒" % (gap, left))
            write_state(phase="pacing", msg="等提问间隔 %.0fs" % left)
            t0 = time.time()
            while time.time() - t0 < left:
                time.sleep(min(1.5, left - (time.time() - t0)))
            waited = time.time() - t0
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


_PRIVATE_RE = re.compile(
    r"(?:姓名|学号|学号/工号|提交人|发布人|作者|班级|学院|专业)\s*[:：]\s*[^\s，,。;；]{1,20}")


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
        r = w.evj("JSON.stringify(window.__UC.submit())")
        if not (r or {}).get("ok"):
            raise RuntimeError("点发表失败：%s" % (r or {}).get("msg"))
        return r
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
    log("[冷却] 还要等 %.0f 秒（%s）" % (left, raw or "本地记录"))
    write_state(phase="cooldown", msg="等冷却 %.0fs" % left,
                cooldown_until=time.time() + left)
    t0 = time.time()
    while True:
        left = max(0.0, left - 1.5)
        if left <= 0.5:
            break
        if time.time() - t0 > float(conf["max_wait"]):
            raise RuntimeError("等冷却超过 %ds，放弃这一轮" % conf["max_wait"])
        time.sleep(1.5)
        if on_tick:
            on_tick(left)
        # 每隔 6 秒复核一次页面提示，页面说可以了就不再干等
        if int(time.time() - t0) % 6 < 2:
            pl, _ = uooc_cooldown(port)
            if 0 < pl < left:
                left = float(pl)
    log("[冷却] 结束")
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
        os.replace(tmp, os.path.join(HERE, "control.json"))
        return prev or "running"      # 读不到旧值就按"本来在跑"处理
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return ""


def resume_control():
    """把刷课从暂停里放出来（只在原本是在跑、且本轮没写页面时用）。"""
    tmp = os.path.join(HERE, "control.json.%d.tmp" % os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cmd": "resume", "ts": time.time(), "desired": "running"}, f,
                      ensure_ascii=False)
        os.replace(tmp, os.path.join(HERE, "control.json"))
        log("[驱动] 本轮没动页面，已把刷课恢复")
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def run_once(conf, submit=None, dry=False, verbose=True):
    """跑一轮：抓题 → 问 → 填 →（可选）提交。返回结果字典，不抛异常。"""
    port = cdp_port()
    submit = conf["auto_submit"] if submit is None else submit
    out = {"ok": False, "stage": "", "msg": ""}

    def fail(stage, msg):
        out.update(ok=False, stage=stage, msg=msg)
        write_state(phase="error", stage=stage, msg=msg)
        log("[失败:%s] %s" % (stage, msg))
        # 这一轮什么都没往页面写，就失败退出了 —— 把刷课恢复回去。
        # 留个暂停态会让人以为程序坏了（"我点开始它不动"）。
        if out.get("driver_prev") and out["driver_prev"] != "paused":
            resume_control()
        return out

    out["stage"] = "extract"
    out["driver_prev"] = pause_driver()
    out["driver_paused"] = bool(out["driver_prev"])
    if out["driver_paused"]:
        log("[驱动] 已暂停自动刷课，免得它把讨论页切走")
    try:
        write_state(phase="extract", stage="extract", msg="抓话题")
        uooc_check(port)                # 不是讨论页立刻失败，别白花一次提问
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

        wait_cooldown(port, conf)
        rate_gate(conf)                 # 提问间隔/每小时上限；这里的 DsRisk 不记次数
        write_state(phase="ask", stage="ask", msg="问 DeepSeek")
        prompt = str(conf["prompt"]).replace("{q}", qtext)
        try:
            ans = clean_answer(ds_ask(port, prompt, conf))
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
            write_state(phase="idle", stage="dry", msg="dry-run 完成", answer=ans)
            return out

        write_state(phase="fill", stage="fill", msg="写进输入框")
        f = uooc_fill(port, ans)
        out.update(stage="fill", fill=f)
        log("[填写] %s，回读 %d 字" % (f.get("method"), f.get("back_len")))

        if not submit:
            out.update(ok=True, stage="filled", msg="已填好，等你检查后自己点发表")
            write_state(phase="waiting", stage="filled", msg="已填，等人工发表",
                        answer=ans, question=qtext[:200])
            return out

        write_state(phase="submit", stage="submit", msg="提交")
        s = uooc_submit(port)
        out.update(ok=True, stage="submitted", submit=s,
                   msg="已提交（%s）" % s.get("text"))
        write_state(phase="idle", stage="submitted", msg="已提交",
                    answer=ans, last_post_at=time.time())
        log("[提交] 点了「%s」" % s.get("text"))
        return out
    except Exception as e:
        return fail(out.get("stage") or "run", str(e)[:300])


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
    ap.add_argument("--rounds", type=int, default=0, help="--loop 最多几轮（0=不限）")
    a = ap.parse_args(argv)

    conf = load_conf()
    port = cdp_port()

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
    if not (a.once or a.loop or a.dry_run):
        ap.print_help()
        return 1

    if a.once or a.dry_run:
        r = run_once(conf, submit=submit, dry=a.dry_run)
        print(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 2

    n = 0
    while True:
        n += 1
        r = run_once(conf, submit=submit)
        log("[第 %d 轮] %s %s" % (n, "OK" if r.get("ok") else "失败", r.get("msg")))
        if a.rounds and n >= a.rounds:
            break
        # 两轮之间留一点缓冲，别把冷却判断得太紧
        time.sleep(3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
