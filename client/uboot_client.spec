# -*- mode: python ; coding: utf-8 -*-

# onedir statt onefile.
# onefile packt alles in eine ~84-MB-exe, die sich bei JEDEM Start nach
# %TEMP%\_MEIxxxxx entpacken muss - das kostet zweistellige Sekunden und
# laesst Defender jedes Mal das komplette Archiv neu scannen. onedir legt
# denselben Inhalt entpackt in dist/uboot_client/ ab und startet in 1-2 s.
# upx=False, weil die Dekompression den Start zusaetzlich bremst und UPX
# regelmaessig Virenscanner-Fehlalarme ausloest.

a = Analysis(
    ['uboot_client_v2.py'],  # Hauptversion = neue Oberfläche (v2)
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Nicht benoetigt, wird aber aus der globalen Python-Umgebung
        # mitgezogen (ueber optionale Imports) -> +60 MB.
        'IPython', 'jedi', 'parso', 'matplotlib', 'pandas', 'scipy',
        'pytest', '_pytest', 'ipykernel', 'jupyter_client', 'jupyter_core',
        'zmq', 'tornado', 'nbformat', 'trio', 'prompt_toolkit',
        'jsonschema', 'markdown_it', 'rich', 'duckdb', 'traitlets',
        'pygments', 'click', 'requests', 'setuptools', 'pkg_resources',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,          # Bibliotheken wandern in COLLECT
    name='uboot_client',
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
    name='uboot_client',
)
