#!/usr/bin/env python3
"""平台适配器基类。

driver.py 只依赖这里的接口，具体平台差异（选择器 / 页面 JS / 平台名 / 倍速）全部下沉到子类。
所有 *JS 属性都是一段可在页面里直接 Runtime.evaluate 的表达式。
"""
import re

_INJECT_TEXT_CACHE = {}   # inject 文件 mtime 缓存（P2-9）


class Adapter:
    # --- 基础信息 ---------------------------------------------------------
    name = "未知"
    keyword = ""                 # 用于在 CDP target 里认页面的关键字
    url_hints = ()               # 命中即认为属于本平台
    prefer_hints = ()            # 同平台多标签时优先挑 URL 含这些词的
    brush_re = ""                # 命中=这个标签页是“能刷的课页”；空串=全部可刷。
                                 # 个人空间/平台首页这类页不应算进“要刷哪页”的候选
    guard = "__AP_READY"         # 注入标记变量名
    rate = 2.0                   # 目标倍速
    needs_iframe = False         # 视频是否在 iframe 里（需要跨 context 求值）
    inject_file = None           # 页面内常驻脚本文件名
    quiz_re = r"测验|作业|考试|测试"
    reading_re = ""              # 阅读类任务（如“拓展阅读”）：无视频但可挂时长，driver 会等待完成；空串=不处理
    doc_step_sec = 12            # 文档/PPT 每次推进间隔秒数（学习通默认 12 秒，雨课堂 PPT 可设为 3 秒）
    # 同一页挂多个媒体任务点时，是否由 driver 逐个按住/放开（学习通需要，优课不需要）
    MULTI_MEDIA_HOLD = False
    # 平台以文档/PPT 为主（页面没有 <video> 是常态）。driver 的「长时间无视频」兜底
    # 对这类平台只会误报失败、整页重载甚至自动暂停（2026-12-11 雨课堂现场），
    # 设成 True 后那段兜底改成「安静地找下一份课件」。
    doc_first = False
    # 文档平台专用：目录里挑不出下一份时，用这段 JS（异步，可 awaitPromise）直接
    # 问平台接口要「下一份未完成课件」的地址，返回 URL 字符串或 "__ALL_DONE__"。
    # 空串 = 不用这个能力，行为与原来完全一致（超星/优课都不设）。
    doc_next_js = ""


    # --- 页面 JS（子类必须实现）------------------------------------------
    STATUS_JS = "null"
    # 本节任务点清单（可选）：返回 JSON 数组，driver 用来识别视频/音频/文档/作业等
    TASK_POINTS_JS = "null"
    # 视频模块自己报的加载/转码错误（可选）：返回 {code, text} 或 null
    VIDEO_ERROR_JS = "null"
    # 重载当前视频 iframe（可选）：返回非空表示已尝试
    VIDEO_RELOAD_JS = "null"
    QUIZ_STATUS_JS = "null"
    LOGIN_JS = "false"
    PROGRESS_JS = "null"
    MEMORY_JS = "null"
    NEXT_JS = "null"
    CLICK_VIDEO_JS = "null"
    CLICK_FIRST_SECTION_JS = "null"
    SCROLL_PDF_JS = "1"          # 阅读任务滚到底的脚本（子类实现）
    # 页面里有没有「课程目录/任务列表」：driver 用它区分「真课程页」和「门户/登录页」。
    # 以前 driver 里写死学习通选择器，雨课堂目录页会被误判成「页面上没有课程目录」
    # 然后原地等人工（2026-12-11 修）。
    CATALOG_JS = ("document.querySelectorAll('.posCatalog_select, .chapter_item, .timeline h3').length")
    PROMPT_JS = "null"
    RESUME_JS = "null"
    SPEED_JS = "null"
    QUIZ_JS = "null"
    # 风控/异常拦截探测：返回 null = 正常，返回 {kind, code, text} = 被平台拦住了。
    # driver 每轮最先查这个，命中就整轮不做任何操作（详见 driver.check_alert）。
    ALERT_JS = "null"

    MUTE_JS = "var v=document.querySelector('video'); if(v){v.muted=true;}"
    # 直接起播：iframe 平台（学习通）靠不住坐标点击 —— RESUME_JS 给的是 frame 内坐标，
    # 而 Input.dispatchMouseEvent 吃的是顶层视口坐标，中间隔着两三层 iframe 必然打偏。
    # 起播时顺手把"用户手动暂停"的标记清掉：页面里那个 800ms 自动续播脚本认这两个标记，
    # 标记一旦残留（比如暂停过一次之后驱动重启了、没人再点继续），页面自己的续播就
    # 永久失灵，只能靠驱动每 3 秒救一次 —— 表现成"老是卡在暂停"（2026-10-25 修）。
    PLAY_JS = ("(function(){var v=document.querySelector('video'); if(!v) return 'novideo';"
               "try{window.__CX_HOLD=false;window.__UOOC_PAUSED=false;}catch(e){}"
               "try{v.removeAttribute('data-cx-hold');}catch(e){}"
               "try{v.muted=true;v.play();}catch(e){return 'err:'+e.message;}"
               "return v.paused?'still-paused':'playing';})()")
    RATE_JS = "var v=document.querySelector('video'); if(v){v.playbackRate=%s;}"
    PAUSE_JS = "var v=document.querySelector('video'); if(v){try{v.pause();}catch(e){}}"
    UNPAUSE_JS = "var v=document.querySelector('video'); if(v){try{v.play();}catch(e){}}"
    CLEAR_OVERLAY_JS = "1"

    # --- 匹配 -------------------------------------------------------------
    @classmethod
    def match(cls, url):
        u = (url or "").lower()
        if not u:
            return False
        return any(h in u for h in cls.url_hints)

    @classmethod
    def is_brush(cls, url):
        """这个标签页是不是“能刷的课页”（面板“要刷哪页”只列这种）。"""
        r = getattr(cls, "brush_re", "")
        if not r:
            return True
        try:
            return bool(re.search(r, (url or "")))
        except Exception:
            return True

    @classmethod
    def tab_sig(cls, url):
        """这个标签页属于哪门课（courseId 之类的课号），认不出回空串。"""
        return ""

    @classmethod
    def rate_js(cls, rate=None):
        r = cls.rate if rate is None else rate
        return cls.RATE_JS % ("%g" % r)

    @classmethod
    def inject_text(cls, here):
        import os
        if not cls.inject_file:
            return "1"
        p = os.path.join(here, cls.inject_file)
        try:
            st0 = os.stat(p)
            key = (p, st0.st_mtime_ns, st0.st_size)
        except OSError:
            return "1"
        # attach/切标签都会调这里：按 mtime 缓存，别每次重读磁盘（P2-9）
        hit = _INJECT_TEXT_CACHE.get(cls.inject_file)
        if hit and hit[0] == key:
            return hit[1]
        try:
            with open(p, "r", encoding="utf-8") as f:
                s = f.read()
        except Exception:
            return "1"
        _INJECT_TEXT_CACHE[cls.inject_file] = (key, s)
        return s
