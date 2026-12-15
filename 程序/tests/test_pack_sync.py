#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包白名单 / 门禁清单 一致性检查（不打包，秒级）。

AGENTS.md 红线 3 要求：程序/ 下新增任何 .py / .js / 静态资源时，必须同步 3 处白名单：
  · scripts/build_pack.py（PROG_FILES / PROG_DIRS / REQUIRED）
  · 程序/uooc_win.spec（datas / hiddenimports）
  · 程序/uooc_mac.spec（datas / hiddenimports）
但只要靠人记，就会漏（本测试写完当天就查出 launcher 不在两份 spec 的
hiddenimports 里 —— serve.py 里是延迟 import，打包版点开浏览器标签检查才炸）。
本测试用 AST 扫描程序/ 里所有本地 import（含函数内延迟 import / import_module /
_amod），对上 3 处白名单，漏一个就失败。

用法：python3 程序/tests/test_pack_sync.py
"""
import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROG = os.path.dirname(HERE)
ROOT = os.path.dirname(PROG)
sys.path.insert(0, PROG)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name,
                        ("  -> " + str(detail)) if detail else ""))


def _local_modules():
    """程序/ 下所有可作为本地模块被 import 的一级名字集合。"""
    mods = set()
    for fn in os.listdir(PROG):
        if fn.endswith(".py") and os.path.isfile(os.path.join(PROG, fn)):
            mods.add(fn[:-3])
    plat = os.path.join(PROG, "platforms")
    if os.path.isfile(os.path.join(plat, "__init__.py")):
        mods.add("platforms")
    return mods


def _runtime_py_files():
    files = []
    for fn in sorted(os.listdir(PROG)):
        p = os.path.join(PROG, fn)
        if fn.endswith(".py") and os.path.isfile(p):
            files.append(p)
    plat = os.path.join(PROG, "platforms")
    if os.path.isdir(plat):
        for fn in sorted(os.listdir(plat)):
            if fn.endswith(".py"):
                files.append(os.path.join(plat, fn))
    return files


def _referenced_modules(local_mods):
    """扫描程序/ 所有 .py 的 import（顶层 + 函数内延迟 + import_module/_amod），
    返回被引用的本地模块名集合（platforms.* 保留全名）。"""
    refs = set()
    for path in _runtime_py_files():
        try:
            tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
        except Exception:
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".", 1)[0]
                if top == "platforms" and node.module != "platforms":
                    names = [node.module]
                else:
                    names = [top]
            elif isinstance(node, ast.Call) and node.args:
                fn = ""
                if isinstance(node.func, ast.Name):
                    fn = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fn = node.func.attr
                if fn in ("import_module", "_amod"):
                    a0 = node.args[0]
                    if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                        names = [a0.value]
            for n in names:
                top = n.split(".", 1)[0]
                if top not in local_mods:
                    continue
                if top == "platforms" and n != "platforms":
                    refs.add(n)
                else:
                    refs.add(top)
    # 入口脚本本身（launcher.py）无论有没有被 import 都必须在包里
    refs.add("launcher")
    return refs


def _spec_lists(spec_path):
    """从 .spec 文本里抠出 hiddenimports 与 datas（字面量列表）。"""
    s = open(spec_path, encoding="utf-8").read()
    hi_body = re.search(r"hiddenimports\s*=\s*\[(.*?)\]", s, re.S)
    da_body = re.search(r"datas\s*=\s*\[(.*?)\]", s, re.S)
    hi = ast.literal_eval("[" + hi_body.group(1) + "]") if hi_body else []
    datas = ast.literal_eval("[" + da_body.group(1) + "]") if da_body else []
    return set(hi), {tuple(x) for x in datas}


def _build_pack_lists():
    """解析 build_pack.py 的 PROG_FILES / PROG_DIRS（只读 AST，不执行脚本）。"""
    path = os.path.join(ROOT, "scripts", "build_pack.py")
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            t = node.targets[0]
            if isinstance(t, ast.Name) and t.id in ("PROG_FILES", "PROG_DIRS"):
                try:
                    out[t.id] = ast.literal_eval(node.value)
                except Exception:
                    out[t.id] = []
    return set(out.get("PROG_FILES") or []), set(out.get("PROG_DIRS") or [])


def main():
    local_mods = _local_modules()
    refs = _referenced_modules(local_mods)
    prog_files, prog_dirs = _build_pack_lists()

    # 1) 两份 spec 的 hiddenimports 覆盖所有被引用的本地模块
    for spec_name in ("uooc_win.spec", "uooc_mac.spec"):
        spec_path = os.path.join(PROG, spec_name)
        if not os.path.isfile(spec_path):
            check("%s 存在" % spec_name, False, spec_path)
            continue
        hi, datas = _spec_lists(spec_path)
        # platforms 子模块按「所有已有适配器 + base」要求，不看是否被引用（未来切平台用）
        plat_dir = os.path.join(PROG, "platforms")
        plat_mods = {"platforms." + f[:-3] for f in os.listdir(plat_dir)
                     if f.endswith(".py") and f != "__init__.py"}
        need = set(refs) | {"platforms"} | plat_mods
        miss = sorted(m for m in need if m not in hi)
        check("%s hiddenimports 没漏业务模块" % spec_name, not miss, miss)

        # 2) 静态文件（顶层 .js / .html）都在 datas 里
        static = sorted(f for f in os.listdir(PROG)
                        if f.endswith((".js", ".html")) and os.path.isfile(os.path.join(PROG, f)))
        dnames = {d[0] for d in datas}
        miss_static = [f for f in static if f not in dnames]
        check("%s datas 包含全部顶层 JS/HTML" % spec_name, not miss_static, miss_static)
        for d in ("fonts", "assets", "ui"):
            check("%s datas 包含资源目录 %s" % (spec_name, d), d in dnames)

    # 3) build_pack.py 的 PROG_FILES / PROG_DIRS 覆盖同样集合
    py_mods = {r for r in refs if not r.startswith("platforms")}
    miss_py = sorted(m + ".py" for m in py_mods if (m + ".py") not in prog_files)
    check("build_pack PROG_FILES 没漏被引用的 .py（含入口 launcher.py）", not miss_py, miss_py)
    static = sorted(f for f in os.listdir(PROG)
                    if f.endswith((".js", ".html")) and os.path.isfile(os.path.join(PROG, f)))
    miss_static = [f for f in static if f not in prog_files]
    check("build_pack PROG_FILES 包含全部顶层 JS/HTML", not miss_static, miss_static)
    for d in ("platforms", "fonts", "ui", "assets"):
        check("build_pack PROG_DIRS 包含 %s" % d, d in prog_dirs)

    # 4) 死代码提醒（不失败，只提示）：程序/ 下没有任何 import 引用的模块
    plat_dir = os.path.join(PROG, "platforms")
    all_mods = set(local_mods) | {"platforms." + f[:-3] for f in os.listdir(plat_dir)
                                  if f.endswith(".py") and f != "__init__.py"}
    unused = sorted(m for m in all_mods
                    if m not in refs and m not in ("platforms",)
                    and not m.startswith("platforms."))
    if unused:
        print("INFO  当前没有任何 import 引用的模块（独立脚本或旧代码，核对后决定去留）: %s" % "、".join(unused))

    # 5) 测试登记：tests 目录下每个 test_*.py 都在门禁 CORE_TESTS 里
    try:
        import run_release_tests as gate
        listed = set(gate.CORE_TESTS)
        tests_dir = os.path.join(PROG, "tests")
        missing = sorted("程序/tests/" + f for f in os.listdir(tests_dir)
                         if f.startswith("test_") and f.endswith(".py")
                         and ("程序/tests/" + f) not in listed)
        check("全部 test_*.py 已登记进 CORE_TESTS", not missing, missing)
    except Exception as exc:
        check("能读取门禁清单 CORE_TESTS", False, repr(exc))

    print("\n结果：%s" % (("全部通过 (%d)" % len(PASS)) if not FAIL
                         else ("失败 %d 项: %s" % (len(FAIL), "、".join(FAIL)))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
