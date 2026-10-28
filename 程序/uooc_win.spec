# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：python -m PyInstaller -y uooc_win.spec
# 产物：dist/挂机助手.exe（单文件，免安装 Python）
a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('index.html', '.'),
        ('inject.js', '.'),
        ('inject_chx.js', '.'),
        # 答题助手：抓题脚本 + 字形映射表。漏了这两个，exe 版答题功能直接哑火
        # （源码跑没事，一打包就缺文件 —— 2026-10-28 补）。
        ('quiz_core.js', '.'),
        ('fonts', 'fonts'),
    ],
    hiddenimports=['driver', 'serve', 'sysplat', 'cdp', 'cleanup',
                   'platforms', 'platforms.uooc', 'platforms.chaoxing'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 只排真的用不上的。注意：http.client / email 是 urllib.request 的顶层依赖，
    # 排掉之后 exe 一启动就 ImportError（launcher.py 顶层 import urllib.request），
    # 打包产物直接闪退 —— 2026-10-25 修。
    excludes=['tkinter', 'unittest', 'pydoc', 'xmlrpc'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='挂机助手',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
