# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build specification for SnapLink (Windows 11)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT_DIR = Path(SPECPATH).resolve().parents[1]
MAIN_SCRIPT = ROOT_DIR / "windows" / "app" / "main.py"
MOBILE_DIR = ROOT_DIR / "mobile"
ICON_PATH = ROOT_DIR / "windows" / "resources" / "snaplink.ico"

# Explicitly bundle libusb-1.0.dll into libusb_package/ so libusb_package.get_libusb1_backend()
# and frozen_libusb_finder() both resolve it reliably inside --onedir builds.
try:
    LIBUSB_BINARIES = collect_dynamic_libs("libusb_package", destdir="libusb_package")
except Exception:
    LIBUSB_BINARIES = []

a = Analysis(
    [str(MAIN_SCRIPT)],
    pathex=[str(ROOT_DIR)],
    binaries=[
        *LIBUSB_BINARIES,
    ],
    datas=[
        (str(MOBILE_DIR), "mobile"),
    ],
    hiddenimports=[
        "win32clipboard",
        "win32con",
        "win32crypt",
        "win32api",
        "pywintypes",
        "usb",
        "usb.core",
        "usb.util",
        "usb.backend",
        "usb.backend.libusb1",
        "libusb_package",
        "importlib_resources",
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DExtras",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "tkinter",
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
    name="SnapLink",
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
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SnapLink",
)
