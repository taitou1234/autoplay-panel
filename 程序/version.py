# -*- coding: utf-8 -*-
"""版本号单一真相源。

改版本只改这里 —— 或者更省事：在项目根目录跑
    python3 bump.py patch "一句话说明改了啥"
它会自动同步 VERSION / index.html / CHANGELOG.md 并打 git tag。

语义化版本（semver）：
    major  大改版、架构变了、旧配置不兼容
    minor  加了新功能，旧用法还能用
    patch  修 bug、调样式、改文案
"""

VERSION = "1.17.12"
BUILD = "20261112"       # 构建日期 YYYYMMDD，bump.py 自动更新
CODENAME = ""            # 可选：给版本起个好记的名字

# 各文件里写死版本的地方，bump.py 会照着这张表改
# (文件, 旧值出现处的正则, 替换模板)
SYNC_TARGETS = [
    ("程序/index.html", r"const VER = '[^']*'", "const VER = '{v}'"),
    # 首屏还没跑到 JS 时显示的兜底版本号，也跟版本一起改，避免先闪一个旧值
    ("程序/index.html", r'(<span class="ver" id="verTag" title="版本">)v[^<]*', r"\1v{v}"),
]


def display():
    """给人看的完整版本串，例：v1.0.0 (20261023)"""
    s = "v" + VERSION
    if CODENAME:
        s += " " + CODENAME
    return s + " (" + BUILD + ")" if BUILD else s


def bump(part):
    """按 major/minor/patch 升一位，返回新版本串。低位归零。"""
    a, b, c = (int(x) for x in VERSION.split("."))
    if part == "major":
        a, b, c = a + 1, 0, 0
    elif part == "minor":
        b, c = b + 1, 0
    else:
        c += 1
    return "%d.%d.%d" % (a, b, c)


if __name__ == "__main__":
    print(display())
