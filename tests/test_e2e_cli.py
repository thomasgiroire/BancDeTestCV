"""Tests E2E de la CLI `banc-cv` (avec et sans fichier de calibration)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from banc_test.config import CalibrationStore, SlotCalibration


NO_HARDWARE_PORT = "NON_EXISTENT_PORT"  # jamais de vrai matériel dans les tests


def _run_banc_cv(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "banc_test.cli", *args],
        capture_output=True,
        text=True,
        env=merged_env,
        timeout=15,
    )


class E2ECliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.missing_cal = Path(self.tmp.name) / "missing_calibration.json"
        self.valid_cal = Path(self.tmp.name) / "calibration.json"
        store = CalibrationStore(self.valid_cal)
        store.save_slot(
            1,
            SlotCalibration(
                reader="SMARTCARD READER (1)",
                rest_angle=80,
                insert_angle=92,
                remove_angle=74,
                safe_insert_angle=95,
                safe_remove_angle=53,
                verified=True,
            ),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_e2e_without_calibration_returns_exit_not_calibrated(self) -> None:
        # Même si aucun Arduino n'est branché (ou port invalide sur runner CI), l'erreur de calibration (3)
        # doit être signalée en priorité avant toute tentative d'ouverture du port série.
        for cmd in ("insert", "remove", "tear", "partial", "glitch"):
            res = _run_banc_cv(
                [cmd, "--slot", "1", "--no-reader", "--port", NO_HARDWARE_PORT, "--calibration", str(self.missing_cal), "--json"]
            )
            self.assertEqual(res.returncode, 3, f"{cmd} stderr={res.stderr} stdout={res.stdout}")
            payload = json.loads(res.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["exit_code"], 3)
            self.assertTrue(payload["calibration_required"])
            self.assertIn("banc-cv calibrate --slot 1", payload["calibration_command"])

    def test_e2e_status_without_calibration(self) -> None:
        res = _run_banc_cv(["status", "--no-reader", "--port", NO_HARDWARE_PORT, "--calibration", str(self.missing_cal), "--json"])
        self.assertIn(res.returncode, (0, 2))
        payload = json.loads(res.stdout)
        self.assertFalse(payload["calibration_exists"])
        self.assertTrue(payload["calibration_required"])

    def test_e2e_with_calibration_status_and_hardware_handling(self) -> None:
        res = _run_banc_cv(["status", "--no-reader", "--port", NO_HARDWARE_PORT, "--calibration", str(self.valid_cal), "--json"])
        self.assertIn(res.returncode, (0, 2))
        payload = json.loads(res.stdout)
        self.assertTrue(payload["calibration_exists"])
        self.assertIn("slot_1", payload["calibration"])

        # Port inexistant imposé : le test ne doit JAMAIS piloter un vrai banc branché sur ce poste (il insérait
        # réellement la carte et enregistrait le repos de la calibration factice dans l'UNO).
        res_ins = _run_banc_cv(
            ["insert", "--slot", "1", "--no-reader", "--port", NO_HARDWARE_PORT, "--calibration", str(self.valid_cal), "--json"]
        )
        self.assertIn(res_ins.returncode, (2, 3))
        payload_ins = json.loads(res_ins.stdout)
        self.assertEqual(payload_ins["exit_code"], res_ins.returncode)


if __name__ == "__main__":
    unittest.main()
