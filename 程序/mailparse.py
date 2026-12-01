#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""邮件里的成绩 / 截止时间解析（离线、纯标准库）。

数据源范围（2026-11-15 明确，别再含糊）：
    只解析「给到本程序的邮件原文」—— 粘贴的正文、.eml 文件、本地邮件目录里的
    .eml / .txt。**不自动连邮箱收信**：智能体邮箱未开通，程序里也没有 IMAP 凭据，
    而且那个邮箱是 AI 自己的，不是收课程通知的邮箱。
    将来接了邮箱，只要把拉到的原文喂给 parse_message()，字段规则一行都不用改。

字段解析规则（每条候选都带 raw 命中片段 + rule 编号，界面可逐条核对）：
    R1 课程名：《课程名》 / 课程：xxx / 【xxx】 / 「xxx」课程通知。
       再和已知课程名做「去学期括号、去年份、去空格」的包含匹配；
       命中已知课程 = high（带 course_id / platform），只抽出文字没匹配上 = medium。
    R2 成绩：同一行有「成绩/得分/分数/总分/平均分/总评/score/grade」+ 0~100 的数字
       （允许 1~2 位小数）。关键词到数字之间只有冒号/等号/「为/是」 = high，
       否则 medium。先把日期串整段抹掉，避免把 12-05 当成 5 分；
       排除 4 位年份、后面跟 % 元 人 次 条 的数字。纯数字无关键词一律不生成。
    R3 截止时间：同一行有「截止/到期/DDL/提交截止/关闭时间/结束时间」+ 日期。
       YYYY-MM-DD HH:mm / YYYY年M月D日 HH:mm = high（precision=minute）；
       只有年月日 = medium（precision=day，**不补 23:59，绝不编具体时间**）；
       M月D日 缺年份 → 取邮件 Date 头年份，取不到 = low 且 value 为空。
    R4 平台：发件人域名 / 正文关键词（学习通 超星 优课 智慧树 雨课堂）归一到短名；
       认不出就留空，不猜。

置信度只决定「要不要人确认」，不决定优先级：
    候选一律先进 pending，绝不直接覆盖平台抓来的数据。
    confirm() 之后才参与 academic.build() 的汇总；reject() 永久忽略。

存储 mail_items.json（在 sysplat.app_dir()，双实例各自一份）：
    {"mails":[{id,subject,from,date,at,chars,fields:[...]}], "updated_at":...}
