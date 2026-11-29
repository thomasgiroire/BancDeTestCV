"""Tests de la gestion de version : source unique (`banc_test/__init__.py`) et `packaging/set_version.py`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import banc_test

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_set_version():
    spec = importlib.util.spec_from_file_location("set_version", REPO_ROOT / "packaging" / "set_version.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


sv = _load_set_version()


class SetVersionTests(unittest.TestCase):
    def test_normalize_accepts_tag_and_plain(self) -> None:
        self.assertEqual(sv.normalize_version("v0.5.0"), "0.5.0")
        self.assertEqual(sv.normalize_version("0.5.0"), "0.5.0")
        self.assertEqual(sv.normalize_version(" V1.12.3 "), "1.12.3")

    def test_normalize_rejects_non_semver(self) -> None:
        for bad in ("", "v", "1.2", "1.2.3.4", "v1.2.3-rc1", "1.2.x", "latest", "../etc"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sv.normalize_version(bad)

    def test_write_version_rewrites_only_the_version_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "__init__.py"
            f.write_text('"""doc"""\n\n__version__ = "0.3.0"\n\n__all__ = ["__version__"]\n', encoding="utf-8")
            old = sv.write_version("0.5.0", f)
            self.assertEqual(old, "0.3.0")
            self.assertEqual(sv.read_version(f), "0.5.0")
            self.assertEqual(f.read_text(encoding="utf-8"), '"""doc"""\n\n__version__ = "0.5.0"\n\n__all__ = ["__version__"]\n')

    def test_missing_version_line_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "__init__.py"
            f.write_text("x = 1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                sv.read_version(f)
            with self.assertRaises(ValueError):
                sv.write_version("1.0.0", f)

    def test_cli_exit_codes(self) -> None:
        self.assertEqual(sv.main(["--show"]), 0)
        self.assertEqual(sv.main(["v1.2"]), 1)


class SingleSourceOfTruthTests(unittest.TestCase):
    def test_repo_version_is_semver_and_matches_package(self) -> None:
        self.assertEqual(sv.read_version(), banc_test.__version__)
        sv.normalize_version(banc_test.__version__)

    def test_setup_py_has_no_hardcoded_version(self) -> None:
        text = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r'version\s*=\s*"\d')

    def test_setup_py_reports_package_version(self) -> None:
        try:
            import setuptools  # noqa: F401
        except ImportError:
            self.skipTest("setuptools indisponible")
        res = subprocess.run(
            [sys.executable, "setup.py", "--version"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120
        )
        self.assertEqual(res.stdout.strip().splitlines()[-1], banc_test.__version__)


if __name__ == "__main__":
    unittest.main()
