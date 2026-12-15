#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版前自动测试门禁：语法检查 + 版本号一致性校验 + 核心离线单元测试。

用法：
    python3 scripts/run_release_tests.py
"""
import os
import py_compile
import subprocess
import sys
import time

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
    """按顺序执行核心离线单元测试，任一失败即打印完整日志并标失败。"""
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

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [sys.executable, script_path],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            dt = time.monotonic() - t0
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            tail = lines[-1] if lines else "(无标准输出)"
            if proc.returncode == 0:
                passed += 1
                print("PASS  [%.2fs] %s  | %s" % (dt, rel, tail))
            else:
                failed.append(rel)
                print("FAIL  [%.2fs] %s (rc=%d)" % (dt, rel, proc.returncode))
                if proc.stdout:
                    print("--- stdout (%s) ---\n%s" % (rel, proc.stdout.rstrip()))
                if proc.stderr:
                    print("--- stderr (%s) ---\n%s" % (rel, proc.stderr.rstrip()))
        except subprocess.TimeoutExpired as exc:
            dt = time.monotonic() - t0
            failed.append(rel)
            print("FAIL  [%.2fs] %s 超时 (>120s)" % (dt, rel))
            if exc.stdout:
                print("--- stdout (%s) ---\n%s" % (rel, str(exc.stdout).rstrip()))
            if exc.stderr:
                print("--- stderr (%s) ---\n%s" % (rel, str(exc.stderr).rstrip()))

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
    ok_ver = check_version()
    ok_tests = run_unit_tests()
    if ok_syntax and ok_ver and ok_tests:
        print("GATE PASS：所有发版前检查均已通过")
        return 0
    print("GATE FAIL：发版前检查未通过，已阻断打包")
    return 1


if __name__ == "__main__":
    sys.exit(main())
