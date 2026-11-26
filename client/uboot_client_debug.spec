# -*- mode: python ; coding: utf-8 -*-

# Debug-Variante: identisch zu uboot_client.spec, aber mit Konsole.
# onefile packt alles in eine ~84-MB-exe, die sich bei JEDEM Start nach
# %TEMP%\_MEIxxxxx entpacken muss - das kostet zweistellige Sekunden und
# laesst Defender jedes Mal das komplette Archiv neu scannen. onedir legt
# denselben Inhalt entpackt in dist/uboot_client/ ab und startet in 1-2 s.
# upx=False, weil die Dekompression den Start zusaetzlich bremst und UPX
# regelmaessig Virenscanner-Fehlalarme ausloest.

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
    [],
    exclude_binaries=True,          # Bibliotheken wandern in COLLECT
    name='uboot_client_debug',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,                   # Tracebacks sichtbar machen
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
    name='uboot_client_debug',
)
