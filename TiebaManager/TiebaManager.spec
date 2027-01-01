# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Windows one-dir executable.

Build with:
    .venv\\Scripts\\pyinstaller.exe --noconfirm --clean TiebaManager.spec

Output:
    dist/TiebaManager/TiebaManager.exe
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

project_dir = Path(SPECPATH).resolve()
icon_candidates = [
    project_dir / "res",
    project_dir.parent / "TiebaManager" / "res",
]
icon_dir = next(
    (d for d in icon_candidates if (d / "TiebaManager.ico").is_file()),
    icon_candidates[0],
)
icon_file = icon_dir / "TiebaManager.ico"

datas = []
binaries = []
hiddenimports = []

# Icons are placed in _internal/res so app_icon_path()/tray_icon_path() find
# them when running as a frozen executable.
for icon_name in ("TiebaManager.ico", "TrayIcon.ico"):
    icon_path = icon_dir / icon_name
    if icon_path.is_file():
        datas.append((str(icon_path), "res"))

# Collect packages that are imported lazily or load data / native extensions.
for package in ("aiotieba", "cv2", "qasync", "certifi", "cryptography"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += collect_submodules("tieba_manager")
hiddenimports += [
    "aiotieba.api.login",
    "aiotieba.api.get_bawu_info",
    "aiotieba.api.get_posts",
    "aiotieba.api.get_threads",
    "aiotieba.core.net",
    "aiotieba.helper.crypto",
]

a = Analysis(
    ["run.py"],
    pathex=[str(project_dir)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "pandas",
        "scipy",
        "pytest",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtSql",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtPositioning",
        "PySide6.QtLocation",
        "PySide6.QtBluetooth",
        "PySide6.QtNfc",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtWebSockets",
        "PySide6.QtWebChannel",
        "PySide6.QtXml",
        "PySide6.QtTest",
        "PySide6.QtSvg",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TiebaManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_file) if icon_file.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="TiebaManager",
)
