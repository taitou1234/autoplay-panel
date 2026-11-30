# -*- mode: python ; coding: utf-8 -*-
# PyInstaller macOS 应用包配置：python3 -m PyInstaller -y uooc_mac.spec
# 产物：dist/挂机助手.app（可进一步打成 .dmg 分发，双击直接启动）
import os
import sys

sys.path.insert(0, os.path.abspath('.'))
try:
    import version as _v
    APP_VER = _v.VERSION
except Exception:
    APP_VER = '1.0.0'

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
    console=False,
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
app = BUNDLE(
    coll,
    name='挂机助手.app',
    icon=None,
    bundle_identifier='com.autoplay.panel',
    info_plist={
        'CFBundleShortVersionString': APP_VER,
        'CFBundleVersion': APP_VER,
        'NSHighResolutionCapable': True,
        'LSBackgroundOnly': False,
    },
)
