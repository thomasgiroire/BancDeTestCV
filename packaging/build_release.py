#!/usr/bin/env python3
"""Construit le binaire autonome PyInstaller et génère l'archive de release prête à installer sur banc."""

from __future__ import annotations

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from banc_test import __version__  # noqa: E402


def detect_platform_tag() -> tuple[str, str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        os_tag = "macos"
    elif sys_name == "windows":
        os_tag = "windows"
    else:
        os_tag = sys_name

    machine = platform.machine().lower()
    arch_map = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}
    arch_tag = arch_map.get(machine, machine)
    return os_tag, arch_tag


def alias_archive_name(os_tag: str, arch_tag: str) -> str:
    """Nom de l'archive alias SANS version (lien stable `releases/latest/download/...`)."""
    return f"banc-cv-{os_tag}-{arch_tag}.zip"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    spec_path = REPO_ROOT / "packaging" / "banc-cv.spec"
    dist_dir = REPO_ROOT / "dist"
    build_dir = REPO_ROOT / "build"

    print(f"==> Compilation PyInstaller de banc-cv v{__version__}...")
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        str(spec_path),
    ]
    subprocess.run(cmd, check=True)

    exe_name = "banc-cv.exe" if os.name == "nt" else "banc-cv"
    built_exe = dist_dir / exe_name
    if not built_exe.exists():
        raise FileNotFoundError(f"Exécutable généré introuvable : {built_exe}")

    print("==> Smoke-test du binaire autonome...")
    ver = subprocess.run([str(built_exe), "--version"], capture_output=True, text=True, check=True)
    print(f"    Version : {ver.stdout.strip()}")

    with tempfile.TemporaryDirectory() as tmp_export:
        subprocess.run(
            [str(built_exe), "flash-firmware", "--export-dir", tmp_export, "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        exported_ino = Path(tmp_export) / "banc_test_servo" / "banc_test_servo.ino"
        if not exported_ino.exists():
            raise RuntimeError("Le sketch Arduino embarqué n'a pas pu être extrait du binaire.")
        print("    Firmware embarqué vérifié ✔")

    os_tag, arch_tag = detect_platform_tag()
    bundle_name = f"banc-cv-{__version__}-{os_tag}-{arch_tag}"
    stage_dir = dist_dir / bundle_name
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)

    # 1. Binaire autonome
    shutil.copy2(built_exe, stage_dir / exe_name)
    if os.name != "nt":
        (stage_dir / exe_name).chmod(0o755)

    # 2. Firmware Arduino (également accessible hors-binaire pour Arduino IDE)
    fw_dst = stage_dir / "firmware" / "banc_test_servo"
    fw_dst.mkdir(parents=True)
    shutil.copy2(
        REPO_ROOT / "banc_test" / "firmware" / "banc_test_servo" / "banc_test_servo.ino",
        fw_dst / "banc_test_servo.ino",
    )

    # 3. Scripts d'installation et de désinstallation selon l'OS (et les deux pour commodité)
    shutil.copy2(REPO_ROOT / "packaging" / "install.sh", stage_dir / "install.sh")
    (stage_dir / "install.sh").chmod(0o755)
    shutil.copy2(REPO_ROOT / "packaging" / "install.ps1", stage_dir / "install.ps1")
    shutil.copy2(REPO_ROOT / "packaging" / "uninstall.sh", stage_dir / "uninstall.sh")
    (stage_dir / "uninstall.sh").chmod(0o755)
    shutil.copy2(REPO_ROOT / "packaging" / "uninstall.ps1", stage_dir / "uninstall.ps1")

    # 4. Documentation d'utilisation poste automate (README.md) et guide Gherkin
    pkg_readme_src = REPO_ROOT / "packaging" / "README_PACKAGE.md"
    if pkg_readme_src.exists():
        shutil.copy2(pkg_readme_src, stage_dir / "README.md")

    guide_src = REPO_ROOT / "docs" / "Guide_Installation_Et_Integration_Gherkin.md"
    if guide_src.exists():
        shutil.copy2(guide_src, stage_dir / "GUIDE_INSTALLATION_GHERKIN.md")

    archive_base = dist_dir / bundle_name
    archive_path = shutil.make_archive(str(archive_base), "zip", root_dir=dist_dir, base_dir=bundle_name)
    print(f"==> Archive de release prête : {archive_path}")

    # Copie octet pour octet sans version, pour les liens « dernière version » de la doc.
    alias_path = dist_dir / alias_archive_name(os_tag, arch_tag)
    shutil.copyfile(archive_path, alias_path)
    print(f"==> Alias sans version : {alias_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
