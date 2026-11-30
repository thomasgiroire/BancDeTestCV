"""Nom de l'archive alias sans version produite par packaging/build_release.py."""

import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


def _load_build_release():
    spec = importlib.util.spec_from_file_location("build_release", ROOT / "packaging" / "build_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # n'exécute pas main() ; PyInstaller n'est pas importé
    return module


class AliasArchiveNameTests(unittest.TestCase):
    def test_alias_names(self):
        mod = _load_build_release()
        self.assertEqual(mod.alias_archive_name("macos", "arm64"), "banc-cv-macos-arm64.zip")
        self.assertEqual(mod.alias_archive_name("windows", "x86_64"), "banc-cv-windows-x86_64.zip")

    def test_alias_has_no_version(self):
        mod = _load_build_release()
        self.assertNotIn(mod.__version__, mod.alias_archive_name("macos", "arm64"))

    def test_module_exposes_function_without_pyinstaller(self):
        mod = _load_build_release()
        self.assertTrue(callable(mod.alias_archive_name))
        self.assertTrue(callable(mod.main))
        self.assertNotIn("PyInstaller", sys.modules)


class BuildReleaseMainTests(unittest.TestCase):
    """`main()` de bout en bout, PyInstaller et le binaire simulés : l'alias doit être une copie exacte du zip versionné."""

    def _fake_tree(self, root: Path) -> None:
        (root / "packaging").mkdir()
        for name in ("install.sh", "install.ps1", "uninstall.sh", "uninstall.ps1", "README_PACKAGE.md"):
            (root / "packaging" / name).write_text(f"stub {name}\n", encoding="utf-8")
        (root / "banc_test" / "firmware" / "banc_test_servo").mkdir(parents=True)
        (root / "banc_test" / "firmware" / "banc_test_servo" / "banc_test_servo.ino").write_text("// fw\n", encoding="utf-8")
        (root / "docs").mkdir()
        (root / "docs" / "Guide_Installation_Et_Integration_Gherkin.md").write_text("# guide\n", encoding="utf-8")

    def _fake_run(self, dist: Path, version: str):
        exe_name = "banc-cv.exe" if os.name == "nt" else "banc-cv"

        def run(cmd, *args, **kwargs):
            cmd = [str(c) for c in cmd]
            if "PyInstaller" in cmd:  # « compilation » : dépose l'exécutable dans dist/
                dist.mkdir(parents=True, exist_ok=True)
                (dist / exe_name).write_bytes(b"#!fake-binary\n")
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if "--version" in cmd:
                return SimpleNamespace(returncode=0, stdout=f"banc-cv {version}\n", stderr="")
            if "flash-firmware" in cmd:  # extraction du firmware embarqué
                out = Path(cmd[cmd.index("--export-dir") + 1]) / "banc_test_servo"
                out.mkdir(parents=True, exist_ok=True)
                (out / "banc_test_servo.ino").write_text("// fw\n", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="{}", stderr="")
            raise AssertionError(f"commande inattendue : {cmd}")

        return run

    def test_main_produces_versioned_zip_and_identical_unversioned_alias(self):
        mod = _load_build_release()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fake_tree(root)
            dist = root / "dist"
            with patch.object(mod, "REPO_ROOT", root), patch.object(
                mod, "detect_platform_tag", return_value=("macos", "arm64")
            ), patch.object(subprocess, "run", side_effect=self._fake_run(dist, mod.__version__)):
                self.assertEqual(mod.main(), 0)

            versioned = dist / f"banc-cv-{mod.__version__}-macos-arm64.zip"
            alias = dist / "banc-cv-macos-arm64.zip"
            self.assertTrue(versioned.is_file(), "archive versionnée absente")
            self.assertTrue(alias.is_file(), "alias sans version absent")
            self.assertEqual(
                hashlib.sha256(versioned.read_bytes()).hexdigest(),
                hashlib.sha256(alias.read_bytes()).hexdigest(),
                "l'alias doit être identique octet pour octet",
            )
            with zipfile.ZipFile(alias) as z:
                names = z.namelist()
            bundle = f"banc-cv-{mod.__version__}-macos-arm64"
            exe = "banc-cv.exe" if os.name == "nt" else "banc-cv"
            for expected in (f"{bundle}/{exe}", f"{bundle}/install.sh", f"{bundle}/firmware/banc_test_servo/banc_test_servo.ino"):
                self.assertIn(expected, names)
            # Le workflow publie `dist/banc-cv-*.zip` : exactement ces deux zips, rien d'autre.
            self.assertEqual(sorted(p.name for p in dist.glob("banc-cv-*.zip")), sorted([versioned.name, alias.name]))

    def test_aliases_of_the_two_platforms_never_collide(self):
        mod = _load_build_release()
        self.assertNotEqual(mod.alias_archive_name("macos", "arm64"), mod.alias_archive_name("windows", "x86_64"))


if __name__ == "__main__":
    unittest.main()
