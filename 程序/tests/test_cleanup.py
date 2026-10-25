#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧版清理回归：确认改成「移进废纸篓」而不是硬删。

用法：python3 tests/test_cleanup.py
（全程在临时目录里折腾，AUTOPLAY_TRASH_DIR 指到临时废纸篓，不碰真的 ~/.Trash）
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import cleanup  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def main():
    root = tempfile.mkdtemp(prefix="cleanuptest-")
    trash = os.path.join(root, "trash")
    work = os.path.join(root, "work")
    os.makedirs(work)
    os.environ["AUTOPLAY_TRASH_DIR"] = trash
    try:
        z = os.path.join(work, "挂机助手-v0.9.zip")
        with open(z, "wb") as f:
            f.write(b"x" * 2048)
        d = os.path.join(work, ".backup-old")
        os.makedirs(d)
        with open(os.path.join(d, "a.txt"), "wb") as f:
            f.write(b"y" * 1024)

        cleanup._LAST_SCAN = {"items": [
            {"path": z, "name": "挂机助手-v0.9.zip", "kind": "zip"},
            {"path": d, "name": ".backup-old", "kind": "folder"},
        ], "ts": 0}

        cnt, freed, errs = cleanup.delete(["挂机助手-v0.9.zip", ".backup-old", "不存在的.zip"])
        check("两项都处理了", cnt == 2, (cnt, errs))
        check("字节数算对(2048+1024)", freed == 3072, freed)
        check("清单外的名字被拒绝", len(errs) == 1 and "不存在的.zip" in errs[0], errs)
        check("原位置的压缩包已不在", not os.path.exists(z))
        check("原位置的目录已不在", not os.path.exists(d))
        check("压缩包在废纸篓里(可捞回)", os.path.isfile(os.path.join(trash, "挂机助手-v0.9.zip")))
        check("目录在废纸篓里(可捞回)", os.path.isfile(os.path.join(trash, ".backup-old", "a.txt")))

        # 同名再进一次：不能互相覆盖
        z2 = os.path.join(work, "挂机助手-v0.9.zip")
        with open(z2, "wb") as f:
            f.write(b"z" * 10)
        cleanup._LAST_SCAN = {"items": [{"path": z2, "name": "挂机助手-v0.9.zip", "kind": "zip"}], "ts": 0}
        c2, _f2, e2 = cleanup.delete(["挂机助手-v0.9.zip"])
        names = sorted(os.listdir(trash))
        check("同名第二次不覆盖第一次", c2 == 1 and len(names) == 3, names)

        # scan() 仍然只读、不删东西
        before = set(os.listdir(work))
        r = cleanup.scan()
        check("scan 只盘点不动手", set(os.listdir(work)) == before and isinstance(r.get("items"), list),
              r.get("items"))
    finally:
        os.environ.pop("AUTOPLAY_TRASH_DIR", None)
        shutil.rmtree(root, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
