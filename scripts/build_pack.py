#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把挂机助手整理成可微信分发的干净文件夹 + zip。只读源目录，不改原文件。"""
import ast
import os
import shutil
import sys
import time

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_ROOT = os.path.join(SRC, "dist")
os.makedirs(OUT_ROOT, exist_ok=True)
DEST = os.path.join(OUT_ROOT, "挂机助手-微信版")
ZIP_PATH = os.path.join(OUT_ROOT, "挂机助手-微信版.zip")


def to_trash(p):
    """不硬删：挪进废纸篓，删错了还能捞回来（用户 2026-10-15 定的规矩）。"""
    for trash in (os.path.join(os.path.expanduser("~"), ".Trash"),
                  os.path.join(os.path.expanduser("~"), ".local", "share", "Trash", "files")):
        if os.path.isdir(trash):
            dst = os.path.join(trash, os.path.basename(p))
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(trash, "%s-%d" % (os.path.basename(p), n))
                n += 1
            shutil.move(p, dst)
            print("  旧目录已移到废纸篓:", dst)
            return
    # 没有废纸篓就原地改名留档，绝不直接删
    bak = "%s.old-%s" % (p, time.strftime("%Y%m%d-%H%M%S"))
    shutil.move(p, bak)
    print("  旧目录已改名留档:", bak)


if os.path.isdir(DEST):
    to_trash(DEST)
os.makedirs(DEST)

# ---------- 1. 复制白名单文件 ----------
# 这份清单必须和 程序/ 里真实用到的模块对齐：driver.py 顶层 import netnotify，
# serve.py 读 version 拿版本号，缺任何一个，打出来的包双击就没反应
# （2026-10-27 审计：原来少了 netnotify / version / cleanup 三个，包是坏的）。
# 末尾还有一道齐全性自检，缺文件直接报错退出，不会默默生成坏包。
ROOT_FILES = ["一键刷课.command", "一键刷课.bat", "一键退出.command", "一键退出.bat",
              "出问题点这个.bat", "CHANGELOG.md"]
PROG_FILES = [
    # 运行必需的 .py（driver.py 顶层 import 了 sysplat / netnotify / platforms）
    "launcher.py", "driver.py", "serve.py", "sysplat.py", "cdp.py", "doctor.py",
    "exit.py", "netnotify.py", "version.py", "cleanup.py", "browser_lease.py", "updater.py",
    # 注入脚本与前端（样式和业务脚本拆在 程序/ui/，需一并打包）
    "inject.js", "inject_chx.js", "index.html",
    # 答题助手（serve.py 里 _quiz_js() 读它）+ 讨论自动回复（discuss.py 读两份）
    "quiz_core.js", "discuss.py", "discuss_core.js", "discuss_ds.js",
    # 成绩解析 / 按课算差额（serve 的 /discuss/grades 和 discuss.py 的
    # --to-full 都 `import grades`，漏了打包版点「只读成绩」「刷到满」直接崩）
    "grades.py", "grades_stat.py",
    # 作业板块：serve 的 /hw/list、/hw/refresh、/hw/deadlines 全部 `import hw`。
    # 漏了不会启动崩（延迟导入），但点开「作业」板块直接 500，最难发现的那种坏包
    "hw.py",
    # 课程总览（2026-11-15）：serve 的 /academic/* 三个模块全是延迟导入。
    # 漏了启动不报错，一点「课程总览」/「导入邮件」就 500 —— 和 hw.py 同一种坏法
    "academic.py", "mailparse.py", "platform_info.py",
    # 综合讨论自动发表 + 进度追踪（serve.py 的 /discuss/state、/discuss/progress
    # 和 mode=cycle 都 import 它，漏了打包版点「开始自动发表」直接崩）
    "discuss_cycle.py",
    # 定向精准讨论（serve 的 /discuss/topics 与 mode=targeted 延迟 import 它，
    # 漏了打包版点「拉取话题 / 定向执行」直接崩）
    "discuss_targeted.py",
    # 双实例（命令行可选功能，双击流程不走它；带上是为了包和仓库一致）
    "multi.py",
    # 初始数据
    "course_names.json",
]
# ui/ 存放前端静态样式与脚本（index.html 通过 /ui/*.css 与 /ui/*.js 引入）
PROG_DIRS = ["platforms", "fonts", "ui"]
# 打包后必须存在的文件，少一个就中止
REQUIRED = PROG_FILES + [
    "platforms/__init__.py", "platforms/base.py",
    "platforms/uooc.py", "platforms/chaoxing.py",
    "ui/app.css", "ui/debug_overlay.js", "ui/core.js",
    "ui/quiz.js", "ui/discuss.js", "ui/grades.js",
    "ui/hw.js", "ui/overview.js", "ui/boot.js",
]

