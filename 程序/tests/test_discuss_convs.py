#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每门课一个 DeepSeek 对话：映射文件与切会话逻辑（不需要浏览器）。

这部分最容易错的地方不是“能不能打开网页”，而是：
  · 课程 id 认错 → 两门课串进同一段对话；
  · 映射文件写坏 → 下次启动全部重开新对话；
  · 已保存的地址失效（会话被删）→ 没重定向检查，卡在空白页。
这里用假标签页把“该导航到哪、什么时候不导航”逐条钉死。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import discuss  # noqa: E402

LINES, FAILS = [], 0


def ck(name, ok, detail=None):
    global FAILS
    if not ok:
        FAILS += 1
    LINES.append(("PASS  " if ok else "FAIL  ") + name +
                 ("" if detail is None else "  -> " + json.dumps(detail, ensure_ascii=False)))


class FakeBrowser:
    """一个只有 URL 的假标签页；navigate 改的就是它。"""

    def __init__(self, url):
        self.url = url
        self.nav = []
        self.waited = 0

    def tab(self, port=None, open_if_missing=True):
        return {"id": "fake", "url": self.url,
                "webSocketDebuggerUrl": "ws://fake"}

    def navigate(self, tab, url):
        self.nav.append(url)
        self.url = url

    def ready(self, tab, timeout=30):
        self.waited += 1
        return {"input": True, "count": 0}


def main():
    global FAILS
    td = tempfile.mkdtemp(prefix="discuss-conv-test-")
    old_path = discuss.CONV_PATH
    old_log = discuss.log
    discuss.CONV_PATH = os.path.join(td, "convs.json")
    discuss.log = lambda *a: None
    try:
        # 1. 缺省键 / 正常课程 id
        ck("没课程 id 落到 default", discuss.conv_key("") == "default")
        ck("课程 id 原样作为键", discuss.conv_key(1206288713) == "1206288713")

        # 2. 写 → 读
        rec = discuss.conv_save("1206288713", course="Java", url=(
            "https://chat.deepseek.com/a/chat/s/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            conv_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        ck("保存后能读到", discuss.conv_get("1206288713").get("course") == "Java", rec)
        got = discuss.conv_get("1206288713")
        ck("保存了会话 id", got.get("conv_id") == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

        # 3. 再次保存时 course 留空不能把课程名抹掉（发送后 capture 不传课程名）
        discuss.conv_save("1206288713",
                          url="https://chat.deepseek.com/a/chat/s/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                          conv_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        ck("补写地址不冲掉课程名", discuss.conv_get("1206288713").get("course") == "Java",
           discuss.conv_get("1206288713"))

        # 4. 损坏的映射文件不能把整个流程带崩
        with open(discuss.CONV_PATH, "w", encoding="utf-8") as f:
            f.write("{坏掉的 json")
        ck("映射文件坏了按空处理", discuss.conv_read() == {})
        discuss.conv_save("x", url="u", conv_id="i")
        ck("坏文件之后还能正常重写", discuss.conv_get("x").get("conv_id") == "i")
        # 上面重写把文件清空了，把第 2 步那门课补回来（模拟真实文件里多门课并存）
        discuss.conv_save("1206288713", course="Java", url=(
            "https://chat.deepseek.com/a/chat/s/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            conv_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

        # 5. 当前优课页 → 课程 id（多标签时只认优课）
        discuss._tabs = lambda port: [
            {"url": "https://chat.deepseek.com/a/chat/s/zzz"},
            {"url": "https://www.uooc.net.cn/home/course/1206288713#/discussdetail/com/1"},
        ]
        ck("从优课地址认出课程 id", discuss.current_course_id(9222) == "1206288713")
        discuss._tabs = lambda port: [{"url": "https://www.uooc.net.cn/"}]
        ck("认不出课程 id 时落到 default",
           discuss.current_course_id(9222) == "default")

        # 6. 切会话：已有映射 → 导航到保存的地址，不新建
        b = FakeBrowser("https://chat.deepseek.com/a/chat/s/old-old-old")
        discuss.ds_tab = b.tab
        discuss._ds_navigate = b.navigate
        discuss._ds_wait_ready = b.ready
        r = discuss.ds_conv_switch(9222, "1206288713", "Java")
        ck("换到另一门课时导航到那门课的对话",
           b.nav == ["https://chat.deepseek.com/a/chat/s/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"],
           b.nav)
        ck("已有映射不算新建", r.get("created") is False and r.get("switched") is True, r)

        # 7. 已经在这一段对话里 → 不再导航（避免每问一题都整页重载）
        b.nav.clear()
        r = discuss.ds_conv_switch(9222, "1206288713", "Java")
        ck("已经在该课对话里就不重复导航", b.nav == [], b.nav)
        ck("不重复导航也算切好了", r.get("switched") is False, r)

        # 8. 没映射的课 → 回首页开新对话；当前不在对话页也会导航
        b.url = "https://chat.deepseek.com/a/chat/s/old-old-old"
        b.nav.clear()
        r = discuss.ds_conv_switch(9222, "999999", "新课")
        ck("新课程导航到 DeepSeek 首页", b.nav == ["https://chat.deepseek.com/"], b.nav)
        ck("新课程标记为新建", r.get("created") is True, r)

        # 9. 发送后 capture：URL 里认得出 id 才记账
        b.url = "https://chat.deepseek.com/a/chat/s/ffffffff-1111-2222-3333-444444444444"
        discuss.ds_tab = b.tab
        rec = discuss.ds_conv_capture(9222, "999999", "新课")
        ck("发送后把新会话记到课程名下",
           rec.get("conv_id") == "ffffffff-1111-2222-3333-444444444444", rec)
        b.url = "https://chat.deepseek.com/"
        ck("首页还没生成会话 id 时不乱记",
           discuss.ds_conv_capture(9222, "999999", timeout=0) == {})

        ck("映射文件是合法 JSON", isinstance(
            json.load(open(discuss.CONV_PATH, encoding="utf-8")), dict))
    finally:
        discuss.CONV_PATH = old_path
        discuss.log = old_log

    print("\n".join(LINES))
    print("\n结果：%s" % ("全部通过 (%d)" % len(LINES) if not FAILS
                         else "失败 %d 项" % FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
