# -*- mode: python ; coding: utf-8 -*-
# PyInstaller Windows 目录版打包配置：python -m PyInstaller -y uooc_win.spec
# 产物：dist/挂机助手/（打包成 zip 分发；--onedir 比单文件 exe 杀毒误报率低得多，且启动更快）
a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('index.html', '.'),
        ('inject.js', '.'),
        ('inject_chx.js', '.'),
        ('quiz_core.js', '.'),
        ('discuss_core.js', '.'),
        ('discuss_ds.js', '.'),
        ('course_names.json', '.'),
        ('../CHANGELOG.md', '.'),
        ('fonts', 'fonts'),
    ],
    hiddenimports=[
        'driver', 'serve', 'sysplat', 'cdp', 'cleanup', 'browser_lease', 'updater',
        'netnotify', 'version', 'exit', 'doctor', 'multi',
        'discuss', 'discuss_cycle', 'discuss_targeted',
        'grades', 'grades_stat', 'hw', 'academic', 'mailparse', 'platform_info',
        'platforms', 'platforms.uooc', 'platforms.chaoxing',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'unittest', 'pydoc', 'xmlrpc'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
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
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='挂机助手',
)