for f in ROOT_FILES:
    shutil.copy2(os.path.join(SRC, f), os.path.join(DEST, f))

prog_dst = os.path.join(DEST, "程序")
os.makedirs(prog_dst)
for f in PROG_FILES:
    shutil.copy2(os.path.join(SRC, "程序", f), os.path.join(prog_dst, f))

SKIP = {".DS_Store", "__pycache__", ".git"}
for d in PROG_DIRS:
    src_d = os.path.join(SRC, "程序", d)
    dst_d = os.path.join(prog_dst, d)
    for root, dirs, files in os.walk(src_d):
        dirs[:] = [x for x in dirs if x not in SKIP]
        rel = os.path.relpath(root, src_d)
        target = dst_d if rel == "." else os.path.join(dst_d, rel)
        os.makedirs(target, exist_ok=True)
        for f in files:
            if f in SKIP or f.endswith(".pyc"):
                continue
            shutil.copy2(os.path.join(root, f), os.path.join(target, f))

# ---------- 1.1 带上 Windows 免安装 Python ----------
# 对方电脑没装 Python 也要能双击就用，所以把 程序 同级的那份运行时整个带上。
# 一键刷课.bat 里是这么找的：if exist "%~dp0python\python.exe" -> 优先用它。
# 2026-10-27 之前包里没带，跟使用说明写的"自带 Python"对不上，对方会卡在找 Python 那一步。
py_src = os.path.join(SRC, "python")
py_dst = os.path.join(DEST, "python")
if os.path.isdir(py_src):
    n_py = 0
    for root, dirs, files in os.walk(py_src):
        dirs[:] = [x for x in dirs if x not in SKIP]
        rel = os.path.relpath(root, py_src)
        target = py_dst if rel == "." else os.path.join(py_dst, rel)
        os.makedirs(target, exist_ok=True)
        for f in files:
            if f in SKIP or f.endswith(".pyc"):
                continue
            shutil.copy2(os.path.join(root, f), os.path.join(target, f))
            n_py += 1
    print("  已带上免安装 Python:", n_py, "个文件")

# 文档里只带 Windows 说明
doc_dst = os.path.join(DEST, "文档")
os.makedirs(doc_dst)
shutil.copy2(os.path.join(SRC, "文档", "README-Windows.md"),
             os.path.join(doc_dst, "README-Windows.md"))

# ---------- 1.5 齐全性自检：缺文件就当场中止 ----------
_missing = [r for r in REQUIRED
            if not os.path.isfile(os.path.join(prog_dst, r))]
if _missing:
    print("打包中止：程序目录缺 %d 个必需文件，这样的包发出去双击没反应。" % len(_missing))
    for m in _missing:
        print("  缺:", m)
    sys.exit(1)

