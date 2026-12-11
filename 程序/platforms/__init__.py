#!/usr/bin/env python3
"""平台适配器注册表。driver.py 只从 get_adapter() 拿实例。

**判定顺序：页面 URL 优先，启动参数只做兜底。**

早前版本是 name 优先，而 launcher 会把 AUTOPLAY_PLATFORM=uooc 写进环境变量传给
驱动子进程 —— 结果不管你打开哪个平台，get_adapter() 永远返回优课，看板上也切不动。
现在只要当前标签页的 URL 命中某平台就刷那家，env 只在 URL 认不出来时才生效。
"""
import os

from .uooc import UoocAdapter
from .chaoxing import ChaoxingAdapter
from .yuketang import YuketangAdapter

ADAPTERS = (UoocAdapter, ChaoxingAdapter, YuketangAdapter)
# key -> 适配器。key 是我们自己用的短名，其余中文/别名都指同一家。
BY_NAME = {"uooc": UoocAdapter, "优课": UoocAdapter, "uooc.net.cn": UoocAdapter,
           "chaoxing": ChaoxingAdapter, "xuexitong": ChaoxingAdapter,
           "学习通": ChaoxingAdapter, "超星": ChaoxingAdapter, "chaoxing.com": ChaoxingAdapter,
           "yuketang": YuketangAdapter, "雨课堂": YuketangAdapter,
           "yuketang.cn": YuketangAdapter, "yuketang.com": YuketangAdapter}
KEYS = {"uooc": UoocAdapter, "chaoxing": ChaoxingAdapter, "yuketang": YuketangAdapter}


def all_adapters():
    return list(ADAPTERS)


def key_of(adp):
    """适配器（实例或类）-> 短名（uooc / chaoxing）。"""
    if adp is None:
        return ""
    cls = adp if isinstance(adp, type) else type(adp)
    for k, c in KEYS.items():
        if cls is c:
            return k
    return ""


def get_by_key(key):
    cls = KEYS.get(str(key or "").lower()) or BY_NAME.get(str(key or "")) \
        or BY_NAME.get(str(key or "").lower())
    return cls() if cls else None


def get_adapter(url=None, name=None):
    """按 URL 或名字选适配器；都不命中时返回 None。

    URL 认不出来就返回 None（宁可让调用方提示"认不出这个站"，也不能拿优课的
    选择器去刷别的站）。只有 url 为空时才用 name / 环境变量兜底。
    """
    if url:
        for a in ADAPTERS:
            try:
                if a.match(url):
                    return a()
            except Exception:
                continue
        return None
    name = name or os.environ.get("AUTOPLAY_PLATFORM")
    if name:
        a = BY_NAME.get(str(name).lower()) or BY_NAME.get(str(name))
        if a:
            return a()
    return None


def detect(url):
    """URL -> 平台短名；认不出来返回空串。"""
    return key_of(get_adapter(url))


def describe():
    return [{"key": key_of(a), "name": a.name, "keyword": a.keyword, "rate": a.rate,
             "iframe": a.needs_iframe, "hints": list(a.url_hints)} for a in ADAPTERS]
