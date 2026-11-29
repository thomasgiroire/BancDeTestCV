#!/usr/bin/env python3
"""Ne conserve sur GitHub que les N dernières releases de banc-cv (2 par défaut), pour pouvoir revenir en arrière.

Politique (voir AGENTS.md §3) :
- seules les releases dont le tag est `vX.Y.Z` sont considérées, triées par version (pas par date) ;
- on garde les `--keep` plus hautes (2 par défaut) ; la release du tag `--current` n'est JAMAIS supprimée,
  même si elle n'est pas dans ce lot (correctif publié sur une ancienne ligne) ;
- les brouillons et les pré-releases ne sont jamais touchés ;
- on supprime la release (donc ses archives), PAS le tag Git : le code d'une version reste reconstructible ;
- rien n'est supprimé sans `--apply` : par défaut c'est un diagnostic qui liste ce qui serait supprimé.

Usage :
  python packaging/prune_releases.py                      # diagnostic (GH_TOKEN ou `gh auth login` requis)
  python packaging/prune_releases.py --current v0.5.0 --apply
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from typing import Iterable, Optional

_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _key(tag: str) -> tuple[int, int, int]:
    m = _TAG_RE.match(tag)
    assert m is not None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def select_releases_to_delete(
    releases: Iterable[dict],
    keep: int = 2,
    current: Optional[str] = None,
) -> list[str]:
    """Tags à supprimer, du plus ancien au plus récent. `releases` : dicts `tagName`, `isDraft`, `isPrerelease`."""
    if keep < 1:
        raise ValueError("--keep doit être >= 1 (on ne supprime jamais toutes les releases).")
    tags = sorted(
        {
            r["tagName"]
            for r in releases
            if _TAG_RE.match(r.get("tagName", "")) and not r.get("isDraft") and not r.get("isPrerelease")
        },
        key=_key,
        reverse=True,
    )
    protected = set(tags[:keep])
    if current:
        protected.add(current)
    return sorted((t for t in tags if t not in protected), key=_key)


def _gh(args: list[str], repo: Optional[str]) -> str:
    cmd = ["gh", *args]
    if repo:
        cmd += ["--repo", repo]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Garde les N dernières releases GitHub de banc-cv.")
    ap.add_argument("--keep", type=int, default=2, help="Nombre de versions à conserver (défaut : 2)")
    ap.add_argument("--current", default=None, help="Tag qui vient d'être publié : jamais supprimé (ex. v0.5.0)")
    ap.add_argument("--repo", default=None, help="owner/repo (défaut : dépôt courant de gh)")
    ap.add_argument("--apply", action="store_true", help="Supprimer réellement (sinon : diagnostic seul)")
    args = ap.parse_args(argv)

    try:
        out = _gh(["release", "list", "--json", "tagName,isDraft,isPrerelease", "--limit", "200"], args.repo)
        releases = json.loads(out)
        doomed = select_releases_to_delete(releases, keep=args.keep, current=args.current)
    except (subprocess.CalledProcessError, ValueError, json.JSONDecodeError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        print(f"ERREUR : {detail.strip()}", file=sys.stderr)
        return 1

    if not doomed:
        print(f"Rien à supprimer (≤ {args.keep} versions publiées).")
        return 0
    verb = "Suppression" if args.apply else "À supprimer (diagnostic, ajouter --apply)"
    print(f"{verb} : {', '.join(doomed)}")
    if not args.apply:
        return 0
    failed = 0
    for tag in doomed:  # le tag Git est conservé : pas de --cleanup-tag
        try:
            _gh(["release", "delete", tag, "--yes"], args.repo)
            print(f"  supprimée : {tag}")
        except subprocess.CalledProcessError as exc:
            failed += 1
            print(f"  ÉCHEC {tag} : {(exc.stderr or '').strip()}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