# AST 全量依赖自检：递归扫描包内所有 .py 的顶层与函数内延迟 import
# （含 import X / from X import Y / _amod("X") / importlib.import_module("X")），
# 只要源目录 程序/ 里存在该本地模块而包里缺了，立刻中止，杜绝「启动不报错、点了才 500」的坏包。
_src_prog = os.path.join(SRC, "程序")
_src_local = set()
for _name in os.listdir(_src_prog):
    _p = os.path.join(_src_prog, _name)
    if _name.endswith(".py") and os.path.isfile(_p):
        _src_local.add(_name[:-3])
    elif os.path.isdir(_p) and os.path.isfile(os.path.join(_p, "__init__.py")):
        _src_local.add(_name)

_missing_deps = []
for _root, _dirs, _files in os.walk(prog_dst):
    for _fn in sorted(_files):
        if not _fn.endswith(".py"):
            continue
        _fp = os.path.join(_root, _fn)
        _rel = os.path.relpath(_fp, prog_dst)
        with open(_fp, encoding="utf-8") as _fh:
            _tree = ast.parse(_fh.read(), filename=_rel)
        for _node in ast.walk(_tree):
            _mods = []
            if isinstance(_node, ast.Import):
                _mods = [a.name.split(".", 1)[0] for a in _node.names]
            elif isinstance(_node, ast.ImportFrom) and _node.level == 0 and _node.module:
                _mods = [_node.module.split(".", 1)[0]]
            elif isinstance(_node, ast.Call) and _node.args:
                _fn_name = ""
                if isinstance(_node.func, ast.Name):
                    _fn_name = _node.func.id
                elif isinstance(_node.func, ast.Attribute):
                    _fn_name = _node.func.attr
                if _fn_name in ("import_module", "_amod"):
                    _a0 = _node.args[0]
                    if isinstance(_a0, ast.Constant) and isinstance(_a0.value, str):
                        _mods = [_a0.value.split(".", 1)[0]]
            for _m in _mods:
                if _m not in _src_local:
                    continue
                _has_file = os.path.isfile(os.path.join(prog_dst, _m + ".py"))
                _has_pkg = os.path.isfile(os.path.join(prog_dst, _m, "__init__.py"))
                if not (_has_file or _has_pkg):
                    _missing_deps.append((_rel, getattr(_node, "lineno", 0), _m))

if _missing_deps:
    print("打包中止：AST 依赖自检发现 %d 处本地模块漏进白名单：" % len(_missing_deps))
    for _rel, _ln, _m in sorted(set(_missing_deps)):
        print("  %s:%d -> 缺 %s.py" % (_rel, _ln, _m))
    sys.exit(1)

# 自带 Python 必须在，否则对方没装 Python 就打不开
if not os.path.isfile(os.path.join(py_dst, "python.exe")):
    print("打包中止：没带上 python/python.exe，对方电脑没装 Python 时会打不开。")
    print("  源目录缺:", py_src)
    sys.exit(1)

# ---------- 2. 启动脚本直接用真身那两份 ----------
# 以前在脚本里内置了一份简化 bat，跟 真身/一键刷课.bat 越改越不一样
# （真身那份会优先用自带 Python，内置那份不会）—— 直接复制，保证两边行为一致。
# 两份 bat 都是 UTF-8 + chcp 65001，原样复制即可，不要再转 GBK。

