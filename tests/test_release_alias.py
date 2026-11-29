"""Nom de l'archive alias sans version produite par packaging/build_release.py."""

import importlib.util
import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
