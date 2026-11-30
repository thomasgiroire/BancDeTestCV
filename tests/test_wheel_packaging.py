"""Paquet Python (pip / pipx / wheel) : firmware embarqué, contrôleur de wheel, mode d'installation."""

from __future__ import annotations

import importlib.util
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from banc_test import firmware_manager, updater
from banc_test.updater import UpdateStatus, detect_install_method, format_notice, upgrade_command

ROOT = Path(__file__).resolve().parent.parent


def _load_check_wheel():
    spec = importlib.util.spec_from_file_location("check_wheel", ROOT / "packaging" / "check_wheel.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


cw = _load_check_wheel()


def make_wheel(
    directory: Path,
    version: str = "0.5.2",
    *,
    firmware: bytes | None = b"// fw\n",
    entry: str | None = "[console_scripts]\nbanc-cv = banc_test.cli:main\n",
    name: str = "banc-test-cv",
    filename: str | None = None,
    members: tuple[str, ...] = ("banc_test/__init__.py", "banc_test/cli.py", "banc_test/updater.py"),
) -> Path:
    path = directory / (filename or f"banc_test_cv-{version}-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as z:
        for m in members:
            z.writestr(m, "# module\n")
        if firmware is not None:
            z.writestr(cw.FIRMWARE_MEMBER, firmware)
        dist = f"banc_test_cv-{version}.dist-info"
        z.writestr(f"{dist}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        if entry is not None:
            z.writestr(f"{dist}/entry_points.txt", entry)
    return path


class FirmwareInPackageTests(unittest.TestCase):
    def test_sketch_lives_inside_the_package(self) -> None:
        sketch = ROOT / "banc_test" / "firmware" / "banc_test_servo" / "banc_test_servo.ino"
        self.assertTrue(sketch.is_file())
        self.assertGreater(sketch.stat().st_size, 1000)

    def test_bundled_firmware_is_found_in_the_package_first(self) -> None:
        found = firmware_manager.get_bundled_firmware_path()
        self.assertEqual(found, firmware_manager.PACKAGE_SKETCH_PATH)
        self.assertTrue(found.as_posix().endswith("banc_test/firmware/banc_test_servo/banc_test_servo.ino"))  # as_posix : portable (Windows utilise \\)

    def test_export_works_from_the_package_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = firmware_manager.export_firmware_sketch(Path(tmp))
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes(), firmware_manager.PACKAGE_SKETCH_PATH.read_bytes())

    def test_setup_py_ships_the_sketch(self) -> None:
        self.assertIn("firmware/banc_test_servo/*.ino", (ROOT / "setup.py").read_text(encoding="utf-8"))


class CheckWheelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_conforming_wheel_has_no_problem(self) -> None:
        self.assertEqual(cw.check_wheel(make_wheel(self.dir), "0.5.2"), [])

    def test_version_is_optional(self) -> None:
        self.assertEqual(cw.check_wheel(make_wheel(self.dir)), [])

    def test_missing_firmware_is_reported(self) -> None:
        problems = cw.check_wheel(make_wheel(self.dir, firmware=None), "0.5.2")
        self.assertTrue(any("firmware absent" in p for p in problems), problems)

    def test_empty_firmware_is_reported(self) -> None:
        problems = cw.check_wheel(make_wheel(self.dir, firmware=b""), "0.5.2")
        self.assertTrue(any("firmware absent ou vide" in p for p in problems), problems)

    def test_wrong_version_is_reported_everywhere(self) -> None:
        problems = cw.check_wheel(make_wheel(self.dir, version="0.5.2"), "0.6.0")
        self.assertTrue(any("nom de fichier" in p for p in problems))
        self.assertTrue(any("METADATA" in p for p in problems))

    def test_missing_entry_point_is_reported(self) -> None:
        for entry in (None, "[console_scripts]\nother = x:y\n"):
            with self.subTest(entry=entry):
                problems = cw.check_wheel(make_wheel(self.dir, entry=entry), "0.5.2")
                self.assertTrue(any("banc-cv" in p for p in problems), problems)

    def test_wrong_package_name_and_filename(self) -> None:
        self.assertTrue(any("nom du paquet" in p for p in cw.check_wheel(make_wheel(self.dir, name="autre"), "0.5.2")))
        bad = make_wheel(self.dir, filename="banc-cv-latest.whl")
        self.assertTrue(any("nom de fichier inattendu" in p for p in cw.check_wheel(bad, "0.5.2")))

    def test_missing_module_is_reported(self) -> None:
        problems = cw.check_wheel(make_wheel(self.dir, members=("banc_test/__init__.py",)), "0.5.2")
        self.assertTrue(any("banc_test/cli.py" in p for p in problems))
        self.assertTrue(any("banc_test/updater.py" in p for p in problems))

    def test_unreadable_wheel(self) -> None:
        broken = self.dir / "banc_test_cv-0.5.2-py3-none-any.whl"
        broken.write_bytes(b"pas un zip")
        problems = cw.check_wheel(broken, "0.5.2")
        self.assertEqual(len(problems), 1)
        self.assertIn("illisible", problems[0])

    def test_cli_exit_codes_and_version_prefix(self) -> None:
        good = make_wheel(self.dir)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cw.main([str(good), "--version", "v0.5.2"]), 0)
            self.assertEqual(cw.main([str(make_wheel(self.dir, firmware=None)), "--version", "0.5.2"]), 1)
        self.assertIn("Wheel conforme", out.getvalue())
        self.assertIn("ERREUR", err.getvalue())


class RealWheelBuildTests(unittest.TestCase):
    """Construit un vrai wheel depuis une copie du paquet et le soumet au contrôleur (saute si setuptools/wheel manquent)."""

    def test_built_wheel_contains_the_firmware_and_passes_the_check(self) -> None:
        try:
            import setuptools  # noqa: F401
            import wheel  # noqa: F401
        except ImportError:
            self.skipTest("setuptools ou wheel indisponible")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            shutil.copy(ROOT / "setup.py", src / "setup.py")
            shutil.copytree(ROOT / "banc_test", src / "banc_test", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            out = Path(tmp) / "out"
            res = subprocess.run(
                [sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "--no-build-isolation", "-q", "-w", str(out)],
                cwd=src, capture_output=True, text=True, timeout=300,
            )
            self.assertEqual(res.returncode, 0, res.stderr[-800:])
            wheels = list(out.glob("banc_test_cv-*-py3-none-any.whl"))
            self.assertEqual(len(wheels), 1)
            import banc_test

            self.assertEqual(cw.check_wheel(wheels[0], banc_test.__version__), [])


class InstallMethodTests(unittest.TestCase):
    def test_detect_install_method(self) -> None:
        self.assertEqual(detect_install_method(frozen=True, prefix="/x"), "binary")
        self.assertEqual(detect_install_method(frozen=False, prefix="/Users/me/.local/pipx/venvs/banc-test-cv"), "pipx")
        self.assertEqual(detect_install_method(frozen=False, prefix="/Users/me/.local/share/pipx/venvs/banc-test-cv"), "pipx")
        self.assertEqual(detect_install_method(frozen=False, prefix="/nonexistent/proj/.venv"), "pip")
        self.assertEqual(detect_install_method(frozen=False, prefix="/nonexistent/pipx-tools/lib"), "pip")  # « pipx » seul ne suffit pas

    def test_pipx_is_detected_from_its_metadata_file_whatever_the_location(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            venv = Path(tmp) / "custom-home" / "venvs" / "banc-test-cv"  # PIPX_HOME personnalisé : pas de « pipx » dans le chemin
            venv.mkdir(parents=True)
            self.assertEqual(detect_install_method(frozen=False, prefix=str(venv)), "pip")
            (venv / "pipx_metadata.json").write_text("{}", encoding="utf-8")
            self.assertEqual(detect_install_method(frozen=False, prefix=str(venv)), "pipx")

    def test_binary_wins_over_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pipx_metadata.json").write_text("{}", encoding="utf-8")
            self.assertEqual(detect_install_method(frozen=True, prefix=tmp), "binary")

    def test_upgrade_command_per_method(self) -> None:
        self.assertEqual(
            upgrade_command("pipx", "0.6.0"),
            'pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@v0.6.0"',
        )
        self.assertEqual(
            upgrade_command("pip", "0.6.0"),
            'python -m pip install --upgrade "git+https://github.com/thomasgiroire/BancDeTestCV@v0.6.0"',
        )
        self.assertIsNone(upgrade_command("binary", "0.6.0"))

    def test_status_exposes_method_and_command_only_when_an_update_exists(self) -> None:
        url = updater.RELEASES_PAGE_URL
        newer = UpdateStatus("0.5.1", "0.6.0", True, url, install_method="pipx").to_dict()
        self.assertEqual(newer["install_method"], "pipx")
        self.assertTrue(newer["upgrade_command"].startswith("pipx install --force"))
        same = UpdateStatus("0.6.0", "0.6.0", False, url, install_method="pipx").to_dict()
        self.assertIsNone(same["upgrade_command"])
        binary = UpdateStatus("0.5.1", "0.6.0", True, url, install_method="binary").to_dict()
        self.assertIsNone(binary["upgrade_command"])
        for key in ("ok", "action", "current_version", "latest_version", "update_available", "release_url"):
            self.assertIn(key, newer)  # champs existants inchangés (le contrat n'est qu'étendu)

    def test_notice_adds_the_command_only_when_there_is_one(self) -> None:
        url = updater.RELEASES_PAGE_URL
        pipx = format_notice(UpdateStatus("0.5.1", "0.6.0", True, url, install_method="pipx"))
        self.assertIn("Nouvelle version 0.6.0 disponible (vous avez 0.5.1)", pipx)
        self.assertIn("Mise à jour : pipx install --force", pipx)
        binary = format_notice(UpdateStatus("0.5.1", "0.6.0", True, url, install_method="binary"))
        self.assertNotIn("Mise à jour :", binary)
        self.assertEqual(binary.count("\n"), 0, "le rappel du binaire reste sur une seule ligne")


if __name__ == "__main__":
    unittest.main()