# ---------- 3. 使用说明 ----------
README = """挂机助手 · 使用说明
==================================================

一、这个文件夹怎么用

  Windows 用户：
      双击  一键刷课.bat          （什么都不用装，包里自带 Python）

  Mac 用户：
      双击  一键刷课.command        （第一次若提示"无法打开"，右键 -> 打开）

  出问题点这个.bat   -> Windows 出毛病时双击，会生成一个 诊断_xxx.txt，发给我
  使用说明.txt       -> 就是你正在看的这个
  「程序」文件夹     -> 干活的代码，平时不用打开，更不要挪动里面任何文件的位置
  「python」文件夹   -> Windows 用的免安装 Python，删了就打不开了，别动它
  「文档」文件夹     -> 更详细的技术说明，想深究再看

  两条规矩：
  1. 「程序」「python」文件夹里的东西别挪、别删；
  2. 换电脑：整个文件夹一起搬，放哪都行（Windows 别放 C:\\Program Files）。

二、准备（只做一次）

  Windows：什么都不用装。包里有 python 文件夹，双击 一键刷课.bat 就能用。
           （万一你把它删了，也可以自己装 Python 3.9+，安装第一屏勾
             "Add python.exe to PATH"）
  Mac：一般自带 python3，缺了脚本会提示。
  浏览器：Microsoft Edge（Windows 10/11 自带；没有就去微软官网下）

三、启动

  启动后会自动做四件事：
  - 开一个独立配置的 Edge 窗口（调试端口 9222，跟你平时用的 Edge 互不影响）
  - 在里面把「优课」和「学习通」两个页面都开好
  - 起本地看板 http://127.0.0.1:8787/ （自动打开）
  - 后台自动起驱动，不用管

四、刷课

  1. 在刚弹出来的那个 Edge 窗口里登录（两家都登一次，之后会记住）
  2. 进到具体某一节课的播放页（不是课程目录页）
  3. 看板上点「开始刷课」
  4. 面板会显示平台、当前小节、进度、日志

  看板左上那个词是「实测」出来的，不是猜的：
      播放中     = 视频时间轴真的在往前走（这时候才会显示倍速）
      视频加载中 = 视频还没拿到，正在等
      画面卡住   = 显示在播但时间不走（浏览器媒体管线卡了）
      视频被暂停 = 真的被暂停了
      没有视频   = 这一节没有视频（测验/作业/阅读）

  换平台：
      看板最上面那一行「平台」—— 点「优课」或「学习通」就切过去了。
      不用重启、不用关窗口、不用敲命令。切开之后如果你那家还没进播放页，
      切到对应标签页点进某一节就行，驱动会自己接管。
      两家标签页都开着；哪个没开，驱动会自己补开一个首页。

五、出问题

  Windows：双击「出问题点这个.bat」，会生成 诊断_日期_时间.txt，把它发给我。
  Mac：终端里依次执行，把输出截图：
        cd 程序
        python3 doctor.py
        tail -80 driver.log

六、常见坑

  - 双击后黑窗口一闪就没：先看这个文件夹里有没有多出一个「启动日志.txt」，
    打开它最后几行写着卡在哪一步。九成是下面两种：
      ① 在压缩软件里直接双击的 —— 必须先把压缩包「全部解压」到桌面再双击；
      ② 被杀毒软件删了文件 —— 去杀毒软件的隔离区恢复 python 文件夹。
  - 窗口一闪就没（想看完整报错）：在该文件夹按住 Shift 右键 -> 在此处打开
    PowerShell，执行 .\\一键刷课.bat，报错会留在窗口里
  - 提示"调试端口没起来"：先关掉所有 Edge 再试
  - 面板显示已连接但一直无视频：你还停在课程目录页，要点进具体小节
  - 视频画面不动、进度卡在同一个数字：多半是刷课那个浏览器窗口自己卡了
    （它的视频解码坏了，跟账号和课程都没关系）。关掉那个 Edge 窗口，
    重新双击一键刷课就好；看板也会弹提示提醒你。
  - 笔记本合盖会睡眠导致视频停：别合盖，插电更稳
  - 重复双击没关系，脚本自己判断是否已在运行

七、重要

  这个程序只能在电脑上跑（Windows / Mac），不能在微信里运行。
  微信只能用来"发"这个压缩包 —— 对方电脑上解压后双击用。
"""

with open(os.path.join(DEST, "使用说明.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh:
    fh.write(README)

print("目录已生成:", DEST)
for r, d, fs in os.walk(DEST):
    for f in fs:
        p = os.path.join(r, f)
        print("  %8d  %s" % (os.path.getsize(p), os.path.relpath(p, DEST)))
