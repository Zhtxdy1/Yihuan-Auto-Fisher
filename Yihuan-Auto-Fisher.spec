# -*- mode: python ; coding: utf-8 -*-
# 目录模式打包（不是单文件）：exe 与依赖放在同一目录，启动快、排查方便。
# 产物：dist/Yihuan-Auto-Fisher/Yihuan-Auto-Fisher.exe


a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[('yihuan/templates', 'yihuan/templates')],
    hiddenimports=['dxcam'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Yihuan-Auto-Fisher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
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
    upx=True,
    upx_exclude=[],
    name='Yihuan-Auto-Fisher',
)
