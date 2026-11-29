#!/usr/bin/env python3
"""Fixe la version de banc-cv (`banc_test.__version__`), utilisable en local et dans la GitHub Action.

Source unique de la version : `banc_test/__init__.py` (`setup.py` la lit, il n'en garde pas de copie).

Usage :
  python packaging/set_version.py 0.5.0        # fixe la version
  python packaging/set_version.py v0.5.0       # un tag `vX.Y.Z` est accepté tel quel
  python packaging/set_version.py --show       # affiche la version courante

Dans le workflow de release, le tag poussé (`v0.5.0`) fait foi : cette commande est exécutée avant le
build pour que le binaire, `banc-cv --version` et le nom de l'archive portent toujours la version du tag.
Seules les versions `X.Y.Z` sont acceptées (les pré-releases sont ignorées par `banc-cv update --check`).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
INIT_FILE = REPO_ROOT / "banc_test" / "__init__.py"

_VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def normalize_version(raw: str) -> str:
    """`v0.5.0` / `0.5.0` -> `0.5.0` ; lève ValueError si ce n'est pas un `X.Y.Z`."""
    value = raw.strip()
    if value[:1] in ("v", "V"):
        value = value[1:]
    if not _SEMVER_RE.match(value):
        raise ValueError(f"Version invalide '{raw}' : attendu X.Y.Z (ou vX.Y.Z), sans suffixe.")
    return value


def read_version(init_file: Path = INIT_FILE) -> str:
    match = _VERSION_RE.search(init_file.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"`__version__` introuvable dans {init_file}")
    return match.group(1)


def write_version(version: str, init_file: Path = INIT_FILE) -> str:
    """Réécrit `__version__` dans `init_file` ; retourne l'ancienne version."""
    text = init_file.read_text(encoding="utf-8")
    match = _VERSION_RE.search(text)
    if match is None:
        raise ValueError(f"`__version__` introuvable dans {init_file}")
    old = match.group(1)
    new_text = _VERSION_RE.sub(f'__version__ = "{version}"', text, count=1)
    if new_text != text:
        init_file.write_text(new_text, encoding="utf-8")
    return old


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fixe la version de banc-cv (banc_test/__init__.py).")
    parser.add_argument("version", nargs="?", help="X.Y.Z ou vX.Y.Z (tag Git)")
    parser.add_argument("--show", action="store_true", help="Afficher la version courante et quitter")
    args = parser.parse_args(argv)

    if args.show or not args.version:
        print(read_version())
        return 0
    try:
        new = normalize_version(args.version)
        old = write_version(new)
    except ValueError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    print(f"version : {old} -> {new}" if old != new else f"version : {new} (inchangée)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
