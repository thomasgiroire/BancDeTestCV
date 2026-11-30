"""Les commandes de la documentation doivent être copiables telles quelles (pas de repère à remplacer, une alternative par bloc)."""

from __future__ import annotations

from pathlib import Path
import re
import unittest

from banc_test import __version__

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", ROOT / "docs" / "Guide_Installation_Et_Integration_Gherkin.md", ROOT / "packaging" / "README_PACKAGE.md"]
_FENCE = re.compile(r"```(?:bash|sh|zsh|powershell|shell)?\n(.*?)```", re.DOTALL)
_COMMAND = re.compile(r"^\s*(pipx|pip|python -m pip|curl|curl\.exe|Invoke-WebRequest)\b")


def _blocks(path: Path) -> list[str]:
    return _FENCE.findall(path.read_text(encoding="utf-8"))


def _released_versions() -> set[str]:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    return set(re.findall(r"^## \[(\d+\.\d+\.\d+)\]", text, re.MULTILINE))


class DocCommandsTests(unittest.TestCase):
    def test_no_placeholder_in_an_executable_command(self) -> None:
        """`vX.Y.Z` / `X.Y.Z` dans une commande échoue si on la copie telle quelle : utiliser une variable `VERSION=`."""
        for doc in DOCS:
            for block in _blocks(doc):
                for line in block.splitlines():
                    if _COMMAND.match(line) and not line.lstrip().startswith("#"):
                        self.assertNotRegex(line, r"X\.Y\.Z", f"{doc.name} : commande avec repère à remplacer : {line.strip()[:90]}")

    def test_each_block_offers_a_single_pipx_install(self) -> None:
        """Un bloc qui mélange plusieurs `pipx install` (alternatives) ne marche pas copié en entier."""
        for doc in DOCS:
            for block in _blocks(doc):
                installs = [l for l in block.splitlines() if re.match(r"^\s*pipx install\b", l)]
                self.assertLessEqual(len(installs), 1, f"{doc.name} : plusieurs `pipx install` dans un même bloc :\n{block[:300]}")

    def test_pinned_versions_in_examples_are_real_released_versions(self) -> None:
        released = _released_versions()
        for doc in DOCS:
            for block in _blocks(doc):
                for m in re.finditer(r"^VERSION=(\d+\.\d+\.\d+)", block, re.MULTILINE):
                    self.assertIn(m.group(1), released, f"{doc.name} : VERSION={m.group(1)} ne figure pas dans CHANGELOG.md")

    def test_current_version_is_documented(self) -> None:
        self.assertIn(__version__, _released_versions())


if __name__ == "__main__":
    unittest.main()
