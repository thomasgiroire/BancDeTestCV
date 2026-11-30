# -*- mode: python ; coding: utf-8 -*-
"""Configuration PyInstaller pour générer le binaire autonome `banc-cv` / `banc-cv.exe`."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent

hiddenimports = (
    collect_submodules("banc_test")
    + collect_submodules("smartcard")
    + collect_submodules("serial")
)
binaries = collect_dynamic_libs("smartcard")
datas = [
    (
        str(REPO_ROOT / "banc_test" / "firmware" / "banc_test_servo" / "banc_test_servo.ino"),
        "firmware/banc_test_servo",
    ),
]

a = Analysis(
    [str(REPO_ROOT / "banc_test" / "__main__.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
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
    name="banc-cv",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