"""
import email
import email.header
import email.policy
import email.utils
import hashlib
import html
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_RAW = 200000          # 单封原文上限，防超大附件撑爆
MAX_FIELDS = 60           # 单封最多候选数
MAX_MAILS = 300           # 最多留 300 封，再老的直接不收
RAW_CLIP = 200            # 命中片段留这么长，够核对又不占地方

DATE_ANY_RE = re.compile(
    r"(?:20\d{2}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?"
    r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日(?:\s+\d{1,2}:\d{2})?)")
YMD_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")
MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日")
HM_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::\d{2})?")
SCORE_KW_RE = re.compile(r"(成绩|得分|分数|总分|平均分|总评|score|grade)", re.I)
SCORE_NUM_RE = re.compile(r"(?<![\d.])(100(?:\.0{1,2})?|\d{1,2}(?:\.\d{1,2})?)(?![\d.])")
DUE_KW_RE = re.compile(
    r"(截止|截至|到期|deadline|DDL|提交截止|关闭时间|结束时间|前提交|之前提交|最迟)", re.I)
COURSE_PATTERNS = [
    re.compile(r"《([^》\n]{2,60})》"),
    re.compile(r"(?:课程名称|课程名|课程)\s*[:：]\s*([^\s，,；;（(【】\n]{2,60})"),
    re.compile(r"【([^】\n]{2,60})】"),
    re.compile(r"「([^」\n]{2,60})」"),
]
PLATFORM_WORDS = [
    (re.compile(r"chaoxing|超星|学习通|泛雅", re.I), "chaoxing"),
    (re.compile(r"uooc|优课", re.I), "uooc"),
    (re.compile(r"zhihuishu|智慧树|知到", re.I), "zhihuishu"),
    (re.compile(r"yuketang|雨课堂", re.I), "yuketang"),
]
PLATFORM_NAMES = {"uooc": "优课", "chaoxing": "学习通",
                  "zhihuishu": "智慧树", "yuketang": "雨课堂"}
SEASON_RE = re.compile(r"[（(][^）)]*(?:学期|秋季|春季|学年|学分|公选|业余)[^）)]*[）)]")
YEAR_RE = re.compile(r"20\d{2}\s*[-/年]?\s*\d{0,2}\s*[-/月]?")
SPACE_RE = re.compile(r"[\s\u3000·、,，.。_\-—]+")

RULES = [
    {"id": "R1", "field": "课程名", "rule": "《》/课程：/【】抽出后与已知课程名做去学期括号的包含匹配",
     "high": "命中已知课程", "medium": "抽出文字但未匹配到已知课程"},
    {"id": "R2", "field": "成绩", "rule": "同行有成绩类关键词 + 0~100 数字；日期串先抹掉",
     "high": "关键词与数字间只有冒号/等号/为/是", "medium": "同行有关键词但夹杂其它文字"},
    {"id": "R3", "field": "截止时间", "rule": "同行有截止类关键词 + 日期；缺时间只留日期不补点",
     "high": "年月日 + 时分齐全", "medium": "只有日期或年份来自邮件日期", "low": "缺年份且取不到邮件年份"},
    {"id": "R4", "field": "平台", "rule": "发件人域名或正文关键词归一，认不出留空",
     "high": "域名/关键词明确", "medium": "只从课程名推断"},
]


# ---------------------------------------------------------------- 基础
def _clip(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:RAW_CLIP]


def _norm_course(s):
    """课程名归一：去学期括号、去年份、去标点空格，只用于包含匹配。"""
    s = SEASON_RE.sub("", str(s or ""))
    s = YEAR_RE.sub("", s)
    return SPACE_RE.sub("", s).strip().lower()


def _year_of(date_str, raw):
    try:
        dt = email.utils.parsedate_to_datetime(str(date_str or ""))
        if dt:
            return dt.year
    except Exception:
        pass
    m = re.search(r"(20\d{2})", str(raw or "")[:2000])
    return int(m.group(1)) if m else 0


def _platform_of(sender, text):
    blob = "%s %s" % (sender or "", (text or "")[:4000])
    for rx, key in PLATFORM_WORDS:
        if rx.search(blob):
            return key
    return ""


def _decode_header(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except Exception:
        return str(v or "")


def _body_text(msg):
    """取纯文本正文；只有 HTML 时去标签。编码坏了也不抛。"""
    plain, htm = [], []
    try:
        parts = msg.walk() if msg.is_multipart() else [msg]
        for part in parts:
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype not in ("text/plain", "text/html"):
                continue
            # 坑（2026-11-15 实测）：policy.default 的消息没有 Content-Transfer-Encoding
            # 时，get_payload(decode=True) 会把中文 str 用 raw-unicode-escape 编成
            # 字面 b'\\u300a...'，解出来全是 \u 转义文本，正文等于丢了。
            # 所以有 CTE 才走 bytes 解码，没有就直接拿 decode=False 的 str。
            cte = (part.get("Content-Transfer-Encoding") or "").strip().lower()
            txt = ""
            if cte in ("base64", "quoted-printable"):
                try:
                    b = part.get_payload(decode=True) or b""
                    cs = part.get_content_charset() or "utf-8"
                    txt = b.decode(cs, "replace")
                except Exception:
                    txt = ""
            if not txt:
                p = part.get_payload(decode=False)
                txt = p if isinstance(p, str) else ""
            (plain if ctype == "text/plain" else htm).append(txt)
    except Exception:
        pass
    if plain:
        return "\n".join(plain)
    if htm:
        t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", "\n".join(htm),
                   flags=re.S | re.I)
        t = re.sub(r"<br\s*/?>|</p>|</div>|</tr>", "\n", t, flags=re.I)
        t = re.sub(r"<[^>]+>", " ", t)
        return html.unescape(t)
    return ""


# ---------------------------------------------------------------- 字段抽取
def _course_candidates(subject, body, known):
    out = []
    seen = {}                      # 归一后的名字 -> 已收候选下标，避免《》和【】出两条
    for src, label in ((subject, "主题"), (body, "正文")):
        for rx in COURSE_PATTERNS:
            for m in rx.finditer(src or ""):
                name = re.sub(r"\s+", " ", m.group(1)).strip(" :：,，。")
                name = re.sub(r"(课程|通知|提醒|作业|成绩|截止).*$", "", name).strip()
                if len(name) < 2 or len(name) > 60:
                    continue
                nn = _norm_course(name)
                hit = ""
                if nn and len(nn) >= 2:
                    for c in known or []:
                        cn = _norm_course(c.get("name") or "")
                        if cn and (cn == nn or cn in nn or nn in cn):
                            hit = c
                            break
                rec = {
                    "kind": "course", "rule": "R1",
                    "value": (hit.get("name") or name) if hit else name,
                    "raw": _clip(m.group(0)), "where": label,
                    "confidence": "high" if hit else "medium",
                    "course_id": str(hit.get("course_id") or "") if hit else "",
                    "platform": str(hit.get("platform") or "") if hit else "",
                }
                nk = _norm_course(name)
                if nk in seen:
                    old = out[seen[nk]]
                    # 留更完整的那个：命中已知课程优先，其次名字更长的
                    if (rec["confidence"] == "high" and old["confidence"] != "high") or \
                       (len(rec["value"]) > len(old["value"]) and rec["confidence"] == old["confidence"]):
                        out[seen[nk]] = rec
                    continue
                seen[nk] = len(out)
                out.append(rec)
                if len(out) >= 12:
                    return out
    return out


def _score_candidates(lines):
    out = []
    seen = set()
    for li, ln in enumerate(lines):
        # 日期整段抹掉：2026-12-05 里的 12/05 不能被当成 12.05 分
        clean = DATE_ANY_RE.sub(" ", ln)
        for kw in SCORE_KW_RE.finditer(clean):
            seg = clean[kw.end(): kw.end() + 26]
            # 同一句里出现两个成绩关键词，前一个不许吃到后一个的数字；
            # 碰到句读也截断，别把「成绩：……之后，本次得分 0 分」的 0 挂到前一个上
            nxt = SCORE_KW_RE.search(seg)
            if nxt:
                seg = seg[:nxt.start()]
            seg = re.split(r"[，,。；;！!？?]", seg)[0]
            m = SCORE_NUM_RE.search(seg)
            if not m:
                continue
            val = float(m.group(1))
            if val > 100 or (m.group(1).isdigit() and len(m.group(1)) == 4):
                continue
            tail = seg[m.end(): m.end() + 2]
            if re.match(r"^[\s]*(%|％|元|人|次|条|个|天|页)", tail):
                continue
            key = (li, round(val, 2))
            if key in seen:
                continue
            seen.add(key)
            # bridge = 关键词到数字之间那段文字；只有冒号/等号/为/是才算紧贴
            bridge = seg[:m.start()]
            tight = bool(re.fullmatch(r"[\s:：=为是约达]*", bridge))
            raw = _clip(clean[max(0, kw.start() - 12): kw.end() + m.end() + 8])
            out.append({
                "kind": "score", "rule": "R2", "value": round(val, 2),
                "raw": raw, "confidence": "high" if tight else "medium",
            })
            if len(out) >= MAX_FIELDS:
                return out
    return out[:MAX_FIELDS]


def _due_candidates(lines, mail_year):
    out = []
    for ln in lines:
        if not DUE_KW_RE.search(ln):
            continue
        # 一行可能有多个日期，取离关键词最近的那个
        kws = [m.start() for m in DUE_KW_RE.finditer(ln)]
        ymds = list(YMD_RE.finditer(ln))
        # 「2026年12月5日」里的「12月5日」也会被 MD_RE 命中，重叠的丢掉，别出两条
        dates = [(d, True) for d in ymds]
        for d in MD_RE.finditer(ln):
            if any(a.start() <= d.start() < a.end() for a in ymds):
                continue
            dates.append((d, False))
        dates.sort(key=lambda x: x[0].start())
        if not dates:
            continue
        for d, is_ymd in dates[:3]:
            if min(abs(d.start() - k) for k in kws) > 45:
                continue
            hm = HM_RE.search(ln[d.end(): d.end() + 14])
            if is_ymd:
                y, mo, dd = int(d.group(1)), int(d.group(2)), int(d.group(3))
            else:
                mo, dd = int(d.group(1)), int(d.group(2))
                y = mail_year
            if not (1 <= mo <= 12 and 1 <= dd <= 31):
                continue
            if not y:
                out.append({"kind": "due", "rule": "R3", "value": "",
                            "raw": _clip(ln), "confidence": "low",
                            "precision": "", "note": "没写年份，邮件里也找不到年份"})
                continue
            day = "%04d-%02d-%02d" % (y, mo, dd)
            if hm:
                hh, mm = int(hm.group(1)), int(hm.group(2))
                if hh > 23 or mm > 59:
                    continue
                out.append({"kind": "due", "rule": "R3",
                            "value": "%sT%02d:%02d" % (day, hh, mm),
                            "raw": _clip(ln), "confidence": "high",
                            "precision": "minute", "note": ""})
            else:
                out.append({"kind": "due", "rule": "R3", "value": day,
                            "raw": _clip(ln), "confidence": "medium",
                            "precision": "day",
                            "note": "邮件只写了日期，没写具体时间（不替它补 23:59）"})
            if len(out) >= MAX_FIELDS:
                return out
    return out[:MAX_FIELDS]


# ---------------------------------------------------------------- 主入口
def parse_message(raw, known_courses=None, subject_hint="", from_hint="", date_hint=""):
    """解析一封邮件原文（.eml 或纯文本）。返回结构化结果，不写盘、不联网。

    known_courses: [{"name":..., "course_id":..., "platform":...}]，来自 tasks.json。
    """
    raw = str(raw or "")[:MAX_RAW]
    subject, sender, date_s, body = subject_hint, from_hint, date_hint, raw
    kind = "text"
    head = raw[:4000]
    if re.search(r"(?im)^(from|subject|date|to|content-type)\s*:", head):
        try:
            msg = email.message_from_string(raw, policy=email.policy.default)
            subject = _decode_header(msg.get("Subject", "")) or subject_hint
            sender = _decode_header(msg.get("From", "")) or from_hint
            date_s = _decode_header(msg.get("Date", "")) or date_hint
            body = _body_text(msg)
            kind = "eml"
        except Exception:
            pass
    if not str(body).strip():
        body = raw
    text = "%s\n%s" % (subject or "", body)
    lines = [x for x in re.split(r"[\r\n]+", text) if x.strip()]
    mail_year = _year_of(date_s, text)
    plat = _platform_of(sender, text)

    fields = _course_candidates(subject, body, known_courses or [])
    fields += _score_candidates(lines)
    fields += _due_candidates(lines, mail_year)
    if plat:
        fields.append({"kind": "platform", "rule": "R4", "value": plat,
                       "raw": _clip(sender or text[:120]), "confidence": "high"})
    else:
        # 邮件没写平台，但课程名对上了已知课程 —— 只做 medium 推断，界面会标出来
        cp = next((f["platform"] for f in fields
                   if f["kind"] == "course" and f.get("platform")), "")
        if cp:
            fields.append({"kind": "platform", "rule": "R4", "value": cp,
                           "raw": _clip(subject or ""), "confidence": "medium",
                           "note": "邮件没写平台，按课程归属推断"})
    for i, f in enumerate(fields[:MAX_FIELDS]):
        f["id"] = "f%02d" % i
        f["state"] = "pending"
        f.setdefault("note", "")
        f.setdefault("precision", "")
        f.setdefault("course_id", "")
        f.setdefault("platform", "")
        f.setdefault("where", "")

    miss = []
    if not any(f["kind"] == "course" for f in fields):
        miss.append("没认出课程名")
    if not any(f["kind"] == "score" for f in fields):
        miss.append("没找到成绩")
    if not any(f["kind"] == "due" for f in fields):
        miss.append("没找到截止时间")
    return {
        "ok": True, "kind": kind, "subject": subject, "from": sender, "date": date_s,
        "chars": len(raw), "fields": fields[:MAX_FIELDS], "missing": miss,
        "platform_guess": plat,
        "msg": ("认出 %d 条；%s" % (len(fields), "、".join(miss) if miss else "三类字段都有"))
        if fields else "这封邮件里没找到课程名、成绩或截止时间",
    }


# ---------------------------------------------------------------- 存取
def store_path(path=None):
    if path:
        return path
    import sysplat
    return os.path.join(sysplat.app_dir(), "mail_items.json")


def load(path=None):
    try:
        with open(store_path(path), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("mails"), list):
            return d
    except (OSError, ValueError):
        pass
    return {"mails": [], "updated_at": ""}


def save(d, path=None):
    p = store_path(path)
    tmp = p + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    import sysplat
    sysplat.replace_retry(tmp, p)
    return d


def add(parsed, path=None):
    """收一封解析结果。同主题+发件人+日期去重，重复导入不叠加。"""
    d = load(path)
    key = "|".join([str(parsed.get("subject") or ""), str(parsed.get("from") or ""),
                    str(parsed.get("date") or ""),
                    hashlib.sha1(str(parsed.get("raw_text") or "").encode("utf-8")).hexdigest()[:8]])
    mid = "m" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    if any(m.get("id") == mid for m in d["mails"]):
        return {"ok": True, "duplicate": True, "id": mid, "msg": "这封邮件已经导入过，没重复加"}
    if len(d["mails"]) >= MAX_MAILS:
        return {"ok": False, "msg": "邮件存满了（%d 封），先清掉旧的再导" % MAX_MAILS}
    rec = {"id": mid, "subject": parsed.get("subject") or "",
           "from": parsed.get("from") or "", "date": parsed.get("date") or "",
           "at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "chars": parsed.get("chars") or 0,
           "missing": parsed.get("missing") or [],
           "fields": parsed.get("fields") or []}
    d["mails"].insert(0, rec)
    d["updated_at"] = rec["at"]
    save(d, path)
    return {"ok": True, "duplicate": False, "id": mid,
            "fields": len(rec["fields"]), "msg": parsed.get("msg") or ""}


def set_state(mail_id, field_id, state, path=None):
    """state = confirmed | rejected | pending。确认/拒绝都写回同一份文件。"""
    if state not in ("confirmed", "rejected", "pending"):
        raise ValueError("状态只能是 confirmed / rejected / pending")
    d = load(path)
    for m in d["mails"]:
        if m.get("id") != mail_id:
            continue
        for f in m.get("fields") or []:
            if f.get("id") == field_id:
                f["state"] = state
                f["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                save(d, path)
                return {"ok": True, "msg": "已标记为%s" %
                        {"confirmed": "采信", "rejected": "忽略", "pending": "待确认"}[state]}
    return {"ok": False, "msg": "没找到这条候选"}


def drop(mail_id, path=None):
    d = load(path)
    n = len(d["mails"])
    d["mails"] = [m for m in d["mails"] if m.get("id") != mail_id]
    if len(d["mails"]) == n:
        return {"ok": False, "msg": "没找到这封邮件"}
    d["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save(d, path)
    return {"ok": True, "msg": "已移除这封邮件"}


def confirmed_fields(path=None):
    """给 academic.build() 用：只返回采信过的候选，附带邮件身份信息。"""
    out = []
    for m in load(path).get("mails") or []:
        for f in m.get("fields") or []:
            if f.get("state") == "confirmed":
                x = dict(f)
                x["mail_id"] = m.get("id") or ""
                x["mail_subject"] = m.get("subject") or ""
                x["mail_at"] = m.get("at") or ""
                out.append(x)
    return out


def pending_fields(path=None):
    out = []
    for m in load(path).get("mails") or []:
        for f in m.get("fields") or []:
            if f.get("state") == "pending":
                x = dict(f)
                x["mail_id"] = m.get("id") or ""
                x["mail_subject"] = m.get("subject") or ""
                out.append(x)
    return out


def collect(path=None):
    d = load(path)
    mails = []
    for m in d.get("mails") or []:
        fs = m.get("fields") or []
        mails.append({
            "id": m.get("id"), "subject": m.get("subject"), "from": m.get("from"),
            "date": m.get("date"), "at": m.get("at"), "chars": m.get("chars"),
            "missing": m.get("missing") or [],
            "pending": sum(1 for f in fs if f.get("state") == "pending"),
            "confirmed": sum(1 for f in fs if f.get("state") == "confirmed"),
            "fields": fs,
        })
    return {"ok": True, "mails": mails, "updated_at": d.get("updated_at") or "",
            "rules": RULES, "scope": SCOPE}


SCOPE = {
    "auto_receive": False,
    "input": ["粘贴邮件正文", ".eml 文件", "本地 .eml / .txt 文件"],
    "reason": "智能体邮箱未开通，程序内也没有 IMAP 凭据；接了邮箱后把原文喂给 parse_message 即可",
    "output": "候选先进待确认，采信后才参与汇总，不直接覆盖平台数据",
}


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--rules":
        print(json.dumps({"rules": RULES, "scope": SCOPE}, ensure_ascii=False, indent=2))
        sys.exit(0)
    if len(sys.argv) > 2 and sys.argv[1] == "--file":
        with open(sys.argv[2], "r", encoding="utf-8", errors="replace") as f:
            print(json.dumps(parse_message(f.read()), ensure_ascii=False, indent=2))
        sys.exit(0)
    demo = ("From: 教务通知 <notice@example.edu.cn>\n"
            "Subject: 【计算机网络】作业成绩与提交截止提醒\n"
            "Date: Sun, 15 Nov 2026 10:00:00 +0800\n\n"
            "《计算机网络 (2026秋季-湖工公选课)》课程：计算机网络\n"
            "本次作业成绩：95.5 分。\n"
            "下次作业提交截止时间：2026-12-05 12:00，请按时完成。")
    print(json.dumps(parse_message(demo), ensure_ascii=False, indent=2))
