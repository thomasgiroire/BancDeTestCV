#!/usr/bin/env python3
"""Ne conserve les ARCHIVES (binaires) que pour les N dernières versions de banc-cv (2 par défaut).

Les pages de release (notes de version / changelog) et les tags Git sont TOUJOURS conservés : seules les
archives des versions plus anciennes sont retirées, pour garder une fenêtre de rollback sans accumuler
de binaires.

Politique (voir AGENTS.md §3) :
- seules les releases dont le tag est `vX.Y.Z` sont considérées, triées par version (pas par date) ;
- on garde les archives des `--keep` plus hautes (2 par défaut) ; celles du tag `--current` ne sont JAMAIS
  retirées, même s'il n'est pas dans ce lot (correctif publié sur une ancienne ligne) ;
- les brouillons et les pré-releases ne sont jamais touchés ;
- la release elle-même (page, notes) et le tag Git ne sont jamais supprimés ;
- rien n'est supprimé sans `--apply` : par défaut c'est un diagnostic qui liste ce qui serait retiré.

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


def select_releases_to_strip(
    releases: Iterable[dict],
    keep: int = 2,
    current: Optional[str] = None,
) -> list[str]:
    """Tags dont les archives doivent être retirées, du plus ancien au plus récent.

    `releases` : dicts `tagName`, `isDraft`, `isPrerelease`. Seules les archives sont concernées :
    la release (page, notes) et le tag ne sont jamais supprimés.
    """
    if keep < 1:
        raise ValueError("--keep doit être >= 1 (on ne retire jamais les archives de toutes les versions).")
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


def _asset_names(tag: str, repo: Optional[str]) -> list[str]:
    out = _gh(["release", "view", tag, "--json", "assets"], repo)
    return [a["name"] for a in json.loads(out).get("assets", [])]


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Garde les archives des N dernières releases GitHub de banc-cv.")
    ap.add_argument("--keep", type=int, default=2, help="Nombre de versions dont on garde les archives (défaut : 2)")
    ap.add_argument("--current", default=None, help="Tag qui vient d'être publié : ses archives sont intouchées (ex. v0.5.0)")
    ap.add_argument("--repo", default=None, help="owner/repo (défaut : dépôt courant de gh)")
    ap.add_argument("--apply", action="store_true", help="Retirer réellement les archives (sinon : diagnostic seul)")
    args = ap.parse_args(argv)

    try:
        out = _gh(["release", "list", "--json", "tagName,isDraft,isPrerelease", "--limit", "200"], args.repo)
        releases = json.loads(out)
        old_tags = select_releases_to_strip(releases, keep=args.keep, current=args.current)
        plan = {tag: _asset_names(tag, args.repo) for tag in old_tags}
    except (subprocess.CalledProcessError, ValueError, json.JSONDecodeError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        print(f"ERREUR : {detail.strip()}", file=sys.stderr)
        return 1

    todo = {tag: names for tag, names in plan.items() if names}
    if not todo:
        print(f"Rien à retirer (archives déjà absentes des versions antérieures aux {args.keep} dernières).")
        return 0
    verb = "Archives retirées" if args.apply else "Archives à retirer (diagnostic, ajouter --apply)"
    print(f"{verb} ; pages de release et tags conservés :")
    for tag, names in todo.items():
        print(f"  {tag} : {', '.join(names)}")
    if not args.apply:
        return 0
    failed = 0
    for tag, names in todo.items():
        for name in names:  # on retire les archives une à une ; jamais `gh release delete`
            try:
                _gh(["release", "delete-asset", tag, name, "--yes"], args.repo)
                print(f"  retirée : {tag} / {name}")
            except subprocess.CalledProcessError as exc:
                failed += 1
                print(f"  ÉCHEC {tag} / {name} : {(exc.stderr or '').strip()}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
