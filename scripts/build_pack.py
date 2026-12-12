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
FINAL = os.path.join(OUT_ROOT, "挂机助手-微信版")
# 先构建到临时目录，全部自检通过后再替换正式目录。
# 原来是「一上来就把正式目录移进废纸篓」，之后 REQUIRED / AST 自检失败会 sys.exit(1)，
# 上一次完好的产物就凭空消失了，只能去废纸篓捞（2026-12-11 审查发现）。
DEST = os.path.join(OUT_ROOT, ".building-挂机助手-微信版")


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


TARGET = "win"
if "--mac" in sys.argv or "--platform=mac" in sys.argv:
    # 2026-12-11 用户定：微信分发包**只出 Windows 版**。
    # macOS 走根目录 build_mac.command 出 .app/.dmg，不要再打微信包。
    raise SystemExit("微信分发包只出 Windows 版（2026-12-11 定）。\n"
                     "macOS 请用根目录的 build_mac.command 出 .app / .dmg。")
elif "--platform" in sys.argv:
    _i = sys.argv.index("--platform")
    if _i + 1 < len(sys.argv) and sys.argv[_i + 1].lower() in ("win", "mac"):
        TARGET = sys.argv[_i + 1].lower()
    if TARGET == "mac":
        raise SystemExit("微信分发包只出 Windows 版（2026-12-11 定）。\n"
                         "macOS 请用根目录的 build_mac.command 出 .app / .dmg。")

# 参数校验通过后才动临时目录。注意这里只清 .building-，正式目录 FINAL 要保持原样，
# 直到全部自检通过、文件都写完，才在脚本末尾一次性替换 —— 中途任何 sys.exit(1)
# 都不会影响上一次的可用产物。
if os.path.isdir(DEST):
    to_trash(DEST)
os.makedirs(DEST)

# ---------- 1. 复制白名单文件 ----------
# 这份清单必须和 程序/ 里真实用到的模块对齐：driver.py 顶层 import netnotify，
# serve.py 读 version 拿版本号，缺任何一个，打出来的包双击就没反应
# （2026-10-27 审计：原来少了 netnotify / version / cleanup 三个，包是坏的）。
# 末尾还有一道齐全性自检，缺文件直接报错退出，不会默默生成坏包。
#
# 解压根目录极简三项结构（2026-12-06）：
#   1. 程序/            （所有代码、免安装 Python、更新日志、使用说明与诊断脚本全收在里面）
#   2. 开始刷课.bat / .command
#   3. 结束刷课.bat / .command
if TARGET == "mac":
    ROOT_SCRIPTS = [
        ("一键刷课.command", "开始刷课.command"),
        ("一键退出.command", "结束刷课.command"),
    ]
    PROG_EXTRA_SCRIPTS = []
else:
    ROOT_SCRIPTS = [
        ("一键刷课.bat", "开始刷课.bat"),
        ("一键退出.bat", "结束刷课.bat"),
        # 隐藏黑窗口启动（VBS 调 bat，Run 参数 0 = 窗口不可见）。
        # 原来的 bat 会把 launcher 挂在自己控制台上，关掉窗口就停止刷课；
        # 这个包装不改 bat 一行，只是把窗口藏起来。失败仍可回退双击 开始刷课.bat。
        ("安静启动.vbs", "安静启动.vbs"),
    ]
    PROG_EXTRA_SCRIPTS = ["出问题点这个.bat"]
