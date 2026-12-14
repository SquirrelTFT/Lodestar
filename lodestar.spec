# -*- mode: python ; coding: utf-8 -*-
# How Lodestar is packaged into a normal Windows program (Lodestar.exe plus a folder of its parts).
#
#   python tools/make_version_info.py build/version_info.txt
#   pyinstaller --noconfirm --clean --distpath build/dist --workpath build/work lodestar.spec
#
# The result is build/dist/Lodestar/. installer/lodestar.iss wraps that folder into the one LodestarSetup.exe people download.
# It is a folder and not a single self-extracting exe on purpose: single-file builds unpack themselves into a temp folder
# on every launch, start slower, and are flagged by antivirus programs far more often.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
ON_WINDOWS = sys.platform == "win32"
ICON = ROOT / "app" / "static" / "brand" / "lodestar.ico"
VERSION = ROOT / "build" / "version_info.txt"

datas = [(str(ROOT / "app" / "static"), "app/static")]
binaries = []
# Every module under app/, listed from the files themselves. The feature routes are found by name at start-up, so the
# analysis cannot see them on its own, and asking Python to import "app" here would depend on where the build runs from.
hiddenimports = sorted(
    ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
    for path in (ROOT / "app").rglob("*.py")
)
hiddenimports += collect_submodules("uvicorn") + ["h11"]

if ON_WINDOWS:
    # The custom window. Each is optional: a build without them still works and uses the normal Edge window.
    for package in ("webview", "clr_loader", "pythonnet"):
        try:
            more_datas, more_binaries, more_hidden = collect_all(package)
        except Exception:  # not installed
            continue
        datas += more_datas
        binaries += more_binaries
        hiddenimports += more_hidden
    hiddenimports += ["clr"]

a = Analysis(
    [str(ROOT / "lodestar.pyw")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "scipy", "IPython", "pytest", "PIL", "playwright"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Lodestar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # compressing the exe is a classic trigger for antivirus warnings
    console=False,  # no command window
    icon=str(ICON) if ON_WINDOWS else None,
    version=str(VERSION) if (ON_WINDOWS and VERSION.exists()) else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Lodestar")
