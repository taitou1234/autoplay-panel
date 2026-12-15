#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版前自动测试门禁：语法检查 + 版本号一致性校验 + 核心离线单元测试。

用法：
    python3 scripts/run_release_tests.py
"""
import os
import py_compile
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROG_DIR = os.path.join(ROOT, "程序")
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
SKIP_DIRS = {"build", "dist", "__pycache__", "multi-data", "multi-profile"}

CORE_TESTS = [
    "程序/tests/test_updater.py",
    "程序/tests/test_feedback.py",
    "程序/tests/test_driver.py",
    "程序/tests/test_launcher.py",
    "程序/tests/test_serve.py",
    "程序/tests/test_exit.py",
    "程序/tests/test_sysplat.py",
    "程序/tests/test_cleanup.py",
    "程序/tests/test_browser_lease.py",
    "程序/tests/test_frontend_static.py",
    "程序/tests/test_yuketang.py",
    "程序/tests/test_grades_stat.py",
    # 2026-12-15 补全：以前只跑上面 12 个，下面这 13 个从没进过门禁（也没进过 CI），
    # 所以 test_academic 红了几个星期、test_course_pick 3 条常红都没人拦。
    # 依赖 Edge/Chrome 的 6 个在没有浏览器的机器上自己打印 SKIP 并以 0 退出。
    "程序/tests/test_academic.py",
    "程序/tests/test_grades.py",
    "程序/tests/test_hw.py",
    "程序/tests/test_discuss_cycle.py",
    "程序/tests/test_discuss_convs.py",
    "程序/tests/test_discuss_targeted.py",
    "程序/tests/test_mailparse.py",
    "程序/tests/test_multi.py",
    "程序/tests/test_cdp.py",
    "程序/tests/test_course_pick.py",
    "程序/tests/test_chaoxing.py",
    "程序/tests/test_discuss.py",
    "程序/tests/test_quiz.py",
    "程序/tests/test_ui_smoke.py",
    # 打包白名单 / 门禁清单一致性（AST 扫描，秒级）
    "程序/tests/test_pack_sync.py",
]

# 这两个测试依赖 sysplat.list_processes（底层调 ps）。
# 有些环境（Agent 会话沙箱、部分企业安全策略）会把 setuid 的 /bin/ps 禁掉，
# 返回 "operation not permitted"，此时它们必然失败 —— 是环境限制不是代码回归。
# 注意只认「ps 命令本身不可执行」这一种情况：ps 能跑但输出解析不对，仍然算 FAIL。
PS_DEPENDENT = {"程序/tests/test_exit.py", "程序/tests/test_sysplat.py"}


def ps_runnable():
    """探测本环境能不能执行 ps。返回 (可用, 原因)。"""
    for exe in ("/bin/ps", "/usr/bin/ps"):
        if not os.path.exists(exe):
            continue
        try:
            r = subprocess.run([exe, "-axo", "pid="], capture_output=True, timeout=8)
        except PermissionError:
            return False, "系统策略禁止执行 %s（Operation not permitted）" % exe
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, "无法执行 %s：%s" % (exe, exc)
        if r.returncode == 0:
            return True, ""
        return False, "%s 返回码 %d" % (exe, r.returncode)
    return False, "本机没有 ps 可执行文件"


def check_syntax():
    """遍历 程序/ 与 scripts/ 下所有 .py 文件并做语法预编译校验。"""
    files = []
    for base in (PROG_DIR, SCRIPTS_DIR):
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    files.append(os.path.join(dirpath, fn))

    errors = []
    for path in files:
        try:
            py_compile.compile(path, doraise=True)
        except Exception as exc:
            rel = os.path.relpath(path, ROOT)
            errors.append((rel, str(exc)))

    if errors:
        print("FAIL  [语法检查] 发现 %d 个文件存在语法问题:" % len(errors))
        for rel, msg in errors:
            print("  - %s: %s" % (rel, msg))
        return False

    print("PASS  [语法检查] 共校验 %d 个 Python 文件，全部通过" % len(files))
    return True


def check_test_registry():
    """程序/tests/ 下每个 test_*.py 都必须进了 CORE_TESTS，避免新测试永远不跑。"""
    listed = set(CORE_TESTS)
    tests_dir = os.path.join(PROG_DIR, "tests")
    missing = []
    scanned = 0
    if os.path.isdir(tests_dir):
        for fn in sorted(os.listdir(tests_dir)):
            if fn.startswith("test_") and fn.endswith(".py"):
                scanned += 1
                rel = "程序/tests/" + fn
                if rel not in listed:
                    missing.append(rel)
    if missing:
        print("FAIL  [门禁清单] 以下测试文件没加入 CORE_TESTS，门禁和 CI 永远不会跑到:")
        for rel in missing:
            print("  - %s" % rel)
        return False
    print("PASS  [门禁清单] tests 目录 %d 个测试文件都已纳入门禁" % scanned)
    return True


def check_js_syntax():
    """用 node --check 校验 程序/ 下所有 .js 语法（没装 node 就跳过并说明）。"""
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        print("SKIP  [JS 语法] 本机没有 node，跳过（CI 的 ubuntu 自带 node，会跑）")
        return True
    files = []
    for dirpath, dirnames, filenames in os.walk(PROG_DIR):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if os.path.basename(dirpath) == "tests":
            continue
        for fn in sorted(filenames):
            if fn.endswith(".js"):
                files.append(os.path.join(dirpath, fn))
    bad = []
    for path in files:
        try:
            r = subprocess.run([node, "--check", path], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=30)
            if r.returncode != 0:
                bad.append((os.path.relpath(path, ROOT), (r.stderr or r.stdout or "").strip()[:400]))
        except Exception as exc:
            bad.append((os.path.relpath(path, ROOT), str(exc)[:200]))
    if bad:
        print("FAIL  [JS 语法] %d / %d 个 JS 文件语法有错:" % (len(bad), len(files)))
        for rel, msg in bad:
            print("  - %s\n    %s" % (rel, msg.replace("\n", "\n    ")))
        return False
    print("PASS  [JS 语法] 共校验 %d 个 JS 文件，全部通过" % len(files))
    return True


def check_pyflakes():
    """装了 pyflakes 就做一次静态检查（未使用导入/变量、未定义名字）。"""
    import importlib.util
    if importlib.util.find_spec("pyflakes") is None:
        print("SKIP  [静态检查] 本机没装 pyflakes，跳过（pip install pyflakes 后自动启用；CI 已装）")
        return True
    targets = []
    for dirpath, dirnames, filenames in os.walk(PROG_DIR):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn.endswith(".py"):
                targets.append(os.path.join(dirpath, fn))
    if os.path.isdir(SCRIPTS_DIR):
        for fn in sorted(os.listdir(SCRIPTS_DIR)):
            if fn.endswith(".py"):
                targets.append(os.path.join(SCRIPTS_DIR, fn))
    r = subprocess.run([sys.executable, "-m", "pyflakes"] + targets,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120)
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    if r.returncode != 0 or lines:
        print("FAIL  [静态检查] pyflakes 发现 %d 条问题:" % len(lines))
        for ln in lines[:60]:
            print("  " + ln)
        return False
    print("PASS  [静态检查] pyflakes 检查 %d 个 Python 文件，0 警告" % len(targets))
    return True


def check_version():
    """校验 VERSION 文件、程序/version.py 与 GITHUB_REF tag 是否一致。"""
    ver_file = os.path.join(ROOT, "VERSION")
    try:
        with open(ver_file, "r", encoding="utf-8") as fh:
            file_ver = fh.read().strip()
    except Exception as exc:
        print("FAIL  [版本校验] 无法读取 VERSION 文件: %s" % exc)
        return False

    if PROG_DIR not in sys.path:
        sys.path.insert(0, PROG_DIR)
    try:
        import version as ver_mod
        py_ver = str(getattr(ver_mod, "VERSION", "") or "").strip()
    except Exception as exc:
        print("FAIL  [版本校验] 无法导入 程序/version.py: %s" % exc)
        return False

    if not file_ver or file_ver != py_ver:
        print("FAIL  [版本校验] VERSION(%r) 与 程序/version.py(%r) 不一致" % (file_ver, py_ver))
        return False

    ref = os.environ.get("GITHUB_REF", "").strip()
    if ref.startswith("refs/tags/v"):
        tag_ver = ref[len("refs/tags/v"):]
        if tag_ver != file_ver:
            print("FAIL  [版本校验] Git Tag 版本(%r) 与 VERSION(%r) 不一致" % (tag_ver, file_ver))
            return False
        print("PASS  [版本校验] VERSION == version.py == tag (%s)" % file_ver)
    else:
        print("PASS  [版本校验] VERSION == version.py (%s)" % file_ver)
    return True


def run_unit_tests():
    """按 CORE_TESTS 并行执行测试（统一走 scripts/run_tests.py 的子进程判定）。"""
    if SCRIPTS_DIR not in sys.path:
        sys.path.insert(0, SCRIPTS_DIR)
    import run_tests

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    passed = 0
    failed = []
    skipped = []
    ps_ok, ps_reason = ps_runnable()
    if not ps_ok:
        print("SKIP  进程扫描不可用（%s）→ 跳过依赖它的 %d 个测试。"
              % (ps_reason, len(PS_DEPENDENT)))
        print("      这是环境限制，不是代码回归；有能力的环境请补跑。")

    todo = []
    for rel in CORE_TESTS:
        script_path = os.path.join(ROOT, rel)
        if not os.path.isfile(script_path):
            print("FAIL  [%s] 测试文件不存在" % rel)
            failed.append(rel)
            continue
        if rel in PS_DEPENDENT and not ps_ok:
            skipped.append(rel)
            print("SKIP  [%s] 依赖进程扫描，本环境不可用" % rel)
            continue
        todo.append(script_path)

    try:
        jobs = int(os.environ.get("GATE_JOBS", "4") or "4")
    except ValueError:
        jobs = 4
    results = run_tests.run_many(todo, jobs=jobs, timeout=120)

    for r in results:
        dt = r["dur"]
        if r["status"] == "PASS":
            passed += 1
            print("PASS  [%5.2fs] %s  | %s" % (dt, r["rel"], r["tail"]))
        elif r["status"] == "SKIP":
            skipped.append(r["rel"])
            print("SKIP  [%5.2fs] %s  | %s" % (dt, r["rel"], r["tail"]))
        elif r["status"] == "TIMEOUT":
            failed.append(r["rel"])
            print("FAIL  [%5.2fs] %s 超时 (>120s)" % (dt, r["rel"]))
        else:
            failed.append(r["rel"])
            print("FAIL  [%5.2fs] %s (rc=%s)" % (dt, r["rel"], r["rc"]))
            if r.get("out"):
                print("--- stdout (%s) ---\n%s" % (r["rel"], r["out"].rstrip()))
            if r.get("err"):
                print("--- stderr (%s) ---\n%s" % (r["rel"], r["err"].rstrip()))

    total = len(CORE_TESTS)
    print("\n测试汇总：通过 %d / %d，跳过 %d，失败 %d"
          % (passed, total, len(skipped), len(failed)))
    if failed:
        print("失败列表：%s" % ", ".join(failed))
        return False
    if skipped:
        print("跳过列表：%s（本环境限制，发布前建议在正常终端补跑）" % ", ".join(skipped))
    return True


def main():
    ok_syntax = check_syntax()
    ok_registry = check_test_registry()
    ok_version = check_version()
    ok_js = check_js_syntax()
    ok_lint = check_pyflakes()
    ok_tests = run_unit_tests()
    if ok_syntax and ok_registry and ok_version and ok_js and ok_lint and ok_tests:
        print("GATE PASS：所有发版前检查均已通过")
        return 0
    print("GATE FAIL：发版前检查未通过，已阻断打包")
    return 1


if __name__ == "__main__":
    sys.exit(main())