PROG_EXTRA_ROOT_FILES = ["CHANGELOG.md"]
PROG_FILES = [
    # 运行必需的 .py（driver.py 顶层 import 了 sysplat / netnotify / platforms）
    "launcher.py", "driver.py", "driver_frames.py", "driver_risk.py", "driver_advance.py", "serve.py", "sysplat.py", "cdp.py", "doctor.py",
    "exit.py", "netnotify.py", "version.py", "cleanup.py", "browser_lease.py", "updater.py",
    "feedback.py", "tray.py",
    # 注入脚本与前端（样式和业务脚本拆在 程序/ui/，需一并打包）
    "inject.js", "inject_chx.js", "inject_ykt.js", "index.html",
    # 答题助手（serve.py 里 _quiz_js() 读它）+ 讨论自动回复（discuss.py 读两份）
    "quiz_core.js", "discuss.py", "discuss_core.js", "discuss_ds.js",
    # 成绩解析 / 按课算差额（serve 的 /discuss/grades 和 discuss.py 的
    # --to-full 都 `import grades`，漏了打包版点「只读成绩」「刷到满」直接崩）
    "grades.py", "grades_stat.py",
    # 作业板块：serve 的 /hw/list、/hw/refresh、/hw/deadlines 全部 `import hw`。
    # 漏了不会启动崩（延迟导入），但点开「作业」板块直接 500，最难发现的那种坏包
    "hw.py", "yuketang_sync.py",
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
]
# ui/ 存放前端静态样式与脚本（index.html 通过 /ui/*.css 与 /ui/*.js 引入）
PROG_DIRS = ["platforms", "fonts", "ui", "assets"]
# 打包后必须存在的文件，少一个就中止
REQUIRED = PROG_FILES + [
    "platforms/__init__.py", "platforms/base.py",
    "platforms/uooc.py", "platforms/chaoxing.py", "platforms/yuketang.py",
    "ui/app.css", "ui/debug_overlay.js", "ui/core.js",
    "ui/quiz.js", "ui/discuss.js", "ui/grades.js",
    "ui/hw.js", "ui/overview.js", "ui/boot.js",
]

for src_name, dst_name in ROOT_SCRIPTS:
    dst_script = os.path.join(DEST, dst_name)
    shutil.copy2(os.path.join(SRC, "scripts", src_name), dst_script)
    if dst_name.endswith(".command"):
        os.chmod(dst_script, 0o755)

prog_dst = os.path.join(DEST, "程序")
os.makedirs(prog_dst)
for f in PROG_EXTRA_SCRIPTS:
    shutil.copy2(os.path.join(SRC, "scripts", f), os.path.join(prog_dst, f))
for f in PROG_EXTRA_ROOT_FILES:
    shutil.copy2(os.path.join(SRC, f), os.path.join(prog_dst, f))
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

# ---------- 1.1 带上 Windows 免安装 Python（收进 程序/python/ 保持根目录只有 3 项） ----------
# 对方电脑没装 Python 也要能双击就用，所以把免安装运行时放进 程序/python/。
# 开始刷课.bat 里会优先找 "%ROOT%程序\python\python.exe"。
py_src = os.path.join(SRC, "python")
py_dst = os.path.join(prog_dst, "python")
if TARGET == "win" and os.path.isdir(py_src):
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
    print("  已带上免安装 Python（收进 程序/python/）:", n_py, "个文件")

# 产物不夹带开发文档目录（用户看根目录 使用说明.txt 即可）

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

# Windows 版自带 Python 必须在，否则对方没装 Python 就打不开
if TARGET == "win" and not os.path.isfile(os.path.join(py_dst, "python.exe")):
    print("打包中止：没带上 程序/python/python.exe，对方电脑没装 Python 时会打不开。")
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
      双击  开始刷课.bat          （什么都不用装，包里自带 Python）
      不想看到黑色窗口就双击      安静启动.vbs
      （效果一样，窗口完全隐藏；万一没起来会弹提示，那时改双击 开始刷课.bat 看详细原因）

  Mac 用户：
      双击  开始刷课.command        （第一次若提示"无法打开"，右键 -> 打开）

  出问题点这个.bat   -> Windows 出毛病时双击，会生成一个 诊断_xxx.txt，发给我
  使用说明.txt       -> 就是你正在看的这个
  「程序」文件夹     -> 干活的代码，平时不用打开，更不要挪动里面任何文件的位置
  「python」文件夹   -> Windows 用的免安装 Python，删了就打不开了，别动它

  两条规矩：
  1. 「程序」「python」文件夹里的东西别挪、别删；
  2. 换电脑：整个文件夹一起搬，放哪都行（Windows 别放 C:\\Program Files）。

