"""Tests unitaires de toutes les sous-commandes de la CLI `banc-cv`."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from banc_test import cli
from banc_test.config import CalibrationStore, SlotCalibration, TimingMetrics
from banc_test.hardware.reader import CardState


class _FakeServo:
    def set_rest_angle(self, angle: int) -> bool:
        return True

    def __init__(self) -> None:
        self.port = "/dev/cu.fake"
        self.angle = 90
        self._state = "UNKNOWN"
        self.pending = False

    def __enter__(self) -> "_FakeServo":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def open(self) -> None:
        return None

    def connect(self) -> None:
        return None

    def close(self) -> None:
        return None

    def ping(self) -> bool:
        return True

    def status(self) -> dict[str, object]:
        return {"angle": self.angle, "attached": False, "card_state": self._state}

    def move(self, angle: int, wait: bool = True) -> None:
        self.angle = angle

    def set_angle(self, angle: int, wait: bool = True) -> None:
        self.angle = angle

    def tear(self, angle: int, delay_ms: int = 0, wait: bool = True) -> dict[str, object]:
        self.angle = angle
        return {"armed": delay_ms > 0}

    def glitch(self, out_angle: int, hold_ms: int, in_angle: int, rest_angle: int) -> None:
        self.angle = rest_angle

    def get_state(self) -> dict[str, object]:
        return {"state": self._state, "angle": self.angle, "pending": self.pending}

    def state(self) -> dict[str, object]:
        return self.get_state()

    def set_state(self, state: str) -> None:
        self._state = state

    def reset_state(self) -> None:
        self._state = "UNKNOWN"

    def reset_card_state(self) -> str:
        self._state = "UNKNOWN"
        return self._state

    def abort_tear(self) -> dict[str, object]:
        had = self.pending
        self.pending = False
        return {"aborted": had, "state": self._state}

    def abort(self) -> bool:
        had = self.pending
        self.pending = False
        return had


class _FakeReader:
    def __init__(self, slot: int = 1, readable: bool | None = None, servo: _FakeServo | None = None) -> None:
        self.slot = slot
        self.name = f"SMARTCARD READER ({slot})"
        self.reader_name = self.name
        self.readable = readable
        self.servo = servo

    def read_state(self) -> CardState:
        is_readable = self.readable if self.readable is not None else (self.servo.angle >= 75 if self.servo else True)
        return CardState(
            readable=is_readable,
            atr="3B AC 00" if is_readable else "",
        )


def _make_store(path: Path, partial_slot2: bool = False) -> CalibrationStore:
    store = CalibrationStore(path)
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
            timings=TimingMetrics(remove_fast_ms=97, insert_ms=609),
        ),
    )
    if partial_slot2:
        store.save_slot(
            2,
            SlotCalibration(
                reader="SMARTCARD READER (2)",
                rest_angle=90,
                insert_angle=None,
                remove_angle=None,
                safe_insert_angle=None,
                safe_remove_angle=None,
                verified=False,
            ),
        )
    return store


class CliAllCommandsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cal_path = Path(self.tmp.name) / "calibration.json"
        _make_store(self.cal_path, partial_slot2=True)
        self.servo = _FakeServo()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str], readable: bool | None = None) -> tuple[int, str]:
        reader = _FakeReader(readable=readable, servo=self.servo)
        buf = io.StringIO()
        with (
            patch("banc_test.cli.ServoDriver", return_value=self.servo),
            patch("banc_test.bench.ServoDriver", return_value=self.servo),
            patch("banc_test.bench.SmartCardReader", return_value=reader),
            patch("banc_test.cli.list_all_readers", return_value=["SMARTCARD READER (1)", "SMARTCARD READER (2)"]),
            patch("banc_test.hardware.servo.find_arduino_port", return_value="/dev/cu.fake"),
            redirect_stdout(buf),
        ):
            code = cli.main(argv)
        return code, buf.getvalue()

    def test_insert_and_remove_human_and_json(self) -> None:
        code, out = self._run_cli(["insert", "--slot", "1", "--calibration", str(self.cal_path)], readable=True)
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("Retour en position repos (80°).", out)

        code, out = self._run_cli(["insert", "--slot", "1", "--calibration", str(self.cal_path), "--json"], readable=True)
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(json.loads(out)["ok"])

        code, out = self._run_cli(["remove", "--slot", "1", "--calibration", str(self.cal_path)], readable=False)
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("NON LISIBLE", out)

    def test_rest_tear_partial_glitch_ensure(self) -> None:
        code, _ = self._run_cli(["rest", "--slot", "1", "--calibration", str(self.cal_path), "--no-reader"])
        self.assertEqual(code, cli.EXIT_OK)

        code, _ = self._run_cli(["tear", "--slot", "1", "--calibration", str(self.cal_path), "--no-reader"])
        self.assertEqual(code, cli.EXIT_OK)

        code, _ = self._run_cli(["partial", "--slot", "1", "--calibration", str(self.cal_path), "--no-reader"])
        self.assertEqual(code, cli.EXIT_OK)

        code, _ = self._run_cli(["glitch", "--slot", "1", "--calibration", str(self.cal_path), "--no-reader"])
        self.assertEqual(code, cli.EXIT_OK)

        code, _ = self._run_cli(["ensure", "INSERTED", "--slot", "1", "--calibration", str(self.cal_path), "--no-reader"])
        self.assertEqual(code, cli.EXIT_OK)

    def test_state_reset_state_abort(self) -> None:
        code, out = self._run_cli(["state", "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(json.loads(out)["ok"])

        code, out = self._run_cli(["reset-state", "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(json.loads(out)["ok"])

        code, out = self._run_cli(["abort", "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("cancelled", json.loads(out))

    def test_status_handles_uncalibrated_slot_without_crash(self) -> None:
        code, out = self._run_cli(["status", "--calibration", str(self.cal_path)])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("Calibration slot_1", out)
        self.assertIn("Calibration slot_2", out)
        self.assertIn("non calibré", out)

    def test_monitor_once_and_endurance(self) -> None:
        code, out = self._run_cli(["monitor", "--once", "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(json.loads(out)["ok"])

        code, out = self._run_cli(["endurance", "--slot", "1", "--cycles", "2", "--settle", "0", "--calibration", str(self.cal_path), "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(json.loads(out)["ok"])

    def test_session_ndjson(self) -> None:
        stdin_data = '{"cmd": "state"}\n{"cmd": "quit"}\n'
        buf = io.StringIO()
        with (
            patch("banc_test.cli.ServoDriver", return_value=self.servo),
            patch("banc_test.session.ServoDriver", return_value=self.servo),
            patch("banc_test.bench.ServoDriver", return_value=self.servo),
            patch("banc_test.bench.SmartCardReader", return_value=_FakeReader(servo=self.servo)),
            patch("banc_test.hardware.servo.find_arduino_port", return_value="/dev/cu.fake"),
            patch("sys.stdin", io.StringIO(stdin_data)),
            redirect_stdout(buf),
        ):
            code = cli.main(["session", "--slot", "1", "--calibration", str(self.cal_path)])
        self.assertEqual(code, cli.EXIT_OK)
        lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        self.assertTrue(any(item.get("event") == "ready" for item in lines))
        self.assertTrue(any(item.get("action") == "state" and item.get("ok") for item in lines))

    def test_calibrate_and_flash_firmware_delegation(self) -> None:
        with patch("banc_test.calibration_runner.run_calibration_cli", return_value=0) as mock_cal:
            code, _ = self._run_cli(["calibrate", "--slot", "1"])
        self.assertEqual(code, 0)
        mock_cal.assert_called_once()

        export_dir = Path(self.tmp.name) / "fw_export"
        code, _ = self._run_cli(["flash-firmware", "--export-dir", str(export_dir)])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertTrue(any(export_dir.rglob("banc_test_servo.ino")))

    def test_missing_calibration_interactive_prompt_accept_then_continue(self) -> None:
        missing_cal = Path(self.tmp.name) / "deleted_calibration.json"
        self.assertFalse(missing_cal.exists())

        def _fake_calibrate(argv: list[str]) -> int:
            # Simule l'utilisateur qui valide la calibration de la fente 1
            self.assertIn("--slot", argv)
            _make_store(missing_cal)
            return 0

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="o") as mock_input,
            patch("banc_test.calibration_runner.run_calibration_cli", side_effect=_fake_calibrate) as mock_cal,
        ):
            code, out = self._run_cli(
                ["insert", "--slot", "1", "--calibration", str(missing_cal)],
                readable=True,
            )

        self.assertEqual(code, cli.EXIT_OK)
        mock_input.assert_called_once()
        mock_cal.assert_called_once()
        self.assertIn("Calibration requise", out)
        self.assertIn("reprise de la commande demandée", out)
        self.assertIn("Retour en position repos (80°).", out)

    def test_missing_calibration_interactive_prompt_decline_returns_code_3(self) -> None:
        missing_cal = Path(self.tmp.name) / "declined_calibration.json"

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="n") as mock_input,
            patch("banc_test.calibration_runner.run_calibration_cli") as mock_cal,
        ):
            code, out = self._run_cli(
                ["insert", "--slot", "1", "--calibration", str(missing_cal)],
                readable=True,
            )

        self.assertEqual(code, cli.EXIT_CALIBRATION_ERROR)
        mock_input.assert_called_once()
        mock_cal.assert_not_called()
        self.assertIn("Calibration requise", out)

    def test_missing_calibration_json_mode_never_prompts_and_sets_calibration_required(self) -> None:
        missing_cal = Path(self.tmp.name) / "json_missing_cal.json"

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=AssertionError("Ne doit jamais bloquer en mode --json")),
        ):
            code, out = self._run_cli(
                ["insert", "--slot", "1", "--calibration", str(missing_cal), "--json"],
                readable=True,
            )

        self.assertEqual(code, cli.EXIT_CALIBRATION_ERROR)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["exit_code"], 3)
        self.assertTrue(payload["calibration_required"])
        self.assertIn("banc-cv calibrate --slot 1", payload["calibration_command"])

    def test_status_interactive_offers_calibration_when_file_deleted(self) -> None:
        missing_cal = Path(self.tmp.name) / "status_missing_cal.json"

        def _fake_calibrate(argv: list[str]) -> int:
            _make_store(missing_cal)
            return 0

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="") as mock_input,  # Entrée = Oui par défaut [O/n]
            patch("banc_test.calibration_runner.run_calibration_cli", side_effect=_fake_calibrate) as mock_cal,
        ):
            code, out = self._run_cli(["status", "--no-reader", "--calibration", str(missing_cal)])

        self.assertEqual(code, cli.EXIT_OK)
        mock_input.assert_called_once()
        mock_cal.assert_called_once()
        self.assertIn("Aucun fichier", out)
        self.assertTrue(missing_cal.exists())


if __name__ == "__main__":
    unittest.main()
