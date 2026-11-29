"""Tests unitaires et d'intégration de la procédure de désinstallation (`banc-cv uninstall` & `uninstall.sh`)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from banc_test import cli
from banc_test.uninstaller import run_uninstall

REPO_ROOT = Path(__file__).resolve().parent.parent


class UninstallerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_macos_uninstall_removes_binary_calibration_and_config_dir(self) -> None:
        fake_home = self.base / "home"
        bin_dir = fake_home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        fake_bin = bin_dir / "banc-cv"
        fake_bin.write_text("#!/bin/sh\necho fake\n", encoding="utf-8")

        cfg_dir = fake_home / ".config" / "banc-cv"
        cfg_dir.mkdir(parents=True)
        cal_file = cfg_dir / "calibration.json"
        cal_file.write_text('{"slot_1": {"reader": "SMARTCARD READER (1)"}}', encoding="utf-8")

        # Test d'abord en --dry-run : rien ne doit être effacé
        dry = run_uninstall(
            install_dir=bin_dir,
            dry_run=True,
            platform_name="darwin",
            env={"XDG_CONFIG_HOME": str(fake_home / ".config")},
            home=fake_home,
            frozen=True,
            executable=fake_bin,
        )
        self.assertTrue(dry.ok)
        self.assertTrue(fake_bin.exists())
        self.assertTrue(cal_file.exists())
        self.assertIn(str(fake_bin), dry.removed_binaries)
        self.assertIn(str(cal_file), dry.removed_calibrations)

        # Exécution réelle : binaire, calibration.json et dossier ~/.config/banc-cv supprimés
        res = run_uninstall(
            install_dir=bin_dir,
            dry_run=False,
            platform_name="darwin",
            env={"XDG_CONFIG_HOME": str(fake_home / ".config")},
            home=fake_home,
            frozen=True,
            executable=fake_bin,
        )
        self.assertTrue(res.ok)
        self.assertFalse(fake_bin.exists())
        self.assertFalse(cal_file.exists())
        self.assertFalse(cfg_dir.exists())
        self.assertIn(str(fake_bin), res.removed_binaries)
        self.assertIn(str(cal_file), res.removed_calibrations)

    def test_windows_self_uninstall_schedules_exe_and_removes_calibration_immediately(self) -> None:
        fake_home = self.base / "winhome"
        local_app = fake_home / "AppData" / "Local"
        roaming_app = fake_home / "AppData" / "Roaming"

        install_dir = local_app / "Programs" / "banc-cv"
        install_dir.mkdir(parents=True)
        fake_exe = install_dir / "banc-cv.exe"
        fake_exe.write_bytes(b"MZ-fake-exe")

        portable_cal = install_dir / "calibration.json"
        portable_cal.write_text("{}", encoding="utf-8")

        cfg_dir = roaming_app / "banc-cv"
        cfg_dir.mkdir(parents=True)
        roaming_cal = cfg_dir / "calibration.json"
        roaming_cal.write_text("{}", encoding="utf-8")

        scheduled: list[tuple[Path, bool]] = []
        cleaned_paths: list[Path] = []

        res = run_uninstall(
            platform_name="win32",
            env={"LOCALAPPDATA": str(local_app), "APPDATA": str(roaming_app)},
            home=fake_home,
            frozen=True,
            executable=fake_exe,
            windows_self_delete_fn=lambda p, rm_dir: scheduled.append((p, rm_dir)),
            clean_windows_path_fn=lambda d, dry: (cleaned_paths.append(d) or True),
        )
        self.assertTrue(res.ok)
        # Les deux fichiers calibration.json (AppData\Roaming + portable) sont supprimés systématiquement
        self.assertFalse(roaming_cal.exists())
        self.assertFalse(portable_cal.exists())
        self.assertFalse(cfg_dir.exists())
        # L'auto-suppression différée de banc-cv.exe a été planifiée et le PATH nettoyé
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][0], fake_exe)
        self.assertTrue(scheduled[0][1])
        self.assertTrue(res.path_cleaned)
        self.assertEqual(cleaned_paths, [install_dir])

    def test_cli_uninstall_json_and_dev_repo_protection(self) -> None:
        custom_bin_dir = self.base / "bin"
        custom_bin_dir.mkdir()
        exe_name = "banc-cv.exe" if sys.platform.startswith("win") else "banc-cv"
        installed_bin = custom_bin_dir / exe_name
        installed_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        custom_cal = self.base / "custom_calibration.json"
        custom_cal.write_text("{}", encoding="utf-8")

        buf = io.StringIO()
        with (
            patch.dict(
                os.environ,
                {
                    "XDG_CONFIG_HOME": str(self.base / "xdg"),
                    "BANC_CV_INSTALL_DIR": str(custom_bin_dir),
                },
                clear=False,
            ),
            redirect_stdout(buf),
        ):
            code = cli.main(["uninstall", "--calibration", str(custom_cal), "--yes", "--json"])

        self.assertEqual(code, cli.EXIT_OK)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "uninstall")
        self.assertFalse(installed_bin.exists())
        self.assertFalse(custom_cal.exists())
        # Le script `./banc-cv` du dépôt de développement ne doit jamais être supprimé
        self.assertTrue((REPO_ROOT / "banc-cv").exists())

    @unittest.skipIf(os.name == "nt", "uninstall.sh est destiné aux environnements POSIX (macOS / Linux)")
    def test_uninstall_sh_script_removes_binary_and_calibration(self) -> None:
        script_path = REPO_ROOT / "packaging" / "uninstall.sh"
        self.assertTrue(script_path.exists())

        fake_home = self.base / "sh_home"
        bin_dir = fake_home / "custom_bin"
        bin_dir.mkdir(parents=True)
        target_bin = bin_dir / "banc-cv"
        target_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        xdg_dir = fake_home / ".config"
        cfg_dir = xdg_dir / "banc-cv"
        cfg_dir.mkdir(parents=True)
        cal_file = cfg_dir / "calibration.json"
        cal_file.write_text("{}", encoding="utf-8")

        env = os.environ.copy()
        env["HOME"] = str(fake_home)
        env["XDG_CONFIG_HOME"] = str(xdg_dir)

        proc = subprocess.run(
            ["bash", str(script_path), "--prefix", str(bin_dir), "--yes"],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertFalse(target_bin.exists())
        self.assertFalse(cal_file.exists())
        self.assertFalse(cfg_dir.exists())


if __name__ == "__main__":
    unittest.main()