二、准备（只做一次）

  Windows：什么都不用装。包里有 python 文件夹，双击 开始刷课.bat 就能用。
           （万一你把它删了，也可以自己装 Python 3.9+，安装第一屏勾
             "Add python.exe to PATH"）
  Mac：一般自带 python3，缺了脚本会提示。
  浏览器：Microsoft Edge（Windows 10/11 自带；没有就去微软官网下）

三、启动

  启动后会自动做三件事：
  - 起本地看板 http://127.0.0.1:8787/ （并开一个独立配置的 Edge 窗口打开它）
  - 在看板上点选「优课」或「学习通」后，自动打开对应页面并拉起驱动
  - 以后想换平台直接在看板顶部点切换，不用重启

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
    PowerShell，执行 .\\开始刷课.bat，报错会留在窗口里
  - 提示"调试端口没起来"：先关掉所有 Edge 再试
  - 面板显示已连接但一直无视频：你还停在课程目录页，要点进具体小节
  - 视频画面不动、进度卡在同一个数字：多半是刷课那个浏览器窗口自己卡了
    （它的视频解码坏了，跟账号和课程都没关系）。关掉那个 Edge 窗口，
    重新双击 开始刷课.bat 就好；看板也会弹提示提醒你。
  - 笔记本合盖会睡眠导致视频停：别合盖，插电更稳
  - 重复双击没关系，脚本自己判断是否已在运行

七、重要

  这个程序只能在电脑上跑（Windows / Mac），不能在微信里运行。
  微信只能用来"发"这个压缩包 —— 对方电脑上解压后双击用。
"""

with open(os.path.join(prog_dst, "使用说明.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh:
    fh.write(README)

top_items = sorted(os.listdir(DEST))
print("目录已生成:", DEST)
print("根目录内容（共 %d 项）:" % len(top_items), top_items)

# ---------- 说明文档与包根文件名对账 ----------
# 曾经出现过：使用说明里写「双击 一键刷课.bat」，而包里实际叫「开始刷课.bat」
# （ROOT_SCRIPTS 会重命名），用户照着说明根本找不到那个文件。
# 这里把 README 里提到的启动脚本名和包根实际文件比一遍，对不上就中止。
import re as _re
# 注意剥掉路径前缀（说明里可能写 .\开始刷课.bat），并按当前平台只校验该平台的脚本：
# 同一份 README 同时讲 Windows 和 Mac，Windows 包里当然不会有 .command。
_mentioned = set()
for _raw in _re.findall(r"[^\s'\"（）()，,。:：、「」]+\.(?:bat|command|vbs)", README):
    _mentioned.add(_raw.replace("\\", "/").rsplit("/", 1)[-1])
_want_ext = ".command" if TARGET == "mac" else (".bat", ".vbs")
# 这几个只存在于 程序/ 子目录，不该出现在包根
_in_sub = lambda n: n.startswith("出问题点这个")
_missing_in_pkg = sorted(n for n in _mentioned
                         if n.endswith(_want_ext) and n not in top_items and not _in_sub(n))
if _missing_in_pkg:
    print("打包中止：使用说明里提到的启动文件名在包根不存在：%s" % _missing_in_pkg)
    print("      包根实际有：%s" % top_items)
    print("      要么改说明文字，要么改 ROOT_SCRIPTS 的映射名，两边必须一致。")
    sys.exit(1)
print("说明文档文件名对账通过（提到 %d 个脚本名，全部存在）" % len(_mentioned))

# ---------- 全部检查通过，才把临时目录替换成型 ----------
if os.path.isdir(FINAL):
    to_trash(FINAL)
os.replace(DEST, FINAL)
print("发布目录已就绪:", FINAL)
