# -*- mode: python ; coding: utf-8 -*-

# onefile OHNE UPX.
# Eine einzelne Datei zum Kopieren - der Vorteil bleibt erhalten. Sie
# entpackt sich weiterhin bei jedem Start nach %TEMP%\_MEIxxxxx, aber ohne
# UPX muss dabei nichts zusaetzlich dekomprimiert werden. Die Datei wird
# dadurch groesser, startet aber schneller.

a = Analysis(
    ['uboot_client.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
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
    a.binaries,
    a.datas,
    [],
    name='uboot_client_1file',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
