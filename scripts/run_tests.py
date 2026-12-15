#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一测试入口：按文件名关键词跑测试，并给出可信的 PASS / SKIP / FAIL。

为什么需要它：
  程序/tests/ 下 25 个 test_*.py 里只有 4 个是标准 unittest，其余 21 个是
  「直接当脚本跑」的自定义检查脚本（自己 print PASS/FAIL，失败时 sys.exit(1)）。
  用 `python3 -m unittest 程序/tests/test_driver.py` 跑脚本式测试时，unittest 会
  导入模块但找不到 TestCase，输出 “Ran 0 tests / OK” 并以 0 退出 —— 看起来全绿，
  实际一条断言都没跑。本脚本统一用子进程 `python3 <测试文件>` 执行，按退出码判定，
  彻底避开这个假成功。

用法（项目根目录）：
    python3 scripts/run_tests.py                  # 跑发版门禁清单里的全部测试（并行）
    python3 scripts/run_tests.py driver serve     # 只跑文件名含这些关键词的测试
    python3 scripts/run_tests.py -j 1 grades      # 单进程串行（排查时看完整输出）
    python3 scripts/run_tests.py -v grades        # 顺带打印该测试的标准输出
    python3 scripts/run_tests.py --all            # 跑 tests 目录下所有 test_*.py
    python3 scripts/run_tests.py --list           # 只列文件

状态判定：
    PASS  退出码 0，且输出里没有 "SKIP:" 标记
    SKIP  退出码 0，且输出里有独立一行以 "SKIP:" 开头（如本机没装/没找到 Edge）
    FAIL  退出码非 0、超时、或输出出现 "Ran 0 tests"（unittest 空跑）
"""
import argparse
import concurrent.futures
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(ROOT, "程序", "tests")


def discover():
    """程序/tests/test_*.py 的绝对路径（按文件名排序）。"""
    try:
        names = sorted(f for f in os.listdir(TESTS_DIR)
                       if f.startswith("test_") and f.endswith(".py"))
    except OSError:
        return []
    return [os.path.join(TESTS_DIR, n) for n in names]


def gate_list():
    """发版门禁清单（单一来源：scripts/run_release_tests.py 的 CORE_TESTS）。"""
    if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import run_release_tests as gate
    except Exception:
        return discover()
    return [os.path.join(ROOT, rel) for rel in gate.CORE_TESTS
            if os.path.isfile(os.path.join(ROOT, rel))]


def select(keywords, use_all=False):
    """按关键词（匹配文件名，不区分大小写）筛选；没给关键词就用门禁清单。"""
    if use_all:
        files = discover()
    elif keywords:
        files = discover()
    else:
        files = gate_list()
    if keywords:
        keys = [k.lower() for k in keywords]
        files = [p for p in files
                 if any(k in os.path.basename(p).lower() for k in keys)]
    return files


def _tail(stdout):
    lines = [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def run_one(path, timeout=120, verbose=False):
    """跑单个测试文件（当脚本跑），返回结果字典。永不抛异常。"""
    rel = os.path.relpath(path, ROOT)
    t0 = time.monotonic()
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            [sys.executable, path], cwd=ROOT, env=env,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        rc, timed_out = -1, True
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")

    dt = time.monotonic() - t0
    out_lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    skipped = any(ln.startswith("SKIP:") for ln in out_lines)
    zero_ran = any("Ran 0 tests" in ln for ln in out_lines)

    if timed_out:
        status = "TIMEOUT"
    elif rc != 0:
        status = "FAIL"
    elif zero_ran:
        # 脚本模式下不该出现；真出现说明被错的入口方式跑过，不能当通过
        status = "FAIL"
    elif skipped:
        status = "SKIP"
    else:
        status = "PASS"

    return {
        "path": path, "rel": rel, "status": status, "rc": rc, "dur": dt,
        "tail": _tail(out), "out": out, "err": err,
    }


def run_many(paths, jobs=4, timeout=120, verbose=False):
    """并行跑一组测试，按输入顺序返回结果列表。"""
    paths = list(paths)
    if not paths:
        return []
    jobs = max(1, min(int(jobs or 1), len(paths)))
    if jobs == 1:
        return [run_one(p, timeout=timeout, verbose=verbose) for p in paths]
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        fut_map = {pool.submit(run_one, p, timeout, verbose): i
                   for i, p in enumerate(paths)}
        for fut in concurrent.futures.as_completed(fut_map):
            i = fut_map[fut]
            try:
                results[i] = fut.result()
            except Exception as exc:  # 兜底：线程内不该抛，抛了也只影响这一项
                results[i] = {
                    "path": paths[i], "rel": os.path.relpath(paths[i], ROOT),
                    "status": "FAIL", "rc": -1, "dur": 0.0,
                    "tail": "runner 内部异常: %s" % exc, "out": "", "err": str(exc),
                }
    return [results[i] for i in range(len(paths))]


def _print_result(r, verbose=False):
    if r["status"] == "PASS":
        print("PASS  [%5.2fs] %s  | %s" % (r["dur"], r["rel"], r["tail"]))
    elif r["status"] == "SKIP":
        print("SKIP  [%5.2fs] %s  | %s" % (r["dur"], r["rel"], r["tail"]))
    elif r["status"] == "TIMEOUT":
        print("FAIL  [%5.2fs] %s  超时" % (r["dur"], r["rel"]))
    else:
        print("FAIL  [%5.2fs] %s (rc=%s)" % (r["dur"], r["rel"], r["rc"]))
    if verbose and r["status"] in ("FAIL", "TIMEOUT"):
        if r.get("out"):
            print("--- stdout (%s) ---\n%s" % (r["rel"], r["out"].rstrip()))
        if r.get("err"):
            print("--- stderr (%s) ---\n%s" % (r["rel"], r["err"].rstrip()))


def main(argv=None):
    ap = argparse.ArgumentParser(description="挂机助手统一测试入口")
    ap.add_argument("keywords", nargs="*", help="按文件名关键词筛选，例如 driver serve")
    ap.add_argument("-j", "--jobs", type=int, default=4, help="并行进程数（默认 4，1=串行）")
    ap.add_argument("-t", "--timeout", type=int, default=120, help="单个测试超时秒数")
    ap.add_argument("-v", "--verbose", action="store_true", help="失败时打印完整输出")
    ap.add_argument("--all", action="store_true", help="跑 tests 目录下所有测试（含未入门禁的）")
    ap.add_argument("--list", action="store_true", help="只列出将要跑的文件")
    args = ap.parse_args(argv)

    paths = select(args.keywords, use_all=args.all)
    if args.list:
        for p in paths:
            print(os.path.relpath(p, ROOT))
        return 0
    if not paths:
        print("没有匹配到测试文件（关键词：%s）。用 --list 看有哪些。" % " ".join(args.keywords))
        return 2

    t0 = time.monotonic()
    results = run_many(paths, jobs=args.jobs, timeout=args.timeout, verbose=args.verbose)
    for r in results:
        _print_result(r, verbose=args.verbose)

    passed = sum(1 for r in results if r["status"] == "PASS")
    skipped = [r for r in results if r["status"] == "SKIP"]
    failed = [r for r in results if r["status"] in ("FAIL", "TIMEOUT")]
    print("\n汇总：通过 %d / %d，跳过 %d，失败 %d，耗时 %.1fs"
          % (passed, len(results), len(skipped), len(failed), time.monotonic() - t0))
    if skipped:
        print("跳过：%s" % "、".join(os.path.basename(r["path"]) for r in skipped))
    if failed:
        print("失败：%s" % "、".join(os.path.basename(r["path"]) for r in failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
