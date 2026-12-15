# -*- mode: python ; coding: utf-8 -*-
# PyInstaller Windows 绿色目录版打包配置：python -m PyInstaller -y uooc_win.spec
# 产物：dist/挂机助手/（打包成 zip 分发；--onedir 启动秒开、杀毒误报率远低于单文件）
import os
import sys

sys.path.insert(0, os.path.abspath('.'))
_ico = os.path.abspath(os.path.join('assets', 'app.ico'))
if not os.path.isfile(_ico):
    try:
        import make_icons
        make_icons.main()
    except Exception:
        pass

a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('index.html', '.'),
        ('inject.js', '.'),
        ('inject_chx.js', '.'),
        ('inject_ykt.js', '.'),
        ('quiz_core.js', '.'),
        ('discuss_core.js', '.'),
        ('discuss_ds.js', '.'),
        ('../CHANGELOG.md', '.'),
        ('fonts', 'fonts'),
        ('assets', 'assets'),
        ('ui', 'ui'),
    ],
    hiddenimports=[
        'driver', 'driver_frames', 'driver_risk', 'driver_advance', 'serve', 'sysplat', 'cdp', 'cleanup', 'browser_lease', 'updater', 'feedback',
        'netnotify', 'version', 'exit', 'doctor', 'multi', 'tray',
        # serve.py 在函数内延迟 import launcher（找平台标签页），入口脚本也会被它 import，
        # PyInstaller 默认把入口当 __main__ 不按 launcher 模块收录 → 必须显式列出
        'launcher',
        'discuss', 'discuss_cycle', 'discuss_targeted',
        'grades', 'grades_stat', 'hw', 'academic', 'mailparse', 'platform_info', 'yuketang_sync',
        'platforms', 'platforms.base', 'platforms.uooc', 'platforms.chaoxing', 'platforms.yuketang',
        'pystray', 'pystray._win32', 'PIL', 'PIL.Image', 'PIL.ImageDraw',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'unittest', 'pydoc', 'xmlrpc',
        'numpy', 'scipy', 'matplotlib', 'pandas', 'pytest', 'IPython',
        'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'wx', 'gi',
    ],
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
    console=False,
    icon=_ico if os.path.isfile(_ico) else None,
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
