#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 PyInstaller 生成的 Windows 绿色目录打成便携 zip（UTF-8 文件名 + 最高压缩 + 完整性校验）。"""
import argparse
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.path.join(ROOT, "程序", "dist", "挂机助手")
SKIP_DIRS = {"__pycache__"}


def read_version(root=ROOT):
    try:
        with open(os.path.join(root, "VERSION"), "r", encoding="utf-8") as fh:
            ver = fh.read().strip()
            if ver:
                return ver
    except OSError:
        pass
    return "1.0.0"


def pack_win_zip(src=DEFAULT_SRC, out_dir=ROOT, version=None, root_name="挂机助手", prog_dir="程序"):
    src = os.path.abspath(src)
    if not os.path.isdir(src):
        raise FileNotFoundError(f"未找到打包源目录: {src}")

    ver = (version or "").strip() or read_version()
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    zip_name = f"AutoPlay-v{ver}-win-x64.zip"
    dst = os.path.join(out_dir, zip_name)

    launchers = [
        (os.path.join(ROOT, "scripts", "一键刷课.bat"), "开始刷课.bat"),
        (os.path.join(ROOT, "scripts", "一键退出.bat"), "结束刷课.bat"),
    ]
    for src_script, _ in launchers:
        if not os.path.isfile(src_script):
            raise FileNotFoundError(f"缺少启动脚本: {src_script}")

    count = 0
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        # 1) 根目录仅放两个极简入口：开始刷课.bat / 结束刷课.bat
        for src_script, dst_name in launchers:
            arc = os.path.join(root_name, dst_name).replace("\\", "/")
            zi = zipfile.ZipInfo.from_file(src_script, arc)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.flag_bits |= 0x800  # UTF-8 文件名标志，避免跨平台解压乱码
            with open(src_script, "rb") as fh:
                z.writestr(zi, fh.read())
            count += 1

        # 2) PyInstaller 产出的 exe 与依赖全部收入 程序/ 文件夹，保持解压根目录极简三项
        for cur_root, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for fname in sorted(files):
                if fname == ".DS_Store" or fname.endswith(".pyc"):
                    continue
                full = os.path.join(cur_root, fname)
                rel = os.path.relpath(full, src)
                arc = os.path.join(root_name, prog_dir, rel).replace("\\", "/")
                zi = zipfile.ZipInfo.from_file(full, arc)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.flag_bits |= 0x800  # UTF-8 文件名标志，避免跨平台解压乱码
                with open(full, "rb") as fh:
                    z.writestr(zi, fh.read())
                count += 1

    if count == 0:
        raise RuntimeError(f"源目录为空，未打入任何文件: {src}")

    with zipfile.ZipFile(dst, "r") as z:
        bad = z.testzip()
        if bad is not None:
            raise RuntimeError(f"zip 完整性校验失败，损坏文件: {bad}")

    size_mb = os.path.getsize(dst) / 1048576.0
    print(f"zip OK: {dst} ({count} files, {size_mb:.2f} MB)")
    return dst


def main(argv=None):
    parser = argparse.ArgumentParser(description="打包 Windows 便携版 zip")
    parser.add_argument("--src", default=DEFAULT_SRC, help="PyInstaller 输出目录（默认：程序/dist/挂机助手）")
    parser.add_argument("--out-dir", default=ROOT, help="zip 输出目录（默认：仓库根目录）")
    parser.add_argument("--version", default=None, help="版本号（默认读取根目录 VERSION 文件）")
    parser.add_argument("--root-name", default="挂机助手", help="压缩包内顶层文件夹名称（默认：挂机助手）")
    args = parser.parse_args(argv)
    try:
        pack_win_zip(
            src=args.src,
            out_dir=args.out_dir,
            version=args.version,
            root_name=args.root_name,
        )
    except Exception as exc:
        print(f"pack_win_zip 失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
