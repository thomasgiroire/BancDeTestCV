#!/usr/bin/env python3
"""Vérifie un wheel de `banc-cv` avant de le publier (utilisé par le workflow de release).

Contrôles :
- le nom de fichier est celui d'un wheel valide pour `banc_test_cv` et porte la version attendue ;
- `METADATA` annonce le même nom et la même version ;
- le firmware Arduino est embarqué (`banc_test/firmware/banc_test_servo/banc_test_servo.ino`) :
  sans lui, `banc-cv flash-firmware` échouerait après `pip` / `pipx install` ;
- la commande `banc-cv` est déclarée (`entry_points.txt`) ;
- les modules essentiels sont présents (`banc_test/cli.py`, `banc_test/updater.py`).

Usage : python packaging/check_wheel.py dist-wheel/banc_test_cv-0.5.2-py3-none-any.whl --version 0.5.2
Code de sortie 0 si tout est conforme, 1 sinon (la liste des problèmes est écrite sur stderr).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
from typing import Optional
import zipfile

DIST_NAME = "banc_test_cv"
FIRMWARE_MEMBER = "banc_test/firmware/banc_test_servo/banc_test_servo.ino"
REQUIRED_MEMBERS = ("banc_test/cli.py", "banc_test/updater.py", "banc_test/__init__.py")
_WHEEL_RE = re.compile(rf"^{DIST_NAME}-(?P<version>\d+\.\d+\.\d+)-py3-none-any\.whl$")


def check_wheel(path: Path, expected_version: Optional[str] = None) -> list[str]:
    """Retourne la liste des problèmes (vide si le wheel est conforme)."""
    problems: list[str] = []
    m = _WHEEL_RE.match(path.name)
    if m is None:
        problems.append(f"nom de fichier inattendu : {path.name} (attendu {DIST_NAME}-X.Y.Z-py3-none-any.whl)")
    elif expected_version and m.group("version") != expected_version:
        problems.append(f"version du nom de fichier {m.group('version')} != attendue {expected_version}")

    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            meta_name = next((n for n in names if n.endswith(".dist-info/METADATA")), None)
            entry_name = next((n for n in names if n.endswith(".dist-info/entry_points.txt")), None)
            metadata = z.read(meta_name).decode("utf-8", "replace") if meta_name else ""
            entry_points = z.read(entry_name).decode("utf-8", "replace") if entry_name else ""
            firmware_size = z.getinfo(FIRMWARE_MEMBER).file_size if FIRMWARE_MEMBER in names else 0
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"wheel illisible : {exc}"]

    if not metadata:
        problems.append("METADATA absent")
    else:
        name_m = re.search(r"^Name: (.+)$", metadata, re.MULTILINE)
        ver_m = re.search(r"^Version: (.+)$", metadata, re.MULTILINE)
        if not name_m or name_m.group(1).strip().replace("-", "_").lower() != DIST_NAME:
            problems.append(f"nom du paquet inattendu dans METADATA : {name_m.group(1) if name_m else 'absent'}")
        if not ver_m:
            problems.append("version absente de METADATA")
        elif expected_version and ver_m.group(1).strip() != expected_version:
            problems.append(f"version de METADATA {ver_m.group(1).strip()} != attendue {expected_version}")
        elif m and ver_m.group(1).strip() != m.group("version"):
            problems.append("la version de METADATA ne correspond pas au nom du fichier")
    if firmware_size <= 0:
        problems.append(f"firmware absent ou vide : {FIRMWARE_MEMBER} (`flash-firmware` échouerait après installation)")
    if not re.search(r"^banc-cv\s*=\s*banc_test\.cli:main\s*$", entry_points, re.MULTILINE):
        problems.append("commande `banc-cv = banc_test.cli:main` non déclarée (entry_points.txt)")
    for member in REQUIRED_MEMBERS:
        if member not in names:
            problems.append(f"module manquant : {member}")
    return problems


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Contrôle d'un wheel banc-cv avant publication.")
    ap.add_argument("wheel", type=Path)
    ap.add_argument("--version", default=None, help="Version attendue X.Y.Z (ou vX.Y.Z)")
    args = ap.parse_args(argv)
    version = args.version.lstrip("vV") if args.version else None
    problems = check_wheel(args.wheel, version)
    if problems:
        for p in problems:
            print(f"ERREUR : {p}", file=sys.stderr)
        return 1
    print(f"Wheel conforme : {args.wheel.name} (firmware embarqué, commande banc-cv déclarée)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
