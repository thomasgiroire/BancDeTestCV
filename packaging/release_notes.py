#!/usr/bin/env python3
"""Produit le descriptif Markdown d'une release GitHub à partir de CHANGELOG.md.

Pourquoi : la liste automatique de GitHub (`generate_release_notes`) ne recense que les pull requests
fusionnées. Pour des commits poussés directement sur `main`, la release n'affiche que le lien « Full Changelog ».
Le descriptif vient donc de la section `## [X.Y.Z]` de CHANGELOG.md, suivie d'un lien de comparaison avec
la version précédente.

Si la section de la version est absente, on ne bloque JAMAIS la publication : le descriptif retombe sur les
sujets des commits depuis le tag précédent, et un avertissement est écrit sur stderr.

Usage :
  python packaging/release_notes.py v0.5.1 > release-notes.md
  python packaging/release_notes.py v0.5.1 --repo owner/repo --changelog CHANGELOG.md
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable, Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "thomasgiroire/BancDeTestCV"

_SECTION_RE = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$", re.MULTILINE)
_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _key(tag: str) -> tuple[int, int, int]:
    m = _TAG_RE.match(tag)
    assert m is not None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def normalize_tag(raw: str) -> str:
    """`0.5.1` ou `v0.5.1` -> `v0.5.1` ; ValueError si ce n'est pas un `X.Y.Z`."""
    value = raw.strip()
    if not value.startswith(("v", "V")):
        value = "v" + value
    value = "v" + value[1:]
    if not _TAG_RE.match(value):
        raise ValueError(f"Tag invalide '{raw}' : attendu vX.Y.Z.")
    return value


def extract_section(changelog: str, version: str) -> Optional[str]:
    """Corps (sans le titre) de la section `## [version]`, ou None si elle n'existe pas ou est vide."""
    matches = list(_SECTION_RE.finditer(changelog))
    for i, m in enumerate(matches):
        if m.group("version") == version:
            end = matches[i + 1].start() if i + 1 < len(matches) else len(changelog)
            body = changelog[m.end():end].strip()
            return body or None
    return None


def previous_tag(tags: Iterable[str], current: str) -> Optional[str]:
    """Plus haute version `vX.Y.Z` strictement inférieure à `current` (None s'il n'y en a pas)."""
    cur = _key(current)
    older = [t for t in set(tags) if _TAG_RE.match(t) and _key(t) < cur]
    return max(older, key=_key) if older else None


def compare_link(repo: str, prev: Optional[str], tag: str) -> str:
    if prev is None:
        return f"**Historique** : https://github.com/{repo}/commits/{tag}"
    return f"**Full Changelog** : https://github.com/{repo}/compare/{prev}...{tag}"


def build_notes(
    tag: str,
    changelog: str,
    tags: Iterable[str],
    repo: str = DEFAULT_REPO,
    commit_subjects: Optional[Callable[[Optional[str], str], list[str]]] = None,
) -> tuple[str, bool]:
    """Retourne (descriptif Markdown, section_trouvée)."""
    tag = normalize_tag(tag)
    version = tag[1:]
    prev = previous_tag(tags, tag)
    section = extract_section(changelog, version)
    if section is not None:
        body = section
    else:
        subjects = commit_subjects(prev, tag) if commit_subjects else []
        lines = "\n".join(f"- {s}" for s in subjects) if subjects else "_Aucun descriptif dans CHANGELOG.md pour cette version._"
        body = f"### Changements (liste des commits, CHANGELOG.md n'a pas de section pour cette version)\n{lines}"
    return f"{body}\n\n{compare_link(repo, prev, tag)}\n", section is not None


def _git(args: list[str]) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, cwd=REPO_ROOT).stdout


def _git_tags() -> list[str]:
    try:
        return [t for t in _git(["tag", "--list", "v*"]).split() if t]
    except (subprocess.CalledProcessError, OSError):
        return []


def _git_subjects(prev: Optional[str], tag: str) -> list[str]:
    rng = f"{prev}..{tag}" if prev else tag
    try:
        return [s for s in _git(["log", "--no-merges", "--pretty=%s", rng]).splitlines() if s.strip()]
    except (subprocess.CalledProcessError, OSError):
        return []


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Descriptif de release GitHub tiré de CHANGELOG.md.")
    ap.add_argument("tag", help="vX.Y.Z (ou X.Y.Z)")
    ap.add_argument("--changelog", default=str(REPO_ROOT / "CHANGELOG.md"))
    ap.add_argument("--repo", default=DEFAULT_REPO, help="owner/repo pour le lien de comparaison")
    ap.add_argument("--strict", action="store_true", help="Code 1 si la section de la version est absente")
    args = ap.parse_args(argv)
    try:
        changelog = Path(args.changelog).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"AVERTISSEMENT : CHANGELOG illisible ({exc}).", file=sys.stderr)
        changelog = ""
    try:
        notes, found = build_notes(args.tag, changelog, _git_tags(), args.repo, _git_subjects)
    except ValueError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    if not found:
        print(f"AVERTISSEMENT : pas de section [{normalize_tag(args.tag)[1:]}] dans CHANGELOG.md : repli sur les commits.", file=sys.stderr)
    sys.stdout.write(notes)
    return 1 if (args.strict and not found) else 0


if __name__ == "__main__":
    raise SystemExit(main())
