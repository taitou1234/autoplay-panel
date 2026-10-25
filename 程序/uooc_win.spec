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
        ('ui', 'ui'),
    ],
    hiddenimports=['driver', 'serve', 'sysplat', 'cdp', 'cleanup',
                   'platforms', 'platforms.uooc', 'platforms.chaoxing'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'unittest', 'pydoc', 'email', 'http.client', 'xmlrpc'],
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
